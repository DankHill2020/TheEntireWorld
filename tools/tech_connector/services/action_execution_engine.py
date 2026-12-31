"""Canonical ActionExecutionEngine for Tech Connector action graphs."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
import copy
import math
import json
import re
import sqlite3
import time
import traceback
import uuid
from typing import Any, Callable

from .execution_results import (
    OutputReferenceResolutionError,
    _as_list,
    _collect_error_text,
    _contains_failure_text,
    _infer_action_success,
    _result_path,
    _result_path_state,
    _text_from,
    _truthy_result,
    _validation_passed,
    resolve_output_references,
)
from .action_dispatch import (
    _dispatch_editor_operation,
    _dispatch_native_transaction,
    _dispatch_external_mcp,
    _dispatch_pipeline_operation,
)
from .task_graph import same_value as _outcome_equal
from .execution_diagnostics import trace_execution

from reasoning_runtime.action.action_contract_service import (
    canonical_action_type,
    validate_planner_executor_contract,
)
from reasoning_runtime.action.action_graph_service import (
    MUTABILITY_DCC,
    MUTABILITY_READ_ONLY,
    normalize_action,
    normalize_action_graph,
    validate_action_graph,
)
from tech_connector.models.constants import temp_output_path
from tech_connector.services.observation_report import controller_outcomes, field_discrepancies, observed_fields


def _utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


@dataclass
class ActionEvent:
    event_type: str
    execution_id: str
    plan_id: str
    action_id: str = ""
    action_type: str = ""
    status: str = ""
    summary: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CancellationToken:
    cancelled: bool = False
    reason: str = ""

    def cancel(self, reason: str = "Cancelled") -> None:
        self.cancelled = True
        self.reason = reason


@dataclass
class ExecutionContext:
    project_root: str = ""
    project_roots: list[str] = field(default_factory=list)
    active_file: str = ""
    current_dcc_host: str = ""
    app_service: Any = None
    window: Any = None
    workflow: Any = None
    services: dict[str, Any] = field(default_factory=dict)
    approved: bool = False
    dry_run: bool = False
    policy: dict[str, Any] = field(default_factory=dict)
    cancellation_token: CancellationToken = field(default_factory=CancellationToken)
    event_sink: Callable[[ActionEvent], None] | None = None

    def roots(self) -> list[str]:
        roots = list(self.project_roots or [])
        if not roots and self.app_service is not None and hasattr(self.app_service, "all_roots"):
            try:
                roots = list(self.app_service.all_roots())
            except Exception:
                roots = []
        if self.project_root and self.project_root not in roots:
            roots.insert(0, self.project_root)
        return roots

    def service(self, name: str, default: Any = None) -> Any:
        return self.services.get(name, default)


@dataclass
class ActionHandler:
    action_type: str
    owning_service: str
    mutability: str = MUTABILITY_READ_ONLY
    approval_policy: str = "auto"
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    validate_fn: Callable[[dict[str, Any], ExecutionContext], dict[str, Any]] | None = None
    execute_fn: Callable[[dict[str, Any], ExecutionContext], dict[str, Any]] | None = None
    repair_fn: Callable[[dict[str, Any], SupervisedActionResult, ExecutionContext], dict[str, Any] | None] | None = None
    compensate_fn: Callable[[dict[str, Any], ExecutionContext], dict[str, Any]] | None = None

    def validate(self, action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        if self.validate_fn:
            return self.validate_fn(action, context)
        return {"valid": True, "errors": [], "warnings": []}

    def execute(self, action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        if not self.execute_fn:
            return {"ok": False, "error": "Handler has no execution function."}
        return self.execute_fn(action, context)

    def repair(self, action: dict[str, Any], result: SupervisedActionResult, context: ExecutionContext) -> dict[str, Any] | None:
        if self.repair_fn:
            return self.repair_fn(action, result, context)
        repair_service = context.service("execution_repair")
        if repair_service and hasattr(repair_service, "repair_action"):
            return repair_service.repair_action(action, result.to_dict(), context)
        return _default_repair_action(action, result, context)


class ActionHandlerRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, ActionHandler] = {}

    def register(self, handler: ActionHandler) -> None:
        if handler.action_type in self._handlers:
            raise ValueError(f"Duplicate action handler registered: {handler.action_type}")
        self._handlers[handler.action_type] = handler

    def get(self, action_type: str) -> ActionHandler | None:
        return self._handlers.get(canonical_action_type(action_type))

    def require(self, action_type: str) -> ActionHandler:
        handler = self.get(action_type)
        if not handler:
            raise KeyError(f"Unsupported action type: {action_type}")
        return handler

    def ownership_map(self) -> list[dict[str, Any]]:
        rows = []
        for action_type in sorted(self._handlers):
            handler = self._handlers[action_type]
            rows.append(
                {
                    "action_type": action_type,
                    "owning_service": handler.owning_service,
                    "mutability": handler.mutability,
                    "approval_policy": handler.approval_policy,
                    "input_schema": handler.input_schema,
                    "output_schema": handler.output_schema,
                    "implemented": callable(handler.execute_fn),
                }
            )
        return rows

    def contract_report(self) -> dict[str, Any]:
        return validate_planner_executor_contract(self._handlers.keys()).to_dict()


FAILURE_EXECUTION = "execution_failure"
FAILURE_VALIDATION = "validation_failure"
FAILURE_OUTCOME = "outcome_failure"
FAILURE_ENVIRONMENT = "environment_failure"
FAILURE_DEPENDENCY = "dependency_failure"
FAILURE_PERMISSION = "permission_failure"
FAILURE_CONFIRMATION = "user_confirmation_required"
FAILURE_NON_RETRYABLE = "non_retryable_failure"

ACTION_STATUS_PENDING = "pending"
ACTION_STATUS_EXECUTING = "executing"
ACTION_STATUS_OBSERVING = "observing"
ACTION_STATUS_DIAGNOSING = "diagnosing"
ACTION_STATUS_REPAIRING = "repairing"
ACTION_STATUS_RETRYING = "retrying"
ACTION_STATUS_VALIDATING = "validating"
ACTION_STATUS_SUCCEEDED = "succeeded"
ACTION_STATUS_BLOCKED = "blocked"
ACTION_STATUS_FAILED = "failed"
ACTION_STATUS_AWAITING_CONFIRMATION = "awaiting_confirmation"
ACTION_STATUS_ROLLED_BACK = "rolled_back"


@dataclass
class SupervisedActionResult:
    action_id: str
    action_type: str
    tool: str = ""
    success: bool = False
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    warnings: list[str] = field(default_factory=list)
    exception_type: str = ""
    exception_message: str = ""
    traceback: str = ""
    changed_files: list[str] = field(default_factory=list)
    changed_assets: list[str] = field(default_factory=list)
    changed_nodes: list[str] = field(default_factory=list)
    validation_results: list[dict[str, Any]] = field(default_factory=list)
    expected_outcomes: list[Any] = field(default_factory=list)
    observed_outcomes: list[Any] = field(default_factory=list)
    retryable: bool = False
    failure_category: str = ""
    retry_count: int = 0
    repair_attempt_count: int = 0
    model_tier: str = ""
    model_attempt_count: int = 0
    escalation_history: list[dict[str, Any]] = field(default_factory=list)
    repair_plan: dict[str, Any] = field(default_factory=dict)
    rollback_information: dict[str, Any] = field(default_factory=dict)
    supporting_evidence: list[dict[str, Any]] = field(default_factory=list)
    unresolved_blocker: str = ""
    execution_status: str = ACTION_STATUS_PENDING
    diagnosis: str = ""
    raw_result: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["ok"] = bool(self.success)
        data["status"] = self.execution_status
        if self.unresolved_blocker:
            data["error"] = self.unresolved_blocker
        elif self.exception_message:
            data["error"] = self.exception_message
        return data


def _host_from_action(action: dict[str, Any]) -> str:
    args = action.get("args") or action.get("input") or {}
    value = str(args.get("host") or args.get("execution_environment") or action.get("execution_environment") or "").lower()
    if value:
        return value
    action_type = str(action.get("type") or action.get("action_type") or "").lower()
    if "unreal" in action_type:
        return "unreal"
    if "maya" in action_type:
        return "maya"
    return ""


def _default_repair_plan(action: dict[str, Any], result: SupervisedActionResult, context: ExecutionContext) -> dict[str, Any]:
    text = " ".join(
        [
            result.stderr,
            result.exception_type,
            result.exception_message,
            result.traceback,
            result.diagnosis,
            result.unresolved_blocker,
        ]
    ).lower()
    host = _host_from_action(action) or str(result.tool or "").lower()
    action_type = str(action.get("type") or "")
    steps: list[str] = []
    can_auto_retry = False
    needs_model = False
    repair_kind = "inspect_failure_evidence"

    if result.raw_result.get("requires_reconciliation"):
        repair_kind = "inspect_before_resuming"
        steps = [
            "Keep the original receipt and failed checks.",
            "Inspect the target in the same session before attempting another edit.",
            "Resume only the missing changes after confirming which effects already occurred.",
        ]
    elif result.failure_category == FAILURE_CONFIRMATION:
        repair_kind = "request_confirmation"
        steps = [
            "Preserve the current action and evidence.",
            "Ask the user to approve the specific destructive or mutating step.",
            "Retry only after confirmation with the same action id and validation criteria.",
        ]
    elif result.failure_category == FAILURE_PERMISSION:
        repair_kind = "resolve_permission_boundary"
        steps = [
            "Identify the exact denied file, host operation, credential scope, or protected resource.",
            "Preserve the failed action without widening permissions automatically.",
            "Request only the minimum required access or report the exact administrator/user action needed.",
            "Retry only after the permission boundary is explicitly resolved.",
        ]
    elif result.failure_category == FAILURE_NON_RETRYABLE:
        repair_kind = "report_non_retryable_gap"
        steps = [
            "Preserve the exact capability-gap or unsupported-operation evidence.",
            "Report the missing callable, slot, adapter, or contract without retrying the same action.",
            "Require a new grounded implementation or capability plan before execution resumes.",
        ]
    elif result.failure_category == FAILURE_ENVIRONMENT or "no " in text and "bridge" in text:
        repair_kind = "restore_host_connection"
        app = host.replace("_", " ").title() or "the target application"
        steps = [
            f"Confirm {app} is open and the Tech Connector bridge/plugin is running.",
            "Refresh bridge/session discovery and remove stale port files if the discovered port is closed.",
            "Retry the same operation only after a health/session query succeeds.",
        ]
    elif result.failure_category == FAILURE_DEPENDENCY or "modulenotfound" in text or "importerror" in text:
        repair_kind = "resolve_dependency_or_import"
        steps = [
            "Read the traceback and identify the missing module, package, or import path.",
            "Search the project for the intended existing module or symbol before proposing a new dependency.",
            "Patch the import/path or report the exact dependency install/setup blocker.",
            "Rerun compile/import validation before retrying the original action.",
        ]
        needs_model = True
    elif result.failure_category == FAILURE_OUTCOME:
        repair_kind = "repair_missing_outcome"
        steps = [
            "Compare each expected outcome against the observed state recorded in the result.",
            "Query the exact target state again using deterministic project or host APIs.",
            "Apply the smallest change that makes the missing outcome observable.",
            "Retry only the failed action and affected dependents, then rerun outcome validation.",
        ]
        needs_model = True
    elif "syntaxerror" in text or "indentationerror" in text:
        repair_kind = "repair_code_syntax"
        steps = [
            "Open the traceback file and line.",
            "Patch the smallest syntax/indentation issue without refactoring unrelated code.",
            "Run py_compile for the touched file.",
            "Retry the original action after compile passes.",
        ]
        can_auto_retry = action_type in {"execute_python", "apply_code_patch", "update_file", "create_file", "validate"}
    elif "nameerror" in text or "attributeerror" in text or "typeerror" in text:
        repair_kind = "repair_code_or_api_usage"
        steps = [
            "Inspect the traceback frame, callable signature, and nearby existing call sites.",
            "Resolve the correct symbol, attribute, argument name, or API variant from local source or host reflection.",
            "Patch only the failing call or generated snippet.",
            "Retry the action and run the declared validation/outcome checks.",
        ]
        needs_model = True
    elif "traceback" in text or result.failure_category == FAILURE_EXECUTION:
        repair_kind = "repair_host_or_code_exception"
        host_label = host.replace("_", " ").title()
        if host_label:
            steps.append(f"Inspect the {host_label} traceback and separate host-state errors from generated-code errors.")
        else:
            steps.append("Inspect the traceback and classify the failing frame.")
        steps.extend(
            [
                "Gather the missing context named by the error, such as selected nodes, asset names, duplicate short names, or API signatures.",
                "Apply the smallest grounded correction.",
                "Retry the same action once and rerun validation.",
            ]
        )
        needs_model = True
    elif result.failure_category == FAILURE_VALIDATION:
        repair_kind = "repair_validation_failure"
        steps = [
            "Read the failed validation check and its observed value.",
            "Inspect the changed artifact or host state that produced the failed check.",
            "Patch the smallest cause and rerun the validation command.",
        ]
        needs_model = True
    else:
        steps = [
            "Preserve the raw result and diagnostics.",
            "Gather more context from the target file, action arguments, and host/application state.",
            "Choose a targeted repair before retrying.",
        ]
        needs_model = True

    if host in {"maya", "blender", "houdini", "motionbuilder", "substance_painter", "unity", "photoshop"}:
        steps.append("For host actions, verify the result through a follow-up state query rather than trusting command execution.")
    if host == "maya":
        steps.append("For Maya, inspect Script Editor stderr/traceback and query exact node, attribute, connection, parenting, or selection state.")
    if host == "unreal":
        steps.append("For Unreal, inspect python_runner/compile/log errors and rescan exact graph, asset, variable, node, pin, or saved state.")

    return {
        "kind": repair_kind,
        "failure_category": result.failure_category,
        "can_auto_retry": bool(can_auto_retry and result.retryable),
        "requires_model_escalation": bool(needs_model),
        "model_tier": result.model_tier,
        "steps": steps,
        "evidence": {
            "stderr": result.stderr[:2000],
            "exception": result.exception_message,
            "failed_validations": [
                item for item in result.validation_results
                if not _validation_passed(item)
            ],
        },
    }


def context_bound_sources(context, action, evidence):
    sources = (context.service("_inspection_sources", {}) or {}).get(action["id"], [])
    receipts = evidence["results"]
    return (evidence["source_actions"] == [source["id"] for source in sources]
            and len(receipts) == len(sources)
            and all(isinstance(receipt, dict) and _infer_action_success(receipt) for receipt in receipts))


def _default_repair_action(action: dict[str, Any], result: SupervisedActionResult, context: ExecutionContext) -> dict[str, Any] | None:
    sources = (context.service("_inspection_sources", {}) or {}).get(action.get("id")) or []
    if sources and result.failure_category == FAILURE_OUTCOME:
        if not context.approved or context.dry_run or context.cancellation_token.cancelled:
            return {"ok":False,"error":"Reapplying the original build requires its active approval."}
        from .observation_report import _matches_read, measured_difference
        ports = context.policy.get("dcc_session_ports") or {}
        if (len(sources) != 1
                or not _matches_read(action, result.to_dict(), result.raw_result, ports,
                                     differences=True, require_target=True)):
            return {"ok": False, "error": "A completed inspection of one approved target is required before reapplying."}
        scope = context.policy.get("_development_recovery_scope") or {}
        for check in (ActionExecutionEngine._session_preflight(scope,context),ActionExecutionEngine._jira_preflight(scope,context)):
            if not check.get("ok"):
                return {"ok":False,"error":check.get("error") or "The original development scope changed."}
        receipts=[]
        for source in sources:
            if context.cancellation_token.cancelled:
                return {"ok":False,"error":"Development recovery was cancelled."}
            executed = (context.service("_executed_inspection_sources", {}) or {}).get(source["id"])
            if not executed or not context.service("_reapply_inspected"):
                return {"ok":False, "error":"No completed builder is bound to this inspection."}
            original_args, executed_args = _action_args(source), _action_args(executed)
            from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
            registered = registered_dcc_operation(str(original_args.get("host") or ""),str(original_args.get("operation") or ""))
            contract = getattr(registered,"inspection",{}) if registered else {}
            values = {**dict(getattr(registered,"optional",{}) or {}), **dict(executed_args.get("params") or {})}
            expected_target = {key:values.get(parameter) for key,parameter in contract.get("params",{}).items()}
            if (executed_args.get("host") != original_args.get("host") or
                executed_args.get("operation") != original_args.get("operation") or
                _action_args(action).get("params") != expected_target):
                return {"ok":False,"error":"The resolved inspection target differs from the approved executed builder."}
            if not getattr(registered, "idempotent", False):
                return {"ok":False, "error":"The active operation contract no longer permits reapplication."}
            # A missing field, host diagnostic or extra user assertion is not
            # a measured discrepancy in the approved builder's own contract.
            from .execution_progress import _contains_checks
            from .prompt.dcc_call_preparation import registered_outcome_checks
            rules = registered_outcome_checks(contract, values)
            failed = [r for r in result.validation_results if not _validation_passed(r)]
            if not failed or any(
                    r.get("validation_origin") != "controller" or r.get("type") != "outcome"
                    or not isinstance(r.get("expected"), dict)
                    or not _contains_checks({"expected_outcomes": rules}, [r["expected"]])
                    or not measured_difference(r["expected"], r.get("observed"))
                    for r in failed):
                return {"ok": False, "error": "No reliable discrepancy in the approved builder checks."}
            attempt = context.service("_reapply_inspected")(executed)
            receipts.append(attempt.raw_result)
            if not attempt.success:
                return {"ok":False, "error":"The original builder could not restore its result.",
                        "requires_reconciliation":True, "evidence":receipts}
        return {"ok":True,"summary":"Reapplied the approved idempotent builder; checking the same acceptance criteria again.",
                "evidence":{"source_actions":[source["id"] for source in sources],"results":receipts}}
    if action.get("type") == "execute_dcc" and _action_args(action).get("operation") == "native_api.transaction":
        from tech_connector.services.dcc_execution_repair_service import DccExecutionRepairService

        settings = dict(getattr(context.app_service, "settings", {}) or context.policy.get("settings") or {})
        if settings.get("dcc_automatic_parameter_repair", True):
            return DccExecutionRepairService(settings=settings).repair_action(action, result.to_dict(), context)
    plan = _default_repair_plan(action, result, context)
    return {
        "ok": False,
        "summary": "A repair plan was produced, but automatic retry is not safe until a grounded patch or host-state repair is available.",
        "repair_plan": plan,
    }


def _matches_registered_inspection(query, source, *, evidence_only=False):
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation

    qargs, sargs = _action_args(query), _action_args(source)
    if query.get("type") != "query_dcc" or source.get("type") != "execute_dcc":
        return False
    if not isinstance(qargs, dict) or not isinstance(sargs, dict) or qargs.get("host") != sargs.get("host"):
        return False
    writer = registered_dcc_operation(sargs.get("host"), sargs.get("operation"))
    contract = getattr(writer, "inspection", {}) or {}
    if not contract or qargs.get("operation") != contract.get("operation"):
        return False
    reader = registered_dcc_operation(qargs.get("host"), qargs.get("operation"))
    if not reader or reader.mutates_project or not isinstance(sargs.get("params", {}), dict):
        return False
    values = {**writer.optional, **sargs.get("params", {})}
    if not evidence_only and (contract.get("result_params") or contract.get("literal_params")):
        # An uncertain write cannot supply an identity for its own retry.
        return False
    from .execution_contracts import inspection_inputs
    expected = inspection_inputs(contract, values)
    if expected is None:
        return False
    for name, path in (contract.get("result_params") or {}).items():
        expected[name] = {"from_action": source["id"], "result_path": path}
    return (qargs.get("session_port") == sargs.get("session_port")
            and _outcome_equal(qargs.get("params", {}), expected))


def _inspection_sources_for_graph(graph: dict[str, Any]) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation

    actions = {row["id"]:row for row in graph.get("actions") or []}
    sources, errors = {}, []
    for query in actions.values():
        for source_id in query.get("inspection_source_actions") or []:
            source = actions.get(source_id) or {}
            args = source.get("args") or {}
            registered = registered_dcc_operation(args.get("host"), args.get("operation")) if isinstance(args, dict) else None
            if not getattr(registered, "idempotent", False) or not _matches_registered_inspection(query, source):
                errors.append(f"{query['id']}: inspection recovery does not match an approved idempotent source action")
                continue
            query["depends_on"] = list(dict.fromkeys([*(query.get("depends_on") or []),source_id]))
            sources.setdefault(query["id"],[]).append(source)
    return sources, errors


def _continuation_evidence(execution_id, graph, results, statuses, progress=None):
    """Carry execution evidence into a saved part without copying script or geometry payloads."""
    if not statuses:
        return {}
    summary = {"execution_id": execution_id, "requires_reconciliation": False, "details": {},
               "completed_actions": [], "failed_actions": [], "skipped_actions": [], "inspection_actions": []}
    for key, state in statuses.items():
        status = state.get("status")
        group = ("completed_actions" if status == "completed" else
                 "inspection_actions" if status == "inspected_after_uncertain_write" else
                 "skipped_actions" if status in {"skipped", "cancelled"} else "failed_actions")
        summary[group].append(key)
        if (results.get(key, {}).get("raw_result") or {}).get("requires_reconciliation"):
            summary["requires_reconciliation"] = True

    def targets(data):
        if not isinstance(data, dict):
            return {}
        return {key: value for key, value in data.items() if isinstance(key, str) and
                (key in {"name", "label", "path", "asset_id", "scene", "folder", "actor", "query", "mesh",
                         "actors", "actor_specs", "objects", "target", "source"}
                 or key.endswith(("_name", "_path", "_query", "_asset_id")))}

    # Keep failures first and omit whole fields instead of cutting identifiers.
    # The execution ID links back to the returned report and get_execution_report.
    budget = 3600 - len(json.dumps(summary))
    if budget < 0:
        return {"execution_id": execution_id, "requires_reconciliation": summary["requires_reconciliation"],
                "evidence_bounded": True, "omitted": "Action list exceeds the context limit. Inspect the full execution report."}
    actions = {action["id"]: action for action in graph.get("actions") or []}
    for key in summary["failed_actions"] + summary["inspection_actions"] + summary["completed_actions"]:
        action = actions[key]
        if action.get("type") not in {"execute_dcc", "query_dcc", "mcp_call_tool"}:
            continue
        args = _action_args(action)
        result = results.get(key, {})
        raw = result.get("raw_result") or {}
        body = raw.get("failure_payload") or raw.get("result")
        body = body if isinstance(body, dict) else {}
        recovery = raw.get("recovery") or body.get("recovery")
        fields = {
            "host": args.get("host") or args.get("server"), "operation": args.get("operation") or args.get("tool"),
            "session_port": raw.get("session_port") or (graph.get("dcc_session_ports") or {}).get(args.get("host")),
            "requires_reconciliation": raw.get("requires_reconciliation"),
            "error": raw.get("error") or result.get("error"), "failed_step": raw.get("failed_step") or body.get("failed_step"),
            "recovery": {k: recovery.get(k) for k in ("status", "coverage_complete")} if isinstance(recovery, dict) else {},
            "reconciliation": result.get("reconciliation"), "mismatches": body.get("mismatches"),
            "approved_targets": targets(args.get("params")), "reported_targets": targets(body),
            "next_action": ((progress or {}).get("steps", {}).get(key) or {}).get("next_action"),
            "checks": controller_outcomes(result),
        }
        detail = {}
        budget -= len(json.dumps(key)) + 6
        for name, value in fields.items():
            if value in (None, "", {}, []):
                continue
            size = len(json.dumps({name: value}, default=str))
            if size > min(1800, budget):
                summary["evidence_bounded"] = True
                summary["omitted"] = "Large evidence fields omitted. Inspect results in the full execution report before reuse."
                continue
            detail[name] = value
            budget -= size
        if detail:
            summary["details"][key] = detail
    return summary


def _bind_session_ports(graph, context, resolved=None):
    """A later source may confirm an editor identity, never silently replace it."""
    pins = {}
    def pin(host, value):
        if value in (None, ""):
            return
        key = str(host or "").strip().casefold()
        if not key or type(value) not in (int, str) or not str(value).isascii() or not str(value).isdigit() or not 1 <= int(value) <= 65535:
            raise ValueError("Invalid editor session binding.")
        if pins.setdefault(key, int(value)) != int(value):
            raise ValueError(f"Conflicting editor sessions for {key}. Reinspect the intended target.")
    for source in (context.service("dcc_session_ports"), context.policy.get("dcc_session_ports"),
                   graph.get("dcc_session_ports"), resolved):
        if source is not None and not isinstance(source, dict):
            raise ValueError("Editor sessions must be keyed by host.")
        for host, port in (source or {}).items():
            pin(host, port)
    snapshot = graph.get("host_session_snapshot") or {}
    if snapshot.get("host"):
        pin(snapshot["host"], snapshot.get("port"))
    for action in graph.get("actions", []):
        if action.get("type") in ("execute_dcc", "query_dcc"):
            args = _action_args(action)
            host = args.get("host") or context.current_dcc_host
            pin(host, args.get("session_port"))
            if args.get("operation") == "native_api.transaction":
                pin(host, (args.get("params") or {}).get("session_port"))
    context.policy["dcc_session_ports"] = pins
    if pins:
        graph["dcc_session_ports"] = pins.copy()


def _execution_scope(context):
    # Keep client services, cancellation and source journals shared. Never leak
    # temporary IDs or an earlier plan's selected port to a concurrent request.
    scoped = copy.copy(context)
    scoped.approved = context.approved is True
    scoped.dry_run = context.dry_run is not False
    scoped.policy = dict(context.policy)
    scoped.services = dict(context.services)
    return scoped


def _conditional_dependency_error(graph: dict[str, Any]) -> str:
    """Unbound single actions cannot inherit authority from a prior result."""
    from .execution_conditions import has_conditions
    if has_conditions(graph):
        return "Unresolved conditional dependency. Review the prerequisite and branch before dispatch."
    return ""

class ActionExecutionEngine:
    def __init__(self, registry: ActionHandlerRegistry | None = None):
        self.registry = registry or default_action_handler_registry()
        self._executions: dict[str, dict[str, Any]] = {}

    def _emit(self, context: ExecutionContext, event: ActionEvent) -> None:
        record = self._executions.setdefault(event.execution_id, {"events": []})
        try:
            record.setdefault("events", []).append(event.to_dict())
            from .execution_diagnostics import capture_event
            capture_event(event.event_type, execution_id=event.execution_id, action_id=event.action_id,
                          status=event.status)
        except Exception as exc:
            record.setdefault("observer_errors", []).append({
                "event": event.event_type, "error": type(exc).__name__})
        if context.event_sink:
            try:
                context.event_sink(copy.deepcopy(event))
            except Exception as exc:
                # Observers do not participate in the execution transaction.
                record.setdefault("observer_errors", []).append({
                    "event": event.event_type, "error": type(exc).__name__})

    def validate_plan(self, plan: dict[str, Any], *, default_host: str = "",
                      condition_review=None, project_root="") -> dict[str, Any]:
        from .execution_conditions import bind_conditions
        try:
            graph = _dcc_plan(plan, default_host)
            graph.pop("_condition_checks", None)
            conditions = bind_conditions(graph, condition_review, project_root)
            if conditions:
                graph["_condition_checks"] = conditions
        except ValueError as exc:
            return {"valid": False, "errors": [str(exc)], "bindings_verified": False,
                    "warnings": [], "graph": normalize_action_graph(plan), "order": [],
                    "binding_failures": [], "output_links": []}
        graph.pop("_approved_readbacks", None)
        graph.pop("_request_checks", None)
        graph.pop("_state_checks", None)
        if graph.get("planner") == "deterministic_prompt_route" and any(
            row.get("source") == "prompt_route_prerequisite_graph" for row in graph["actions"]
        ):
            from .prompt.prompt_route_service import bind_prerequisite_actions

            try:
                graph = normalize_action_graph({**graph, "actions": bind_prerequisite_actions(graph)})
            except ValueError as exc:
                return {"valid": False, "errors": [str(exc)], "bindings_verified": False,
                        "warnings": [], "graph": graph, "order": [], "binding_failures": [], "output_links": []}
        validation = validate_action_graph(graph)
        registered_types = {str(action.get("type") or "") for action in graph.get("actions") or [] if self.registry.get(str(action.get("type") or ""))}
        errors = [
            error
            for error in list(validation.get("errors") or [])
            if not any(error.endswith(f"unknown action type {action_type!r}") for action_type in registered_types)
        ]
        from .execution_acceptance import requirement_findings
        errors.extend(requirement_findings(graph))
        warnings = list(validation.get("warnings") or [])
        binding_failures = []
        editor_calls = {}
        dcc_bindings = {}
        for action in graph.get("actions") or []:
            handler = self.registry.get(action["type"])
            if action["type"] == "execute_unreal_python":
                errors.extend(f"{action['id']}: {finding}" for finding in _reviewed_script_errors(action))
            if handler and handler.input_schema is not None and handler.input_schema != {}:
                from .task_graph import binding_sites
                from .execution_contracts import schema_issue
                if not any(binding_sites({"args": action.get("args")})):
                    issue = schema_issue(handler.input_schema, _action_args(action), "input")
                    if issue:
                        errors.append(f"{action['id']}: {issue}")
            for expected in action.get("expected_outcomes") or []:
                if isinstance(expected, dict):
                    operators = expected.keys() & {"equals", "approx", "contains", "exists", "truthy", "measure"}
                    if len(operators) != 1 or ("contains" in expected and expected["contains"] in (None, "")):
                        errors.append(f"{action['id']}: outcome check needs one explicit comparison.")
                    elif "measure" in expected:
                        from .observation_report import valid_measurement
                        if not valid_measurement(action["type"], expected):
                            errors.append(f"{action['id']}: measurement needs a public numeric or Boolean query field.")
                    elif any(type(expected[key]) is not bool for key in operators & {"exists", "truthy"}):
                        errors.append(f"{action['id']}: existence and truth checks require a Boolean.")
                    elif "exists" in expected and not expected.get("path"):
                        errors.append(f"{action['id']}: an existence check requires a result path.")
                elif not isinstance(expected, str) or not expected.strip():
                    errors.append(f"{action['id']}: outcome check needs an observable expected value.")
            if not handler:
                errors.append(f"{action['id']}: unsupported action type {action['type']!r}")
                continue
            if not callable(handler.execute_fn) and type(handler).execute is ActionHandler.execute:
                errors.append(f"{action['id']}: the registered action has no executor.")
            # The executing registry is authoritative. Planner-provided metadata
            # must never weaken the permission contract for a registered action.
            action["mutability"] = handler.mutability
            action["requires_approval"] = (handler.mutability != MUTABILITY_READ_ONLY
                                           or handler.approval_policy == "explicit" or action.get("requires_approval") is True)
            if action["type"] in {"execute_dcc", "query_dcc"}:
                host, operation, _, params, binding, findings = _bind_dcc_action(action, default_host)
                if getattr(binding, "key", None):
                    dcc_bindings[action["id"]] = binding
                if host == "tech_connector":
                    editor_calls[action["id"]] = (operation, params)
                if findings:
                    unknown = bool(host and operation and binding is None and operation != "native_api.transaction")
                    binding_failures.append({
                        "action_id": action["id"], "host": host, "operation": operation,
                        "category": "unregistered_operation" if unknown else "contract_validation",
                        "next_action": "resolve_dcc_capability" if unknown else "inspect_operation_contract",
                        "findings": findings,
                    })
                errors.extend(f"{action['id']}: {finding}" for finding in findings)
        from .operation_links import creation_conflicts, link_finding, output_links, projected_conflicts
        for predicate in conditions.values():
            reader = next(item for item in graph["actions"] if item["id"] == predicate["source"])
            if reader.get("requires_approval") or reader["mutability"] != MUTABILITY_READ_ONLY:
                errors.append(f"{reader['id']}: conditional observations must be read-only.")
        _, inspection_errors = _inspection_sources_for_graph(graph)
        errors.extend(inspection_errors)
        order = self._dependency_order(graph)
        if order["valid"] and not errors:
            by_key = {a["id"]: a for a in graph["actions"]}
            ordered = [by_key[key] for key in order["order"]]
            errors.extend(creation_conflicts(ordered, dcc_bindings))
            errors.extend(projected_conflicts(ordered, dcc_bindings))
        links = output_links(graph.get("actions", ()), dcc_bindings)
        for link in links:
            if link["state"] == "unsupported":
                finding = link_finding(link)
                errors.append(finding)
                binding_failures.append({**link, "category": "invalid_output_reference",
                                         "next_action": "inspect_operation_contract", "findings": [finding]})
            elif link["state"] == "inspect":
                # Legacy dynamic reads are resolved against the actual response before dispatch.
                warnings.append(link_finding(link))
        if editor_calls:
            from tech_connector.services.engine_editor_operation_service import asset_reference_mismatch
            for identifier, (operation, params) in editor_calls.items():
                for parameter, ref in params.items():
                    if not isinstance(ref, dict) or "from_action" not in ref:
                        continue
                    producer = editor_calls.get(str(ref["from_action"]))
                    if producer and (mismatch := asset_reference_mismatch(
                            producer[0], operation, type_id=producer[1].get("type_id"), parameter=parameter)):
                        errors.append(f"{identifier}: {mismatch}")
                        binding_failures.append({"action_id": identifier, "host": "tech_connector", "operation": operation,
                            "category": "contract_validation", "next_action": "inspect_operation_contract", "findings": [mismatch]})
        if not order["valid"]:
            errors.extend(order["errors"])
        return {
            **validation,
            "valid": not errors,
            "errors": errors,
            "warnings": warnings,
            "order": order.get("order", []),
            "binding_failures": binding_failures,
            "output_links": links,
            "bindings_verified": not errors and all(link["state"] == "declared" for link in links),
            "graph": graph,
        }

    def analyze_approval_requirements(self, plan: dict[str, Any]) -> dict[str, Any]:
        graph = normalize_action_graph(plan)
        actions = graph.get("actions") or []
        mutating = []
        for row in actions:
            handler = self.registry.get(row["type"])
            if handler and (handler.mutability != MUTABILITY_READ_ONLY or handler.approval_policy == "explicit"):
                row["mutability"] = handler.mutability
                row["requires_approval"] = True
            if row.get("requires_approval"):
                mutating.append(row)
        mutation_details = []
        for action in mutating:
            args = dict(action.get("args") or {})
            contract = dict(args.get("operation_contract") or {})
            host = str(args.get("host") or contract.get("host") or "local")
            operation = str(
                args.get("operation") or contract.get("operation") or action.get("type") or "operation"
            )
            mutation_details.append({
                "action_id": action["id"],
                "action_type": action["type"],
                "title": action.get("title"),
                "mutability": action.get("mutability"),
                "host": host,
                "operation": operation,
                "callable": str(args.get("callable") or contract.get("callable") or ""),
                "effect": (
                    f"Run `{operation}` in {host}; this may change the open scene or project."
                    if action.get("type") == "execute_dcc"
                    else f"Run `{action.get('title') or action.get('type')}`."
                ),
                "rollback": list(args.get("rollback") or contract.get("rollback") or []),
                "targets": action.get("target_refs") or [],
                "warnings": action.get("warnings") or [],
            })
        return {
            "approval_required": bool(mutating),
            "read_only_actions": [a["id"] for a in actions if not a.get("requires_approval")],
            "mutating_actions": mutation_details,
            "summary": (
                f"Confirmation covers {len(mutating)} mutating operation"
                f"{'s' if len(mutating) != 1 else ''} across "
                f"{len({row['host'] for row in mutation_details})} host"
                f"{'s' if len({row['host'] for row in mutation_details}) != 1 else ''}."
                if mutating else "No mutating operations require confirmation."
            ),
        }

    @staticmethod
    def _pipeline_preflight(
        graph: dict[str, Any],
        context: ExecutionContext,
        *,
        require_live_sessions: bool,
    ) -> dict[str, Any]:
        from tech_connector.game_engine.integration.pipeline_execution_preflight_service import (
            preflight_pipeline_execution,
        )

        ports = dict(
            graph.get("dcc_session_ports")
            or context.policy.get("dcc_session_ports")
            or context.service("dcc_session_ports", {})
            or {}
        )
        bridge_factory = context.service("pipeline_preflight_bridge_factory")
        return preflight_pipeline_execution(
            graph,
            session_ports=ports,
            require_live_sessions=require_live_sessions,
            timeout_seconds=float(context.policy.get("pipeline_preflight_timeout_seconds", 5.0)),
            bridge_factory=bridge_factory,
            verify_live_context=require_live_sessions,
        )

    def preflight_plan(self, plan: dict[str, Any], context: ExecutionContext | None = None) -> dict[str, Any]:
        context = _execution_scope(context or ExecutionContext(dry_run=True))
        context.dry_run = True
        validation = self.validate_plan(
            plan, default_host=context.current_dcc_host, project_root=context.project_root,
            condition_review=context.services.get("condition_review"),
        )
        approval = self.analyze_approval_requirements(validation["graph"])
        if not validation["valid"] and _conditional_dependency_error(validation["graph"]):
            return {
                "valid": False, "validation": validation, "approval": approval,
                "action_validations": [], "pipeline_preflight": {"ready": False},
                "jira_task": {"ok": False}, "dry_run": True,
            }
        action_validations = []
        for action in validation["graph"].get("actions") or []:
            handler = self.registry.get(action["type"])
            if not handler:
                action_validations.append({"action_id": action["id"], "valid": False, "errors": ["unsupported action"]})
                continue
            action_validations.append({"action_id": action["id"], **handler.validate(action, context)})
        jira_check = self._jira_preflight(validation["graph"], context)

        live_mode = str(context.policy.get("pipeline_live_preflight") or "structural").casefold()
        pipeline_preflight = self._pipeline_preflight(
            validation["graph"], context, require_live_sessions=live_mode == "required",
        )
        return {
            "valid": (
                validation["valid"]
                and all(item.get("valid") is True and not item.get("errors") for item in action_validations)
                and pipeline_preflight["ready"]
                and jira_check.get("ok", False)
            ),
            "validation": validation,
            "approval": approval,
            "action_validations": action_validations,
            "pipeline_preflight": pipeline_preflight,
            "jira_task": jira_check,
            "dry_run": True,
        }

    @staticmethod
    def _jira_preflight(graph: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        if not graph.get("jira_task_snapshot"):
            return {"ok": True, "status": "not_required"}
        from tech_connector.services.jira_task_context_service import validate_jira_task_revision

        settings = getattr(context.app_service, "settings", {}) if context.app_service else context.policy.get("settings") or {}
        return validate_jira_task_revision(settings, graph["jira_task_snapshot"])

    @staticmethod
    def _session_preflight(graph: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        snapshot, ports = graph.get("host_session_snapshot") or {}, graph.get("dcc_session_ports") or {}
        if not snapshot:
            return {"ok": True, "status": "not_required"}
        if snapshot.get("host") == "mcp" and not ports:
            from .state_inspection import check_mcp_config
            try:
                check_mcp_config(snapshot, context.policy.get("mcp_config_path"))
                if not snapshot.get("server") or not snapshot.get("session_id"):
                    raise ValueError("Unbound MCP session.")
            except (TypeError, ValueError, OSError, KeyError):
                return {"ok": False, "error": "The MCP connection no longer matches the reviewed configuration."}
            return {"ok": True, "host": "mcp"}
        if snapshot.get("host") == "tech_connector" and not ports:
            root = snapshot.get("project_dir")
            if root and context.project_root and Path(root).resolve() == Path(context.project_root).resolve():
                return {"ok": True, "host": "tech_connector"}
            return {"ok": False, "error": "The Garden project no longer matches the reviewed workspace."}
        if snapshot.get("host") in ports:
            ports = {snapshot["host"]: ports[snapshot["host"]]}
        if len(ports) != 1 or not any(snapshot.get(key) for key in ("pid", "process_id", "session_id", "project_dir", "scene")):
            return {"ok": False, "error": "The saved host snapshot has no unambiguous session binding."}
        from tech_connector.services.host_mcp_facade_service import HostMcpFacade

        host, port = next(iter(ports.items()))
        if snapshot.get("host") and snapshot["host"] != host:
            return {"ok":False, "error":"Reviewed host differs from the selected session."}
        facade = (context.service("host_mcp_facade_factory") or HostMcpFacade)(host)
        inspect_port = getattr(facade, "session_at", None)
        rows = [inspect_port(port)] if callable(inspect_port) else facade.sessions().get("sessions") or []
        current = next((row for row in rows if row.get("port") == port and row.get("ok") is True), {})
        changed = [key for key in ("session_id", "project_dir", "project_path", "scene")
                   if key in snapshot and snapshot[key] != current.get(key)]
        if "pid" in snapshot or "process_id" in snapshot:
            ids = [row[field] for row in (snapshot, current) for field in ("pid", "process_id") if field in row]
            if (not current.get("pid") and not current.get("process_id")) or any(value != ids[0] for value in ids):
                changed.append("pid")
        return {"ok":bool(current) and not changed,"host":host,"session_port":port,"changed_fields":changed,
                "error":"The selected application session or scene changed after planning. Review a fresh plan before editing." if not current or changed else ""}

    @trace_execution
    def execute_plan(self, plan: dict[str, Any], execution_context: ExecutionContext | None = None) -> dict[str, Any]:
        # Project coordination wraps the same executor; it cannot bypass any
        # approval, host preflight, repair boundary or postcondition below.
        context = _execution_scope(execution_context or ExecutionContext())
        context.services.pop("_pending_write", None)
        context.services.pop("_branch_check", None)
        reference = plan.get("development_part")
        if not reference:
            return self._execute_plan(plan, context)
        from tech_connector.services.development_project_service import DevelopmentProjectService
        original = copy.deepcopy(plan)
        try:
            if _conditional_dependency_error(original) or context.services.get("condition_review") is not None:
                review = self.validate_plan(
                    original, default_host=context.current_dcc_host, project_root=context.project_root,
                    condition_review=context.services.get("condition_review"),
                )
                if not review["valid"]:
                    raise ValueError("; ".join(review["errors"]))
            if not context.project_root or Path(reference["project_root"]).resolve() != Path(context.project_root).resolve():
                raise ValueError("Development progress belongs to a different workspace.")
            service = DevelopmentProjectService(context.project_root)
            with service.execution_lease():
                service.validate_graph(original)
                approved = context.approved or not self.analyze_approval_requirements(plan)["approval_required"]
                if approved and not context.dry_run:
                    service.claim(original)
                try:
                    report = self._execute_plan(plan, context)
                except Exception as exc:
                    # Never automatically replay a partly executed graph just
                    # because its coordinating process failed.
                    report = {"status":"failed","error":str(exc),"results":{}}
                try:
                    project = report["development_project"] = service.record(original, report)
                    if report["status"] == "completed" and project.get("status") == "blocked":
                        report.update(status="partial_failure", project_state_error=(
                            "The approved checks lack matching observations. Inspect before retrying."))
                except Exception as exc:
                    report.update(status="partial_failure",project_state_error=str(exc))
                from .execution_acceptance import acceptance
                if report["status"] != "completed":
                    report["observations"] = {}
                report["acceptance"] = acceptance(report, preview=context.dry_run)
                return report
        except (ValueError, KeyError) as exc:
            return {"status":"rejected","validation":{"valid":False,"errors":[str(exc)]},"results":{}}

    def _execute_plan(self, plan: dict[str, Any], execution_context: ExecutionContext | None = None) -> dict[str, Any]:
        context = execution_context or ExecutionContext()
        graph = normalize_action_graph(copy.deepcopy(plan))
        execution_id = f"exec_{uuid.uuid4().hex[:10]}"
        plan_id = graph.get("plan_id") or f"plan_{uuid.uuid4().hex[:10]}"
        # Retain recent diagnostics without holding every historical payload.
        finished = [key for key, record in self._executions.copy().items() if "report" in record]
        for key in finished[:-15]:
            self._executions.pop(key, None)
        self._executions[execution_id] = {
            "execution_id": execution_id,
            "plan_id": plan_id,
            "events": [],
            "cancellation_token": context.cancellation_token,
        }
        self._emit(context, ActionEvent("plan_validating", execution_id, plan_id, summary="Validating action plan"))
        validation = self.validate_plan(
            copy.deepcopy(plan), default_host=context.current_dcc_host, project_root=context.project_root,
            condition_review=context.services.get("condition_review"),
        )
        validation["graph"]["plan_id"] = plan_id
        if not validation["valid"]:
            report = self._final_report(execution_id, plan_id, graph, "rejected", validation, {}, {})
            self._executions[execution_id]["report"] = report
            self._emit(context, ActionEvent("execution_completed", execution_id, plan_id, status="rejected", summary="Action plan rejected during validation", diagnostics=validation))
            return report

        graph = validation["graph"]
        previous = context.services.get("branch_recovery")
        try:
            if "branch_recovery" in plan or "branch_recovery" in context.policy:
                raise ValueError("Branch recovery must be supplied as a separate controller review.")
            if previous is not None:
                from .branch_recovery import BranchRecovery
                if (not isinstance(previous, BranchRecovery) or not graph.get("_condition_checks")
                        or not context.policy.get("submission_id")
                        or not any(a["requires_approval"] for a in graph["actions"])):
                    raise ValueError("Branch changes require a reviewed conditional graph and a fresh submission.")
                context.services["branch_recovery"] = copy.deepcopy(previous)
                context.policy["require_recoverable_writes"] = True
            _bind_session_ports(graph, context)
            from .request_postconditions import compile_request
            if context.policy.get("readback_contracts"):
                from .submission_recovery import approved_readbacks
                graph["_approved_readbacks"] = approved_readbacks(graph, context.policy["readback_contracts"])
            checks = compile_request(graph, context.policy)
            if checks:
                graph["_request_checks"] = checks
            from .state_inspection import bind_state_checks, reviewed_assets
            guarded, versions = reviewed_assets(
                graph, project_root=context.project_root,
                recoverable=bool(context.policy.get("require_recoverable_writes") or context.policy.get("submission_id")),
                review=context.policy.pop("reviewed_asset_versions", None),
            )
            context.services["_asset_targets"] = guarded
            context.services["_asset_versions"] = versions
            state_checks = bind_state_checks(graph, context.policy.get("state_contracts"), context.project_root,
                                             context.services.get("state_readers"),
                                             discover=bool(context.policy.get("require_recoverable_writes")
                                                           or context.policy.get("submission_id")
                                                           and graph.get("host_session_snapshot")),
                                             engine=self, context=context, readbacks=context.policy.get("readback_contracts"))
            context.services["_state_checks"] = state_checks
            context.services["_state_not_dispatched"] = set()
            if state_checks or context.policy.get("require_recoverable_writes"):
                from .submission_recovery import require_recoverable
                require_recoverable(graph, context.policy.get("submission_id"), context.project_root)
        except (TypeError, ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
            validation.update(valid=False, errors=[str(exc)])
            report = self._final_report(execution_id, plan_id, graph, "rejected", validation, {}, {})
            self._executions[execution_id]["report"] = report
            return report
        self._emit(context, ActionEvent("plan_validated", execution_id, plan_id, status="ok", summary="Action plan validated"))
        approval = self.analyze_approval_requirements(graph)
        structural_preflight = self._pipeline_preflight(
            graph, context, require_live_sessions=False,
        )
        if not structural_preflight["ready"]:
            report = self._final_report(
                execution_id, plan_id, graph, "preflight_failed", validation,
                approval, {}, preflight=structural_preflight,
            )
            self._executions[execution_id]["report"] = report
            self._emit(context, ActionEvent(
                "execution_completed", execution_id, plan_id, status="preflight_failed",
                summary="Pipeline structural preflight failed",
                diagnostics=structural_preflight,
            ))
            return report
        if approval["approval_required"] and not context.approved and not context.dry_run:
            self._emit(context, ActionEvent("approval_required", execution_id, plan_id, status="blocked", summary="Approval required before executing mutating actions", diagnostics=approval))
            report = self._final_report(
                execution_id, plan_id, graph, "approval_required", validation,
                approval, {}, preflight=structural_preflight,
            )
            self._executions[execution_id]["report"] = report
            return report

        if context.dry_run:
            preflight = self.preflight_plan(graph, context)
            preview_status = "dry_run" if preflight["valid"] else "preflight_failed"
            report = self._final_report(execution_id, plan_id, graph, preview_status, validation, approval, {}, preflight=preflight)
            self._executions[execution_id]["report"] = report
            return report

        from contextlib import nullcontext
        from .execution_journal import BusyTarget, hold_targets

        guard = hold_targets(graph, context.project_root) if approval["approval_required"] else nullcontext()
        try:
            with guard:
                return self._dispatch_validated(graph, context, execution_id, plan_id, validation, approval)
        except BusyTarget as exc:
            report = self._final_report(execution_id, plan_id, graph, "blocked", validation,
                                        approval, {}, preflight={"ready": False, "error": str(exc)})
            report["error"] = str(exc)
            self._executions[execution_id]["report"] = report
            return report

    def _dispatch_validated(self, graph, context, execution_id, plan_id, validation, approval):
        from .request_postconditions import observe

        checks = graph.get("_request_checks")
        session_check = self._session_preflight(graph, context)
        if not session_check.get("ok"):
            report = self._final_report(execution_id, plan_id, graph, "preflight_failed", validation,
                                        approval, {}, preflight={"ready":False,"host_session":session_check})
            self._executions[execution_id]["report"] = report
            self._emit(context, ActionEvent("execution_completed", execution_id, plan_id, status="preflight_failed",
                                           summary=session_check["error"], diagnostics=session_check))
            return report
        jira_check = self._jira_preflight(graph, context)
        if not jira_check.get("ok"):
            report = self._final_report(execution_id, plan_id, graph, "preflight_failed", validation,
                                        approval, {}, preflight={"ready":False,"jira_task":jira_check})
            self._executions[execution_id]["report"] = report
            self._emit(context, ActionEvent("execution_completed", execution_id, plan_id, status="preflight_failed",
                                           summary=jira_check.get("error") or "Jira task context changed", diagnostics=jira_check))
            return report

        if graph.get("dcc_context_snapshots") and approval["approval_required"]:
            from tech_connector.services.dcc_development_context_service import validate_context_snapshots
            dcc_check = validate_context_snapshots(graph["dcc_context_snapshots"])
            if not dcc_check.get("ok"):
                report = self._final_report(execution_id, plan_id, graph, "preflight_failed", validation,
                    approval, {}, preflight={"ready": False, "dcc_context": dcc_check})
                self._executions[execution_id]["report"] = report
                self._emit(context, ActionEvent("execution_completed", execution_id, plan_id, status="preflight_failed",
                    summary=dcc_check["error"], diagnostics=dcc_check))
                return report

        if graph.get('dcc_inspection_snapshots') and approval['approval_required']:
            from tech_connector.services.prompt.prompt_context_request_service import validate_inspection_snapshots
            inspection_check = validate_inspection_snapshots(
                graph['dcc_inspection_snapshots'], project_root=context.project_root)
            if not inspection_check.get('ok'):
                report = self._final_report(execution_id, plan_id, graph, 'preflight_failed', validation,
                    approval, {}, preflight={'ready':False, 'dcc_inspection':inspection_check})
                self._executions[execution_id]['report'] = report
                self._emit(context, ActionEvent('execution_completed', execution_id, plan_id, status='preflight_failed',
                    summary=inspection_check['error'], diagnostics=inspection_check))
                return report

        if graph.get("unreal_context_snapshot") and approval["approval_required"]:
            from tech_connector.services.unreal.unreal_development_context_service import validate_blueprint_context_snapshot
            blueprint_check = validate_blueprint_context_snapshot(graph["unreal_context_snapshot"])
            if not blueprint_check.get("ok"):
                report = self._final_report(execution_id, plan_id, graph, "preflight_failed", validation,
                    approval, {}, preflight={"ready": False, "blueprint_context": blueprint_check})
                self._executions[execution_id]["report"] = report
                self._emit(context, ActionEvent("execution_completed", execution_id, plan_id, status="preflight_failed",
                    summary=blueprint_check["error"], diagnostics=blueprint_check))
                return report

        live_mode = str(context.policy.get("pipeline_live_preflight") or "structural").casefold()
        if live_mode == "required":
            live_preflight = self._pipeline_preflight(
                graph, context, require_live_sessions=True,
            )
            if not live_preflight["ready"]:
                report = self._final_report(
                    execution_id, plan_id, graph, "preflight_failed", validation,
                    approval, {}, preflight=live_preflight,
                )
                self._executions[execution_id]["report"] = report
                self._emit(context, ActionEvent(
                    "execution_completed", execution_id, plan_id, status="preflight_failed",
                    summary="One or more pipeline hosts are not ready",
                    diagnostics=live_preflight,
                ))
                return report
            try:
                _bind_session_ports(graph, context, live_preflight.get("resolved_session_ports"))
            except (TypeError, ValueError) as exc:
                report = self._final_report(execution_id, plan_id, graph, "preflight_failed", validation,
                                            approval, {}, preflight={"ready":False, "error":str(exc)})
                report["error"] = str(exc)
                self._executions[execution_id]["report"] = report
                return report

        journal = None
        previous = context.services.pop("branch_recovery", None)
        recovery = None
        if previous is not None:
            from .branch_recovery import inspect_branch
            try:
                recovery = inspect_branch(self, graph, context, previous, before_claim=True)
            except Exception as exc:
                validation.update(valid=False, errors=[f"Cannot resume the reviewed branch: {exc}"])
                report = self._final_report(execution_id, plan_id, graph, "blocked", validation, approval, {})
                self._executions[execution_id]["report"] = report
                return report
        submission = context.policy.get("submission_id")
        if submission and approval["approval_required"]:
            from .execution_journal import ExecutionJournal
            journal = ExecutionJournal(submission, execution_id)
            try:
                duplicate = journal.claim(graph, context.project_root, context.policy.get("readback_contracts"),
                                          recovery=recovery,
                                          original_prompt=context.policy.get("original_prompt") or context.policy.get("goal"))
            except Exception as exc:
                duplicate = {"journal_error":type(exc).__name__}
            if duplicate:
                report = self._final_report(execution_id, plan_id, graph, "blocked", validation,
                                            approval, {}, preflight={"ready":False,"submission":duplicate})
                report["error"] = ("A continuation already owns the prior submission. Inspect it before retrying."
                                   if "branch_already_claimed" in duplicate else
                                   "Could not reserve this submission. No edits were dispatched." if "journal_error" in duplicate
                                   else "This submission was already claimed. Inspect the prior run before resuming.")
                self._executions[execution_id]["report"] = report
                self._emit(context, ActionEvent("execution_completed", execution_id, plan_id,
                           status="blocked", summary=report["error"]))
                return report
        if checks:
            try:
                if recovery is None:
                    original = observe(self, graph, context, checks)
                    if journal:
                        journal.original_state(original)
                else:
                    original = recovery["original"]
                    if original is None or observe(self, graph, context, checks) != original:
                        raise ValueError("The protected baseline changed while switching branches.")
            except Exception as exc:
                validation.update(valid=False,errors=[f"Cannot verify original state: {exc}"])
                if journal:
                    try:
                        journal.finish("preflight_failed")
                    except Exception as error:
                        validation["errors"].append(f"Cannot close submission: {type(error).__name__}")
                report = self._final_report(execution_id,plan_id,graph,"preflight_failed",validation,approval,{})
                self._executions[execution_id]["report"] = report
                return report
        self._emit(context, ActionEvent("execution_started", execution_id, plan_id, status="running", summary="Executing action plan"))
        results: dict[str, Any] = {}
        state_checks = context.services["_state_checks"]
        state_evidence = dict(recovery["state"]) if recovery else {}
        guarded = context.services["_asset_targets"]
        versions = context.services["_asset_versions"]
        context.services["_inspection_sources"] = (
            {} if guarded or state_checks or context.policy.get("require_recoverable_writes")
            else _inspection_sources_for_graph(graph)[0]
        )
        context.services["_executed_inspection_sources"] = {
            source["id"]:None for sources in context.services["_inspection_sources"].values() for source in sources}
        context.policy["_development_recovery_scope"] = {key:graph[key] for key in
            ("host_session_snapshot","dcc_session_ports","jira_task_snapshot") if key in graph}
        statuses: dict[str, dict[str, Any]] = {}
        from .task_graph import TaskGraph
        tasks = TaskGraph(graph["actions"])
        strict = bool(guarded or state_checks or context.policy.get("require_recoverable_writes"))
        observable = {}
        if journal and strict:
            from .submission_recovery import recovery_readers
            from .task_graph import binding_sites
            for key in tasks.order:
                if tasks.nodes[key].get("requires_approval"):
                    for query in recovery_readers(tasks, key, graph.get("_approved_readbacks", {}),
                                                  allow_destination=True):
                        observable[query["id"]] = key
        observations_to_refresh = {}
        journal_problem = ""
        halted_by = None

        def reapply_inspected(source):
            # Same handler, validation and final approval checks as the original
            # dispatch. A failed recovery must not trigger recursive repairs.
            handler = self.registry.get(source["type"])
            return self._run_supervised_attempt(copy.deepcopy(source), handler, context, retry_count=1)

        context.services["_reapply_inspected"] = reapply_inspected
        for position, action_id in enumerate(validation["order"], 1):
            action = tasks.nodes[action_id]
            failed_deps = sorted(dep for dep in tasks.parents[action_id]
                                 if statuses.get(dep, {}).get("status") not in {"completed", ACTION_STATUS_SUCCEEDED})
            if failed_deps:
                recoverable = {source["id"] for source in graph["actions"] if source["id"] in failed_deps
                               and (results.get(source["id"], {}).get("raw_result") or {}).get("requires_reconciliation")
                               and _matches_registered_inspection(action, source)}
                host = _action_args(action).get("host")
                if (set(failed_deps) <= recoverable and action.get("expected_outcomes")
                        and graph.get("host_session_snapshot") and host in (graph.get("dcc_session_ports") or {})
                        and self._session_preflight(graph, context).get("ok") is True and not context.cancellation_token.cancelled):
                    # Only the already-bound read is allowed. Its failure must never
                    # enter the normal idempotent builder repair loop.
                    query = {**action, "max_retries": 0}
                    inspected = self.execute_action(query, context, execution_id=execution_id,
                                                    plan_id=plan_id, previous_results=results)
                    results[action_id] = inspected
                    for dep in failed_deps:
                        results[dep]["reconciliation"] = {
                            "inspection_action": action_id, "checks_passed": inspected.get("ok") is True,
                            "validation_results": inspected.get("validation_results", []),
                        }
                    statuses[action_id] = {"status": "inspected_after_uncertain_write", "result": inspected}
                    continue
                statuses[action_id] = {"status": "skipped", "reason": "failed dependency", "failed_dependencies": failed_deps}
                self._emit(context, ActionEvent("action_skipped", execution_id, plan_id, action_id, action["type"], "skipped", "Skipped due to failed dependency", {"failed_dependencies": failed_deps}))
                continue
            if context.cancellation_token.cancelled:
                statuses[action_id] = {"status": "cancelled", "reason": context.cancellation_token.reason}
                self._emit(context, ActionEvent("execution_cancelled", execution_id, plan_id, action_id, action["type"], "cancelled", context.cancellation_token.reason))
                break
            started = time.perf_counter()
            if halted_by and action["requires_approval"]:
                statuses[action_id] = {"status": "skipped", "reason": "earlier action failed",
                                       "blocked_by": halted_by}
                continue
            if recovery and action_id in recovery["retained"]:
                # No mutation, approval callback or provider output is replayed.
                # Only a freshly observed creation identity can feed later bindings.
                prior = {"ok": True, "status": "retained", "action_id": action_id,
                         "action_type": action["type"], "dispatched": False}
                if action_id in recovery["targets"]:
                    prior["raw_result"] = {"result": {"asset_id": recovery["targets"][action_id]}}
                results[action_id] = prior
                statuses[action_id] = {"status": "completed", "retained": True, "result": prior}
                continue
            track = journal is not None and action["requires_approval"]
            if track:
                try:
                    # Validation, binding, cancellation and state capture still
                    # precede dispatch. A crash here must never imply a write.
                    context.services["_state_not_dispatched"].add(action_id)
                    capture = getattr(state_checks.get(action_id), "capture", None)
                    journal.checkpoint(position, action, "not_dispatched",
                                       measurement=capture() if capture else None)
                    context.services["_pending_write"] = (journal, position, action, strict)
                except Exception as exc:
                    journal_problem = f"Cannot record the next write ({type(exc).__name__}). Dispatch stopped."
                    statuses[action_id] = {"status":"blocked", "reason":journal_problem}
                    break
            try:
                predicate = graph.get("_condition_checks", {}).get(action_id)
                if recovery and action_id == recovery["first"]:
                    # Reads and callbacks since claim may have changed the project.
                    inspect_branch(self, graph, context, previous)
                if predicate:
                    from .execution_conditions import BranchCheck
                    source = predicate["source"]
                    context.services["_branch_check"] = BranchCheck(
                        action_id, copy.deepcopy(tasks.nodes[source]), predicate,
                        graph.get("dcc_session_ports") or {}, results[source], graph.get("host_session_snapshot"),
                    )
                result = self.execute_action(action, context, execution_id=execution_id, plan_id=plan_id, previous_results=results)
            except Exception as exc:
                # Preserve earlier receipts even if a provider throws during
                # result normalization, diagnosis or repair.
                result = {"ok":False, "status":"failed", "action_id":action_id, "action_type":action["type"],
                          "error":str(exc), "retryable":False,
                          "raw_result":{"ok":False, "requires_reconciliation":action["requires_approval"]}}
            finally:
                context.services.pop("_pending_write", None)
                context.services.pop("_branch_check", None)
            result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
            if predicate and result.get("ok") is True:
                result["condition_observation"] = {
                    "source": predicate["source"], "field": predicate["field"], "checked_before_dispatch": True,
                }
            if result.get("ok") is True and action_id in state_checks:
                try:
                    state_evidence[action_id] = state_checks[action_id].require("observed")
                except Exception as exc:
                    message = f"Could not confirm the reviewed state of {action_id} ({type(exc).__name__})."
                    result.update(ok=False, status="failed", error=message, retryable=False)
                    result["raw_result"] = {**(result.get("raw_result") or {}), "requires_reconciliation": True}
            if not track and action_id in guarded and result.get("ok") is True:
                from .state_inspection import asset_versions
                try:
                    versions.update(asset_versions(context.project_root, [guarded[action_id]]))
                except Exception as exc:
                    result.update(ok=False, status="failed", retryable=False,
                                  error=f"Cannot confirm the edited asset ({type(exc).__name__}).")
            if action_id in observable and result.get("ok") is True:
                try:
                    from .observation_report import _matches_read
                    raw = result.get("raw_result") or {}
                    field = "structured_content" if action["type"] == "mcp_read_tool" else "result"
                    if (field not in raw or not _matches_read(
                            action, result, raw, graph.get("dcc_session_ports") or {}, results=results)):
                        raise ValueError("Observation provenance is missing.")
                    query, measured = action, raw[field]
                    if any(binding_sites(action)):
                        from .submission_recovery import confirmed_creation
                        query, measured = confirmed_creation(
                            self, graph, context, tasks, observable[action_id], action, results, measured)
                    digest = journal.record_inspection(action_id, measured)
                    observations_to_refresh[action_id] = (position, digest, query)
                except Exception as exc:
                    result.update(ok=False, status="failed", retryable=False,
                                  error=f"Cannot preserve the independent observation ({type(exc).__name__}).")
            results[action_id] = result
            if (result.get("ok") is True and action["type"] == "execute_dcc"
                    and action["args"].get("host") == "unreal" and graph.get("host_session_snapshot")):
                from .unreal.scene_transitions import reviewed_scene_scope
                graph = reviewed_scene_scope(graph, [action_id])
                context.policy["_development_recovery_scope"]["host_session_snapshot"] = graph["host_session_snapshot"]
            if result.get("ok") is not True:
                halted_by = halted_by or action_id
                # Independent reads may still gather evidence. Disable any
                # implicit mutation via a later read's repair strategy.
                context.services["_inspection_sources"] = {}
            status = "completed" if result.get("ok") is True else result.get("status") or "failed"
            statuses[action_id] = {"status": status, "execution_status": result.get("status"), "result": result}
            if track:
                try:
                    receipt = result.get("raw_result") or {}
                    state = ("not_dispatched" if action_id in context.services["_state_not_dispatched"]
                             else "uncertain" if receipt.get("requires_reconciliation")
                             else "acknowledged" if result.get("ok") else "failed")
                    version = {}
                    if action_id in guarded and state == "acknowledged":
                        from .state_inspection import asset_versions
                        target = guarded[action_id]
                        versions.update(asset_versions(context.project_root, [target]))
                        version["version"] = (target, versions[target])
                    journal.checkpoint(position, action, state, receipt=receipt,
                                       observed_state=state_evidence.get(action_id), **version)
                except Exception as exc:
                    journal_problem = f"Write receipt unavailable ({type(exc).__name__}). Inspect before resuming."
                    break
        final_status = "partial_failure" if journal_problem else self._overall_status(statuses, graph["actions"], context)
        if checks and final_status == "completed":
            try:
                observe(self,graph,context,checks,original)
                validation["request_evidence"] = "constraints_observed"
            except Exception as exc:
                validation["request_evidence"] = "discrepancy"
                validation["errors"] = [f"Request verification failed: {exc}"]
                validation["valid"] = False
                final_status = "partial_failure"
        if guarded and final_status == "completed":
            from .state_inspection import asset_versions
            try:
                if versions != asset_versions(context.project_root, versions.keys()):
                    raise ValueError("A saved asset changed.")
            except Exception as exc:
                validation.update(valid=False, request_evidence="discrepancy", errors=[
                    f"Cannot confirm the final native revisions ({type(exc).__name__})."])
                final_status = "partial_failure"
        if observations_to_refresh and final_status == "completed":
            # A later operation may have undone an earlier success. The final
            # observation is read-only and cannot trigger an editor repair.
            from .request_postconditions import _read_state
            from .execution_journal import fingerprint
            last_write = max(i for i, key in enumerate(validation["order"], 1)
                             if tasks.nodes[key].get("requires_approval"))
            try:
                for key, (position, digest, query) in observations_to_refresh.items():
                    if position < last_write and fingerprint(
                            _read_state(self, graph, context, query["args"], False, query["type"])) != digest:
                        raise ValueError("A subsequent edit changed the measured state.")
            except Exception as exc:
                validation.update(valid=False, request_evidence="discrepancy", errors=[
                    f"Cannot reconfirm {key} after the final edit ({type(exc).__name__})."])
                final_status = "partial_failure"
        if state_checks and final_status == "completed":
            try:
                for key, review in state_checks.items():
                    review.require("observed", state_evidence[key])
                validation["observed_states"] = dict(state_evidence)
            except Exception as exc:
                validation.update(valid=False, request_evidence="discrepancy", errors=[
                    f"State or revision changed for {key} during execution ({type(exc).__name__})."])
                final_status = "partial_failure"
        snapshot = graph.get("host_session_snapshot") or {}
        if final_status == "completed" and snapshot:
            # A port can be reused while the last read is in flight. Keep
            # its receipt for diagnosis, but never verify another session.
            try:
                if self._session_preflight(graph, context).get("ok") is not True:
                    raise ValueError("Session changed")
            except Exception as exc:
                validation.update(valid=False, request_evidence="discrepancy", errors=[
                    f"Cannot confirm the reviewed host session after execution ({type(exc).__name__}). "
                    "Inspect the original target before retrying."])
                final_status = "partial_failure"
        report = self._final_report(execution_id, plan_id, graph, final_status, validation, approval, results, statuses=statuses)
        if recovery is not None:
            report["branch_recovery"] = {k: recovery[k] for k in ("prior_execution_id", "retained", "first")}
        if journal is not None:
            try:
                journal.finish("reconciliation_required" if report["outcome"]["state"] in {"reconciliation_required", "unverified"}
                               else final_status)
            except Exception as exc:
                journal_problem = f"Unable to finalize local history ({type(exc).__name__}). Inspect before resuming."
            if journal_problem:
                report["status"] = final_status = "partial_failure"
                report["observations"] = {}
                report["error"] = journal_problem
                report["outcome"].update(state="reconciliation_required", summary=journal_problem)
                report["continuation"]["requires_reconciliation"] = True
        from .execution_acceptance import acceptance
        report["acceptance"] = acceptance(report, preview=context.dry_run)
        if (report["acceptance"]["verified"]
                and context.approved and not context.dry_run
                and (getattr(context.app_service, "settings", {}) or context.policy.get("settings") or {}).get("ai_work_memory_enabled", True)
                and graph.get("planning_review")):
            # Advisory operation links only. Failure to learn must never
            # turn a successful write into a request to repeat it.
            try:
                from tech_connector.services.prompt.observed_dependencies import observations
                count = observations.observe(graph, report)
                if count:
                    report["observed_dependency_count"] = count
            except Exception as exc:
                report["dependency_observation_skipped"] = type(exc).__name__
        context.services.pop("_reapply_inspected", None)
        context.services.pop("_executed_inspection_sources",None)
        self._executions[execution_id]["report"] = report
        # Writes (including failed partial writes) invalidate discovery hints.
        # Independent edit preflight remains authoritative on the next plan.
        try:
            from tech_connector.services.continuous_project_context_service import project_context_monitor
            for host in {(_action_args(action) or {}).get("host") for action in graph["actions"]
                         if action.get("type") == "execute_dcc"} - {None}:
                project_context_monitor().invalidate(host, (graph.get("dcc_session_ports") or {}).get(host))
        except Exception as exc:
            report["observer_errors"].append({"event":"inventory_invalidation", "error":type(exc).__name__})
        self._emit(context, ActionEvent("execution_completed", execution_id, plan_id, status=final_status, summary=f"Execution {final_status}", diagnostics={"status_counts": report["status_counts"]}))
        return report

    def execute_action(
        self,
        action: dict[str, Any],
        execution_context: ExecutionContext,
        *,
        execution_id: str = "",
        plan_id: str = "",
        previous_results: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        execution_context = _execution_scope(execution_context)
        action = normalize_action(action)
        previous_results = previous_results or {}
        handler = self.registry.require(action["type"])
        action = copy.deepcopy(action)
        symbolic_inputs = action.get("args") or {}
        try:
            if issue := _conditional_dependency_error(action):
                from .execution_conditions import BranchCheck
                branch = execution_context.services.get("_branch_check")
                if (not isinstance(branch, BranchCheck) or branch.action_id != action["id"]
                        or execution_id not in self._executions or "report" in self._executions[execution_id]):
                    raise OutputReferenceResolutionError(issue)
            action["args"] = resolve_output_references(
                symbolic_inputs, previous_results, strict=True,
            )
            if action.get("expected_outcomes"):
                action["expected_outcomes"] = resolve_output_references(
                    action["expected_outcomes"], previous_results, strict=True,
                )
        except OutputReferenceResolutionError as exc:
            raw = {
                "ok": False,
                "status": "dependency_failed",
                "error": str(exc),
                "retryable": False,
            }
            supervised = self._normalize_action_result(
                action, handler, raw, context=execution_context, retry_count=0,
            )
            return supervised.to_dict()
        action["input"] = action["args"]
        from .task_graph import resolved_inputs
        protected = resolved_inputs(symbolic_inputs, action["args"])
        if execution_id and plan_id:
            execution_context.policy["execution_id"] = execution_id
            execution_context.policy["plan_id"] = plan_id
            def publish_pipeline_event(payload: dict[str, Any]) -> None:
                kind = str(payload.get("event") or "event")
                self._emit(
                    execution_context,
                    ActionEvent(
                        f"dcc_pipeline_{kind}",
                        execution_id,
                        plan_id,
                        action["id"],
                        action["type"],
                        kind,
                        str(payload.get("message") or f"DCC pipeline {kind}"),
                        dict(payload),
                    ),
                )

            execution_context.services["_pipeline_event_publisher"] = publish_pipeline_event
        if execution_id and plan_id:
            self._emit(execution_context, ActionEvent("action_started", execution_id, plan_id, action["id"], action["type"], "running", f"Running {action['type']}"))
        reviewed_state = execution_context.services.get("_state_checks", {})
        strict_write = (action.get("requires_approval") and
                        (reviewed_state or execution_context.services.get("_asset_targets")
                         or execution_context.policy.get("require_recoverable_writes")))
        # A reviewed conditional action cannot be silently rewritten on failure.
        pinned = strict_write or execution_context.services.get("_branch_check") is not None
        max_retries = 0 if pinned else self._max_retries(action, handler, execution_context)
        model_tiers = self._model_tiers(action, execution_context)
        repairs_per_tier = self._repairs_per_model_tier(action, execution_context)
        attempt = 0
        tier_index = 0
        tier_repair_attempts = 0
        escalation_history: list[dict[str, Any]] = []
        repair_history: list[dict[str, Any]] = []
        last_supervised: SupervisedActionResult | None = None
        attempted_inputs = []
        while True:
            if execution_context.cancellation_token.cancelled:
                result = {"ok": False, "status": "cancelled", "action_id": action["id"],
                          "error": execution_context.cancellation_token.reason, "retryable": False}
                break
            action.setdefault("execution_model_tier", model_tiers[min(tier_index, len(model_tiers) - 1)])
            if attempt and execution_id and plan_id:
                self._emit(
                    execution_context,
                    ActionEvent(
                        "action_retrying",
                        execution_id,
                        plan_id,
                        action["id"],
                        action["type"],
                        ACTION_STATUS_RETRYING,
                        f"Retrying {action['type']} after repair",
                        {"attempt": attempt + 1, "previous": last_supervised.to_dict() if last_supervised else {}},
                    ),
                )
            attempted_inputs.append(copy.deepcopy(_action_args(action)))
            supervised = self._run_supervised_attempt(action, handler, execution_context, retry_count=attempt)
            supervised.model_tier = str(action.get("execution_model_tier") or "")
            supervised.model_attempt_count = tier_repair_attempts + 1
            supervised.repair_attempt_count = attempt
            supervised.escalation_history = list(escalation_history)
            last_supervised = supervised
            if supervised.success:
                result = supervised.to_dict()
                break
            if attempt >= max_retries or not supervised.retryable:
                if not supervised.success:
                    supervised.retryable = False
                    if supervised.execution_status not in {ACTION_STATUS_AWAITING_CONFIRMATION, ACTION_STATUS_ROLLED_BACK}:
                        supervised.execution_status = ACTION_STATUS_BLOCKED
                    if not supervised.unresolved_blocker:
                        supervised.unresolved_blocker = supervised.diagnosis or supervised.stderr or supervised.exception_message or "Retry limit exhausted."
                result = supervised.to_dict()
                break
            if (
                self._should_escalate_model_tier(supervised, tier_repair_attempts, repairs_per_tier)
                and tier_index < len(model_tiers) - 1
            ):
                tier_index += 1
                tier_repair_attempts = 0
                escalation = self._escalate_model_tier(copy.deepcopy(action), supervised, model_tiers[tier_index], execution_context)
                escalation_history.append(escalation)
                try:
                    action = self._apply_repair(action, escalation, protected=protected)
                except ValueError as exc:
                    supervised.retryable = False
                    supervised.execution_status = ACTION_STATUS_BLOCKED
                    supervised.unresolved_blocker = str(exc)
                    result = supervised.to_dict()
                    break
                supervised.model_tier = action["execution_model_tier"]
                supervised.escalation_history = list(escalation_history)
                if execution_id and plan_id:
                    self._emit(
                        execution_context,
                        ActionEvent(
                            "action_escalating_model",
                            execution_id,
                            plan_id,
                            action["id"],
                            action["type"],
                            ACTION_STATUS_DIAGNOSING,
                            str(escalation.get("summary") or f"Escalating repair reasoning to {model_tiers[tier_index]}"),
                            escalation,
                        ),
                    )
                # A reasoning-tier change is not a repair. In particular the
                # default escalation only changes a label; replaying a failed
                # creation here can duplicate assets and consume the entire
                # retry budget without ever consulting a repair provider.
                if not any(_outcome_equal(_action_args(action), args) for args in attempted_inputs):
                    attempt += 1
                    continue
            if execution_id and plan_id:
                self._emit(
                    execution_context,
                    ActionEvent(
                        "action_diagnosing",
                        execution_id,
                        plan_id,
                        action["id"],
                        action["type"],
                        ACTION_STATUS_DIAGNOSING,
                        supervised.diagnosis or "Diagnosing action failure",
                        supervised.to_dict(),
                    ),
                )
            repair = handler.repair(copy.deepcopy(action), supervised, execution_context)
            if not repair or repair.get("ok") is not True or not _infer_action_success(repair):
                if repair and repair.get("requires_reconciliation"):
                    supervised.raw_result["requires_reconciliation"] = True
                supervised.retryable = False
                supervised.execution_status = ACTION_STATUS_BLOCKED
                supervised.unresolved_blocker = str((repair or {}).get("error") or supervised.unresolved_blocker or "No grounded repair was available.")
                if isinstance((repair or {}).get("repair_plan"), dict):
                    supervised.repair_plan = dict(repair["repair_plan"])
                supervised.supporting_evidence.append({"kind": "repair", "summary": supervised.unresolved_blocker, "data": repair or {}})
                result = supervised.to_dict()
                break
            try:
                revised = self._apply_repair(action, repair, protected=protected)
                # A registered inspection can be repeated after its approved
                # builder was actually reapplied. A new explanation is not a fix.
                evidence = repair.get("evidence") or {}
                refreshed = (handler.mutability == MUTABILITY_READ_ONLY
                             and isinstance(evidence, dict) and evidence.get("source_actions")
                             and evidence.get("results")
                             and context_bound_sources(execution_context, action, evidence))
                if not refreshed and any(_outcome_equal(_action_args(revised), args) for args in attempted_inputs):
                    raise ValueError("Repair repeated an attempted input without a new observation.")
                action = revised
            except ValueError as exc:
                supervised.retryable = False
                supervised.execution_status = ACTION_STATUS_BLOCKED
                supervised.unresolved_blocker = str(exc)
                result = supervised.to_dict()
                break
            repair_history.append({"summary": repair.get("summary"), "evidence": repair.get("evidence")})
            supervised.supporting_evidence.append({"kind": "repair", "summary": str(repair.get("summary") or "Applied targeted repair."), "data": repair})
            if execution_id and plan_id:
                self._emit(
                    execution_context,
                    ActionEvent(
                        "action_repairing",
                        execution_id,
                        plan_id,
                        action["id"],
                        action["type"],
                        ACTION_STATUS_REPAIRING,
                        str(repair.get("summary") or "Applied targeted repair."),
                        repair,
                    ),
                )
            attempt += 1
            tier_repair_attempts += 1
        if repair_history:
            result["repair_history"] = repair_history
        if result.get("ok") and action["id"] in execution_context.services.get("_executed_inspection_sources",{}):
            # Retain only the current graph's repairable builders, with the
            # actual resolved dependency values used in their successful run.
            execution_context.services["_executed_inspection_sources"][action["id"]] = copy.deepcopy(action)
        if execution_id and plan_id:
            event_type = "action_completed" if result.get("ok") else "action_failed"
            status = "completed" if result.get("ok") else "failed"
            self._emit(execution_context, ActionEvent(event_type, execution_id, plan_id, action["id"], action["type"], status, f"{action['type']} {status}", result))
        return result

    def _run_supervised_attempt(
        self,
        action: dict[str, Any],
        handler: ActionHandler,
        context: ExecutionContext,
        *,
        retry_count: int,
    ) -> SupervisedActionResult:
        try:
            from .execution_contracts import check_receipt, schema_issue
            issue = schema_issue(handler.input_schema, _action_args(action), "input")
            preflight = ({"valid": False, "errors": [issue]} if issue
                         else handler.validate(copy.deepcopy(action), context))
        except Exception as exc:
            raw = {
                "ok": False,
                "error": str(exc),
                "exception_type": type(exc).__name__,
                "traceback": traceback.format_exc(),
                "validation": {"valid": False, "errors": [str(exc)]},
            }
            return self._normalize_action_result(action, handler, raw, context=context, retry_count=retry_count)
        if not isinstance(preflight, dict) or preflight.get("valid") is not True or preflight.get("errors"):
            raw = {"ok": False, "error": "action validation failed",
                   "validation":{**(preflight if isinstance(preflight, dict) else {}), "valid":False}}
            return self._normalize_action_result(action, handler, raw, context=context, retry_count=retry_count)
        try:
            if handler.mutability != MUTABILITY_READ_ONLY or handler.approval_policy == "explicit" or action.get("requires_approval"):
                if not context.approved or context.dry_run:
                    return self._normalize_action_result(action, handler, {
                        "ok":False, "requires_confirmation":True, "status":"approval_required",
                        "error":"A reviewed change requires approval before dispatch."},
                        context=context, retry_count=retry_count)
                scope = context.policy.get("_development_recovery_scope") or {}
                if scope.get("host_session_snapshot"):
                    check = self._session_preflight(scope, context)
                    if check.get("ok") is not True:
                        return self._normalize_action_result(action, handler, {
                            "ok":False, "status":"stale_context", "error":check.get("error"),
                            "retryable":False, "requires_replan":True}, context=context, retry_count=retry_count)
            if context.cancellation_token.cancelled:
                return self._normalize_action_result(action, handler, {
                    "ok":False, "status":"cancelled", "retryable":False,
                    "error":context.cancellation_token.reason}, context=context, retry_count=retry_count)
            review = context.services.get("_state_checks", {}).get(action["id"])
            guarded_target = context.services.get("_asset_targets", {}).get(action["id"])
            if review or guarded_target:
                try:
                    if review:
                        if not _outcome_equal(_action_args(action), review.contract["write_args"]):
                            raise ValueError("The resolved inputs differ from the reviewed write.")
                        review.require("unchanged")
                    if guarded_target:
                        from .state_inspection import asset_versions
                        current = asset_versions(context.project_root, [guarded_target])
                        if current[guarded_target] != context.services["_asset_versions"][guarded_target]:
                            raise ValueError("The reviewed source or sidecar changed.")
                except Exception as exc:
                    return self._normalize_action_result(action, handler, {
                        "ok": False, "state_preflight_failed": True, "status": "stale_context",
                        "retryable": False, "requires_replan": True,
                        "error": f"Cannot confirm the reviewed baseline ({type(exc).__name__}). No write dispatched.",
                    }, context=context, retry_count=retry_count)
            # A handler may normalize its local arguments. Its changes can
            # never redefine the acceptance checks used by the supervisor.
            request = copy.deepcopy(action)
            from contextlib import nullcontext
            with review.guard() if review and hasattr(review, "guard") else nullcontext():
                if _conditional_dependency_error(action):
                    branch = context.services.get("_branch_check")
                    try:
                        if branch is None or branch.action_id != action["id"]:
                            raise ValueError("Missing current conditional observation.")
                        branch.require(branch.first)
                        branch.require_current(self, context)
                    except Exception as exc:
                        return self._normalize_action_result(action, handler, {
                            "ok": False, "status": "condition_not_satisfied", "retryable": False,
                            "error": f"Conditional dispatch stopped: {exc}", "requires_replan": True,
                        }, context=context, retry_count=retry_count)
                pending = context.services.pop("_pending_write", None)
                if pending is not None:
                    journal, position, source, strict = pending
                    if source["id"] != action["id"]:
                        raise ValueError("Dispatch does not match the pending action.")
                    from .submission_recovery import before_dispatch
                    phase = before_dispatch(source, context.project_root) if strict else "dispatch_pending"
                    journal.checkpoint(position, source, phase)
                    context.services["_state_not_dispatched"].discard(action["id"])
                elif (context.policy.get("require_recoverable_writes") and
                      (action.get("requires_approval") or handler.mutability != MUTABILITY_READ_ONLY)):
                    return self._normalize_action_result(action, handler, {
                        "ok": False, "retryable": False, "status": "approval_required",
                        "error": "A recoverable write must be dispatched by its reviewed plan.",
                    }, context=context, retry_count=retry_count)
                raw_result = handler.execute(request, context)
            if handler.mutability == MUTABILITY_READ_ONLY and type(raw_result) in (bool, int, float, str, list):
                # A local reader can return the value itself, including False or zero.
                # Require an explicit output contract, then run the usual schema
                # and exact-value checks. A bare write acknowledgement never qualifies.
                checks = action.get("expected_outcomes") or _action_args(action).get("expected_outcomes")
                if any(isinstance(check, dict) and check.get("path") == "output" and "equals" in check
                       for check in _as_list(checks)):
                    raw_result = {"ok": True, "output": raw_result}
            if not isinstance(raw_result, dict) or not raw_result:
                raw_result = {"ok": False, "error": "Handler returned no structured execution receipt.",
                              "retryable": False, "requires_reconciliation": handler.mutability != MUTABILITY_READ_ONLY}
            else:
                raw_result = check_receipt(raw_result, mutating=handler.mutability != MUTABILITY_READ_ONLY,
                                           output_schema=handler.output_schema)
                if raw_result.get("ok") and action.get("type") == "query_dcc":
                    from .observation_report import inspection_conflict
                    conflict = inspection_conflict(_action_args(action), raw_result,
                                                   context.policy.get("dcc_session_ports") or {})
                    if conflict:
                        raw_result.update(ok=False, retryable=False, error=conflict)
        except Exception as exc:
            raw_result = {
                "ok": False,
                "error": str(exc),
                "exception_type": type(exc).__name__,
                "exception_message": str(exc),
                "requires_reconciliation": handler.mutability != MUTABILITY_READ_ONLY,
                "traceback": traceback.format_exc(),
            }
        return self._normalize_action_result(action, handler, raw_result, context=context, retry_count=retry_count)

    def _normalize_action_result(
        self,
        action: dict[str, Any],
        handler: ActionHandler,
        raw: dict[str, Any],
        *,
        context: ExecutionContext,
        retry_count: int,
    ) -> SupervisedActionResult:
        nested_error_text = _collect_error_text(raw)
        result = SupervisedActionResult(
            action_id=str(action.get("id") or action.get("action_id") or ""),
            action_type=str(action.get("type") or action.get("action_type") or ""),
            tool=str(raw.get("tool") or raw.get("executor") or raw.get("execution_environment") or handler.owning_service),
            success=bool(raw.get("ok")),
            exit_code=raw.get("exit_code"),
            stdout=_text_from(raw.get("stdout") or raw.get("output") if raw.get("ok") else raw.get("stdout")),
            stderr=_text_from(raw.get("stderr") or (raw.get("output") if not raw.get("ok") else "") or nested_error_text),
            warnings=[str(item) for item in _as_list(raw.get("warnings")) if str(item)],
            exception_type=str(raw.get("exception_type") or ""),
            exception_message=str(raw.get("exception_message") or raw.get("error") or ""),
            traceback=str(raw.get("traceback") or ""),
            changed_files=[str(item) for item in _as_list(raw.get("changed_files")) if str(item)],
            changed_assets=[str(item) for item in _as_list(raw.get("changed_assets") or raw.get("affected_targets")) if str(item)],
            changed_nodes=[str(item) for item in _as_list(raw.get("changed_nodes")) if str(item)],
            expected_outcomes=_as_list(action.get("expected_outcomes") or (action.get("args") or {}).get("expected_outcomes") or raw.get("expected_outcomes")),
            observed_outcomes=_as_list(raw.get("observed_outcomes") or raw.get("observed_outcome") or raw.get("structured_data") or raw.get("result")),
            retry_count=retry_count,
            rollback_information=dict(raw.get("rollback_information") or raw.get("rollback") or action.get("compensation") or {}),
            supporting_evidence=[item for item in _as_list(raw.get("supporting_evidence") or raw.get("evidence")) if isinstance(item, dict)],
            raw_result=dict(raw),
        )
        result.validation_results = self._collect_validation_results(action, raw)
        if result.success:
            # A host may include diagnostic validations and even propose
            # expectations. Neither can certify the reviewed plan's checks.
            declared = action.get("expected_outcomes") or (action.get("args") or {}).get("expected_outcomes")
            for check in self._validate_expected_outcomes(action, raw, result):
                check["validation_origin"] = "controller" if declared else "host"
                result.validation_results.append(check)
        result.failure_category = self._classify_failure(raw, result)
        if (handler.mutability != MUTABILITY_READ_ONLY and result.success
                and result.failure_category in {FAILURE_VALIDATION, FAILURE_OUTCOME}):
            # Keep the known failure separate from the decision about replay.
            # An acknowledged edit with a failed check still requires inspection.
            raw["requires_reconciliation"] = result.raw_result["requires_reconciliation"] = True
        result.success = bool(result.success and not result.failure_category)
        result.retryable = self._is_retryable(action, raw, result)
        if result.success:
            result.execution_status = ACTION_STATUS_SUCCEEDED
        elif result.failure_category == FAILURE_CONFIRMATION:
            result.execution_status = ACTION_STATUS_AWAITING_CONFIRMATION
        elif result.failure_category in {FAILURE_VALIDATION, FAILURE_OUTCOME, FAILURE_EXECUTION} and result.retryable:
            result.execution_status = ACTION_STATUS_DIAGNOSING
        elif result.failure_category:
            result.execution_status = ACTION_STATUS_BLOCKED
        else:
            result.execution_status = ACTION_STATUS_FAILED
        result.diagnosis = self._diagnose_failure(raw, result)
        if raw.get("requires_reconciliation"):
            result.diagnosis = self._diagnosis_with_detail(
                "The host may have applied the edit. Inspect the target in the same session before resuming.",
                result.diagnosis,
            )
        if not result.success and not result.unresolved_blocker:
            result.unresolved_blocker = result.diagnosis or result.exception_message or "Action did not satisfy its execution contract."
        if not result.success:
            result.repair_plan = _default_repair_plan(action, result, context=context)
        return result

    def _collect_validation_results(self, action: dict[str, Any], raw: dict[str, Any]) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        for item in _as_list(raw.get("validation_results")):
            if isinstance(item, dict):
                row = dict(item)
                if row.get("type") == "outcome":
                    row["validation_origin"] = "host"
                collected.append(row)
        validation = raw.get("validation")
        if isinstance(validation, dict):
            collected.append(
                {
                    "name": "technical_validation",
                    "passed": _validation_passed(validation),
                    "errors": list(validation.get("errors") or []),
                    "warnings": list(validation.get("warnings") or []),
                }
            )
        if action.get("validation"):
            collected.append(
                {
                    "name": "declared_action_validation",
                    "passed": _truthy_result(action.get("validation")),
                    "details": action.get("validation"),
                }
            )
        return collected

    @staticmethod
    def _validate_expected_outcomes(
        action: dict[str, Any],
        raw: dict[str, Any],
        supervised: SupervisedActionResult,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for index, expected in enumerate(supervised.expected_outcomes, start=1):
            name = f"expected_outcome_{index}"
            if isinstance(expected, dict):
                path = str(expected.get("path") or "")
                expected_value = expected.get("equals")
                contains = expected.get("contains")
                found, observed = _result_path_state(raw, path) if path else (True, raw)
                passed = True
                if "measure" in expected:
                    from .observation_report import valid_measurement
                    passed = found and valid_measurement(action["type"], expected, observed)
                elif "equals" in expected:
                    # JSON Booleans are distinct from numbers, including inside arrays and objects.
                    passed = found and _outcome_equal(observed, expected_value)
                elif "approx" in expected:
                    def approximately(actual, wanted):
                        if isinstance(wanted,list):
                            return bool(wanted) and isinstance(actual,(list,tuple)) and len(actual) == len(wanted) and all(approximately(a,b) for a,b in zip(actual,wanted))
                        try:
                            tolerance = expected.get("tolerance", 1e-6)
                            if any(type(v) not in (int, float) or not math.isfinite(v)
                                   for v in (actual, wanted, tolerance)):
                                return False
                            return math.isclose(actual, wanted, rel_tol=0, abs_tol=tolerance)
                        except (TypeError,ValueError,OverflowError):
                            return False
                    from tech_connector.game_engine.integration.dcc_operation_service import normalize_inspection_expected
                    try:
                        wanted = normalize_inspection_expected(expected["approx"], expected.get("normalize_expected") or "")
                        passed = found and approximately(observed,wanted)
                    except (ValueError, TypeError):
                        passed = False
                elif contains is not None:
                    if isinstance(observed, dict):
                        passed = found and isinstance(contains, str) and contains in observed
                    elif isinstance(observed, (list, tuple)):
                        passed = found and any(_outcome_equal(item, contains) for item in observed)
                    else:
                        passed = found and isinstance(observed, str) and isinstance(contains, str) and contains in observed
                elif "exists" in expected:
                    passed = found is bool(expected.get("exists"))
                elif "truthy" in expected:
                    expected_truth = bool(expected.get("truthy"))
                    passed = found and bool(observed) is expected_truth
                else:
                    passed = False
                results.append(
                    {
                        "name": str(expected.get("name") or name),
                        "type": "outcome",
                        "passed": bool(passed),
                        "expected": expected,
                        "observed": observed,
                    }
                )
            else:
                text = _text_from(expected)
                haystack = " ".join(_text_from(value) for value in [raw.get("stdout"), raw.get("output"), raw.get("result"), raw.get("structured_data")])
                results.append(
                    {
                        "name": name,
                        "type": "outcome",
                        "passed": bool(text.strip()) and text.strip() == haystack.strip(),
                        "expected": expected,
                        "observed": haystack,
                    }
                )
        return results

    def _classify_failure(self, raw: dict[str, Any], result: SupervisedActionResult) -> str:
        if raw.get("requires_reconciliation"):
            return "unverified_mutation"
        if raw.get("requires_confirmation") or raw.get("status") == "confirmation_required":
            return FAILURE_CONFIRMATION
        nested_error_text = _collect_error_text(raw)
        validation_failures = [item for item in result.validation_results if not _validation_passed(item)]
        if validation_failures:
            if any(item.get("type") == "outcome" for item in validation_failures):
                return FAILURE_OUTCOME
            return FAILURE_VALIDATION
        explicit_error = bool(
            result.exception_type
            or result.exception_message
            or result.traceback
            or raw.get("error")
            or raw.get("errors")
        )
        if (
            result.success
            and not explicit_error
            and not _contains_failure_text(result.stderr)
            and not nested_error_text
        ):
            return ""
        text = " ".join(
            [
                result.stderr,
                nested_error_text,
                result.exception_type,
                result.exception_message,
                result.traceback,
                _text_from(raw.get("error")),
                _text_from(raw.get("status")),
            ]
        ).lower()
        if any(term in text for term in ("no object matches name", "missing maya object", "missing maya object(s)", "object does not exist", "could not find object")):
            return FAILURE_EXECUTION
        if re.search(r"\b(permission(?:error)?|access denied|operation denied)\b", text):
            return FAILURE_PERMISSION
        if any(
            term in text
            for term in (
                "not connected",
                "connection refused",
                "connection reset",
                "bridge not",
                "bridge unavailable",
                "no dcc",
                "no unreal",
                "no maya",
                "no host session",
                "host unavailable",
                "host is unavailable",
                "execution environment unavailable",
                "environment is unavailable",
            )
        ):
            return FAILURE_ENVIRONMENT
        if any(
            term in text
            for term in (
                "dependency",
                "importerror",
                "modulenotfound",
                "module not found",
                "no module named",
                "package is not installed",
            )
        ):
            return FAILURE_DEPENDENCY
        if raw.get("retryable") is False or raw.get("status") in {"capability_gap", "missing_slots"}:
            return FAILURE_NON_RETRYABLE
        if not result.success or explicit_error:
            return FAILURE_EXECUTION
        if _contains_failure_text(result.stderr):
            return FAILURE_EXECUTION
        return ""

    def _is_retryable(self, action: dict[str, Any], raw: dict[str, Any], result: SupervisedActionResult) -> bool:
        if raw.get("requires_reconciliation") or result.failure_category in {
            FAILURE_CONFIRMATION, FAILURE_PERMISSION, FAILURE_NON_RETRYABLE
        }:
            return False
        if raw.get("requires_replan") or raw.get("status") == "cancelled":
            return False
        if raw.get("retryable") is not None:
            return raw.get("retryable") is True
        if bool(action.get("destructive") or action.get("requires_confirmation")) and result.retry_count > 0:
            return False
        return result.failure_category in {FAILURE_EXECUTION, FAILURE_VALIDATION, FAILURE_OUTCOME, FAILURE_ENVIRONMENT, FAILURE_DEPENDENCY}

    def _diagnose_failure(self, raw: dict[str, Any], result: SupervisedActionResult) -> str:
        detail = self._failure_detail(raw, result)
        if raw.get("requires_reconciliation") and result.failure_category == "unverified_mutation":
            return detail
        if result.failure_category == FAILURE_CONFIRMATION:
            return "User confirmation is required before this action can continue."
        if result.failure_category == FAILURE_OUTCOME:
            failed = [
                item for item in result.validation_results
                if not _validation_passed(item)
            ]
            names = ", ".join(
                str(item.get("name")) for item in failed if item.get("name")
            )
            observation = next(
                (
                    f" Expected {item.get('expected')!r}; observed {item.get('observed')!r}."
                    for item in failed
                    if item.get("type") == "outcome"
                ),
                "",
            )
            return (
                "The action ran, but the requested outcome was not observed"
                + (f": {names}." if names else ".")
                + observation
            )
        if result.failure_category == FAILURE_VALIDATION:
            failed = [
                item for item in result.validation_results
                if not _validation_passed(item)
            ]
            names = ", ".join(
                str(item.get("name") or "validation") for item in failed
            )
            errors = "; ".join(
                _text_from(error)
                for item in failed
                for error in _as_list(item.get("errors"))
                if _text_from(error)
            )
            suffix = f" Failed checks: {names}." if names else ""
            if errors:
                suffix += f" {errors[:500]}"
            return "The action executed but failed technical validation." + suffix
        if result.failure_category == FAILURE_ENVIRONMENT:
            return self._diagnosis_with_detail(
                "The target application or execution environment is unavailable or returned an environment error.",
                detail,
            )
        if result.failure_category == FAILURE_DEPENDENCY:
            return self._diagnosis_with_detail(
                "A required dependency or import appears to be missing.",
                detail,
            )
        if result.failure_category == FAILURE_PERMISSION:
            return self._diagnosis_with_detail(
                "The action was blocked by a permission or access error.",
                detail,
            )
        return detail or str(raw.get("status") or "")

    @staticmethod
    def _failure_detail(raw: dict[str, Any], result: SupervisedActionResult) -> str:
        """Return concise concrete evidence for a failure diagnosis.

        :param raw: Raw action result.
        :param result: Supervised action result.
        :return: Bounded failure detail.
        """

        # Prefer the original failure over an error added by receipt validation.
        candidates = [
            raw.get("exception_message"),
            raw.get("stderr"),
            result.exception_message,
            result.stderr,
            _collect_error_text(raw),
            _text_from(raw.get("error")),
        ]
        for candidate in candidates:
            lines = [line.strip() for line in str(candidate or "").splitlines() if line.strip()]
            if lines:
                detail = lines[-1]
                if result.exception_type and result.exception_type.casefold() not in detail.casefold():
                    detail = f"{result.exception_type}: {detail}"
                return detail[:500]
        return result.exception_type[:500]

    @staticmethod
    def _diagnosis_with_detail(summary: str, detail: str) -> str:
        """Append non-duplicate evidence to a diagnosis summary.

        :param summary: Human-readable category summary.
        :param detail: Concrete failure evidence.
        :return: Complete diagnosis.
        """

        clean = str(detail or "").strip()
        if not clean or clean.casefold() in summary.casefold():
            return summary
        return f"{summary} Detail: {clean}"

    def _max_retries(self, action: dict[str, Any], handler: ActionHandler, context: ExecutionContext) -> int:
        policy = dict(context.policy.get("retry_limits") or {})
        action_type = str(action.get("type") or "")
        if action.get("max_retries") is not None:
            return max(0, int(action.get("max_retries") or 0))
        if action_type in policy:
            return max(0, int(policy[action_type]))
        if handler.mutability == MUTABILITY_READ_ONLY:
            return int(policy.get("read_only", 1))
        if handler.mutability == MUTABILITY_DCC:
            return int(policy.get("dcc_mutation", 2))
        return int(policy.get("mutation", 1))

    def _model_tiers(self, action: dict[str, Any], context: ExecutionContext) -> list[str]:
        policy = dict(context.policy.get("model_escalation") or {})
        tiers = action.get("model_tiers") or policy.get("tiers") or ["deterministic", "standard", "strong"]
        values = [str(item) for item in _as_list(tiers) if str(item)]
        return values or ["deterministic"]

    def _repairs_per_model_tier(self, action: dict[str, Any], context: ExecutionContext) -> int:
        policy = dict(context.policy.get("model_escalation") or {})
        if action.get("repairs_per_model_tier") is not None:
            return max(0, int(action.get("repairs_per_model_tier") or 0))
        return max(0, int(policy.get("repairs_per_tier", 1)))

    def _should_escalate_model_tier(
        self,
        result: SupervisedActionResult,
        tier_repair_attempts: int,
        repairs_per_tier: int,
    ) -> bool:
        """Escalate immediately for broad/ambiguous failures, otherwise after minor repair budget."""
        major_categories = {FAILURE_OUTCOME, FAILURE_ENVIRONMENT, FAILURE_DEPENDENCY}
        if result.failure_category in major_categories:
            return True
        if result.failure_category in {FAILURE_EXECUTION, FAILURE_VALIDATION} and tier_repair_attempts <= 0:
            return False
        if result.traceback and result.retry_count > 0:
            return True
        failed_validations = [
            item for item in result.validation_results
            if not _validation_passed(item)
        ]
        if len(failed_validations) > 1:
            return True
        return tier_repair_attempts >= repairs_per_tier

    def _escalate_model_tier(
        self,
        action: dict[str, Any],
        result: SupervisedActionResult,
        next_tier: str,
        context: ExecutionContext,
    ) -> dict[str, Any]:
        escalation = {
            "ok": True,
            "summary": f"Escalated repair reasoning to {next_tier}.",
            "model_tier": next_tier,
            "failure_category": result.failure_category,
            "diagnosis": result.diagnosis,
        }
        model_escalation = context.service("model_escalation")
        if model_escalation and hasattr(model_escalation, "escalate_action"):
            custom = model_escalation.escalate_action(action, result.to_dict(), next_tier, context)
            if isinstance(custom, dict):
                # A tier label or a self-reported repair is no proof of progress.
                # Only an accepted delta can change the inputs of the next run.
                escalation.update(custom)
                if (custom.get("ok") is not True or not _infer_action_success(custom)
                        or custom.get("repaired", True) is not True):
                    escalation.pop("action", None)
                    escalation.pop("args", None)
                escalation["model_tier"] = next_tier
        return escalation

    def _apply_repair(self, action: dict[str, Any], repair: dict[str, Any], *, protected=None) -> dict[str, Any]:
        from .task_graph import merge_repair
        patched = merge_repair(action, repair, protected=protected)
        if repair.get("model_tier"):
            patched["execution_model_tier"] = str(repair["model_tier"])
        return patched

    def cancel_execution(self, execution_id: str, reason: str = "Cancelled by user") -> bool:
        record = self._executions.get(execution_id)
        if not record:
            return False
        record["cancel_requested"] = True
        token = record.get("cancellation_token")
        if token is not None and hasattr(token, "cancel"):
            token.cancel(reason)
        return True

    def get_execution_status(self, execution_id: str) -> dict[str, Any]:
        record = self._executions.get(execution_id) or {}
        if not record:
            return {"execution_id": execution_id, "status": "unknown", "events": []}
        report = record.get("report") or {}
        status = report.get("status", "cancelling" if record.get("cancel_requested") else "running")
        return {"execution_id": execution_id, "status": status, "events": record.get("events", [])}

    def get_execution_report(self, execution_id: str) -> dict[str, Any]:
        return (self._executions.get(execution_id) or {}).get("report") or {}

    def _dependency_order(self, graph: dict[str, Any]) -> dict[str, Any]:
        from .task_graph import TaskGraph
        tasks = TaskGraph(graph.get("actions") or [])
        return {"valid": not tasks.errors, "errors": tasks.errors, "order": tasks.order}

    def _overall_status(self, statuses: dict[str, dict[str, Any]], actions: list[dict[str, Any]], context: ExecutionContext) -> str:
        if context.cancellation_token.cancelled:
            return "cancelled"
        if any(v.get("status") == "skipped" for v in statuses.values()):
            return "partial_failure"
        failed_statuses = {"failed", ACTION_STATUS_FAILED, ACTION_STATUS_BLOCKED, ACTION_STATUS_AWAITING_CONFIRMATION, ACTION_STATUS_ROLLED_BACK}
        if any(v.get("status") in failed_statuses for v in statuses.values()):
            return "partial_failure" if any(v.get("status") == "completed" for v in statuses.values()) else "failed"
        return ("completed" if len(statuses) == len(actions) and all(
            v.get("status") in {"completed", ACTION_STATUS_SUCCEEDED} for v in statuses.values()) else "partial")

    def _final_report(
        self,
        execution_id: str,
        plan_id: str,
        graph: dict[str, Any],
        status: str,
        validation: dict[str, Any],
        approval: dict[str, Any],
        results: dict[str, Any],
        *,
        statuses: dict[str, Any] | None = None,
        preflight: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        statuses = statuses or {}
        counts: dict[str, int] = {}
        for item in statuses.values():
            key = item.get("status", "unknown")
            counts[key] = counts.get(key, 0) + 1
        from tech_connector.services.diagnostic_service import log_ui_event
        from .execution_progress import execution_progress, outcome_summary
        from .execution_acceptance import acceptance
        from .execution_diagnostics import capture_event, capturing
        observations, discrepancies, progress = {}, {}, {}
        try:
            progress = execution_progress(graph, results, statuses)
            outcome = outcome_summary(graph, status, progress, observed_states=validation.get("observed_states"))
            outcome["request_evidence"] = validation.get("request_evidence","operation_checks_only")
            if constraints := graph.get("_request_checks"):
                outcome["request_scope"] = {
                    "assignments":sum(len(row["expected"]) for row in constraints),
                    "protected":sum(len(row["preserve"]) + len(row.get("protected_paths",())) for row in constraints),
                    "assignment_only":any(row.get("assignment_scope") for row in constraints),
                }
                if outcome["state"]=="checks_passed" and outcome["request_evidence"]=="constraints_observed":
                    scope = outcome["request_scope"]
                    if scope["assignment_only"]:
                        outcome["summary"] = (f"Verified {scope['assignments']} requested assignment(s) "
                                              f"and {scope['protected']} preservation check(s).")
                    else:
                        outcome["summary"] = "The inspected constraints passed. Other parts of the request may still need verification."
            if outcome["request_evidence"] == "discrepancy":
                outcome.update(state="reconciliation_required",summary=validation["errors"][0])
            if status == "completed" and statuses:
                observations = observed_fields(graph, results, statuses)
            if status in ("failed", "partial_failure"):
                discrepancies = field_discrepancies(graph, results, statuses)
            continuation = _continuation_evidence(execution_id, graph, results, statuses, progress)
            if outcome["request_evidence"] == "discrepancy":
                continuation["requires_reconciliation"] = True
        except Exception as exc:
            # Never lose already dispatched receipts or invite another write
            # because a reader returned a malformed evidence envelope.
            uncertain = any(a.get("requires_approval") and a.get("id") in results
                            for a in graph.get("actions") or [])
            continuation = {"execution_id": execution_id, "requires_reconciliation": uncertain}
            outcome = {"state": "reconciliation_required" if uncertain else "unverified",
                       "summary": "Evidence could not be evaluated. Inspect recorded results before retrying.",
                       "evidence_error": type(exc).__name__}
        if capturing():
            capture_event("graph", execution_id=execution_id, status=status, outcome=outcome["state"],
                          payload={"actions": graph.get("actions") or [],
                                   "request_checks": graph.get("_request_checks") or [],
                                   "receipts": {key: row.get("raw_result") for key, row in results.items()},
                                   "errors": validation.get("errors") or [],
                                   "progress": progress, "outcome": outcome})
        trace = []
        for action in graph.get("actions") or []:
            args = _action_args(action)
            args = args if isinstance(args, dict) else {}
            result = results.get(action["id"], {})
            raw = result.get("raw_result") or {}
            checks = controller_outcomes(result)
            if capturing():
                capture_event("step_result", execution_id=execution_id, action_id=action["id"],
                              elapsed_ms=result.get("elapsed_ms"), retries=result.get("retry_count", 0),
                              status=statuses.get(action["id"], {}).get("status", "not_run"),
                              payload={"checks":checks, "reconciliation":result.get("reconciliation")})
            trace.append({
                "id": action["id"], "type": action["type"], "host": args.get("host") or args.get("server"),
                "operation": args.get("operation") or args.get("tool"),
                "status": statuses.get(action["id"], {}).get("status", "not_run"),
                "failure_category": result.get("failure_category") or raw.get("failure_category"),
                "requires_reconciliation": bool(raw.get("requires_reconciliation")),
                "request_id": raw.get("request_id"), "elapsed_ms": result.get("elapsed_ms"),
                "checks_passed": sum(row.get("passed") is True for row in checks),
                "checks_total": len(checks), "retries": result.get("retry_count", 0),
                "reconciliation_action": (result.get("reconciliation") or {}).get("inspection_action"),
            })
        log_ui_event("execution_validation", execution_id=execution_id, plan_id=plan_id,
                     status=status, outcome=outcome["state"], validation_errors=len(validation.get("errors") or []),
                     binding_failures=[{k: row[k] for k in ("action_id", "category", "next_action")}
                                       for row in validation.get("binding_failures", [])[:20]],
                     action_count=len(trace), actions=trace[:80])
        return {
            "observer_errors": self._executions.get(execution_id, {}).get("observer_errors", []),
            "action_trace": trace,
            "acceptance": acceptance({"status": status, "outcome": outcome, "validation": validation,
                                      "continuation": continuation, "discrepancies": discrepancies},
                                     preview=status == "dry_run"),
            "outcome": outcome,
            "task_progress": progress,
            "observations": observations,
            "discrepancies": discrepancies,
            "continuation": continuation,
            "execution_id": execution_id,
            "plan_id": plan_id,
            "status": status,
            "validation": validation,
            "approval": approval,
            "results": results,
            "action_statuses": statuses,
            "status_counts": counts,
            "preflight": preflight,
            "events": self._executions.get(execution_id, {}).get("events", []),
        }


def _action_args(action: dict[str, Any]) -> dict[str, Any]:
    return action.get("args") or action.get("input") or {}


def _resolve_symbol(action: dict[str, Any], context: ExecutionContext, kind: str = "function") -> dict[str, Any]:
    from tech_connector.services.tool_discovery_service import list_internal_functions, list_ingested_tools
    from tech_connector.models.constants import TOOLS_ROOT

    args = _action_args(action)
    if isinstance(args.get("symbol"), dict):
        symbol = dict(args["symbol"])
        return {"ok": True, "symbol": symbol, "symbol_id": _symbol_id(symbol)}
    query = str(args.get("query") or args.get("name") or "").lower()
    file_hint = str(args.get("file_hint") or "").lower()
    roots = context.roots()
    symbols = list_internal_functions(roots)
    ext_tools = ""
    try:
        settings = getattr(context.app_service, "settings", {}) if context.app_service else {}
        ext_tools = settings.get("external_tools_dir", "") or str(TOOLS_ROOT / "external_tools")
    except Exception:
        ext_tools = ""
    if ext_tools and Path(ext_tools).exists():
        symbols.extend(list_ingested_tools(Path(ext_tools)))
    best = None
    best_score = -1
    for symbol in symbols:
        if kind == "function" and str(symbol.get("kind", "")).lower() != "function":
            continue
        if kind == "class" and str(symbol.get("kind", "")).lower() != "class":
            continue
        text = " ".join([str(symbol.get("name", "")), Path(symbol.get("file_path", "")).name, str(symbol.get("file_path", ""))]).lower()
        score = 0
        if query and query == str(symbol.get("name", "")).lower():
            score += 100
        if query and query in text:
            score += 25
        if file_hint and file_hint in text:
            score += 20
        if score > best_score:
            best_score = score
            best = symbol
    if not best or best_score <= 0:
        return {"ok": False, "error": f"No {kind} matched query {query!r}", "query": query}
    return {"ok": True, "symbol": best, "symbol_id": _symbol_id(best), "score": best_score}


def _symbol_id(symbol: dict[str, Any]) -> str:
    return f"{Path(symbol.get('file_path', '')).as_posix()}::{symbol.get('name')}:{symbol.get('lineno', 0)}"


class InMemoryWorkflowRuntime:
    """Small adapter used by tests and dry execution when no Qt node view exists."""

    def __init__(self, name: str = "action_graph_pipeline", goal: str = "") -> None:
        self.name = name
        self.goal = goal
        self.steps: list[dict[str, Any]] = []
        self.links: list[dict[str, Any]] = []

    def create_node(self, symbol: dict[str, Any], node_name: str = "") -> dict[str, Any]:
        node_id = f"node_{len(self.steps) + 1}"
        step = {
            "node_id": node_id,
            "graph_step_id": node_id,
            "symbol": symbol,
            "params": symbol.get("params") or [],
            "outputs": symbol.get("outputs") or [],
            "literal_values": {},
            "node_name": node_name or symbol.get("name") or node_id,
        }
        self.steps.append(step)
        return step

    def bind_literal(self, node: str, parameter: str, value: Any) -> dict[str, Any]:
        step = self.find_step(node)
        step.setdefault("literal_values", {})[parameter] = value
        return step

    def connect_data(self, source_node: str, source_port: str, target_node: str, target_port: str) -> dict[str, Any]:
        link = {"type": "data", "from": {"node": source_node, "port": source_port}, "to": {"node": target_node, "port": target_port}}
        self.links.append(link)
        return link

    def connect_flow(self, source_node: str, target_node: str) -> dict[str, Any]:
        link = {"type": "flow", "from": source_node, "to": target_node}
        self.links.append(link)
        return link

    def find_step(self, node: str) -> dict[str, Any]:
        for step in self.steps:
            if node in {step.get("node_id"), step.get("node_name"), (step.get("symbol") or {}).get("name")}:
                return step
        raise KeyError(f"Workflow node not found: {node}")

    def validate_graph(self) -> dict[str, Any]:
        node_names = {step.get("node_id") for step in self.steps} | {step.get("node_name") for step in self.steps} | {(step.get("symbol") or {}).get("name") for step in self.steps}
        errors = []
        for link in self.links:
            if link["type"] == "data":
                if link["from"]["node"] not in node_names or link["to"]["node"] not in node_names:
                    errors.append(f"Invalid data link: {link}")
            elif link["type"] == "flow":
                if link["from"] not in node_names or link["to"] not in node_names:
                    errors.append(f"Invalid flow link: {link}")
        return {"valid": not errors, "errors": errors, "node_count": len(self.steps), "link_count": len(self.links)}

    def manifest_data_links(self) -> list[dict[str, str]]:
        index = self._node_index()
        links = []
        for link in self.links:
            if link["type"] != "data":
                continue
            src = index.get(link["from"]["node"])
            dst = index.get(link["to"]["node"])
            if src and dst:
                links.append({"from": f"step{src}.{link['from']['port']}", "to": f"step{dst}.{link['to']['port']}", "type": "data"})
        return links

    def manifest_flow_links(self) -> list[dict[str, str]]:
        index = self._node_index()
        return [{"from": f"step{index[l['from']]}", "to": f"step{index[l['to']]}", "type": "flow"} for l in self.links if l["type"] == "flow" and l["from"] in index and l["to"] in index]

    def ordered_step_data(self) -> list[dict[str, Any]]:
        return self.steps

    def _node_index(self) -> dict[str, int]:
        out = {}
        for idx, step in enumerate(self.steps, 1):
            for key in (step.get("node_id"), step.get("node_name"), (step.get("symbol") or {}).get("name")):
                if key:
                    out[key] = idx
        return out


def _workflow(context: ExecutionContext) -> Any:
    if context.workflow is None:
        context.workflow = InMemoryWorkflowRuntime(goal=context.policy.get("goal", ""))
    return context.workflow


def default_action_handler_registry() -> ActionHandlerRegistry:
    registry = ActionHandlerRegistry()

    registry.register(ActionHandler("search_project", "tech_connector.services.project_search_service", execute_fn=lambda a, c: _handle_search_project(a, c)))
    registry.register(ActionHandler("resolve_symbol", "tech_connector.services.tool_discovery_service", execute_fn=lambda a, c: _resolve_symbol(a, c, "symbol")))
    registry.register(ActionHandler("resolve_function", "tech_connector.services.tool_discovery_service", execute_fn=lambda a, c: _resolve_symbol(a, c, "function")))
    registry.register(ActionHandler("resolve_class", "tech_connector.services.tool_discovery_service", execute_fn=lambda a, c: _resolve_symbol(a, c, "class")))
    registry.register(ActionHandler("open_file", "tech_connector.app.main_window_editor.open_code_file", mutability="local_reversible_mutation", execute_fn=lambda a, c: _handle_open_file(a, c)))
    registry.register(ActionHandler("open_symbol", "tech_connector.app.main_window_editor.open_code_file", mutability="local_reversible_mutation", execute_fn=lambda a, c: _handle_open_symbol(a, c)))
    registry.register(ActionHandler("create_node", "tech_connector.ui.pipeline_node_view.PipelineNodeView.add_pipeline_step", mutability="local_reversible_mutation", execute_fn=lambda a, c: _handle_create_node(a, c)))
    registry.register(ActionHandler("create_pipeline_node", "tech_connector.ui.pipeline_node_view.PipelineNodeView.add_pipeline_step", mutability="local_reversible_mutation", execute_fn=lambda a, c: _handle_create_node(a, c)))
    registry.register(ActionHandler("bind_literal", "tech_connector.ui.pipeline_node_view.PipelineNodeView.set_literal_value", mutability="local_reversible_mutation", execute_fn=lambda a, c: _handle_bind_literal(a, c)))
    registry.register(ActionHandler("connect_data", "tech_connector.ui.pipeline_node_view.PipelineGraphLink", mutability="local_reversible_mutation", execute_fn=lambda a, c: _handle_connect_data(a, c)))
    registry.register(ActionHandler("connect_flow", "tech_connector.ui.pipeline_node_view.PipelineGraphLink", mutability="local_reversible_mutation", execute_fn=lambda a, c: _handle_connect_flow(a, c)))
    registry.register(ActionHandler("validate_graph", "tech_connector.ui.pipeline_node_view manifest validation", execute_fn=lambda a, c: _workflow(c).validate_graph()))
    registry.register(ActionHandler("validate_workflow", "tech_connector.ui.pipeline_node_view manifest validation", execute_fn=lambda a, c: _workflow(c).validate_graph()))
    registry.register(ActionHandler("generate_python", "tech_connector.services.workflow_codegen_service.generate_pipeline_code_from_graph", execute_fn=lambda a, c: _handle_generate_python(a, c)))
    registry.register(ActionHandler("generate_workflow_code", "tech_connector.services.workflow_codegen_service.generate_pipeline_code_from_graph", execute_fn=lambda a, c: _handle_generate_python(a, c)))
    registry.register(ActionHandler("index_project", "tech_connector.services.application_service.ApplicationService.build_index", mutability="persistent_local_mutation", execute_fn=lambda a, c: _handle_index_project(a, c)))
    registry.register(ActionHandler("rebuild_index", "tech_connector.services.application_service.ApplicationService.build_index", mutability="persistent_local_mutation", execute_fn=lambda a, c: _handle_index_project(a, c)))
    registry.register(ActionHandler("rebuild_project_index", "tech_connector.services.application_service.ApplicationService.build_index", mutability="persistent_local_mutation", execute_fn=lambda a, c: _handle_index_project(a, c)))
    registry.register(ActionHandler("github_search", "tech_connector.ui.unreal_editor_dialogs.SearchWorker/GitHub API", execute_fn=lambda a, c: _handle_github_search(a, c)))
    registry.register(ActionHandler("github_ingest", "tech_connector.services.github_ingest_service.download_and_extract_repo", mutability="external_mutation", execute_fn=lambda a, c: _handle_github_ingest(a, c)))
    registry.register(ActionHandler("index_repository", "tech_connector.services.tool_discovery_service.list_ingested_tools", mutability="persistent_local_mutation", execute_fn=lambda a, c: _handle_index_repository(a, c)))
    registry.register(ActionHandler("index_ingested_repository", "tech_connector.services.tool_discovery_service.list_ingested_tools", mutability="persistent_local_mutation", execute_fn=lambda a, c: _handle_index_repository(a, c)))
    registry.register(ActionHandler("resolve_dcc_capability", "tech_connector.services.project_intelligence_service/unreal capability services", execute_fn=lambda a, c: _handle_resolve_dcc_capability(a, c)))
    registry.register(ActionHandler("validate_dcc_call", "tech_connector.services.project_intelligence_service/unreal capability services", execute_fn=lambda a, c: _handle_validate_dcc_call(a, c)))
    registry.register(ActionHandler("query_dcc", "tech_connector.game_engine.integration.dcc_execution_service", execute_fn=lambda a, c: _handle_execute_dcc(a, c, force_query=True)))
    registry.register(ActionHandler("execute_dcc", "tech_connector.game_engine.integration.dcc_execution_service", mutability="dcc_mutation", execute_fn=lambda a, c: _handle_execute_dcc(a, c)))
    registry.register(ActionHandler("execute_dcc_capability", "tech_connector.services.project_intelligence_service/unreal capability services", mutability="dcc_mutation", execute_fn=lambda a, c: _handle_execute_dcc_capability(a, c)))
    registry.register(ActionHandler("execute_unreal_python", "tech_connector.bridges.unreal.unreal_bridge.execute_python", mutability="dcc_mutation", execute_fn=lambda a, c: _handle_execute_unreal_python(a, c)))
    mcp_schema = {
        "type": "object",
        "required": ["server"],
        "properties": {
            "server": {"type": "string"},
            "tool": {"type": "string"},
            "arguments": {"type": "object"},
            "timeout": {"type": "number", "minimum": 1, "maximum": 300},
        },
        "additionalProperties": False,
    }
    registry.register(ActionHandler(
        "mcp_list_tools",
        "tech_connector.services.native_mcp_client_service.NativeMcpClientService",
        input_schema=mcp_schema,
        execute_fn=lambda a, c: _handle_mcp_list_tools(a, c),
    ))
    registry.register(ActionHandler(
        "mcp_read_tool",
        "tech_connector.services.native_mcp_client_service.NativeMcpClientService",
        input_schema={**mcp_schema, "required": ["server", "tool"]},
        execute_fn=lambda a, c: _handle_mcp_read_tool(a, c),
    ))
    registry.register(ActionHandler(
        "mcp_call_tool",
        "tech_connector.services.native_mcp_client_service.NativeMcpClientService",
        mutability="external_mutation",
        approval_policy="explicit",
        input_schema={**mcp_schema, "required": ["server", "tool"]},
        execute_fn=lambda a, c: _handle_mcp_call_tool(a, c),
    ))
    registry.register(ActionHandler("execute_workflow", "generated workflow callable", mutability="dcc_mutation", execute_fn=lambda a, c: {"ok": False, "error": "execute_workflow requires a registered workflow runner adapter"}))
    registry.register(ActionHandler("asset_source_search", "tech_connector.services.external_asset_acquisition_service", execute_fn=lambda a, c: _handle_asset_source_search(a, c)))
    registry.register(ActionHandler("download_or_ingest_asset", "tech_connector.services.external_asset_acquisition_service", mutability="external_mutation", execute_fn=lambda a, c: _handle_download_or_ingest_asset(a, c)))
    return registry


def _search_scoped_files(args, context, query, roots):
    """Resolve the entire reviewed set before reading any source. Never widen a failed lookup."""
    from tech_connector.services.prompt.context_candidates import (
        _project_evidence_path, _read_project_source, _relevant_evidence,
    )

    scope = args.get("scope")
    single, many = args.get("target_file"), args.get("target_files")
    if scope in ("active", "active_file", "current_file") and not single:
        single = context.active_file
    if scope == "selected_files" or many is not None:
        if (single or scope == "exact_file" or not isinstance(many, (tuple, list)) or not many):
            return {"ok": False, "error": "The selected file list is missing or ambiguous."}
        targets = list(many)
    else:
        targets = [single]
    paths = []
    for name in targets:
        path = _project_evidence_path(name, roots) if isinstance(name, str) and name.strip() else None
        if not path or path in paths:
            return {"ok": False, "error": "Each selected file must resolve uniquely inside this project."}
        paths.append(path)
    editor = context.service("active_editor") or {}
    active = _project_evidence_path(editor.get("path"), roots)
    sections = []
    coverage = []
    for path in paths:
        use_editor = path == active and "buffer_text" in editor
        try:
            if use_editor:
                if editor.get("buffer_truncated"):
                    return {"ok": False, "error": "The selected editor snapshot is incomplete."}
                source = editor["buffer_text"]
            else:
                source = _read_project_source(path)
                if not source and path.stat().st_size:
                    return {"ok": False, "error": f"Cannot inspect the complete text of {path.name}."}
            if not isinstance(source, str):
                raise ValueError("Invalid text snapshot")
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": f"Cannot inspect {path.name} ({type(exc).__name__})."}
        text, extent = _relevant_evidence(source, query, cursor=editor.get("cursor_line") if use_editor else None)
        coverage.append({"path": str(path), "source": "editor" if use_editor else "disk", **extent})
        sections.append(f"File: {path}\n{text}")
    evidence = "\n\n".join(sections)
    return {"ok": True, "query": query, "evidence": evidence, "answer": evidence,
            "files": coverage, "truncated": any(item["truncated"] for item in coverage)}


def _handle_search_project(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    from tech_connector.services.project_search_service import gather_project_search_context, build_deterministic_project_search_answer
    args = _action_args(action)
    query = str(args.get("query") or "")
    # An explicit project is a boundary even when the service also indexes other projects.
    roots = list(context.project_roots or ())
    if context.project_root and context.project_root not in roots:
        roots.insert(0, context.project_root)
    if not roots:
        roots = context.roots()
    if (args.get("scope") in ("exact_file", "selected_files", "active", "active_file", "current_file")
            or args.get("target_file") or args.get("target_files") is not None):
        return _search_scoped_files(args, context, query, roots)
    evidence = gather_project_search_context(
        query, active_path=context.active_file, limit=int(args.get("limit") or 80),
        requested_project_roots=roots or None,
    )
    return {"ok": True, "query": query, "evidence": evidence, "answer": build_deterministic_project_search_answer(query, context.active_file, evidence)}


def _handle_open_file(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    args = _action_args(action)
    path = args.get("path") or args.get("query")
    if context.dry_run:
        return {"ok": True, "dry_run": True, "path": path}
    if context.window is None and context.policy.get("defer_editor_navigation"):
        return {"ok":True,"path":str(path),"ui_action":{"type":"open_file","path":str(path),"line":1}}
    if context.window and hasattr(context.window, "open_code_file"):
        context.window.open_code_file(str(path))
        return {"ok": True, "path": str(path)}
    return {"ok": False, "error": "No editor adapter/window is available to open files.", "path": path}


def _handle_open_symbol(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    args = _action_args(action)
    symbol = args.get("symbol")
    if not symbol:
        resolved = _resolve_symbol(action, context, "symbol")
        if not resolved.get("ok"):
            return resolved
        symbol = resolved["symbol"]
    path = symbol.get("file_path")
    line = int(symbol.get("lineno") or symbol.get("start_line") or 1)
    if context.dry_run:
        return {"ok": True, "dry_run": True, "path": path, "line": line, "symbol": symbol}
    if context.window is None and context.policy.get("defer_editor_navigation"):
        return {"ok":True,"path":path,"line":line,"symbol":symbol,"ui_action":{"type":"open_file","path":path,"line":line}}
    if context.window and hasattr(context.window, "_open_or_focus_file_at_line"):
        context.window._open_or_focus_file_at_line(path, line)
        return {"ok": True, "path": path, "line": line, "symbol": symbol}
    if context.window and hasattr(context.window, "open_code_file"):
        context.window.open_code_file(path)
        return {"ok": True, "path": path, "line": line, "symbol": symbol}
    return {"ok": False, "error": "No symbol navigation adapter/window is available.", "path": path, "line": line}


def _handle_create_node(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    args = _action_args(action)
    symbol = args.get("symbol")
    if not symbol and args.get("symbol_id"):
        return {"ok": False, "error": "symbol_id lookup requires a symbol registry adapter"}
    if not symbol:
        resolved = _resolve_symbol({"args": {"query": args.get("node") or args.get("query")}}, context, "function")
        if not resolved.get("ok"):
            return resolved
        symbol = resolved["symbol"]
    step = _workflow(context).create_node(symbol, args.get("node") or symbol.get("name") or "")
    return {"ok": True, "node_id": step.get("node_id") or step.get("graph_step_id"), "node": step.get("node_name"), "step": step, "symbol": symbol}


def _handle_bind_literal(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    args = _action_args(action)
    step = _workflow(context).bind_literal(args.get("node"), args.get("parameter"), args.get("value"))
    return {"ok": True, "node_id": step.get("node_id") or step.get("graph_step_id"), "parameter": args.get("parameter"), "value": args.get("value")}


def _handle_connect_data(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    args = _action_args(action)
    src = args.get("from") or {}
    dst = args.get("to") or {}
    link = _workflow(context).connect_data(src.get("node"), src.get("port"), dst.get("node"), dst.get("port"))
    return {"ok": True, "link": link}


def _handle_connect_flow(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    args = _action_args(action)
    link = _workflow(context).connect_flow(args.get("from"), args.get("to"))
    return {"ok": True, "link": link}


def _handle_generate_python(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    from tech_connector.services.workflow_codegen_service import generate_pipeline_code_from_graph
    workflow = _workflow(context)
    args = _action_args(action)
    name = args.get("name") or getattr(workflow, "name", "action_graph_pipeline")
    goal = args.get("goal") or getattr(workflow, "goal", context.policy.get("goal", ""))
    code = generate_pipeline_code_from_graph(name, goal, workflow.steps, view=workflow)
    return {"ok": True, "code": code, "line_count": len(code.splitlines())}


def _handle_index_project(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    args = _action_args(action)
    full = bool(args.get("full") or action.get("type") in {"rebuild_index", "rebuild_project_index"})
    if context.dry_run:
        return {"ok": True, "dry_run": True, "roots": context.roots(), "full": full}
    if context.app_service and hasattr(context.app_service, "build_index"):
        try:
            worker = context.app_service.build_index(full=full)
        except TypeError:
            worker = context.app_service.build_index()
        return {"ok": True, "worker": repr(worker), "roots": context.roots(), "full": full}
    return {"ok": False, "error": "No ApplicationService is available for project indexing."}


def _handle_github_search(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    args = _action_args(action)
    query = args.get("query") or args.get("request") or ""
    review_limit = max(3, min(5, int(args.get("limit") or context.policy.get("github_review_limit") or 5)))
    automated = bool(args.get("auto_select") or context.policy.get("auto_select_github_candidate"))
    if args.get("fallback_only") and _internal_search_has_match(args.get("internal_search_result")):
        return {
            "ok": True,
            "status": "skipped_internal_match_found",
            "query": query,
            "requires_confirmation": False,
            "candidate_repos": [],
            "message": "Internal project search found candidate evidence, so GitHub review was not opened.",
        }
    if context.dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "query": query,
            "requires_confirmation": not automated,
            "review_limit": review_limit,
        }
    if context.window is not None and hasattr(context.window, "trigger_web_import"):
        try:
            context.window.trigger_web_import(
                initial_query=str(query),
                workflow_goal=str(context.policy.get("original_prompt") or query),
                auto_search=True,
                auto_select_after_search=automated,
            )
            return {
                "ok": True,
                "status": "review_window_opened",
                "query": query,
                "requires_confirmation": not automated,
                "review_limit": review_limit,
                "ui": "WebImportDialog",
            }
        except Exception as exc:
            return {"ok": False, "error": f"Could not open GitHub review window: {exc}", "query": query}
    search_service = context.service("github_search")
    if search_service and hasattr(search_service, "search"):
        raw_results = list(search_service.search(query) or [])
        candidates = _github_review_candidates(raw_results, limit=review_limit)
        return {
            "ok": True,
            "query": query,
            "results": candidates,
            "candidate_repos": candidates,
            "requires_confirmation": not automated,
            "next_action": "open_github_candidate_review" if not automated else "auto_select_candidate_then_ingest",
            "selected_repo": candidates[0] if automated and candidates else None,
        }
    return {
        "ok": True,
        "query": query,
        "results": [],
        "candidate_repos": [],
        "requires_confirmation": True,
        "next_action": "open_web_github_import",
        "ui": "WebImportDialog",
        "message": "Open the Web / GitHub Import window to review the top 3-5 repository matches before ingestion.",
    }


def _internal_search_has_match(result: Any) -> bool:
    if not isinstance(result, dict) or not result.get("ok", True):
        return False
    evidence = result.get("evidence")
    if isinstance(evidence, dict):
        for value in evidence.values():
            if isinstance(value, (list, tuple, set)) and value:
                return True
            if isinstance(value, dict) and value:
                return True
            if isinstance(value, str) and value.strip():
                return True
        return False
    if isinstance(evidence, (list, tuple, set)):
        return bool(evidence)
    if isinstance(evidence, str):
        return bool(evidence.strip())
    answer = str(result.get("answer") or "").lower()
    if answer and not any(marker in answer for marker in ("could not find", "no match", "no indexed", "no functions")):
        return True
    return False


def _github_review_candidates(results: list[Any], *, limit: int = 5) -> list[dict[str, Any]]:
    from tech_connector.services.external_tool_service import rank_github_candidate_repos

    candidates: list[dict[str, Any]] = []
    for raw in results:
        item = dict(raw or {})
        url = item.get("html_url") or item.get("url") or ""
        name = item.get("name") or item.get("full_name") or url
        if not name and not url:
            continue
        candidates.append(
            {
                "name": name,
                "description": item.get("description") or "",
                "stars": int(item.get("stars") or item.get("stargazers_count") or 0),
                "html_url": url,
                "language": item.get("language") or "",
                "license": item.get("license") or {},
                "size": int(item.get("size") or 0),
                "archived": bool(item.get("archived", False)),
                "updated_at": item.get("updated_at") or "",
            }
        )
    return rank_github_candidate_repos(candidates, limit=limit)


def _handle_github_ingest(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    from tech_connector.services.github_ingest_service import download_and_extract_repo, parse_github_repo_reference
    from tech_connector.services.external_tool_service import analyze_installed_tool, verify_external_tool_for_pipeline
    from tech_connector.services.tool_discovery_service import list_ingested_tools
    args = _action_args(action)
    repo_url = args.get("url") or args.get("repo")
    if not repo_url:
        return {"ok": False, "error": "github_ingest requires repo or url."}
    if context.dry_run:
        return {"ok": True, "dry_run": True, "repo": repo_url}
    ref = parse_github_repo_reference(str(repo_url))
    target_parent = Path(args.get("target_parent") or context.policy.get("external_tools_dir") or (Path(context.project_root or ".") / "external_tools"))
    path = download_and_extract_repo(ref.repo, str(repo_url), target_parent)
    symbols = list_ingested_tools(Path(path))
    manifest = analyze_installed_tool(Path(path), {"full_name": ref.full_name, "html_url": ref.clean_url})
    goal = str(
        args.get("goal")
        or args.get("query")
        or args.get("prompt")
        or context.policy.get("original_prompt")
        or context.policy.get("prompt")
        or repo_url
    )
    verification = verify_external_tool_for_pipeline(
        Path(path),
        goal,
        symbols=symbols,
        repo_info={"full_name": ref.full_name, "html_url": ref.clean_url},
        host=str(args.get("host") or context.current_dcc_host or context.policy.get("host") or ""),
    )
    registered = _register_ingested_repository(Path(path), context, repo_name=ref.repo, repo_url=ref.clean_url, symbols=symbols)
    return {
        "ok": True,
        "repository_root": str(path),
        "repo": ref.full_name,
        "requested_ref": ref.ref or "",
        "requested_ref_kind": ref.ref_kind,
        "execution_ready": False,
        "external_tools_dir": str(target_parent),
        "symbol_count": len(symbols),
        "registered_capability_ids": registered,
        "tool_manifest": manifest,
        "pipeline_import_verification": verification,
        "pipeline_import_candidates": verification.get("candidates", []),
        "requires_user_selection": verification.get("requires_user_selection", True),
    }


def _handle_index_repository(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    from tech_connector.services.external_tool_service import verify_external_tool_for_pipeline
    from tech_connector.services.tool_discovery_service import list_ingested_tools
    args = _action_args(action)
    repo_root = args.get("repository_root") or args.get("path") or args.get("source")
    if isinstance(repo_root, dict):
        repo_root = repo_root.get("repository_root") or repo_root.get("path")
    if not repo_root:
        return {"ok": False, "error": "index_repository requires repository_root/path."}
    symbols = list_ingested_tools(Path(repo_root))
    goal = str(
        args.get("goal")
        or args.get("query")
        or args.get("prompt")
        or context.policy.get("original_prompt")
        or context.policy.get("prompt")
        or Path(repo_root).name
    )
    verification = verify_external_tool_for_pipeline(
        Path(repo_root),
        goal,
        symbols=symbols,
        repo_info={"full_name": str(args.get("repo_name") or Path(repo_root).name), "html_url": str(args.get("repo_url") or args.get("url") or "")},
        host=str(args.get("host") or context.current_dcc_host or context.policy.get("host") or ""),
    )
    registered = _register_ingested_repository(
        Path(repo_root),
        context,
        repo_name=str(args.get("repo_name") or Path(repo_root).name),
        repo_url=str(args.get("repo_url") or args.get("url") or ""),
        symbols=symbols,
    )
    return {
        "ok": True,
        "repository_root": str(repo_root),
        "symbol_count": len(symbols),
        "symbols": symbols[:50],
        "registered_capability_ids": registered,
        "pipeline_import_verification": verification,
        "pipeline_import_candidates": verification.get("candidates", []),
        "requires_user_selection": verification.get("requires_user_selection", True),
    }


def _register_ingested_repository(
    repo_root: Path,
    context: ExecutionContext,
    *,
    repo_name: str = "",
    repo_url: str = "",
    symbols: list[dict[str, Any]] | None = None,
) -> list[str]:
    from tech_connector.services.external_symbol_grounding_service import grounded_external_symbols
    symbols, _rejected = grounded_external_symbols(repo_root, list(symbols or []))
    if not symbols:
        return []
    registry = context.service("capability_registry")
    if registry is None:
        registry_path = context.policy.get("capability_registry_path")
        if not registry_path and context.project_root:
            from tech_connector.models.constants import capability_registry_path

            registry_path = str(capability_registry_path(context.project_root))
        if registry_path:
            try:
                from tech_connector.services.capability_registry import CapabilityRegistry

                registry = CapabilityRegistry(Path(str(registry_path)))
            except Exception:
                registry = None
    if registry is None or not hasattr(registry, "register_ingested_tool"):
        return []
    try:
        entries = registry.register_ingested_tool(
            repo_name=repo_name or repo_root.name,
            repo_url=repo_url,
            local_dir=repo_root,
            symbols=symbols,
            notes="Registered from ActionGraph GitHub ingestion.",
        )
        if hasattr(registry, "save"):
            registry.save()
        return [str(entry.id) for entry in entries]
    except Exception:
        return []


def _handle_resolve_dcc_capability(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    args = _action_args(action)
    request = args.get("request") or args.get("query") or ""
    host = str(args.get("host") or context.current_dcc_host or "").strip().casefold()
    if host:
        from tech_connector.services.host_mcp_facade_service import HostMcpFacade

        result = HostMcpFacade(host).resolve_api_request(str(request))
        return {
            "ok": result.get("ok") is True,
            "status": "resolved" if result.get("ok") is True else "unresolved",
            "host": host,
            "result": result,
            "requires_replan": True,
            "next_tool": f"{host.replace('3dsmax', 'max').replace('_', '')}_api_gateway",
        }
    service = context.service("project_intelligence")
    if service and hasattr(service, "resolve_unreal_capability"):
        result = service.resolve_unreal_capability(request)
    else:
        from tech_connector.services.unreal.capability_graph_service import resolve_unreal_capability
        result = resolve_unreal_capability(str(request), context.project_root or ".")
    resolved = isinstance(result, dict) and bool(result.get("resolution")) and result.get("success") is not False
    return {"ok": resolved, "status": "resolved" if resolved else "unresolved", "result": result}


def _handle_validate_dcc_call(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    args = _action_args(action)
    name = args.get("name") or args.get("request") or ""
    payload = args.get("payload") or {}
    service = context.service("project_intelligence")
    if service and hasattr(service, "validate_unreal_capability"):
        result = service.validate_unreal_capability(name, payload)
        return {"ok": bool(result), "result": result}
    from tech_connector.services.unreal.capability_graph_service import validate_unreal_graph_call
    result = validate_unreal_graph_call(str(name), payload, context.project_root or ".")
    return {"ok": bool(result.get("valid")), "result": result}


def _dcc_plan(plan, default_host=""):
    """Resolve aliases once so all reviewers, inspections and writers see the same target."""
    from .task_graph import same_value

    graph = normalize_action_graph(plan)
    originals = plan.get("actions") or [] if isinstance(plan, dict) else plan.actions
    for original, action in zip(originals, graph["actions"]):
        if action["type"] not in {"execute_dcc", "query_dcc"}:
            continue
        args = action["args"]
        if not isinstance(args, dict):
            raise ValueError(f"{action['id']}: DCC arguments must be an object.")
        if isinstance(original, dict):
            for alias in ("args", "input", "payload", "arguments"):
                if original.get(alias) is not None and not same_value(original[alias], args):
                    raise ValueError(f"{action['id']}: conflicting DCC argument envelopes.")
        normalized = _dcc_inputs(args, default_host)
        for alias in ("arguments", "payload"):
            action.pop(alias, None)
        action["args"] = action["input"] = normalized
    return graph


def _dcc_inputs(args, default_host):
    from .task_graph import same_value

    contract = args.get("operation_contract") or {}
    if not isinstance(contract, dict):
        raise ValueError("DCC operation contract must be an object.")
    execution = args.get("execution_context") or contract.get("execution_context") or {}
    if not isinstance(execution, dict):
        raise ValueError("DCC execution context must be an object.")
    host = str(args.get("host") or execution.get("host") or contract.get("execution_host")
               or contract.get("host") or default_host).strip().lower()
    operation = str(args.get("operation") or args.get("target_identifier") or contract.get("capability")
                    or contract.get("operation") or "").strip()
    params = args.get("params", args.get("payload", {}))
    if not isinstance(params, dict):
        raise ValueError("DCC parameters must be an object.")
    if "payload" in args and not same_value(params, args["payload"]):
        raise ValueError("Conflicting DCC params and payload.")
    params = dict(params)
    if args.get("code") is not None:
        if "code" in params and not same_value(params["code"], args["code"]):
            raise ValueError("Conflicting DCC script inputs.")
        params["code"] = args["code"]
    if not operation and params.get("code") and host in {"maya", "blender", "houdini"}:
        operation = "script.run"
    resolved = dict(args, host=host, operation=operation)
    if params or "payload" in args or "params" in args:
        resolved["params"] = params
    resolved.pop("payload", None)
    resolved.pop("code", None)
    return resolved


def _bind_dcc_action(action, default_host="", *, force_query=False, dispatch=False):
    """Resolve the same host, callable and argument contract for review and dispatch."""
    from tech_connector.game_engine.integration.dcc_operation_service import (
        registered_dcc_operation, validate_dcc_operation_arguments,
    )

    args = _action_args(action)
    if not isinstance(args, dict):
        return "", "", "", {}, None, ["DCC arguments must be an object."]
    try:
        args = _dcc_inputs(args, default_host)
    except ValueError as exc:
        return args.get("host"), args.get("operation"), "", {}, None, [str(exc)]
    contract = args.get("operation_contract") or {}
    host, operation = args["host"], args["operation"]
    requested = str(args.get("callable") or args.get("callable_name") or contract.get("callable") or "").strip()
    params = args.get("params", {})
    registered = registered_dcc_operation(host, operation)
    query = force_query or action.get("type") == "query_dcc" or str(args.get("operation_mode") or "").lower() == "query"
    if registered is None and host and operation and requested and contract:
        from tech_connector.game_engine.integration.operation_contract_service import operation_contracts
        # Compiled pipelines can reference additional host-specific registered adapters.
        bound = next((row for row in operation_contracts(host=host)
                      if row.operation == operation and row.callable == requested and row.executable), None)
        if bound:
            findings = [f"Missing required parameter: {key}" for key in bound.required if key not in params]
            findings += [f"Unexpected parameter: {key}" for key in params.keys() - set(bound.required) - set(bound.optional)]
            if query and bound.mutates_project:
                findings.append("A read-only action cannot execute a mutating operation.")
            return host, operation, requested, params, bound, findings
    findings = validate_dcc_operation_arguments(
        host, operation, params, explicit_target=action.get("source") == "canonical_prompt_plan",
        allow_result_references=not dispatch,
    )
    if registered and requested and requested != registered.function:
        findings.append(f"The requested callable does not match {host}:{operation}.")
    if query and (operation == "native_api.transaction" or registered and registered.mutates_project):
        findings.append("A read-only action cannot execute a mutating operation.")
    return host, operation, requested, params, registered, findings


def _synchronous_dcc_receipt(host, operation, value, *, verified=True, mutating=True, **metadata):
    """Use one completion contract for synchronous dispatches we control.

    Do not infer completion for MCP, pending work or other external receipts.
    Outcome checks on the returned value are still performed by the controller.
    """
    from .execution_contracts import result_problem
    problem = result_problem(value, mutating=mutating)
    if verified is not True or value is None or (mutating and (value is False or value == {})):
        problem = problem or "No confirmed result for the dispatched operation."
    return {"ok": not problem, "status": "failed" if problem else "completed",
            **({"error":problem, "requires_reconciliation":mutating} if problem else {}),
            "host": host, "operation": operation, "result": value, **metadata}


def _handle_execute_dcc(
    action: dict[str, Any],
    context: ExecutionContext,
    *,
    force_query: bool = False,
) -> dict[str, Any]:
    """Execute a generic ActionGraph DCC operation through the canonical DCC layer."""
    try:
        from reasoning_runtime.engine.request_context import RequestContext
    except Exception:
        @dataclass(frozen=True)
        class RequestContext:  # type: ignore[no-redef]
            text: str
            current_file_path: str = ""
            project_roots: tuple[str, ...] = ()
            extras: dict[str, Any] = field(default_factory=dict)

    from tech_connector.game_engine.integration.dcc_execution_service import build_dcc_execution_request, default_dcc_execution_adapters

    args = _action_args(action)
    host, operation, callable_name, params, binding, parameter_errors = _bind_dcc_action(
        action, context.current_dcc_host, force_query=force_query, dispatch=True,
    )
    if parameter_errors:
        if host and operation and binding is None and operation != "native_api.transaction":
            from tech_connector.game_engine.integration.dcc_operation_service import (
                build_dcc_capability_gap_plan, registered_dcc_operation,
            )
            if registered_dcc_operation(host, operation) is None:
                gap = build_dcc_capability_gap_plan(
                    host, operation, original_request=str(context.policy.get("original_prompt") or ""),
                )
                return {"ok": False, "status": "capability_gap", "error": gap["block_reason"],
                        "capability_gap": gap, "validation_findings": parameter_errors, "requires_replan": True}
        return {"ok": False, "status": "validation_failed", "retryable": False, "error": "; ".join(parameter_errors)}
    operation_contract = dict(args.get("operation_contract") or {})
    execution_context = dict(args.get("execution_context") or operation_contract.get("execution_context") or {})
    query_only = force_query or str(args.get("operation_mode") or "").lower() == "query"
    if binding is not None:
        operation_contract["mutates_project"] = binding.mutates_project

    settings = (getattr(context.app_service, "settings", {}) if context.app_service is not None
                else context.policy.get("settings") or {})
    if host == "tech_connector" and operation.startswith("editor."):
        return _dispatch_editor_operation(
            context, host, operation, params,
            query_only=query_only,
            receipt_for=_synchronous_dcc_receipt,
        )
    if operation == "native_api.transaction":
        return _dispatch_native_transaction(
            context, args, host, params,
            query_only=query_only,
            settings=settings,
        )
    try:
        from tech_connector.services.dcc_transport_service import (
            dcc_transport_preference,
            external_mcp_providers,
        )

        transport_preference = dcc_transport_preference(settings, host)
    except Exception:
        transport_preference = "auto"
        external_mcp_providers = None

    if transport_preference.startswith("mcp:"):
        return _dispatch_external_mcp(
            context, args, host, operation, callable_name, params,
            query_only=query_only,
            settings=settings,
            transport_preference=transport_preference,
            external_mcp_providers=external_mcp_providers,
        )

    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
    registered = dcc_operation_registry(host).get(operation)
    if registered is not None:
        if query_only and registered.mutates_project:
            return {"ok":False,"error":"A mutating DCC operation cannot run through the read-only query action."}
    # Callable identity is evidence for binding, never a transport selector.
    pipeline_route = bool(args.get("operation_contract")) or host in (context.policy.get("dcc_session_ports") or {})
    if registered is not None and (pipeline_route or context.window is None or registered.function.startswith("bridge.")
                                   or (host == "desktop" and operation == "window.inspect")):
        pipeline_route = True
        callable_name = registered.function
        operation_contract = {**operation_contract, "mutates_project":bool(registered.mutates_project)}
        params = {**dict(registered.optional), **params}
        if context.dry_run:
            return {"ok":True,"status":"preview","host":host,"operation":operation,"params":params,"mutations_executed":False}
    if pipeline_route and operation_contract and callable_name and not context.dry_run:
        return _dispatch_pipeline_operation(
            context, action, host, operation, callable_name, params,
            query_only=query_only,
            operation_contract=operation_contract,
            receipt_for=_synchronous_dcc_receipt,
            output_path=temp_output_path,
        )

    route_decision = {
        "route": "dcc_query" if query_only else "dcc_execute",
        "execution_route": "dcc.execution_pipeline",
        "provider": "dcc",
        "intent_category": "dcc_query" if query_only else "dcc_execution",
        "host": host,
        "execution_environment": host,
        "operation_mode": "query" if query_only else "preview" if context.dry_run else "execute",
        "target_type": "dcc_callable",
        "target_identifier": operation,
        "callable_name": callable_name,
        "keyword_args": params,
        "mutation_scope": "read_only" if query_only else action.get("mutability") or "dcc_scene_mutation",
        "risk_level": "low" if query_only else "high",
        "requires_confirmation": False if query_only else bool(action.get("requires_approval")),
        "approved": True if query_only else bool(context.approved),
    }
    request_context = RequestContext(
        text=str(context.policy.get("original_prompt") or context.policy.get("goal") or action.get("description") or action.get("title") or operation),
        current_file_path=context.active_file,
        project_roots=tuple(context.roots()),
        extras={"window": context.window, **dict(context.services or {})},
    )
    request = build_dcc_execution_request(route_decision, request_context)
    original_prompt = str(request.original_prompt or request_context.text or "")
    generic_function = str(params.get("function") or "").strip()
    unresolved_generic_function = bool(
        operation in {"api.call", "tool.call"}
        and generic_function
        and generic_function.casefold() not in original_prompt.casefold()
    )
    if "callable" in request.missing_slots or unresolved_generic_function:
        from tech_connector.game_engine.integration.dcc_operation_service import build_dcc_capability_gap_plan

        unresolved_name = generic_function or request.callable_name or request.target_identifier or operation
        gap = build_dcc_capability_gap_plan(
            host,
            unresolved_name,
            original_request=original_prompt,
        )
        return {
            "ok": False,
            "status": "capability_gap",
            "error": gap["block_reason"],
            "capability_gap": gap,
            "request": request.to_dict(),
            "requires_replan": True,
        }
    adapter = default_dcc_execution_adapters().get(request.execution_environment)
    if not adapter:
        return {"ok": False, "error": f"No DCC execution adapter registered for host: {request.execution_environment or '<missing>'}", "request": request.to_dict()}
    capability_check = adapter.check_capabilities(request, request_context)
    if not capability_check.ok:
        return {"ok": False, "error": "DCC capability preflight failed.", "failures": capability_check.to_dict().get("failures", []), "request": request.to_dict()}
    if context.dry_run or request.preview_only or request.operation_mode == "preview":
        dispatch_result = adapter.preview(request, request_context)
    elif request.operation_mode == "query":
        dispatch_result = adapter.query(request, request_context)
    else:
        dispatch_result = adapter.execute(request, request_context)
    result_data = dispatch_result.to_dict()
    if registered and dispatch_result.status in {"success", "completed", "ok"}:
        # The UI adapter wraps the native response. Canonical result paths
        # address the same native fields when running through a window.
        body = dispatch_result.raw_result
        if body is None and not registered.mutates_project:
            body = dispatch_result.structured_data
        return _synchronous_dcc_receipt(host, operation, body,
            verified=dispatch_result.structured_data.get("ok", True),
            mutating=registered.mutates_project, request=request.to_dict(), dispatch_result=result_data)
    return {
        "requires_reconciliation": bool(not query_only and not context.dry_run and
            dispatch_result.status not in {"success", "completed", "ok", "confirmation_required",
                                           "missing_slots", "blocked", "preview", "preview_only"}),
        "ok": dispatch_result.status in {"success", "completed", "ok"},
        "status": dispatch_result.status,
        "request": request.to_dict(),
        "result": result_data,
        "requires_confirmation": dispatch_result.status == "confirmation_required",
    }


def _handle_execute_dcc_capability(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    args = _action_args(action)
    request = args.get("request") or args.get("query") or ""
    payload = args.get("payload") or {}
    service = context.service("project_intelligence")
    if service and hasattr(service, "execute_unreal_capability"):
        result = service.execute_unreal_capability(request, payload, dry_run=context.dry_run)
    else:
        from tech_connector.services.unreal.capability_graph_service import execute_unreal_capability
        result = execute_unreal_capability(str(request), payload, context.project_root or ".", dry_run=context.dry_run)
    success = isinstance(result, dict) and result.get("success") is True
    return {"ok": success, "result": result}


def _reviewed_script_errors(action):
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
    args = _action_args(action)
    if not isinstance(args, dict):
        return ["Script inputs must be an object."]
    timeout = args.get("timeout", 30)
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        return ["A positive finite timeout is required."]
    return validate_dcc_operation_arguments("unreal", "script.run",
        {k:v for k,v in args.items() if k != "timeout"}, allow_result_references=False)


def _handle_execute_unreal_python(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    from .execution_contracts import check_receipt
    args = _action_args(action)
    errors = _reviewed_script_errors(action)
    if errors:
        return {"ok":False, "status":"validation_failed", "error":" ".join(errors)}
    if context.dry_run:
        return {"ok": True, "dry_run": True, "code_preview": args["code"][:500]}
    bridge = context.service("unreal_bridge")
    if not bridge or not hasattr(bridge, "execute_python"):
        return {"ok": False, "error": "No Unreal bridge adapter is available."}
    response = bridge.execute_python(args["code"], timeout=float(args.get("timeout", 30)))
    if isinstance(response, dict):
        envelope = dict(response)
        if "data" in response:
            envelope.setdefault("result", response["data"])
    elif isinstance(response, tuple) and len(response) == 2:
        envelope = {"ok":response[0], "result":response[1]}
    else:
        envelope = {"ok":response is True}
    receipt = check_receipt(envelope, mutating=True)
    if receipt["ok"] is not True:
        receipt.update(requires_reconciliation=True, retryable=False)
    receipt["output"] = receipt.get("output", receipt.get("result", receipt.get("error")))
    receipt["response"] = response
    return receipt


def _mcp_config_path(action: dict[str, Any], context: ExecutionContext) -> str:
    args = _action_args(action)
    explicit = str(context.policy.get("mcp_config_path") or args.get("config") or "").strip()
    if explicit:
        return explicit
    settings = getattr(context.app_service, "settings", {}) if context.app_service is not None else {}
    source = str((settings or {}).get("config") or "").strip()
    if not source:
        return ""
    try:
        from tech_connector.services.mcp_config_service import runtime_mcp_config

        return runtime_mcp_config(dict(settings or {}), role="general", source=source)
    except Exception:
        return source


def _handle_mcp_list_tools(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    from tech_connector.services.native_mcp_client_service import NativeMcpClientService

    args = _action_args(action)
    config = _mcp_config_path(action, context)
    if not config:
        return {"ok": False, "error": "No MCP configuration is selected."}
    service = NativeMcpClientService(config)
    server = str(args.get("server") or "").strip()
    if not server:
        return {"ok": True, "servers": service.configured_servers()}
    return service.list_tools(server, timeout=float(args.get("timeout") or 15.0))


def _handle_mcp_read_tool(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    from tech_connector.services.native_mcp_client_service import NativeMcpClientService

    args = _action_args(action)
    config = _mcp_config_path(action, context)
    if not config:
        return {"ok": False, "error": "No MCP configuration is selected."}
    return NativeMcpClientService(config).call_tool(
        str(args.get("server") or ""),
        str(args.get("tool") or ""),
        dict(args.get("arguments") or {}),
        timeout=float(args.get("timeout") or 30.0),
        require_read_only=True,
    )


def _handle_mcp_call_tool(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    from tech_connector.services.native_mcp_client_service import NativeMcpClientService

    if not context.approved:
        return {
            "ok": False,
            "status": "approval_required",
            "error": "MCP tool execution requires approval because the external server controls its side effects.",
        }
    args = _action_args(action)
    config = _mcp_config_path(action, context)
    if not config:
        return {"ok": False, "error": "No MCP configuration is selected."}
    return NativeMcpClientService(config).call_tool(
        str(args.get("server") or ""),
        str(args.get("tool") or ""),
        dict(args.get("arguments") or {}),
        timeout=float(args.get("timeout") or 30.0),
    )


def _handle_asset_source_search(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    from tech_connector.services.external_asset_acquisition_service import search_asset_candidates
    args = _action_args(action)
    candidates = search_asset_candidates(
        query=args.get("query", ""),
        asset_type=args.get("asset_type", ""),
        target_host=args.get("target_host", ""),
        providers=args.get("providers"),
        limit=args.get("limit", 8),
        settings=args.get("settings"),
        active_only=bool(args.get("active_only", True)),
    )
    return {"ok": True, "candidate_assets": candidates}


def _handle_download_or_ingest_asset(action: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
    from tech_connector.services.external_asset_acquisition_service import download_asset_candidate
    args = _action_args(action)
    candidates = args.get("candidate_assets") or []
    idx = args.get("selected_index", 0)
    if not candidates or idx >= len(candidates):
        return {"ok": False, "error": "No candidate selected or empty candidate list."}
    candidate = candidates[idx]
    cache_root = args.get("cache_root") or str(temp_output_path("assets", subdir="asset_cache"))
    approved = context.approved is True
    target_host = args.get("target_host") or ""
    destination = args.get("destination") or ""
    return download_asset_candidate(
        candidate,
        cache_root=cache_root,
        approved=approved,
        target_host=target_host,
        destination=destination,
    )

