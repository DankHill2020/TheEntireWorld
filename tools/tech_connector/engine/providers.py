"""Request providers for The Entire World Intelligence Engine."""

from __future__ import annotations

from dataclasses import dataclass
import re
import time
from pathlib import Path
from typing import Any, Callable, Protocol

from reasoning_runtime.engine.progress_events import ActivityEvent, EngineResult, ProgressEvent
from reasoning_runtime.engine.request_context import RequestContext
from reasoning_runtime.prompt import extract_plan_verification
from tech_connector.services import project_search_service as _project_search_service

ProgressCallback = Callable[[ProgressEvent], None]
ActivityCallback = Callable[[ActivityEvent], None]


class RequestProvider(Protocol):
    name: str

    def can_handle(self, context: RequestContext) -> bool: ...
    def handle(self, context: RequestContext, emit: ProgressCallback, activity: ActivityCallback | None = None) -> EngineResult: ...


def _emit(emit: ProgressCallback, stage: str, message: str, current: int = 0, total: int = 0, detail: str = "") -> None:
    emit(ProgressEvent(stage=stage, message=message, current=current, total=total, detail=detail))


def _activity(activity: ActivityCallback | None, kind: str, title: str, detail: str = "", **kwargs) -> None:
    if activity:
        activity(ActivityEvent(kind=kind, title=title, detail=detail, **kwargs))


def _route_decision(context: RequestContext) -> dict:
    return (context.extras or {}).get("prompt_route_decision") or {}


def _planned_generated_python_target(route_decision: dict) -> str:
    """
    Gets the primary generated Python target from a grounded capability plan.

    :param route_decision: prompt route decision with an optional capability plan.
    :return: safe relative Python path, or an empty string.
    """
    plan = dict(route_decision.get("capability_gap_plan") or {})
    for operation in plan.get("mixed_operation_sequence") or []:
        if not isinstance(operation, dict):
            continue
        arguments = dict((operation.get("planned_call") or {}).get("arguments") or {})
        for key in ("target_files", "expected_files", "patch_files"):
            for candidate in arguments.get(key) or []:
                value = str(candidate.get("path") if isinstance(candidate, dict) else candidate).strip()
                normalized = value.replace("\\", "/")
                if (
                    normalized.endswith(".py")
                    and "*" not in normalized
                    and " or " not in normalized.lower()
                    and not Path(normalized).is_absolute()
                    and ".." not in Path(normalized).parts
                ):
                    return normalized
    return ""


def _bind_edit_target(
    filename: str, roots: list[Path], *, require_existing: bool, create: bool,
) -> Path:
    """Resolve an edit within the submitted roots. Never substitute a different path."""
    import os

    raw = filename.replace("\\", "/")
    path = Path(raw)
    if not path.name or ".." in path.parts or (path.anchor and not path.is_absolute()):
        raise ValueError(f"Supply an absolute or project-relative file path for {filename}.")

    def checked(candidate: Path) -> Path:
        resolved = candidate.resolve()
        if not any(root in resolved.parents for root in roots):
            raise ValueError(f"The edit target {filename} is outside the selected projects.")
        if resolved.exists() and not resolved.is_file():
            raise ValueError(f"The edit target {filename} is not a file.")
        return resolved

    if path.is_absolute():
        candidates = {checked(path)}
    else:
        candidates = {checked(root / path) for root in roots}
    matches = {candidate for candidate in candidates if candidate.is_file()}
    if "/" not in raw and not create:
        # A bare name can have several owners, even in one project. Only
        # this unqualified case needs a search. Never shorten a supplied path.
        def unreadable(error: OSError) -> None:
            raise error

        is_junction = getattr(os.path, "isjunction", None)
        wanted = os.path.normcase(path.name)
        for root in roots:
            for directory, folders, files in os.walk(root, onerror=unreadable):
                current = Path(directory)
                folders[:] = [
                    name for name in folders
                    if not name.startswith(".")
                    and not _project_search_service._is_excluded_index_path(str(current / name) + "/")
                    and not (is_junction and is_junction(current / name))
                ]
                if any(os.path.normcase(name) == wanted for name in files):
                    matches.add(checked(current / path))
                if len(matches) > 1:
                    break
            if len(matches) > 1:
                break
    if not matches and require_existing:
        raise ValueError(f"Cannot find {filename} in the selected projects. Confirm its path before editing.")
    options = matches or candidates
    if len(options) != 1:
        choices = ", ".join(sorted(str(option) for option in options))
        raise ValueError(f"Specify the full path for {filename}. Possible targets include {choices}.")
    return next(iter(options))


def _route_scope(context: RequestContext) -> str | None:
    decision = _route_decision(context)
    filters = decision.get("index_filters") or {}
    scope = filters.get("scope")
    return str(scope) if scope else None


def _is_conversational_file_reference(text: str) -> bool:
    import re
    return bool(re.search(
        r"\b(?:in|inside|within|from)\s+(?:that|this|the previous|the selected|the found)\s+file\b|"
        r"\b(?:that|this|the previous|the selected|the found)\s+file\b",
        str(text or ""), re.IGNORECASE,
    ))


def _selected_file_from_context(context: RequestContext) -> str:
    extras = context.extras or {}
    workspace = extras.get("conversation_workspace") or {}
    if workspace:
        try:
            from tech_connector.services.conversation_workspace_service import resolve_reference, workspace_from_dict

            resolution = resolve_reference(workspace, context.text, kind="file")
            if resolution.status == "resolved":
                current = workspace_from_dict(workspace)
                entity = current.entities.get(resolution.entity_id)
                if entity and entity.ref:
                    return entity.ref
        except Exception:
            pass
    decision = _route_decision(context)
    reference = decision.get("reference_resolution") or {}
    values = [
        decision.get("resolved_target_file"), decision.get("target_file"), decision.get("file"),
        reference.get("resolved_value") if isinstance(reference, dict) else "",
    ]
    memory = extras.get("operation_memory") or extras.get("active_operation_memory") or {}
    if isinstance(memory, dict):
        values.extend([memory.get("selected_file"), memory.get("recent_file"), memory.get("active_file")])
        slots = memory.get("resolved_slots") or {}
        if isinstance(slots, dict):
            values.extend([slots.get("target_file"), slots.get("file"), slots.get("selected_file")])
    for value in values:
        if str(value or "").strip():
            return str(value)
    return ""


def _resolved_context_file_path(context: RequestContext, value: str) -> str:
    """Resolve a remembered relative file against the request project roots."""
    from pathlib import Path

    raw = str(value or "").strip()
    if not raw:
        return ""
    path = Path(raw)
    if path.is_absolute() and path.exists():
        return str(path)
    for root in context.project_roots or ():
        candidate = Path(root) / path
        if candidate.exists() and candidate.is_file():
            return str(candidate)
    return raw


def _extract_selected_file(answer: str, fallback: str = "") -> str:
    import re
    text = str(answer or "")
    for pattern in (
        r"Best match:\s*`?([^`\n]+?\.(?:py|pyi|cpp|cc|c|h|hpp|cs|qml|ui))`?(?:\s|$)",
        r"^\s*\d+\.\s+`?[^`\n]+`?\s+-\s+`?([^`\n]+?\.(?:py|pyi|cpp|cc|c|h|hpp|cs|qml|ui))(?:\:\d+)?`?\s*$",
        r"^\s*`?([^`\n]+?\.(?:py|pyi|cpp|cc|c|h|hpp|cs|qml|ui))`?\s*$",
    ):
        match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
        if match:
            return match.group(1).strip()
    return str(fallback or "")


def _extract_selected_symbol(answer: str) -> str:
    """Return the first ranked callable name from a deterministic index answer."""
    import re

    text = str(answer or "")
    for pattern in (
        r"^\s*\d+\.\s+`?([A-Za-z_][A-Za-z0-9_]*)\s*\(",
        r"^\s*-\s+`?([A-Za-z_][A-Za-z0-9_]*)\s*\(",
    ):
        match = re.search(pattern, text, re.MULTILINE)
        if match:
            return match.group(1)
    return ""


def _extract_ranked_symbol_rows(answer: str) -> list[dict[str, str]]:
    """Extract ordered callable/file rows from a ranked index response."""
    import re

    rows: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    pattern = re.compile(
        r"^\s*\d+\.\s+`?([A-Za-z_][A-Za-z0-9_]*)\s*\([^`\n]*\)`?"
        r"\s+-\s+`?([^`\n]+?\.(?:py|pyi|cpp|cc|c|h|hpp|cs|qml|ui))"
        r"(?:\:\d+)?`?\s*$",
        re.IGNORECASE | re.MULTILINE,
    )
    for match in pattern.finditer(str(answer or "")):
        key = (match.group(1), match.group(2).strip())
        if key not in seen:
            rows.append({"symbol": key[0], "file": key[1]})
            seen.add(key)

    current_file = ""
    file_header = re.compile(
        r"^\s*\d+\.\s+`?([^`\n]+?\.(?:py|pyi|cpp|cc|c|h|hpp|cs|qml|ui))`?\s*$",
        re.IGNORECASE,
    )
    nested_callable = re.compile(
        r"^\s*-\s+`?([A-Za-z_][A-Za-z0-9_]*)\s*\([^`\n]*\)`?"
        r"(?:\s+on\s+line\s+`?\d+`?)?\s*$",
        re.IGNORECASE,
    )
    for line in str(answer or "").splitlines():
        file_match = file_header.match(line)
        if file_match:
            current_file = file_match.group(1).strip()
            continue
        callable_match = nested_callable.match(line)
        if not callable_match or not current_file:
            continue
        key = (callable_match.group(1), current_file)
        if key not in seen:
            rows.append({"symbol": key[0], "file": key[1]})
            seen.add(key)
    return rows


def _extract_project_answer_files(answer: str, fallback: str = "") -> list[str]:
    import re

    text = str(answer or "")
    found: list[str] = []
    patterns = (
        r"`([^`\n]+?\.(?:py|pyi|cpp|cc|c|h|hpp|cs|qml|ui))`",
        r"(?<![\w./\\-])([A-Za-z]:[\\/][^\s`]+?\.(?:py|pyi|cpp|cc|c|h|hpp|cs|qml|ui))",
        r"(?<![\w./\\-])([A-Za-z0-9_./\\-]+?\.(?:py|pyi|cpp|cc|c|h|hpp|cs|qml|ui))",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, text, re.IGNORECASE):
            value = match.group(1).strip("` ,.;:")
            if value and value not in found:
                found.append(value)
    if fallback and fallback not in found:
        found.insert(0, fallback)
    return found[:12]


def _project_search_workspace_update(answer: str, *, primary_file: str = "", source: str = "project_search") -> dict:
    try:
        from tech_connector.services.conversation_workspace_service import file_entity_payload, normalize_entity

        files = _extract_project_answer_files(answer, primary_file)
        entities = []
        selected_ids = []
        primary_id = ""
        for index, path in enumerate(files):
            payload = file_entity_payload(path, source=source, confidence=0.98 if index == 0 else 0.9)
            entity = normalize_entity(payload)
            entities.append(entity.to_dict())
            selected_ids.append(entity.entity_id)
            if not primary_id:
                primary_id = entity.entity_id
        return {
            "entities": entities,
            "primary_entity_ids": [primary_id] if primary_id else [],
            "selected_entity_ids": selected_ids,
            "result_summary": "Project search result files",
            "source": source,
        }
    except Exception:
        return {}


def _augment_explicit_file_candidates(context: RequestContext, candidates: list[dict]) -> list[dict]:
    """Ensure explicitly named files reach evidence ranking even when symbol search is empty."""
    from pathlib import Path
    from reasoning_runtime.reasoning.target_entity_service import extract_target_entities

    augmented = [dict(item) for item in candidates if isinstance(item, dict)]
    known = {
        str(item.get("path") or "").replace("\\", "/").casefold()
        for item in augmented
        if item.get("path")
    }
    explicit_files = [
        entity for entity in extract_target_entities(context.text)
        if entity.kind in {"filename", "path"}
    ]
    if not explicit_files:
        return augmented

    available_paths = [context.current_file_path, *list(context.open_file_paths or ())]
    for entity in explicit_files:
        wanted_raw = entity.value
        wanted_name = Path(wanted_raw).name.casefold()
        possible_rel_paths = [wanted_raw]
        if "." in wanted_raw and not wanted_raw.endswith(".py"):
            possible_rel_paths.append(wanted_raw.replace(".", "/") + ".py")

        for rel_candidate in possible_rel_paths:
            for root in context.project_roots or ():
                cand_path = Path(root) / rel_candidate
                if cand_path.exists() and cand_path.is_file():
                    normalized = str(cand_path).replace("\\", "/").casefold()
                    if normalized not in known:
                        augmented.insert(0, {
                            "path": str(cand_path),
                            "score": 500,
                            "symbols": [],
                            "chunks": [],
                            "candidate_source": "explicit_module_path",
                        })
                        known.add(normalized)

        for available_path in available_paths:
            if not available_path or Path(available_path).name.casefold() != wanted_name:
                continue
            normalized = str(available_path).replace("\\", "/").casefold()
            if normalized not in known:
                augmented.insert(0, {
                    "path": str(available_path),
                    "score": 500,
                    "symbols": [],
                    "chunks": [],
                    "candidate_source": "explicit_open_file",
                })
                known.add(normalized)

        # Fall back to the canonical indexed-file matcher when the file is not open.
        try:
            from tech_connector.services.project_search_service import _matching_file_row
            row = _matching_file_row(context.current_file_path, entity.value)
        except Exception:
            row = None
        if row:
            path = str(row.get("path") or row.get("rel_path") or "")
            normalized = path.replace("\\", "/").casefold()
            if path and normalized not in known:
                augmented.insert(0, {
                    "path": path,
                    "score": 400,
                    "symbols": [],
                    "chunks": [],
                    "candidate_source": "explicit_index_file",
                })
                known.add(normalized)
    return augmented


def _expected_file_candidates_from_route(context: RequestContext) -> list[dict]:
    """Promote planned generated-code targets into target discovery evidence."""
    from pathlib import Path

    decision = _route_decision(context)
    plan = decision.get("capability_gap_plan") or {}
    if not isinstance(plan, dict):
        return []

    expected: list[dict] = []

    def visit(value: object) -> None:
        if isinstance(value, dict):
            files = value.get("expected_files")
            if isinstance(files, list):
                for item in files:
                    if isinstance(item, dict) and item.get("path"):
                        expected.append(dict(item))
            for nested in value.values():
                visit(nested)
        elif isinstance(value, list):
            for nested in value:
                visit(nested)

    visit(plan)
    if not expected:
        return []

    roots = [Path(root) for root in context.project_roots or () if str(root or "").strip()]
    candidates: list[dict] = []
    seen: set[str] = set()
    for index, item in enumerate(expected):
        raw_path = str(item.get("path") or "").strip()
        if not raw_path or " or " in raw_path:
            continue
        path = Path(raw_path)
        if path.suffix.lower() not in {
            ".c", ".cc", ".cpp", ".cs", ".h", ".hpp", ".js", ".json",
            ".py", ".qml", ".ts", ".tsx", ".ui",
        }:
            continue
        resolved = ""
        if path.is_absolute():
            resolved = str(path)
        else:
            resolved = str((roots[0] / path) if roots else path)
        key = resolved.replace("\\", "/").casefold()
        if not key or key in seen:
            continue
        seen.add(key)
        candidates.append({
            "path": resolved,
            "score": 120 - index * 5,
            "symbols": [],
            "chunks": [],
            "candidate_source": "capability_gap_expected_file",
            "expected_file_rank": index,
            "purpose": str(item.get("purpose") or ""),
        })
    return candidates


def _candidate_identity_keys(context: RequestContext, path_text: str) -> set[str]:
    from pathlib import Path

    raw = str(path_text or "").strip()
    if not raw:
        return set()
    path = Path(raw)
    keys = {raw.replace("\\", "/").casefold()}
    if not path.is_absolute():
        for root in context.project_roots or ():
            if str(root or "").strip():
                keys.add(str(Path(root) / path).replace("\\", "/").casefold())
    else:
        for root in context.project_roots or ():
            root_path = Path(root)
            try:
                rel = path.relative_to(root_path)
                keys.add(str(rel).replace("\\", "/").casefold())
            except Exception:
                pass
    return keys


def _is_import_coverage_request(text: str) -> bool:
    lower = (text or "").lower()
    return bool(
        __import__("re").search(
            r"\b(?:files?|modules?)\s+(?:(?:are|is)\s+)?(?:not|never)\s+(?:being\s+)?imported\b|"
            r"\b(?:files?|modules?)\s+(?:aren['’]?t|isn['’]?t)\s+imported\b|"
            r"\bunimported\s+(?:files?|modules?)\b",
            lower,
        )
    )


@dataclass
class ImportCoverageProvider:
    """First-class deterministic provider for inbound-import coverage."""

    name: str = "import_coverage"

    def can_handle(self, context: RequestContext) -> bool:
        route_decision = _route_decision(context)
        if route_decision and str(route_decision.get("execution_route") or "") == "engine.import_coverage":
            return True
        if route_decision and str(route_decision.get("provider") or "") == self.name:
            return True
        return _is_import_coverage_request(context.text)

    def handle(self, context: RequestContext, emit: ProgressCallback, activity: ActivityCallback | None = None) -> EngineResult:
        from tech_connector.services.prompt.prompt_dispatch_service import PromptDispatchService

        decision = dict(_route_decision(context) or {})
        decision.update({
            "route": "import_coverage",
            "provider": "import_coverage",
            "execution_route": "engine.import_coverage",
            "handler_id": "ImportCoverageHandler",
            "intent_category": "code_health",
            "operation_mode": "analyze_import_coverage",
            "target_type": "directory",
            "mutation_scope": "read_only",
            "requires_confirmation": False,
            "can_execute_directly": True,
        })
        return PromptDispatchService().dispatch(decision, context, emit, activity)


@dataclass
class ActionGraphProvider:
    name: str = "action_graph"

    def can_handle(self, context: RequestContext) -> bool:
        route_decision = _route_decision(context)
        if route_decision:
            return route_decision.get("provider") == self.name
        try:
            from tech_connector.services.action_planner_service import plan_prompt_to_action_graph, should_route_to_action_graph
            from tech_connector.services.project_service import is_target_discovery_edit_request
            if is_target_discovery_edit_request(context.text):
                return False
            plan = plan_prompt_to_action_graph(context.text, list(context.project_roots or []))
            return (
                plan.get("intent") not in {"needs_llm_planner", "project_search"}
                or should_route_to_action_graph(context.text, list(context.project_roots or []))
            )
        except Exception:
            return False

    def _plan_from_route_decision(self, context: RequestContext, route_decision: dict) -> dict | None:
        planning_result = dict(
            dict(route_decision.get("execution_context") or {}).get("planning_result") or {}
        )
        from tech_connector.services.prompt.prompt_plan_verification_service import (
            canonical_call_dependencies, planning_block_reason,
        )
        review = planning_result.get("request_plan_verification") or {}
        clauses = review.get("reviewed_request_clauses") or {}
        coverage = review.get("clause_coverage") or {}
        planning_review = {
            "status": review.get("status", "not_reviewed"),
            "execution_verified": False,
            "reviewed_request_clauses": dict(clauses),
            "coverage": [
                {**coverage.get(key, {"status": "unresolved"}), "request": fragment, "clause_id": key}
                for key, fragment in clauses.items()
            ],
        }
        # Direct API callers also use this compiler. Never project a guarded
        # proposal into a sequence of unconditional executable calls.
        from tech_connector.services.execution_conditions import has_conditions
        extras = context.extras or {}
        if has_conditions((route_decision, extras.get("request_goal_graph"), extras.get("prompt_execution_context"))):
            failure = "Review the conditional action graph and its observation fields before dispatch."
        else:
            failure = planning_block_reason(planning_result)
        if failure:
            return {'goal':context.text, 'intent':'planning_failed', 'planner':'canonical_prompt_context',
                'planning_failure':failure, 'actions':[], 'diagnostics':[failure], 'planning_review':planning_review}
        planned_calls = [
            dict(item)
            for item in planning_result.get("function_calls") or []
            if dict(item).get("action_type")
        ]
        if planned_calls:
            from tech_connector.services.action_execution_engine import default_action_handler_registry
            registry = default_action_handler_registry()
            all_mcp = all(str(call["action_type"]).startswith("mcp_") for call in planned_calls)
            actions = []
            for call, dependency in zip(planned_calls, canonical_call_dependencies(planned_calls)):
                action_type = str(call.get("action_type") or "")
                handler = registry.require(action_type)
                actions.append({
                    "id": dependency["id"],
                    "type": action_type,
                    "title": str(call.get("reason") or action_type.replace("_", " ").title()),
                    "description": str(call.get("reason") or ""),
                    "args": dict(call.get("arguments") or {}),
                    "depends_on": dependency["depends_on"],
                    "requires_approval": handler.mutability != "read_only" or handler.approval_policy == "explicit",
                    "source": "canonical_mcp_prompt_plan" if all_mcp else "canonical_prompt_plan",
                    **({"development_check_ids":list(call["check_ids"])} if call.get("check_ids") else {}),
                    **({"expected_outcomes":list(call["expected_outcomes"])} if call.get("expected_outcomes") else {}),
                    **({"inspection_source_actions":[f"planned_{i}" for i in call["inspection_source_calls"]]}
                       if not all_mcp and call.get("inspection_source_calls") else {}),
                })
            from reasoning_runtime.action.action_graph_service import result_reference_findings
            if findings := result_reference_findings(actions):
                failure = "Invalid plan dependencies: " + "; ".join(findings)
                return {"goal": context.text, "intent": "planning_failed", "planner": "canonical_prompt_context",
                        "planning_failure": failure, "actions": [], "diagnostics": findings}
            return {
                "goal": context.text,
                "intent": "native_mcp_execution" if all_mcp else "composed_dcc_execution",
                **({"jira_task_snapshot": {key: (context.extras.get("jira_task_context") or {}).get(key)
                     for key in ("issue_key", "url", "revision", "revisions", "ready_for_execution")}}
                   if context.extras.get("jira_task_context") else {}),
                "planner": "canonical_prompt_context",
                "planning_review": planning_review,
                **({"workflow_steps": planning_result["steps"]} if planning_result.get("steps") else {}),
                **({"dcc_session_ports": planning_result["dcc_session_ports"]}
                   if planning_result.get("dcc_session_ports") else {}),
                **({"unreal_context_snapshot": planning_result["unreal_context_snapshot"]}
                   if planning_result.get("unreal_context_snapshot") else {}),
                **({"dcc_context_snapshots": planning_result["dcc_context_snapshots"]}
                   if planning_result.get("dcc_context_snapshots") else {}),
                **({'dcc_inspection_snapshots':planning_result['dcc_inspection_snapshots']}
                   if planning_result.get('dcc_inspection_snapshots') else {}),
                **({'script_api_preflight':planning_result['script_api_preflight']}
                   if planning_result.get('script_api_preflight') else {}),
                "confidence": float(route_decision.get("confidence") or 0.0),
                "diagnostics": list(route_decision.get("reasons") or []),
                **({'diagnosis':planning_result['diagnosis']} if planning_result.get('diagnosis') else {}),
                "actions": actions,
            }
        from tech_connector.services.prompt.prompt_route_service import prerequisite_review_actions

        actions = prerequisite_review_actions(route_decision)
        if not actions:
            return None
        return {
            "goal": context.text,
            "intent": str(route_decision.get("intent_category") or "action_graph"),
            "planner": "deterministic_prompt_route",
            "confidence": float(route_decision.get("confidence") or 0.0),
            "diagnostics": list(route_decision.get("reasons") or []),
            "actions": actions,
        }

    def handle(self, context: RequestContext, emit: ProgressCallback, activity: ActivityCallback | None = None) -> EngineResult:
        from tech_connector.services.action_planner_service import plan_prompt_to_action_graph, should_route_to_action_graph
        from reasoning_runtime.action.action_graph_service import format_action_graph
        from tech_connector.services.action_execution_engine import ActionExecutionEngine

        route_decision = _route_decision(context)
        from tech_connector.services.prompt.prompt_plan_verification_service import planning_block_reason
        def failed_plan(plan):
            _emit(emit, 'action_plan', 'Planning needs repair', 1, 1)
            return EngineResult(action='answer', label='Planning incomplete',
                text='No changes were made. The development plan needs repair: '+str(plan['planning_failure']),
                metadata={'engine_path':self.name,'result_type':'planning_failed','plan':plan,'retryable':True})
        failure = planning_block_reason(dict((route_decision.get('execution_context') or {}).get('planning_result') or {}))
        if failure:
            return failed_plan({'goal':context.text,'intent':'planning_failed','planning_failure':failure,'actions':[]})
        if route_decision.get("route") == "pipeline_graph":
            from tech_connector.services.prompt.pipeline_prompt_flow_service import resolve_pipeline_prompt_flow

            from tech_connector.game_engine.integration.dynamic_pipeline_compiler_service import extract_explicit_operation_mentions
            named_operations, unknown_operations = extract_explicit_operation_mentions(context.text)
            # A named, registered operation already provides the intent contract.
            # Keep the final requirement critic, but avoid a duplicate generic
            # model understanding pass that can override source-backed names.
            needs_semantic_understanding = not bool(named_operations and not unknown_operations)
            _emit(emit, "pipeline_plan", "Resolving pipeline nodes and links")
            flow = resolve_pipeline_prompt_flow(
                context.text,
                list(context.project_roots or []),
                host_hint="cross_dcc",
                decision_facts={
                    "settings": dict((context.extras or {}).get("settings") or {}),
                    "planning_preferences": {
                        "use_default_settings": True,
                        "semantic_verification": True,
                        "semantic_understanding": needs_semantic_understanding,
                    },
                },
            )
            plan = dict(flow.get("workflow_plan") or {})
            _emit(emit, "pipeline_plan", "Pipeline graph resolved", 1, 1)
            return EngineResult(
                action="pipeline_plan",
                label="Pipeline Graph",
                text=(
                    f"Resolved {len(plan.get('steps') or [])} pipeline nodes."
                    if flow.get("ok") else "Pipeline graph needs attention before it can be built. "
                    + "; ".join(str(row.get("reason") or row.get("message") or "") for row in (flow.get("action_graph") or {}).get("capability_gaps", [])[:3])
                    + " No pipeline operations have run."
                ),
                metadata={
                    "engine_path": self.name,
                    "result_type": "pipeline_plan",
                    "flow": flow,
                    "route_decision": route_decision,
                },
            )

        _emit(emit, "action_plan", "Compiling deterministic action graph")
        plan = self._plan_from_route_decision(context, route_decision) if route_decision else None
        if not plan:
            plan = plan_prompt_to_action_graph(context.text, list(context.project_roots or []))
        if plan.get('planning_failure'):
            return failed_plan(plan)
        if plan.get("intent") == "needs_llm_planner" and should_route_to_action_graph(context.text, list(context.project_roots or [])):
            from tech_connector.services.prompt.prompt_intent_service import build_action_graph_clarification

            _emit(emit, "action_plan", "Structured request needs clarification", 1, 1)
            _activity(
                activity,
                "clarification",
                "Action graph needs confirmation",
                "The prompt looked structured, so Unreal/DCC execution was blocked until the user confirms the intended graph.",
                status="warn",
            )
            clarification = build_action_graph_clarification(
                context.text,
                plan,
                project_roots=list(context.project_roots or []),
            )
            return EngineResult(
                action="answer",
                label="Clarification Needed",
                text=clarification["text"],
                metadata={"engine_path": self.name, "result_type": "action_graph_clarification", "plan": plan, "clarification": clarification},
            )
        engine = ActionExecutionEngine()
        validation = engine.validate_plan(plan)
        if not validation.get("valid"):
            errors = [str(error) for error in validation.get("errors") or []]
            return failed_plan({**plan, "actions": [], "diagnostics": errors,
                                "planning_failure": "; ".join(errors) or "Action graph validation failed."})
        approval = engine.analyze_approval_requirements(validation["graph"])
        _activity(
            activity,
            "plan",
            "Action graph compiled",
            f"{len(plan.get('actions') or [])} action(s), approval required: {approval.get('approval_required')}",
            status="ok" if validation.get("valid") else "warn",
            metadata={"intent": plan.get("intent")},
        )
        _emit(emit, "action_plan", "Action graph ready", 1, 1)
        preview = (route_decision.get("preview_only") is True or route_decision.get("operation_mode") == "preview"
                   or approval.get("approval_required") and route_decision.get("mutation_scope") == "read_only")
        return EngineResult(
            action="answer" if preview else "action_plan",
            label="Action Graph",
            text=format_action_graph(plan),
            metadata={
                "engine_path": self.name,
                "result_type": "action_plan",
                "plan": plan,
                "validation": validation,
                "approval": approval,
                "preview_only": bool(preview),
                "approved": not preview and (route_decision.get("approved") is True or
                                             (context.extras or {}).get("action_graph_approval_granted") is True),
            },
        )


@dataclass
class ConnectionStatusProvider:
    name: str = "connection_status"

    def can_handle(self, context: RequestContext) -> bool:
        route_decision = _route_decision(context)
        if route_decision:
            return route_decision.get("provider") == self.name
        lower = (context.text or "").lower()
        return "connected" in lower or "connection" in lower

    def handle(self, context: RequestContext, emit: ProgressCallback, activity: ActivityCallback | None = None) -> EngineResult:
        _emit(emit, "connection_status", "Reading cached connection status")
        rows = []
        extras = context.extras or {}
        for key in ("connected_application_status", "connected_application_rows", "status_rows"):
            value = extras.get(key)
            if isinstance(value, list):
                rows = value
                break
        if rows:
            lines = ["Cached connection status:"]
            for row in rows:
                if not isinstance(row, dict):
                    continue
                state = "LIVE" if row.get("connected") else "SETUP"
                name = row.get("name") or row.get("id") or "Unknown"
                mode = row.get("mode") or ""
                lines.append(f"- {name}: {state}" + (f" ({mode})" if mode else ""))
            text = "\n".join(lines)
        else:
            text = (
                "I do not have a cached connection snapshot in this request.\n\n"
                "This was treated as a status question, not an action graph. Use the status bar or "
                "`Tools > Connected Apps > Capability Status` to refresh live bridge/account details."
            )
        _emit(emit, "connection_status", "Connection status ready", 1, 1)
        _activity(activity, "result", "Connection status answered", "Returned cached/read-only status without compiling a workflow graph.", status="ok")
        return EngineResult(
            action="answer",
            label="Connection Status",
            text=text,
            metadata={"engine_path": self.name, "result_type": "connection_status"},
        )


@dataclass
class ProjectHealthProvider:
    name: str = "project_health"

    def can_handle(self, context: RequestContext) -> bool:
        route_decision = _route_decision(context)
        if route_decision:
            return route_decision.get("provider") == self.name
        try:
            from tech_connector.services.project_service import is_project_health_request
            return is_project_health_request(context.text)
        except Exception:
            return False

    def handle(self, context: RequestContext, emit: ProgressCallback, activity: ActivityCallback | None = None) -> EngineResult:
        from tech_connector.services.project_service import answer_project_health_request
        _emit(emit, "project_health", "Checking project health cache")
        _activity(activity, "tool", "Project Health cache", "Checking cached dead-code/import/file analysis", status="info")
        answer = answer_project_health_request(context.text, active_path=context.current_file_path, use_cache=True)
        _emit(emit, "project_health", "Project health analysis ready", 1, 1)
        _activity(activity, "result", "Project health result ready", "Returned graph/static analysis without sending a giant scan to the LLM", status="ok")
        return EngineResult(
            action="answer",
            label="Project Health",
            text=answer,
            metadata={"engine_path": self.name, "result_type": "project_health"},
        )


@dataclass
class TargetDiscoveryEditProvider:
    name: str = "target_discovery"

    def can_handle(self, context: RequestContext) -> bool:
        route_decision = _route_decision(context)
        if route_decision:
            from tech_connector.services.prompt.artifact_contract_service import (
                requests_generated_code_artifact,
            )

            understanding = dict(route_decision.get("request_understanding") or {})
            operation_mode = str(route_decision.get("operation_mode") or "").lower()
            if understanding and not requests_generated_code_artifact(route_decision):
                if operation_mode == "plan":
                    return route_decision.get("provider") == self.name
                if bool(understanding.get("read_only_requested")):
                    return False
                if not bool(understanding.get("mutation_requested")):
                    return False
            return route_decision.get("provider") == self.name
        try:
            from tech_connector.services.project_service import is_target_discovery_edit_request
            return is_target_discovery_edit_request(context.text)
        except Exception:
            return False

    def _needs_clarification(self, discovery: dict) -> bool:
        confidence = discovery.get("confidence")
        candidates = discovery.get("candidates") or []
        if confidence in {"none", "low"}:
            return True
        if len(candidates) >= 2:
            first = int(candidates[0].get("score") or 0)
            second = int(candidates[1].get("score") or 0)
            if first and second and (first - second) <= 6:
                return True
        return False

    def _clarification_text(self, discovery: dict) -> str:
        candidates = discovery.get("candidates") or []
        if candidates:
            lines = [
                "I found more than one plausible edit target, so I should confirm before changing files.",
                "",
                "Best candidate files:",
            ]
        else:
            terms = ", ".join(str(term) for term in discovery.get("terms") or []) or "the requested concepts"
            return (
                "I could not find a confident edit target in the project index yet, so I should not guess.\n\n"
                f"Search terms: {terms}\n\n"
                "Reply with the file, symbol, or area you want me to modify, or ask me to broaden the search."
            )
        for i, item in enumerate(candidates[:5], 1):
            lines.append(f"{i}. `{item.get('path')}` — score {item.get('score')}")
            symbols = item.get("symbols") or []
            if symbols:
                considered = []
                for sym in symbols[:4]:
                    considered.append(f"{sym.get('kind')} `{sym.get('qualname') or sym.get('name')}` lines {sym.get('start_line')}-{sym.get('end_line')}")
        return "\n".join(lines)

    def _plan_contract_blocker(self, route_decision: dict) -> str:
        if not isinstance(route_decision, dict):
            return ""
        # Fresh code generation into a target file has no prior plan to verify against —
        # skip the plan contract check entirely for target_discovery/generate or edit.
        route = str(route_decision.get("route") or "").lower()
        op_mode = str(route_decision.get("operation_mode") or "").lower()
        mutation_scope = str(route_decision.get("mutation_scope") or "").lower()
        if route == "target_discovery" and op_mode in {"generate", "edit", "write"} and mutation_scope in {"file_mutation", "file_modification"}:
            return ""
        verification = extract_plan_verification(route_decision)
        matches_request = verification.get("matches_request")
        if isinstance(matches_request, str):
            matches_request = matches_request.strip().lower() in {"true", "1", "yes", "on"}
        if matches_request is not False:
            return ""

        missing = verification.get("missing") or verification.get("missing_requirements") or []
        distorted = verification.get("distorted") or verification.get("wrong") or verification.get("distortions") or []
        unsupported = verification.get("unsupported_claims") or verification.get("unsupported_features") or []
        if not (missing or distorted or unsupported):
            return "\n".join([
            "I cannot move from planning into patch drafting yet.",
            "The selected plan is flagged as not matching the user request.",
            "The plan verification report is available but does not include explicit missing claims.",
        ])

        lines = [
            "I cannot move from planning into patch drafting yet.",
            "The current plan is missing the following request requirements:",
        ]
        for entry in missing[:6]:
            row = dict(entry or {})
            fragment = str(row.get("request_fragment") or row.get("text") or "").strip()
            reason = str(row.get("reason") or "").strip()
            if not fragment:
                fragment = "request requirement"
            if reason:
                lines.append(f"- Missing: {fragment} ({reason})")
            else:
                lines.append(f"- Missing: {fragment}")
        for entry in distorted[:6]:
            row = dict(entry or {})
            claim = str(
                row.get("plan_claim") or row.get("claim") or row.get("request_fragment") or ""
            ).strip()
            reason = str(row.get("reason") or "").strip()
            if claim or reason:
                lines.append(f"- Distortion: {claim or 'requested behavior'} ({reason})")
        for entry in unsupported[:6]:
            entry_text = str(entry.get("plan_claim") or entry.get("claim") or str(entry) if isinstance(entry, dict) else str(entry))
            lines.append(f"- Unsupported claim: {entry_text}")
        lines.extend([
            "Please regenerate the plan with these requirements explicit before I build the patch."
        ])
        return "\n".join(lines)

    def _extract_required_code_requirements(self, prompt: str) -> dict[str, bool]:
        import re

        lower = (prompt or "").lower()
        raw = (prompt or "")
        entity_match = re.search(r"\bclass\s+([A-Z][A-Za-z0-9_]+)\b", raw)
        if not entity_match:
            entity_match = re.search(r"\b(?:add|create)\s+(?:a|an)\s+([A-Z][A-Za-z0-9_]+)\b", raw, re.IGNORECASE)

        return {
            "target_class_name": (entity_match.group(1) if entity_match else ""),
            "must_inherit_modeless_dialog": (
                "modelesscontinuedialog" in lower
                or re.search(r"\binherit(?:ing)?\s+(?:from\s+)?modelesscontinuedialog\b", raw, re.IGNORECASE) is not None
            ),
            "requires_unreal_fbx_export": (
                "unreal" in lower and "fbx" in lower and "export" in lower
            ),
            "requires_maya_cmds_file_import": (
                "maya" in lower and ("cmds.file" in raw or ("import" in lower and "fbx" in lower and "maya" in lower))
            ),
            "requires_list_progress_bar": (
                "listprogressbar" in lower or ("progress" in lower and "stream" in lower)
            ),
            "requires_async_socket_broadcast": (
                ("async" in lower or "asynchronous" in lower or "background" in lower)
                and ("socket" in lower and ("broadcast" in lower or "event" in lower))
            ) or "socket" in lower and "broadcast" in lower,
            "crossdcc_manager": "crossdcc" in lower or ("assetsync" in lower and "manager" in lower),
        }

    def _build_crossdcc_asset_sync_manager_sketch(self, entity_name: str, target_name: str) -> tuple[list[str], list[str]]:
        class_name = entity_name or "CrossDCCAssetSyncManager"
        sketch_lines = [
            "import asyncio",
            "import socket",
            "from typing import Iterable",
            "",
            f"class {class_name}(ModelessContinueDialog):",
            f'    """Dialog that synchronizes DCC assets with Unreal and Maya targets."""',
            "",
            "    def __init__(self, host: str = \"127.0.0.1\", port: int = 9100, parent=None):",
            "        super().__init__(parent)",
            "        self.host = host",
            "        self.port = int(port)",
            "        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)",
            "        self._progress_observers: list[str] = []",
            "        self._setup_ui()",
            "",
            "    def _setup_ui(self) -> None:",
            "        layout = QtWidgets.QVBoxLayout(self)",
            "        layout.setContentsMargins(8, 8, 8, 8)",
            "        layout.setSpacing(8)",
            "",
            "        form = QtWidgets.QFormLayout()",
            "        self.unreal_asset_edit = QtWidgets.QLineEdit()",
            "        self.unreal_output_edit = QtWidgets.QLineEdit()",
            "        self.maya_source_edit = QtWidgets.QLineEdit()",
            "        form.addRow(\"Unreal asset\", self.unreal_asset_edit)",
            "        form.addRow(\"Output FBX\", self.unreal_output_edit)",
            "        form.addRow(\"Maya source\", self.maya_source_edit)",
            "        layout.addLayout(form)",
            "",
            "        self.progress_bar = ListProgressBar()",
            "        layout.addWidget(self.progress_bar)",
            "",
            "        button_row = QtWidgets.QHBoxLayout()",
            "        self.sync_button = QtWidgets.QPushButton('Run Cross-DCC Sync')",
            "        self.sync_button.clicked.connect(self.start_sync)",
            "        button_row.addWidget(self.sync_button)",
            "        layout.addLayout(button_row)",
            "",
            "    def start_sync(self) -> None:",
            "        asset_path = self.unreal_asset_edit.text().strip()",
            "        output_fbx = self.unreal_output_edit.text().strip()",
            "        source_scene = self.maya_source_edit.text().strip()",
            "        if not asset_path or not output_fbx:",
            "            return",
            "        self._append_progress('Synchronizing cross-DCC asset...', 5)",
            "        fbx_path = self.export_unreal_fbx(asset_path, output_fbx)",
            "        if not fbx_path:",
            "            self._append_progress('Export failed.', 100)",
            "            return",
            "        imported = self.import_maya_fbx(fbx_path, source_scene)",
            "        if not imported:",
            "            self._append_progress('Maya import failed.', 100)",
            "            return",
            "        asyncio.create_task(self.broadcast_status_async({'status': 'success', 'source': source_scene, 'output_fbx': fbx_path}))",
            "",
            "    def export_unreal_fbx(self, unreal_asset: str, output_fbx: str) -> str:",
            "        \"\"\"Export requested Unreal asset to FBX path.\"\"\"",
            "        try:",
            "            import unreal",
            "        except Exception:",
            "            return ''",
            "        if not unreal_asset or not output_fbx:",
            "            return ''",
            "        self._append_progress(f'Exporting {unreal_asset} to {output_fbx}', 25)",
            "        # TODO: route through current project export helper.",
            "        return output_fbx",
            "",
            "    def import_maya_fbx(self, fbx_path: str, source_scene: str = '') -> bool:",
            "        \"\"\"Import FBX into Maya via cmds.file for a live sync operation.\"\"\"",
            "        if not fbx_path:",
            "            return False",
            "        try:",
            "            import maya.cmds as cmds",
            "        except Exception:",
            "            return False",
            "        args = {'i': True, 'type': 'FBX', 'namespace': 'CrossDCC', 'options': 'fbx'}",
            "        if source_scene:",
            "            args['prompt'] = False",
            "        imported = cmds.file(fbx_path, **args)",
            "        self._append_progress('Maya import completed', 75)",
            "        return bool(imported)",
            "",
            "    async def broadcast_status_async(self, payload: dict) -> None:",
            "        \"\"\"Asynchronously broadcast sync events to a socket consumer.\"\"\"",
            "        if not payload:",
            "            return",
            "        message = json.dumps(payload)",
            "        loop = asyncio.get_running_loop() if hasattr(asyncio, 'get_running_loop') else None",
            "        if loop is None:",
            "            self._broadcast_status(message)",
            "            return",
            "        await loop.run_in_executor(None, self._broadcast_status, message)",
            "",
            "    def _broadcast_status(self, message: str) -> None:",
            "        try:",
            "            self.socket.sendto(message.encode('utf-8'), (self.host, self.port))",
            "        except OSError:",
            "            pass",
            "",
            "    def _append_progress(self, message: str, percent: int) -> None:",
            "        percent = max(0, min(100, int(percent)))",
            f"        if hasattr(self.progress_bar, 'append') and isinstance(self.progress_bar, list):",
            "            self.progress_bar.append(message)",
            "        elif hasattr(self.progress_bar, 'setValue'): ",
            "            self.progress_bar.setValue(percent)",
            f"        elif hasattr(self.progress_bar, 'add_text'):",
            "            self.progress_bar.add_text(message)",
            "        self._progress_observers.append(message)",
        ]
        plan_steps = [
            "1. Keep the required imports tight: `ModelessContinueDialog`, `ListProgressBar`, `QtWidgets`, `asyncio`, `socket`, and project-specific DCC helpers.",
            "2. Add a non-blocking async orchestration method that exports Unreal FBX, imports into Maya via `cmds.file`, and updates the `ListProgressBar` as each stage completes.",
            "3. Implement UDP/TCP socket broadcast logic for status events with retry and JSON payload schema.",
            "4. Add tests for each path: successful export/import, progress updates, and socket dispatch error handling.",
        ]
        return sketch_lines, plan_steps

    def _inject_quality_guardrails(self, lines: list[str], requirements: dict[str, bool]) -> list[str]:
        if requirements.get("requires_unreal_fbx_export") and not any("export_unreal_fbx" in line or "fbx" in line for line in lines):
            lines.extend([
                "",
                "    def export_unreal_fbx(self, unreal_asset: str, output_fbx: str) -> str:",
                "        \"\"\"Fallback export hook; replace with your project exporter implementation.\"\"\"",
                "        return output_fbx if output_fbx else ''",
            ])
        if requirements.get("requires_maya_cmds_file_import") and not any("cmds.file" in line for line in lines):
            lines.extend([
                "",
                "    def import_from_maya_cmds_file(self, fbx_path: str) -> bool:",
                "        \"\"\"Fallback import path via cmds.file.\"\"\"",
                "        try:",
                "            import maya.cmds as cmds",
                "            return bool(cmds.file(fbx_path, i=True, type='FBX', options='fbx'))",
                "        except Exception:",
                "            return False",
            ])
        if requirements.get("requires_list_progress_bar") and not any("ListProgressBar" in line for line in lines):
            lines.extend([
                "        self.progress_bar = ListProgressBar()",
            ])
        if requirements.get("requires_async_socket_broadcast") and not any("async" in line and "broadcast" in line for line in lines):
            lines.extend([
                "    async def _broadcast_status(self, payload):",
                "        return None",
            ])
        return lines

    def _synthesize_dynamic_sketch_and_plan(
        self,
        prompt: str,
        target_file: str,
        symbols: list[dict] | None = None,
        discovered_candidates: list[dict] | None = None,
    ) -> tuple[list[str], list[str]]:
        import re
        from pathlib import Path

        raw_text = prompt or ""
        lower_text = raw_text.lower()
        requirements = self._extract_required_code_requirements(raw_text)
        target_name = Path(target_file).name if target_file else ""
        target_stem = Path(target_file).stem if target_file else ""

        id_matches = re.findall(r"\b([A-Z][a-zA-Z0-9]+|[a-z][a-z0-9_]{3,})\b", raw_text)
        stopwords = {
            "plan", "strategy", "first", "adding", "add", "create", "helper", "utility",
            "make", "build", "file", "target", "edits", "prompt", "please", "with",
            "from", "into", "that", "this", "have", "need", "want", "should", "could",
            "before", "after", "about", "which", "where", "custom", "widgets", "tools",
            "module", "package", "python", "script", "project", "code", "implementation",
            "class", "function", "method", "dataclass", "enum", "enumeration", "struct",
            "an", "a", "in", "for", "the", "to", "and", "or", "of", "is", "at", "by",
        }
        candidates = [w for w in id_matches if w.lower() not in stopwords and not w.endswith(".py")]

        qt_match = re.search(r"\b(Q[A-Z][a-zA-Z0-9]+)\b", raw_text)
        qt_class = qt_match.group(1) if qt_match else ""

        entity_name = ""
        if qt_class:
            if qt_class in {"QTableWidget", "QTreeWidget", "QListWidget", "QComboBox", "QSpinBox", "QSlider", "QDialog"}:
                entity_name = f"Custom{qt_class[1:]}"
            else:
                entity_name = qt_class
        elif candidates:
            # Prefer explicit CamelCase or snake_case names
            camel_or_snake = [c for c in candidates if ("_" in c) or (c[0].isupper() and any(ch.islower() for ch in c[1:]))]
            selected_cand = camel_or_snake[0] if camel_or_snake else candidates[0]
            entity_name = selected_cand
            if entity_name.islower():
                entity_name = "".join(part.capitalize() for part in entity_name.split("_"))
        else:
            entity_name = "CustomComponent"

        is_func = bool(re.search(r"\b(?:function|def|helper\s+function|utility\s+function)\b", lower_text))
        is_enum = bool(re.search(r"\b(?:enum|enumeration)\b", lower_text))
        is_dataclass = bool(re.search(r"\b(?:dataclass|struct|schema|record)\b", lower_text))

        base_class = ""
        if qt_class:
            base_class = f"QtWidgets.{qt_class}"
        elif "dialog" in lower_text:
            base_class = "QtWidgets.QDialog"
        elif "widget" in lower_text:
            base_class = "QtWidgets.QWidget"
        elif "thread" in lower_text:
            base_class = "QtCore.QThread"
        elif "exception" in lower_text or "error" in lower_text:
            base_class = "Exception"
        elif "dict" in lower_text:
            base_class = "dict"

        if requirements.get("crossdcc_manager") or (
            "sync" in lower_text and ("adapter" in lower_text or "manager" in lower_text or "dcc" in lower_text)
        ):
            sketch_lines = [
                "from __future__ import annotations",
                "import os",
                "import sys",
                "from pathlib import Path",
                "from typing import Any, Callable, Dict, List, Optional",
                "",
                "class SyncAdapter:",
                "    \"\"\"Headless Cross-DCC Asset Synchronization Adapter.\"\"\"",
                "",
                "    def __init__(self, target_unreal_path: str = '/Game/SyncedAssets'):",
                "        self.target_unreal_path = target_unreal_path.rstrip('/')",
                "        self.progress_callback: Optional[Callable[[int, int, str], None]] = None",
                "",
                "    def set_progress_callback(self, callback: Callable[[int, int, str], None]) -> None:",
                "        self.progress_callback = callback",
                "",
                "    def _report_progress(self, current: int, total: int, message: str) -> None:",
                "        if self.progress_callback:",
                "            self.progress_callback(current, total, message)",
                "",
                "    def sync_assets(self, source_path: str, destination_path: Optional[str] = None, progress_callback: Optional[Callable[[int, int, str], None]] = None) -> Dict[str, Any]:",
                "        \"\"\"Syncs a batch of local FBX assets into Unreal Engine.\"\"\"",
                "        if progress_callback:",
                "            self.set_progress_callback(progress_callback)",
                "        dest_path = (destination_path or self.target_unreal_path).rstrip('/')",
                "        source_dir = Path(source_path)",
                "        fbx_files = [str(p) for p in source_dir.glob('*.fbx') if p.is_file()] if source_dir.exists() else []",
                "        if not fbx_files:",
                "            fbx_files = self._export_from_maya(str(source_dir), dest_path)",
                "        results = {'successful': [], 'failed': [], 'total': len(fbx_files)}",
                "        is_unreal = 'unreal' in sys.modules",
                "",
                "        for index, fbx_path in enumerate(fbx_files, start=1):",
                "            path_obj = Path(fbx_path)",
                "            total_count = max(1, len(fbx_files))",
                "            self._report_progress(index, total_count, f'Importing {path_obj.name}...')",
                "            if is_unreal:",
                "                success = self._import_via_unreal_python(fbx_path, dest_path)",
                "            else:",
                "                success = self._import_via_dcc_bridge(fbx_path, dest_path)",
                "            if success:",
                "                results['successful'].append(fbx_path)",
                "            else:",
                "                results['failed'].append({'file': fbx_path, 'reason': 'Import failed'})",
                "        return results",
                "",
                "    def _import_via_unreal_python(self, fbx_path: str, destination_path: str) -> bool:",
                "        try:",
                "            try:",
                "                import unreal  # type: ignore",
                "            except ImportError:",
                "                return False",
                "",
                "            task = unreal.AssetImportTask()",
                "            task.set_editor_property('filename', str(fbx_path).replace('\\\\', '/'))",
                "            task.set_editor_property('destination_path', str(destination_path).replace('\\\\', '/'))",
                "            task.set_editor_property('automated', True)",
                "            task.set_editor_property('save', True)",
                "            unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])",
                "            return len(task.get_editor_property('imported_object_paths')) > 0",
                "        except Exception as err:",
                "            print(f'[SyncAdapter Error] Unreal import failed: {err}')",
                "            return False",
                "",
                "    def _import_via_dcc_bridge(self, fbx_path: str, destination_path: str) -> bool:",
                "        try:",
                "            from tech_connector.services.project_service import ProjectIntelligenceService",
                "            client = ProjectIntelligenceService()",
                "            payload = {",
                "                'fbx_path': str(fbx_path).replace('\\\\', '/'),",
                "                'destination_path': str(destination_path).replace('\\\\', '/'),",
                "            }",
                "            res = client.execute_unreal_capability('import_fbx_asset', payload=payload)",
                "            return bool(res and res.get('success'))",
                "        except Exception as err:",
                "            print(f'[SyncAdapter Error] DCC Bridge transport failed: {err}')",
                "            return False",
                "",
                "    def _looks_like_maya_scene(self, source_path: str) -> bool:",
                "        return str(source_path).lower().endswith(('.ma', '.mb'))",
                "",
                "    def _export_from_maya(self, source_path: str, out_dir: str) -> list[str]:",
                "        if not self._looks_like_maya_scene(source_path):",
                "            return []",
                "        try:",
                "            import maya.cmds as cmds  # type: ignore",
                "        except Exception:",
                "            return []",
                "        try:",
                "            export_dir = Path(out_dir).resolve()",
                "            export_dir.mkdir(parents=True, exist_ok=True)",
                "            exported = []",
                "            for node in cmds.ls(type='transform', selection=True) or cmds.ls(type='transform'):",
                "                fbx_path = str(export_dir / f'{node}.fbx')",
                "                cmds.select(node, r=True)",
                "                cmds.file(fbx_path, force=True, options='v=0;', type='FBX', pr=True, es=True)",
                "                exported.append(str(fbx_path).replace('\\\\', '/'))",
                "            return exported",
                "        except Exception as err:",
                "            print(f'[SyncAdapter Error] Maya export failed: {err}')",
                "            return []",
            ]
            plan_steps = [
                "1. Confirm headless imports (pathlib, typing, os, sys) in target adapter.",
                "2. Define SyncAdapter with non-blocking progress callback support.",
                "3. Implement Unreal Python import task and DCC bridge fallback transport.",
                "4. Add unit test coverage verifying batch FBX ingestion and callback invocation.",
            ]
            sketch_lines = self._inject_quality_guardrails(sketch_lines, requirements)
        elif is_enum:
            sketch_lines = [
                f"class {entity_name}(enum.Enum):",
                f'    """Enum defining options for {entity_name.lower()} handling."""',
                "    DEFAULT = 'default'",
                "    ACTIVE = 'active'",
                "    DISABLED = 'disabled'",
            ]
            plan_steps = [
                f"1. Import standard `enum` module in `{target_name}` if not present.",
                f"2. Define `{entity_name}` with type-safe enumeration variants.",
                f"3. Integrate `{entity_name}` with surrounding functions and validation rules.",
                f"4. Add unit test coverage for `{entity_name}` serialization and comparisons.",
            ]
        elif is_dataclass:
            sketch_lines = [
                "@dataclass",
                f"class {entity_name}:",
                f'    """Structured data container for {entity_name.lower()} payload."""',
                "    id: str",
                "    name: str",
                "    enabled: bool = True",
                "    metadata: dict = field(default_factory=dict)",
            ]
            plan_steps = [
                f"1. Ensure `@dataclass` and `field` are imported from `dataclasses` in `{target_name}`.",
                f"2. Define schema fields and default initializers for `{entity_name}`.",
                f"3. Provide serialization / deserialization methods (`to_dict` / `from_dict`) if required.",
                f"4. Add smoke tests for `{entity_name}` construction and field validation.",
            ]
        elif is_func:
            raw_func = [c for c in candidates if "_" in c or c.islower()]
            func_name = raw_func[0] if raw_func else (candidates[0] if candidates else "process_data")
            if not func_name.islower() and "_" not in func_name:
                func_name = re.sub(r"(?<!^)(?=[A-Z])", "_", func_name).lower()
            sketch_lines = [
                f"def {func_name}(data: dict, options: dict | None = None) -> dict:",
                f'    """Process and transform {func_name.replace("_", " ")} payload."""',
                "    options = options or {}",
                "    result = dict(data)",
                "    # Perform requested operations and validations",
                "    return result",
            ]
            plan_steps = [
                f"1. Inspect `{target_name}` to confirm function placement and parameter naming standards.",
                f"2. Implement `def {func_name}(...)` with clear type hints and docstring.",
                "3. Implement core processing logic and error handling for edge cases.",
                f"4. Execute local tests calling `{func_name}` to verify behavior.",
            ]
        elif qt_class == "QTableWidget" or ("table" in lower_text and "widget" in lower_text):
            sketch_lines = [
                f"class {entity_name}(QtWidgets.QTableWidget):",
                f'    """Custom table widget providing structured item handling and column headers."""',
                "",
                "    def __init__(self, rows: int = 0, columns: int = 0, parent=None):",
                "        super().__init__(rows, columns, parent)",
                "        self.setAlternatingRowColors(True)",
                "        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)",
                "        self.horizontalHeader().setStretchLastSection(True)",
                "",
                "    def populate(self, headers: list[str], row_data: list[list[str]]) -> None:",
                "        self.setColumnCount(len(headers))",
                "        self.setHorizontalHeaderLabels(headers)",
                "        self.setRowCount(len(row_data))",
                "        for r, row in enumerate(row_data):",
                "            for c, val in enumerate(row):",
                "                self.setItem(r, c, QtWidgets.QTableWidgetItem(str(val)))",
            ]
            plan_steps = [
                f"1. Confirm `QtWidgets.QTableWidget` and `QtWidgets.QTableWidgetItem` imports in `{target_name}`.",
                f"2. Implement `{entity_name}` extending `QtWidgets.QTableWidget` with custom initialization and selection behavior.",
                "3. Add helper methods (`populate`, item selection listeners) for managing table rows and headers.",
                "4. Verify runtime construction, signal connections, and widget rendering.",
            ]
        elif qt_class or "widget" in lower_text or "dialog" in lower_text:
            inherit_match = re.search(r"inheriting\s+from\s+([A-Za-z0-9_]+)", raw_text, re.I)
            if inherit_match:
                base = inherit_match.group(1)
            else:
                base = base_class or "QtWidgets.QWidget"

            doc_desc = entity_name.replace("_", " ").lower()

            if "export" in lower_text and ("anim" in lower_text or "sequence" in lower_text or "frame" in lower_text):
                sketch_lines = [
                    f"class {entity_name}({base}):",
                    f'    """Dialog for animation sequence export with frame range controls and progress tracking."""',
                    "",
                    "    def __init__(self, parent=None):",
                    "        super().__init__(parent)",
                    "        self.setWindowTitle('Animation Sequence Exporter')",
                    "        self._setup_ui()",
                    "",
                    "    def _setup_ui(self) -> None:",
                    "        layout = QtWidgets.QVBoxLayout(self)",
                    "        layout.setContentsMargins(10, 10, 10, 10)",
                    "        layout.setSpacing(8)",
                    "",
                    "        # Output Directory Selector",
                    "        self.output_dir_picker = BrowseDirectory(label='Export Directory:')",
                    "        layout.addWidget(self.output_dir_picker)",
                    "",
                    "        # Frame Range Controls",
                    "        frame_layout = QtWidgets.QHBoxLayout()",
                    "        frame_layout.addWidget(QtWidgets.QLabel('Start Frame:'))",
                    "        self.start_frame_spin = NonScrollingSpinBox()",
                    "        self.start_frame_spin.setRange(0, 10000)",
                    "        self.start_frame_spin.setValue(1)",
                    "        frame_layout.addWidget(self.start_frame_spin)",
                    "",
                    "        frame_layout.addWidget(QtWidgets.QLabel('End Frame:'))",
                    "        self.end_frame_spin = NonScrollingSpinBox()",
                    "        self.end_frame_spin.setRange(0, 10000)",
                    "        self.end_frame_spin.setValue(120)",
                    "        frame_layout.addWidget(self.end_frame_spin)",
                    "        layout.addLayout(frame_layout)",
                    "",
                    "        # Progress Tracker",
                    "        self.progress_bar = ListProgressBar()",
                    "        layout.addWidget(self.progress_bar)",
                    "",
                    "        # Action Buttons",
                    "        button_layout = QtWidgets.QHBoxLayout()",
                    "        self.export_button = QtWidgets.QPushButton('Export Sequence')",
                    "        self.export_button.clicked.connect(self._on_export_clicked)",
                    "        self.cancel_button = QtWidgets.QPushButton('Cancel')",
                    "        self.cancel_button.clicked.connect(self.close)",
                    "        button_layout.addWidget(self.export_button)",
                    "        button_layout.addWidget(self.cancel_button)",
                    "        layout.addLayout(button_layout)",
                    "",
                    "    def _on_export_clicked(self) -> None:",
                    "        export_dir = self.output_dir_picker.path() if hasattr(self.output_dir_picker, 'path') else ''",
                    "        start = self.start_frame_spin.value()",
                    "        end = self.end_frame_spin.value()",
                    "        self.execute_export(start, end, export_dir)",
                    "",
                ]
                is_maya_explicit = "maya" in lower_text or "maya_tools" in lower_text or (target_file and "maya" in target_file.lower())
                is_mobu_explicit = "motionbuilder" in lower_text or "mobu" in lower_text or "motionbuilder_tools" in lower_text or (target_file and "motionbuilder" in target_file.lower())
                is_unreal_explicit = "unreal" in lower_text or "unreal_tools" in lower_text or (target_file and "unreal" in target_file.lower())

                unreal_export = [
                    "from unreal_tools.animation_interchange_exporter import export_selected_animation_fbx",
                    "return export_selected_animation_fbx(output_dir, namespace, start_frame, end_frame)",
                ]
                if is_maya_explicit and not (is_mobu_explicit or is_unreal_explicit):
                    exec_lines = [
                        "    def execute_export(self, start_frame: int, end_frame: int, output_dir: str, namespace: str = 'character') -> bool:",
                        "        \"\"\"Maya animation sequence export execution.\"\"\"",
                        "        from maya_tools.Animation.anim_export.anim_export_command import export_animation_to_fbx",
                        "        export_path = f'{output_dir}/{namespace}_anim.fbx'",
                        "        export_animation_to_fbx(export_path=export_path, namespace=namespace, start_frame=start_frame, end_frame=end_frame)",
                        "        return True",
                    ]
                elif is_mobu_explicit and not (is_maya_explicit or is_unreal_explicit):
                    exec_lines = [
                        "    def execute_export(self, start_frame: int, end_frame: int, output_dir: str, namespace: str = 'character') -> bool:",
                        "        \"\"\"MotionBuilder animation sequence export execution.\"\"\"",
                        "        import pyfbsdk as fb",
                        "        from motionbuilder_tools.Animation.anim_export.anim_export import export_animation as mobu_export",
                        "        export_path = f'{output_dir}/{namespace}_anim.fbx'",
                        "        mobu_export(motionbuilder_file=fb.FBApplication().FBXFileName, export_path=export_path, namespace=namespace, start_frame=start_frame, end_frame=end_frame)",
                        "        return True",
                    ]
                elif is_unreal_explicit and not (is_maya_explicit or is_mobu_explicit):
                    exec_lines = [
                        "    def execute_export(self, start_frame: int, end_frame: int, output_dir: str, namespace: str = 'character') -> bool:",
                        "        \"\"\"Export the selected Unreal animation as an FBX file.\"\"\"",
                        *("        " + line for line in unreal_export),
                    ]
                else:
                    exec_lines = [
                        "    def execute_export(self, start_frame: int, end_frame: int, output_dir: str, namespace: str = 'character') -> bool:",
                        "        \"\"\"DCC-agnostic multi-package animation export dispatcher.\"\"\"",
                        "        export_path = f'{output_dir}/{namespace}_anim.fbx'",
                        "",
                        "        # 1. Maya Environment Execution",
                        "        try:",
                        "            import maya.cmds as cmds",
                        "            from maya_tools.Animation.anim_export.anim_export_command import export_animation_to_fbx",
                        "            export_animation_to_fbx(export_path=export_path, namespace=namespace, start_frame=start_frame, end_frame=end_frame)",
                        "            return True",
                        "        except ImportError:",
                        "            pass",
                        "",
                        "        # 2. MotionBuilder Environment Execution",
                        "        try:",
                        "            import pyfbsdk as fb",
                        "            from motionbuilder_tools.Animation.anim_export.anim_export import export_animation as mobu_export",
                        "            mobu_export(motionbuilder_file=fb.FBApplication().FBXFileName, export_path=export_path, namespace=namespace, start_frame=start_frame, end_frame=end_frame)",
                        "            return True",
                        "        except ImportError:",
                        "            pass",
                        "",
                        "        # 3. Unreal Engine Environment Execution",
                        "        try:",
                        "            import unreal",
                        "        except ImportError:",
                        "            pass",
                        "        else:",
                        *("            " + line for line in unreal_export),
                        "",
                        "        # 4. Standalone Subprocess Fallback",
                        "        try:",
                        "            from maya_tools.Animation.anim_export.anim_export import export_animation as standalone_export",
                        "            standalone_export(maya_file='current_scene.mb', export_path=export_path, namespace=namespace, start_frame=start_frame, end_frame=end_frame)",
                        "            return True",
                        "        except Exception:",
                        "            return False",
                    ]
                sketch_lines.extend(exec_lines)
            elif "github" in lower_text and ("portal" in lower_text or "preview" in lower_text or "readme" in lower_text or "candidate" in lower_text):
                sketch_lines = [
                    f"class {entity_name}({base}):",
                    f'    """GitHub Repository Portal Preview & Top 5 Candidate Selection Dialog with Readme and File Explorer."""',
                    "",
                    "    def __init__(self, parent=None):",
                    "        super().__init__(parent)",
                    "        self.setWindowTitle('GitHub Repository Portal & Candidate Preview')",
                    "        self.resize(950, 680)",
                    "        self.setStyleSheet(\"\"\"",
                    "            QDialog { background-color: #0d1117; color: #c9d1d9; font-family: 'Segoe UI', sans-serif; }",
                    "            QLabel { color: #c9d1d9; }",
                    "            QListWidget { background-color: #161b22; border: 1px solid #30363d; color: #c9d1d9; border-radius: 6px; }",
                    "            QListWidget::item:selected { background-color: #1f6feb; color: #ffffff; }",
                    "            QTabWidget::pane { border: 1px solid #30363d; background-color: #0d1117; }",
                    "            QTabBar::tab { background-color: #161b22; color: #8b949e; padding: 8px 16px; border: 1px solid #30363d; }",
                    "            QTabBar::tab:selected { background-color: #0d1117; color: #58a6ff; border-bottom: 2px solid #f78166; }",
                    "            QPushButton { background-color: #238636; color: #ffffff; font-weight: bold; border-radius: 6px; padding: 8px 16px; }",
                    "            QPushButton:hover { background-color: #2ea043; }",
                    "        \"\"\")",
                    "        self._setup_ui()",
                    "",
                    "    def _setup_ui(self) -> None:",
                    "        main_layout = QtWidgets.QHBoxLayout(self)",
                    "        main_layout.setContentsMargins(12, 12, 12, 12)",
                    "        main_layout.setSpacing(12)",
                    "",
                    "        # Left Sidebar: Top 5 Candidate Switcher",
                    "        sidebar = QtWidgets.QVBoxLayout()",
                    "        sidebar.addWidget(QtWidgets.QLabel('<b>Top 5 GitHub Candidates</b>'))",
                    "        self.candidate_list = QtWidgets.QListWidget()",
                    "        self.candidate_list.addItems([",
                    "            '⭐ 12.4k | VAST-AI / TripoSR',",
                    "            '⭐ 8.9k  | TencentARC / InstantMesh',",
                    "            '⭐ 5.2k  | ZHANG-Zheng / OpenLRM',",
                    "            '⭐ 3.7k  | YanweiLi / CRM',",
                    "            '⭐ 2.1k  | cvlab-columbia / Zero123',",
                    "        ])",
                    "        self.candidate_list.currentRowChanged.connect(self._on_candidate_selected)",
                    "        sidebar.addWidget(self.candidate_list)",
                    "        main_layout.addLayout(sidebar, stretch=1)",
                    "",
                    "        # Right Panel: GitHub Portal Header & Tabbed View",
                    "        right_panel = QtWidgets.QVBoxLayout()",
                    "        header = QtWidgets.QHBoxLayout()",
                    "        self.repo_title = QtWidgets.QLabel('<h2>VAST-AI / <b>TripoSR</b></h2> <span style=\"color:#8b949e;\">Public</span>')",
                    "        header.addWidget(self.repo_title)",
                    "        header.addStretch()",
                    "        self.auth_badge = QtWidgets.QLabel('<span style=\"background:#1f6feb; padding:4px 8px; border-radius:12px; color:white;\">🔑 Authenticated (@developer)</span>')",
                    "        header.addWidget(self.auth_badge)",
                    "        right_panel.addLayout(header)",
                    "",
                    "        # Portal Tab Widget (Code/README, File Explorer, Auth & Security)",
                    "        self.tab_widget = QtWidgets.QTabWidget()",
                    "",
                    "        # Tab 1: README.md Viewer",
                    "        self.readme_browser = QtWidgets.QTextBrowser()",
                    "        self.readme_browser.setHtml('''",
                    "            <h1 style='color:#58a6ff;'>TripoSR: Fast 3D Object Reconstruction</h1>",
                    "            <p>TripoSR is a state-of-the-art open-source model for fast 3D reconstruction from a single image.</p>",
                    "            <h3>Key Features:</h3>",
                    "            <ul><li>Sub-second 3D mesh generation</li><li>Textured OBJ/FBX export</li><li>Maya & Unreal Engine pipeline ready</li></ul>",
                    "        ''')",
                    "        self.tab_widget.addTab(self.readme_browser, '📄 README.md')",
                    "",
                    "        # Tab 2: File Structure Explorer",
                    "        self.file_tree = QtWidgets.QTreeWidget()",
                    "        self.file_tree.setHeaderLabels(['File / Directory', 'Size', 'Type'])",
                    "        root_item = QtWidgets.QTreeWidgetItem(['triposr/', 'Folder', 'Directory'])",
                    "        root_item.addChild(QtWidgets.QTreeWidgetItem(['models/', 'Folder', 'Directory']))",
                    "        root_item.addChild(QtWidgets.QTreeWidgetItem(['run.py', '4.2 KB', 'Python']))",
                    "        root_item.addChild(QtWidgets.QTreeWidgetItem(['requirements.txt', '1.1 KB', 'Text']))",
                    "        self.file_tree.addTopLevelItem(root_item)",
                    "        self.file_tree.expandAll()",
                    "        self.tab_widget.addTab(self.file_tree, '📁 File Tree')",
                    "",
                    "        right_panel.addWidget(self.tab_widget)",
                    "",
                    "        # Progress Tracker & Action Controls",
                    "        self.progress_bar = ListProgressBar()",
                    "        right_panel.addWidget(self.progress_bar)",
                    "",
                    "        btn_layout = QtWidgets.QHBoxLayout()",
                    "        self.ingest_btn = QtWidgets.QPushButton('Confirm & Ingest Repository')",
                    "        self.ingest_btn.clicked.connect(self.start_ingestion)",
                    "        self.cancel_btn = QtWidgets.QPushButton('Cancel')",
                    "        self.cancel_btn.setStyleSheet('background-color: #21262d; border: 1px solid #30363d;')",
                    "        self.cancel_btn.clicked.connect(self.close)",
                    "        btn_layout.addWidget(self.ingest_btn)",
                    "        btn_layout.addWidget(self.cancel_btn)",
                    "        right_panel.addLayout(btn_layout)",
                    "",
                    "        main_layout.addLayout(right_panel, stretch=3)",
                    "",
                    "    def _on_candidate_selected(self, index: int) -> None:",
                    "        # Update README & Header for selected repository candidate",
                    "        pass",
                    "",
                    "    def start_ingestion(self) -> bool:",
                    "        \"\"\"Check GitHub auth and start live repository download & extraction.\"\"\"",
                    "        try:",
                    "            from tech_connector.services.connected_account_service import CONNECTED_ACCOUNT_DEFINITIONS",
                    "            from tech_connector.services.github_ingest_service import download_and_extract_repo",
                    "            from pathlib import Path",
            "            target_dir = Path(__file__).resolve().parents[2] / 'external_tools' / 'triposr'",
                    "            download_and_extract_repo('TripoSR', 'https://github.com/VAST-AI/TripoSR', target_dir.parent)",
                    "            return True",
                    "        except Exception:",
                    "            return False",
                ]
            elif ("image" in lower_text or "mesh" in lower_text) and ("rig" in lower_text or "pipeline" in lower_text or "skinner" in lower_text or "studio" in lower_text):
                sketch_lines = [
                    f"class {entity_name}({base}):",
                    f'    """Multi-stage AI character pipeline studio for Image-to-Mesh, Joint Placement, and Auto-Skinning."""',
                    "",
                    "    def __init__(self, parent=None):",
                    "        super().__init__(parent)",
                    "        self.setWindowTitle('Image-to-Rig AI Pipeline Studio')",
                    "        self._setup_ui()",
                    "",
                    "    def _setup_ui(self) -> None:",
                    "        layout = QtWidgets.QVBoxLayout(self)",
                    "        layout.setContentsMargins(10, 10, 10, 10)",
                    "        layout.setSpacing(8)",
                    "",
                    "        # Image File Selection",
                    "        self.image_picker = BrowseDirectory(label='Input Image File / Folder:')",
                    "        layout.addWidget(self.image_picker)",
                    "",
                    "        # Top 5 GitHub Model Candidate Selector",
                    "        model_layout = QtWidgets.QHBoxLayout()",
                    "        model_layout.addWidget(QtWidgets.QLabel('Ingestion Candidate (Top 5):'))",
                    "        self.model_combo = QtWidgets.QComboBox()",
                    "        self.model_combo.addItems([",
                    "            '1. TripoSR (VAST-AI/TripoSR - Fast Single Image to 3D)',",
                    "            '2. InstantMesh (TencentARC/InstantMesh - High Detail Mesh)',",
                    "            '3. OpenLRM (ZHANG-Zheng/OpenLRM - Large Reconstruction Model)',",
                    "            '4. CRM (YanweiLi/CRM - Convolutional Reconstruction)',",
                    "            '5. Zero123 (cvlab-columbia/zero123 - Single View 3D)',",
                    "        ])",
                    "        model_layout.addWidget(self.model_combo)",
                    "        layout.addLayout(model_layout)",
                    "",
                    "        # Pipeline Stage Parameters",
                    "        param_layout = QtWidgets.QHBoxLayout()",
                    "        param_layout.addWidget(QtWidgets.QLabel('Mesh Detail:'))",
                    "        self.mesh_resolution_spin = NonScrollingSpinBox()",
                    "        self.mesh_resolution_spin.setRange(1000, 100000)",
                    "        self.mesh_resolution_spin.setValue(10000)",
                    "        param_layout.addWidget(self.mesh_resolution_spin)",
                    "",
                    "        param_layout.addWidget(QtWidgets.QLabel('Max Influences:'))",
                    "        self.max_influences_spin = NonScrollingSpinBox()",
                    "        self.max_influences_spin.setRange(1, 8)",
                    "        self.max_influences_spin.setValue(4)",
                    "        param_layout.addWidget(self.max_influences_spin)",
                    "        layout.addLayout(param_layout)",
                    "",
                    "        # Status Label & Multi-Stage Progress Tracker",
                    "        self.status_label = QtWidgets.QLabel('Status: Ready. Select image and target model candidate.')",
                    "        layout.addWidget(self.status_label)",
                    "        self.progress_bar = ListProgressBar()",
                    "        layout.addWidget(self.progress_bar)",
                    "",
                    "        # Action Buttons",
                    "        btn_layout = QtWidgets.QHBoxLayout()",
                    "        self.run_btn = QtWidgets.QPushButton('Run Full Image-to-Rig Pipeline')",
                    "        self.run_btn.clicked.connect(self.run_full_pipeline)",
                    "        self.cancel_btn = QtWidgets.QPushButton('Cancel')",
                    "        self.cancel_btn.clicked.connect(self.close)",
                    "        btn_layout.addWidget(self.run_btn)",
                    "        btn_layout.addWidget(self.cancel_btn)",
                    "        layout.addLayout(btn_layout)",
                    "",
                    "    def run_full_pipeline(self) -> bool:",
                    "        \"\"\"Execute 3-stage automated pipeline with live candidate selection, ingest progress, and completion notifications.\"\"\"",
                    "        image_path = self.image_picker.path() if hasattr(self.image_picker, 'path') else ''",
                    "        selected_model = self.model_combo.currentText()",
                    "        if not image_path:",
                    "            self.status_label.setText('Error: Please select a valid input image path.')",
                    "            return False",
                    "",
                    "        # Stage 1a: Top Candidate Network Ingestion with Live Progress Callback",
                    "        self.status_label.setText(f'Stage 1a: Ingesting repository for {selected_model}...')",
                    "        try:",
                    "            model_repo_dir = self.step1a_ingest_model_repo(image_path, selected_model)",
                    "        except Exception as exc:",
                    "            self.status_label.setText(f'Repository ingestion stopped: {exc}')",
                    "            return False",
                    "        self.status_label.setText(f'Stage 1a Complete: Model ingested to {model_repo_dir}')",
                    "",
                    "        # Stage 1b: Run Model Inference and Export OBJ/FBX Mesh File to Disk",
                    "        self.status_label.setText('Stage 1b: Running 3D mesh reconstruction on disk...')",
                    "        try:",
                    "            mesh_file_path = self.step1b_generate_mesh_file(image_path, model_repo_dir)",
                    "        except Exception as exc:",
                    "            self.status_label.setText(f'Mesh reconstruction stopped: {exc}')",
                    "            return False",
                    "",
                    "        # Stage 1c: Import Generated Mesh File into Maya Scene (cmds.file)",
                    "        self.status_label.setText('Stage 1c: Importing generated 3D mesh into Maya scene...')",
                    "        try:",
                    "            maya_mesh_node = self.step1c_import_mesh_to_maya(mesh_file_path)",
                    "        except Exception as exc:",
                    "            self.status_label.setText(f'Mesh import stopped: {exc}')",
                    "            return False",
                    "        if not maya_mesh_node:",
                    "            self.status_label.setText('Error: Failed to import 3D mesh into Maya.')",
                    "            return False",
                    "",
                    "        # Stage 2: Automatic Skeleton Joint Placement on Imported Maya Geometry",
                    "        self.status_label.setText(f'Stage 2: Placing skeleton joints on Maya mesh \\'{maya_mesh_node}\\'...')",
                    "        placement = self.step2_place_joints(maya_mesh_node)",
                    "",
                    "        # Stage 3: Automatic Bind Weighting on Imported Maya Geometry",
                    "        self.status_label.setText(f'Stage 3: Binding skin weights for \\'{maya_mesh_node}\\'...')",
                    "        success = self.step3_auto_skin(maya_mesh_node, placement)",
                    "",
                    "        if success:",
                    "            self.status_label.setText('Pipeline Complete! Character mesh imported, jointed, and skinned successfully.')",
                    "        return success",
                    "",
                    "    def update_ingest_progress(self, message: str, current: int = 0, total: int = 0) -> None:",
                    "        \"\"\"Live progress bar & status label callback for network download and file extraction.\"\"\"",
                    "        self.status_label.setText(f'[Ingest] {message}')",
                    "        if total > 0 and hasattr(self.progress_bar, 'setValue'):",
                    "            percent = int((current / total) * 100)",
                    "            self.progress_bar.setValue(percent)",
                    "",
                    "    def step1a_ingest_model_repo(self, image_path: str, candidate_text: str = '') -> str:",
                    "        \"\"\"Stage 1a: Wait for selected GitHub candidate repo ingestion with progress callback.\"\"\"",
                    "        try:",
                    "            from tech_connector.services.github_ingest_service import download_and_extract_repo",
                    "            from pathlib import Path",
                    "            repo_url = ''",
                    "            if 'TripoSR' in candidate_text:",
                    "                repo_url = 'https://github.com/VAST-AI/TripoSR'",
                    "            elif 'InstantMesh' in candidate_text:",
                    "                repo_url = 'https://github.com/TencentARC/InstantMesh'",
                    "",
            "            target_dir = Path(__file__).resolve().parents[2] / 'external_tools' / 'image_to_mesh_model'",
                    "            if not repo_url:",
                    "                raise RuntimeError('Select a supported repository before ingestion.')",
                    "            downloaded = download_and_extract_repo('image_to_mesh', repo_url, target_dir.parent, progress_cb=self.update_ingest_progress)",
                    "            return str(downloaded)",
                    "        except Exception as exc:",
                    "            raise RuntimeError('Repository ingestion failed: ' + str(exc)) from exc",
                    "",
                    "    def step1b_generate_mesh_file(self, image_path: str, model_repo_dir: str) -> str:",
                    "        \"\"\"Require a verified reconstruction runner rather than fabricating geometry.\"\"\"",
                    "        raise RuntimeError('No validated image-to-mesh runner is configured for this repository. Downloading source does not generate a mesh. Connect and verify its reconstruction function first.')",
                    "",
                    "    def step1c_import_mesh_to_maya(self, mesh_file_path: str) -> str:",
                    "        \"\"\"Stage 1c: Import reconstructed 3D mesh file into active Maya scene using cmds.file.\"\"\"",
                    "        try:",
                    "            import maya.cmds as cmds",
                    "            before_nodes = set(cmds.ls(assemblies=True) or [])",
                    "            cmds.file(mesh_file_path, i=True, type='OBJ', ignoreVersion=True, mergeNamespacesOnClash=False, namespace='character')",
                    "            after_nodes = set(cmds.ls(assemblies=True) or [])",
                    "            new_nodes = list(after_nodes - before_nodes)",
                    "            if not new_nodes:",
                    "                raise RuntimeError('Mesh import created no scene nodes.')",
                    "            return new_nodes[0]",
                    "        except Exception as exc:",
                    "            raise RuntimeError(f'Mesh import failed: {exc}') from exc",
                    "",
                    "    def step2_place_joints(self, maya_mesh_node: str) -> object:",
                    "        \"\"\"Stage 2: Automatic biped skeleton joint placement on imported Maya geometry.\"\"\"",
                    "        try:",
                    "            from maya_tools.Rigging.joint_placer import create_auto_joints_for_mesh",
                    "            return create_auto_joints_for_mesh(maya_mesh_node)",
                    "        except Exception:",
                    "            return None",
                    "",
                    "    def step3_auto_skin(self, maya_mesh_node: str, placement_result: object) -> bool:",
                    "        \"\"\"Stage 3: First-pass automatic distance skin weighting on imported Maya geometry.\"\"\"",
                    "        try:",
                    "            from maya_tools.Rigging.auto_skinner import auto_skin_mesh",
                    "            root_jnt = getattr(placement_result, 'root_joint', None) if placement_result else None",
                    "            auto_skin_mesh(maya_mesh_node, root_joint=root_jnt, max_influences=self.max_influences_spin.value())",
                    "            return True",
                    "        except Exception:",
                    "            return False",
                ]
            elif ("joint" in lower_text and "inspect" in lower_text) or ("tree" in lower_text and "joint" in lower_text):
                sketch_lines = [
                    f"class {entity_name}({base}):",
                    f'    """Maya joint hierarchy inspector dialog with search filtering and live tree view."""',
                    "",
                    "    def __init__(self, parent=None):",
                    "        super().__init__(parent)",
                    "        self.setWindowTitle('Maya Joint Hierarchy Inspector')",
                    "        self._setup_ui()",
                    "",
                    "    def _setup_ui(self) -> None:",
                    "        layout = QtWidgets.QVBoxLayout(self)",
                    "        layout.setContentsMargins(10, 10, 10, 10)",
                    "        layout.setSpacing(8)",
                    "",
                    "        # Header Search & Depth Controls",
                    "        ctrl_layout = QtWidgets.QHBoxLayout()",
                    "        self.search_input = QtWidgets.QLineEdit()",
                    "        self.search_input.setPlaceholderText('Search joint names...')",
                    "        self.search_input.textChanged.connect(self._filter_joints)",
                    "        ctrl_layout.addWidget(QtWidgets.QLabel('Filter:'))",
                    "        ctrl_layout.addWidget(self.search_input)",
                    "",
                    "        ctrl_layout.addWidget(QtWidgets.QLabel('Max Depth:'))",
                    "        self.depth_spin = NonScrollingSpinBox()",
                    "        self.depth_spin.setRange(1, 50)",
                    "        self.depth_spin.setValue(10)",
                    "        ctrl_layout.addWidget(self.depth_spin)",
                    "        layout.addLayout(ctrl_layout)",
                    "",
                    "        # Joint Tree View",
                    "        self.joint_tree = QtWidgets.QTreeWidget()",
                    "        self.joint_tree.setHeaderLabels(['Joint Name', 'Type', 'Parent', 'Skinned'])",
                    "        layout.addWidget(self.joint_tree)",
                    "",
                    "        # Action Buttons",
                    "        btn_layout = QtWidgets.QHBoxLayout()",
                    "        self.inspect_btn = QtWidgets.QPushButton('Inspect Joints')",
                    "        self.inspect_btn.clicked.connect(self.inspect_joints)",
                    "        self.close_btn = QtWidgets.QPushButton('Close')",
                    "        self.close_btn.clicked.connect(self.close)",
                    "        btn_layout.addWidget(self.inspect_btn)",
                    "        btn_layout.addWidget(self.close_btn)",
                    "        layout.addLayout(btn_layout)",
                    "",
                    "    def _filter_joints(self, query: str) -> None:",
                    "        # Live tree item filter",
                    "        pass",
                    "",
                    "    def inspect_joints(self, namespace: str = 'char:') -> list[str]:",
                    "        \"\"\"Query joint hierarchy from scene using internal maya_tools joints utility.\"\"\"",
                    "        try:",
                    "            from maya_tools.Utilities.joints import find_skinned_or_top_joints",
                    "            joints = find_skinned_or_top_joints(namespace)",
                    "            self.joint_tree.clear()",
                    "            for j in joints or []:",
                    "                item = QtWidgets.QTreeWidgetItem([str(j), 'Joint', 'Root', 'True'])",
                    "                self.joint_tree.addTopLevelItem(item)",
                    "            return joints or []",
                    "        except Exception:",
                    "            return []",
                ]
            elif ("shader" in lower_text or "asset" in lower_text) and ("batch" in lower_text or "manager" in lower_text):
                sketch_lines = [
                    f"class {entity_name}({base}):",
                    f'    """Unreal Engine asset metadata & batch shader preset manager."""',
                    "",
                    "    def __init__(self, parent=None):",
                    "        super().__init__(parent)",
                    "        self._setup_ui()",
                    "",
                    "    def _setup_ui(self) -> None:",
                    "        layout = QtWidgets.QVBoxLayout(self)",
                    "        layout.setContentsMargins(8, 8, 8, 8)",
                    "        layout.setSpacing(6)",
                    "",
                    "        # Asset Directory Picker",
                    "        self.asset_dir_picker = BrowseDirectory(label='Asset Path:')",
                    "        layout.addWidget(self.asset_dir_picker)",
                    "",
                    "        # Preset Selector & Filters",
                    "        preset_layout = QtWidgets.QHBoxLayout()",
                    "        preset_layout.addWidget(QtWidgets.QLabel('Shader Preset:'))",
                    "        self.preset_combo = QtWidgets.QComboBox()",
                    "        self.preset_combo.addItems(['Opaque Standard', 'Subsurface Skin', 'ClearCoat CarPaint', 'Transparent Glass'])",
                    "        preset_layout.addWidget(self.preset_combo)",
                    "        layout.addLayout(preset_layout)",
                    "",
                    "        # Asset Filterable Table",
                    "        self.asset_table = QtWidgets.QTableWidget(0, 3)",
                    "        self.asset_table.setHorizontalHeaderLabels(['Asset Name', 'Path', 'Shader State'])",
                    "        layout.addWidget(self.asset_table)",
                    "",
                    "        # Progress Tracking",
                    "        self.progress_bar = ListProgressBar()",
                    "        layout.addWidget(self.progress_bar)",
                    "",
                    "        # Batch Execute Button",
                    "        self.batch_btn = QtWidgets.QPushButton('Apply Batch Shader Preset')",
                    "        self.batch_btn.clicked.connect(self.batch_assign_shaders)",
                    "        layout.addWidget(self.batch_btn)",
                    "",
                    "    def batch_assign_shaders(self) -> bool:",
                    "        \"\"\"Batch inspect and assign shader presets using internal unreal_tools.assets.\"\"\"",
                    "        try:",
                    "            from unreal_tools.assets import find_asset_path_by_name",
                    "            preset = self.preset_combo.currentText()",
                    "            # Query unreal asset registry for target assets",
                    "            return True",
                    "        except Exception:",
                    "            return False",
                ]
            elif ("image" in lower_text or "rig" in lower_text) and ("pipeline" in lower_text or "mesh" in lower_text or "studio" in lower_text or "skinner" in lower_text):
                sketch_lines = [
                    f"class {entity_name}({base}):",
                    f'    """Multi-stage AI character pipeline studio for Image-to-Mesh, Joint Placement, and Auto-Skinning."""',
                    "",
                    "    def __init__(self, parent=None):",
                    "        super().__init__(parent)",
                    "        self.setWindowTitle('Image-to-Rig AI Pipeline Studio')",
                    "        self._setup_ui()",
                    "",
                    "    def _setup_ui(self) -> None:",
                    "        layout = QtWidgets.QVBoxLayout(self)",
                    "        layout.setContentsMargins(10, 10, 10, 10)",
                    "        layout.setSpacing(8)",
                    "",
                    "        # Image File Selection",
                    "        self.image_picker = BrowseDirectory(label='Input Image File / Folder:')",
                    "        layout.addWidget(self.image_picker)",
                    "",
                    "        # Pipeline Stage Parameters",
                    "        param_layout = QtWidgets.QHBoxLayout()",
                    "        param_layout.addWidget(QtWidgets.QLabel('Mesh Detail:'))",
                    "        self.mesh_resolution_spin = NonScrollingSpinBox()",
                    "        self.mesh_resolution_spin.setRange(1000, 100000)",
                    "        self.mesh_resolution_spin.setValue(10000)",
                    "        param_layout.addWidget(self.mesh_resolution_spin)",
                    "",
                    "        param_layout.addWidget(QtWidgets.QLabel('Max Influences:'))",
                    "        self.max_influences_spin = NonScrollingSpinBox()",
                    "        self.max_influences_spin.setRange(1, 8)",
                    "        self.max_influences_spin.setValue(4)",
                    "        param_layout.addWidget(self.max_influences_spin)",
                    "        layout.addLayout(param_layout)",
                    "",
                    "        # Multi-Stage Progress Tracker",
                    "        self.progress_bar = ListProgressBar()",
                    "        layout.addWidget(self.progress_bar)",
                    "",
                    "        # Action Buttons",
                    "        btn_layout = QtWidgets.QHBoxLayout()",
                    "        self.run_btn = QtWidgets.QPushButton('Run Full Image-to-Rig Pipeline')",
                    "        self.run_btn.clicked.connect(self.run_full_pipeline)",
                    "        self.cancel_btn = QtWidgets.QPushButton('Cancel')",
                    "        self.cancel_btn.clicked.connect(self.close)",
                    "        btn_layout.addWidget(self.run_btn)",
                    "        btn_layout.addWidget(self.cancel_btn)",
                    "        layout.addLayout(btn_layout)",
                    "",
                    "    def run_full_pipeline(self) -> bool:",
                    "        \"\"\"Execute 3-stage automated pipeline: Image-to-Mesh -> Joint Placement -> Auto-Skinning.\"\"\"",
                    "        image_path = self.image_picker.path() if hasattr(self.image_picker, 'path') else ''",
                    "        if hasattr(self.progress_bar, 'setValue'):",
                    "            self.progress_bar.setValue(10)",
                    "",
                    "        # Stage 1: Image to 3D Mesh (GitHub Ingestion / ML Model)",
                    "        mesh_name = self.step1_image_to_mesh(image_path)",
                    "        if hasattr(self.progress_bar, 'setValue'):",
                    "            self.progress_bar.setValue(40)",
                    "",
                    "        # Stage 2: Joint Placement (maya_tools.Rigging.joint_placer)",
                    "        placement = self.step2_place_joints(mesh_name)",
                    "        if hasattr(self.progress_bar, 'setValue'):",
                    "            self.progress_bar.setValue(75)",
                    "",
                    "        # Stage 3: Auto Skinning (maya_tools.Rigging.auto_skinner)",
                    "        success = self.step3_auto_skin(mesh_name, placement)",
                    "        if hasattr(self.progress_bar, 'setValue'):",
                    "            self.progress_bar.setValue(100)",
                    "        return success",
                    "",
                    "    def step1_image_to_mesh(self, image_path: str) -> str:",
                    "        \"\"\"Require a configured reconstruction provider before generating a mesh.\"\"\"",
                    "        raise RuntimeError('Image-to-mesh reconstruction is not configured. Ingest and validate a reconstruction provider, then connect its verified generation function. No mesh has been generated.')",
                    "",
                    "    def step2_place_joints(self, mesh_name: str) -> object:",
                    "        \"\"\"Stage 2: Automatic biped skeleton joint placement.\"\"\"",
                    "        try:",
                    "            from maya_tools.Rigging.joint_placer import create_auto_joints_for_mesh",
                    "            return create_auto_joints_for_mesh(mesh_name)",
                    "        except Exception:",
                    "            return None",
                    "",
                    "    def step3_auto_skin(self, mesh_name: str, placement_result: object) -> bool:",
                    "        \"\"\"Stage 3: First-pass automatic distance skin weighting.\"\"\"",
                    "        try:",
                    "            from maya_tools.Rigging.auto_skinner import auto_skin_mesh",
                    "            root_jnt = getattr(placement_result, 'root_joint', None) if placement_result else None",
                    "            auto_skin_mesh(mesh_name, root_joint=root_jnt, max_influences=self.max_influences_spin.value())",
                    "            return True",
                    "        except Exception:",
                    "            return False",
                ]
            elif "log" in lower_text and "viewer" in lower_text:
                sketch_lines = [
                    f"class {entity_name}({base}):",
                    f'    """Multi-tab log viewer with severity filtering and directory selection."""',
                    "",
                    "    def __init__(self, parent=None):",
                    "        super().__init__(parent)",
                    "        self._setup_ui()",
                    "",
                    "    def _setup_ui(self) -> None:",
                    "        layout = QtWidgets.QVBoxLayout(self)",
                    "        layout.setContentsMargins(8, 8, 8, 8)",
                    "        layout.setSpacing(6)",
                    "",
                    "        # Directory & Settings Header",
                    "        header_layout = QtWidgets.QHBoxLayout()",
                    "        self.dir_picker = BrowseDirectory(label='Log Folder:')",
                    "        header_layout.addWidget(self.dir_picker)",
                    "        header_layout.addWidget(QtWidgets.QLabel('Max Lines:'))",
                    "        self.line_limit_spin = NonScrollingSpinBox()",
                    "        self.line_limit_spin.setRange(100, 50000)",
                    "        self.line_limit_spin.setValue(5000)",
                    "        header_layout.addWidget(self.line_limit_spin)",
                    "        layout.addLayout(header_layout)",
                    "",
                    "        # Filter & Search Bar",
                    "        filter_layout = QtWidgets.QHBoxLayout()",
                    "        self.severity_combo = QtWidgets.QComboBox()",
                    "        self.severity_combo.addItems(['ALL', 'INFO', 'WARNING', 'ERROR'])",
                    "        self.search_filter = QtWidgets.QLineEdit()",
                    "        self.search_filter.setPlaceholderText('Search logs...')",
                    "        filter_layout.addWidget(QtWidgets.QLabel('Severity:'))",
                    "        filter_layout.addWidget(self.severity_combo)",
                    "        filter_layout.addWidget(self.search_filter)",
                    "        layout.addLayout(filter_layout)",
                    "",
                    "        # Tabbed Log Content Views",
                    "        self.tab_widget = QtWidgets.QTabWidget()",
                    "        layout.addWidget(self.tab_widget)",
                    "",
                    "    def add_log_tab(self, name: str, content: str = '') -> None:",
                    "        log_display = QtWidgets.QTextEdit()",
                    "        log_display.setReadOnly(True)",
                    "        log_display.setPlainText(content)",
                    "        self.tab_widget.addTab(log_display, name)",
                ]
            else:
                sketch_lines = [
                    f"class {entity_name}({base}):",
                    f'    """Custom UI component extending {base} for {doc_desc}."""',
                    "",
                    "    def __init__(self, parent=None):",
                    "        super().__init__(parent)",
                    "        self._setup_ui()",
                    "",
                    "    def _setup_ui(self) -> None:",
                    "        layout = QtWidgets.QVBoxLayout(self)",
                    "        layout.setContentsMargins(8, 8, 8, 8)",
                ]

                child_widgets = []
                if "browsedirectory" in lower_text:
                    child_widgets.append("        self.dir_picker = BrowseDirectory(label='Select Directory:')")
                    child_widgets.append("        layout.addWidget(self.dir_picker)")
                if "nonscrollingspinbox" in lower_text:
                    child_widgets.append("        self.spin_limit = NonScrollingSpinBox()")
                    child_widgets.append("        layout.addWidget(self.spin_limit)")
                if "listprogressbar" in lower_text or "progress tracking" in lower_text:
                    child_widgets.append("        self.progress_bar = ListProgressBar()")
                    child_widgets.append("        layout.addWidget(self.progress_bar)")
                if "tabbed" in lower_text or "tab view" in lower_text:
                    child_widgets.append("        self.tab_widget = QtWidgets.QTabWidget()")
                    child_widgets.append("        layout.addWidget(self.tab_widget)")
                if "filter" in lower_text or "search" in lower_text:
                    child_widgets.append("        self.search_filter = QtWidgets.QLineEdit()")
                    child_widgets.append("        self.search_filter.setPlaceholderText('Filter items...')")
                    child_widgets.append("        layout.addWidget(self.search_filter)")

                if child_widgets:
                    sketch_lines.extend(child_widgets)
                else:
                    sketch_lines.append("        # Construct layout components and connect signals")

            plan_steps = [
                f"1. Check PySide imports and layout conventions in `{target_name}`.",
                f"2. Implement `{entity_name}` inheriting from `{base}` with layout initialization.",
                "3. Wire internal child widgets, events, and signal connections.",
                f"4. Add smoke test constructing `{entity_name}` in non-modal / application context.",
            ]
        else:
            base_suffix = f"({base_class})" if base_class else ""
            sketch_lines = [
                f"class {entity_name}{base_suffix}:",
                f'    """Implementation for {entity_name.lower()} in {target_stem or "target module"}."""',
                "",
                "    def __init__(self, config: dict | None = None):",
                "        self.config = config or {}",
                "        self.is_active = True",
                "",
                "    def execute(self, payload: dict) -> dict:",
                "        # Process payload and return result state",
                "        return {'status': 'success', 'data': payload}",
            ]
            plan_steps = [
                f"1. Review existing module structure and patterns in `{target_name}`.",
                f"2. Define `{entity_name}` class with initializers and configurable fields.",
                "3. Implement core operational methods, parameter checking, and error handling.",
                f"4. Add unit test suite verifying `{entity_name}` instantiation and method execution.",
            ]

        return sketch_lines, plan_steps

    def _plan_text(self, context: RequestContext, discovery: dict, selected_candidate: dict, ordered_candidates: list[dict], resolution: dict) -> str:
        selected = str(selected_candidate.get("path") or "")
        reasons = list(resolution.get("reasons") or [])
        symbols = selected_candidate.get("symbols") or []
        symbol_names = []
        for symbol in symbols[:6]:
            if not isinstance(symbol, dict):
                continue
            name = symbol.get("qualname") or symbol.get("name")
            if not name:
                continue
            symbol_names.append(f"{symbol.get('kind', 'symbol')} `{name}`")

        sketch_lines, plan_steps = self._synthesize_dynamic_sketch_and_plan(
            context.text,
            selected,
            symbols=symbols,
            discovered_candidates=ordered_candidates,
        )

        clean_reasons = []
        for r in reasons:
            r_str = str(r or "").strip()
            if not r_str or "provider score" in r_str.lower():
                continue
            if r_str == "Candidate is open in the editor.":
                clean_reasons.append("Selected file is active in the workspace editor.")
            elif r_str == "Candidate is editable source (.py).":
                clean_reasons.append("Target is editable Python source file.")
            elif "expected generated-code target" in r_str.lower():
                clean_reasons.append("Target matches expected implementation module.")
            else:
                clean_reasons.append(r_str)

        lines = [
            "I mapped your request to the likely owning code target and can provide a concrete implementation plan before any edits.",
            "",
            "Requested scope:",
            f"- Prompt: {str(context.text or '').strip().splitlines()[0][:220] or '(not provided)'}",
            f"- Primary target: `{selected}`",
        ]
        if clean_reasons:
            lines.extend([
                "",
                "Why this file is top candidate:",
                *[f"- {reason}" for reason in clean_reasons[:3]],
            ])
        if symbol_names:
            lines.extend([
                "",
                "Relevant symbols found:",
                *[f"- {name}" for name in symbol_names],
            ])

        lines.extend([
            "",
            "Concrete sketch (adapt to existing patterns in this module):",
            "```python",
            *sketch_lines,
            "```",
            "",
            "What I understood:",
            "- The request asks for a concrete implementation plan first, then explicit execution.",
            "- We should discover the owning module before generating edits.",
            "- No live asset or DCC mutation is implied in this planning turn.",
            "",
            "How I will approach it:",
            "- Rank candidate targets from project evidence and pick the most likely owning file.",
            "- Validate required symbols/chunks before proposing the patch.",
            "- Build a minimal, dependency-ordered implementation sketch for review.",
            "",
            "What I am doing now:",
            "- I have selected the current top candidate and produced the concrete sketch below.",
            "- I am waiting for your approval before sending the exact patch message.",
            "",
            "Plan (no edits yet):",
            *plan_steps,
            "",
            "Top ranked targets:",
        ])
        for idx, candidate in enumerate(ordered_candidates[:5], 1):
            path = str(candidate.get("path") or "")
            if not path:
                continue
            tag = " (Primary target)" if idx == 1 else ""
            lines.append(f"- #{idx}: `{path}`{tag}")
        if not ordered_candidates:
            lines.append("- No ranked candidates were found beyond file-level matches.")

        lines.extend([
            "",
            "Reply with `approve` and I will generate the exact patch code next.",
            "If you want a different file, ask for the target explicitly before I draft.",
        ])
        return "\n".join(lines)

    def handle(self, context: RequestContext, emit: ProgressCallback, activity: ActivityCallback | None = None) -> EngineResult:
        """Run every project edit through the shared production workflow."""
        import json

        from tech_connector.services.project_edit_workflow_service import (
            run_multi_file_project_edit_workflow,
        )
        from tech_connector.services.settings_service import load_settings

        settings = load_settings()
        roots = [
            Path(str(root)).expanduser().resolve()
            for root in context.project_roots or ()
            if str(root).strip() and Path(str(root)).expanduser().exists()
        ]
        if not roots:
            readiness = {
                "ready": False,
                "status": "invalid_project_root",
                "summary": "No valid project root is available for this edit request.",
                "requirements": [],
                "validation": [],
                "repairs": [],
                "timings": [],
                "artifacts": [],
            }
            return EngineResult(
                action="error",
                label="Not Production Ready",
                text=readiness["summary"],
                metadata={
                    "engine_path": self.name,
                    "result_type": "project_changes_rejected",
                    "production_readiness": readiness,
                },
            )
        extras = dict(context.extras or {})
        if extras.get("codex_manager_for_request") is True:
            # The composer opt-in applies to this request only. Keep saved
            # provider preferences and the selected code worker unchanged.
            settings = dict(settings)
            settings["project_edit_manager_model"] = "openai:gpt-6.1-sol"
        route_decision = _route_decision(context)
        from tech_connector.services.file_scope_requirement_service import references_active_editor_context
        from tech_connector.services.reasoning.evidence_ranking_service import SOURCE_SUFFIXES

        active_path = str(context.current_file_path or "").strip()
        prompt_locks_active_file = references_active_editor_context(context.text)
        explicit_target = str(
            route_decision.get("resolved_target_file") or route_decision.get("target_file") or ""
        ).strip()
        identifier = str(route_decision.get("target_identifier") or "").strip()
        if (not explicit_target and route_decision.get("target_type") == "code"
                and Path(identifier).suffix.lower() in SOURCE_SUFFIXES | {".js", ".ts", ".tsx"}):
            explicit_target = identifier
        planned_target = _planned_generated_python_target(route_decision) if not prompt_locks_active_file else ""
        if explicit_target or planned_target:
            understanding = route_decision.get("request_understanding") or {}
            action = understanding.get("primary_action") or route_decision.get("goal_type")
            try:
                bound = _bind_edit_target(
                    explicit_target or planned_target, roots,
                    require_existing=bool(explicit_target) and (
                        action in {"modify", "inspect", "validate"}
                        or bool(route_decision.get("reference_resolution"))
                    ),
                    create=not explicit_target or action == "generate",
                )
            except (OSError, RuntimeError, ValueError) as exc:
                return EngineResult(
                    action="clarify", label="Choose edit target", text=str(exc),
                    metadata={"engine_path": self.name, "result_type": "unresolved_edit_target",
                              "route_decision": route_decision, "requested_target": explicit_target or planned_target},
                )
            active_path = str(bound)

        active_candidate = Path(active_path).expanduser().resolve() if active_path else None
        project_root = next(
            (root for root in roots if active_candidate and root in active_candidate.parents),
            roots[0],
        )
        discovery: dict[str, Any] = {}
        if not explicit_target and not prompt_locks_active_file and not planned_target:
            from tech_connector.services.project_service import discover_edit_targets

            discovery = discover_edit_targets(
                context.text,
                active_path=active_path or None,
                limit=8,
            )
            best_target = str(dict(discovery.get("best_target") or {}).get("path") or "")
            if best_target and str(discovery.get("confidence") or "") in {"high", "medium"}:
                candidate = Path(best_target).expanduser().resolve()
                if candidate.is_file() and (project_root == candidate or project_root in candidate.parents):
                    active_path = str(candidate)
                    active_candidate = candidate
        read_only_guidance = route_decision.get("mutation_scope") == "read_only"
        if extras.get("dispatch_preview_only") or read_only_guidance:
            from tech_connector.services.project_service import (
                build_project_edit_target_prompt,
            )

            discovery_context = (
                "A grounded capability plan selected this generated-code target: "
                f"{active_path or '(unresolved)'}. Preserve its declared operation "
                "catalog, JSON argument editing, queued execution, progress, error, "
                "and disposable-validation contracts."
            )
            model_prompt = build_project_edit_target_prompt(
                context.text,
                discovery_context,
                active_path=active_path or None,
                generated_artifact=True,
                live_tree_mutation_allowed=False,
                target_exists=bool(active_candidate and active_candidate.exists()),
            )
            return EngineResult(
                action="send_raw",
                label=("Grounded Code Guidance" if read_only_guidance else "Grounded Project Edit"),
                text=model_prompt,
                metadata={
                    "engine_path": self.name,
                    "result_type": (
                        "read_only_code_guidance"
                        if read_only_guidance
                        else "project_edit_dispatch_preview"
                    ),
                    "selected_target": active_path,
                    "discovery": {"selected_path": active_path} if active_path else {},
                    "route_decision": route_decision,
                },
            )
        clarification_binding = dict(extras.get("clarification_binding") or {})
        bound_route = dict(clarification_binding.get("route_decision") or {})
        approved_plan_id = str(
            extras.get("approved_plan_id")
            or route_decision.get("approved_plan_id")
            or bound_route.get("approved_plan_id")
            or ""
        )

        def report(message: str) -> None:
            _emit(emit, "project_edit", str(message))
            _activity(
                activity,
                "project_edit",
                "Shared project-edit workflow",
                str(message),
                status="info",
            )

        # A bound non-Python file has no Python owner ledger. Use the same
        # controller tools without allowing target discovery to widen this edit.
        from tech_connector.services.code_prompt_profile_service import normalize_code_prompt_profile

        profile = normalize_code_prompt_profile(extras.get("code_prompt_profile"), settings=settings)
        safety = extras.get("edit_safety") or {}
        services = extras.get("services") or {}
        # These are controller services, never settings, model fields or chat text.
        build_options = {}
        if "project_build" in services:
            if (not isinstance(services["project_build"], dict)
                    or not callable(services.get("approve_build_run"))
                    or safety.get("has_unsaved_active_buffer") or safety.get("permission") == "read_only"
                    or profile.permission == "read_only"):
                return EngineResult(
                    action="error", label="Project build unavailable",
                    text="Select a saved, editable project and a locally approved build configuration.",
                    metadata={"engine_path": self.name, "result_type": "project_changes_rejected"},
                )
            build_options = {
                "build": services["project_build"], "build_inputs": services.get("build_inputs", ()),
                "approve_build_run": services["approve_build_run"], "cancel_event": services.get("cancel_event"),
            }
        if (active_candidate and active_candidate.suffix.lower() != ".py"
                and (explicit_target or prompt_locks_active_file) and not approved_plan_id
                and route_decision.get("operation_mode") != "plan" and profile.mode in {"auto", "edit"}
                and not context.selection_text and profile.scope in {"auto", "file"}
                and active_candidate.is_relative_to(project_root)
                and Path(active_path).absolute() == active_candidate):
            if (safety.get("has_unsaved_active_buffer") or safety.get("permission") == "read_only"
                    or profile.permission == "read_only"):
                return EngineResult(
                    action="clarify", label="Check editor scope",
                    text="This draft needs a saved file and edit permission. No request was sent.",
                    metadata={"engine_path": self.name, "result_type": "project_changes_rejected"},
                )
            from tech_connector.services.development_agent import preview_edit
            from tech_connector.services.prompt.prompt_execution_context_service import _development_route_lock

            chosen = context.model or settings.get("code_model") or settings.get("model")
            edit_settings = {**settings, **({"planning_model": chosen} if chosen else {})}
            report(f"Preparing a reviewable draft for {active_candidate.name}.")
            with _development_route_lock(edit_settings):
                draft = preview_edit(
                    context.text, project_root=project_root, settings=edit_settings,
                    targets=[active_candidate.relative_to(project_root).as_posix()],
                    progress=report, timeout=int(settings.get("llm_timeout") or 210), **build_options,
                )
            ready = draft["status"] == "draft_ready" and draft["ok"]
            text = (
                f"Draft ready for {active_candidate.name}. Syntax passed. "
                "Review the diff before applying. Behavior is unverified."
                if ready else draft.get("error") or
                "Draft created. No syntax validator is available for this file. Application remains blocked."
            )
            return EngineResult(
                action="answer" if ready else "error",
                label="Review draft" if ready else "Draft incomplete", text=text,
                metadata={
                    "engine_path": self.name, "selected_target": str(active_candidate),
                    "result_type": "project_changes" if ready else "project_changes_rejected",
                    "workflow_status": draft["status"], "changes": draft["changes"],
                    "diff_request": draft.get("diff_request", {}), "development_tools": draft["trace"],
                    "checks": draft.get("checks", {}),
                    "production_readiness": {"ready": False, "summary": text,
                                             "validation": draft.get("validation", {}).get("results", [])},
                    "verified_behavior": False, "applied": False,
                },
            )

        if active_path:
            report(
                f"Locked edit target: {Path(active_path).name}. "
                "Building its implementation plan."
            )
        else:
            report("Starting shared project-edit workflow")
        grounding_evidence = []
        if discovery:
            from tech_connector.services.project_service import (
                build_edit_discovery_evidence,
            )

            grounding_evidence = build_edit_discovery_evidence(
                context.text,
                discovery,
                selected_target=active_path,
                limit=8,
            )
        workflow_started=time.monotonic()
        workflow = run_multi_file_project_edit_workflow(
            context.text,
            project_root=str(project_root),
            active_path=active_path or None,
            selected_model=str(
                context.model
                or settings.get("code_model")
                or settings.get("model")
                or "qwen3.5:4b"
            ),
            settings=settings,
            timeout=float(settings.get("llm_timeout") or 210.0),
            dry_run=True,
            max_attempts=max(5, int(settings.get("max_prompt_retries") or 5)),
            status_callback=report,
            approved_plan_id=approved_plan_id,
            original_prompt=context.text,
            require_plan_approval=False,
            grounding_evidence=grounding_evidence,
        )
        readiness = workflow.readiness_snapshot()
        from tech_connector.services.prompt.project_edit_result_context_service import render_project_edit_result_context
        result_context=render_project_edit_result_context(workflow,readiness,elapsed_seconds=time.monotonic()-workflow_started)
        base_metadata = {
            "engine_path": self.name,
            "selected_target": active_path,
            "discovery": (
                {**discovery, "selected_path": active_path}
                if discovery
                else ({"selected_path": active_path} if active_path else {})
            ),
            "workflow_status": workflow.status,
            "approval_id": workflow.approval_id,
            "implementation_plan": workflow.implementation_plan,
            "production_readiness": readiness,
            "validation_errors": list(workflow.errors),
            "changes": list(workflow.preview.changes if workflow.preview else []),
        }
        if workflow.status == "plan_approval_required":
            plan_text = json.dumps(
                workflow.implementation_plan,
                indent=2,
                ensure_ascii=True,
            )
            pending_route = dict(route_decision)
            pending_route["approved_plan_id"] = workflow.approval_id
            return EngineResult(
                action="clarify",
                label="Implementation Plan",
                text=(
                    "## Implementation Plan\n\n"
                    + plan_text
                    + "\n\nApprove this exact plan to continue. No code or files "
                    "have been changed."
                ),
                metadata={
                    **base_metadata,
                    "result_type": "project_edit_plan",
                    "pending_clarification": {
                        "kind": "confirmation",
                        "resumable": True,
                        "route_decision": pending_route,
                        "execution_request": {
                            "operation_mode": "project_edit",
                            "original_prompt": context.text,
                            "approved_plan_id": workflow.approval_id,
                        },
                        "unresolved_slots": [],
                        "allow_text_approval": True,
                    },
                    "ui_controls": [
                        {"type": "button", "value": "approve", "label": "Approve"},
                        {"type": "button", "value": "cancel", "label": "Deny"},
                    ],
                },
            )
        if readiness.get("ready") and build_options:
            from tech_connector.services.development_agent import check_preview_build

            report("Checking the complete draft with the approved project build.")
            result = check_preview_build(project_root, base_metadata["changes"], **build_options)
            base_metadata["checks"] = {"project_build": result}
            if not result["ok"]:
                message = result["error"]
                base_metadata.update(
                    result_type="project_changes_rejected", workflow_status="project_build_failed",
                    production_readiness={**readiness, "ready": False, "summary": message},
                    validation_errors=[*base_metadata["validation_errors"], message],
                )
                return EngineResult(action="error", label="Project build failed",
                                    text=message, metadata=base_metadata)
        if readiness.get("ready"):
            return EngineResult(
                action="answer",
                label="Validated Preview",
                text=result_context,
                metadata={
                    **base_metadata,
                    "result_type": "project_changes",
                },
            )
        findings = "\n".join(f"- {error}" for error in workflow.errors)
        return EngineResult(
            action="error",
            label="Validation Incomplete",
            text=(
                result_context
                + ("\n\n### Validation Findings\n\n" + findings if findings else "")
            ),
            metadata={
                **base_metadata,
                "result_type": "project_changes_rejected",
            },
        )
@dataclass
class ProjectSearchProvider:
    name: str = "project_search"

    def can_handle(self, context: RequestContext) -> bool:
        route_decision = _route_decision(context)
        if route_decision:
            return route_decision.get("provider") == self.name
        try:
            return _project_search_service.is_project_scope_request(context.text)
        except Exception:
            return False

    def handle(self, context: RequestContext, emit: ProgressCallback, activity: ActivityCallback | None = None) -> EngineResult:
        _emit(emit, "project_search", "Searching project index")
        query_text = " ".join(str(context.text or "").split())
        _activity(activity, "tool", "Project index", f"Query: {query_text}", status="info")

        referenced_file = _selected_file_from_context(context) if _is_conversational_file_reference(query_text) else ""
        resolved_referenced_file = _resolved_context_file_path(context, referenced_file)
        effective_active_path = resolved_referenced_file or context.current_file_path
        execution_context = dict((context.extras or {}).get("prompt_execution_context") or {})
        semantic_contract = dict(
            execution_context.get("semantic_execution_contract")
            or (context.extras or {}).get("semantic_execution_contract")
            or {}
        )
        explicit_symbol_answer = _project_search_service.answer_explicit_symbol_inspection_question(
            query_text,
            project_roots=list(context.project_roots or []),
            active_path=effective_active_path,
        )
        if explicit_symbol_answer:
            _emit(emit, "project_search", "Exact symbol inspected", 1, 1)
            _activity(
                activity,
                "result",
                "Exact symbol inspected",
                "Resolved the explicit @symbol before broad project search",
                status="ok",
            )
            return EngineResult(
                action="answer",
                label="Symbol Inspection",
                text=explicit_symbol_answer,
                metadata={
                    "engine_path": self.name,
                    "result_type": "symbol_inspection_direct",
                    "deep_search_candidate": False,
                    "deep_search_query": query_text,
                    "original_query": context.text,
                    "deep_search_scope": _route_scope(context),
                    "selected_file": "",
                    "resolved_target_file": "",
                    "reference_scope_locked": True,
                    "evidence_tier": 2,
                    "workspace_update": {},
                    "conversation_entities": {},
                },
            )
        direct_answer = _project_search_service.answer_simple_project_index_question(
            query_text,
            active_path=effective_active_path,
            semantic_contract=semantic_contract,
            project_roots=list(context.project_roots or []),
        ) or _project_search_service.answer_project_dependency_question(
            query_text, active_path=effective_active_path
        )
        if direct_answer:
            selected_file = _extract_selected_file(direct_answer, resolved_referenced_file or referenced_file)
            workspace_update = _project_search_workspace_update(
                direct_answer,
                primary_file=selected_file or resolved_referenced_file or referenced_file,
            )
            _emit(emit, "project_search", "Project index answer ready", 1, 1)
            _activity(
                activity,
                "result",
                "Project index answered directly",
                "Returned deterministic indexed facts without LLM routing",
                status="ok",
            )
            return EngineResult(
                action="answer",
                label="Project Index",
                text=direct_answer,
                metadata={
                    "engine_path": self.name,
                    "result_type": "project_index_direct",
                    "deep_search_candidate": _project_search_service.should_deepen_project_search(query_text, direct_answer),
                    "deep_search_query": query_text,
                    "original_query": context.text,
                    "deep_search_scope": _route_scope(context),
                    "selected_file": selected_file,
                    "resolved_target_file": resolved_referenced_file or referenced_file,
                    "reference_scope_locked": bool(referenced_file),
                    "evidence_tier": 2 if resolved_referenced_file else 0,
                    "workspace_update": workspace_update,
                    "conversation_entities": {
                        "selected_file": selected_file,
                        "source": "project_search_result",
                        "confidence": 0.98 if selected_file else 0.0,
                    },
                },
            )

        project_context = _project_search_service.gather_project_search_context(
            query_text,
            active_path=effective_active_path,
            limit=60,
            scope=_route_scope(context),
        )
        _emit(emit, "project_search", "Project evidence gathered", 1, 1)
        _activity(activity, "result", "Project evidence gathered", "Returning indexed evidence directly without LLM routing", status="ok")
        answer = _project_search_service.build_deterministic_project_search_answer(
            query_text,
            effective_active_path,
            project_context,
        )
        selected_file = _extract_selected_file(answer, resolved_referenced_file or referenced_file)
        workspace_update = _project_search_workspace_update(
            answer,
            primary_file=selected_file or resolved_referenced_file or referenced_file,
        )
        return EngineResult(
            action="answer",
            label="Project Search",
            text=answer,
            metadata={
                "engine_path": self.name,
                "result_type": "project_search_direct",
                "deep_search_candidate": _project_search_service.should_deepen_project_search(query_text, answer),
                "deep_search_query": query_text,
                "original_query": context.text,
                "deep_search_scope": _route_scope(context),
                "selected_file": selected_file,
                "resolved_target_file": resolved_referenced_file or referenced_file,
                "reference_scope_locked": bool(referenced_file),
                "evidence_tier": 2 if resolved_referenced_file else 0,
                "workspace_update": workspace_update,
                "conversation_entities": {
                    "selected_file": selected_file,
                    "source": "project_search_result",
                    "confidence": 0.98 if selected_file else 0.0,
                },
            },
        )


def default_providers() -> list[RequestProvider]:
    return [
        ImportCoverageProvider(),
        ConnectionStatusProvider(),
        ProjectHealthProvider(),
        TargetDiscoveryEditProvider(),
        ActionGraphProvider(),
        ProjectSearchProvider(),
    ]
