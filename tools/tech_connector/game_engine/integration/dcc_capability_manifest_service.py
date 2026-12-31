"""Unified capability and qualification view for creative host integrations.

This service intentionally keeps four kinds of evidence separate:

1. official vendor documentation bundled for offline discovery;
2. live native-host access exposed by the bridge architecture;
3. curated typed operations and versioned production workflows;
4. retained host and workflow qualification receipts.

Documentation or callability alone never becomes a production-readiness claim.
"""

from __future__ import annotations

from dataclasses import asdict
from functools import lru_cache
import json
from pathlib import Path
from typing import Any

from tech_connector.game_engine.integration.dcc_host_qualification_service import (
    HOST_ROLE_PROFILES,
    qualification_ledger,
)
from tech_connector.game_engine.integration.dcc_operation_service import (
    dcc_operation_registry,
)
from tech_connector.game_engine.integration.dcc_production_workflow_service import (
    PRODUCTION_WORKFLOWS,
    WORKFLOW_RECEIPT_SCHEMA,
    validate_workflow_catalog,
    workflow_receipt_ledger,
)
from tech_connector.game_engine.integration.dcc_receipt_integrity_service import (
    stable_receipt_digest,
)
from tech_connector.services.official_api_reference_service import (
    official_api_index_status,
)


CAPABILITY_MANIFEST_SCHEMA = "tech_connector.dcc_capability_manifest.v1"


@lru_cache(maxsize=1)
def _community_requirements_file(path: str, revision: int) -> dict[str, Any]:
    payload=json.loads(Path(path).read_text(encoding='utf-8'))
    if (not isinstance(payload,dict) or not isinstance(payload.get('sources'),dict)
            or not isinstance(payload.get('workflows'),list)
            or any(not isinstance(row,dict) for row in payload['workflows'])
            or any(not isinstance(payload.get(key),str) for key in ('schema','method','qualification_policy'))):
        raise ValueError('Malformed optional community requirements catalog')
    return payload


def community_workflow_requirements(host: str = '') -> dict[str, Any]:
    """Expose researched user needs separately from executable/qualified tools.

    Optional documentation data never gates normal host discovery or execution.
    It supplies acceptance ideas, not trusted scripts or extra user authority.
    """
    path=Path(__file__).resolve().parents[2]/'docs/COMMUNITY_WORKFLOW_REQUIREMENTS.json'
    try:
        payload=_community_requirements_file(str(path),path.stat().st_mtime_ns)
    except (OSError,ValueError):
        return {'available':False,'qualification':'requirements_only','workflows':[],'sources':{}}
    rows=[row for row in payload.get('workflows',[]) if not host or row.get('host')==host]
    source_ids={key for row in rows for key in row.get('sources',[])}
    # Return independent values so a caller cannot mutate shared discovery data.
    return json.loads(json.dumps({'available':True,'schema':payload['schema'],
        'qualification':'requirements_only','not_execution_authority':True,
        'method':payload['method'],'qualification_policy':payload['qualification_policy'],
        'workflows':rows,'sources':{key:value for key,value in payload['sources'].items() if key in source_ids}}))

_NATIVE_PYTHON_HOSTS = frozenset({
    "maya", "unreal", "blender", "houdini", "motionbuilder",
    "substance_painter", "3dsmax",
})
_SCRIPT_HOSTS = frozenset({*_NATIVE_PYTHON_HOSTS, "gimp"})
_DISABLED_HOSTS = frozenset({"photoshop"})


def _access_profile(host: str) -> dict[str, Any]:
    native = host in _NATIVE_PYTHON_HOSTS
    script = host in _SCRIPT_HOSTS
    disabled = host in _DISABLED_HOSTS
    return {
        "official_reference_search": True,
        "live_native_catalog": native,
        "generic_native_call": native,
        "complete_host_script": script,
        "typed_operations": True,
        "ordinary_build_enabled": not disabled,
        "access_class": (
            "disabled_prototype" if disabled else
            "broad_native_api" if native else
            "script" if script else
            "typed"
        ),
    }


def _workflow_summary(workflow: Any, receipt: dict[str, Any] | None) -> dict[str, Any]:
    retained = dict(receipt or {})
    readback_steps = [step.operation for step in workflow.steps if step.readback]
    definition = asdict(workflow)
    integrity = dict(retained.get("integrity") or {}) if isinstance(retained.get("integrity"), dict) else {}
    bound_fields = (
        "checked_at", "workflow", "workflow_version", "host", "session_port", "status",
        "steps", "artifacts", "readback_complete", "artifact_readback_complete",
        "parity_results", "parity_readback_complete", "missing_gates", "errors",
        "environment_fingerprint", "bridge_implementation", "workflow_contract_digest",
    )
    integrity_valid = bool(
        integrity
        and integrity.get("schema") == WORKFLOW_RECEIPT_SCHEMA
        and retained.get("receipt_id") == stable_receipt_digest(integrity)
        and all(retained.get(field) == integrity.get(field) for field in bound_fields)
        and retained.get("workflow_contract_digest") == stable_receipt_digest(definition)
    )
    step_receipts = [row for row in retained.get("steps") or [] if isinstance(row, dict)]
    expected_operations = [step.operation for step in workflow.steps]
    step_readback_valid = bool(
        [str(row.get("operation") or "") for row in step_receipts] == expected_operations
        and all(row.get("ok") is True for row in step_receipts)
        and all(
            any(
                row.get("operation") == operation and row.get("readback") is True
                for row in step_receipts
            )
            for operation in readback_steps
        )
    )
    parity = dict(retained.get("parity_results") or {})
    parity_valid = bool(
        workflow.parity_checks
        and all(parity.get(check) is True for check in workflow.parity_checks)
    )
    independently_verified = bool(
        integrity_valid
        and retained.get("status") == "verified"
        and step_readback_valid
        and parity_valid
        and retained.get("readback_complete") is True
        and retained.get("artifact_readback_complete") is True
        and retained.get("parity_readback_complete") is True
        and retained.get("workflow_version") == workflow.contract_version
    )
    return {
        "key": workflow.key,
        "version": workflow.contract_version,
        "definition_digest": stable_receipt_digest(definition),
        "label": workflow.label,
        "role": workflow.role,
        "step_count": len(workflow.steps),
        "operations": [step.operation for step in workflow.steps],
        "readback_operations": readback_steps,
        "portable_outputs": list(workflow.portable_outputs),
        "restoration_requirements": list(workflow.restoration_requirements),
        "parity_checks": list(workflow.parity_checks),
        "requires_mutation_confirmation": any(
            bool(getattr(dcc_operation_registry(workflow.host).get(step.operation), "mutates_project", False))
            for step in workflow.steps
        ),
        "retained_receipt": bool(retained),
        "receipt_integrity_valid": integrity_valid,
        "retained_receipt_status": str(retained.get("status") or "missing"),
        "independently_verified": independently_verified,
    }


def build_dcc_capability_manifest(
    *,
    host: str = "",
    workflow_ledger_path: str | None = None,
    qualification_ledger_path: str | None = None,
) -> dict[str, Any]:
    """Build a deterministic, evidence-separated inventory for every host.

    The function is read-only. It does not probe or start creative applications.
    A retained receipt is only called independently verified when its explicit
    readback, artifact, parity, and workflow-version gates all passed.
    """
    requested = str(host or "").strip().casefold()
    if requested == "max":
        requested = "3dsmax"
    if requested and requested not in HOST_ROLE_PROFILES:
        raise ValueError(f"Unsupported DCC capability host: {host}")

    references = official_api_index_status()
    workflow_catalog = validate_workflow_catalog()
    workflow_ledger = workflow_receipt_ledger(workflow_ledger_path)
    qualification = qualification_ledger(qualification_ledger_path)
    workflow_receipts = dict(workflow_ledger.get("receipts") or {})
    qualification_receipts = dict(qualification.get("receipts") or {})

    rows: dict[str, Any] = {}
    selected_hosts = [requested] if requested else sorted(HOST_ROLE_PROFILES)
    for host_key in selected_hosts:
        profile = HOST_ROLE_PROFILES[host_key]
        operation_registry = dcc_operation_registry(host_key)
        reference = dict((references.get("hosts") or {}).get(host_key) or {})
        workflows = [
            _workflow_summary(workflow, workflow_receipts.get(workflow.key))
            for workflow in PRODUCTION_WORKFLOWS.values()
            if workflow.host == host_key
        ]
        qualified = dict(qualification_receipts.get(host_key) or {})
        verified_workflows = sum(row["independently_verified"] for row in workflows)
        access = _access_profile(host_key)
        if not access["ordinary_build_enabled"]:
            readiness = "disabled"
        elif verified_workflows and qualified.get("status") == "qualified":
            readiness = "qualified"
        elif verified_workflows:
            readiness = "workflow_verified"
        elif workflows:
            readiness = "workflow_defined_unverified"
        else:
            readiness = "access_only"
        rows[host_key] = {
            "host": host_key,
            "role": profile.role,
            "access": access,
            "official_references": {
                "count": int(reference.get("reference_count") or 0),
                "detailed_count": int(reference.get("detailed_reference_count") or 0),
                "entry_point_count": int(reference.get("entry_point_count") or 0),
                "families": list(reference.get("families") or []),
                "versions": list(reference.get("versions") or []),
            },
            "typed_operations": {
                "count": len(operation_registry),
                "mutating_count": sum(bool(getattr(item, "mutates_project", False)) for item in operation_registry.values()),
                "keys": sorted(operation_registry),
            },
            "workflows": workflows,
            "workflow_count": len(workflows),
            "independently_verified_workflow_count": verified_workflows,
            "host_qualification": {
                "retained_receipt": bool(qualified),
                "status": str(qualified.get("status") or "missing"),
                "receipt_id": str(qualified.get("receipt_id") or ""),
            },
            "readiness": readiness,
        }

    return {
        "schema": CAPABILITY_MANIFEST_SCHEMA,
        "official_reference_schema": references.get("schema"),
        "official_reference_generated_utc": references.get("generated_utc"),
        "workflow_schema": workflow_catalog.get("schema"),
        "workflow_catalog_valid": bool(workflow_catalog.get("valid")),
        "workflow_catalog_errors": list(workflow_catalog.get("errors") or []),
        "hosts": rows,
        "summary": {
            "host_count": len(rows),
            "official_reference_count": sum(row["official_references"]["count"] for row in rows.values()),
            "typed_operation_count": sum(row["typed_operations"]["count"] for row in rows.values()),
            "workflow_count": sum(row["workflow_count"] for row in rows.values()),
            "independently_verified_workflow_count": sum(
                row["independently_verified_workflow_count"] for row in rows.values()
            ),
            "qualified_host_count": sum(row["readiness"] == "qualified" for row in rows.values()),
        },
        "claim_policy": {
            "documented": "Official reference evidence only.",
            "callable": "A bridge route or typed operation exists; no workflow claim is implied.",
            "workflow_defined_unverified": "A versioned, safety-described workflow exists without a current passing receipt.",
            "workflow_verified": "A current receipt passed independent readback, artifact, parity, and version gates.",
            "qualified": "Verified workflows and a retained live-host qualification receipt both exist.",
        },
    }


__all__ = ["CAPABILITY_MANIFEST_SCHEMA", "build_dcc_capability_manifest"]
