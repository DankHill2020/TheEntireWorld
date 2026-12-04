from __future__ import annotations

import argparse
import ast
import json
import math
import re
import socket
import sys
import time
import urllib.request
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TOOLS_ROOT = next(
    candidate for candidate in (ROOT, *ROOT.parents) if candidate.name.lower() == "tools"
)
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

from reasoning_runtime.engine.request_context import RequestContext
from tech_connector.engine.request_engine import RequestEngine
from tech_connector.knowledge.search import get_installed_ollama_models, resolve_installed_ollama_model
from tech_connector.router.ai_router import AIRouter, ModelTiers
from tech_connector.services.ollama_resource_service import build_ollama_options, choose_ollama_generation_budget, ollama_keep_alive
from tech_connector.services.editor_action_context_service import editor_action_context_from_source
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
from tech_connector.services.settings_service import load_settings
from tech_connector.models.constants import temp_output_path


DEFAULT_PROMPTS = [
    "Testing connection",
    "am i connected ?",
    "What functions create a rig in maya?",
    "what files have functions to create rig",
    "what functions are in this file?",
    "What Maya functions create a control?",
    "Inspect the project for sprint and stamina systems; do not edit anything.",
    "Where should I add a new Unreal graph rollback validator?",
    "Explain the safest implementation plan for adding missing docstrings to this file.",
]

USABILITY_SCORE = {
    "poor": 0,
    "needs_review": 1,
    "mixed": 2,
    "good": 3,
}


@dataclass
class PromptEvalCase:
    id: str
    prompt: str
    suite: str = "deterministic"
    llm_mode: str = "none"
    expected_route: str = ""
    max_deterministic_ms: int = 0
    max_prompt_build_ms: int = 0
    max_first_token_ms: int = 0
    max_ollama_ms: int = 0
    max_total_ms: int = 0
    min_usability: str = "needs_review"
    must_include: list[str] | None = None


@dataclass
class PromptSmokeResult:
    case_id: str
    run_index: int
    prompt: str
    suite: str
    llm_mode: str
    expected_route: str
    route_ok: bool
    route: str
    execution_route: str
    provider: str
    model_route_role: str
    model_route_model: str
    deterministic_action: str
    deterministic_label: str
    planned_path: list[str]
    target_paths: list[str]
    deterministic_ms: int
    prompt_build_ms: int
    ollama_model: str
    ollama_first_token_ms: int
    ollama_ms: int
    total_ms: int
    prompt_eval_count: int
    eval_count: int
    output_excerpt: str
    usability: str
    passed: bool
    notes: list[str]
    failures: list[str]


def _post_ollama_streamed(
    model: str,
    system_prompt: str,
    user_prompt: str,
    *,
    num_ctx: int,
    num_predict: int,
    timeout: int,
) -> tuple[dict[str, Any], int]:
    settings = load_settings()
    payload = json.dumps(
        {
            "model": model.replace("ollama:", "", 1),
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": True,
            # Focused prompt evaluation needs a visible answer, not a response
            # budget consumed entirely by a model's private reasoning channel.
            "think": False,
            "keep_alive": ollama_keep_alive(settings),
            "options": build_ollama_options(num_ctx=num_ctx, num_predict=num_predict, settings=settings),
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    proxy_handler = urllib.request.ProxyHandler({})
    opener = urllib.request.build_opener(proxy_handler)
    started = time.perf_counter()
    first_token_ms = 0
    content_parts: list[str] = []
    final_data: dict[str, Any] = {}
    # Cold model activation can take longer than ten seconds even when token
    # streaming is healthy. The loop below still enforces the total wall clock.
    read_timeout = max(5, min(60, int(timeout)))
    try:
        with opener.open(req, timeout=read_timeout) as response:
            for raw_line in response:
                elapsed = time.perf_counter() - started
                if elapsed > timeout:
                    final_data.setdefault("done", False)
                    final_data["stopped_by_timeout"] = True
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                data = json.loads(line)
                final_data = data
                chunk = ((data.get("message") or {}).get("content") or "")
                if chunk:
                    if not first_token_ms:
                        first_token_ms = int((time.perf_counter() - started) * 1000)
                    content_parts.append(chunk)
                if data.get("done"):
                    break
                if time.perf_counter() - started > timeout:
                    final_data["stopped_by_timeout"] = True
                    break
    except (TimeoutError, socket.timeout) as exc:
        final_data.setdefault("done", False)
        final_data["stopped_by_timeout"] = True
        final_data["timeout_error"] = str(exc)
        final_data["timeout_elapsed_seconds"] = max(
            1, int(round(time.perf_counter() - started))
        )
    final_data["message"] = {"content": "".join(content_parts)}
    return final_data, first_token_ms


def _choose_installed_synthesis_model(
    requested_model: str,
    installed_models: list[str],
    *,
    model_tier: str,
) -> str:
    installed_lower = {item.lower(): item for item in installed_models}
    requested = str(requested_model or "").replace("ollama:", "", 1)
    if requested.lower() in installed_lower:
        return installed_lower[requested.lower()]

    if model_tier == "strong":
        preferred = ("qwen3:4b-instruct", "qwen2.5-coder:7b", "qwen3:4b-instruct", "qwen2.5-coder:7b")
    elif model_tier == "standard":
        preferred = ("qwen2.5-coder:7b", "qwen3:4b-instruct", "qwen2.5-coder:7b", "qwen3:4b-instruct")
    else:
        preferred = ("qwen2.5-coder:7b", "qwen3:4b-instruct", "qwen2.5-coder:7b", "qwen3:4b-instruct")
    for candidate in preferred:
        if candidate.lower() in installed_lower:
            return installed_lower[candidate.lower()]
    return resolve_installed_ollama_model(
        requested,
        installed_models,
        prefer_coder=model_tier != "strong",
    )


def _assess_output(
    text: str,
    prompt: str,
    *,
    result_type: str = "",
) -> tuple[str, list[str]]:
    lower = (text or "").lower()
    notes: list[str] = []
    if not text or len(text.strip()) < 40:
        return "poor", ["empty_or_too_short"]
    if "[project search error]" in lower or "unable to open database" in lower:
        return "poor", ["project_index_error"]
    normalized_result_type = str(result_type or "").casefold()
    if normalized_result_type == "project_edit_plan":
        return "good", ["validated_safe_edit_plan"]
    if (
        _is_code_generation_request(prompt)
        and normalized_result_type != "target_discovery_preview"
    ):
        contract_failures = _requested_code_contract_failures(prompt, text)
        if not contract_failures:
            return "good", ["complete_code_contract"]
        return "needs_review", contract_failures
    if "i don't know" in lower or "cannot" in lower and "project" in lower:
        notes.append("uncertain_or_blocked")
    if (
        "source:" in lower or "best match" in lower or "plan" in lower or "steps" in lower
        or "**evidence" in lower or "**recommendation" in lower or "**validation" in lower
    ):
        notes.append("structured")
    if "which file should i modify" in lower or "could not find a confident edit target" in lower:
        notes.append("actionable_clarification")
    if (
        re.search(r"\bwhat\b.{0,40}\bfunctions?\b", prompt.lower())
        and ("create_" in lower or "function" in lower)
    ):
        notes.append("answers_function_query")
    if "inspect" in prompt.lower() and ("found" in lower or "check" in lower or "search" in lower):
        notes.append("addresses_inspection")
    if len(notes) >= 2:
        return "good", notes
    if "actionable_clarification" in notes:
        return "mixed", notes
    if notes:
        return "mixed", notes
    return "needs_review", notes


def _is_code_generation_request(prompt: str) -> bool:
    lower = (prompt or "").lower()
    has_generation_verb = bool(
        re.search(r"\b(add|build|create|generate|implement|make|provide|return|write)\b", lower)
    )
    has_code_artifact = bool(
        re.search(r"\b(class|code|dialog|function|method|script|ui|widget)\b", lower)
    )
    return has_generation_verb and has_code_artifact


def _requires_standalone_code_output(prompt: str, route: str) -> bool:
    """Return whether this smoke lane owns complete code generation."""

    return _is_code_generation_request(prompt) and route != "target_discovery"


def _requested_code_contract_failures(prompt: str, output_text: str) -> list[str]:
    if not _is_code_generation_request(prompt):
        return []

    prompt_lower = (prompt or "").lower()
    output = output_text or ""
    output_lower = output.lower()
    failures: list[str] = []
    code_blocks = re.findall(r"```(?:python)?\s*(.*?)```", output, flags=re.IGNORECASE | re.DOTALL)
    code = "\n\n".join(code_blocks).strip() if code_blocks else output.strip()

    if not re.search(r"(?m)^\s*(class|def)\s+\w+", code):
        failures.append("code_request_returned_no_declarations")

    requested_classes = set(
        re.findall(r"\b([A-Z][A-Za-z0-9_]*)\s+(?:[A-Z][A-Za-z0-9_]*\s+)?class\b", prompt)
    )
    requested_classes.update(
        re.findall(r"\bclass\s+named\s+([A-Za-z_]\w*)", prompt, flags=re.IGNORECASE)
    )
    requested_classes.update(
        re.findall(r"\bclass\s+([A-Z][A-Za-z0-9_]*)\b", prompt)
    )
    requested_callables = set(
        re.findall(
            r"\b(?:function|method|callable)\s+named\s+([A-Za-z_]\w*)",
            prompt,
            flags=re.IGNORECASE,
        )
    )
    # A descriptive phrase such as "existing Maya rigging function" does not
    # name a declaration called ``rigging``.  Only treat the prefix form as an
    # exact symbol contract when it is unambiguously identifier-like.  Plain
    # names remain supported by the explicit "function named foo" form above.
    requested_callables.update(
        name
        for name in re.findall(
            r"\b([A-Za-z_]\w*_[A-Za-z0-9_]*)\s+(?:function|method|callable)\b",
            prompt,
        )
    )
    requested_callables = {
        name
        for name in requested_callables
        if name[:1].islower()
        and name.lower() not in {"a", "an", "the", "this", "that", "real", "requested"}
    }
    requested_callables = {
        name
        for name in requested_callables
        if name[:1].islower()
        and name.lower() not in {"a", "an", "the", "this", "that", "real", "requested"}
    }
    for class_name in sorted(requested_classes):
        if not re.search(rf"(?m)^\s*class\s+{re.escape(class_name)}\b", code):
            failures.append(f"missing_requested_class_{class_name}")
    for callable_name in sorted(requested_callables):
        if not re.search(rf"(?m)^\s*(?:async\s+)?def\s+{re.escape(callable_name)}\b", code):
            failures.append(f"missing_requested_callable_{callable_name}")

    requested_identifiers = {
        name
        for name in re.findall(r"\b(?:Q[A-Z]\w+|[A-Za-z_]\w*_(?:btn|button|combo|dialog|input|label|spinbox|widget))\b", prompt)
    }
    for identifier in sorted(requested_identifiers):
        if re.search(rf"\b{re.escape(identifier)}\b", code) is None:
            failures.append(f"missing_requested_identifier_{identifier}")

    if ("clicked" in prompt_lower or "signal" in prompt_lower) and ".connect(" not in code:
        failures.append("missing_requested_signal_connection")
    if "clicked" in prompt_lower and ".clicked.connect(" not in code.replace(" ", ""):
        failures.append("missing_requested_clicked_connection")
    if any(token in prompt_lower for token in ("import", "pyside", "unreal", "maya.cmds")):
        if not re.search(r"(?m)^\s*(?:from\s+\S+\s+import|import\s+\S+)", code):
            failures.append("missing_requested_imports")
    if "__main__" in prompt or "launch block" in prompt_lower or "entry point" in prompt_lower:
        if not re.search(r"if\s+__name__\s*==\s*['\"]__main__['\"]\s*:", code):
            failures.append("missing_requested_main_block")
        if "ui" in prompt_lower and ".show(" not in code:
            failures.append("missing_requested_ui_show")

    refusal_markers = (
        "no actionable route",
        "no execution plan",
        "cannot derive",
        "could not find a confident edit target",
        "clarification needed",
    )
    if any(marker in output_lower for marker in refusal_markers):
        failures.append("self_contained_code_request_was_refused")

    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        failures.append(f"generated_code_syntax_error_line_{exc.lineno or 0}")
        return failures

    placeholder_names: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        meaningful = [
            statement
            for statement in node.body
            if not (
                isinstance(statement, ast.Expr)
                and isinstance(statement.value, ast.Constant)
                and isinstance(statement.value.value, str)
            )
        ]
        is_placeholder = not meaningful or all(
            isinstance(statement, ast.Pass)
            or isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Constant)
            and statement.value.value is Ellipsis
            or isinstance(statement, ast.Raise)
            and isinstance(statement.exc, ast.Call)
            and isinstance(statement.exc.func, ast.Name)
            and statement.exc.func.id == "NotImplementedError"
            for statement in meaningful
        )
        if is_placeholder:
            placeholder_names.append(node.name)
    for callable_name in sorted(set(placeholder_names) & requested_callables):
        failures.append(f"placeholder_requested_callable_{callable_name}")
    if re.search(r"\b(no placeholder|non[- ]?empty|real body|complete(?:ly)? runnable)\b", prompt_lower):
        for callable_name in sorted(set(placeholder_names)):
            failures.append(f"placeholder_callable_{callable_name}")
    return list(dict.fromkeys(failures))


def _case_from_prompt(prompt: str, index: int = 0) -> PromptEvalCase:
    return PromptEvalCase(id=f"prompt_{index + 1}", prompt=prompt)


def _load_cases(path: str, prompts: list[str]) -> list[PromptEvalCase]:
    if prompts:
        return [_case_from_prompt(prompt, index) for index, prompt in enumerate(prompts)]
    if path:
        raw_path = Path(path)
        if raw_path.exists():
            data = json.loads(raw_path.read_text(encoding="utf-8"))
            cases = []
            for index, item in enumerate(data):
                if isinstance(item, str):
                    cases.append(_case_from_prompt(item, index))
                elif isinstance(item, dict):
                    cases.append(
                        PromptEvalCase(
                            id=str(item.get("id") or f"case_{index + 1}"),
                            prompt=str(item.get("prompt") or ""),
                            suite=str(item.get("suite") or "deterministic"),
                            llm_mode=str(item.get("llm_mode") or item.get("expected_ollama") or "none"),
                            expected_route=str(item.get("expected_route") or ""),
                            max_deterministic_ms=int(item.get("max_deterministic_ms") or 0),
                            max_prompt_build_ms=int(item.get("max_prompt_build_ms") or 0),
                            max_first_token_ms=int(item.get("max_first_token_ms") or 0),
                            max_ollama_ms=int(item.get("max_ollama_ms") or 0),
                            max_total_ms=int(item.get("max_total_ms") or 0),
                            min_usability=str(item.get("min_usability") or "needs_review"),
                            must_include=list(item.get("must_include") or []),
                        )
                    )
            return [case for case in cases if case.prompt.strip()]
    return [_case_from_prompt(prompt, index) for index, prompt in enumerate(DEFAULT_PROMPTS)]


def _force_synthesis_cases(cases: list[PromptEvalCase]) -> list[PromptEvalCase]:
    """Mark every requested case as requiring a visible local-model answer."""

    return [
        replace(case, llm_mode="required", suite="synthesis")
        for case in cases
    ]


def _score_result(
    *,
    case: PromptEvalCase,
    route: str,
    deterministic_ms: int,
    prompt_build_ms: int,
    ollama_first_token_ms: int,
    ollama_ms: int,
    total_ms: int,
    output_text: str,
    usability: str,
    result_type: str = "",
) -> tuple[bool, list[str]]:
    failures: list[str] = []
    if case.expected_route and route != case.expected_route:
        failures.append(f"route_expected_{case.expected_route}_got_{route}")
    if case.max_deterministic_ms and deterministic_ms > case.max_deterministic_ms:
        failures.append(f"deterministic_ms_{deterministic_ms}_over_{case.max_deterministic_ms}")
    if case.max_prompt_build_ms and prompt_build_ms > case.max_prompt_build_ms:
        failures.append(f"prompt_build_ms_{prompt_build_ms}_over_{case.max_prompt_build_ms}")
    if case.max_first_token_ms and ollama_first_token_ms > case.max_first_token_ms:
        failures.append(f"first_token_ms_{ollama_first_token_ms}_over_{case.max_first_token_ms}")
    if case.max_ollama_ms and ollama_ms > case.max_ollama_ms:
        failures.append(f"ollama_ms_{ollama_ms}_over_{case.max_ollama_ms}")
    if case.max_total_ms and total_ms > case.max_total_ms:
        failures.append(f"total_ms_{total_ms}_over_{case.max_total_ms}")
    llm_mode = (case.llm_mode or "none").lower()
    if llm_mode in {"required", "synthesis", "force", "must"} and ollama_ms <= 0:
        failures.append("ollama_required_but_not_used")
    if llm_mode in {"none", "deterministic", "forbidden"} and ollama_ms > 0:
        failures.append("ollama_used_in_deterministic_case")
    min_score = USABILITY_SCORE.get(case.min_usability, 1)
    if USABILITY_SCORE.get(usability, 0) < min_score:
        failures.append(f"usability_{usability}_below_{case.min_usability}")
    lower = (output_text or "").lower()
    for required in case.must_include or []:
        if str(required).lower() not in lower:
            failures.append(f"missing_required_text_{required}")
    if (
        str(result_type or "").casefold() != "project_edit_plan"
        and route != "target_discovery"
    ):
        failures.extend(_requested_code_contract_failures(case.prompt, output_text))
    return not failures, failures


def _enforce_engine_action_success(
    passed: bool,
    failures: list[str],
    action: str,
    result_type: str = "",
) -> tuple[bool, list[str]]:
    """Reject errors and unresolved clarification, but accept validated safe previews."""

    normalized = str(action or "").strip().casefold()
    normalized_result = str(result_type or "").strip().casefold()
    if normalized == "error" or (
        normalized == "clarify" and normalized_result != "project_edit_plan"
    ):
        failures = list(failures)
        failures.append(f"engine_action_{normalized}")
        return False, list(dict.fromkeys(failures))
    return bool(passed), list(failures)


def _planned_path(decision: Any, engine_result: Any) -> list[str]:
    route_dict = decision.to_dict() if hasattr(decision, "to_dict") else dict(decision or {})
    path = [
        f"route:{route_dict.get('route') or '-'}",
        f"execution:{route_dict.get('execution_route') or '-'}",
        f"provider:{route_dict.get('provider') or '-'}",
    ]
    host = route_dict.get("host")
    if host:
        path.append(f"host:{host}")
    callable_name = route_dict.get("callable") or route_dict.get("operation") or route_dict.get("target")
    if callable_name:
        path.append(f"callable:{callable_name}")
    metadata = getattr(engine_result, "metadata", None) or {}
    if metadata.get("engine_path"):
        path.append(f"engine:{metadata.get('engine_path')}")
    if metadata.get("result_type"):
        path.append(f"result:{metadata.get('result_type')}")
    graph = metadata.get("graph") or metadata.get("action_graph") or {}
    for action in list(graph.get("actions") or [])[:8]:
        kind = action.get("kind") or action.get("type") or "action"
        label = action.get("label") or action.get("operation") or action.get("callable") or action.get("id") or ""
        path.append(f"{kind}:{label}")
    return [str(item) for item in path if str(item).strip()]


def _target_paths(engine_result: Any) -> list[str]:
    metadata = getattr(engine_result, "metadata", None) or {}
    discovery = metadata.get("discovery") or {}
    candidates = discovery.get("candidates") or []
    paths: list[str] = []
    best = discovery.get("best_target") or {}
    if best.get("path"):
        paths.append(f"best:{best.get('path')}")
    for item in candidates[:8]:
        path = str(item.get("path") or "")
        if path and f"best:{path}" not in paths and path not in paths:
            paths.append(path)
    return paths


def _should_call_ollama(case: PromptEvalCase, *, force_ollama: bool, decision: Any, engine_result: Any) -> bool:
    llm_mode = (case.llm_mode or "none").lower()
    if force_ollama or llm_mode in {"required", "synthesis", "force", "must"}:
        return True
    if llm_mode in {"none", "deterministic", "forbidden"}:
        return False
    return engine_result.action in {"passthrough", "send_raw"} or decision.provider == "llm"


def _grounding_packet(engine_result: Any, prompt: str = "") -> str:
    metadata = getattr(engine_result, "metadata", None) or {}
    discovery = metadata.get("discovery") or {}
    lines: list[str] = []
    best = discovery.get("best_target") or {}
    if best.get("path"):
        lines.append(f"Best target path: {best.get('path')}")
        lines.append(f"Best target score: {best.get('score')}")
    candidates = discovery.get("candidates") or []
    if candidates:
        lines.append("Candidate paths:")
        for index, item in enumerate(candidates[:4], start=1):
            lines.append(f"{index}. {item.get('path')} score={item.get('score')}")
    symbol_lines = _candidate_symbol_grounding([best, *list(candidates or [])], prompt=prompt)
    if symbol_lines:
        lines.extend(["", "Indexed symbols in candidate files:", *symbol_lines])
    return "\n".join(lines)


def _candidate_symbol_grounding(candidates: list[dict[str, Any]], *, prompt: str = "") -> list[str]:
    try:
        from tech_connector.services.project_search_service import _symbol_rows_for_file
    except Exception:
        return []
    seen: set[str] = set()
    lines: list[str] = []
    for item in candidates[:2]:
        path = str((item or {}).get("path") or "").strip()
        if not path or path in seen:
            continue
        seen.add(path)
        rows = [
            row
            for row in _symbol_rows_for_file(path, kinds=("function", "method"), limit=3000)
            if str(row.get("name") or "") not in {"__init__"}
        ]
        prompt_terms = {
            term
            for term in "".join(ch if ch.isalnum() else " " for ch in prompt.lower()).split()
            if len(term) >= 3 and term not in {"the", "and", "for", "with", "that", "this", "from", "into", "what", "have", "existing", "function", "multiple", "arguments"}
        }
        if "rigging" in prompt_terms:
            prompt_terms.add("rig")
        if "creating" in prompt_terms or "creation" in prompt_terms:
            prompt_terms.add("create")
        wants_multiple_args = "multiple" in prompt.lower() and ("argument" in prompt.lower() or "param" in prompt.lower())

        def score(row: dict[str, Any]) -> tuple[int, int, int, int, int, int]:
            name = str(row.get("name") or "").lower()
            signature = str(row.get("signature") or "")
            arg_count = 0 if not signature else max(0, signature.count(",") + 1)
            is_method = 1 if str(row.get("kind") or "").lower() == "method" else 0
            is_private = 1 if str(row.get("name") or "").startswith("_") else 0
            name_words = set(name.replace("_", " ").split())
            term_hits = len(prompt_terms.intersection(name_words))
            action_hit = 0 if {"create", "build", "setup"}.intersection(name_words) else 1
            multiple_arg_penalty = 1 if wants_multiple_args and arg_count < 2 else 0
            practical_arg_penalty = 0 if 1 <= arg_count <= 4 else abs(arg_count - 3)
            return (is_private, is_method, -term_hits, action_hit, multiple_arg_penalty, practical_arg_penalty, arg_count)
        rows = sorted(rows, key=score)
        if rows:
            lines.append(f"- {path}")
            for row in rows[:3]:
                name = row.get("name") or "symbol"
                signature = row.get("signature") or f"{name}()"
                if not str(signature).startswith(str(name)):
                    signature = f"{name}{signature}"
                line = row.get("start_line") or row.get("line") or row.get("line_start") or "?"
                kind = row.get("kind") or "function"
                lines.append(f"  - {signature} [{kind}, line {line}]")
    return lines


def _compact_model_evidence(engine_result: Any, *, max_chars: int = 1200) -> str:
    text = str(engine_result.text or engine_result.prompt or "").strip()
    if not text:
        return "[none]"
    if "Relevant symbols:" in text:
        text = text.split("Relevant symbols:", 1)[0].rstrip()
    text = "\n".join(line.rstrip() for line in text.splitlines() if not line.lstrip().startswith("```"))
    if len(text) <= max_chars:
        return text
    return text[:max_chars].rstrip() + "\n[deterministic evidence truncated]"


def _headless_editor_context(
    active_path: str,
    active_line: int,
    selection_start_line: int = 0,
    selection_end_line: int = 0,
) -> dict[str, Any]:
    path = Path(active_path)
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return {}
    lines = source.splitlines(keepends=True)
    start_line = max(0, int(selection_start_line or 0))
    end_line = max(start_line, int(selection_end_line or start_line))
    selection_start = sum(len(line) for line in lines[: max(0, start_line - 1)]) if start_line else 0
    selection_end = sum(len(line) for line in lines[:end_line]) if end_line else selection_start
    selection_text = source[selection_start:selection_end] if start_line else ""
    return editor_action_context_from_source(
        str(path),
        source,
        cursor_line=max(0, int(active_line or 0)),
        cursor_column=1,
        selection_start=selection_start,
        selection_end=selection_end,
        selection_start_line=start_line,
        selection_end_line=end_line,
        selection_text=selection_text,
    )


def _target_discovery_preview(question: str, active_path: str) -> SimpleNamespace:
    """Ground synthesis smoke cases without executing the full edit workflow.

    The production edit workflow already invokes its configured model and may
    perform several bounded repair passes. Running it here and then invoking
    Ollama again measures duplicate generation rather than prompt routing,
    context retrieval, and synthesis latency.
    """

    from tech_connector.services.project_service import (
        discover_edit_targets,
        format_edit_target_context,
    )

    discovery = discover_edit_targets(question, active_path=active_path, limit=8)
    return SimpleNamespace(
        action="answer",
        label="Edit Target Discovery",
        text=format_edit_target_context(discovery),
        prompt="",
        metadata={
            "engine_path": "prompt_smoke.target_discovery_preview",
            "result_type": "target_discovery_preview",
            "discovery": discovery,
        },
    )


def _compact_editor_evidence(
    context: dict[str, Any],
    *,
    max_chars: int = 12_000,
    include_buffer: bool = True,
) -> str:
    if not context:
        return "[none]"
    lines = [
        f"Path: {context.get('path') or ''}",
        f"Language: {context.get('language') or ''}",
        f"Cursor: line {context.get('cursor_line') or 0}, column {context.get('cursor_column') or 0}",
    ]
    if context.get("current_class"):
        lines.append(f"Current class: {context['current_class']}")
    if context.get("current_function"):
        lines.append(f"Current function: {context['current_function']}")
    if context.get("selection_text"):
        lines.extend(("Selected text:", str(context["selection_text"])))
    if include_buffer:
        lines.extend(("Active buffer:", str(context.get("buffer_text") or "")))
    text = "\n".join(lines)
    return text if len(text) <= max_chars else text[:max_chars].rstrip() + "\n[active editor context truncated]"


def run_prompt(
    case: PromptEvalCase,
    *,
    run_index: int,
    active_path: str,
    active_line: int,
    selection_start_line: int,
    selection_end_line: int,
    project_root: str,
    model: str,
    force_ollama: bool,
    use_router_model: bool,
    timeout: int,
) -> PromptSmokeResult:
    prompt = case.prompt
    editor_context = _headless_editor_context(
        active_path,
        active_line,
        selection_start_line,
        selection_end_line,
    )

    started = time.perf_counter()
    decision = classify_prompt_route(prompt, active_path=active_path, project_roots=[project_root])
    context = RequestContext(
        text=prompt,
        current_file_path=active_path,
        project_roots=(project_root,),
        model=model,
        index_state="Index ready",
        extras={
            "active_editor": editor_context,
            "edit_safety": {
                "target_path": active_path,
                "buffer_fingerprint": str(editor_context.get("buffer_fingerprint") or ""),
                "has_unsaved_active_buffer": False,
                "requires_target_revalidation": True,
            },
        },
    )
    synthesis_requested = bool(force_ollama) or (case.llm_mode or "").lower() in {
        "required", "synthesis", "force", "must",
    }
    if decision.route == "target_discovery" and synthesis_requested:
        engine_result = _target_discovery_preview(prompt, active_path)
    else:
        engine_result = RequestEngine(progress=lambda _event: None, activity=lambda _event: None).process(context)
    deterministic_ms = int((time.perf_counter() - started) * 1000)

    model_route = AIRouter().route_prompt(
        prompt,
        editor_active=False,
        tiers=ModelTiers(active=model),
        allow_local_only=True,
    )

    output_text = engine_result.text or ""
    prompt_build_ms = 0
    ollama_first_token_ms = 0
    ollama_ms = 0
    prompt_eval_count = 0
    eval_count = 0
    ollama_model = ""

    should_call_ollama = _should_call_ollama(case, force_ollama=force_ollama, decision=decision, engine_result=engine_result)
    if should_call_ollama:
        prompt_build_started = time.perf_counter()
        settings = load_settings()
        active_context_guidance = str(
            (getattr(engine_result, "metadata", None) or {}).get("result_type") or ""
        ) == "active_editor_context_guidance"
        requested_model = ((model_route.model if use_router_model else model) or model).replace("ollama:", "", 1)
        budget = choose_ollama_generation_budget(
            prompt=prompt,
            evidence_text=(
                f"{_grounding_packet(engine_result, prompt)}\n\n"
                f"{_compact_model_evidence(engine_result)}\n\n"
                f"{_compact_editor_evidence(editor_context, include_buffer=active_context_guidance)}"
            ),
            route=decision.route,
            llm_mode=case.llm_mode,
            confidence=getattr(decision, "confidence", None),
            settings=settings,
        )
        if use_router_model and budget.model_tier == "strong":
            requested_model = str(settings.get("router_local_deep") or requested_model).replace("ollama:", "", 1)
        elif use_router_model and budget.model_tier == "standard":
            requested_model = str(settings.get("router_local_plan") or requested_model).replace("ollama:", "", 1)
        installed_models = get_installed_ollama_models()
        ollama_model = _choose_installed_synthesis_model(
            requested_model,
            installed_models,
            model_tier=budget.model_tier,
        )
        # Target-discovery smoke cases qualify routing, retrieval, and grounded
        # synthesis. The full edit workflow has its own generation/validation
        # qualification and intentionally is not executed here, so do not ask
        # a second model call to fabricate a complete patch from preview-only
        # evidence.
        standalone_code_request = _requires_standalone_code_output(
            prompt, decision.route
        )
        if active_context_guidance:
            system_prompt = (
                "You are the Tech Connector active-editor evaluator. Treat the prepared editor "
                "context as authoritative. Answer the user's question directly about the primary "
                "selection or cursor target. Do not return a generic plan. Do not invent a defect; "
                "when reviewing code, every finding must be demonstrated by the supplied source or "
                "diagnostics, and otherwise state that no concrete defect is visible."
            )
        elif standalone_code_request:
            system_prompt = (
                "You are the Tech Connector local coding evaluator. Return complete, runnable code that fulfills every explicit request. "
                "A self-contained code request does not require project-index evidence. Do not refuse merely because no target file was found. "
                "Do not invent project-local functions or APIs. Use only language or library APIs requested by the user and APIs supported by supplied evidence. "
                "Include every requested import, declaration, widget, signal hookup, non-placeholder callable body, and entry point."
            )
        else:
            system_prompt = (
                "You are the Tech Connector local prompt evaluator. Answer from the provided project/route facts. "
                "Be concise, concrete, and do not invent files or APIs. "
                "If a Best target path is provided, treat it as the primary candidate unless the user explicitly asked for a different layer. "
                "If Indexed symbols are provided, treat the first symbol under the Best target as the primary callable unless it is clearly unsuitable. "
                "When candidates include numeric relevance scores, recommend the highest-scoring candidate; never choose a lower score without explicit contradictory evidence."
            )
        grounding = _grounding_packet(engine_result, prompt)
        response_contract = (
            "Return only the complete runnable code in one Python fenced code block. Do not return a plan, refusal, TODO, pass, or ellipsis."
            if standalone_code_request
            else (
                "Answer the editor question directly. Focus on the declared primary scope. For a "
                "code review, give only evidence-backed findings with line references, or state "
                "that no concrete defect is visible. Do not return generic next steps or a project-search plan."
            )
            if active_context_guidance
            else
            "Answer concisely with evidence, recommendation, exact files, validation, and any missing facts.\n"
            "Use the deterministic evidence above as ground truth. If the evidence is insufficient, say what is missing instead of inventing files, commands, or APIs. "
            "The Active file is only UI context; do not list it as an involved file/asset unless it also appears in the grounded target paths or the user explicitly asked about the active file."
        )
        user_prompt = (
            f"Route: {decision.route}\n"
            f"Execution route: {decision.execution_route}\n"
            f"Active file: {active_path}\n\n"
            "Grounded route/path facts:\n"
            f"{grounding or '[none]'}\n\n"
            "Deterministic project evidence/result:\n"
            f"{_compact_model_evidence(engine_result)}\n\n"
            "Active editor context:\n"
            f"{_compact_editor_evidence(editor_context, include_buffer=active_context_guidance)}\n\n"
            f"User prompt:\n{prompt}\n\n"
            f"{response_contract}"
        )
        prompt_build_ms = int((time.perf_counter() - prompt_build_started) * 1000)
        model_started = time.perf_counter()
        try:
            case_timeout = int(case.max_ollama_ms / 1000) if case.max_ollama_ms else 0
            effective_timeout = max(timeout, budget.timeout_seconds)
            if case_timeout:
                effective_timeout = min(effective_timeout, case_timeout)
            code_output_tokens = 768 if standalone_code_request else 384
            data, ollama_first_token_ms = _post_ollama_streamed(
                ollama_model,
                system_prompt,
                user_prompt,
                num_ctx=budget.num_ctx,
                # Qualification needs a complete, useful answer, but allowing
                # unbounded plan restatement measures verbosity rather than
                # interactive reliability. The production router may use a
                # larger budget when the user asks for full generation.
                num_predict=min(budget.num_predict, code_output_tokens),
                timeout=effective_timeout,
            )
            # A connection that produced no token is safe to retry once. This
            # covers an Ollama worker/model activation stall without repeating
            # or merging a partially generated answer.
            if data.get("stopped_by_timeout") and not str(
                (data.get("message") or {}).get("content") or ""
            ).strip():
                data, ollama_first_token_ms = _post_ollama_streamed(
                    ollama_model,
                    system_prompt,
                    user_prompt,
                    num_ctx=budget.num_ctx,
                    num_predict=min(budget.num_predict, code_output_tokens),
                    timeout=effective_timeout,
                )
            ollama_ms = int((time.perf_counter() - model_started) * 1000)
            output_text = ((data.get("message") or {}).get("content") or "").strip()
            if data.get("stopped_by_timeout"):
                elapsed_timeout = int(
                    data.get("timeout_elapsed_seconds") or effective_timeout
                )
                suffix = f"\n\n[OLLAMA STOPPED BY TIMEOUT after {elapsed_timeout}s]"
                output_text = f"{output_text}{suffix}" if output_text else suffix.strip()
            prompt_eval_count = int(data.get("prompt_eval_count") or 0)
            eval_count = int(data.get("eval_count") or 0)
        except Exception as exc:
            ollama_ms = int((time.perf_counter() - model_started) * 1000)
            output_text = f"[OLLAMA ERROR] {exc}"

    total_ms = int((time.perf_counter() - started) * 1000)
    result_type = str(
        (getattr(engine_result, "metadata", None) or {}).get("result_type") or ""
    )
    usability, notes = _assess_output(
        output_text,
        prompt,
        result_type=result_type,
    )
    passed, failures = _score_result(
        case=case,
        route=decision.route,
        deterministic_ms=deterministic_ms,
        prompt_build_ms=prompt_build_ms,
        ollama_first_token_ms=ollama_first_token_ms,
        ollama_ms=ollama_ms,
        total_ms=total_ms,
        output_text=output_text,
        usability=usability,
        result_type=result_type,
    )
    passed, failures = _enforce_engine_action_success(
        passed,
        failures,
        engine_result.action,
        result_type,
    )
    return PromptSmokeResult(
        case_id=case.id,
        run_index=run_index,
        prompt=prompt,
        suite=case.suite,
        llm_mode=case.llm_mode,
        expected_route=case.expected_route,
        route_ok=not case.expected_route or decision.route == case.expected_route,
        route=decision.route,
        execution_route=decision.execution_route,
        provider=decision.provider,
        model_route_role=model_route.session_role,
        model_route_model=model_route.model,
        deterministic_action=engine_result.action,
        deterministic_label=engine_result.label,
        planned_path=_planned_path(decision, engine_result),
        target_paths=_target_paths(engine_result),
        deterministic_ms=deterministic_ms,
        prompt_build_ms=prompt_build_ms,
        ollama_model=ollama_model,
        ollama_first_token_ms=ollama_first_token_ms,
        ollama_ms=ollama_ms,
        total_ms=total_ms,
        prompt_eval_count=prompt_eval_count,
        eval_count=eval_count,
        output_excerpt=output_text,
        usability=usability,
        passed=passed,
        notes=notes,
        failures=failures,
    )


def _percentile(values: list[int], percentile: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(math.ceil(len(ordered) * percentile) - 1)))
    return ordered[index]


def summarize_results(results: list[PromptSmokeResult]) -> dict[str, Any]:
    deterministic = [result.deterministic_ms for result in results]
    prompt_build = [result.prompt_build_ms for result in results if result.prompt_build_ms]
    first_token = [result.ollama_first_token_ms for result in results if result.ollama_first_token_ms]
    ollama = [result.ollama_ms for result in results if result.ollama_ms]
    total = [result.total_ms for result in results]
    failed = [result for result in results if not result.passed]
    by_route: dict[str, int] = {}
    by_usability: dict[str, int] = {}
    by_suite: dict[str, dict[str, Any]] = {}
    for result in results:
        by_route[result.route] = by_route.get(result.route, 0) + 1
        by_usability[result.usability] = by_usability.get(result.usability, 0) + 1
        suite = result.suite or "deterministic"
        entry = by_suite.setdefault(
            suite,
            {
                "count": 0,
                "passed": 0,
                "failed": 0,
                "deterministic_ms": [],
                "prompt_build_ms": [],
                "first_token_ms": [],
                "ollama_ms": [],
                "total_ms": [],
            },
        )
        entry["count"] += 1
        entry["passed"] += 1 if result.passed else 0
        entry["failed"] += 0 if result.passed else 1
        entry["deterministic_ms"].append(result.deterministic_ms)
        if result.prompt_build_ms:
            entry["prompt_build_ms"].append(result.prompt_build_ms)
        if result.ollama_first_token_ms:
            entry["first_token_ms"].append(result.ollama_first_token_ms)
        if result.ollama_ms:
            entry["ollama_ms"].append(result.ollama_ms)
        entry["total_ms"].append(result.total_ms)

    def timing(values: list[int]) -> dict[str, int | float]:
        return {
            "avg": round(sum(values) / len(values), 2) if values else 0,
            "p50": _percentile(values, 0.5),
            "p95": _percentile(values, 0.95),
            "max": max(values) if values else 0,
        }

    by_suite_summary: dict[str, dict[str, Any]] = {}
    for suite, entry in by_suite.items():
        by_suite_summary[suite] = {
            "count": entry["count"],
            "passed": entry["passed"],
            "failed": entry["failed"],
            "deterministic_ms": timing(entry["deterministic_ms"]),
            "prompt_build_ms": timing(entry["prompt_build_ms"]),
            "first_token_ms": timing(entry["first_token_ms"]),
            "ollama_ms": timing(entry["ollama_ms"]),
            "total_ms": timing(entry["total_ms"]),
        }
    return {
        "count": len(results),
        "passed": len(results) - len(failed),
        "failed": len(failed),
        "deterministic_ms": timing(deterministic),
        "prompt_build_ms": timing(prompt_build),
        "first_token_ms": timing(first_token),
        "ollama_ms": timing(ollama),
        "total_ms": timing(total),
        "suites": by_suite_summary,
        "routes": by_route,
        "usability": by_usability,
        "failures": [
            {
                "case_id": result.case_id,
                "run_index": result.run_index,
                "prompt": result.prompt,
                "failures": result.failures,
                "route": result.route,
                "expected_route": result.expected_route,
                "deterministic_ms": result.deterministic_ms,
                "prompt_build_ms": result.prompt_build_ms,
                "first_token_ms": result.ollama_first_token_ms,
                "ollama_ms": result.ollama_ms,
                "total_ms": result.total_ms,
                "usability": result.usability,
            }
            for result in failed
        ],
    }


def _resolved_report_path(requested: str, default_name: str) -> Path | None:
    if not requested:
        return None
    path = Path(requested)
    return path if path.is_absolute() else temp_output_path(path.name or default_name, subdir="prompt_smoke")


def _write_incremental_reports(
    results: list[PromptSmokeResult],
    *,
    jsonl_path: Path | None,
    summary_path: Path | None,
) -> None:
    """Persist completed cases atomically so interrupted model runs retain evidence."""

    if jsonl_path is not None:
        jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = jsonl_path.with_suffix(jsonl_path.suffix + ".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            for result in results:
                handle.write(json.dumps(asdict(result), ensure_ascii=False) + "\n")
        temporary.replace(jsonl_path)
    if summary_path is not None:
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = summary_path.with_suffix(summary_path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(summarize_results(results), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        temporary.replace(summary_path)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description="Run Tech Connector prompt smoke checks against local Ollama.")
    parser.add_argument("--model", default="qwen2.5-coder:7b")
    parser.add_argument("--active-path", default=str(TOOLS_ROOT / "custom_qt" / "custom_widgets.py"))
    parser.add_argument("--active-line", type=int, default=0, help="One-based cursor line for resolving 'this function' and similar references.")
    parser.add_argument("--selection-start-line", type=int, default=0, help="One-based first line of a simulated editor selection.")
    parser.add_argument("--selection-end-line", type=int, default=0, help="One-based final line of a simulated editor selection.")
    parser.add_argument("--project-root", default=str(TOOLS_ROOT))
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--cases", default=str(ROOT / "scripts" / "prompt_eval_cases.json"))
    parser.add_argument("--force-ollama", action="store_true", help="Send every prompt to Ollama after deterministic routing.")
    parser.add_argument("--require-synthesis", action="store_true", help="Alias for --force-ollama; requires local model synthesis for all cases.")
    parser.add_argument("--use-router-model", action="store_true", help="Use the app router's selected model instead of the --model value for synthesis calls.")
    parser.add_argument(
        "--suite",
        choices=("all", "deterministic", "synthesis", "end_to_end"),
        default="all",
        help="Run only one prompt test lane.",
    )
    parser.add_argument("--jsonl", default="")
    parser.add_argument("--summary-json", default="")
    parser.add_argument("prompts", nargs="*")
    args = parser.parse_args()

    cases = _load_cases(args.cases, args.prompts)
    if args.force_ollama or args.require_synthesis:
        cases = _force_synthesis_cases(cases)
    if args.suite != "all":
        cases = [case for case in cases if (case.suite or "deterministic") == args.suite]
    results: list[PromptSmokeResult] = []
    jsonl_path = _resolved_report_path(args.jsonl, "prompt_smoke_results.jsonl")
    summary_path = _resolved_report_path(args.summary_json, "prompt_smoke_summary.json")
    total_runs = len(cases) * max(1, int(args.repeat or 1))
    if cases and (args.force_ollama or args.require_synthesis):
        from tech_connector.services.ollama_service import warm_ollama_model

        warm_settings = load_settings()
        warm_requested = str(
            (warm_settings.get("model") if args.use_router_model else args.model)
            or args.model
        ).replace("ollama:", "", 1)
        warm_model = _choose_installed_synthesis_model(
            warm_requested,
            get_installed_ollama_models(),
            model_tier="standard",
        )
        print(f"[prompt-smoke] Pre-warming local model {warm_model}.", flush=True)
        warmed = warm_ollama_model(
            warm_model,
            ollama_keep_alive(warm_settings),
            timeout_seconds=min(20.0, max(5.0, float(args.timeout))),
        )
        if not warmed:
            print(
                "[prompt-smoke] Model warm-up did not complete; continuing with "
                "bounded per-request activation.",
                flush=True,
            )
    print(
        f"[prompt-smoke] Starting {total_runs} case run(s) with model={args.model}; "
        "completed cases are checkpointed immediately.",
        flush=True,
    )
    for run_index in range(1, max(1, int(args.repeat or 1)) + 1):
        for case in cases:
            print(
                f"[prompt-smoke] Running {len(results) + 1}/{total_runs}: {case.id}",
                flush=True,
            )
            result = run_prompt(
                    case,
                    run_index=run_index,
                    active_path=args.active_path,
                    active_line=args.active_line,
                    selection_start_line=args.selection_start_line,
                    selection_end_line=args.selection_end_line,
                    project_root=args.project_root,
                    model=args.model,
                    force_ollama=bool(args.force_ollama or args.require_synthesis),
                    use_router_model=bool(args.use_router_model),
                    timeout=args.timeout,
                )
            results.append(result)
            try:
                _write_incremental_reports(
                    results, jsonl_path=jsonl_path, summary_path=summary_path,
                )
            except Exception as exc:
                print(f"[prompt-smoke] Could not checkpoint reports: {exc}", file=sys.stderr, flush=True)
            print(
                f"[prompt-smoke] Completed {len(results)}/{total_runs}: {case.id} "
                f"status={'PASS' if result.passed else 'FAIL'} total={result.total_ms}ms",
                flush=True,
            )

    summary = summarize_results(results)

    for result in results:
        print("=" * 88)
        status = "PASS" if result.passed else "FAIL"
        print(f"[{status}] {result.case_id} run={result.run_index}: {result.prompt}")
        print(
            f"suite={result.suite} llm_mode={result.llm_mode} route={result.route} "
            f"exec={result.execution_route} provider={result.provider} "
            f"deterministic={result.deterministic_ms}ms prompt_build={result.prompt_build_ms}ms "
            f"first_token={result.ollama_first_token_ms}ms ollama={result.ollama_ms}ms "
            f"total={result.total_ms}ms model={result.ollama_model or '-'}"
        )
        print(f"action={result.deterministic_action} label={result.deterministic_label} usability={result.usability} notes={','.join(result.notes) or '-'}")
        if result.planned_path:
            print("planned_path=" + " -> ".join(result.planned_path))
        if result.target_paths:
            print("target_paths:")
            for path in result.target_paths[:8]:
                print(f"  - {path}")
        if result.failures:
            print("failures=" + ", ".join(result.failures))
        print(result.output_excerpt)
    print("=" * 88)
    print(
        f"SUMMARY count={summary['count']} passed={summary['passed']} failed={summary['failed']} "
        f"det_avg={summary['deterministic_ms']['avg']}ms det_p95={summary['deterministic_ms']['p95']}ms "
        f"first_token_avg={summary['first_token_ms']['avg']}ms first_token_p95={summary['first_token_ms']['p95']}ms "
        f"ollama_avg={summary['ollama_ms']['avg']}ms ollama_p95={summary['ollama_ms']['p95']}ms "
        f"total_avg={summary['total_ms']['avg']}ms total_p95={summary['total_ms']['p95']}ms"
    )
    for suite, suite_summary in summary.get("suites", {}).items():
        print(
            f"SUITE {suite}: count={suite_summary['count']} passed={suite_summary['passed']} "
            f"failed={suite_summary['failed']} det_avg={suite_summary['deterministic_ms']['avg']}ms "
            f"first_token_avg={suite_summary['first_token_ms']['avg']}ms "
            f"ollama_avg={suite_summary['ollama_ms']['avg']}ms total_avg={suite_summary['total_ms']['avg']}ms"
        )
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
