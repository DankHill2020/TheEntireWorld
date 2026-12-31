"""Prepare model requests, including focused source and discovery context."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.models import ProjectEditPlan, ProjectEditPromptStage
from tech_connector.services.project_edit.planning.context import (
    _build_explicit_active_edit_discovery,
    _build_project_edit_intelligence_packet,
    _fallback_project_edit_discovery,
    _generated_artifact_project_discovery,
    _lightweight_project_edit_intelligence_packet,
    _project_edit_needs_deep_intelligence,
    _render_project_edit_intelligence_packet,
    build_code_agent_adaptive_plan,
    render_code_agent_adaptive_plan,
    render_code_agent_expert_context,
)
from tech_connector.services.project_edit.planning.manifest import (
    _is_test_path,
    _project_edit_requests_new_artifact_plan,
)
from tech_connector.services.project_edit.planning.stages import (
    _compact_indexed_import_context,
    _project_edit_requires_patch,
)
from tech_connector.services.project_edit.planning.work_units import _stage, _trim_text
from tech_connector.services.project_edit.schemas import PROJECT_EDIT_CHANGE_SCHEMA


def _format_candidate_line(item: dict[str, Any]) -> str:
    name = item.get("name") or item.get("symbol") or item.get("label") or "(unnamed)"
    kind = item.get("kind") or item.get("type") or ""
    path = item.get("path") or item.get("file") or ""
    line = item.get("line") or item.get("lineno") or ""
    summary = str(item.get("summary") or item.get("signature") or item.get("text") or "")
    location = f"{path}:{line}" if path and line else str(path or "")
    parts = [str(name)]
    if kind:
        parts.append(f"kind={kind}")
    if location:
        parts.append(f"location={location}")
    if summary:
        parts.append(f"summary={_trim_text(summary, 220)}")
    symbols = item.get("symbols") or []
    symbol_names = [
        str(symbol.get("name") if isinstance(symbol, dict) else symbol).strip()
        for symbol in symbols[:8]
    ]
    symbol_names = [name for name in symbol_names if name]
    if symbol_names:
        parts.append(f"symbols={', '.join(symbol_names)}")
    return "- " + " | ".join(parts)


def _compact_discovery_evidence(plan: ProjectEditPlan) -> str:
    discovery = dict(plan.discovery or {})
    lines = [
        f"Active path: {plan.active_path or '(none)'}",
        f"Target confidence: {discovery.get('confidence') or 'unknown'}",
    ]
    best = discovery.get("best_target")
    if isinstance(best, dict) and best:
        lines.append("Best target:")
        lines.append(_format_candidate_line(best))
    candidates = [item for item in discovery.get("candidates") or [] if isinstance(item, dict)]
    if candidates:
        lines.append("Top candidates:")
        for item in candidates[:5]:
            lines.append(_format_candidate_line(item))
    if not best and not candidates:
        context = _trim_text(plan.discovery_context, 1800)
        if context:
            lines.append("Discovery context:")
            lines.append(context)
    return "\n".join(lines)


def render_grounded_project_edit_handoff(
    plan: ProjectEditPlan,
    *,
    rejected_plan_errors: list[str] | None = None,
) -> str:
    """Render a deterministic handoff when model planning is absent or ungrounded."""

    discovery = dict(plan.discovery or {})
    best_target = dict(discovery.get("best_target") or {})
    target_path = str(best_target.get("path") or plan.active_path or "").strip()
    confidence = str(discovery.get("confidence") or "unknown")
    requires_patch = _project_edit_requires_patch(plan.prompt)
    generated_artifact = discovery.get("evidence_mode") == "generated_artifact_scope"
    planned_files = [] if generated_artifact else [target_path] if target_path else []
    roots = [Path(str(root)) for root in discovery.get("project_roots") or [] if str(root).strip()]
    if target_path and re.search(r"\b(test|tests|unittest|coverage)\b", plan.prompt, flags=re.IGNORECASE):
        for root in roots:
            test_path = root / "tests" / f"test_{Path(target_path).stem}.py"
            if test_path.is_file():
                planned_files.append(str(test_path))
                break
    lines = [
        "Implementation Plan",
        f"Objective: {plan.prompt}",
        f"Mutation requested: {'yes, generate a preview after approval' if requires_patch else 'no'}.",
        (
            f"Generated-artifact project scope: {target_path}."
            if generated_artifact
            else f"Best evidence-backed target: {target_path or '(no target established)' }."
        ),
        f"Target confidence: {confidence}.",
        "Existing symbols and behavior to reuse or inspect:",
        _compact_discovery_evidence(plan),
        "Proposed changes:",
        f"- {'Generate the smallest focused implementation and matching tests for the stated objective.' if requires_patch else 'Return the evidence-backed analysis without producing a patch.'}",
        "Planned files: " + (
            "selected after approval by a validated dependency-ordered artifact manifest"
            if generated_artifact
            else ", ".join(planned_files) if planned_files else "not established"
        ),
        f"Next stage after approval: {'generate a focused patch preview' if requires_patch else 'return the evidence-backed analysis'}.",
        "Completion gates: parse and compile changed Python; account for imports; run focused tests; "
        "verify host/UI boundaries; leave no unresolved required gap.",
        "Plan self-check: target evidence is present, requested tests are included, file scope is explicit, "
        "and implementation remains deferred until approval.",
        "Approval scope: approval permits code generation and diff preview only; it does not write files.",
    ]
    if rejected_plan_errors:
        lines.append("Planner output was replaced because it failed the grounded handoff contract.")
    if not target_path or confidence not in {"high", "medium"}:
        lines.append("Blocker: continue project search before mutation until a supported target is established.")
    return "\n".join(lines)


def _focused_project_edit_source_context(plan: ProjectEditPlan, *, max_chars: int) -> str:
    """Return ranked source excerpts from the index or a bounded explicit target."""

    discovery = dict(plan.discovery or {})
    best_target = dict(discovery.get("best_target") or {})
    target_path = Path(str(best_target.get("path") or plan.active_path or ""))
    if target_path.suffix.lower() != ".py":
        return ""
    roots = [Path(str(root)) for root in discovery.get("project_roots") or [] if str(root).strip()]
    paths = [target_path]
    if target_path.is_file():
        split_prefixes = {
            target_path.stem,
            target_path.stem.removesuffix("_service"),
        }
        split_modules = sorted({
            path
            for prefix in split_prefixes
            for path in target_path.parent.glob(f"{prefix}_part_*.py")
        })
        paths.extend(path for path in split_modules if path not in paths)
    for item in discovery.get("candidates") or []:
        if not isinstance(item, dict):
            continue
        candidate_path = Path(str(item.get("path") or ""))
        if candidate_path.suffix.lower() == ".py" and candidate_path not in paths:
            paths.append(candidate_path)
    for root in roots:
        test_path = root / "tests" / f"test_{target_path.stem}.py"
        if test_path not in paths:
            paths.append(test_path)
        break
    paths = paths[:8]

    raw_terms = re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", plan.prompt or "")
    terms: set[str] = set()
    ignored = {
        "add", "agent", "apply", "changes", "concise", "coverage", "dictionaries", "edit",
        "focused", "function", "human", "named", "only", "preview", "produce", "project",
        "readable", "reported", "result", "returns", "reusable", "reuse", "service",
        "unittest", "where",
    }
    for raw in raw_terms:
        for term in raw.lower().split("_"):
            if len(term) >= 4 and term not in ignored:
                terms.add(term)
    terms.update({"validation", "failure", "error", "report"})

    from tech_connector.services.file_index_service import file_index_service

    ranked: list[tuple[int, str, int, str]] = []
    source_headers: list[tuple[str, str]] = []
    for path in paths:
        snapshot = file_index_service.get_file_snapshot(str(path), symbol_limit=500)
        if snapshot is None or not (
            list(snapshot.get("symbols") or [])
            or list(snapshot.get("imports") or [])
        ):
            snapshot = file_index_service.get_bounded_python_snapshot(
                str(path),
                project_roots=[str(root) for root in roots],
                symbol_limit=500,
            )
        if snapshot is None:
            continue
        indexed_path = str(snapshot.get("path") or path)
        header = _compact_indexed_import_context(list(snapshot.get("imports") or []))
        if header and len(header) <= 1800:
            source_headers.append((indexed_path, header))
        for symbol in snapshot.get("symbols") or []:
            if str(symbol.get("kind") or "").lower() not in {
                "function", "async_function", "method", "async_method", "class"
            }:
                continue
            segment = str(symbol.get("source") or "")
            name = str(symbol.get("name") or "")
            lowered_name = name.lower()
            lowered_segment = segment.lower()
            score = sum(8 for term in terms if term in lowered_name)
            score += sum(min(lowered_segment.count(term), 3) for term in terms)
            if terms.intersection({"error", "failure", "report", "validation"}) and any(
                marker in lowered_name for marker in ("format", "render", "report", "summarize")
            ):
                score += 12
            if Path(indexed_path) != target_path:
                score += 2
            if score:
                ranked.append((score, indexed_path, int(symbol.get("start_line") or 1), segment))

    lines: list[str] = []
    included_test_excerpts = 0
    included_symbol_blocks = 0
    included_by_path: dict[str, int] = {}
    for _score, path, line, segment in sorted(ranked, key=lambda item: (-item[0], item[1], item[2])):
        is_test_excerpt = _is_test_path(Path(path))
        if is_test_excerpt and included_test_excerpts >= 1:
            continue
        if included_by_path.get(path, 0) >= 2:
            continue
        excerpt = segment if len(segment) <= 1800 else _trim_text(segment, 1800)
        block = f"File: {path}:{line}\n```python\n{excerpt}\n```"
        if lines and len("\n\n".join(lines + [block])) > max_chars:
            continue
        lines.append(block)
        included_symbol_blocks += 1
        included_by_path[path] = included_by_path.get(path, 0) + 1
        if is_test_excerpt:
            included_test_excerpts += 1
        if included_symbol_blocks >= 10:
            break
    for path, header in source_headers:
        block = f"Import summary: {path}\n```python\n{header}\n```"
        if not lines or len("\n\n".join(lines + [block])) <= max_chars:
            lines.append(block)
    return _trim_text("\n\n".join(lines), max_chars)


def build_project_edit_model_stages(plan: ProjectEditPlan) -> list[ProjectEditPromptStage]:
    """Build smaller LLM stages so large code edits do not rely on one huge call."""

    from tech_connector.services.ollama_resource_service import choose_project_edit_coder_profile

    objective = plan.prompt
    evidence_targets = [
        item
        for item in (plan.discovery.get("candidates") or [])
        if isinstance(item, dict) and str(item.get("path") or "").strip()
    ]
    objective_lower = objective.lower()
    mentioned_target_count = len({
        str(item.get("path"))
        for item in evidence_targets
        if Path(str(item.get("path"))).name.lower() in objective_lower
    })
    coder_profile = choose_project_edit_coder_profile(
        prompt=objective,
        target_count=max(1, mentioned_target_count),
    )
    patch_budgets = {
        "micro": (5120, 1600, 135, 20),
        "small": (6144, 2100, 165, 22),
        "standard": (7168, 2800, 210, 25),
        "quality": (8192, 3600, 270, 30),
    }
    patch_ctx, patch_predict, patch_timeout, patch_no_progress = patch_budgets.get(
        coder_profile,
        patch_budgets["micro"],
    )
    compact_discovery = _compact_discovery_evidence(plan)
    context_limits = {
        "micro": (1600, 800, 450, 4500),
        "small": (2200, 1100, 650, 5500),
        "standard": (2200, 1000, 650, 5200),
        "quality": (3800, 1800, 1200, 7500),
    }
    discovery_limit, adaptive_limit, expert_limit, source_limit = context_limits.get(
        coder_profile,
        context_limits["small"],
    )
    discovery = _trim_text(plan.discovery_context, discovery_limit)
    adaptive = _trim_text(render_code_agent_adaptive_plan(plan.adaptive_plan), adaptive_limit)
    experts = _trim_text(render_code_agent_expert_context(plan.domain_experts), expert_limit)
    focused_source = _focused_project_edit_source_context(plan, max_chars=source_limit)
    planning_source = _trim_text(focused_source, 4000)
    target_path = str((plan.discovery.get("best_target") or {}).get("path") or plan.active_path or "")
    common_system = (
        "You are a senior Python/PySide/Maya/Unreal tools engineer inside Tech Connector. "
        "Use only the supplied project evidence. Reuse existing functions, classes, and helpers. "
        "Do not invent files, APIs, imports, attributes, signatures, or call sites. Resolve required "
        "symbols lazily from generated/current code, indexed internal code, plugin/catalog source, then "
        "installed or official API evidence. Search only a specifically named unresolved gap. Every "
        "external call needs evidence for its exact qualified owner, callable member, and signature; "
        "module importability alone is not evidence that a member exists. Never emit speculative code "
        "for an unresolved gap. Work iteratively: implement what is evidenced, "
        "identify gaps, resolve them from project patterns or authoritative APIs, bridge them with real code, "
        "then validate and repeat. Completion requires working behavior, not a plausible-looking patch. "
        "During planning, never emit code, pseudocode, code fences, or replacement bodies."
    )
    quick_plan_prompt = f"""Focused exact source excerpts:
{planning_source or '(no source excerpt could be resolved)'}

User objective:
{objective}

Compact target evidence:
{compact_discovery}

Selected expert lenses:
{experts or '(none)'}

Stage task:
Create an approval-ready implementation plan. Do not emit XML patches or implementation code.
When the request asks for a change, including preview-only changes, plan patch generation rather than a search-only answer.
Use exact files and existing symbol names from the evidence. Do not describe behavior as "likely" or inferred.
Keep the response under 450 words. Describe signatures and behavior in prose only.
Before returning, compare the proposed changes with the objective and evidence. Resolve contradictory file scope,
unsupported symbols, missing tests, and any claim that conflicts with another section.

Return exactly these prose sections:
Intent:
Evidence-backed targets:
Existing symbols to reuse:
Proposed changes:
Tests and verification:
Blockers:
Plan self-check:
Approval scope:
"""
    patch_prompt = f"""Focused exact source excerpts:
{focused_source or '(no source excerpt could be resolved)'}

User objective:
{objective}

Chosen target:
{target_path or '(none)'}

Focused target-discovery evidence:
{discovery}

Selected expert lenses:
{experts or '(none)'}

Adaptive execution contract:
{adaptive}

Stage task:
Produce the smallest safe patchable implementation that completes the objective, or explicitly stop with a blocker.

Preview contract:
- A preview still requires a complete structured change payload; the application will not write it until the user approves.
- "Do not apply" means emit a patch preview without touching files. It does not mean return an empty changes list.

Rules:
- Reuse the original project function rather than duplicating it.
- Use project-local classes/helpers/patterns when evidence shows they fit.
- Keep changes narrow and testable.
- Give new public functions/classes clear domain names and type-aware interfaces. Document each public callable with a behavioral summary, one `:param name:` field per public parameter, and `:return:` whenever it returns a value.
- Account for every new import. Use only standard-library, installed, project-local, or explicitly host-provided modules.
- Add or update focused unittest tests that prove the requested behavior and failure handling and can run without a live DCC by mocking host boundaries.
- Ensure all emitted Python parses and all test imports resolve before claiming completion.
- If target confidence is low or evidence is insufficient, do not invent. Return a blocker report.
- Return exactly one JSON object with this shape and no Markdown fences:
  {{"changes": [{{"action": "replace_symbol", "path": "absolute/or/relative/path.py", "target_symbol": "existing_function_or_Class.method", "original_content": "", "new_content": "complete replacement symbol source"}}], "report": {{"changed": [], "reused": [], "verification": [], "remaining_gaps": [], "requirement_coverage": []}}, "blocked_reason": ""}}
- Prefer action "replace_symbol" for Python edits. Name an exact indexed symbol and provide its complete replacement source; the AST resolver owns exact source matching and indentation.
- For replace_symbol, copy the exact existing symbol from the source excerpt and make the smallest necessary edit. Preserve its docstring, quote style, and unrelated lines.
- To add a new helper, use "insert_before_symbol" with an existing function at the same scope as target_symbol.
- To add a test method, use "insert_after_symbol" with an existing Class.method as target_symbol.
- To add one import without rewriting an import block, use "ensure_import" with the module in target_symbol and one imported name in new_content (for example typing / Union creates `from typing import Union`). For a plain module import, set target_symbol to the same module and new_content to `import module` (for example math / `import math`).
- For non-Python files, use replace_text/insert_before_text/insert_after_text with an exact, unique source excerpt in target_symbol. These actions are language-neutral and never interpret the anchor as a Python symbol.
- Multiple operations on one file are composed transactionally in list order.
- Use action "create" only for clearly required new files; set target_symbol and original_content to empty strings and place the full file in new_content.
- Use action "modify" only when no symbol boundary fits; copy original_content exactly from supplied excerpts. Never use ellipses.
- Every requested runtime behavior must be owned by an exact function or class in changes; never leave executable work assigned only to a module.
- Before returning, mentally apply operations in order and confirm: every target exists or has a valid insertion anchor; every new public symbol is actually defined; imports cover every referenced name; Python parses; focused tests import the real owner; and no change is a no-op.
- Populate report.changed with exact `path:symbol` entries, report.reused with the real helpers used, report.verification with runnable checks, report.requirement_coverage with one entry per requested behavior, and report.remaining_gaps with only unresolved gates.
- If any required behavior cannot be represented in complete code, return an empty changes list and explain the exact missing evidence in blocked_reason. Never return a partial patch while claiming completion.
"""
    stages = [
        ProjectEditPromptStage(
            key="target_selection_plan",
            label="Selecting target and first implementation plan",
            system_prompt=common_system,
            user_prompt=quick_plan_prompt,
            model_tier="local_plan",
            num_ctx=4096,
            num_predict=550,
            timeout=180,
            no_progress_seconds=25,
            prefer_coder=False,
        )
    ]
    if (
        _project_edit_requires_patch(objective)
        or _project_edit_requests_new_artifact_plan(objective)
    ):
        stages.append(
            ProjectEditPromptStage(
                key="patch_generation",
                label="Generating patchable code changes",
                system_prompt=common_system,
                user_prompt=patch_prompt,
                model_tier="local_code",
                num_ctx=patch_ctx,
                num_predict=patch_predict,
                timeout=patch_timeout,
                no_progress_seconds=patch_no_progress,
                prefer_coder=True,
                coder_preference=coder_profile,
                response_format=PROJECT_EDIT_CHANGE_SCHEMA,
            )
        )
    return stages


def build_project_edit_repair_stage(
    plan: ProjectEditPlan,
    candidate_response: str,
    validation_failures: list[str],
    *,
    attempt: int,
    approved_plan: str = "",
) -> ProjectEditPromptStage:
    """Build a focused repair pass from deterministic candidate failures."""

    from tech_connector.services.ollama_resource_service import choose_project_edit_coder_profile

    failure_text = "\n".join(f"- {item}" for item in validation_failures) or "- Candidate validation failed."
    syntax_reset = any(
        marker in str(item).lower()
        for item in validation_failures
        for marker in ("syntax", "did not parse", "unterminated", "eol while scanning", "f-string")
    )
    implementation_reset = any(
        marker in str(item).lower()
        for item in validation_failures
        for marker in ("requested public symbols", "cannot import its requested implementation from itself")
    )
    completion_focus = any(
        marker in str(item).lower()
        for item in validation_failures
        for marker in ("need useful docstrings", "focused test file")
    )
    repair_strategy = (
        "Implementation reset: discard the entire rejected changes list. Define every missing requested symbol as real "
        "source using insert_before_symbol or insert_after_symbol anchored to an existing symbol. Wire the definition "
        "into the approved existing behavior, update the focused test import, and add the requested test. Never import "
        "a requested symbol from the module in which it is being defined."
        if implementation_reset
        else
        "Syntax reset: discard every candidate new_content value for the affected Python file. "
        "Re-copy each affected existing symbol from the exact source excerpt, preserve its quote style, "
        "and reapply only the requested behavior change."
        if syntax_reset
        else
        "Completion focus: preserve all passing operations. Add a useful docstring directly to each named public "
        "callable reported by the gate. For missing test coverage, include an operation on the existing focused test "
        "file, import the requested public symbol from its owner module, and add assertions for success and failure cases."
        if completion_focus
        else "Preserve candidate operations that already satisfy the gates; replace only failing operations and dependencies."
    )
    coder_profile = choose_project_edit_coder_profile(
        prompt=plan.prompt,
        repair_attempt=attempt,
    )
    repair_budgets = {
        "small": (5632, 1800, 135, 20, 9000),
        "standard": (6144, 2400, 180, 24, 10000),
        "quality": (7168, 3200, 240, 28, 11000),
    }
    repair_ctx, repair_predict, repair_timeout, repair_no_progress, candidate_limit = repair_budgets.get(
        coder_profile,
        repair_budgets["quality"],
    )
    repair_source_limits = {"small": 5000, "standard": 6000, "quality": 7000}
    focused_source = _focused_project_edit_source_context(
        plan,
        max_chars=repair_source_limits.get(coder_profile, 7000),
    )
    candidate_context = (
        "(discarded because the candidate failed a core implementation or syntax contract)"
        if implementation_reset or syntax_reset
        else _trim_text(candidate_response, candidate_limit)
    )
    prompt = f"""Original user objective:
{plan.prompt}

User-approved implementation plan:
{_trim_text(approved_plan, 5000) if approved_plan else '(approved plan unavailable; follow the grounded objective and source evidence)'}

Current exact source excerpts:
{focused_source or '(no exact source excerpt was resolved)'}

Deterministic quality failures:
{failure_text}

Repair strategy:
{repair_strategy}

Rejected candidate response:
{candidate_context}

Repair task:
Return a corrected, complete replacement response. Reuse only evidenced project APIs and paths.
Return one valid JSON change object, fixing every reported syntax, import, naming, docstring, and test-coverage issue.
Even when the user requested preview-only or said not to apply changes, emit a non-empty changes list; do not write files.
Focus only on the listed failures and their direct dependencies.
Include focused tests for behavior changes. Do not claim success for checks that were not represented in the patch.
The response must be exactly one JSON object with keys changes, report, and blocked_reason, with no Markdown or prose.
Use exact original_content text from the source excerpts. Never use ellipses, simulated bodies, or placeholder comments.
When a prior failure says an original block did not match, switch that change to replace_symbol with an exact existing target_symbol.
When a target symbol is new and does not exist yet, use insert_before_symbol or insert_after_symbol anchored to an existing symbol instead.
Use a bare function name for top-level target_symbol values and Class.method only for methods nested in a class.
Mentally compile every new_content string. Avoid quote delimiters that conflict with quotes inside f-string expressions.
Update the focused test import block when a new public service symbol is used by name.
Before returning, verify that every requested behavior is assigned to and implemented by an exact function or class, every operation has a valid existing anchor, every changed Python unit parses, and report.requirement_coverage accounts for the full objective.
Never claim completion in report while blocked_reason, remaining_gaps, missing tests, unresolved imports, or unimplemented requirements remain.
If a required fact remains unknown, return an empty changes list and put the exact missing evidence in blocked_reason.
"""
    return ProjectEditPromptStage(
        key=f"quality_repair_{attempt}",
        label=f"Repairing implementation quality failures ({attempt}/5)",
        system_prompt=(
            "You are the final code-quality repair engineer. Produce importable, test-backed project code. "
            "Never replace an unresolved capability with a guessed function or placeholder implementation. "
            "A requested new symbol must be defined in its owner module, never self-imported."
        ),
        user_prompt=prompt,
        model_tier="local_code",
        num_ctx=repair_ctx,
        num_predict=repair_predict,
        timeout=repair_timeout,
        no_progress_seconds=repair_no_progress,
        prefer_coder=True,
        coder_preference=coder_profile,
        response_format=PROJECT_EDIT_CHANGE_SCHEMA,
    )


def _infer_code_agent_host(prompt: str, discovery: dict[str, Any], active_path: str | None) -> str:
    text = " ".join(
        [
            str(prompt or ""),
            str(active_path or ""),
            " ".join(str(root) for root in discovery.get("project_roots") or []),
            str((discovery.get("best_target") or {}).get("path") or ""),
        ]
    ).lower().replace("\\", "/")
    if "maya" in text or "cmds" in text or "/maya_tools/" in text:
        return "maya"
    if "unreal" in text or "blueprint" in text or "/unreal" in text:
        return "unreal"
    if "blender" in text or "/blender" in text:
        return "blender"
    if "houdini" in text:
        return "houdini"
    return "python"


def select_code_agent_experts(
    prompt: str,
    *,
    discovery: dict[str, Any] | None = None,
    active_path: str | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Select existing domain experts that should advise a project code edit."""

    discovery = dict(discovery or {})
    host = _infer_code_agent_host(prompt, discovery, active_path)
    expert_prompt = " ".join(
        [
            str(prompt or ""),
            str(active_path or ""),
            str((discovery.get("best_target") or {}).get("path") or ""),
            " ".join(str(item.get("path") or "") for item in discovery.get("candidates") or [] if isinstance(item, dict)),
        ]
    )
    decision = {
        "route": "code_edit",
        "intent_category": "project_edit",
        "host": host,
        "mutation_scope": "code_change",
        "provider": "project_index",
    }
    try:
        from tech_connector.services.domain_expert_service import select_domain_experts

        return select_domain_experts(expert_prompt, decision, limit=limit)
    except Exception:
        return []


def build_project_edit_agent_request(
    prompt: str,
    *,
    active_path: str | None = None,
    limit: int = 8,
) -> ProjectEditPlan:
    """Build the grounded edit request sent to the coding model."""

    from tech_connector.services.project_service import (
        build_project_edit_target_prompt,
        discover_edit_targets,
        format_edit_target_context,
    )

    from tech_connector.services.prompt.artifact_contract_service import restricts_live_mutation

    generated_artifact = (
        _project_edit_requires_patch(prompt)
        or _project_edit_requests_new_artifact_plan(prompt)
    ) and restricts_live_mutation(prompt)
    discovery = (
        _generated_artifact_project_discovery(prompt, active_path=active_path)
        if generated_artifact
        else _build_explicit_active_edit_discovery(
            prompt,
            active_path=active_path,
            limit=limit,
        )
    )
    if discovery is None:
        try:
            discovery = discover_edit_targets(prompt, active_path=active_path, limit=limit)
        except Exception as exc:
            discovery = _fallback_project_edit_discovery(
                prompt,
                active_path=active_path,
                error=exc,
            )
    discovery_context = format_edit_target_context(discovery)
    if not generated_artifact and _project_edit_needs_deep_intelligence(prompt, discovery):
        intelligence_packet = _build_project_edit_intelligence_packet(
            prompt,
            active_path=active_path,
            limit=limit,
        )
    else:
        intelligence_packet = _lightweight_project_edit_intelligence_packet(
            prompt,
            discovery,
        )
    adaptive_plan = build_code_agent_adaptive_plan(
        prompt,
        discovery=discovery,
        active_path=active_path,
        intelligence_packet=intelligence_packet,
    )
    domain_experts = select_code_agent_experts(
        prompt,
        discovery=discovery,
        active_path=active_path,
    )
    model_prompt = build_project_edit_target_prompt(
        question=prompt,
        discovery_context=discovery_context,
        active_path=None if generated_artifact else active_path,
        generated_artifact=generated_artifact,
        live_tree_mutation_allowed=not generated_artifact,
    )
    adaptive_section = render_code_agent_adaptive_plan(adaptive_plan)
    if adaptive_section:
        model_prompt = f"{model_prompt}\n\n{adaptive_section}\n"
    expert_section = render_code_agent_expert_context(domain_experts)
    if expert_section:
        model_prompt = f"{model_prompt}\n\n{expert_section}\n"
    intelligence_section = _render_project_edit_intelligence_packet(intelligence_packet)
    if intelligence_section:
        model_prompt = f"{model_prompt}\n\n{intelligence_section}\n"
    return ProjectEditPlan(
        prompt=prompt,
        active_path=active_path or "",
        discovery=discovery,
        discovery_context=discovery_context,
        intelligence_packet=intelligence_packet,
        adaptive_plan=adaptive_plan,
        domain_experts=domain_experts,
        success_contract=list(adaptive_plan.get("success_contract") or []),
        model_prompt=model_prompt,
        stages=[
            _stage("request", "Accepted project edit request"),
            _stage("code_intelligence", "Built IDE-style code intelligence packet"),
            _stage("target_discovery", "Gathered indexed target evidence"),
            _stage("expert_selection", "Selected code and domain expert lenses"),
            _stage("adaptive_planning", "Built objective-to-output code plan"),
            _stage("planning", "Prepared grounded coding-model prompt"),
        ],
    )
