"""Match proposed calls with discovered operations and callable evidence."""

from __future__ import annotations
import re
from typing import Any


def resolve_host_read(host: str, subject: str) -> tuple[str, dict[str, Any]] | None:
    """Bind an abstract scene or selection subject to an actual argument-complete reader."""
    from tech_connector.game_engine.integration.dcc_operation_service import (
        registered_dcc_operation, validate_dcc_operation_arguments,
    )

    if subject == "selection":
        candidates = (("scene.ls", {"selection": True}), ("level.get_selected_actors", {}),
                      ("scene.snapshot", {"selected_only": True}), ("selection.info", {}),
                      ("scene.project_context", {}))
    elif subject in {"scene", "state"}:
        candidates = (("scene.snapshot", {}), ("level.scan_loaded", {}),
                      ("scene.project_context", {}), ("scene.development_context", {}))
    else:
        return None
    for name, params in candidates:
        reader = registered_dcc_operation(host, name)
        if reader and not reader.mutates_project and not validate_dcc_operation_arguments(
                host, name, params, explicit_target=True):
            return name, params
    return None


def _canonical_dcc_query_call(plan: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    host = str(plan.get("host") or "").lower()
    intent = str(plan.get("intent_category") or "").lower()
    target = str(plan.get("target") or "").strip()
    behavior = str(plan.get("behavior") or "").strip()
    evidence = " ".join((intent, target, behavior, str(plan.get("interpreted_request") or ""))).lower()

    if host == "maya":
        if re.search(r"\b(joints?|bones?|skeleton)\b", evidence):
            return "scene.list_joints", {}
        if re.search(r"\b(selected|selection)\b", evidence):
            return "scene.ls", {"selection": True}
        if re.search(r"\b(current\s+(?:file|scene)|scene\s+(?:path|name))\b", evidence):
            return resolve_host_read(host, "scene") or ("scene", {})

    if host == "unreal":
        if intent == "graph_read_or_navigation" or re.search(
            r"\b(blueprint|bp_[a-z0-9_]+|event\s*graph|compile\s+status)\b",
            evidence,
        ):
            params = {"target_asset": target} if target else {}
            return "blueprint.scan", params
        if intent == "asset_navigation":
            params = {"target_asset": target} if target else {}
            return "navigation.open_asset", params
        if re.search(r"\b(project|snapshot)\b", evidence):
            return "project.snapshot", {}
        if re.search(r"\b(selected|selection)\b", evidence):
            return resolve_host_read(host, "selection") or ("selection", {})

    return resolve_host_read(host, target) or (target or behavior or "state", {})


def _planned_dcc_call(plan: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    for call in plan.get("function_calls") or []:
        if str(call.get("action_type") or "") != "execute_dcc":
            continue
        arguments = dict(call.get("arguments") or {})
        operation = str(
            arguments.get("operation")
            or arguments.get("target_identifier")
            or arguments.get("callable")
            or ""
        ).strip()
        params = dict(arguments.get("params") or arguments.get("payload") or {})
        if operation:
            from tech_connector.game_engine.integration.dcc_operation_service import (
                resolve_registered_dcc_operation_key,
            )

            canonical = resolve_registered_dcc_operation_key(
                str(plan.get("host") or ""),
                operation,
            )
            return canonical or operation, params
    operation = str(
        plan.get("target") or plan.get("behavior") or "requested_operation"
    ).strip()
    from tech_connector.game_engine.integration.dcc_operation_service import (
        resolve_registered_dcc_operation_key,
    )

    canonical = resolve_registered_dcc_operation_key(
        str(plan.get("host") or ""),
        operation,
    )
    return canonical or operation, {}


def _is_verified_dcc_capability(
    plan: dict[str, Any],
    operation: str,
    params: dict[str, Any],
    *,
    context_candidates: list[dict[str, Any]] | None = None,
) -> bool:
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation

    if operation == "native_api.transaction":
        from tech_connector.services.dcc.native_api_catalog_service import validate_native_transaction, has_native_readback
        host = str(plan.get("host") or "")
        try:
            steps = validate_native_transaction(host, params.get("steps"))
        except (TypeError, ValueError):
            return False
        if not has_native_readback(steps):
            return False
        paths = {step["path"] for step in steps if step.get("path")}
        paths.update(recovery["path"] for step in steps for recovery in step.get("rollback", []) if recovery.get("path"))
        ports: set[int] = set()
        matched: set[str] = set()
        for candidate in context_candidates or []:
            if candidate.get("source") != "live_native_api":
                continue
            value, metadata = candidate.get("value") or {}, candidate.get("metadata") or {}
            api = value.get("native_api") or {}
            if value.get("ok") and metadata.get("host") == host and api.get("path") in paths and metadata.get("session_port"):
                matched.add(api["path"])
                ports.add(int(metadata["session_port"]))
        if matched != paths or len(ports) != 1:
            return False
        port = next(iter(ports))
        if params.get("session_port") is not None and int(params["session_port"]) != port:
            return False
        params["session_port"] = port
        return True

    registered = registered_dcc_operation(str(plan.get("host") or ""), operation)
    if registered is not None and operation not in {"api.call", "tool.call"}:
        return True

    if _context_confirms_callable(operation, context_candidates or []):
        return True
    if registered is None:
        return False

    function_name = str(params.get("function") or "").strip()
    original_request = str(plan.get("interpreted_request") or "")
    return bool(function_name and function_name.casefold() in original_request.casefold())


def _context_confirms_callable(
    operation: str,
    candidates: list[dict[str, Any]],
) -> bool:
    requested = str(operation or "").split(".")[-1].casefold()
    if not requested:
        return False
    for candidate in candidates:
        if str(candidate.get("source") or "") not in {
            "project_index",
            "current_file_ast",
            "project_source_ast",
        }:
            continue
        metadata = dict(candidate.get("metadata") or {})
        symbol_text = str(metadata.get("symbol") or "")
        if re.search(rf"\b{re.escape(requested)}\b", symbol_text, re.IGNORECASE):
            return True
        value = candidate.get("value")
        if isinstance(value, dict):
            for symbol in value.get("symbols") or []:
                if str(symbol.get("name") or "").casefold() == requested:
                    return True
    return False
