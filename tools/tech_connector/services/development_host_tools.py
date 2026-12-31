"""Provider-neutral discovery and preflight for registered development tools.

These functions do not contact an application. A successful preflight covers
the declared contract only. The caller still owns permission checks, session
binding, execution and independent inspection.
"""
from __future__ import annotations

import json
from typing import Any

from tech_connector.game_engine.integration.dcc_operation_service import (
    dcc_operation_registry,
    registered_dcc_operation,
    validate_dcc_operation_arguments,
)
from .dcc_argument_schema_service import executable_argument_contract
from .execution_contracts import describe_operation_contract
from .host_mcp_facade_service import HostMcpFacade
from .universal_dcc_api_service import normalize_host, rank_observation_candidates


_PAGE_SIZE = 24


def _access(tool) -> dict[str, Any]:
    raw = HostMcpFacade._requires_raw_execution(tool)
    mode = tool.execution_mode
    handoff = mode == "user_delegated"
    write = tool.mutates_project
    safe = tool.context_read_safe is True and not (raw or handoff or write)
    return {
        "mutates_project": write,
        "context_read_safe": safe,
        "requires_approval": not safe,
        "requires_raw_execution": raw,
        "execution_mode": mode,
        "risk": "high" if raw or handoff or write else "low" if safe else "medium",
    }


def _unknown(host: str, operation: str) -> dict:
    return {
        "ok": False, "host": host, "operation": operation, "registered": False,
        "live_availability": "unknown", "context_read_safe": False,
        "errors": ["Supply an exact operation key registered for this host."],
    }


def discover(host: str, query: str, *, offset: int = 0) -> dict:
    """List one stable page. Empty queries enumerate the entire registry in key order."""
    host = normalize_host(host) if isinstance(host, str) else ""
    registry = dcc_operation_registry(host)
    if not registry or not isinstance(query, str) or type(offset) is not int or offset < 0:
        message = ("No operation registry for this host." if not registry else
                   "Provide a text query and a nonnegative integer offset.")
        return {"ok": False, "host": host, "errors": [message], "live_availability": "unknown"}

    keys = sorted(registry)
    if query.strip():
        # Use the same retrieval semantics as the planner, without materializing
        # all host schemas or exposing untrusted search results as operation IDs.
        rows = [
            {"key": key, "label": tool.label, "description": tool.description,
             "mutates_project": tool.mutates_project, "required": tool.required,
             "invocation_contract": tool.invocation_contract}
            for key, tool in registry.items()
        ]
        ranked = rank_observation_candidates(rows, query, limit=len(rows))
        keys = [row["key"] for row in ranked]
        exact = query.strip()
        if exact in registry:
            keys = [exact] + [key for key in keys if key != exact]

    end = offset + _PAGE_SIZE
    page = [
        {"operation": key, "label": registry[key].label,
         "description": registry[key].description or registry[key].label, **_access(registry[key])}
        for key in keys[offset:end]
    ]
    return {
        "ok": True, "host": host, "query": query, "operations": page, "total": len(keys),
        "offset": offset, "next_offset": end if end < len(keys) else None,
        "live_availability": "unknown",
    }


def _resolve(host, operation):
    host = normalize_host(host) if isinstance(host, str) else ""
    if not isinstance(operation, str) or not operation or operation.strip() != operation:
        return host, None
    return host, registered_dcc_operation(host, operation)


def _parameter_limits(properties: dict, params: dict | None = None) -> dict:
    """Report the boundary between literal checks and host-dependent inputs."""
    limits = {}
    unchecked = []
    for name, field in properties.items():
        if params is not None and name not in params:
            continue
        status = field.get("x-tc-validation")
        if not status and field.keys() - {"default", "description", "title", "examples"}:
            continue
        limits[name] = {
            "validation": status or "undeclared",
            "constraint_source": field.get("x-tc-constraint-source", ""),
        }
        # An optional native callback can be omitted or explicitly null.
        if field.get("type") != "null":
            unchecked.append(name)
    return {"unchecked_parameters": sorted(unchecked), "parameter_limits": limits}


def describe(host: str, operation: str) -> dict:
    """Return input, result, readback, invocation and permission declarations."""
    host, tool = _resolve(host, operation)
    if tool is None:
        return _unknown(host, operation if isinstance(operation, str) else "")
    contract = describe_operation_contract(host, operation)
    if not contract["registered"] or contract["callable"] != tool.function:
        return _unknown(host, operation)
    schema = contract["input_schema"]
    properties = schema.get("properties", {})
    # A Python **kwargs slot is not proof of support for an arbitrary key.
    # Advertise the same narrowed top-level input surface we preflight.
    if schema.get("additionalProperties") is True:
        schema["additionalProperties"] = False
    if tool.mutates_project:
        inspection = tool.inspection or {}
        targets = inspection.get("identity_params", inspection.get("params", {}).values())
        contract["required"] = list(dict.fromkeys([*contract["required"], *sorted(targets)]))
        schema["required"] = list(contract["required"])
    # Garden stores signature defaults in the schema. Surface these as evidence
    # without manufacturing kwargs for omitted arguments.
    defaults = {name: item["default"] for name, item in properties.items() if "default" in item}
    defaults.update(contract["defaults"])
    details = {
        **contract, **_access(tool), "ok": True, "label": tool.label,
        "defaults": defaults, **_parameter_limits(properties),
    }
    # Some native descriptors use tuples for vector defaults.
    return json.loads(json.dumps(details, allow_nan=False))


def validate(host: str, operation: str, params: dict) -> dict:
    """Validate literal arguments against the actual adapter without executing it."""
    host, tool = _resolve(host, operation)
    if tool is None:
        return _unknown(host, operation if isinstance(operation, str) else "")
    schema, binding = executable_argument_contract(host, tool)
    properties = schema.get("properties", {})
    errors = []
    if binding["status"] not in {"keyword_compatible", "transport_bound"}:
        errors.append(f"Operation is not automatically executable ({binding['status']}).")
    limits = _parameter_limits(properties, params if isinstance(params, dict) else {})
    try:
        if not isinstance(params, dict) or json.loads(json.dumps(params, allow_nan=False)) != params:
            errors.append("Provide a JSON object with literal arguments and string keys.")
        else:
            # Never invent a top-level keyword for an open-ended **kwargs
            # wrapper. Free-form values remain legal inside declared fields.
            if schema.get("additionalProperties") is True:
                extras = sorted(params.keys() - properties.keys())
                errors.extend(f"{operation}.{key}: undeclared keyword" for key in extras)
            errors.extend(validate_dcc_operation_arguments(
                host, operation, params, explicit_target=True, allow_result_references=False,
            ))
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        errors.append(f"Invalid argument representation ({type(exc).__name__}).")
    return {
        "ok": not errors, "host": host, "operation": operation, "registered": True,
        "live_availability": "unknown", "validation_scope": "declared_arguments",
        "status": ("invalid_arguments" if errors else "needs_observation"
                   if limits["unchecked_parameters"] else "arguments_checked"),
        "arguments_fully_checked": not errors and not limits["unchecked_parameters"],
        "errors": errors, **limits, **_access(tool),
    }
