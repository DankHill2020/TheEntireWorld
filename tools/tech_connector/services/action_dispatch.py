"""Dispatch previously bound DCC operations using the selected execution path."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any


def _dispatch_editor_operation(
    context, host, operation, params,
    *, query_only, receipt_for,
) -> dict[str, Any]:
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    from tech_connector.services import engine_editor_operation_service
    registered = registered_dcc_operation(host, operation)
    if not registered or (query_only and registered.mutates_project):
        return {"ok":False,"error":"This native engine operation cannot run as a read-only inspection."}
    if not context.project_root or (params.get("project_root") and Path(params["project_root"]).resolve() != Path(context.project_root).resolve()):
        return {"ok":False,"error":"The engine edit target must match the selected project workspace."}
    if registered.mutates_project and context.approved is not True and not context.dry_run:
        return {"ok":False,"status":"approval_required","error":"Review the concrete engine edits before applying."}
    if context.dry_run:
        return {"ok":True,"status":"preview","mutations_executed":False}
    params.pop("project_root", None)
    result = getattr(engine_editor_operation_service, "call_" + operation.removeprefix("editor."))(
        project_root=context.project_root, **params)
    if isinstance(result,dict) and result.get('schema')=='tech_connector.native_editor_operation.v1':
        return receipt_for(
            host, operation, result["result"], verified=result.get("verified"), mutating=registered.mutates_project,
            editor_transaction={key: result[key] for key in
                                ("undo_token", "undo_available", "post_edit_validation", "affected_asset_id")})
    return receipt_for(host, operation, result, mutating=registered.mutates_project)


def _dispatch_native_transaction(
    context, args, host, params,
    *, query_only, settings,
) -> dict[str, Any]:
    from tech_connector.services.dcc.native_api_catalog_service import (
        has_native_readback, trusted_native_observation, validate_native_transaction,
    )
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade, MUTATION_ENV, RAW_EXECUTION_ENV

    if query_only:
        return {"ok": False, "error": "Native transactions cannot run through a read-only DCC query action."}
    try:
        steps = validate_native_transaction(host, params.get("steps"))
    except (TypeError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    if not has_native_readback(steps):
        return {"ok": False, "status": "validation_failed", "retryable": False,
                "error": "Native development needs result checks after its final edit."}
    if context.dry_run:
        return {"ok": True, "status": "preview", "host": host, "steps": steps,
                "mutations_executed": False, "postconditions": sum("expect" in step for step in steps)}
    if context.approved is not True:
        return {"ok": False, "status": "approval_required", "error": "Review the composed DCC edits before applying them."}
    if settings.get("dcc_native_transactions_enabled", True) is False:
        return {"ok": False, "status": "disabled", "error": "Native DCC transactions are disabled in this installation."}
    factory = context.service("host_mcp_facade_factory")
    if factory:
        facade = factory(host)
    else:
        # Reviewed local ActionGraphs use the existing script.run authority.
        # Explicit installation denials remain effective. External MCP
        # clients still need their separate installation opt-in.
        import os
        environment = dict(os.environ)
        environment.setdefault(MUTATION_ENV, "1")
        environment.setdefault(RAW_EXECUTION_ENV, "1")
        facade = HostMcpFacade(host, environment=environment)
    selectors = (params.get("session_port"), args.get("session_port"),
                 (context.policy.get("dcc_session_ports") or {}).get(host))
    selected = {str(value) for value in selectors if value is not None}
    if len(selected) > 1:
        return {"ok": False, "status": "session_selection_required", "retryable": False,
                "error": "The operation and approved graph select different host sessions."}
    port = next(iter(selected), None)
    if port is not None:
        if not port.isascii() or not port.isdecimal() or len(port) > 5 or not 0 < int(port) < 65536:
            return {"ok": False, "status": "session_selection_required", "error": "Invalid session port."}
        bound = facade.select_session(int(port))
        if bound.get("ok") is not True:
            return bound
    mutating = any(not trusted_native_observation(step) for step in steps)
    try:
        receipt = facade.run_native_transaction(
            steps, approved=context.approved, timeout=float(params.get("timeout") or args.get("timeout") or 120))
    except Exception as exc:
        receipt = {"ok": False, "error": str(exc), "status": "unverified"}
    if not isinstance(receipt, dict) or type(receipt.get("ok")) is not bool:
        receipt = {"ok": False, "error": "Missing native transaction receipt.", "status": "unverified",
                   "failure_payload": receipt}
    # Never replay a possibly committed write on the basis of a different
    # session's response, even if that response claims a complete rollback.
    wrong_host = receipt.get("host", host if port is None else None) != host
    wrong_session = port is not None and str(receipt.get("session_port")) != port
    if (wrong_host or wrong_session) and (receipt.get("ok") or receipt.get("recovery")):
        return {"ok": False, "status": "unverified", "requires_reconciliation": mutating,
                "retryable": False, "error": "Native receipt does not identify the approved host session."}
    if receipt.get("ok") is True:
        # A successful transport alone cannot certify the requested checks.
        from .execution_progress import native_receipt_matches
        if native_receipt_matches(receipt, steps):
            rows = receipt["result"]["steps"]
            return {**receipt, "validation_results": [
                {"name": f"native_step_{row['step']}", "type": "outcome", "passed": True,
                 "expected": step["expect"], "observed": row["readback"]}
                for step, row in zip(steps, rows) if "expect" in step]}
        receipt = {**receipt, "ok": False, "status": "unverified",
                   "error": "Native receipt did not confirm every requested step and check."}
    recovery = receipt.get("recovery") if isinstance(receipt.get("recovery"), dict) else {}
    if (mutating and receipt.get("status") not in {"approval_required", "unsupported", "session_selection_required"}
            and not (recovery.get("status") == "restored" and recovery.get("coverage_complete") is True)):
        return {**receipt, "ok": False, "requires_reconciliation": True, "retryable": False}
    return receipt


def _dispatch_external_mcp(
    context, args, host, operation, callable_name, params,
    *, query_only, settings, transport_preference, external_mcp_providers,
) -> dict[str, Any]:
    if not query_only and context.approved is not True:
        return {
            "ok": False,
            "status": "approval_required",
            "error": f"Approval is required before external MCP `{transport_preference[4:]}` mutates {host}.",
        }
    server_name = transport_preference[4:]
    providers = external_mcp_providers(settings, host) if callable(external_mcp_providers) else []
    provider = next((item for item in providers if item.get("server") == server_name), None)
    if provider is None:
        return {
            "ok": False,
            "status": "provider_unavailable",
            "error": f"Selected external MCP server `{server_name}` is no longer configured for {host}.",
        }
    from tech_connector.services.native_mcp_client_service import NativeMcpClientService

    client = NativeMcpClientService(provider["config"])
    listing = client.list_tools(server_name, timeout=float(args.get("timeout") or 15.0))
    if not listing.get("ok"):
        return {
            "ok": False,
            "status": "provider_unavailable",
            "provider": server_name,
            "error": listing.get("error") or "The selected external MCP server did not answer.",
        }

    def normalized_tool_name(value: object) -> str:
        return re.sub(r"[^a-z0-9]+", "_", str(value or "").casefold()).strip("_")

    full_names = {normalized_tool_name(value) for value in (operation, callable_name) if value}
    leaf_names = {normalized_tool_name(value.rsplit(".", 1)[-1]) for value in (operation, callable_name) if value}
    external_tools = [dict(tool) for tool in listing.get("tools", [])]
    from tech_connector.services.dcc_mcp_composite_inventory_service import (
        composite_mcp_tool_descriptors,
        execute_composite_mcp_tool,
    )

    available_tools = external_tools + composite_mcp_tool_descriptors(host)
    matches = [tool for tool in available_tools if normalized_tool_name(tool.get("name")) in full_names]
    if not matches:
        matches = [tool for tool in available_tools if normalized_tool_name(tool.get("name")) in leaf_names]
    if len(matches) > 1:
        return {"ok": False, "status": "ambiguous_capability", "retryable": False,
                "provider": server_name, "error": "Multiple exposed tools match the requested operation.",
                "candidates": [row["name"] for row in matches]}
    matched_descriptor = matches[0] if matches else None
    matched = str((matched_descriptor or {}).get("name") or "")
    if not matched:
        return {
            "ok": False,
            "status": "capability_gap",
            "provider": server_name,
            "error": (
                f"Selected MCP `{server_name}` does not expose an exact tool for "
                f"`{operation or callable_name}`. Switch this host to Auto/Bridge or choose an MCP-native tool."
            ),
        }
    if str((matched_descriptor or {}).get("source") or "") == "tech_connector_overlay":
        annotations = dict((matched_descriptor or {}).get("annotations") or {})
        read_only = annotations.get("readOnlyHint", annotations.get("read_only_hint")) is True
        if query_only and not read_only:
            return {
                "ok": False,
                "status": "approval_required",
                "provider": server_name,
                "tool": matched,
                "error": "The selected composite MCP tool is not read-only.",
            }
        payload = execute_composite_mcp_tool(
            host,
            matched,
            params,
            approved=context.approved is True,
        )
        from .execution_contracts import check_receipt
        checked = check_receipt(payload, mutating=not read_only)
        result = {
            **checked,
            "status": "completed" if checked["ok"] else "failed",
            "tool": matched,
            "structured_content": payload,
            "read_only": read_only,
            "source": "tech_connector_overlay",
        }
    else:
        result = client.call_tool(
            server_name,
            matched,
            params,
            timeout=float(args.get("timeout") or 30.0),
            require_read_only=query_only,
        )
    result.setdefault("provider", server_name)
    result.setdefault("transport", "mcp")
    result.setdefault("host", host)
    return result


def _dispatch_pipeline_operation(
    context, action, host, operation, callable_name, params,
    *, query_only, operation_contract, receipt_for, output_path,
) -> dict[str, Any]:
    mutates_project = bool(operation_contract.get("mutates_project", action.get("requires_approval")))
    if mutates_project and not query_only and context.approved is not True:
        return {
            "ok": False,
            "status": "approval_required",
            "error": f"Approval is required before `{host}:{operation}` mutates the host project.",
        }

    def resolve_runtime_values(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: resolve_runtime_values(item) for key, item in value.items()}
        if isinstance(value, list):
            return [resolve_runtime_values(item) for item in value]
        if isinstance(value, str) and "${pipeline_workspace}" in value:
            configured = str(context.policy.get("pipeline_workspace") or "").strip()
            workspace = Path(configured) if configured else output_path(
                "artifacts", subdir="dcc_pipelines"
            ).parent
            if not query_only and mutates_project:
                workspace.mkdir(parents=True, exist_ok=True)
            return value.replace("${pipeline_workspace}", str(workspace).replace("\\", "/"))
        return value

    from tech_connector.game_engine.integration.pipeline_operation_runtime_service import (
        execute_pipeline_operation,
    )

    session_ports = dict(
        context.policy.get("dcc_session_ports")
        or context.service("dcc_session_ports", {})
        or {}
    )
    session_port = session_ports.get(host)
    retry_attempts = max(0, int(context.policy.get("dcc_retry_attempts", 1)))
    dispatched = False
    event_sink = context.service("_pipeline_event_publisher")

    def track_dispatch(event):
        nonlocal dispatched
        if event.get("event") == "dispatching":
            dispatched = True
        if event_sink:
            event_sink(event)

    try:
        result = execute_pipeline_operation(
            host,
            operation,
            callable_name,
            resolve_runtime_values(params),
            session_port=int(session_port) if session_port not in (None, "") else None,
            timeout_seconds=float(context.policy.get(
                "dcc_timeout_seconds",
                300.0 if host == "maya" and operation == "animation.fbx_to_engine" else 120.0,
            )),
            cancel_token=context.cancellation_token,
            telemetry_sink=track_dispatch,
            retry_attempts=retry_attempts,
            retry_safe=not mutates_project,
            execution_id=str(context.policy.get("execution_id") or ""),
        )
    except Exception as exc:
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import transient_host_failure
        payload = getattr(exc, "failure_payload", {}) or {}
        uncertain = mutates_project and (transient_host_failure(exc) or
            payload.get("status") in {"outcome_unknown", "execution_continues_in_unreal", "unverified"})
        return {
            "ok": False,
            "status": "outcome_unknown" if uncertain else "failed",
            # Even a definite failure can leave partial edits on the host.
            "requires_reconciliation": bool(uncertain or (mutates_project and dispatched)),
            **({"failure_payload": payload} if payload else {}),
            "error": str(exc),
            "host": host,
            "operation": operation,
            "session_port": session_port,
        }
    return receipt_for(host, operation, result, mutating=mutates_project, session_port=session_port)
