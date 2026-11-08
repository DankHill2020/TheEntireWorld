"""Bounded whole-module generation for strongly classified structural tasks."""
from __future__ import annotations

import ast
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from tech_connector.services.project_edit_agent_part_01 import ProjectEditPromptStage
from tech_connector.services.structural_reasoning_lane_service import (
    classify_structural_reasoning_lane,
)


_MODULE_LANES = {
    "reachable_dependency_dfs",
    "validated_record_projection",
    "canonical_codec_boundary",
    "registry_integrity_cleanup",
    "shared_helper_delegation",
    "exact_rational_rounding",
}

_STRUCTURAL_FINDING_MARKERS = (
    "full-string ASCII match",
    "silently skips or filters a duplicate",
    "preserve the original",
    "virtual asset path",
    "public callable requires concrete type hints",
)


def _repair_bare_backslash_literals(source: str) -> str:
    """Escape a lone backslash between matching quotes; that token never parses."""
    return source.replace(r"'\'", r"'\\'").replace(r'"\"', r'"\\"')


def _public_surface(tree: ast.Module) -> set[str]:
    names = {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and not node.name.startswith("_")
    }
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        names.update(
            target.id
            for target in targets
            if isinstance(target, ast.Name) and target.id.isupper()
        )
    return names


def _preserve_plain_public_assignments(
    current_tree: ast.Module, proposed_tree: ast.Module
) -> ast.Module:
    """Keep an existing public constant's declaration kind source-compatible."""
    plain_names = {
        target.id
        for node in current_tree.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name) and target.id.isupper()
    }
    if not plain_names:
        return proposed_tree
    rewritten: list[ast.stmt] = []
    for node in proposed_tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id in plain_names
            and node.value is not None
        ):
            replacement = ast.Assign(targets=[node.target], value=node.value)
            rewritten.append(ast.copy_location(replacement, node))
        else:
            rewritten.append(node)
    proposed_tree.body = rewritten
    return ast.fix_missing_locations(proposed_tree)


def _needs_module_pass(lane: str, source: str, requirements: list[str]) -> bool:
    """Detect skeleton-level omissions without encoding an expected solution."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    lowered = source.casefold()
    requirement_text = " ".join(requirements).casefold()
    calls = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    if lane == "validated_record_projection":
        return not any(isinstance(node, ast.Raise) for node in ast.walk(tree))
    if lane == "canonical_codec_boundary":
        if "json.dumps" not in lowered and "json.loads" not in lowered:
            return False
        return not (
            "sort_keys" in lowered
            and "separators" in lowered
            and any(isinstance(node, ast.Raise) for node in ast.walk(tree))
        )
    if lane == "registry_integrity_cleanup":
        duplicate_key = False
        for mapping in (node for node in ast.walk(tree) if isinstance(node, ast.Dict)):
            keys = [
                key.value
                for key in mapping.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            ]
            duplicate_key = duplicate_key or len(keys) != len(set(keys))
        return duplicate_key or ".get(" in lowered
    if lane == "shared_helper_delegation":
        return "canonical_path" not in lowered
    if lane == "exact_rational_rounding":
        argument_truthiness = any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "bool"
            for node in ast.walk(tree)
        )
        return "divmod" not in calls or argument_truthiness
    if lane == "reachable_dependency_dfs":
        if any(token in requirement_text for token in ("shared helper", "dependency_order")):
            return "dependency_order" not in lowered
        return not (
            any(name in lowered for name in ("dfs", "visit"))
            and any(isinstance(node, ast.Raise) for node in ast.walk(tree))
        )
    return False


def generate_structural_modules(
    files: list[tuple[str, str, str]],
    plan: dict[str, Any],
    prompt: str,
    query_stage: Callable[..., Any],
    selected_model: str,
    settings: dict[str, Any],
    timeout: int,
) -> tuple[list[tuple[str, str, str]], list[dict[str, Any]], list[str]]:
    """Replace only shallow structural skeletons through the selected model route."""
    lane = classify_structural_reasoning_lane([prompt])
    if lane is None or lane.name not in _MODULE_LANES:
        return files, [], []
    chunks_by_path: dict[Path, list[dict[str, Any]]] = {}
    for chunk in plan.get("chunks") or []:
        path = str(chunk.get("path") or "")
        if path and chunk.get("kind") != "class":
            chunks_by_path.setdefault(Path(path).resolve(), []).append(chunk)
    if (
        settings.get("project_edit_first_pass")
        and len(chunks_by_path) > 1
        and all(
            any(chunk.get("kind") == "function" for chunk in chunks)
            and all(chunk.get("kind") in {"function", "module"} for chunk in chunks)
            and all(
                chunk.get("existing_declaration") is True
                and str(chunk.get("owner") or "").strip()
                and bool(chunk.get("resolution"))
                and all(
                    "deterministic" in str(reason).casefold()
                    for reason in chunk.get("resolution") or []
                )
                for chunk in chunks
                if chunk.get("kind") == "function"
            )
            for chunks in chunks_by_path.values()
        )
    ):
        # Whole-module generation is a poor first-pass route when a multi-file
        # plan has already resolved every requirement to existing callable
        # owners.  It duplicates the later focused repairs, widens scope, and a
        # syntax retry can consume most of the attempt budget before either
        # verified owner is touched.  Preserve module boundaries and let the
        # normal owner-scoped repair path handle these callables directly.
        return files, [], []
    updated = list(files)
    timings: list[dict[str, Any]] = []
    errors: list[str] = []
    for index, (path, original, source) in enumerate(list(updated)):
        chunks = chunks_by_path.get(Path(path).resolve(), [])
        requirements = [
            str(row.get("text") or "")
            for chunk in chunks
            for row in chunk.get("requirements") or []
            if isinstance(row, dict)
        ]
        if not chunks or not _needs_module_pass(lane.name, source, requirements):
            continue
        contract = {
            "lane": lane.name,
            "invariants": list(lane.invariants),
            "transition_contract": list(lane.transition_contract),
            "counterexamples": list(lane.counterexamples),
        }
        stage = ProjectEditPromptStage(
            key="structural_module_generation",
            label="Implementing complete structural owner module",
            system_prompt=(
                "Return JSON containing the complete final Python module source. "
                "Implement every approved requirement coherently across module-level "
                "constants and public callables. Preserve the existing public surface, "
                "signatures, and unrelated working behavior. Use only verified project "
                "interfaces and the Python standard library. Do not include tests, "
                "Markdown, explanations, placeholders, or expected benchmark outputs. "
                "Account for every supplied counterexample before returning source."
                " When integers exclude bool, isinstance(value, int) is insufficient; "
                "use type(value) is int semantics. Every identifier or path pattern "
                "must match the full string, never only a prefix. Preserve the original "
                "declaration kind of existing public module constants. For canonical "
                "JSON, json.dumps must include sort_keys=True and separators=(',', ':'). "
                "When output requires str(original_input), retain the original value and "
                "use a separate Path only for validation; do not stringify or resolve that "
                "Path. Invalid rows, duplicate normalized identities, wrong suffixes, and "
                "unsafe names must raise the requested exception, never continue, skip, or "
                "silently filter. Match filename suffixes case-insensitively. Do not invent "
                "nonnegative bounds for signed integer fields. Validate virtual container "
                "paths as raw slash-delimited text before Path normalization so traversal "
                "and repeated separators cannot disappear. When the approved grammar is "
                "[A-Za-z_][A-Za-z0-9_]*, validate every stem and virtual-path segment "
                "with re.fullmatch against exactly that ASCII grammar."
            ),
            user_prompt=json.dumps(
                {
                    "original_request": prompt,
                    "target_path": path,
                    "approved_requirements": requirements,
                    "structural_contract": contract,
                    "current_module": source,
                }
            ),
            num_ctx=8192,
            num_predict=2200,
            timeout=min(max(int(timeout), 1), 180),
            no_progress_seconds=45,
            response_format={
                "type": "object",
                "properties": {"source": {"type": "string", "minLength": 1}},
                "required": ["source"],
                "additionalProperties": False,
            },
            metadata={
                "structural_reasoning_lane": lane.name,
                "complete_source_budget": True,
                "disable_thinking": True,
                "inference_seed": 0,
            },
        )
        timing: dict[str, Any] = {}
        response = ""
        proposed: str | None = None
        try:
            response, timing = query_stage(
                stage,
                selected_model=selected_model,
                settings=settings,
                timeout=timeout,
            )
            payload = json.loads(response)
            proposed = payload.get("source") if isinstance(payload, dict) else None
            if isinstance(proposed, str):
                from tech_connector.services.model_source_transport_service import (
                    normalize_model_source_layout,
                )
                proposed = normalize_model_source_layout(proposed)
                proposed = _repair_bare_backslash_literals(proposed)
            try:
                proposed_tree = (
                    ast.parse(proposed) if isinstance(proposed, str) else None
                )
            except SyntaxError as syntax_error:
                timing.update(
                    stage="structural_module_generation",
                    path=path,
                    structural_reasoning_lane=lane.name,
                    source_rejections=[
                        f"SyntaxError before bounded correction: {syntax_error}"
                    ],
                    rejected_source=proposed,
                )
                timings.append(timing)
                retry_stage = ProjectEditPromptStage(
                    key="structural_module_syntax_repair",
                    label="Correcting structural module syntax",
                    system_prompt=(
                        "Return JSON containing the complete corrected Python module "
                        "source. Correct only syntax, indentation, and source transport "
                        "defects in the supplied proposal. Preserve all implemented "
                        "behavior, public declarations, validation, ordering, and "
                        "documentation. No Markdown or explanation."
                    ),
                    user_prompt=json.dumps(
                        {
                            "syntax_error": str(syntax_error),
                            "approved_requirements": requirements,
                            "structural_contract": contract,
                            "rejected_proposal": proposed,
                        }
                    ),
                    num_ctx=8192,
                    num_predict=2200,
                    timeout=min(max(int(timeout), 1), 120),
                    no_progress_seconds=45,
                    response_format=stage.response_format,
                    metadata={
                        "structural_reasoning_lane": lane.name,
                        "complete_source_budget": True,
                        "disable_thinking": True,
                        "inference_seed": 1,
                    },
                )
                response, timing = query_stage(
                    retry_stage,
                    selected_model=selected_model,
                    settings=settings,
                    timeout=timeout,
                )
                payload = json.loads(response)
                proposed = payload.get("source") if isinstance(payload, dict) else None
                if isinstance(proposed, str):
                    from tech_connector.services.model_source_transport_service import (
                        normalize_model_source_layout,
                    )
                    proposed = normalize_model_source_layout(proposed)
                    proposed = _repair_bare_backslash_literals(proposed)
                proposed_tree = (
                    ast.parse(proposed) if isinstance(proposed, str) else None
                )
            current_tree = ast.parse(source)
            if proposed_tree is None or not _public_surface(current_tree).issubset(
                _public_surface(proposed_tree)
            ):
                raise ValueError("proposed module removed an existing public declaration")
            proposed_tree = _preserve_plain_public_assignments(
                current_tree, proposed_tree
            )
            proposed = ast.unparse(proposed_tree) + "\n"
            from tech_connector.services.implementation_plan_quality_part_04 import (
                validate_generated_files_against_implementation_plan,
            )

            def findings_for(candidate_source: str) -> list[str]:
                candidate_files = list(updated)
                candidate_files[index] = (path, original, candidate_source)
                return [
                    finding
                    for finding in validate_generated_files_against_implementation_plan(
                        plan, candidate_files
                    )
                    if any(
                        marker in finding
                        for marker in _STRUCTURAL_FINDING_MARKERS
                    )
                ]

            structural_findings = findings_for(proposed)
            if structural_findings:
                edit_stage = ProjectEditPromptStage(
                    key="structural_module_focused_edit",
                    label="Applying structural counterexample findings",
                    system_prompt=(
                        "Return JSON with exactly edits: 1-8 old/new literal snippet "
                        "replacements against source_under_repair. Each old snippet must "
                        "match exactly once. Fix every supplied deterministic source finding "
                        "with the smallest edits. Preserve every unrelated byte, public "
                        "signature, passing behavior, validation, ordering, type hint, and "
                        "docstring. Do not return the whole module, tests, Markdown, or "
                        "explanations. Invalid and duplicate inputs must raise, never skip."
                    ),
                    user_prompt=json.dumps(
                        {
                            "approved_requirements": requirements,
                            "source_findings": structural_findings,
                            "source_under_repair": proposed,
                        }
                    ),
                    num_ctx=8192,
                    num_predict=1600,
                    timeout=min(max(int(timeout), 1), 120),
                    no_progress_seconds=45,
                    response_format={
                        "type": "object",
                        "properties": {
                            "edits": {
                                "type": "array",
                                "minItems": 1,
                                "maxItems": 8,
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "old": {"type": "string", "minLength": 1},
                                        "new": {"type": "string"},
                                    },
                                    "required": ["old", "new"],
                                    "additionalProperties": False,
                                },
                            }
                        },
                        "required": ["edits"],
                        "additionalProperties": False,
                    },
                    metadata={
                        "structural_reasoning_lane": lane.name,
                        "inference_seed": 2,
                        "disable_thinking": True,
                    },
                )
                edit_response, edit_timing = query_stage(
                    edit_stage,
                    selected_model=selected_model,
                    settings=settings,
                    timeout=timeout,
                )
                from tech_connector.services.literal_source_edit_service import (
                    apply_literal_source_edits,
                )
                edited, edit_errors = apply_literal_source_edits(
                    proposed, edit_response
                )
                edit_timing.update(
                    stage="structural_module_focused_edit",
                    path=path,
                    structural_reasoning_lane=lane.name,
                    source_findings=structural_findings,
                    source_rejections=edit_errors,
                )
                timings.append(edit_timing)
                if not edit_errors:
                    try:
                        edited_tree = ast.parse(edited)
                    except SyntaxError as edit_error:
                        edit_timing["source_rejections"] = [str(edit_error)]
                    else:
                        if _public_surface(current_tree).issubset(
                            _public_surface(edited_tree)
                        ):
                            remaining_findings = findings_for(edited)
                            if remaining_findings:
                                edit_timing["source_rejections"] = [
                                    "Transactional structural edit rolled back; "
                                    "deterministic findings remain.",
                                    *remaining_findings,
                                ]
                            else:
                                proposed = edited
                        else:
                            edit_timing["source_rejections"] = [
                                "Transactional structural edit rolled back; "
                                "an existing public declaration was removed."
                            ]
                retry_reasons = list(edit_timing.get("source_rejections") or [])
                if retry_reasons and not bool(
                    settings.get("project_edit_first_pass", False)
                ):
                    retry_payload = {
                        "approved_requirements": requirements,
                        "source_findings": structural_findings,
                        "previous_edit_rejection": retry_reasons,
                        "source_under_repair": proposed,
                    }
                    retry_stage = replace(
                        edit_stage,
                        label="Retrying structural counterexample edits",
                        user_prompt=json.dumps(retry_payload),
                        metadata={
                            **edit_stage.metadata,
                            "inference_seed": 3,
                        },
                    )
                    retry_response, retry_timing = query_stage(
                        retry_stage,
                        selected_model=selected_model,
                        settings=settings,
                        timeout=timeout,
                    )
                    retry_edited, retry_errors = apply_literal_source_edits(
                        proposed, retry_response
                    )
                    retry_timing.update(
                        stage="structural_module_focused_edit_retry",
                        path=path,
                        structural_reasoning_lane=lane.name,
                        source_findings=structural_findings,
                        source_rejections=retry_errors,
                    )
                    timings.append(retry_timing)
                    if not retry_errors:
                        try:
                            retry_tree = ast.parse(retry_edited)
                        except SyntaxError as retry_error:
                            retry_timing["source_rejections"] = [str(retry_error)]
                        else:
                            retry_remaining = findings_for(retry_edited)
                            if retry_remaining:
                                retry_timing["source_rejections"] = [
                                    "Alternate structural edit rolled back; "
                                    "deterministic findings remain.",
                                    *retry_remaining,
                                ]
                            elif _public_surface(current_tree).issubset(
                                _public_surface(retry_tree)
                            ):
                                proposed = retry_edited
                            else:
                                retry_timing["source_rejections"] = [
                                    "Alternate structural edit rolled back; "
                                    "an existing public declaration was removed."
                                ]
            updated[index] = (path, original, proposed)
            timing.update(
                stage=(
                    "structural_module_syntax_repair"
                    if timing.get("stage") == "structural_module_syntax_repair"
                    else "structural_module_generation"
                ),
                path=path,
                structural_reasoning_lane=lane.name,
            )
            timings.append(timing)
        except (ValueError, TypeError, SyntaxError, json.JSONDecodeError) as error:
            errors.append(f"{Path(path).name}: {error}")
            timing.update(
                stage="structural_module_generation",
                path=path,
                structural_reasoning_lane=lane.name,
                source_rejections=[f"{type(error).__name__}: {error}"],
                response_chars=len(response),
                **({"rejected_source": proposed} if isinstance(proposed, str) else {}),
            )
            timings.append(timing)
    return updated, timings, errors


__all__ = ["generate_structural_modules"]
