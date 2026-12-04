from __future__ import annotations

"""Unified health view for native DCC references and Tech Connector routes."""

from functools import lru_cache
from typing import Any


@lru_cache(maxsize=1)
def dcc_api_health_status() -> dict[str, Any]:
    from tech_connector.api import DCC_API_ALIASES
    from tech_connector.game_engine.integration.dcc_capability_audit_service import (
        audit_dcc_capabilities,
    )
    from tech_connector.services.api_catalog_service import discover_dcc_api_catalog
    from tech_connector.services.official_api_reference_service import (
        official_api_index_status,
    )

    official = official_api_index_status()
    wrappers = discover_dcc_api_catalog(aliases=DCC_API_ALIASES).get("hosts") or {}
    operation_audit = audit_dcc_capabilities()
    operations = {
        row["host"]: row for row in operation_audit.get("hosts") or []
        if row.get("host") != "tech_connector"
    }
    host_names = sorted(set(official["hosts"]) | set(wrappers) | set(operations))
    hosts: dict[str, dict[str, Any]] = {}
    for host in host_names:
        native = dict(official["hosts"].get(host) or {})
        operation = dict(operations.get(host) or {})
        wrapper_count = len(wrappers.get(host) or [])
        declared = int(operation.get("declared_operation_count") or 0)
        executable = int(operation.get("executable_operation_count") or 0)
        delegated = sum(
            len(row.get("delegated_operations") or ())
            for row in operation.get("departments") or () if isinstance(row, dict)
        )
        missing = sum(
            len(row.get("missing_operations") or ())
            for row in operation.get("departments") or () if isinstance(row, dict)
        )
        detailed = int(native.get("detailed_reference_count") or 0)
        entry_points = int(native.get("entry_point_count") or 0)
        if detailed and wrapper_count and executable:
            route = "native_index_wrappers_and_operations"
        elif detailed and executable:
            route = "native_index_and_typed_operations"
        elif entry_points and wrapper_count and executable:
            route = "vendor_entry_wrappers_and_operations"
        elif entry_points and executable:
            route = "vendor_entry_and_typed_operations"
        elif wrapper_count and executable:
            route = "wrappers_and_operations"
        elif executable:
            route = "typed_operations_only"
        else:
            route = "incomplete"
        hosts[host] = {
            "host": host,
            "available": bool((detailed or entry_points) and executable),
            "route": route,
            "official_reference_count": int(native.get("reference_count") or 0),
            "detailed_native_reference_count": detailed,
            "vendor_entry_point_count": entry_points,
            "reference_families": list(native.get("families") or []),
            "reference_versions": list(native.get("versions") or []),
            "wrapper_function_count": wrapper_count,
            "declared_operation_count": declared,
            "executable_operation_count": executable,
            "user_delegated_operation_count": delegated,
            "missing_operation_count": missing,
            "covered_operation_count": executable + delegated,
            "operation_status": operation.get("status") or "unregistered",
            "limitations": list(operation.get("limitations") or []),
            "live_qualification_required": bool(executable),
        }
    return {
        "schema": "tech_connector.dcc_api_health.v1",
        "available": all(row["available"] for row in hosts.values()),
        "official_index": {
            key: official[key]
            for key in ("available", "schema", "generated_utc", "index_file", "reference_count")
        },
        "hosts": hosts,
        "summary": {
            "host_count": len(hosts),
            "available_host_count": sum(row["available"] for row in hosts.values()),
            "official_reference_count": sum(row["official_reference_count"] for row in hosts.values()),
            "wrapper_function_count": sum(row["wrapper_function_count"] for row in hosts.values()),
            "declared_operation_count": sum(row["declared_operation_count"] for row in hosts.values()),
            "executable_operation_count": sum(row["executable_operation_count"] for row in hosts.values()),
            "user_delegated_operation_count": sum(row["user_delegated_operation_count"] for row in hosts.values()),
            "missing_operation_count": sum(row["missing_operation_count"] for row in hosts.values()),
            "covered_operation_count": sum(row["covered_operation_count"] for row in hosts.values()),
            "incomplete_hosts": [host for host, row in hosts.items() if not row["available"]],
        },
    }


def dcc_api_host_status(host: str) -> dict[str, Any]:
    key = str(host or "").strip().lower().replace(" ", "_")
    status = dcc_api_health_status()
    row = status["hosts"].get(key)
    return row or {
        "host": key,
        "available": False,
        "route": "unknown_host",
        "known_hosts": sorted(status["hosts"]),
    }


__all__ = ["dcc_api_health_status", "dcc_api_host_status"]
