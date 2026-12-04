"""Host-free qualification against bundled official API contracts.

Offline API qualification is deliberately weaker than live-host qualification.
It proves that Tech Connector's discoverable references, bridge routes, typed
operations, workflow schemas, safety controls, and readback contracts agree.
It does not claim that an uninstalled vendor application executed the work.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from tech_connector.game_engine.integration.dcc_capability_audit_service import (
    audit_dcc_capabilities,
)
from tech_connector.game_engine.integration.dcc_capability_manifest_service import (
    build_dcc_capability_manifest,
)
from tech_connector.game_engine.integration.dcc_host_qualification_service import (
    HOST_ROLE_PROFILES,
)
from tech_connector.game_engine.integration.dcc_operation_service import (
    dcc_operation_registry,
)
from tech_connector.game_engine.integration.dcc_production_workflow_service import (
    PRODUCTION_WORKFLOWS,
    validate_workflow_catalog,
)
from tech_connector.services.official_api_reference_service import (
    INDEX_PATH,
    search_official_api_references,
)


OFFLINE_API_QUALIFICATION_SCHEMA = "tech_connector.dcc_offline_api_qualification.v1"

_TRUSTED_VENDOR_DOMAINS = {
    "maya": ("help.autodesk.com",),
    "3dsmax": ("help.autodesk.com",),
    "motionbuilder": ("help.autodesk.com",),
    "unreal": ("dev.epicgames.com",),
    "blender": ("docs.blender.org",),
    "houdini": ("sidefx.com",),
    "substance_painter": ("adobe.com",),
    "photoshop": ("adobe.com",),
    "gimp": ("gimp.org",),
    "unity": ("unity3d.com", "unity.com"),
    "godot": ("godotengine.org",),
}


def _trusted_url(host: str, url: str) -> bool:
    hostname = str(urlparse(str(url or "")).hostname or "").casefold()
    return bool(
        str(url or "").startswith("https://")
        and any(hostname == domain or hostname.endswith("." + domain) for domain in _TRUSTED_VENDOR_DOMAINS[host])
    )


def _workflow_contract(host: str, workflow: Any) -> dict[str, Any]:
    registry = dcc_operation_registry(host)
    missing = [step.operation for step in workflow.steps if step.operation not in registry]
    invalid_operations: list[str] = []
    for step in workflow.steps:
        operation = registry.get(step.operation)
        if operation is None:
            continue
        required = set(getattr(operation, "required", ()) or ())
        optional = set((getattr(operation, "optional", {}) or {}).keys())
        if not str(getattr(operation, "function", "") or "").strip() or required & optional:
            invalid_operations.append(step.operation)
    readbacks = [step.operation for step in workflow.steps if step.readback]
    return {
        "workflow": workflow.key,
        "version": workflow.contract_version,
        "step_count": len(workflow.steps),
        "missing_operations": missing,
        "invalid_operation_schemas": invalid_operations,
        "readback_operations": readbacks,
        "portable_outputs": list(workflow.portable_outputs),
        "restoration_requirements": list(workflow.restoration_requirements),
        "parity_checks": list(workflow.parity_checks),
        "mutating": any(
            bool(getattr(registry.get(step.operation), "mutates_project", False))
            for step in workflow.steps
        ),
        "explicit_confirmation_required": any(
            bool(getattr(registry.get(step.operation), "mutates_project", False))
            for step in workflow.steps
        ),
    }


@lru_cache(maxsize=1)
def _qualify_offline_dcc_api_contracts_cached() -> dict[str, Any]:
    """Build the immutable structural receipt once per process."""
    manifest = build_dcc_capability_manifest()
    audit = {
        row["host"]: row
        for row in audit_dcc_capabilities()["hosts"]
        if row["host"] != "tech_connector"
    }
    catalog = validate_workflow_catalog()
    hosts: list[dict[str, Any]] = []
    for host in sorted(HOST_ROLE_PROFILES):
        manifest_row = dict(manifest["hosts"].get(host) or {})
        operation_registry = dcc_operation_registry(host)
        api_search = search_official_api_references("", host=host, limit=5)
        references = list(api_search.get("results") or [])
        workflow_rows = [
            _workflow_contract(host, workflow)
            for workflow in PRODUCTION_WORKFLOWS.values()
            if workflow.host == host
        ]
        audit_row = dict(audit.get(host) or {})
        missing_callables = [
            operation
            for department in audit_row.get("departments") or []
            for operation in department.get("missing_operations") or []
        ]
        gates: list[str] = []
        warnings: list[str] = []
        official = dict(manifest_row.get("official_references") or {})
        if int(official.get("count") or 0) < 1 or not references:
            gates.append("official_reference_missing")
        if references and not all(_trusted_url(host, row.get("url", "")) for row in references):
            gates.append("untrusted_vendor_reference")
        if not operation_registry:
            gates.append("typed_operation_catalog_missing")
        if missing_callables:
            gates.append("callable_contract_missing")
        if not workflow_rows:
            gates.append("workflow_contract_missing")
        for workflow in workflow_rows:
            if not workflow["version"]:
                gates.append(f"{workflow['workflow']}.version")
            if workflow["missing_operations"]:
                gates.append(f"{workflow['workflow']}.operations")
            if workflow["invalid_operation_schemas"]:
                gates.append(f"{workflow['workflow']}.schemas")
            if not workflow["readback_operations"]:
                gates.append(f"{workflow['workflow']}.readback")
            if not workflow["portable_outputs"] or "source_link_manifest" not in workflow["portable_outputs"]:
                gates.append(f"{workflow['workflow']}.portability")
            if not workflow["restoration_requirements"]:
                gates.append(f"{workflow['workflow']}.restoration")
            if not workflow["parity_checks"]:
                gates.append(f"{workflow['workflow']}.parity")
            if workflow["mutating"] and not workflow["explicit_confirmation_required"]:
                gates.append(f"{workflow['workflow']}.permission")
        delegated = [
            operation
            for department in audit_row.get("departments") or []
            for operation in department.get("delegated_operations") or []
        ]
        if delegated:
            warnings.append("Some operations intentionally require an explicit host-UI handoff.")
        if manifest_row.get("access", {}).get("ordinary_build_enabled") is False:
            warnings.append("The bridge is contract-qualified but disabled in ordinary production builds.")
        hosts.append({
            "host": host,
            "role": HOST_ROLE_PROFILES[host].role,
            "status": "offline_api_qualified" if not gates else "failed",
            "gates": sorted(set(gates)),
            "warnings": warnings,
            "official_references": official,
            "reference_samples": references,
            "access": dict(manifest_row.get("access") or {}),
            "typed_operation_count": len(operation_registry),
            "structurally_executable_operation_count": int(audit_row.get("executable_operation_count") or 0),
            "missing_callable_operations": sorted(set(missing_callables)),
            "delegated_operations": sorted(set(delegated)),
            "workflows": workflow_rows,
            "live_host_verified": False,
        })

    index_digest = hashlib.sha256(Path(INDEX_PATH).read_bytes()).hexdigest()
    return {
        "schema": OFFLINE_API_QUALIFICATION_SCHEMA,
        "checked_at": "",
        "evidence_class": "offline_official_api_contract",
        "live_host_claim": False,
        "official_index": {
            "path": str(INDEX_PATH),
            "sha256": index_digest,
            "schema": manifest.get("official_reference_schema"),
            "generated_utc": manifest.get("official_reference_generated_utc"),
            "reference_count": manifest["summary"]["official_reference_count"],
        },
        "workflow_catalog": {
            "schema": manifest.get("workflow_schema"),
            "valid": bool(catalog.get("valid")),
            "errors": list(catalog.get("errors") or []),
        },
        "hosts": hosts,
        "summary": {
            "host_count": len(hosts),
            "offline_api_qualified": sum(row["status"] == "offline_api_qualified" for row in hosts),
            "failed": sum(row["status"] == "failed" for row in hosts),
            "official_reference_count": manifest["summary"]["official_reference_count"],
            "typed_operation_count": manifest["summary"]["typed_operation_count"],
            "workflow_count": manifest["summary"]["workflow_count"],
            "live_host_verified": 0,
        },
        "limitations": [
            "No vendor application was launched or imported.",
            "No scene, project, render, simulation, export, or recovery behavior was observed in a live host.",
            "This receipt qualifies API and workflow contracts only; live-host receipts remain a separate evidence class.",
        ],
    }


def qualify_offline_dcc_api_contracts(
    *, checked_at: str = "", refresh: bool = False,
) -> dict[str, Any]:
    """Qualify every external host without importing or launching vendor apps.

    Structural discovery is cached because the manifest and 28k-reference
    index are process-stable in normal desktop use.  ``refresh=True`` is the
    explicit development/reload path after bridge or registry source changes.
    Every caller receives a deep copy so UI/API consumers cannot mutate the
    cached receipt.
    """
    if refresh:
        from tech_connector.game_engine.integration.dcc_capability_audit_service import (
            _unreal_bridge_callable_contracts,
        )

        _unreal_bridge_callable_contracts.cache_clear()
        _qualify_offline_dcc_api_contracts_cached.cache_clear()
    report = deepcopy(_qualify_offline_dcc_api_contracts_cached())
    report["checked_at"] = str(
        checked_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    )
    return report


__all__ = ["OFFLINE_API_QUALIFICATION_SCHEMA", "qualify_offline_dcc_api_contracts"]
