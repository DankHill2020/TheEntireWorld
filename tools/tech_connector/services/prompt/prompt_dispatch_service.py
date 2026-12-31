"""Canonical execution dispatch for routed prompts.

PromptRouteService decides what the user wants. This dispatcher validates the
canonical goal graph, identifies the next achievable goals, and selects the
registered handler for the current execution route. Handlers may use the
original prompt as payload/query text, but they must not reinterpret intent.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import ast
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from typing import Any, Callable, Protocol

from reasoning_runtime.engine.progress_events import ActivityEvent, EngineResult, ProgressEvent
from reasoning_runtime.engine.request_context import RequestContext
from reasoning_runtime.prompt import extract_plan_verification
from tech_connector.services.context_providers import ContextItem, ContextProviderRegistry
from tech_connector.services.execution_conditions import has_conditions

ProgressCallback = Callable[[ProgressEvent], None]
ActivityCallback = Callable[[ActivityEvent], None]


CAP_ACTIVE_PROJECT = "active_project"
CAP_PROJECT_INDEX = "project_index"
CAP_PYTHON_SYMBOLS = "python_symbols"
CAP_WORKFLOW_GRAPH = "workflow_graph"
CAP_DCC_CONNECTION = "dcc_connection"
CAP_LLM = "llm"


_CONDITION_REVIEW = (
    "Review the conditional operation and its prerequisite before running it. "
    "Only a fresh observation can select a branch."
)


def _conditional_request(decision, context):
    extras = context.extras or {}
    return has_conditions((decision, extras.get("prompt_execution_context"), extras.get("request_goal_graph")))


def _scheduling_graph(value):
    """Read restored goal lists and keyed rows without flattening branch metadata."""
    invalid = {"valid": False, "invalid_dependencies": ["Invalid workflow goal records."]}
    if isinstance(value, (list, tuple)):
        value = {"goals": value}
    if not isinstance(value, dict):
        return invalid
    graph = dict(value)
    for key in ("goals", "tasks", "ordered_goals"):
        rows = graph.get(key)
        if rows is None:
            continue
        if isinstance(rows, dict):
            if not all(isinstance(row, dict) for row in rows.values()):
                return invalid
            rows = graph[key] = [
                row if row.get("task_id") or row.get("goal_id") else {**row, "task_id": identifier}
                for identifier, row in rows.items()
            ]
        if not isinstance(rows, (list, tuple)) or not all(isinstance(row, dict) for row in rows):
            return invalid
    return graph


def _wait_for_condition(decision, **details):
    return EngineResult(
        action="clarify", label="Waiting for condition", text=_CONDITION_REVIEW,
        metadata={"result_type": "condition_not_satisfied", "route_decision": decision, **details},
    )


class PromptRouteHandler(Protocol):
    handler_id: str
    requires: set[str]

    def execute(
        self,
        decision: dict,
        context: RequestContext,
        emit: ProgressCallback,
        activity: ActivityCallback | None = None,
    ) -> EngineResult: ...


@dataclass
class ProviderRouteHandler:
    """Adapter that lets existing engine providers be used as dispatch handlers."""

    handler_id: str
    provider: object
    requires: set[str] = field(default_factory=set)

    def execute(
        self,
        decision: dict,
        context: RequestContext,
        emit: ProgressCallback,
        activity: ActivityCallback | None = None,
    ) -> EngineResult:
        # Handler selection is developer diagnostics, not conversation activity.
        extras = dict(context.extras or {})
        extras["prompt_route_decision"] = dict(decision or {})
        extras["prompt_execution_context"] = dict(decision.get("execution_context") or {})
        extras["request_goal_graph"] = dict(
            decision.get("goal_graph")
            or decision.get("task_graph")
            or {}
        )
        extras["current_request_goal"] = dict(decision.get("current_goal") or {})
        extras["ready_request_goals"] = list(decision.get("ready_goals") or [])
        routed_context = replace(context, extras=extras)
        return self.provider.handle(routed_context, emit, activity)


@dataclass
class PassthroughRouteHandler:
    handler_id: str
    reason: str
    requires: set[str] = field(default_factory=set)

    def execute(
        self,
        decision: dict,
        context: RequestContext,
        emit: ProgressCallback,
        activity: ActivityCallback | None = None,
    ) -> EngineResult:
        if activity:
            activity(
                ActivityEvent(
                    "route",
                    "Dispatcher passthrough",
                    self.reason,
                    status="info",
                    metadata={"route": decision.get("route"), "execution_route": decision.get("execution_route")},
                )
            )
        return EngineResult(
            action="passthrough",
            label="Dispatcher",
            text=self.reason,
            metadata={
                "engine_path": "prompt_dispatch",
                "result_type": "passthrough",
                "route_decision": decision,
                "handler_id": self.handler_id,
            },
        )


@dataclass
class DeterministicCapabilityProgramRouteHandler:
    """Executes a pre-resolved capability program without reinterpreting intent."""

    handler_id: str = "DeterministicCapabilityProgramHandler"
    requires: set[str] = field(default_factory=set)

    def execute(
        self,
        decision: dict,
        context: RequestContext,
        emit: ProgressCallback,
        activity: ActivityCallback | None = None,
    ) -> EngineResult:
        from tech_connector.services.capability_platform import (
            CapabilityCompileError, CapabilityPlatform, build_experience_card,
        )

        extras = dict(context.extras or {})
        program = extras.get("capability_program") or decision.get("capability_program")
        if _conditional_request(decision, context) or has_conditions(program):
            return _wait_for_condition(decision)
        if not isinstance(program, dict):
            return EngineResult(
                action="error", label="Capability Program",
                text="The deterministic capability program is missing or invalid.",
                metadata={"engine_path": "capability_platform", "result_type": "invalid_program"},
            )
        state_directory = Path(
            extras.get("capability_platform_state_directory")
            or extras.get("project_state_directory")
            or ((Path(context.project_roots[0]) if context.project_roots else Path.cwd())
                / ".tech_connector" / "capability-platform")
        )
        platform = extras.get("capability_platform")
        if platform is None:
            platform = CapabilityPlatform(state_directory)
        for capability_id, function in dict(extras.get("capability_bindings") or {}).items():
            if callable(function):
                platform.bind(str(capability_id), function)
        if extras.get("asset_database") is not None and context.project_roots:
            from tech_connector.services.capability_platform import bind_native_catalog_runtime

            bind_native_catalog_runtime(
                platform,
                str(context.project_roots[0]),
                extras["asset_database"],
                capability_ids=[str(step.get("capability_id") or "") for step in program.get("steps", ())],
            )
        capability_context = dict(extras.get("capability_context") or {})
        capability_context.setdefault("application", str(extras.get("active_application") or ""))
        capability_context.setdefault("project", str(context.project_roots[0]) if context.project_roots else "")
        active_file = str(extras.get("active_file") or context.current_file_path or "")
        selection_label = str(extras.get("active_selection_label") or "")
        if not selection_label and context.selection_text:
            selection_label = f"{len(context.selection_text.splitlines())} line(s) selected"
        capability_context.setdefault("file", active_file)
        capability_context.setdefault("symbol", str(extras.get("active_symbol") or ""))
        capability_context.setdefault("selection", selection_label)
        active_target = dict(extras.get("active_target_lock") or {})
        if not active_target:
            active_target = {
                "file": active_file,
                "symbol": str(extras.get("active_symbol") or ""),
                "selection": (
                    sha256(context.selection_text.encode("utf-8")).hexdigest()
                    if context.selection_text else selection_label
                ),
                "scene_object": str(extras.get("active_scene_object") or ""),
            }
        capability_context.setdefault("target", active_target)
        capability_context.setdefault(
            "confidence",
            dict(extras.get("context_confidence") or extras.get("active_context_confidence") or {}),
        )
        try:
            compiled_plan = platform.compile(program)
        except CapabilityCompileError as exc:
            query = str(exc).split(":", 1)[-1].strip().strip("'\"")
            suggestions = [item.to_dict() for item in platform.suggest(query, host=capability_context.get("application", ""), limit=5)]
            return EngineResult(
                action="clarify", label="Capability Needed",
                text=(
                    f"This plan needs a capability that is not ready: {exc}. "
                    "Choose a verified match or start the reviewed acquisition flow."
                ),
                metadata={
                    "engine_path": "capability_platform", "result_type": "capability_acquisition_required",
                    "capability_program": program, "capability_error": str(exc),
                    "capability_suggestions": suggestions,
                    "recovery_options": [
                        {"action": "choose_capability", "label": "Choose verified capability"},
                        {"action": "acquire_capability", "label": "Safely acquire capability"},
                        {"action": "cancel", "label": "Cancel"},
                    ],
                    "route_decision": decision, "handler_id": self.handler_id,
                },
            )
        if extras.get("capability_preview_only") or decision.get("operation_mode") == "preview":
            card = build_experience_card(compiled_plan, context=capability_context)
            platform.timeline.append({
                "program_id": card.program_id, "fingerprint": card.fingerprint,
                "status": "previewed", "experience": card.to_dict(),
            })
            return EngineResult(
                action="answer", label="Review Capability Plan",
                text=f"Ready to {card.headline}. Review the target and {len(card.steps)} step(s) before applying.",
                metadata={
                    "engine_path": "capability_platform", "result_type": "capability_program_preview",
                    "capability_experience": card.to_dict(), "route_decision": decision,
                    "capability_program": {
                        **program,
                        "metadata": {**dict(program.get("metadata") or {}),
                                     "reviewed_contract": compiled_plan.contract_digest,
                                     "reviewed_bindings": platform.runtime.review_bindings(compiled_plan),
                                     "target_lock": card.target_lock},
                    },
                    "handler_id": self.handler_id,
                },
            )
        card = build_experience_card(compiled_plan, context=capability_context)
        receipt = platform.execute(
            program,
            approval_granted=extras.get("capability_approval_granted") is True,
            context=capability_context,
            progress=lambda event: emit(ProgressEvent(
                "capability_step",
                ("Completed " if event.get("status") == "completed" else "Working on ")
                + str(event.get("label") or event.get("capability_id") or "capability"),
                int(event.get("current") or 0), int(event.get("total") or 0),
            )),
        )
        succeeded = receipt.status == "completed"
        has_writes = any(spec.mutating for spec in compiled_plan.specs)
        if receipt.status == "contract_changed":
            message = "A tool definition changed after preview. Review the new plan before applying."
        elif receipt.status == "binding_changed":
            message = "A tool implementation or check changed after preview. Review the new plan before applying."
        elif not succeeded:
            message = f"Capability execution stopped ({receipt.status.replace('_', ' ')})."
        elif has_writes:
            steps = "one step" if len(receipt.results) == 1 else f"{len(receipt.results)} steps"
            message = f"Ran {steps}. The resulting changes still need independent verification."
        else:
            message = f"Completed {len(receipt.results)} deterministic capability step(s)."
        if getattr(receipt, "timeline_warning", ""):
            message += " " + receipt.timeline_warning
        return EngineResult(
            action="answer" if succeeded else "error",
            label="Capability Program",
            text=message,
            metadata={
                "engine_path": "capability_platform",
                "result_type": "capability_program_result",
                "capability_receipt": receipt.to_dict(),
                **({"execution_verified": False} if has_writes else {}),
                "capability_experience": card.to_dict(),
                "capability_undo_available": bool(receipt.undo),
                "capability_undo": list(receipt.undo),
                "route_decision": decision,
                "handler_id": self.handler_id,
            },
        )


@dataclass
class NativeEngineCapabilityRouteHandler:
    handler_id: str = "NativeEngineCapabilityHandler"
    requires: set[str] = field(default_factory=lambda: {CAP_ACTIVE_PROJECT})

    def execute(
        self,
        decision: dict,
        context: RequestContext,
        emit: ProgressCallback,
        activity: ActivityCallback | None = None,
    ) -> EngineResult:
        if _conditional_request(decision, context):
            return _wait_for_condition(decision)
        from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
        from tech_connector.game_engine.integration.gameplay_feature_assessment_service import (
            assess_native_gameplay_features,
            format_native_feature_assessment,
        )

        extras = dict(context.extras or {})
        asset_id = str(
            (decision.get("keyword_args") or {}).get("asset_id")
            or extras.get("active_native_asset_id")
            or extras.get("selected_native_asset_id")
            or extras.get("active_gameplay_asset_id")
            or ""
        )
        project_root = str((context.project_roots or ("",))[0] or "")
        if not project_root:
            return EngineResult(
                action="clarify",
                label="Native Engine Assessment",
                text="Open a Tech Connector engine project, then retry the assessment.",
                metadata={"result_type": "missing_native_project", "route_decision": decision},
            )
        database = extras.get("asset_database")
        if not isinstance(database, AssetDatabase):
            database = AssetDatabase(Path(project_root) / ".tech_connector" / "assets.sqlite3")
        target_identifier = str(decision.get("target_identifier") or "")
        if target_identifier.startswith("native."):
            from tech_connector.game_engine.integration.native_editor_operation_service import (
                NativeRollbackIncomplete,
                execute_native_editor_operation,
                native_editor_operation_catalog,
            )

            operation = native_editor_operation_catalog().get(target_identifier)
            if operation is None:
                return EngineResult(
                    action="error", label="Native Editor Operation",
                    text=f"Unknown native editor operation: `{target_identifier}`.",
                    metadata={"result_type": "unknown_native_operation", "route_decision": decision},
                )
            params = dict(decision.get("keyword_args") or {})
            if "asset_id" in operation.required and asset_id:
                params.setdefault("asset_id", asset_id)
            missing = [name for name in operation.required if params.get(name) in (None, "")]
            if missing:
                return EngineResult(
                    action="clarify", label="Native Editor Operation",
                    text="Provide values for: " + ", ".join(missing),
                    metadata={
                        "result_type": "missing_native_operation_arguments",
                        "operation": target_identifier,
                        "missing": missing,
                        "signature": operation.signature,
                        "route_decision": decision,
                    },
                )
            if decision.get("operation_mode") == "preview":
                return EngineResult(
                    action="answer", label="Native Editor Operation Preview",
                    text=(
                        f"Preview: `{target_identifier}{operation.signature}`\n"
                        f"Arguments: `{json.dumps(params, sort_keys=True, default=str)}`\n"
                        f"Project changes: {'yes' if operation.mutates_project else 'no'}\n"
                        "Nothing has been executed."
                    ),
                    metadata={
                        "result_type": "native_operation_preview",
                        "operation": operation.to_dict(),
                        "arguments": params,
                        "executed": False,
                        "route_decision": decision,
                    },
                )
            if operation.mutates_project and not _is_approved(decision):
                locked_decision = dict(decision)
                locked_decision["keyword_args"] = dict(params)
                locked_decision["locked_native_asset_id"] = str(
                    params.get("asset_id") or ""
                )
                return EngineResult(
                    action="clarify", label="Native Editor Operation Confirmation",
                    text=(
                        f"Ready to run `{target_identifier}` with locked arguments "
                        f"`{json.dumps(params, sort_keys=True, default=str)}`. Confirm to continue."
                    ),
                    metadata={
                        "result_type": "native_confirmation_required",
                        "operation": operation.to_dict(),
                        "arguments": params,
                        "locked_native_asset_id": str(
                            params.get("asset_id") or ""
                        ),
                        "route_decision": locked_decision,
                    },
                )
            try:
                result = execute_native_editor_operation(project_root, database, target_identifier, params)
            except Exception as exc:
                return EngineResult(
                    action="error", label="Native Editor Operation",
                    text=f"Native editor operation failed: {exc}",
                    metadata={
                        "result_type": "native_operation_failed",
                        "requires_reconciliation": isinstance(exc, NativeRollbackIncomplete),
                        "operation": target_identifier,
                        "arguments": params,
                        "error": str(exc),
                        "route_decision": decision,
                    },
                )
            result_text = (
                (f"Completed `{target_identifier}`.\n" if result["verified"] else
                 f"Dispatched `{target_identifier}`. Inspect its result before retrying.\n")
                + f"Verified: {bool(result['verified'])}\n"
                f"Affected asset: `{result.get('affected_asset_id') or 'none'}`"
            )
            if target_identifier == "native.competitive_readiness_report":
                from tech_connector.game_engine.assets.competitive_readiness_service import (
                    format_competitive_readiness_report,
                )

                result_text = format_competitive_readiness_report(result.get("result") or {})
            elif target_identifier == "native.audit_launch_readiness":
                from tech_connector.game_engine.integration.launch_readiness_service import (
                    format_launch_readiness_report,
                )

                result_text = format_launch_readiness_report(result.get("result") or {})
            return EngineResult(
                action="answer" if result["verified"] else "error",
                label="Native Editor Operation",
                text=result_text,
                metadata={
                    "engine_path": "prompt_dispatch",
                    "result_type": "native_editor_operation",
                    "requires_reconciliation": result.get("requires_reconciliation", False),
                    "operation_result": result,
                    "route_decision": decision,
                },
            )
        if not asset_id:
            return EngineResult(
                action="clarify",
                label="Native Engine Assessment",
                text="Select the native character or gameplay class you want assessed, then retry.",
                metadata={"result_type": "missing_native_asset", "route_decision": decision},
            )
        if target_identifier in {"gameplay.add_variable", "gameplay.add_function", "gameplay.add_node", "gameplay.connect_nodes"}:
            from tech_connector.game_engine.integration.native_asset_prompt_service import (
                edit_native_gameplay_class,
                format_native_gameplay_class_edit,
            )

            params = dict(decision.get("keyword_args") or {})
            if target_identifier == "gameplay.connect_nodes":
                def context_ids(*keys):
                    value = next((extras.get(key) for key in keys if extras.get(key) is not None), [])
                    rows = value if isinstance(value, (list, tuple)) else [value]
                    resolved = []
                    for row in rows:
                        if isinstance(row, dict):
                            item = next((row.get(key) for key in ("node_id", "pin_id", "id", "name") if row.get(key)), "")
                        else:
                            item = row
                        if str(item or ""):
                            resolved.append(str(item))
                    return list(dict.fromkeys(resolved))

                nodes = context_ids("selected_native_graph_nodes", "selected_graph_nodes")
                pins = context_ids("selected_native_graph_pins", "selected_graph_pins")
                if len(nodes) == 2:
                    params.setdefault("source_node", nodes[0]); params.setdefault("target_node", nodes[1])
                if len(pins) == 2:
                    params.setdefault("source_pin", pins[0]); params.setdefault("target_pin", pins[1])
            missing = [
                slot for slot in list(decision.get("missing_info") or [])
                if params.get(slot) in (None, "")
            ]
            if missing:
                return EngineResult(
                    action="clarify",
                    label="Native Gameplay Edit",
                    text="Provide values for: " + ", ".join(missing),
                    metadata={"result_type": "missing_native_gameplay_arguments", "missing": missing, "route_decision": decision},
                )
            if not _is_approved(decision):
                return EngineResult(
                    action="clarify",
                    label="Native Gameplay Edit Confirmation",
                    text=(
                        f"Ready to {str(params.get('operation') or '').replace('_', ' ')} "
                        f"`{params.get('name')}` on locked asset `{asset_id}`. "
                        "A rollback snapshot will be captured and validation must pass. Confirm to continue."
                    ),
                    metadata={
                        "engine_path": "prompt_dispatch",
                        "result_type": "native_confirmation_required",
                        "operation": target_identifier,
                        "asset_id": asset_id,
                        "arguments": params,
                        "route_decision": decision,
                    },
                )
            result = edit_native_gameplay_class(project_root, database, asset_id, **params)
            return EngineResult(
                action="answer",
                label="Native Gameplay Edit",
                text=format_native_gameplay_class_edit(result),
                metadata={
                    "engine_path": "prompt_dispatch",
                    "result_type": "native_gameplay_class_edit",
                    "edit": result,
                    "route_decision": decision,
                },
            )
        if target_identifier in {"asset.rename", "asset.duplicate", "asset.delete"}:
            from tech_connector.game_engine.integration.native_asset_prompt_service import (
                format_native_asset_mutation,
                mutate_native_asset,
            )

            params = dict(decision.get("keyword_args") or {})
            missing = list(decision.get("missing_info") or [])
            if missing:
                return EngineResult(
                    action="clarify",
                    label="Native Asset Operation",
                    text="Provide values for: " + ", ".join(missing),
                    metadata={"result_type": "missing_native_asset_arguments", "missing": missing, "route_decision": decision},
                )
            if not _is_approved(decision):
                return EngineResult(
                    action="clarify",
                    label="Native Asset Operation Confirmation",
                    text=(
                        f"Ready to {params.get('operation')} native asset `{asset_id}`. "
                        "The target is locked and a recoverable receipt will be retained. Confirm to continue."
                    ),
                    metadata={
                        "engine_path": "prompt_dispatch",
                        "result_type": "native_confirmation_required",
                        "operation": target_identifier,
                        "asset_id": asset_id,
                        "arguments": params,
                        "route_decision": decision,
                    },
                )
            result = mutate_native_asset(project_root, database, asset_id, **params)
            return EngineResult(
                action="answer" if result["verified"] else "error",
                label="Native Asset Operation",
                text=format_native_asset_mutation(result),
                metadata={
                    "engine_path": "prompt_dispatch",
                    "result_type": "native_asset_mutation",
                    "mutation": result,
                    "route_decision": decision,
                },
            )
        if str(decision.get("target_identifier") or "") == "asset.compile":
            from tech_connector.game_engine.integration.native_asset_prompt_service import (
                compile_native_asset,
                format_native_asset_compile,
            )

            if not _is_approved(decision):
                return EngineResult(
                    action="clarify",
                    label="Native Asset Compile Confirmation",
                    text=(
                        f"Ready to compile native asset `{asset_id}` to derived runtime data. "
                        "The authored source will not be modified. Confirm to continue."
                    ),
                    metadata={
                        "engine_path": "prompt_dispatch",
                        "result_type": "native_confirmation_required",
                        "operation": "asset.compile",
                        "asset_id": asset_id,
                        "source_modified": False,
                        "route_decision": decision,
                    },
                )
            result = compile_native_asset(
                project_root,
                database,
                asset_id,
                target=str((decision.get("keyword_args") or {}).get("target") or "runtime"),
            )
            return EngineResult(
                action="answer" if result["succeeded"] else "error",
                label="Native Asset Compile",
                text=format_native_asset_compile(result),
                metadata={
                    "engine_path": "prompt_dispatch",
                    "result_type": "native_asset_compile",
                    "compile": result,
                    "route_decision": decision,
                },
            )
        if str(decision.get("target_identifier") or "") == "asset.validate":
            from tech_connector.game_engine.integration.native_asset_prompt_service import (
                format_native_asset_validation,
                validate_native_asset,
            )

            result = validate_native_asset(project_root, database, asset_id)
            return EngineResult(
                action="answer",
                label="Native Asset Validation",
                text=format_native_asset_validation(result),
                metadata={
                    "engine_path": "prompt_dispatch",
                    "result_type": "native_asset_validation",
                    "validation": result,
                    "route_decision": decision,
                },
            )
        result = assess_native_gameplay_features(
            project_root,
            database,
            asset_id,
            feature_query=context.text,
        )
        return EngineResult(
            action="answer",
            label="Native Engine Assessment",
            text=format_native_feature_assessment(result),
            metadata={
                "engine_path": "prompt_dispatch",
                "result_type": "native_gameplay_feature_assessment",
                "assessment": result,
                "route_decision": decision,
            },
        )


# These creators return a set of roles with no primary asset. A later step
# must name its target even when another creation or selection is available.
_NATIVE_ASSET_SETS = frozenset({
    "create_character_surface_materials", "create_starter_character", "create_game_project_from_template",
})


@dataclass
class NativeOperationSequenceRouteHandler:
    handler_id: str = "NativeOperationSequenceHandler"
    requires: set[str] = field(default_factory=lambda: {CAP_ACTIVE_PROJECT})

    def execute(
        self,
        decision: dict,
        context: RequestContext,
        emit: ProgressCallback,
        activity: ActivityCallback | None = None,
    ) -> EngineResult:
        if _conditional_request(decision, context):
            return _wait_for_condition(decision)
        from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
        from tech_connector.game_engine.integration.native_editor_operation_service import (
            native_editor_operation_catalog,
        )

        project_root = str((context.project_roots or ("",))[0] or "")
        if not project_root:
            return EngineResult(action="clarify", label="Native Operation Sequence",
                                text="Select a project before preparing this sequence.",
                                metadata={"result_type":"missing_native_project"})
        extras = dict(context.extras or {})
        database = extras.get("asset_database")
        if not isinstance(database, AssetDatabase):
            database = AssetDatabase(Path(project_root) / ".tech_connector" / "assets.sqlite3")
        active_asset = str(
            extras.get("active_native_asset_id")
            or extras.get("selected_native_asset_id")
            or ""
        )
        catalog = native_editor_operation_catalog()
        operations = [dict(row or {}) for row in decision.get("operations") or []]
        prepared = []
        producer_index = None
        if not operations:
            return EngineResult(action="error", label="Native Operation Sequence",
                                text="No operations were provided.", metadata={"result_type":"native_sequence_invalid"})
        for row in operations:
            key = str(row.get("operation") or "")
            operation = catalog.get(key)
            if operation is None:
                return EngineResult(
                    action="error", label="Native Operation Sequence",
                    text=f"Unknown native operation: `{key}`.",
                    metadata={"result_type": "native_sequence_invalid", "route_decision": decision},
                )
            params = dict(row.get("keyword_args") or {})
            source_index = None
            if "asset_id" in operation.required and not params.get("asset_id"):
                if producer_index is not None:
                    if prepared[producer_index]["operation"].method not in _NATIVE_ASSET_SETS:
                        source_index = producer_index
                elif active_asset:
                    params["asset_id"] = active_asset
            missing = [name for name in operation.required if params.get(name) in (None, "")]
            unresolved = [name for name in missing if not (name == "asset_id" and source_index is not None)]
            if unresolved:
                return EngineResult(
                    action="clarify", label="Native Operation Sequence",
                    text=f"`{key}` still needs: {', '.join(unresolved)}.",
                    metadata={
                        "result_type": "native_sequence_missing_arguments",
                        "operation": key,
                        "missing": unresolved,
                        "route_decision": decision,
                    },
                )
            prepared.append({"operation": operation, "arguments": params, "asset_source": source_index})
            if operation.mutates_project and operation.method.startswith("create_"):
                producer_index = len(prepared) - 1

        if decision.get("operation_mode") == "preview":
            return EngineResult(
                action="answer", label="Native Operation Sequence Preview",
                text="Native sequence preview\n" + "\n".join(
                    f"{index}. {item['operation'].key} {json.dumps(item['arguments'], sort_keys=True, default=str)}"
                    + (f" using asset from step {item['asset_source'] + 1}" if item["asset_source"] is not None else "")
                    for index, item in enumerate(prepared, 1)
                ) + "\nNothing has been executed.",
                metadata={
                    "result_type": "native_sequence_preview",
                    "operations": [
                        {"operation": item["operation"].to_dict(), "arguments": item["arguments"]}
                        for item in prepared
                    ],
                    "executed": False,
                    "route_decision": decision,
                },
            )
        approved = _is_approved(decision)
        if not approved and (decision.get("requires_confirmation") or
                             any(item["operation"].mutates_project for item in prepared)):
            locked = {**decision, "operations":[{**row, "keyword_args":dict(item["arguments"])}
                                                for row,item in zip(operations, prepared)]}
            return EngineResult(
                action="clarify", label="Native Operation Sequence Confirmation",
                text="Ready to run this ordered native sequence: " + ", ".join(
                    item["operation"].key for item in prepared
                ) + ". Confirm once to continue.",
                metadata={
                    "result_type": "native_sequence_confirmation_required",
                    "operations": [item["operation"].key for item in prepared],
                    "route_decision": locked,
                },
            )

        from ..execution_journal import BusyTarget, hold_targets
        try:
            with hold_targets({}, project_root):
                return self._run_sequence(prepared, project_root, database, decision)
        except BusyTarget as exc:
            return EngineResult(action="error", label="Native Operation Sequence", text=str(exc),
                                metadata={"result_type": "native_sequence_busy", "executed": False})

    @staticmethod
    def _run_sequence(prepared, project_root, database, decision):
        from tech_connector.game_engine.integration.native_editor_operation_service import (
            NativeRollbackIncomplete, execute_native_editor_operation,
        )
        from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal

        completed = []
        created_assets = set()
        created_sources = {}
        affected_asset_id = ""
        touched = {}
        journal = NativeEditorUndoJournal(project_root, database)
        sequence_undo_token = ""
        sequence_undo = None

        def checkpoint_changes():
            changes = {"created": created_assets, "expected_states": touched}
            if created_sources:
                changes["created_sources"] = created_sources
            return changes

        try:
            if any(item["operation"].mutates_project for item in prepared):
                sequence_undo_token = journal.begin("native.operation_sequence", {
                    "steps": [{"operation": item["operation"].key, "arguments": item["arguments"]}
                              for item in prepared],
                    "operations": [item["operation"].key for item in prepared],
                    **{f"step_{i}_{k}": v for i, item in enumerate(prepared)
                       for k, v in item["arguments"].items() if k == "asset_id" or k.endswith("_asset_id")},
                })
                baseline = journal.baseline(sequence_undo_token)
            for number, item in enumerate(prepared, 1):
                if created_sources:
                    journal.check_sources(created_sources)
                operation = item["operation"]
                params = dict(item["arguments"])
                if item["asset_source"] is not None:
                    source = completed[item["asset_source"]]
                    bound_asset = source.get("affected_asset_id")
                    if (not bound_asset or set(source.get("created_asset_ids") or ()) != {bound_asset}
                            or database.asset(bound_asset) is None):
                        raise ValueError("The referenced creation must supply exactly one verified asset.")
                    params["asset_id"] = bound_asset
                if operation.mutates_project:
                    for asset_id, state in {**baseline, **touched}.items():
                        journal.assert_unchanged(asset_id, state)
                    journal.start_sequence_step(sequence_undo_token, number)
                result = execute_native_editor_operation(
                    project_root, database, operation.key, params, record_undo=False,
                )
                if result.get("verified") is not True:
                    raise NativeRollbackIncomplete("The native editor could not verify the change.")
                if operation.mutates_project:
                    after = result.get("expected_states")
                    created = set(result.get("created_asset_ids") or ())
                    if not isinstance(after, dict) or not created.issubset(after):
                        raise NativeRollbackIncomplete("Missing ownership evidence for native changes.")
                    sources = result.get("created_sources", {})
                    if (not isinstance(sources, dict)
                            or not all(isinstance(p, str) and Path(p).is_absolute() for p in sources)
                            or len({Path(p) for p in (*created_sources, *sources)})
                            != len(created_sources) + len(sources)):
                        raise NativeRollbackIncomplete("Missing or duplicate native source ownership.")
                    target = result.get("affected_asset_id")
                    if operation.method in _NATIVE_ASSET_SETS:
                        if not created or created != after.keys() or (target and target not in created):
                            raise NativeRollbackIncomplete("The creation did not supply a verified asset set.")
                        affected_asset_id = ""
                    elif operation.method.startswith("create_") and (not target or database.asset(target) is None):
                        raise NativeRollbackIncomplete("The creation did not return an existing asset.")
                    elif target:
                        affected_asset_id = target
                    created_assets.update(created)
                    created_sources.update(sources)
                    touched.update(after)
                    journal.finish_sequence_step(sequence_undo_token, number, **checkpoint_changes())
                completed.append(result)
            if sequence_undo_token:
                sequence_undo = journal.commit(sequence_undo_token, **checkpoint_changes())
        except Exception as exc:
            failures = [str(exc)] if isinstance(exc, NativeRollbackIncomplete) else []
            if sequence_undo_token and not failures:
                try:
                    if touched or created_sources:
                        journal.commit(sequence_undo_token, **checkpoint_changes())
                        journal.undo(sequence_undo_token, rollback=True)
                    else:
                        journal.discard(sequence_undo_token)
                except Exception as problem:
                    failures.append(str(problem))
            return EngineResult(
                action="error", label="Native Operation Sequence",
                text=(f"Native sequence failed. Rollback needs review. {exc}" if failures else
                      f"Native sequence failed and completed changes were rolled back: {exc}"),
                metadata={
                    "result_type": "native_sequence_rollback_incomplete" if failures else "native_sequence_rolled_back",
                    "completed_steps": completed,
                    "error": str(exc), "rollback_errors": failures,
                    "rolled_back": not failures, "requires_reconciliation": bool(failures),
                    "undo_token": sequence_undo_token if failures else "",
                    "route_decision": decision,
                },
            )
        return EngineResult(
            action="answer", label="Native Operation Sequence",
            text="Ran the native sequence. " + ", ".join(item["operation"] for item in completed),
            metadata={
                "result_type": "native_sequence_completed",
                "completed_steps": completed,
                "affected_asset_id": affected_asset_id,
                "undo_token": str((sequence_undo or {}).get("token") or ""),
                "undo_available": bool(
                    sequence_undo and sequence_undo.get("recoverable")
                ),
                "route_decision": decision,
            },
        )


def _needs_write_inspection(report,actions):
    """A terminal dispatch confirms delivery only. Keep query-only answers usable."""
    from tech_connector.services.execution_acceptance import acceptance
    return (report.get("status")=="completed"
            and any(a["type"] not in {"query_dcc","mcp_read_tool"} for a in actions)
            and (not acceptance(report)["verified"]
                 or (report.get("acceptance") or {}).get("verified") is False))


@dataclass
class DccExecutionRouteHandler:
    handler_id: str = "DCCExecutionHandler"
    requires: set[str] = field(default_factory=lambda: {CAP_DCC_CONNECTION})

    def execute(
        self,
        decision: dict,
        context: RequestContext,
        emit: ProgressCallback,
        activity: ActivityCallback | None = None,
    ) -> EngineResult:
        from tech_connector.game_engine.integration.dcc_execution_service import (
            build_dcc_execution_request,
            default_dcc_execution_adapters,
        )
        from tech_connector.services.interaction_quality_service import (
            build_execution_plan,
            build_result_card,
            recovery_options,
            update_execution_plan,
        )

        request = build_dcc_execution_request(decision, context)
        if request.operation_mode == "query":
            from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
            descriptor = registered_dcc_operation(request.execution_environment, request.target_identifier)
            if descriptor is not None and descriptor.mutates_project:
                return EngineResult(action="error", label="DCC Query",
                                    text="This operation changes the project and cannot run as a query.",
                                    metadata={"result_type":"unsafe_scene_query"})
        execution_plan = build_execution_plan(decision, request.to_dict())
        emit(ProgressEvent("execution_plan", "I found the operation and am checking what it needs.", 1, len(execution_plan)))

        if not request.missing_slots and (request.approved or (
                decision.get("supervise_execution") is True and request.operation_mode == "query")):
            supervised = self._execute_supervised({
                **decision,
                "host": request.execution_environment,
                "operation_mode": request.operation_mode,
                "target_identifier": request.target_identifier,
                "keyword_args": request.keyword_args,
            }, context)
            if supervised is not None:
                status = str(supervised.get("status") or ("succeeded" if supervised.get("ok") else "failed"))
                return EngineResult(
                    action="answer" if supervised.get("ok") or status=="executed_unverified" else "error",
                    label="DCC Execution",
                    text=self._format_supervised_result(supervised),
                    metadata={
                        "engine_path": "prompt_dispatch",
                        "result_type": f"dcc_supervised_{status}",
                        "supervised_result": supervised,
                        "acceptance": (supervised.get("execution_report") or supervised.get("report") or {}).get("acceptance", {}),
                        "execution_report": supervised.get("execution_report") or supervised.get("report") or {},
                        "dcc_request": request.to_dict(),
                        "selected_adapter": request.execution_environment,
                        "execution_plan": update_execution_plan(execution_plan, status=status, result_type=f"dcc_supervised_{status}"),
                        "result_card": build_result_card(decision=decision, request=request.to_dict()),
                        "recovery_options": recovery_options(result_type=f"dcc_supervised_{status}", dispatch_result=supervised),
                    },
                )

        adapters = default_dcc_execution_adapters()
        adapter = adapters.get(request.execution_environment)
        if not adapter:
            from tech_connector.services.reasoning.clarification_service import build_slot_clarification

            clarification = build_slot_clarification(
                decision=decision,
                context=context,
                missing_slots=["execution_environment"],
                execution_request=request.to_dict(),
                reason="No registered execution adapter matched the resolved host.",
            )
            return EngineResult(
                action="clarify",
                label="DCC Execution",
                text=clarification.text,
                metadata={
                    "engine_path": "prompt_dispatch",
                    "result_type": "missing_adapter",
                    "dcc_request": request.to_dict(),
                    "missing_capabilities": [{"capability": "execution_adapter", "current_state": "missing"}],
                    "execution_plan": execution_plan,
                    "result_card": build_result_card(decision=decision, request=request.to_dict()),
                    "recovery_options": recovery_options(result_type="missing_adapter"),
                    **clarification.to_metadata(),
                },
            )

        check = adapter.check_capabilities(request, context)
        if not check.ok:
            from tech_connector.services.reasoning.clarification_service import build_slot_clarification

            failures = check.to_dict()["failures"]
            missing_slots = list(request.missing_slots)
            capability_slots = [
                str(failure.get("capability") or "")
                for failure in failures
                if failure.get("capability") and failure.get("current_state") in {"missing", "missing_slots"}
            ]
            clarification = build_slot_clarification(
                decision=decision,
                context=context,
                missing_slots=missing_slots or capability_slots,
                execution_request=request.to_dict(),
                reason="Required capabilities or arguments are not ready.",
            )
            text = clarification.text
            if any(failure.get("required_user_action") for failure in failures):
                text = self._format_capability_failures(request, failures)
            return EngineResult(
                action="clarify",
                label="DCC Execution",
                text=text,
                metadata={
                    "engine_path": "prompt_dispatch",
                    "result_type": "capability_failure",
                    "dcc_request": request.to_dict(),
                    "missing_capabilities": failures,
                    "missing_slots": missing_slots,
                    "selected_adapter": request.execution_environment,
                    "execution_plan": execution_plan,
                    "result_card": build_result_card(decision=decision, request=request.to_dict()),
                    "recovery_options": recovery_options(result_type="missing_capabilities"),
                    **clarification.to_metadata(),
                },
            )

        emit(ProgressEvent("argument_validation", "The inputs are ready." if not request.missing_slots else "I need one more input before I can run this.", 3, len(execution_plan)))

        if request.preview_only or request.operation_mode == "preview":
            result = adapter.preview(request, context)
        elif request.operation_mode == "query":
            result = adapter.query(request, context)
        else:
            from tech_connector.game_engine.integration.dcc_execution_service import DccDispatchResult
            from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
            descriptor = registered_dcc_operation(request.execution_environment, request.target_identifier)
            if request.missing_slots:
                result = DccDispatchResult("missing_slots", request.execution_environment, request.operation_mode,
                                           "Required inputs are missing.", missing_slots=request.missing_slots)
            elif descriptor is not None and not descriptor.mutates_project:
                result = adapter.query(request, context)
            else:
                result = DccDispatchResult(
                    "confirmation_required", request.execution_environment, request.operation_mode,
                    "Review the operation before making a change.",
                    confirmation_request={"operation": request.target_identifier, "arguments": request.keyword_args},
                )
        execution_plan = update_execution_plan(execution_plan, status=result.status, result_type=f"dcc_{result.status}")

        action = "answer"
        if result.status in {"confirmation_required", "missing_slots"}:
            action = "clarify"
        elif result.status not in {"success", "completed", "ok", "preview", "preview_only"}:
            action = "error"
        clarification_metadata = {}
        text = result.rendered_output or result.user_message
        if result.status == "missing_slots":
            from tech_connector.services.reasoning.clarification_service import build_slot_clarification

            clarification = build_slot_clarification(
                decision=decision,
                context=context,
                missing_slots=list(result.missing_slots or request.missing_slots),
                execution_request=request.to_dict(),
                dispatch_result=result.to_dict(),
                reason="Known operation needs missing argument values before execution.",
            )
            text = clarification.text
            clarification_metadata = clarification.to_metadata()
        elif result.status == "confirmation_required":
            if (result.confirmation_request or {}).get("operation") == "scene.object_exists" and result.user_message:
                text = result.user_message
            else:
                from tech_connector.services.reasoning.clarification_service import build_confirmation

                clarification = build_confirmation(
                    decision=decision,
                    context=context,
                    execution_request=request.to_dict(),
                    dispatch_result=result.to_dict(),
                )
                text = clarification.text
                clarification_metadata = clarification.to_metadata()
        return EngineResult(
            action=action,
            label="DCC Execution",
            text=text,
            metadata={
                "engine_path": "prompt_dispatch",
                "result_type": f"dcc_{result.status}",
                "dispatch_result": result.to_dict(),
                "dcc_request": request.to_dict(),
                "selected_adapter": request.execution_environment,
                "execution_plan": execution_plan,
                "result_card": build_result_card(
                    decision=decision,
                    request=request.to_dict(),
                    dispatch_result=result.to_dict(),
                ),
                "recovery_options": recovery_options(result_type=f"dcc_{result.status}", dispatch_result=result.to_dict()),
                **clarification_metadata,
            },
        )
    @staticmethod
    def _dispatch_graph(actions, decision, context):
        from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext

        # Sequence and single-operation adapters project inputs to a smaller
        # schema. Check the source before that projection can hide a guard.
        if any(row["type"] != "query_dcc" for row in actions) and (
                _conditional_request(decision, context) or has_conditions(actions)):
            return {"status": "rejected", "results": {}, "error": _CONDITION_REVIEW}
        extras = context.extras or {}
        from tech_connector.services.state_inspection import controller_review
        services = dict(extras.get("services") or {})
        for key, value in extras.items():
            if key.endswith("_bridge") or key in {"execution_repair", "model_escalation"}:
                services.setdefault(key, value)
        graph = {key:decision[key] for key in (
            "host_session_snapshot", "dcc_session_ports", "jira_task_snapshot", "dcc_context_snapshots",
            "dcc_inspection_snapshots", "unreal_context_snapshot", "development_part",
            "planning_review") if key in decision}
        for key in ("reviewed_document_versions", "reviewed_asset_versions"):
            if key in services:
                graph[key] = dict(services[key])
        graph["goal"] = context.text
        try:
            graph["actions"] = _direct_observations(actions, context.text)
        except (KeyError, TypeError, ValueError) as exc:
            return {"status":"rejected", "results":{}, "error":f"Cannot bind host inspection. {exc}"}
        preview = (decision.get("operation_mode") == "preview" or decision.get("preview_only") is True
                   or decision.get("mutation_scope") == "read_only" and any(a["type"] != "query_dcc" for a in actions))
        return ActionExecutionEngine().execute_plan(graph, ExecutionContext(
            project_root=str(context.project_roots[0]) if context.project_roots else "",
            project_roots=list(context.project_roots or []),
            active_file=str(context.current_file_path or ""),
            window=extras.get("window"), services=services,
            approved=_is_approved(decision),
            dry_run=preview,
            policy={**controller_review(services),
                    "goal": context.text, "settings":dict(extras.get("settings") or {}),
                    "submission_id":extras.get("submission_id") or decision.get("_submission_id")},
        ))

    def _execute_supervised(self, decision: dict, context: RequestContext) -> dict[str, Any] | None:
        host = str(decision.get("host") or decision.get("execution_environment") or "").strip().lower()
        params = dict(decision.get("keyword_args") or {})
        operation = str(decision.get("target_identifier") or decision.get("operation") or "").strip()
        max_retries = decision.get("max_retries")
        if max_retries is None:
            max_retries = 2
        if type(max_retries) is not int or max_retries < 0:
            return {"ok":False, "error":"The retry count must be a nonnegative integer."}
        if host == "unreal" and params.get("code") and operation in {"", "script.run", "execute_unreal_python"}:
            action = {
                "type": "execute_unreal_python",
                "id": "prompt_unreal_python",
                "args": {**params, "timeout": params.get("timeout") or 30},
                "expected_outcomes": list(decision.get("expected_outcomes") or []),
                "max_retries": max_retries,
            }
        elif host:
            action = {
                "type": "execute_dcc",
                "id": f"prompt_{host}_{operation.replace('.', '_') or 'execute'}",
                "args": {
                    "host": host,
                    "operation": operation,
                    "params": params,
                    "timeout": params.get("timeout") or 30,
                },
                "expected_outcomes": list(decision.get("expected_outcomes") or []),
                "max_retries": max_retries,
            }
        else:
            return None

        if decision.get("operation_mode") == "query":
            if action["type"] != "execute_dcc":
                return {"ok":False, "error":"Use a registered inspection for a read-only request."}
            action["type"] = "query_dcc"
        report = self._dispatch_graph([action], decision, context)
        result = report.get("results", {}).get(action["id"])
        if report["status"] == "dry_run":
            return {"ok":True, "status":"preview", "mutations_executed":False, "report":report}
        if result and result.get("ok") and _needs_write_inspection(report,[action]):
            return {**result,"ok":False,"status":"executed_unverified","requires_inspection":True,
                    "retryable":False,"outcome":report.get("outcome"),"execution_report":report}
        if result and (not result.get("ok") or report["status"] == "completed"):
            return {**result, "outcome":report.get("outcome"), "execution_report":report}
        failure = next((r for r in report.get("results", {}).values() if r.get("ok") is not True), {})
        return {"ok":False, "status":report["status"], "error":report.get("error") or failure.get("error") or
                "; ".join(report.get("validation", {}).get("errors", [])) or report["status"],
                "outcome":report.get("outcome"), "execution_report":report, "report":report}

    @staticmethod
    def _format_supervised_result(result: dict[str, Any]) -> str:
        status = result.get("status") or ("succeeded" if result.get("ok") else "failed")
        lines = (["The application acknowledged the change. Inspect the result before retrying."]
                 if status=="executed_unverified" else [f"Supervised execution {status}."])
        if (result.get("outcome") or {}).get("summary"):
            lines.append(result["outcome"]["summary"])
        if result.get("retry_count"):
            lines.append(f"Repair attempts: {result.get('retry_count')}.")
        if result.get("failure_category"):
            lines.append(f"Failure category: {result.get('failure_category')}.")
        validations = result.get("validation_results") or []
        if validations:
            passed = sum(1 for item in validations if item.get("passed") is True)
            lines.append(f"Validation: {passed}/{len(validations)} passed.")
        error = result.get("error") or result.get("stderr") or ""
        if error and not result.get("ok"):
            lines.append(str(error)[:1200])
        return "\n".join(lines)

    def _format_capability_failures(self, request, failures: list[dict]) -> str:
        lines = [
            "I resolved this as a DCC execution request, but it is not ready to run.",
            "",
            f"Host: `{request.execution_environment or 'missing'}`",
            f"Mode: `{request.operation_mode}`",
            f"Target: `{request.callable_name or request.target_identifier or 'missing'}`",
        ]
        if request.argument_schema.get("signature"):
            lines.append(f"Signature: `{request.argument_schema.get('signature')}`")
        if request.missing_slots:
            lines.append("Missing slots: " + ", ".join(f"`{slot}`" for slot in request.missing_slots))
        if failures:
            lines.append("")
            lines.append("Capability failures:")
            for failure in failures:
                lines.append(
                    f"- `{failure.get('capability')}`: {failure.get('current_state')}"
                    + (f" - {failure.get('required_user_action')}" if failure.get("required_user_action") else "")
                )
        return "\n".join(lines)


def _direct_observations(actions, prompt):
    """Bind the same registered readbacks as the planner without rewriting approved edits."""
    from .prompt_execution_context_service import _attach_registered_inspections
    from .revision_bindings import rebind_positions
    from .row_inspection_bindings import bind_row_inspections

    if not any(a["type"] == "execute_dcc" for a in actions):
        return actions
    ids = {a["id"]:f"planned_{i}" for i, a in enumerate(actions, 1)}
    if len(ids) != len(actions):
        raise ValueError("Duplicate action IDs")
    calls = rebind_positions([{
        "action_type":a["type"], "arguments":a["args"], "_original":a["id"],
        "expected_outcomes":a.get("expected_outcomes", []),
        "depends_on":a.get("depends_on", []),
    } for a in actions], ids)
    calls, _ = _attach_registered_inspections(calls, prompt, read_only_additions=True)
    bind_row_inspections(calls)
    restore = {f"planned_{i}":row.get("_original", f"inspection_{i}") for i, row in enumerate(calls, 1)}
    originals = {a["id"]:a for a in actions}
    ordered = []
    for i, row in enumerate(rebind_positions(calls, restore), 1):
        key = restore[f"planned_{i}"]
        if "_original" not in row and (row["action_type"] != "query_dcc" or key in originals):
            raise ValueError("Automatic observations must be distinct read-only steps")
        parents = list(row.get("depends_on") or [])
        if ordered and ordered[-1]["id"] not in parents:
            parents.append(ordered[-1]["id"])
        ordered.append({**originals.get(key, {}), "id":key, "type":row["action_type"],
                        "args":row["arguments"], "depends_on":parents,
                        "expected_outcomes":row.get("expected_outcomes", [])})
    return ordered


def _is_approved(decision):
    return decision.get("approved") is True or decision.get("confirmation_accepted") is True


@dataclass
class DccOperationSequenceRouteHandler:
    """Execute an explicitly grounded, dependency-ordered DCC operation list."""

    handler_id: str = "DCCOperationSequenceHandler"
    requires: set[str] = field(default_factory=lambda: {CAP_DCC_CONNECTION})

    def execute(
        self,
        decision: dict,
        context: RequestContext,
        emit: ProgressCallback,
        activity: ActivityCallback | None = None,
    ) -> EngineResult:
        operations = [dict(row or {}) for row in decision.get("operations") or []]
        approved = _is_approved(decision)
        if decision.get("requires_confirmation") and not approved and decision.get("operation_mode") != "preview":
            labels = ", ".join(str(row.get("operation") or row.get("id") or "operation") for row in operations)
            return EngineResult(
                action="clarify",
                label="DCC Sequence Confirmation",
                text=f"Ready to run these operations in order. {labels}. Confirm to continue.",
                metadata={
                    "engine_path": "prompt_dispatch",
                    "result_type": "dcc_sequence_confirmation_required",
                    "operations": operations,
                    "route_decision": decision,
                },
            )

        from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
        actions = []
        for index, row in enumerate(operations, 1):
            host = str(row.get("host") or decision.get("host") or "unreal")
            operation = str(row.get("operation") or "")
            registered = registered_dcc_operation(host, operation)
            read = registered is not None and not registered.mutates_project
            parents = list(row.get("depends_on") or [])
            if actions and actions[-1]["id"] not in parents:
                parents.append(actions[-1]["id"])
            actions.append({
                "id":row.get("id") or f"operation_{index}",
                "type":"query_dcc" if read else "execute_dcc",
                "args":{"host":host, "operation":operation, "params":dict(row.get("keyword_args") or {}),
                        "callable":row.get("callable") or ""},
                "depends_on":parents,
                "expected_outcomes":list(row.get("expected_outcomes") or []),
            })
        report = DccExecutionRouteHandler._dispatch_graph(actions, decision, context)
        completed = []
        texts = []
        failed = None
        for index, action in enumerate(actions, 1):
            receipt = report.get("results", {}).get(action["id"])
            if not receipt:
                continue
            text = DccExecutionRouteHandler._format_supervised_result(receipt)
            step = {"id":action["id"], "operation":action["args"]["operation"],
                    "action":"answer" if receipt.get("ok") else "error",
                    "result_type":"dcc_supervised_" + str(receipt.get("status")), "text":text}
            texts.append(f"{index}. {step['operation']}: {text}")
            if not receipt.get("ok"):
                failed = step
                break
            completed.append(step)
        status = report["status"]
        delivered = bool(actions) and status == "completed" and len(completed) == len(actions)
        unverified = delivered and _needs_write_inspection(report,actions)
        ok = delivered and not unverified
        preview = status == "dry_run"
        if report.get("outcome", {}).get("summary"):
            texts.append(report["outcome"]["summary"])
        if unverified:
            texts.insert(0,"The application acknowledged the operations. Inspect the result before retrying.")
        elif not ok:
            texts.extend(report.get("validation", {}).get("errors", []))
            for key, failed_receipt in report.get("results", {}).items():
                if not failed_receipt.get("ok") and not failed:
                    texts.append(f"{key} " + DccExecutionRouteHandler._format_supervised_result(failed_receipt))
            texts.append(str(report.get("error") or status))
        return EngineResult(
            action="answer" if delivered or preview else "clarify" if status == "approval_required" else "error",
            label="DCC Operation Sequence", text="\n\n".join(texts),
            metadata={"engine_path":"prompt_dispatch", "execution_report":report,
                      "acceptance":report.get("acceptance", {}),
                      "result_type":"dcc_sequence_completed" if ok else
                          "dcc_sequence_executed_unverified" if unverified else
                          "dcc_sequence_preview" if preview else "dcc_sequence_incomplete",
                      "completed_steps":completed, "failed_step":failed, "route_decision":decision},
        )


@dataclass
class DccSceneQueryRouteHandler(DccExecutionRouteHandler):
    """Keep the scene-query dispatch path strictly read-only."""

    def execute(
        self,
        decision: dict,
        context: RequestContext,
        emit: ProgressCallback,
        activity: ActivityCallback | None = None,
    ) -> EngineResult:
        if decision.get("operation_mode") != "query" or decision.get("mutation_scope") != "read_only":
            return EngineResult(
                action="error",
                label="DCC Query",
                text="The scene-query route accepts read-only queries only.",
                metadata={"engine_path": "prompt_dispatch", "result_type": "unsafe_scene_query"},
            )
        safe_decision = {**decision, "approved": False, "confirmation_accepted": False, "supervise_execution": False}
        # A UI shortcut for "scene" may only show a file name. Preserve the
        # concrete reader and arguments approved by the common planner.
        from .dcc_capability_checks import resolve_host_read

        plan = (decision.get("execution_context") or {}).get("planning_result") or {}
        calls = plan.get("function_calls") or []
        host = str(decision.get("host") or "")
        reader = resolve_host_read(host, str(decision.get("target_identifier") or ""))
        if reader and len(calls) == 1 and calls[0].get("action_type") == "query_dcc":
            args = calls[0].get("arguments") or {}
            if (args.get("host") == host and args.get("operation") == reader[0]
                    and args.get("params", {}) == reader[1]):
                safe_decision["operations"] = [{"host": host, "operation": reader[0],
                                               "keyword_args": reader[1]}]
                return DccOperationSequenceRouteHandler().execute(safe_decision, context, emit, activity)
        if reader and calls:
            return EngineResult(
                action="clarify", label="DCC Query",
                text="The planned inspection and its registered reader differ. Refresh the request before running it.",
                metadata={"engine_path": "prompt_dispatch", "result_type": "scene_query_mismatch"},
            )
        return super().execute(safe_decision, context, emit, activity)


@dataclass
class ImportCoverageRouteHandler:
    """Deterministically report scoped Python files with no inbound imports."""

    handler_id: str = "ImportCoverageHandler"
    requires: set[str] = field(default_factory=lambda: {CAP_ACTIVE_PROJECT})

    def execute(
        self,
        decision: dict,
        context: RequestContext,
        emit: ProgressCallback,
        activity: ActivityCallback | None = None,
    ) -> EngineResult:
        emit(ProgressEvent(
            stage="import_coverage",
            message="Analyzing Python imports",
            detail="Building the import graph for the requested directory.",
        ))
        scope = str(decision.get("target_identifier") or "").strip()
        roots = [Path(str(item)).resolve() for item in (getattr(context, "project_roots", None) or []) if item]
        if not roots:
            roots = [Path(str(getattr(context, "project_root", "") or ".")).resolve()]
        scope_path = Path(scope).expanduser().resolve() if scope else roots[0]
        # A scope outside the active roots is still allowed when explicitly named,
        # but an empty scope always means the active project root.
        if not scope_path.exists() or not scope_path.is_dir():
            return EngineResult(
                action="error",
                label="Import Coverage",
                text=f"The requested directory does not exist or is not a directory: `{scope_path}`",
                metadata={"result_type": "invalid_import_scope", "scope_path": str(scope_path)},
            )

        all_files: list[Path] = []
        for root in roots:
            if not root.exists():
                continue
            all_files.extend(
                p.resolve() for p in root.rglob("*.py")
                if "__pycache__" not in p.parts and not any(part.startswith(".") for part in p.parts)
            )
        all_files = sorted(set(all_files))
        scoped_files = [p for p in all_files if p == scope_path or scope_path in p.parents]

        def module_names(path: Path) -> set[str]:
            names: set[str] = set()
            for root in roots:
                try:
                    rel = path.relative_to(root)
                except ValueError:
                    continue
                parts = list(rel.with_suffix("").parts)
                if parts and parts[-1] == "__init__":
                    parts = parts[:-1]
                if parts:
                    dotted = ".".join(parts)
                    names.add(dotted)
                    names.add(parts[-1])
            return names

        module_to_files: dict[str, set[Path]] = {}
        file_modules: dict[Path, set[str]] = {}
        for path in all_files:
            names = module_names(path)
            file_modules[path] = names
            for name in names:
                module_to_files.setdefault(name, set()).add(path)

        inbound: dict[Path, set[Path]] = {path: set() for path in scoped_files}
        parse_errors: list[str] = []
        for source in all_files:
            try:
                tree = ast.parse(source.read_text(encoding="utf-8", errors="replace"), filename=str(source))
            except Exception as exc:
                parse_errors.append(f"{source}: {exc}")
                continue
            imported: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    base = node.module or ""
                    if base:
                        imported.add(base)
                    for alias in node.names:
                        if base and alias.name != "*":
                            imported.add(f"{base}.{alias.name}")
            for imported_name in imported:
                candidates: set[Path] = set()
                probe = imported_name
                while probe:
                    candidates.update(module_to_files.get(probe, set()))
                    probe = probe.rpartition(".")[0]
                for target in candidates:
                    if target in inbound and target != source:
                        inbound[target].add(source)

        excluded_names = {"__init__.py", "__main__.py", "setup.py", "conftest.py"}
        candidates = [p for p in scoped_files if p.name not in excluded_names]
        unimported = [p for p in candidates if not inbound.get(p)]
        imported = [p for p in candidates if inbound.get(p)]

        def display(path: Path) -> str:
            for root in roots:
                try:
                    return str(path.relative_to(root))
                except ValueError:
                    pass
            return str(path)

        lines = [
            f"Scanned `{scope_path}` against {len(all_files)} Python files in the active tool codebase.",
            "",
            f"Files with no static inbound imports: **{len(unimported)}**",
        ]
        if unimported:
            lines.extend(f"- `{display(path)}`" for path in unimported)
        else:
            lines.append("- None found.")
        lines.extend([
            "",
            f"Files with at least one inbound import: **{len(imported)}**",
            "",
            "This is static AST analysis. Dynamic imports, plugin discovery, subprocess loading, file-path execution, and framework registration may still use files that appear unimported.",
        ])
        if parse_errors:
            lines.append(f"\nParse warnings: {len(parse_errors)} file(s) could not be analyzed.")

        return EngineResult(
            action="answer",
            label="Import Coverage",
            text="\n".join(lines),
            metadata={
                "engine_path": "prompt_dispatch",
                "result_type": "import_coverage",
                "scope_path": str(scope_path),
                "scanned_file_count": len(all_files),
                "scoped_file_count": len(scoped_files),
                "unimported_files": [str(path) for path in unimported],
                "imported_files": [str(path) for path in imported],
                "parse_errors": parse_errors[:25],
                "route_decision": decision,
            },
        )

def default_route_handlers() -> dict[str, PromptRouteHandler]:
    from tech_connector.engine.providers import (
        ActionGraphProvider,
        ConnectionStatusProvider,
        ProjectHealthProvider,
        ProjectSearchProvider,
        TargetDiscoveryEditProvider,
    )

    return {
        "capability.program": DeterministicCapabilityProgramRouteHandler(),
        "engine.native_capability": NativeEngineCapabilityRouteHandler(),
        "native.operation_sequence": NativeOperationSequenceRouteHandler(),
        "engine.import_coverage": ImportCoverageRouteHandler(),
        "engine.project_health": ProviderRouteHandler(
            "ProjectHealthHandler",
            ProjectHealthProvider(),
            {CAP_ACTIVE_PROJECT, CAP_PROJECT_INDEX, CAP_PYTHON_SYMBOLS},
        ),
        "engine.project_search": ProviderRouteHandler(
            "ProjectSearchHandler",
            ProjectSearchProvider(),
            {CAP_ACTIVE_PROJECT, CAP_PROJECT_INDEX},
        ),
        "engine.connection_status": ProviderRouteHandler(
            "ConnectionStatusHandler",
            ConnectionStatusProvider(),
            set(),
        ),
        "engine.target_discovery": ProviderRouteHandler(
            "TargetDiscoveryHandler",
            TargetDiscoveryEditProvider(),
            {CAP_ACTIVE_PROJECT, CAP_PROJECT_INDEX, CAP_PYTHON_SYMBOLS},
        ),
        "engine.action_graph": ProviderRouteHandler(
            "WorkflowHandler",
            ActionGraphProvider(),
            {CAP_ACTIVE_PROJECT, CAP_PROJECT_INDEX, CAP_PYTHON_SYMBOLS, CAP_WORKFLOW_GRAPH},
        ),
        "ui.github_import": PassthroughRouteHandler(
            "GitHubHandler",
            "GitHub/repository ingestion is handled by the UI import flow.",
        ),
        "llm.chat": PassthroughRouteHandler(
            "LocalLLMHandler",
            "General chat should continue through the model router.",
            {CAP_LLM},
        ),
        "dcc.execution_pipeline": DccExecutionRouteHandler(),
        "dcc.operation_sequence": DccOperationSequenceRouteHandler(),
        "dcc.scene_query": DccSceneQueryRouteHandler(),
        "dcc.prototype_pipeline": DccExecutionRouteHandler("DCCPrototypeHandler"),
        "unreal.capability_pipeline": DccExecutionRouteHandler("UnrealExecutionHandler"),
    }


def _bound_dispatch_conflict(decision, execution, context, intent):
    """Compare the submitted destination with the current request before any handler runs."""
    from .prompt_execution_context_service import _same_edit_target

    submitted = execution.get("execution_decision") or {}
    original = execution.get("prompt") or intent.get("objective")
    if original and context.text not in (original, execution.get("normalized_prompt")):
        return "The request changed after interpretation. Refresh its context before dispatch."
    if submitted.get("execution_route") and submitted["execution_route"] != decision.get("execution_route"):
        return "The selected handler changed after interpretation. Review the revised plan first."
    for field in ("host", "execution_environment"):
        if submitted.get(field) and submitted[field] != decision.get(field):
            return "The selected host changed after interpretation. Refresh before execution."
    source = (intent.get("kind") in {"editor_edit", "source_edit", "edit_then_verify"}
              or submitted.get("target_type") == "code"
              or decision.get("execution_route") == "engine.target_discovery")
    target = intent.get("target") if source else None
    target = target or submitted.get("target_identifier")
    proposed = decision.get("target_identifier")
    root = decision.get("project_root")
    if target:
        if source:
            if not proposed or not _same_edit_target(proposed, target, root):
                return "The proposed source file differs from the submitted target. Refresh before editing."
            active = (context.extras or {}).get("active_editor") or {}
            if (intent.get("source") == "active_editor" or intent.get("kind") == "editor_edit"
                    or submitted.get("intent_category") == "context_bound_code_edit"):
                for path in (context.current_file_path, active.get("path")):
                    if path and not _same_edit_target(path, target, root):
                        return "The active editor file changed after the request. Refresh before editing."
        elif proposed != target:
            return "The selected destination changed after interpretation. Review the revised plan first."
    if submitted.get("mutation_scope") == "read_only" and decision.get("mutation_scope") not in (
            "read_only", "", None):
        return "The submitted request does not permit a change."
    return ""


class PromptDispatchService:
    """Single route-decision-to-handler orchestrator."""

    def __init__(self, handlers: dict[str, PromptRouteHandler] | None = None):
        self.handlers = handlers or default_route_handlers()

    def dispatch(
        self,
        decision: dict,
        context: RequestContext,
        emit: ProgressCallback,
        activity: ActivityCallback | None = None,
    ) -> EngineResult:
        started = time.perf_counter()
        from uuid import uuid4
        decision = dict(decision or {})
        decision.setdefault("_submission_id", uuid4().hex)
        from tech_connector.services.execution_diagnostics import capture_event
        capture_event("request", route=decision.get("execution_route"), host=decision.get("host"),
                      payload={"prompt": context.text, "intent": decision.get("request_understanding"),
                               "operation": decision.get("target_identifier")})
        if context.project_roots:
            decision["project_root"] = str(context.project_roots[0])
        from tech_connector.services.route_diagnostics_service import (
            build_route_diagnostic_report, build_routing_inspector,
        )
        # Request context may refine an incomplete record. An explicit
        # read-only ceiling survives even when the original plan allowed writes.
        submitted_read_only = (decision.get("request_understanding") or {}).get("read_only_requested") is True
        # A newer scheduling view must not silently remove a guard from the submission.
        submitted_conditions = _conditional_request(decision, context)
        selected = str(decision.get("route") or "")
        conflicts = []
        canonical_context = dict(
            decision.get("execution_context") or (context.extras or {}).get("prompt_execution_context") or {}
        )
        if canonical_context:
            decision["execution_context"] = canonical_context
            for field_name, alias in (("request_understanding", "understanding"),
                                      ("semantic_execution_contract", "semantic_contract"),
                                      ("task_graph", "goal_graph"), ("evidence_state", "evidence_state")):
                value = canonical_context.get(field_name) or canonical_context.get(alias)
                if value:
                    decision[field_name] = _scheduling_graph(value) if field_name == "task_graph" else dict(value)
            if decision.get("task_graph"):
                decision["goal_graph"] = decision["task_graph"]
        if submitted_read_only:
            decision["request_understanding"] = {**decision.get("request_understanding", {}),
                                                  "read_only_requested": True, "mutation_requested": False}
        intent = (decision.get("semantic_execution_contract") or {}).get("request_intent") or {}
        plan = canonical_context.get("planning_result") or {}
        review = plan.get("request_plan_verification") or {}
        graph_bound = bool(review.get("reviewed_invocations_sha256"))
        kind = intent.get("kind")
        expected = {"guidance": "llm.chat", "code_reply": "llm.chat",
                    "edit_then_verify": "engine.target_discovery", "source_edit": "engine.target_discovery"}.get(kind)
        if graph_bound and not expected:
            expected = "engine.action_graph"
        if (not expected and intent.get("route") == "project_search"
                and plan.get("primary_route") == "project_search"
                and not plan.get("mutation_requested") and not plan.get("execution_requested")
                and not intent.get("permissions", {}).get("write")):
            expected = "engine.project_search"
        # A bound read or operation can have no special destination kind.
        # It still owns dispatch and cannot be replaced by memory or UI hints.
        bound = bool(intent.get("objective") and intent.get("permissions"))
        locked = bool(bound or expected or kind in {"run", "host_document"})
        issue = ""
        profile = decision.get("user_prompt_preferences") or {}
        inspection = (profile.get("mode") in {"ask", "review", "plan"}
                      and decision.get("mutation_scope") == "read_only"
                      and decision.get("execution_route") in {"engine.project_search", "llm.chat"})
        permissions = intent.get("permissions") or {}
        if locked and not inspection:
            issue = _bound_dispatch_conflict(decision, canonical_context, context, intent)
            if plan.get("planning_failure"):
                issue = issue or str(plan["planning_failure"])
        if expected == "engine.target_discovery" and not inspection:
            if submitted_read_only or permissions.get("write") is False:
                issue = "The submitted read-only scope prevents this edit."
        if (intent.get("ambiguities") and (decision.get("request_understanding") or {}).get("requires_clarification")
                and not inspection):
            issue = " ".join(map(str, intent["ambiguities"]))
        if (locked and intent.get("host") and decision.get("host")
                and decision["host"] != intent["host"] and not inspection):
            issue = "The selected host changed after interpretation. Refresh before execution."
        if expected and decision.get("execution_route") != expected and not inspection:
            issue = f"Dispatch changed from {expected} to {decision.get('execution_route')}. Replan before execution."
        if graph_bound and not inspection:
            from .prompt_plan_verification_service import planning_block_reason
            issue = issue or planning_block_reason(plan)
            if (review.get("matches_request") is not True or not plan.get("function_calls")
                    or decision.get("operation_mode") == "clarify"):
                issue = issue or "No complete, aligned operation graph is available for dispatch."
        if locked and (context.extras or {}).get("capability_program"):
            conflicts.append("Ignored a competing capability program because the delivery path was already bound.")
        if decision.get("intent_category") == "missing_active_editor_file":
            issue = "Select the requested source file or provide its path before editing."
        elif decision.get("intent_category") == "missing_execution_host":
            issue = "Which application should receive this change? No scene has been modified."
        elif "verified_read_operation" in (decision.get("missing_info") or []):
            issue = "I need a verified read operation for this host before I can report its state."
        if issue:
            decision["routing_inspector"] = build_routing_inspector(context.text, decision, conflicts=[issue])
            decision["routing_inspector"]["dispatch"] = "blocked"
            result = EngineResult(action="clarify", label="Request changed", text=issue,
                metadata={"result_type": "route_contract_conflict", "route_decision": decision,
                          "routing_inspector": decision["routing_inspector"]})
            self._record_metric(decision, result, started)
            return result

        if not locked and isinstance((context.extras or {}).get("capability_program"), dict):
            decision.update({
                "route": "capability_program",
                "provider": "capability_platform",
                "execution_route": "capability.program",
                "handler_id": "DeterministicCapabilityProgramHandler",
                "operation_mode": "execute",
                "can_execute_directly": True,
            })
        try:
            from tech_connector.services.operation_memory_service import apply_operation_memory_to_decision

            memory = (context.extras or {}).get("operation_memory") or (context.extras or {}).get("active_operation_memory")
            if memory and not graph_bound and not bound:
                updated = apply_operation_memory_to_decision(decision, memory)
                if locked and any(updated.get(k) != decision.get(k) for k in
                        ("route", "execution_route", "provider", "mutation_scope", "host", "target_identifier")):
                    conflicts.append("Operation memory proposed a different destination. Kept the bound request.")
                else:
                    decision = updated
        except Exception:
            pass
        # Final ownership guard: import-coverage language must never reach the
        # generic project-search provider, even if an older/stale canonical
        # context was supplied by the UI.
        raw_prompt = str(
            getattr(context, "prompt", "")
            or getattr(context, "request", "")
            or getattr(context, "text", "")
            or decision.get("user_text")
            or decision.get("prompt_preview")
            or ""
        )
        if not locked and re.search(
            r"\b(?:files?|modules?)\s+(?:(?:are|is)\s+)?(?:not|never)\s+(?:being\s+)?imported\b|"
            r"\b(?:files?|modules?)\s+(?:aren['’]?t|isn['’]?t)\s+imported\b|"
            r"\bunimported\s+(?:files?|modules?)\b",
            raw_prompt.lower(),
        ):
            scope_match = re.search(
                r"(?P<path>(?:[A-Za-z]:[\\/]|[.]{1,2}[\\/]|/)[^\n\r:*?\"<>|]+?)"
                r"(?=\s*(?:$|[?.!,;]|\b(?:are|aren['’]?t|is|isn['’]?t|not|never|and|but)\b))",
                raw_prompt,
                re.I,
            )
            scope = scope_match.group("path").strip().rstrip(".?!,; ") if scope_match else str(decision.get("target_identifier") or "")
            decision.update({
                "route": "import_coverage",
                "provider": "import_coverage",
                "execution_route": "engine.import_coverage",
                "handler_id": "ImportCoverageHandler",
                "intent_category": "code_health",
                "operation_mode": "analyze_import_coverage",
                "target_type": "directory",
                "target_identifier": scope,
                "mutation_scope": "read_only",
                "requires_confirmation": False,
                "can_execute_directly": True,
            })

        decision["routing_inspector"] = build_routing_inspector(
            context.text, decision, selected=selected, conflicts=conflicts)
        goal_graph = _scheduling_graph(decision.get("task_graph") or decision.get("goal_graph") or {})
        goals = list(goal_graph.get("goals") or goal_graph.get("tasks") or [])
        goal_type = str(
            decision.get("goal_type")
            or goal_graph.get("goal_type")
            or ""
        ).lower()
        primary_goal = str(
            decision.get("primary_goal")
            or goal_graph.get("primary_goal")
            or goal_graph.get("goal")
            or ""
        )
        request_understanding = dict(decision.get("request_understanding") or {})

        if goal_graph and not bool(goal_graph.get("valid", True)):
            result = EngineResult(
                action="error",
                label="Request Understanding",
                text="The request goal graph is invalid and cannot be executed safely.",
                metadata={
                    "engine_path": "prompt_dispatch",
                    "result_type": "invalid_goal_graph",
                    "route_decision": decision,
                    "goal_graph": goal_graph,
                    "invalid_dependencies": list(goal_graph.get("invalid_dependencies") or []),
                    "duplicate_goal_ids": list(goal_graph.get("duplicate_goal_ids") or []),
                    "dependency_cycles": list(goal_graph.get("dependency_cycles") or []),
                },
            )
            self._record_metric(decision, result, started)
            return result

        completed_goal_ids = {
            str(value)
            for value in (
                (context.extras or {}).get("completed_goal_ids")
                or decision.get("completed_goal_ids")
                or []
            )
        }

        from tech_connector.services.prompt.prompt_task_splitter_service import next_achievable_goals

        outcomes = (context.extras or {}).get("condition_outcomes")
        ready_goals = next_achievable_goals(
            goal_graph, completed_goal_ids,
            condition_outcomes=outcomes if isinstance(outcomes, dict) else {},
        )
        # Dispatch can submit a whole program, not just the first ready goal.
        # An available read does not release an independent gated mutation.
        from .prompt_task_splitter_service import blocked_conditional_goals

        executable_route = decision.get("execution_route") not in {
            "llm.chat", "engine.project_search", "engine.project_health", "engine.connection_status",
            "engine.import_coverage", "dcc.scene_query",
        }
        # Scheduler hints can describe a possible next goal. They are never
        # evidence for executing the whole program, even after confirmation.
        guarded = submitted_conditions or has_conditions(decision)
        if decision.get("execution_route") == "capability.program":
            guarded = guarded or has_conditions(
                (context.extras or {}).get("capability_program") or decision.get("capability_program")
            )
        if executable_route and guarded and not inspection:
            decision["routing_inspector"]["dispatch"] = "blocked"
            decision["routing_inspector"]["conflicts"].append(_CONDITION_REVIEW)
            result = _wait_for_condition(
                decision, goal_graph=goal_graph, ready_goals=ready_goals,
                blocked_goal_ids=blocked_conditional_goals(goal_graph, completed_goal_ids, ()),
                routing_inspector=decision["routing_inspector"],
            )
            self._record_metric(decision, result, started)
            return result

        decision = dict(decision)
        decision["task_graph"] = goal_graph
        decision["goal_graph"] = goal_graph
        decision["primary_goal"] = primary_goal
        decision["goal_type"] = goal_type
        decision["ready_goals"] = ready_goals
        decision["completed_goal_ids"] = sorted(completed_goal_ids)
        availability = dict(
            decision.get("capability_availability")
            or (context.extras or {}).get("capability_availability")
            or {}
        )
        if not availability:
            try:
                from tech_connector.services.capability_availability_service import build_capability_availability

                availability = build_capability_availability(
                    status_cards=dict((context.extras or {}).get("status_cards") or {}),
                    settings=dict((context.extras or {}).get("settings") or {}),
                    include_live_checks=False,
                )
            except Exception:
                availability = {}
        # A cached UI status card may still say unknown/disconnected after the
        # authenticated host bridge has come online. For a live DCC request,
        # the verified direct connection is stronger evidence than that card.
        if decision.get("requires_dcc_connection") and self._has_direct_dcc_connection(decision):
            host = str(decision.get("execution_environment") or "").strip().lower()
            if host in {"", "dcc_host"}:
                host = str(decision.get("host") or "").strip().lower()
            availability = dict(availability)
            hosts = dict(availability.get("hosts") or {})
            hosts[host] = {
                **dict(hosts.get(host) or {}),
                "connected": True,
                "status": "connected",
                "light": "green",
                "detail": "Authenticated direct bridge is responding.",
                "source": "direct_bridge",
                "capabilities": ["live context", "execute commands"],
            }
            availability["hosts"] = hosts
            stale_warning_prefix = f"{host.replace('_', ' ').title()} is currently disconnected (status light:"
            for key in ("planner_warnings", "reasons"):
                decision[key] = [
                    warning for warning in decision.get(key) or []
                    if not str(warning).startswith(stale_warning_prefix)
                ]
        if availability:
            decision["capability_availability"] = availability
            try:
                from tech_connector.services.capability_availability_service import warning_for_decision

                warning = warning_for_decision(decision, availability)
            except Exception:
                warning = ""
            if warning:
                decision.setdefault("planner_warnings", [])
                if warning not in decision["planner_warnings"]:
                    decision["planner_warnings"].append(warning)
                decision.setdefault("reasons", [])
                if warning not in decision["reasons"]:
                    decision["reasons"].append(warning)

        if ready_goals:
            decision["current_goal"] = dict(ready_goals[0])
            decision["current_goal_id"] = str(
                ready_goals[0].get("task_id")
                or ready_goals[0].get("goal_id")
                or ""
            )
        else:
            decision["current_goal"] = {}
            decision["current_goal_id"] = ""

        # The goal graph is carried in metadata and rendered by PromptProgressService.
        # Emitting every goal as an ActivityEvent caused raw dataclass output, large
        # chat transcripts, and unnecessary UI work.

        read_only_requested = (request_understanding.get("read_only_requested") is True
                               or permissions.get("write") is False)
        mutation_requested = request_understanding.get("mutation_requested") is True
        mutation_goal_ids = {
            str(value)
            for value in (goal_graph.get("mutation_goal_ids") or [])
        }
        current_goal = dict(decision.get("current_goal") or {})
        current_goal_id = str(decision.get("current_goal_id") or "")
        current_goal_mutates = bool(
            current_goal
            and (
                not bool(current_goal.get("read_only", True))
                or current_goal_id in mutation_goal_ids
                or str(current_goal.get("goal_type") or "").lower() == "modify"
                or str(current_goal.get("action") or "").lower() == "modify_code"
            )
        )
        graph_has_mutation = bool(mutation_goal_ids) or any(
            not bool(goal.get("read_only", True))
            for goal in goals
        )

        from tech_connector.services.prompt.artifact_contract_service import (
            requests_generated_code_artifact,
        )

        # Target discovery also owns generated implementation artifacts. A user
        # may forbid live-tree mutation while still requesting complete code in
        # a disposable validation workspace.
        generated_code_artifact = requests_generated_code_artifact(decision)
        explicit_source_mutation = bool(
            str(decision.get("target_identifier") or "").strip()
            or str(decision.get("intent_category") or "").startswith("explicit_source")
            or str(decision.get("intent_category") or "").endswith("_code_edit")
        )
        target_discovery_has_mutation_goal = bool(mutation_requested and graph_has_mutation)
        # Preserve target_discovery for explicit code-generation requests (add a class/function in module).
        # These have file_mutation or file_modification scope and do not need a goal graph mutation marker.
        _td_is_explicit_code_gen = (
            str(decision.get("route") or "") == "target_discovery"
            and str(decision.get("mutation_scope") or "").lower() in {"file_mutation", "file_modification"}
            and str(decision.get("operation_mode") or "").lower() in {"generate", "edit", "write"}
        )
        if (
            str(decision.get("route") or "") == "target_discovery"
            and not locked and not _td_is_explicit_code_gen
            and not generated_code_artifact
            and str(decision.get("operation_mode") or "").lower() != "plan"
            and not explicit_source_mutation
            and (
                read_only_requested
                or not mutation_requested
                or not graph_has_mutation
                or (current_goal and not current_goal_mutates and not target_discovery_has_mutation_goal)
            )
        ):
            previous_route = str(decision.get("route") or "")
            previous_execution_route = str(decision.get("execution_route") or "")
            decision["route"] = "project_search"
            decision["provider"] = "project_search"
            decision["execution_route"] = "engine.project_search"
            decision["handler_id"] = "ProjectSearchProvider"
            decision["operation_mode"] = "query"
            decision["mutation_scope"] = "read_only"
            decision["requires_confirmation"] = False
            decision["can_execute_directly"] = True
            decision.setdefault("rejected_routes", [])
            if "target_discovery" not in decision["rejected_routes"]:
                decision["rejected_routes"].append("target_discovery")
            decision.setdefault("reasons", [])
            decision["reasons"].append(
                "Dispatcher corrected TargetDiscovery because the canonical "
                "goal graph does not expose an achievable mutation goal."
            )
            if activity:
                activity(
                    ActivityEvent(
                        "route_guard",
                        "Corrected handler ownership",
                        "Target discovery declined a non-mutating current goal.",
                        status="warn",
                        metadata={
                            "previous_route": previous_route,
                            "previous_execution_route": previous_execution_route,
                            "new_route": decision["route"],
                            "new_execution_route": decision["execution_route"],
                            "goal_type": goal_type,
                            "current_goal_id": current_goal_id,
                            "read_only_requested": read_only_requested,
                            "mutation_requested": mutation_requested,
                            "graph_has_mutation": graph_has_mutation,
                            "current_goal_mutates": current_goal_mutates,
                            "generated_code_artifact": generated_code_artifact,
                        },
                    )
                )

        # Teaching, explanation, comparison, and read-only generation must stay
        # on the LLM route even when project search is a supporting goal.
        if (
            not locked and goal_type in {"learn", "explain", "compare", "respond", "generate"}
            and not mutation_requested
            and str(decision.get("route") or "") == "project_search"
        ):
            previous_route = str(decision.get("route") or "")
            decision["route"] = "chat"
            decision["provider"] = "llm"
            decision["execution_route"] = "llm.chat"
            decision["handler_id"] = "LocalLLMHandler"
            decision["operation_mode"] = (
                "generate" if goal_type == "generate" else "respond"
            )
            decision["mutation_scope"] = "read_only"
            decision["requires_confirmation"] = False
            decision["can_execute_directly"] = True
            decision.setdefault("reasons", [])
            decision["reasons"].append(
                "Dispatcher preserved the terminal learning/generation goal; "
                "project search remains supporting context."
            )
            if activity:
                activity(
                    ActivityEvent(
                        "route_guard",
                        "Preserved terminal goal",
                        f"{previous_route} -> chat for goal type {goal_type}",
                        status="info",
                        metadata={
                            "goal_type": goal_type,
                            "primary_goal": primary_goal,
                            "ready_goal_ids": [
                                str(goal.get("task_id") or goal.get("goal_id") or "")
                                for goal in ready_goals
                            ],
                        },
                    )
                )

        execution_route = str(decision.get("execution_route") or "")
        if decision.get("route") != selected:
            decision["routing_inspector"] = build_routing_inspector(
                context.text, decision, selected=selected, conflicts=conflicts)
        decision["route_diagnostics"] = build_route_diagnostic_report(decision).to_dict()
        handler = self.handlers.get(execution_route)
        if not handler:
            result = EngineResult(
                action="clarify",
                label="Request",
                text="I couldn't determine the requested action. Please restate what you want me to do.",
                metadata={
                    "engine_path": "prompt_dispatch",
                    "result_type": "dispatch_error",
                    "route_decision": decision,
                    "dispatch_error": f"No handler registered for execution route: {execution_route or '<missing>'}",
                },
            )
            self._record_metric(decision, result, started)
            return result

        route = str(decision.get("route") or "").lower()
        if read_only_requested and execution_route in {
            "capability.program", "engine.native_capability", "native.operation_sequence", "engine.action_graph",
            "dcc.execution_pipeline", "dcc.operation_sequence", "dcc.prototype_pipeline", "unreal.capability_pipeline"
        }:
            decision.update(approved=False, confirmation_accepted=False, mutation_scope="read_only")
            # The graph provider derives mutation from the executable handlers.
            # A route-level "execute" can be a pure read. Keep explicit previews.
            if execution_route != "engine.action_graph" and (
                    decision.get("operation_mode") != "query" or execution_route in {
                    "capability.program", "native.operation_sequence", "dcc.operation_sequence"}):
                decision.update(operation_mode="preview", preview_only=True)
        route_guard_enabled = execution_route not in {"llm.chat", "engine.project_search"}
        if route_guard_enabled:
            plan_verification = extract_plan_verification(decision)
            matches_request = plan_verification.get("matches_request")
            if "matches_request" in plan_verification and matches_request is not True:
                from tech_connector.services.reasoning.clarification_service import build_plan_mismatch_clarification

                blocker = self._build_plan_mismatch_clarification(decision, route, plan_verification)
                clarification = None
                try:
                    clarification = build_plan_mismatch_clarification(
                        decision=decision,
                        route=route,
                        plan_verification=plan_verification,
                    )
                except Exception:
                    clarification = None
                metadata = {
                    "engine_path": "prompt_dispatch",
                    "result_type": "plan_contract_verification_failed",
                    "route_decision": dict(decision),
                    "request_plan_verification": plan_verification,
                    "execution_route": execution_route,
                    "route": route,
                }
                if clarification is not None:
                    blocker = clarification.text
                    metadata.update(clarification.to_metadata())
                result = EngineResult(
                    action="clarify",
                    label="Plan contract mismatch",
                    text=blocker,
                    metadata=metadata,
                )
                if activity:
                    activity(
                        ActivityEvent(
                            "clarification",
                            "Plan contract mismatch",
                            "The planner reported that the route does not match the user request.",
                            status="warn",
                            metadata={"route": route, "execution_route": execution_route},
                        )
                    )
                self._record_metric(decision, result, started)
                return result

        missing = self._missing_capabilities(handler.requires, decision, context)
        if missing:
            from tech_connector.services.reasoning.clarification_service import build_slot_clarification

            clarification = build_slot_clarification(
                decision=decision,
                context=context,
                missing_slots=sorted(missing),
                reason="The route is known, but required application context is missing.",
            )
            result = EngineResult(
                action="clarify",
                label="Clarification Needed",
                text=self._prefix_planner_warnings(decision, clarification.text),
                metadata={
                    "engine_path": "prompt_dispatch",
                    "result_type": "missing_capabilities",
                    "route_decision": decision,
                    "missing_capabilities": sorted(missing),
                    "handler_id": handler.handler_id,
                    **clarification.to_metadata(),
                },
            )
            if activity:
                activity(
                    ActivityEvent(
                        "clarification",
                        "Missing execution capabilities",
                        ", ".join(sorted(missing)),
                        status="warn",
                        metadata={"handler_id": handler.handler_id},
                    )
                )
            self._record_metric(decision, result, started)
            return result

        emit(ProgressEvent("dispatch", self._human_dispatch_message(decision)))
        result = handler.execute(decision, context, emit, activity)
        metadata = dict(result.metadata or {})
        metadata.setdefault("route_decision", decision)
        metadata["routing_inspector"] = decision["routing_inspector"]
        if kind == "edit_then_verify":
            # A source preview has no applied revision or independent runtime
            # evidence. Keep the dependent steps visible and unfulfilled.
            metadata["pending_host_verification"] = [
                row for row in intent["stages"] if row["action"] == "verify_in_host"]
            metadata["execution_verified"] = False
            result.text = (result.text or "") + "\n\nHost verification is pending. The source change must be applied and checked in the host."
        report = metadata.get("execution_report") or (metadata.get("supervised_result") or {}).get("execution_report") or {}
        if report:
            metadata.setdefault("execution_report", report)
        metadata.setdefault("route_diagnostics", decision.get("route_diagnostics") or {})
        metadata.setdefault("handler_id", handler.handler_id)
        metadata.setdefault("goal_graph", decision.get("goal_graph") or decision.get("task_graph") or {})
        metadata.setdefault("current_goal", decision.get("current_goal") or {})
        metadata.setdefault("current_goal_id", decision.get("current_goal_id") or "")
        metadata.setdefault("ready_goals", decision.get("ready_goals") or [])
        try:
            from tech_connector.services.operation_memory_service import update_operation_memory

            metadata["operation_memory"] = update_operation_memory(
                (context.extras or {}).get("operation_memory") or (context.extras or {}).get("active_operation_memory"),
                route_decision=decision,
                execution_request=metadata.get("dcc_request") or {},
                binding=(context.extras or {}).get("clarification_binding") or {},
                result={**(metadata.get("dispatch_result") or {"result_type": metadata.get("result_type")}),
                        **({"execution_report":report} if report else {})},
            )
        except Exception:
            pass
        result = EngineResult(
            action=result.action,
            label=result.label,
            text=self._prefix_planner_warnings(decision, result.text),
            prompt=result.prompt,
            metadata=metadata,
        )
        self._record_metric(decision, result, started)
        return result

    def _human_dispatch_message(self, decision: dict) -> str:
        """Return user-facing work feedback without exposing handler plumbing."""
        current = dict(decision.get("current_goal") or {})
        objective = str(current.get("objective") or current.get("title") or "").strip()
        if objective:
            return objective.rstrip(".") + "."
        route = str(decision.get("route") or "").lower()
        return {
            "project_search": "I'm checking the project for the strongest evidence.",
            "target_discovery": "I'm resolving the exact code target before making changes.",
            "dcc_query": "I'm checking the current host state.",
            "dcc_execute": "I'm validating the operation before running it.",
            "llm.chat": "I'm preparing the answer from the available context.",
            "pipeline_graph": "I'm validating the workflow and its dependencies.",
            "action_graph": "I'm validating the requested action sequence.",
            "chat": "I'm preparing the answer from the available context.",
        }.get(route, "I'm continuing with the next required step.")

    def _build_plan_mismatch_clarification(self, decision: dict, route: str, plan_verification: dict) -> str:
        missing = plan_verification.get("missing") or plan_verification.get("missing_requirements") or []
        distorted = plan_verification.get("distorted") or plan_verification.get("wrong") or plan_verification.get("distortions") or []
        unsupported = plan_verification.get("unsupported_claims") or plan_verification.get("unsupported_features") or []
        if not (missing or distorted or unsupported):
            return (
                "I cannot proceed because the planner contract is marked as not matching the original request.\n"
                "The plan verification payload does not include explicit gap details yet."
            )
        lines = [
            "Plan contract mismatch detected before execution.",
            f"Route: `{route}`",
            "Blocking issues:",
        ]
        for entry in list(missing)[:6]:
            row = dict(entry or {})
            fragment = str(row.get("request_fragment") or row.get("text") or "").strip()
            reason = str(row.get("reason") or "").strip()
            if not fragment:
                fragment = str(entry)
            lines.append(f"- Missing: {fragment}" + (f" ({reason})" if reason else ""))
        for entry in list(distorted)[:6]:
            row = dict(entry or {})
            fragment = str(row.get("plan_claim") or row.get("claim") or "").strip()
            reason = str(row.get("reason") or "").strip()
            if fragment or reason:
                lines.append(f"- Distortion: {fragment or 'requested behavior'} ({reason})")
        for entry in list(unsupported)[:6]:
            if isinstance(entry, dict):
                fragment = str(
                    entry.get("plan_claim")
                    or entry.get("claim")
                    or entry.get("request_fragment")
                    or ""
                ).strip()
            else:
                fragment = str(entry)
            lines.append(f"- Unsupported: {fragment}")
        lines.append("Please clarify the intended scope before I draft route handlers.")
        return "\n".join(lines)

    def _missing_capabilities(self, requires: set[str], decision: dict, context: RequestContext) -> set[str]:
        canonical = dict(decision.get("execution_context") or {})
        planned = dict(canonical.get("planning_result") or {})
        calls = list(planned.get("function_calls") or [])
        if (
            decision.get("execution_route") == "engine.action_graph"
            and planned.get("scope") == "host"
            and (planned.get("dcc_context_snapshots") or (
                not planned.get("mutation_requested")
                and all(call.get("action_type") == "query_dcc" for call in calls)))
            and calls
            and all(call.get("action_type") in {"execute_dcc", "query_dcc"} for call in calls)
        ):
            # A session-bound scene graph needs its native target checks, not
            # a source repository or Python symbol index. Mixed graphs keep
            # those project prerequisites.
            requires = set(requires) - {CAP_ACTIVE_PROJECT, CAP_PROJECT_INDEX, CAP_PYTHON_SYMBOLS}
        if decision.get("route") == "pipeline_graph":
            # Registered operation contracts can compose a graph even while
            # the separate project text index is still warming up.
            requires = set(requires) - {CAP_PROJECT_INDEX}
        missing: set[str] = set()
        if CAP_ACTIVE_PROJECT in requires and not context.project_roots:
            missing.add(CAP_ACTIVE_PROJECT)
        if CAP_PROJECT_INDEX in requires and "missing" in (context.index_state or "").lower():
            missing.add(CAP_PROJECT_INDEX)
        if (
            CAP_DCC_CONNECTION in requires
            and decision.get("requires_confirmation")
            and not _is_approved(decision)
        ):
            return missing
        if (
            CAP_DCC_CONNECTION in requires
            and decision.get("requires_dcc_connection")
            and self._availability_says_disconnected(decision, context)
        ):
            missing.add(CAP_DCC_CONNECTION)
        if (
            CAP_DCC_CONNECTION in requires
            and decision.get("requires_dcc_connection")
            and not (context.extras or {}).get("window")
            and not self._has_direct_dcc_connection(decision)
        ):
            missing.add(CAP_DCC_CONNECTION)
        return missing

    def _availability_says_disconnected(self, decision: dict, context: RequestContext) -> bool:
        availability = dict(
            decision.get("capability_availability")
            or (context.extras or {}).get("capability_availability")
            or {}
        )
        hosts = dict(availability.get("hosts") or {})
        host = str(decision.get("execution_environment") or "").strip().lower()
        if host in {"", "dcc_host"}:
            host = str(decision.get("host") or "").strip().lower()
        if not host or host not in hosts:
            return False
        row = dict(hosts.get(host) or {})
        return row.get("light") == "red" and not bool(row.get("connected"))

    def _prefix_planner_warnings(self, decision: dict, text: str) -> str:
        warnings = [
            str(item).strip()
            for item in (decision.get("planner_warnings") or [])
            if str(item).strip()
        ]
        if not warnings:
            return text
        prefix = "\n".join(f"Warning: {item}" for item in warnings[:3])
        if text and text.startswith(prefix):
            return text
        return prefix + ("\n\n" + text if text else "")

    def _has_direct_dcc_connection(self, decision: dict) -> bool:
        host = str(decision.get("execution_environment") or "").strip().lower()
        if host in {"", "dcc_host"}:
            host = str(decision.get("host") or "").strip().lower()
        try:
            from tech_connector.game_engine.integration.dcc_execution_service import _maya_direct_bridge_sessions, _unreal_direct_bridge_available
        except Exception:
            return False
        if host == "maya":
            return bool(_maya_direct_bridge_sessions())
        if host == "unreal":
            return bool(_unreal_direct_bridge_available())
        return False

    def _missing_capability_text(self, decision: dict, missing: set[str]) -> str:
        lines = [
            "I know which route this prompt belongs to, but I need one more piece before executing it.",
            "",
            f"Route: `{decision.get('route')}`",
            f"Mode: `{decision.get('operation_mode')}`",
            "Missing: " + ", ".join(f"`{item}`" for item in sorted(missing)),
        ]
        if decision.get("missing_info"):
            lines.append("Missing slots: " + ", ".join(f"`{item}`" for item in decision.get("missing_info") or []))
        return "\n".join(lines)

    def _record_metric(self, decision: dict, result: EngineResult, started: float) -> None:
        try:
            from tech_connector.services.diagnostic_service import log_ui_event
            metadata = result.metadata or {}
            report = metadata.get("execution_report") or (metadata.get("supervised_result") or {}).get("execution_report") or {}
            from tech_connector.services.execution_diagnostics import capture_event
            capture_event("dispatch", execution_id=report.get("execution_id"), route=decision.get("execution_route"),
                          result_type=metadata.get("result_type"), intent=decision.get("intent_category"),
                          elapsed_ms=round((time.perf_counter() - started) * 1000, 2))
            log_ui_event("prompt_dispatch", submission=decision.get("_submission_id"),
                         execution_id=report.get("execution_id"), route=decision.get("execution_route"),
                         host=decision.get("host"), intent=decision.get("intent_category"),
                         result_type=metadata.get("result_type"),
                         outcome=(report.get("outcome") or {}).get("state"),
                         elapsed_ms=round((time.perf_counter()-started)*1000, 2))
            from tech_connector.services.route_diagnostics_service import record_route_metric

            clarification = metadata.get("clarification") or {}
            record_route_metric(
                {
                    "route": decision.get("route"),
                    "execution_route": decision.get("execution_route"),
                    "handler_id": metadata.get("handler_id"),
                    "selected_adapter": metadata.get("selected_adapter"),
                    "confidence": decision.get("confidence"),
                    "operation_mode": decision.get("operation_mode"),
                    "risk_level": decision.get("risk_level"),
                    "goal_type": decision.get("goal_type"),
                    "primary_goal": decision.get("primary_goal"),
                    "current_goal_id": decision.get("current_goal_id"),
                    "goal_count": len(
                        (
                            decision.get("goal_graph")
                            or decision.get("task_graph")
                            or {}
                        ).get("goals")
                        or []
                    ),
                    "ready_goal_count": len(decision.get("ready_goals") or []),
                    "result_type": result.result_type,
                    "action": result.action,
                    "capability_failure": result.result_type in {"capability_failure", "missing_capabilities"},
                    "missing_argument_resolution": bool(metadata.get("missing_slots")),
                    "confirmation_requested": result.result_type == "dcc_confirmation_required",
                    "clarification_type": metadata.get("clarification_type"),
                    "clarification_rendering": metadata.get("clarification_rendering"),
                    "clarification_model_tier": metadata.get("clarification_model_tier"),
                    "clarification_slot_count": len(clarification.get("unresolved_slot_names") or []),
                    "deterministic_clarification": metadata.get("clarification_rendering") == "deterministic",
                    "enterprise_clarification": metadata.get("clarification_model_tier") == "enterprise",
                    "automatic_slot_resolution": sum(
                        1 for slot in clarification.get("slots") or [] if slot.get("state") == "resolved"
                    ),
                    "clarification_avoidance": bool(metadata.get("operation_memory") and not metadata.get("pending_clarification")),
                    "resume_success": bool(metadata.get("operation_memory") and result.action in {"answer", "action_plan"}),
                    "recovery_option_count": len(metadata.get("recovery_options") or []),
                    "follow_up_suggestion_count": len((metadata.get("result_card") or {}).get("follow_up_suggestions") or []),
                    "preview": str(decision.get("operation_mode") or "") == "preview",
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                    "used_llm": bool(result.action == "send_raw" or decision.get("model_capability") not in {"none", "none_deterministic"}),
                }
            )
        except Exception:
            pass


# --- Prompt Staging Support (merged from prompt_staging_service.py) ---

@dataclass
class PromptDraft:
    user_text: str = ""
    context_items: list[ContextItem] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def token_estimate(self) -> int:
        return max(1, len(self.user_text) // 4) + sum(item.estimate_tokens() for item in self.context_items)

    def context_badge(self) -> str:
        if not self.context_items:
            return "Staged context: none"
        by_kind: dict[str, int] = {}
        for item in self.context_items:
            by_kind[item.kind] = by_kind.get(item.kind, 0) + 1
        parts = [f"{kind}×{count}" for kind, count in sorted(by_kind.items())]
        return f"Staged context: {', '.join(parts)} | ~{self.token_estimate:,} tokens"

    def render_for_composer(self) -> str:
        """Return reviewable text inserted into the prompt composer."""
        lines = []
        if self.user_text.strip():
            lines.append(self.user_text.strip())
            lines.append("")
        if self.context_items:
            lines.append("----- STAGED CONTEXT: review before sending -----")
            for index, item in enumerate(self.context_items, start=1):
                lines.append(f"\n[{index}] {item.title}")
                lines.append(item.to_prompt_text())
            lines.append("----- END STAGED CONTEXT -----")
        return "\n".join(lines).strip()

    def render_for_model(self) -> str:
        """Return the final prompt after user presses Send."""
        return self.render_for_composer()

    def to_json(self) -> str:
        return json.dumps({
            "user_text": self.user_text,
            "created_at": self.created_at,
            "metadata": self.metadata,
            "token_estimate": self.token_estimate,
            "context_items": [
                {
                    "source": item.source,
                    "title": item.title,
                    "body": item.body,
                    "kind": item.kind,
                    "priority": item.priority,
                    "metadata": item.metadata,
                }
                for item in self.context_items
            ],
        }, indent=2, default=str)


class PromptStagingService:
    def __init__(self, registry: ContextProviderRegistry | None = None):
        self.registry = registry or ContextProviderRegistry()

    def build_draft(
        self,
        user_text: str,
        *,
        project_root: str | None = None,
        include_unreal: bool = True,
        include_code: bool = True,
        include_cpp_wrappers: bool = True,
        max_items: int = 8,
    ) -> PromptDraft:
        items = self.registry.collect(user_text, project_root=project_root)
        if not include_unreal:
            items = [item for item in items if not item.source.startswith("unreal")]
        if not include_code:
            items = [item for item in items if item.source != "code_index"]
        if not include_cpp_wrappers:
            items = [item for item in items if item.source != "cpp_wrapper"]

        return PromptDraft(
            user_text=user_text,
            context_items=items[:max_items],
        )

