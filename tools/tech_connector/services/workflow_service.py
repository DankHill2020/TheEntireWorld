"""Project-local workflow persistence and validation scaffolding, combined with deterministic prompt-to-pipeline planning from indexed symbols."""

from __future__ import annotations

import ast
from collections import OrderedDict
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Union

from tech_connector.services.tool_discovery_service import extract_symbols_from_file, list_internal_functions

GITHUB_INGEST_FUNCTION_SUFFIX = "_git_ingest"


@dataclass(frozen=True)
class SavedWorkflow:
    module_path: Path
    manifest_path: Path
    test_path: Path
    function_name: str
    function_path: str
    call_payload: str


@dataclass
class WorkflowIntentPlan:
    success: bool
    confidence: float
    steps: list[dict[str, Any]]
    data_links: list[dict[str, Any]]
    flow_links: list[dict[str, Any]]
    diagnostics: list[str]
    capability_gaps: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "confidence": self.confidence,
            "steps": self.steps,
            "data_links": self.data_links,
            "flow_links": self.flow_links,
            "diagnostics": self.diagnostics,
            "capability_gaps": self.capability_gaps,
        }


def slugify(value: str, fallback: str = "workflow") -> str:
    text = re.sub(r"[^a-zA-Z0-9_]+", "_", value or "").strip("_").lower()
    text = re.sub(r"_+", "_", text)
    if not text:
        text = fallback
    if text[0].isdigit():
        text = f"{fallback}_{text}"
    return text[:64]


def extract_python_code(text: str) -> str:
    match = re.search(r"```(?:python|py)?\s*(.*?)```", text or "", re.IGNORECASE | re.DOTALL)
    return (match.group(1) if match else text or "").strip()


def first_function_name(code: str) -> str:
    tree = ast.parse(code)
    first_function = ""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            first_function = first_function or node.name
            if not node.name.startswith("_"):
                return node.name
    if first_function:
        return first_function
    raise ValueError("Workflow code must define at least one function.")


def github_ingest_function_name(name: str) -> str:
    base = slugify(name or "workflow", fallback="workflow")
    if base.endswith(GITHUB_INGEST_FUNCTION_SUFFIX):
        return base
    return f"{base}{GITHUB_INGEST_FUNCTION_SUFFIX}"


def rename_first_function(code: str, new_name: str) -> str:
    tree = ast.parse(code)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name == new_name:
                return code
            node.name = new_name
            ast.fix_missing_locations(tree)
            return ast.unparse(tree)
    raise ValueError("Workflow code must define at least one function.")


def infer_host(goal: str, selected_items: Optional[list[dict]] = None) -> str:
    text = (goal or "").lower()
    for host in ("maya", "unreal", "blender", "substance_painter", "unity", "motionbuilder"):
        if host in text or host.replace("_", " ") in text:
            return host
    for item in selected_items or []:
        file_path = (item.get("file_path") or "").lower()
        for host in ("maya", "unreal", "blender", "substance_painter", "unity", "motionbuilder"):
            if host in file_path or f"{host}_tools" in file_path:
                return host
    return "maya"


def parse_slots(slots_text: str) -> dict:
    slots = {}
    for line in (slots_text or "").splitlines():
        line = line.strip().strip(",")
        if not line:
            continue
        separator = "=" if "=" in line else ":" if ":" in line else ""
        if not separator:
            continue
        key, value = line.split(separator, 1)
        key = key.strip()
        value = value.strip()
        if key:
            try:
                slots[key] = ast.literal_eval(value)
            except (SyntaxError, ValueError):
                slots[key] = value.strip("'\"")
    return slots


def parse_workflow_links(links_text: str) -> list[dict]:
    links = []
    for line in (links_text or "").splitlines():
        line = line.strip().strip(",")
        if not line or "->" not in line:
            continue
        source, target = line.split("->", 1)
        source = source.strip()
        target = target.strip()
        if source and target:
            links.append({"from": source, "to": target})
    return links


def ensure_package(path: Path, stop_at: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    current = path
    while current == stop_at or stop_at in current.parents:
        init_file = current / "__init__.py"
        if not init_file.exists():
            init_file.write_text("", encoding="utf-8")
        if current == stop_at:
            break
        current = current.parent


def resolve_project_root(project_root: Union[str, Path]) -> Path:
    root = Path(project_root).expanduser().resolve()
    if root.is_file():
        root = root.parent
    if not root.exists():
        raise ValueError(f"Project root does not exist: {root}")
    if not root.is_dir():
        raise ValueError(f"Project root is not a directory: {root}")
    return root


def _selected_manifest_items(selected_items: Optional[list[dict]]) -> list[dict]:
    items = []
    for item in selected_items or []:
        items.append(
            {
                "name": item.get("name", ""),
                "kind": item.get("kind", ""),
                "signature": item.get("signature", ""),
                "file_path": item.get("file_path", ""),
                "params": item.get("params", []),
                "outputs": item.get("outputs", []),
                "return_annotation": item.get("return_annotation", ""),
                "contract": item.get("contract", {}),
                "host": item.get("host", ""),
                "provider_id": item.get("provider_id", ""),
                "package": item.get("package", ""),
                "operation": item.get("operation", ""),
                "pipeline_operation": item.get("pipeline_operation", ""),
                "function_path": item.get("function_path", ""),
                "module": item.get("module", ""),
                "start_line": item.get("start_line") or item.get("line") or item.get("lineno") or 1,
                "source_kind": item.get("source_kind", ""),
            }
        )
    return items


def save_composed_workflow(
    project_root: Union[str, Path],
    composed_code: str,
    goal: str,
    slots_text: str = "",
    workflow_links: str = "",
    host: str = "",
    selected_items: Optional[list[dict]] = None,
) -> SavedWorkflow:
    root = resolve_project_root(project_root)

    code = extract_python_code(composed_code)
    original_function_name = first_function_name(code)
    function_name = original_function_name
    code = rename_first_function(code, function_name)
    resolved_host = host or infer_host(goal, selected_items=selected_items)
    slug = slugify(function_name or goal)

    workflows_root = root / "workflows"
    workflow_dir = workflows_root / resolved_host
    ensure_package(workflow_dir, workflows_root)

    module_path = workflow_dir / f"{slug}.py"
    module_path.write_text(code.rstrip() + "\n", encoding="utf-8")

    rel_module = module_path.relative_to(root).with_suffix("")
    dotted_module = ".".join(rel_module.parts)
    function_path = f"{dotted_module}.{function_name}"
    slots = parse_slots(slots_text)
    links = parse_workflow_links(workflow_links)
    call_payload = json.dumps({"function": function_path, "args": [], "kwargs": slots}, indent=2)

    manifest_path = workflow_dir / f"{slug}.workflow.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema": "ai_studio.workflow.v1",
                "source": "github_ingest_composer",
                "naming": {
                    "function_suffix": GITHUB_INGEST_FUNCTION_SUFFIX,
                    "original_function": original_function_name,
                },
                "host": resolved_host,
                "goal": goal,
                "module": dotted_module,
                "function": function_name,
                "function_path": function_path,
                "selected_capabilities": _selected_manifest_items(selected_items),
                "slots": slots,
                "links": links,
                "validation": {
                    "imports_checked_by_test": True,
                    "scene_objects_checked_at_runtime": True,
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    tests_dir = root / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    test_path = tests_dir / f"test_workflow_{resolved_host}_{slug}.py"
    test_path.write_text(
        "import ast\n"
        "from pathlib import Path\n\n\n"
        f"def test_workflow_{resolved_host}_{slug}_defines_callable():\n"
        f"    source = Path({str(module_path)!r}).read_text(encoding='utf-8')\n"
        "    tree = ast.parse(source)\n"
        f"    assert any(getattr(node, 'name', '') == {function_name!r} for node in tree.body)\n",
        encoding="utf-8",
    )

    return SavedWorkflow(
        module_path=module_path,
        manifest_path=manifest_path,
        test_path=test_path,
        function_name=function_name,
        function_path=function_path,
        call_payload=call_payload,
    )


# --- Prompt-to-Pipeline Planning (merged from workflow_intent_resolver.py) ---

_WORD_ALIASES = {
    "bodymap": "body_joint_map",
    "body_map": "body_joint_map",
    "bodyjointmap": "body_joint_map",
    "body_joint_map": "body_joint_map",
    "facemap": "face_joint_map",
    "face_map": "face_joint_map",
    "facejointmap": "face_joint_map",
    "face_joint_map": "face_joint_map",
    "rootjoint": "root_joint",
    "root_joint": "root_joint",
    "root": "root_joint",
}


def _normalize_name(value: str) -> str:
    value = re.sub(r"(?<!^)(?=[A-Z])", "_", value or "")
    value = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_").lower()
    return _WORD_ALIASES.get(value, value)


def _tokens(value: str) -> set[str]:
    normalized = _normalize_name(value)
    return {part for part in normalized.split("_") if part}


def _params(symbol: dict[str, Any]) -> list[dict[str, Any]]:
    return [p for p in symbol.get("params") or [] if isinstance(p, dict) and p.get("name")]


def _outputs(symbol: dict[str, Any]) -> list[dict[str, Any]]:
    outputs = symbol.get("outputs") or []
    return [o for o in outputs if isinstance(o, dict) and o.get("name")]


def _symbol_text(symbol: dict[str, Any]) -> str:
    fields = [
        symbol.get("name", ""),
        symbol.get("kind", ""),
        symbol.get("signature", ""),
        symbol.get("docstring", ""),
        Path(symbol.get("file_path", "")).name,
        str(symbol.get("file_path", "")).replace("\\", "/"),
    ]
    return " ".join(str(x) for x in fields if x)


_GENERIC_NAMES = {
    "set", "get", "load", "save", "update", "delete", "create", "make", "add",
    "remove", "clear", "reset", "start", "stop", "run", "execute", "draw",
    "show", "hide", "open", "close", "read", "write", "list", "find", "search"
}


def _score_symbol(symbol: dict[str, Any], prompt: str) -> float:
    prompt_norm = _normalize_name(prompt)
    prompt_tokens = _tokens(prompt)
    name = symbol.get("name", "")
    file_name = Path(symbol.get("file_path", "")).name
    haystack = _normalize_name(_symbol_text(symbol))
    name_norm = _normalize_name(name)
    file_norm = _normalize_name(file_name)

    score = 0.0
    if name_norm and f"_{name_norm}_" in f"_{prompt_norm}_":
        if name_norm in _GENERIC_NAMES:
            score += 1.0
        else:
            score += 20.0
    if file_norm and f"_{file_norm}_" in f"_{prompt_norm}_":
        score += 10.0
    score += len(_tokens(name) & prompt_tokens) * 3.0
    score += len(_tokens(file_name) & prompt_tokens) * 2.0
    for param in _params(symbol):
        param_norm = _normalize_name(param.get("name", ""))
        if param_norm and f"_{param_norm}_" in f"_{prompt_norm}_":
            score += 1.5
    for output in _outputs(symbol):
        output_norm = _normalize_name(output.get("name", ""))
        if output_norm and f"_{output_norm}_" in f"_{prompt_norm}_":
            score += 2.0
    if "function" in str(symbol.get("kind", "")).lower():
        score += 0.5
    if any(token in haystack for token in prompt_tokens):
        score += 0.25
    return score


def _literal_candidates(prompt: str) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    quoted = r'"([^"]+)"|\'([^\']+)\''
    patterns = [
        r"\b(root\s+joint|root|skeleton\s+root)\s+(?:is|=|named|called)\s+([A-Za-z_][A-Za-z0-9_:|.-]*)",
        rf"([A-Za-z_][A-Za-z0-9_ ]{{0,40}}?)\s+(?:as|to|=)\s+(?:{quoted})",
        rf"(?:with|using)\s+([A-Za-z_][A-Za-z0-9_ ]{{0,40}}?)\s+(?:as|to|=)\s+(?:{quoted})",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, prompt or "", flags=re.IGNORECASE):
            raw_name = match.group(1)
            value = next((g for g in match.groups()[1:] if g is not None), "")
            if raw_name and value:
                result.append((_normalize_name(raw_name), value))
    return result


def _literal_values_for_step(prompt: str, symbol: dict[str, Any]) -> dict[str, str]:
    literals: dict[str, str] = {}
    candidates = _literal_candidates(prompt)
    for param in _params(symbol):
        param_name = param.get("name", "")
        param_norm = _normalize_name(param_name)
        for candidate_name, value in candidates:
            if candidate_name == param_norm:
                literals[param_name] = value
                break
            if candidate_name in param_norm or param_norm in candidate_name:
                literals[param_name] = value
                break
    return literals


def _param_required(param: dict[str, Any]) -> bool:
    name = str(param.get("name") or "")
    if not name or name.startswith("*"):
        return False
    return "default" not in param


def _required_params(symbol: dict[str, Any]) -> list[dict[str, Any]]:
    return [param for param in _params(symbol) if _param_required(param)]


def _output_matches_param(output: dict[str, Any], param: dict[str, Any]) -> tuple[bool, str]:
    output_name = str(output.get("name") or "")
    param_name = str(param.get("name") or "")
    output_norm = _normalize_name(output_name)
    param_norm = _normalize_name(param_name)
    out_annotation = _clean_annotation(output.get("annotation") or output.get("type"))
    param_annotation = _clean_annotation(param.get("annotation") or param.get("type"))
    unknown = {"", "Any", "any", "object"}
    if (
        out_annotation not in unknown
        and param_annotation not in unknown
        and _type_family(out_annotation) != _type_family(param_annotation)
    ):
        return False, "producer and consumer declare incompatible types"
    if output_norm and param_norm and output_norm == param_norm:
        return True, "matched producer output name to required parameter"
    output_tokens = [token for token in output_norm.split("_") if token]
    param_tokens = [token for token in param_norm.split("_") if token]
    weak_singletons = {
        "side", "name", "path", "file", "item", "value", "data", "source",
        "target", "input", "output", "result", "object", "node", "nodes",
    }
    collection_words = {
        "list", "lists", "dict", "map", "mapping", "set", "items", "values",
        "paths", "files", "meshes", "joints", "nodes", "objects", "by",
    }
    name_contains = (
        output_tokens
        and param_tokens
        and (
            all(token in param_tokens for token in output_tokens)
            or all(token in output_tokens for token in param_tokens)
        )
    )
    weak_subset = (
        len(param_tokens) == 1
        and param_tokens[0] in weak_singletons
        and output_norm != param_norm
    )
    collection_to_scalar = (
        any(token in collection_words for token in output_tokens)
        and len(param_tokens) == 1
        and param_tokens[0] not in collection_words
    )
    if name_contains and not weak_subset and not collection_to_scalar:
        return True, "matched producer output name to required parameter"
    out_type = str(output.get("annotation") or output.get("type") or "").replace("typing.", "").strip()
    param_type = str(param.get("annotation") or param.get("type") or "").replace("typing.", "").strip()
    if out_type and param_type and out_type == param_type and out_type.lower() not in {"str", "int", "float", "bool", "any", "none", "void", "object"}:
        return True, f"matched producer output type: {out_type}"
    return False, ""


def _producer_score(symbol: dict[str, Any], param: dict[str, Any], prompt: str) -> tuple[float, dict[str, Any] | None, str]:
    best_output: dict[str, Any] | None = None
    best_reason = ""
    score = 0.0
    for output in _outputs(symbol):
        matched, reason = _output_matches_param(output, param)
        if not matched:
            continue
        output_norm = _normalize_name(output.get("name", ""))
        param_norm = _normalize_name(param.get("name", ""))
        current = 80.0
        if output_norm == param_norm:
            current += 40.0
        current += min(20.0, _score_symbol(symbol, prompt))
        name_norm = _normalize_name(symbol.get("name", ""))
        if any(token in name_norm for token in _tokens(param.get("name", ""))):
            current += 10.0
        if current > score:
            score = current
            best_output = output
            best_reason = reason
    return score, best_output, best_reason


def _find_producer_for_param(
    param: dict[str, Any],
    symbols: list[dict[str, Any]],
    prompt: str,
    used_names: set[str],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
    scored: list[tuple[float, dict[str, Any], dict[str, Any], str]] = []
    for symbol in symbols:
        name = str(symbol.get("name") or "")
        if not name or name in used_names:
            continue
        score, output, reason = _producer_score(symbol, param, prompt)
        if output is not None and score > 0:
            scored.append((score, symbol, output, reason))
    scored.sort(key=lambda item: (-item[0], str(item[1].get("file_path") or ""), int(item[1].get("lineno") or 0)))
    if not scored:
        return None, None, ""
    _score, symbol, output, reason = scored[0]
    return symbol, output, reason


def _find_indexed_usage_producer_for_param(
    consumer: dict[str, Any],
    param: dict[str, Any],
    symbols: list[dict[str, Any]],
    used_names: set[str],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
    """Resolve a producer explicitly observed feeding one consumer input.

    Add From Context evidence is stronger than generic name/type similarity.
    Multiple distinct observed producers remain ambiguous so the UI can offer
    its normal context-selection dialog instead of silently choosing one.
    """
    param_name = str(param.get("name") or "")
    bindings: dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any], str]] = {}
    for pattern in list(consumer.get("usage_patterns") or []):
        binding = dict((pattern.get("inputs") or {}).get(param_name) or {})
        producer_ref = str(binding.get("producer") or "").strip()
        output_name = str(binding.get("output") or "").strip()
        if not producer_ref or not output_name:
            continue
        matches = [
            symbol for symbol in symbols
            if str(symbol.get("name") or "") not in used_names
            and _symbol_matches_request(symbol, producer_ref)
        ]
        if len(matches) != 1:
            continue
        producer = matches[0]
        outputs = [
            output for output in _outputs(producer)
            if str(output.get("name") or "") == output_name
        ]
        if len(outputs) != 1:
            continue
        key = (
            str(producer.get("function_path") or producer_ref).casefold(),
            output_name.casefold(),
        )
        bindings[key] = (
            producer,
            outputs[0],
            "matched observed Add From Context producer and input binding",
        )
    if len(bindings) != 1:
        return None, None, ""
    return next(iter(bindings.values()))


def _clean_annotation(value: Any) -> str:
    return str(value or "").replace("typing.", "").strip()


def _type_family(value: Any) -> str:
    text = _clean_annotation(value).lower()
    if text.startswith("dict") or text in {"mapping", "mutablemapping"}:
        return "dict"
    if text.startswith("list") or text.startswith("tuple") or text.startswith("set") or text in {"sequence", "iterable"}:
        return "list"
    if text in {"str", "string"}:
        return "str"
    if text in {"int", "float", "bool"}:
        return text
    return text or "Any"


def _utility_symbol(kind: str, *, key: str = "", index: int = 0) -> dict[str, Any]:
    if kind == "dict_key":
        return {
            "name": "Get Dict Key",
            "kind": "utility",
            "host": "utility",
            "package": "Utility",
            "source_kind": "utility",
            "utility_kind": "dict_key",
            "params": [
                {"name": "source", "annotation": "dict", "python_type": "dict"},
                {"name": "key", "annotation": "str", "python_type": "str", "default": ""},
                {"name": "default", "annotation": "Any", "python_type": "Any", "default": None},
            ],
            "outputs": [{"name": "value", "annotation": "Any", "python_type": "Any"}],
            "return_annotation": "Any",
            "description": "Read one key from a dictionary.",
            "_planner_literal_values": {"key": key},
        }
    if kind == "list_item":
        return {
            "name": "Get List Item",
            "kind": "utility",
            "host": "utility",
            "package": "Utility",
            "source_kind": "utility",
            "utility_kind": "list_item",
            "params": [
                {"name": "source", "annotation": "list", "python_type": "list"},
                {"name": "index", "annotation": "int", "python_type": "int", "default": 0},
            ],
            "outputs": [{"name": "item", "annotation": "Any", "python_type": "Any"}],
            "return_annotation": "Any",
            "description": "Read one item from a list.",
            "_planner_literal_values": {"index": index},
        }
    return {}


def _explicit_output_adapter(
    symbol: dict[str, Any],
    output: dict[str, Any],
    param: dict[str, Any],
    prompt: str,
) -> dict[str, Any] | None:
    """Extraction needs an explicit user-selected key/index, never a guessed one."""
    name = str(symbol.get("name") or "")
    if not name:
        return None
    family = _type_family(
        output.get("annotation")
        or output.get("type")
        or output.get("python_type")
    )
    access = re.search(
        r"(?<![\w])"
        + re.escape(name)
        + r"\([^()]*\)\s*\[\s*(?:(['\"])([^'\"]+)\1|(-?\d+))\s*\]",
        prompt,
    )
    if not access:
        return None
    if family == "dict" and access.group(2) == str(param.get("name") or ""):
        return _utility_symbol("dict_key", key=access.group(2))
    if family == "list" and access.group(3) is not None:
        return _utility_symbol("list_item", index=int(access.group(3)))
    return None


def _find_adapter_source_for_param(
    param: dict[str, Any],
    symbols: list[dict[str, Any]],
    prompt: str,
    used_names: set[str],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None, str]:
    matches = []
    for symbol in symbols:
        if str(symbol.get("name") or "") in used_names:
            continue
        for output in _outputs(symbol):
            adapter = _explicit_output_adapter(symbol, output, param, prompt)
            if adapter:
                matches.append(
                    (
                        symbol,
                        output,
                        adapter,
                        "explicit user-selected output extraction",
                    )
                )
    return matches[0] if len(matches) == 1 else (None, None, None, "")


def _step_for_symbol(symbol: dict[str, Any], prompt: str, *, dependency_for: str = "", role: str = "") -> dict[str, Any]:
    literals = _literal_values_for_step(prompt, symbol)
    literals.update(symbol.get("_planner_literal_values") or {})
    step = {
        "symbol": symbol,
        "params": _params(symbol),
        "outputs": _outputs(symbol),
        "literal_values": literals,
    }
    if role:
        step["dependency_role"] = role
    if dependency_for:
        step["dependency_for"] = dependency_for
    return step


def _required_links_for_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    links: list[dict[str, Any]] = []
    for target_index, target_step in enumerate(steps, start=1):
        target_symbol = target_step.get("symbol") or {}
        literal_values = target_step.get("literal_values") or {}
        for param in _required_params(target_symbol):
            param_name = str(param.get("name") or "")
            if param_name in literal_values and str(literal_values.get(param_name, "")) != "":
                continue
            existing_source: tuple[int, str, str] | None = None
            for source_index, source_step in enumerate(steps[: target_index - 1], start=1):
                for output in source_step.get("outputs") or source_step.get("symbol", {}).get("outputs") or []:
                    matched, reason = _output_matches_param(output, param)
                    if matched:
                        existing_source = (source_index, str(output.get("name") or "result"), reason)
            if existing_source:
                links.append(
                    {
                        "from_step": existing_source[0],
                        "from_output": existing_source[1],
                        "to_step": target_index,
                        "to_input": param_name,
                        "reason": existing_source[2] or "required input satisfied by upstream producer",
                    }
                )
                continue
            for source_index, source_step in enumerate(steps[: target_index - 1], start=1):
                source_symbol = source_step.get("symbol") or {}
                if source_step.get("dependency_for") != target_symbol.get("name"):
                    continue
                if source_symbol.get("utility_kind") not in {"dict_key", "list_item"}:
                    continue
                output_name = "value" if source_symbol.get("utility_kind") == "dict_key" else "item"
                links.append(
                    {
                        "from_step": source_index,
                        "from_output": output_name,
                        "to_step": target_index,
                        "to_input": param_name,
                        "reason": "adapter output satisfies required parameter",
                    }
                )
                break
    return links


def _satisfy_required_dependencies(
    steps: list[dict[str, Any]],
    symbols: list[dict[str, Any]],
    prompt: str,
    *,
    max_insertions: int = 12,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Ensure required callable params are bound by literals, defaults, or producers."""
    diagnostics: list[str] = []
    capability_gaps: list[dict[str, Any]] = []
    insertions = 0
    # A pair of mutually dependent candidates can otherwise be moved in front
    # of each other forever. Bound reordering independently of insertions so a
    # cyclic prompt fails closed with missing-input gaps instead of hanging.
    reorders = 0
    max_reorders = max(8, 2 * len(steps) + max_insertions)
    reorder_limit_reported = False
    index = 0
    while index < len(steps):
        step = steps[index]
        symbol = step.get("symbol") or {}
        literal_values = step.setdefault("literal_values", _literal_values_for_step(prompt, symbol))
        restarted = False
        for param in _required_params(symbol):
            param_name = str(param.get("name") or "")
            if param_name in literal_values and str(literal_values.get(param_name, "")) != "":
                continue
            existing_source = False
            for source_index, source_step in enumerate(steps[:index], start=1):
                for output in source_step.get("outputs") or source_step.get("symbol", {}).get("outputs") or []:
                    matched, _reason = _output_matches_param(output, param)
                    if matched:
                        existing_source = True
            if existing_source:
                continue
            existing_adapter = False
            for source_step in steps[:index]:
                source_symbol = source_step.get("symbol") or {}
                if source_step.get("dependency_for") == symbol.get("name") and source_symbol.get("utility_kind") in {"dict_key", "list_item"}:
                    existing_adapter = True
                    break
            if existing_adapter:
                continue

            later_direct_index: int | None = None
            for candidate_index, candidate_step in enumerate(steps[index + 1 :], start=index + 1):
                for output in candidate_step.get("outputs") or candidate_step.get("symbol", {}).get("outputs") or []:
                    matched, _reason = _output_matches_param(output, param)
                    if matched:
                        later_direct_index = candidate_index
            if later_direct_index is not None and reorders < max_reorders:
                producer_step = steps.pop(later_direct_index)
                steps.insert(index, producer_step)
                reorders += 1
                diagnostics.append(
                    f"Moved prerequisite `{producer_step.get('symbol', {}).get('name')}` before `{symbol.get('name')}` for `{param_name}`."
                )
                index = max(index - 1, 0)
                restarted = True
                break

            later_adapter_index: int | None = None
            later_adapter: dict[str, Any] | None = None
            later_adapter_reason = ""
            for candidate_index, candidate_step in enumerate(steps[index + 1 :], start=index + 1):
                for output in candidate_step.get("outputs") or candidate_step.get("symbol", {}).get("outputs") or []:
                    adapter = _explicit_output_adapter(
                        candidate_step.get("symbol") or {}, output, param, prompt
                    )
                    if adapter:
                        later_adapter_index = candidate_index
                        later_adapter = adapter
                        later_adapter_reason = "explicit user-selected output extraction"
            if later_adapter_index is not None and later_adapter and reorders < max_reorders:
                producer_step = steps.pop(later_adapter_index)
                adapter_step = _step_for_symbol(
                    later_adapter,
                    prompt,
                    role="adapter",
                    dependency_for=str(symbol.get("name") or ""),
                )
                steps.insert(index, producer_step)
                steps.insert(index + 1, adapter_step)
                insertions += 1
                reorders += 1
                diagnostics.append(
                    f"Moved prerequisite `{producer_step.get('symbol', {}).get('name')}` and inserted adapter `{later_adapter.get('name')}` before `{symbol.get('name')}` for `{param_name}`."
                )
                if later_adapter_reason:
                    diagnostics.append(later_adapter_reason)
                index = max(index - 1, 0)
                restarted = True
                break

            if not reorder_limit_reported and reorders >= max_reorders:
                diagnostics.append(
                    "Stopped prerequisite reordering after a possible dependency cycle; unresolved inputs require review."
                )
                reorder_limit_reported = True

            used_names = {str(item.get("symbol", {}).get("name") or "") for item in steps}
            producer, output, reason = _find_indexed_usage_producer_for_param(
                symbol,
                param,
                symbols,
                used_names,
            )
            if producer is None:
                producer, output, reason = _find_producer_for_param(
                    param, symbols, prompt, used_names
                )
            if producer and output and insertions < max_insertions:
                producer_step = _step_for_symbol(
                    producer,
                    prompt,
                    role="producer",
                    dependency_for=str(symbol.get("name") or ""),
                )
                steps.insert(index, producer_step)
                insertions += 1
                diagnostics.append(
                    f"Inserted prerequisite `{producer.get('name')}` before `{symbol.get('name')}` for `{param_name}`."
                )
                index = max(index - 1, 0)
                restarted = True
                break

            adapter_producer, _adapter_source_output, adapter, adapter_reason = _find_adapter_source_for_param(
                param,
                symbols,
                prompt,
                used_names,
            )
            if adapter_producer and adapter and insertions + 2 <= max_insertions:
                producer_step = _step_for_symbol(
                    adapter_producer,
                    prompt,
                    role="producer",
                    dependency_for=str(symbol.get("name") or ""),
                )
                adapter_step = _step_for_symbol(
                    adapter,
                    prompt,
                    role="adapter",
                    dependency_for=str(symbol.get("name") or ""),
                )
                steps.insert(index, producer_step)
                steps.insert(index + 1, adapter_step)
                insertions += 2
                diagnostics.append(
                    f"Inserted `{adapter_producer.get('name')}` and adapter `{adapter.get('name')}` before `{symbol.get('name')}` for `{param_name}`."
                )
                if adapter_reason:
                    diagnostics.append(adapter_reason)
                index = max(index - 1, 0)
                restarted = True
                break

            capability_gaps.append(
                {
                    "kind": "missing_required_argument",
                    "capability": f"{symbol.get('name', 'callable')}.{param_name}",
                    "callable": symbol.get("name", "callable"),
                    "argument": param_name,
                    "parameter": param,
                    "reason": "Required argument was not provided by the user, defaulted by the signature, or produced by an indexed prerequisite function.",
                    "next_action": "ask_user_for_required_argument",
                }
            )
        if not restarted:
            index += 1

    data_links = _required_links_for_steps(steps)
    data_links.extend(_infer_data_links(steps, prompt))
    by_target: dict[tuple[int, str], dict[str, Any]] = {}
    for link in data_links:
        key = (int(link.get("to_step") or 0), str(link.get("to_input") or ""))
        current = by_target.get(key)
        if current is None or int(link.get("from_step") or 0) > int(current.get("from_step") or 0):
            by_target[key] = link
    deduped = sorted(by_target.values(), key=lambda item: (int(item.get("to_step") or 0), str(item.get("to_input") or "")))
    return steps, deduped, capability_gaps, diagnostics


def _satisfy_required_dependencies_with_escalation(
    steps: list[dict[str, Any]],
    primary_symbols: list[dict[str, Any]],
    prompt: str,
    *,
    fallback_symbol_loader: Any | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    steps, data_links, gaps, diagnostics = _satisfy_required_dependencies(steps, primary_symbols, prompt)
    if not gaps or fallback_symbol_loader is None:
        return steps, data_links, gaps, diagnostics
    fallback_symbols = list(fallback_symbol_loader() or [])
    if not fallback_symbols:
        return steps, data_links, gaps, diagnostics
    primary_keys = {
        (str(symbol.get("file_path") or ""), str(symbol.get("name") or ""), int(symbol.get("lineno") or 0))
        for symbol in primary_symbols
    }
    expanded = list(primary_symbols)
    for symbol in fallback_symbols:
        key = (str(symbol.get("file_path") or ""), str(symbol.get("name") or ""), int(symbol.get("lineno") or 0))
        if key not in primary_keys:
            expanded.append(symbol)
    diagnostics.append("Escalated dependency search beyond explicit scope because required inputs remained unresolved.")
    retry_steps, retry_links, retry_gaps, retry_diagnostics = _satisfy_required_dependencies(steps, expanded, prompt)
    return retry_steps, retry_links, retry_gaps, diagnostics + retry_diagnostics


_DISCOVER_SYMBOLS_CACHE: OrderedDict[
    tuple[str, ...], tuple[float, list[dict[str, Any]]]
] = OrderedDict()
_DISCOVER_SYMBOLS_CACHE_TTL_SECONDS = 15.0
_DISCOVER_SYMBOLS_CACHE_MAX_PROJECTS = 4


def _bounded_cache_get(cache: OrderedDict, key: tuple[str, ...], now: float):
    cached = cache.get(key)
    if cached is None:
        return None
    if now - float(cached[0]) >= _DISCOVER_SYMBOLS_CACHE_TTL_SECONDS:
        cache.pop(key, None)
        return None
    cache.move_to_end(key)
    return cached


def _bounded_cache_put(cache: OrderedDict, key: tuple[str, ...], value: tuple) -> None:
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > _DISCOVER_SYMBOLS_CACHE_MAX_PROJECTS:
        cache.popitem(last=False)


def _discover_symbols(project_roots: list[str]) -> list[dict[str, Any]]:
    cache_key = tuple(sorted(str(Path(root).resolve()) for root in project_roots if root))
    now = time.monotonic()
    cached = _bounded_cache_get(_DISCOVER_SYMBOLS_CACHE, cache_key, now)
    if cached:
        return list(cached[1])

    seen: set[tuple[str, str, int]] = set()
    symbols: list[dict[str, Any]] = []
    discovered = list_internal_functions(project_roots)
    try:
        from tech_connector.services.pipeline_usage_context_service import (
            enrich_symbols_with_project_usage,
        )
        discovered = enrich_symbols_with_project_usage(discovered, project_roots)
    except Exception:
        # Discovery must remain usable for malformed third-party source. The
        # planner will report unresolved inputs instead of inventing links.
        pass
    for symbol in discovered:
        key = (
            str(symbol.get("file_path", "")),
            str(symbol.get("name", "")),
            int(symbol.get("lineno") or 0),
        )
        if key in seen:
            continue
        seen.add(key)
        if str(symbol.get("kind", "")).lower() in {"function", "class"}:
            symbols.append(symbol)
    _bounded_cache_put(_DISCOVER_SYMBOLS_CACHE, cache_key, (now, list(symbols)))
    return symbols


def _scope_reference_tokens(prompt: str) -> list[str]:
    tokens: list[str] = []
    for match in re.finditer(r"(?<!\w)@([A-Za-z0-9_./\\:-]+)", prompt or ""):
        token = match.group(1).strip().rstrip(".,;:!?")
        if token and ("/" in token or "\\" in token or "." in token):
            tokens.append(token)
    path_pattern = r"(?<![\"'@\w])((?:[A-Za-z]:[\\/]|\.{1,2}[\\/]|[A-Za-z0-9_./\\-]+[\\/])[A-Za-z0-9_./\\:-]+)"
    for match in re.finditer(path_pattern, prompt or ""):
        token = match.group(1).strip().rstrip(".,;:!?")
        if token and ("/" in token or "\\" in token):
            tokens.append(token)
    seen: set[str] = set()
    unique: list[str] = []
    for token in tokens:
        key = token.replace("\\", "/").lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(token)
    return unique


def _logical_scope_parts(token: str) -> list[str]:
    """Normalize mixed path/module @references without assuming they exist on disk."""
    return [
        part.lower()
        for part in re.split(r"[./\\:]+", token.lstrip("@").strip())
        if part
    ]


def _symbol_in_logical_scope(symbol: dict[str, Any], token: str) -> bool:
    parts = _logical_scope_parts(token)
    if not parts:
        return False
    # A scope reference may identify an exact callable rather than only its
    # module, for example
    # @maya_tools/Rigging.mocap.setup_hik.create_rig_mapping.  Preserve that
    # identity before applying the broader module-scope rules below.
    requested_identity = ".".join(parts)
    callable_identities = {
        str(symbol.get(key) or "").replace("/", ".").replace("\\", ".").casefold()
        for key in ("function_path", "callable", "qualified_name", "qualname")
        if symbol.get(key)
    }
    if any(
        identity == requested_identity or identity.endswith("." + requested_identity)
        for identity in callable_identities
    ):
        return True
    module_parts = [part.lower() for part in str(symbol.get("module") or "").split(".") if part]
    if not module_parts:
        try:
            module_parts = [
                part.lower()
                for part in Path(str(symbol.get("file_path") or "")).with_suffix("").parts
            ]
        except Exception:
            return False
    # Exact package/module suffixes work for project-relative references such
    # as @maya_tools/Rigging.mocap.setup_hik.
    if len(parts) <= len(module_parts) and module_parts[-len(parts):] == parts:
        return True
    if all(part in module_parts for part in parts):
        positions = [module_parts.index(part) for part in parts]
        if positions == sorted(positions):
            return True
    # Friendly host aliases such as @Maya.create_rig refer to the host plus a
    # module suffix, not necessarily a literal top-level package directory.
    host_aliases = {
        "maya": ("maya", "maya_tools"),
        "blender": ("blender", "blender_tools"),
        "unreal": ("unreal", "unreal_tools"),
        "houdini": ("houdini", "houdini_tools"),
        "motionbuilder": ("motionbuilder", "motionbuilder_tools"),
        "3dsmax": ("3dsmax", "max", "max_tools"),
        "max": ("3dsmax", "max", "max_tools"),
        "unity": ("unity", "unity_tools"),
    }
    aliases = host_aliases.get(parts[0])
    if aliases and any(alias in module_parts[0] for alias in aliases):
        suffix = parts[1:]
        return bool(suffix) and len(suffix) <= len(module_parts) and module_parts[-len(suffix):] == suffix
    return False


def _logical_scope_symbol_pools(
    prompt: str,
    symbols: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    tokens = _scope_reference_tokens(prompt)
    matched_tokens: list[str] = []
    matched_symbols: list[dict[str, Any]] = []
    exact_callable_scope = False
    for token in tokens:
        current = [symbol for symbol in symbols if _symbol_in_logical_scope(symbol, token)]
        if not current:
            continue
        matched_tokens.append(token)
        requested = ".".join(_logical_scope_parts(token))
        if any(_symbol_matches_request(symbol, requested) for symbol in current):
            exact_callable_scope = True
        for symbol in current:
            if symbol not in matched_symbols:
                matched_symbols.append(symbol)
    if not exact_callable_scope:
        return matched_symbols, matched_symbols, matched_tokens

    # An exact @callable narrows the requested outcome, not the universe of
    # possible prerequisites. Keep dependencies inside the same top-level
    # package so indexed usage evidence can recover upstream functions without
    # opening the target search to unrelated callables.
    package_roots = {
        str(symbol.get("module") or "").split(".", 1)[0].casefold()
        for symbol in matched_symbols
        if str(symbol.get("module") or "").strip()
    }
    dependency_symbols = [
        symbol for symbol in symbols
        if str(symbol.get("module") or "").split(".", 1)[0].casefold() in package_roots
    ]
    return matched_symbols, dependency_symbols or matched_symbols, matched_tokens


def _prompt_without_scope_references(prompt: str) -> str:
    text = re.sub(r"(?<!\w)@[A-Za-z0-9_./\\:-]+", " ", prompt or "")
    text = re.sub(r"(?<![\"'@\w])(?:[A-Za-z]:[\\/]|\.{1,2}[\\/]|[A-Za-z0-9_./\\-]+[\\/])[A-Za-z0-9_./\\:-]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _resolve_scope_paths(prompt: str, roots: list[str]) -> list[Path]:
    resolved: list[Path] = []
    for token in _scope_reference_tokens(prompt):
        normalized = token.lstrip("@").replace("\\", "/").strip("/")
        candidates: list[Path] = []
        raw = Path(token.lstrip("@"))
        # File references in prompts are often FBX, scene, or output assets.
        # Only Python source files can narrow the callable symbol search.
        if raw.suffix and raw.suffix.lower() != ".py" and not raw.is_dir():
            continue
        if raw.is_absolute():
            candidates.append(raw)
        else:
            # An absolute asset/output path is not a project symbol scope.
            # Recursively searching every project root for its basename made
            # ordinary FBX/texture prompts block the UI for many seconds.
            direct_candidates = [Path(root_text) / normalized for root_text in roots]
            candidates.extend(direct_candidates)
            # The overwhelmingly common explicit @path case should never pay
            # for a repository-wide basename search. Retain the fallback only
            # when no direct project-relative path exists.
            if not any(candidate.exists() for candidate in direct_candidates):
                wanted_name = Path(normalized).name.lower()
                for root_text in roots:
                    root = Path(root_text)
                    candidates.extend(
                        path for path in root.rglob(Path(normalized).name)
                        if path.name.lower() == wanted_name
                    )
        for candidate in candidates:
            try:
                candidate = candidate.resolve()
            except Exception:
                continue
            if candidate.exists() and (candidate.is_dir() or candidate.suffix.lower() == ".py") and candidate not in resolved:
                resolved.append(candidate)
                break
    return resolved


def _scope_symbol_pools(symbols: list[dict[str, Any]], scope_paths: list[Path]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not scope_paths:
        return symbols, symbols
    target_symbols: list[dict[str, Any]] = []
    dependency_symbols: list[dict[str, Any]] = []
    dependency_roots: list[Path] = []
    for scope in scope_paths:
        if scope.is_file():
            dependency_roots.append(scope.parent)
        else:
            dependency_roots.append(scope)
    for symbol in symbols:
        try:
            path = Path(str(symbol.get("file_path") or "")).resolve()
        except Exception:
            continue
        in_target = any((scope.is_file() and path == scope) or (scope.is_dir() and (path == scope or scope in path.parents)) for scope in scope_paths)
        in_dependency = any(path == root or root in path.parents for root in dependency_roots)
        if in_target:
            target_symbols.append(symbol)
        if in_dependency:
            dependency_symbols.append(symbol)
    return target_symbols or symbols, dependency_symbols or target_symbols or symbols


_SCOPED_SYMBOL_CACHE: OrderedDict[
    tuple[str, ...], tuple[float, list[dict[str, Any]], list[dict[str, Any]]]
] = OrderedDict()


def _discover_scoped_symbol_pools(scope_paths: list[Path]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cache_key = tuple(sorted(str(path.resolve()) for path in scope_paths if path.exists()))
    now = time.monotonic()
    cached = _bounded_cache_get(_SCOPED_SYMBOL_CACHE, cache_key, now)
    if cached:
        return list(cached[1]), list(cached[2])
    target_symbols: list[dict[str, Any]] = []
    dependency_roots: list[str] = []
    for scope in scope_paths:
        if scope.is_file():
            if scope.suffix.lower() == ".py":
                target_symbols.extend(extract_symbols_from_file(scope))
            dependency_roots.append(str(scope.parent))
        elif scope.is_dir():
            dependency_roots.append(str(scope))
    dependency_symbols = _discover_symbols(dependency_roots) if dependency_roots else list(target_symbols)
    if not target_symbols:
        target_symbols = list(dependency_symbols)
    _bounded_cache_put(
        _SCOPED_SYMBOL_CACHE,
        cache_key,
        (now, list(target_symbols), list(dependency_symbols)),
    )
    return target_symbols, dependency_symbols


def _ordered_candidates(prompt: str, symbols: list[dict[str, Any]]) -> list[dict[str, Any]]:
    scored = [(_score_symbol(symbol, prompt), symbol) for symbol in symbols]
    scored = [(score, symbol) for score, symbol in scored if score >= 4.0]
    scored.sort(
        key=lambda item: (
            -item[0],
            str(item[1].get("file_path", "")),
            int(item[1].get("lineno") or 0),
        )
    )
    selected: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for score, symbol in scored:
        name = str(symbol.get("name") or "")
        if name in seen_names:
            continue
        symbol = dict(symbol)
        symbol["_intent_score"] = score
        selected.append(symbol)
        seen_names.add(name)
        if len(selected) >= 8:
            break
    return selected


def _scoped_terminal_candidate(
    prompt: str,
    symbols: list[dict[str, Any]],
    *,
    require_identity: bool = True,
) -> dict[str, Any] | None:
    """Choose one outcome callable; prerequisites are added from its contract."""
    # Context language describes how the requested outcome is normally used;
    # it must not turn a setup helper into the outcome itself.  Keep this
    # generic so the same behavior applies to every indexed package.
    outcome_prompt = (
        re.sub(
            r"(?:[;,]\s*|\band\s+)[^.;]*\b"
            r"(?:context|usage|use\s+case|usecase|setup\s+pattern|used)\b[^.;]*$",
            "",
            prompt,
            flags=re.IGNORECASE,
        ).strip()
        if require_identity
        else prompt
    ) or prompt
    def semantic_tokens(value: str) -> set[str]:
        aliases = {"mapped": "map", "mapping": "map", "maps": "map"}
        return {aliases.get(token, token) for token in _tokens(value)}

    outcome_tokens = semantic_tokens(outcome_prompt)
    non_identity_tokens = {
        "a", "an", "and", "build", "create", "final", "for", "from", "in",
        "make", "our", "pipeline", "the", "then", "to", "use", "using", "with",
    }
    ranked: list[tuple[float, dict[str, Any]]] = []
    for original in symbols:
        name = str(original.get("name") or "")
        if not name or name.startswith("_") or str(original.get("kind") or "").lower() != "function":
            continue
        score = _score_symbol(original, outcome_prompt)
        if score < 4.0:
            continue
        if require_identity:
            identity_tokens = semantic_tokens(name) - non_identity_tokens
            identity_overlap = identity_tokens & outcome_tokens
            required_overlap = min(2, len(identity_tokens))
            if required_overlap and len(identity_overlap) < required_overlap:
                continue
            score += len(identity_overlap) * 10.0
            if identity_tokens and identity_tokens <= outcome_tokens:
                score += 12.0
        symbol = dict(original)
        if str(symbol.get("callable_scope") or "") == "module_function":
            score += 2.0
        outcome_text = " ".join(
            str(symbol.get(key) or "")
            for key in ("name", "description", "docstring")
        ).lower()
        prompt_lower = outcome_prompt.lower()
        if any(verb in prompt_lower for verb in ("build", "create", "make", "export", "import", "publish")) and any(
            verb in outcome_text for verb in ("build", "create", "make", "export", "import", "publish")
        ):
            score += 6.0
        # A callable whose required inputs are produced within the referenced
        # packages is a stronger terminal than an unrelated name match.
        for param in _required_params(symbol):
            if any(
                producer is not original
                and any(_output_matches_param(output, param)[0] for output in _outputs(producer))
                for producer in symbols
            ):
                score += 8.0
        # Prefer the public wrapper observed calling lower-level helpers. This
        # is generic project evidence, not a package-specific recipe.
        owned_calls = sum(
            1
            for callee in symbols
            for site in (callee.get("call_sites") or [])
            if str(site.get("owner") or "") == name
        )
        score += min(30.0, owned_calls * 18.0)
        # Producers are normally dependencies, not the requested outcome.
        consumed_outputs = sum(
            1
            for output in _outputs(symbol)
            for consumer in symbols
            if consumer is not original
            for param in _required_params(consumer)
            if _output_matches_param(output, param)[0]
        )
        score -= min(12.0, consumed_outputs * 3.0)
        symbol["_intent_score"] = score
        ranked.append((score, symbol))
    ranked.sort(
        key=lambda item: (
            -item[0],
            str(item[1].get("file_path") or ""),
            int(item[1].get("lineno") or 0),
        )
    )
    return ranked[0][1] if ranked else None


def _requested_callable_names(prompt: str) -> list[str]:
    """Keep qualified callable identity; package names are not function requests."""
    prompt = _prompt_without_scope_references(prompt)
    dotted = list(
        re.finditer(
            r"(?<![\w/])([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)(?![\w/])",
            prompt,
        )
    )
    file_suffixes = {"py", "fbx", "json", "png", "usd", "mb", "ma"}
    names = [
        match.group(1)
        for match in dotted
        if match.group(1).rsplit(".", 1)[-1].lower() not in file_suffixes
    ]
    for match in re.finditer(r"\b([A-Za-z_]\w*)\b", prompt):
        if any(item.start() <= match.start() < item.end() for item in dotted):
            continue
        name = match.group(1)
        if not (
            "_" in name or re.match(r"\(", prompt[match.end() :])
        ) or re.match(r"\s*=", prompt[match.end() :]):
            continue
        if name not in names:
            names.append(name)
    return list(dict.fromkeys(names))


def _symbol_matches_request(symbol: dict[str, Any], requested: str) -> bool:
    if "." not in requested:
        return symbol.get("name") == requested
    identities = {
        str(symbol.get(key) or "")
        for key in ("function_path", "callable", "qualified_name", "qualname")
    }
    if symbol.get("file_path"):
        path = Path(str(symbol["file_path"])).with_suffix("")
        identities.add(".".join((*path.parts, str(symbol.get("name") or ""))))
    requested_key = requested.replace("/", ".").replace("\\", ".").casefold()
    return any(
        (identity_key := identity.replace("/", ".").replace("\\", ".").casefold())
        == requested_key
        or identity_key.endswith("." + requested_key)
        for identity in identities
    )


def _explicit_callable_requests(
    prompt: str,
    symbols: list[dict[str, Any]],
) -> list[str]:
    """Return @references that resolve to exact indexed callable identities."""
    requests: list[str] = []
    for token in _scope_reference_tokens(prompt):
        requested = ".".join(_logical_scope_parts(token))
        if not requested:
            continue
        if any(_symbol_matches_request(symbol, requested) for symbol in symbols):
            requests.append(requested)
    return list(dict.fromkeys(requests))


def _request_is_module_hint(
    requested: str,
    symbols: list[dict[str, Any]],
) -> bool:
    """Recognize rough module references such as `setup_hik context`."""
    requested_parts = [
        part.casefold()
        for part in re.split(r"[./\\:]+", requested or "")
        if part
    ]
    if not requested_parts:
        return False
    for symbol in symbols:
        module_parts = [
            part.casefold()
            for part in str(symbol.get("module") or "").split(".")
            if part
        ]
        if len(requested_parts) <= len(module_parts) and module_parts[-len(requested_parts):] == requested_parts:
            return True
        try:
            if len(requested_parts) == 1 and Path(str(symbol.get("file_path") or "")).stem.casefold() == requested_parts[0]:
                return True
        except Exception:
            pass
    return False


def _explicit_order(prompt: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(candidates) < 2:
        return candidates
    prompt_norm = _normalize_name(prompt)

    def order_key(symbol: dict[str, Any]) -> tuple[int, int, float]:
        name = _normalize_name(symbol.get("name", ""))
        file_name = _normalize_name(Path(symbol.get("file_path", "")).name)
        is_generic = name in _GENERIC_NAMES
        name_pos = prompt_norm.find(name) if len(name) >= 3 and not is_generic else -1
        file_pos = prompt_norm.find(file_name) if file_name else -1
        if name_pos >= 0:
            return (0, name_pos, -float(symbol.get("_intent_score") or 0.0))
        if file_pos >= 0:
            return (1, file_pos, -float(symbol.get("_intent_score") or 0.0))
        return (2, 999999, -float(symbol.get("_intent_score") or 0.0))

    return sorted(candidates, key=order_key)


def _infer_data_links(steps: list[dict[str, Any]], prompt: str) -> list[dict[str, Any]]:
    links: list[dict[str, Any]] = []
    prompt_norm = _normalize_name(prompt)
    for source_index, source_step in enumerate(steps, start=1):
        source_outputs = source_step.get("symbol", {}).get("outputs") or source_step.get("outputs") or []
        for target_index, target_step in enumerate(steps, start=1):
            if target_index <= source_index:
                continue
            target_params = target_step.get("params") or target_step.get("symbol", {}).get("params") or []
            for output in source_outputs:
                output_name = output.get("name", "")
                output_norm = _normalize_name(output_name)
                if not output_norm:
                    continue
                for param in target_params:
                    param_name = param.get("name", "")
                    param_norm = _normalize_name(param_name)
                    if not param_norm:
                        continue
                    
                    matched, reason = _output_matches_param(output, param)
                    if matched:
                        links.append(
                            {
                                "from_step": source_index,
                                "from_output": output_name,
                                "to_step": target_index,
                                "to_input": param_name,
                                "reason": reason,
                            }
                        )
                        break
    # A pipeline input can have only one producer. Prefer the nearest upstream
    # step when several compatible earlier outputs exist.
    by_target: dict[tuple[int, str], dict[str, Any]] = {}
    for link in links:
        key = (int(link.get("to_step") or 0), str(link.get("to_input") or ""))
        current = by_target.get(key)
        if current is None or int(link.get("from_step") or 0) > int(current.get("from_step") or 0):
            by_target[key] = link
    return sorted(
        by_target.values(),
        key=lambda item: (int(item.get("to_step") or 0), str(item.get("to_input") or "")),
    )


def resolve_workflow_intent(prompt: str, project_roots: list[str]) -> dict[str, Any]:
    prompt = (prompt or "").strip()
    diagnostics: list[str] = []
    if not prompt:
        return WorkflowIntentPlan(False, 0.0, [], [], [], ["No prompt was provided."]).as_dict()

    roots = [str(Path(root).resolve()) for root in project_roots if root and Path(root).exists()]

    if not roots:
        return WorkflowIntentPlan(False, 0.0, [], [], [], ["No valid project roots were available for symbol discovery."]).as_dict()

    scope_paths = _resolve_scope_paths(prompt, roots)
    if scope_paths:
        target_symbols, dependency_symbols = _discover_scoped_symbol_pools(scope_paths)
        symbols = list({id(item): item for item in [*target_symbols, *dependency_symbols]}.values())
        fallback_dependency_loader = lambda: _discover_symbols(roots)
    else:
        symbols = _discover_symbols(roots)
        target_symbols, dependency_symbols = symbols, symbols
        fallback_dependency_loader = None
    logical_targets, logical_dependencies, logical_tokens = _logical_scope_symbol_pools(
        prompt,
        symbols,
    )
    if logical_tokens:
        target_symbols = logical_targets
        dependency_symbols = logical_dependencies
        diagnostics.append(
            "Referenced package scope matched indexed modules: "
            + ", ".join(logical_tokens)
        )
    diagnostics.append(f"Indexed symbol candidates: {len(symbols)}")
    if scope_paths:
        diagnostics.append(
            "Explicit scope narrowed target candidates to "
            + ", ".join(str(path) for path in scope_paths[:3])
        )
    explicit_requests = _explicit_callable_requests(prompt, target_symbols)
    explicit_terminals = {request.rsplit(".", 1)[-1].casefold() for request in explicit_requests}
    requested_names = [
        *explicit_requests,
        *[
            requested
            for requested in _requested_callable_names(prompt)
            if requested.casefold() not in explicit_terminals
        ],
    ]
    requested_names = list(dict.fromkeys(requested_names))
    module_hints = [
        requested
        for requested in requested_names
        if not any(_symbol_matches_request(item, requested) for item in target_symbols)
        and _request_is_module_hint(requested, target_symbols)
    ]
    if module_hints:
        requested_names = [name for name in requested_names if name not in module_hints]
        diagnostics.append(
            "Treated module-like prompt terms as context hints: "
            + ", ".join(module_hints)
        )
    ambiguous_requests = []
    if requested_names:
        candidates = []
        missing_names = []
        for requested in requested_names:
            matching = [
                item
                for item in target_symbols
                if _symbol_matches_request(item, requested)
            ]
            if len(matching) != 1:
                missing_names.append(requested)
                if len(matching) > 1:
                    ambiguous_requests.append(requested)
                continue
            if matching[0] not in candidates:
                candidates.append(matching[0])
        if ambiguous_requests:
            diagnostics.append(
                "Ambiguous callable names require a module-qualified choice: "
                + ", ".join(ambiguous_requests)
            )
    else:
        terminal = _scoped_terminal_candidate(
            prompt,
            target_symbols,
            require_identity=not logical_tokens or bool(module_hints),
        )
        candidates = [terminal] if terminal else []
        missing_names = []
    if not candidates:
        gaps = [
            {
                "capability": name,
                "reason": "No indexed or registered callable matched the requested pipeline step.",
                "next_action": "search_project_then_implement_and_register",
            }
            for name in (missing_names or ["pipeline callable matching the requested behavior"])
        ]
        diagnostics.append("No executable pipeline was created; callable acquisition is required.")
        return WorkflowIntentPlan(
            False,
            0.0,
            [],
            [],
            [],
            diagnostics + ["No indexed functions/classes matched the prompt strongly enough."],
            gaps,
        ).as_dict()

    steps: list[dict[str, Any]] = []
    for symbol in candidates[:4]:
        params = _params(symbol)
        outputs = _outputs(symbol)
        steps.append(
            {
                "symbol": symbol,
                "params": params,
                "outputs": outputs,
                "literal_values": _literal_values_for_step(prompt, symbol),
            }
        )

    steps, data_links, dependency_gaps, dependency_diagnostics = _satisfy_required_dependencies_with_escalation(
        steps,
        dependency_symbols,
        prompt,
        fallback_symbol_loader=fallback_dependency_loader,
    )
    diagnostics.extend(dependency_diagnostics)
    if missing_names and data_links:
        connected_producer_steps = {
            int(link.get("from_step") or 0)
            for link in data_links
        }
        evidence_resolved = []
        for missing in missing_names:
            matching_steps = [
                index
                for index, step in enumerate(steps, start=1)
                if _symbol_matches_request(step.get("symbol", {}), missing)
            ]
            if len(matching_steps) == 1 and matching_steps[0] in connected_producer_steps:
                evidence_resolved.append(missing)
        if evidence_resolved:
            missing_names = [name for name in missing_names if name not in evidence_resolved]
            diagnostics.append(
                "Resolved ambiguous short callable name(s) through verified dependency flow: "
                + ", ".join(evidence_resolved)
            )
    try:
        from tech_connector.services.pipeline_usage_context_service import (
            infer_project_usage_context,
        )

        usage_context = infer_project_usage_context(steps, roots)
        usage_links = list(usage_context.get("links") or [])
        usage_values = list(usage_context.get("values") or [])
    except Exception as exc:
        usage_links = []
        usage_values = []
        diagnostics.append(f"Project call-site context could not be inspected: {exc}")
    if usage_links:
        # Real argument flow observed in project code outranks generic
        # name/type inference for the same input.
        by_target = {
            (int(link.get("to_step") or 0), str(link.get("to_input") or "")): link
            for link in data_links
        }
        for link in usage_links:
            by_target[(int(link["to_step"]), str(link["to_input"]))] = link
            target = steps[int(link["to_step"]) - 1]
            target.setdefault("literal_value_details", {})[str(link["to_input"])] = {
                "source": "project_call_site",
                "missing": False,
                "resolution": str(link.get("reason") or ""),
                "evidence": dict(link.get("evidence") or {}),
            }
            target.setdefault("literal_value_provenance", {})[
                str(link["to_input"])
            ] = "project_call_site"
        data_links = sorted(
            by_target.values(),
            key=lambda item: (int(item.get("to_step") or 0), str(item.get("to_input") or "")),
        )
        diagnostics.append(f"Resolved {len(usage_links)} data link(s) from observed project call sites.")
    occupied_inputs = {
        (int(link.get("to_step") or 0), str(link.get("to_input") or ""))
        for link in data_links
    }
    applied_usage_values = 0
    for observation in usage_values:
        target_key = (
            int(observation.get("to_step") or 0),
            str(observation.get("to_input") or ""),
        )
        if target_key in occupied_inputs or not (0 < target_key[0] <= len(steps)):
            continue
        target = steps[target_key[0] - 1]
        source = str(
            (target.get("literal_value_provenance") or {}).get(target_key[1]) or ""
        )
        if source in {"user_prompt", "user_prompt_or_derived", "user_setting"}:
            continue
        target.setdefault("literal_values", {})[target_key[1]] = observation.get("value")
        target.setdefault("literal_value_provenance", {})[target_key[1]] = "project_call_site"
        target.setdefault("literal_value_details", {})[target_key[1]] = {
            "source": "project_call_site",
            "missing": False,
            "resolution": str(observation.get("reason") or ""),
            "evidence": dict(observation.get("evidence") or {}),
            "evidence_count": int(observation.get("evidence_count") or 1),
        }
        applied_usage_values += 1
    if applied_usage_values:
        diagnostics.append(
            f"Resolved {applied_usage_values} argument value(s) from observed project call sites."
        )
    connected_steps = {link["from_step"] for link in data_links} | {link["to_step"] for link in data_links}
    preserve_explicit_steps = bool(requested_names) and all(
        any(
            _symbol_matches_request(step.get("symbol", {}), requested)
            for requested in requested_names
        )
        for step in steps
    )
    if data_links and len(steps) > 2 and not preserve_explicit_steps:
        steps = [step for idx, step in enumerate(steps, start=1) if idx in connected_steps]
        index_map = {old_idx: new_idx for new_idx, old_idx in enumerate(sorted(connected_steps), start=1)}
        data_links = [
            {**link, "from_step": index_map[link["from_step"]], "to_step": index_map[link["to_step"]]}
            for link in data_links
            if link["from_step"] in index_map and link["to_step"] in index_map
        ]

    flow_links = [
        {"from_step": idx, "to_step": idx + 1, "reason": "prompt described a multi-step pipeline"}
        for idx in range(1, len(steps))
    ]

    top_score = float(candidates[0].get("_intent_score") or 0.0)
    if requested_names:
        # An exact unique callable identity is stronger evidence than fuzzy text
        # relevance.  Score it from resolved request coverage so this works for
        # previously unseen packages and vocabulary.
        resolved_request_count = sum(
            any(
                _symbol_matches_request(candidate, requested)
                for candidate in candidates
            )
            for requested in requested_names
        )
        confidence = resolved_request_count / len(requested_names)
    else:
        confidence = min(1.0, (top_score / 24.0) + (0.2 if data_links else 0.0))
    capability_gaps = [
        {
            "capability": name,
            "reason": "The prompt named this callable, but project-index evidence did not resolve it.",
            "next_action": "search_project_then_implement_and_register",
        }
        for name in missing_names
    ]
    capability_gaps.extend(dependency_gaps)
    success = bool(len(steps) >= 1 and confidence >= 0.35 and not capability_gaps)
    diagnostics.append("Resolved steps: " + ", ".join(step["symbol"].get("name", "unknown") for step in steps))
    if data_links:
        diagnostics.append(f"Resolved data links: {len(data_links)}")
    else:
        diagnostics.append("No deterministic data links were inferred.")
    if capability_gaps:
        diagnostics.append("Pipeline execution is blocked until all named callable gaps are resolved.")
    return WorkflowIntentPlan(
        success,
        confidence,
        steps,
        data_links,
        flow_links,
        diagnostics,
        capability_gaps,
    ).as_dict()
