from __future__ import annotations

from dataclasses import asdict
import json

from tech_connector.api import DccAPINamespace
from tech_connector.game_engine.integration.dcc_capability_manifest_service import (
    CAPABILITY_MANIFEST_SCHEMA,
    build_dcc_capability_manifest,
)
from tech_connector.game_engine.integration.dcc_production_workflow_service import (
    PRODUCTION_WORKFLOWS,
    WORKFLOW_LEDGER_SCHEMA,
    WORKFLOW_RECEIPT_SCHEMA,
    execute_dcc_workflow,
    plan_dcc_workflow,
    validate_workflow_catalog,
    validate_workflow_receipt,
)
from tech_connector.game_engine.integration.dcc_receipt_integrity_service import (
    stable_receipt_digest,
)
from tech_connector.services.host_mcp_facade_service import HostMcpFacade


def test_manifest_keeps_documentation_access_operations_and_proof_separate(tmp_path) -> None:
    manifest = build_dcc_capability_manifest(
        workflow_ledger_path=str(tmp_path / "workflows.json"),
        qualification_ledger_path=str(tmp_path / "hosts.json"),
    )

    assert manifest["schema"] == CAPABILITY_MANIFEST_SCHEMA
    assert manifest["workflow_catalog_valid"] is True
    assert manifest["summary"]["host_count"] == 11
    assert manifest["summary"]["official_reference_count"] >= 28_000
    assert manifest["summary"]["typed_operation_count"] >= 278
    assert manifest["summary"]["workflow_count"] == 11
    assert manifest["summary"]["independently_verified_workflow_count"] == 0

    maya = manifest["hosts"]["maya"]
    assert maya["access"]["live_native_catalog"] is True
    assert maya["access"]["generic_native_call"] is True
    assert maya["access"]["complete_host_script"] is True
    assert maya["official_references"]["detailed_count"] > 2_000
    assert maya["readiness"] == "workflow_defined_unverified"

    unity = manifest["hosts"]["unity"]
    assert unity["access"]["access_class"] == "typed"
    assert unity["access"]["generic_native_call"] is False

    photoshop = manifest["hosts"]["photoshop"]
    assert photoshop["access"]["ordinary_build_enabled"] is False
    assert photoshop["readiness"] == "disabled"


def test_every_supported_host_has_a_versioned_workflow_contract(tmp_path) -> None:
    catalog = validate_workflow_catalog()
    assert catalog["valid"] is True
    assert catalog["host_count"] == 11
    assert not catalog["errors"]

    godot = PRODUCTION_WORKFLOWS["godot.scene_assembly"]
    assert godot.contract_version == "1.0.0"
    assert any(step.readback for step in godot.steps)
    plan = plan_dcc_workflow("godot.scene_assembly", workspace=tmp_path)
    assert plan["workflow_version"] == godot.contract_version
    assert plan["valid"] is True


def test_manifest_only_counts_integrity_bound_readback_receipts_as_verified(tmp_path) -> None:
    workflow = PRODUCTION_WORKFLOWS["godot.scene_assembly"]
    step_rows = [
        {
            "operation": step.operation,
            "ok": True,
            "readback": step.readback,
        }
        for step in workflow.steps
    ]
    parity = {check: True for check in workflow.parity_checks}
    integrity = {
        "schema": WORKFLOW_RECEIPT_SCHEMA,
        "checked_at": "2026-11-10T12:00:00+00:00",
        "workflow": workflow.key,
        "workflow_version": workflow.contract_version,
        "host": workflow.host,
        "session_port": 6011,
        "status": "verified",
        "steps": step_rows,
        "artifacts": [],
        "readback_complete": True,
        "artifact_readback_complete": True,
        "parity_results": parity,
        "parity_readback_complete": True,
        "missing_gates": [],
        "errors": [],
        "environment_fingerprint": "test-environment",
        "bridge_implementation": {"source_fingerprint": "test"},
        "workflow_contract_digest": stable_receipt_digest(asdict(workflow)),
    }
    receipt = {
        **integrity,
        "receipt_id": stable_receipt_digest(integrity),
        "integrity": integrity,
    }
    ledger_path = tmp_path / "workflows.json"
    ledger_path.write_text(json.dumps({
        "schema": WORKFLOW_LEDGER_SCHEMA,
        "receipts": {workflow.key: receipt},
    }), encoding="utf-8")

    manifest = build_dcc_capability_manifest(
        host="godot",
        workflow_ledger_path=str(ledger_path),
        qualification_ledger_path=str(tmp_path / "hosts.json"),
    )
    summary = manifest["hosts"]["godot"]["workflows"][0]
    assert summary["receipt_integrity_valid"] is True
    assert summary["independently_verified"] is True
    assert manifest["hosts"]["godot"]["readiness"] == "workflow_verified"

    receipt["parity_results"] = {}
    ledger_path.write_text(json.dumps({
        "schema": WORKFLOW_LEDGER_SCHEMA,
        "receipts": {workflow.key: receipt},
    }), encoding="utf-8")
    manifest = build_dcc_capability_manifest(
        host="godot",
        workflow_ledger_path=str(ledger_path),
        qualification_ledger_path=str(tmp_path / "hosts.json"),
    )
    summary = manifest["hosts"]["godot"]["workflows"][0]
    assert summary["receipt_integrity_valid"] is False
    assert summary["independently_verified"] is False


def test_godot_workflow_executes_with_versioned_independent_readback(tmp_path) -> None:
    workflow = PRODUCTION_WORKFLOWS["godot.scene_assembly"]

    def executor(_host, operation, _callable, _params, _session_port):
        payload = {"ok": True, "operation": operation}
        if operation == "workflow.inspect_scene_assembly":
            scene_path = tmp_path / "main.tscn"
            scene_path.write_text("[gd_scene format=3]\n", encoding="utf-8")
            payload["absolute_path"] = str(scene_path)
            payload["parity_checks"] = {check: True for check in workflow.parity_checks}
        return True, payload

    receipt = execute_dcc_workflow(
        workflow.key,
        workspace=tmp_path,
        session_port=6011,
        confirm_mutating=True,
        executor=executor,
    )

    assert receipt.status == "verified"
    assert receipt.workflow_version == workflow.contract_version
    assert receipt.integrity["workflow_version"] == workflow.contract_version
    validation = validate_workflow_receipt(workflow.key, receipt, check_artifacts=False)
    assert validation["valid"] is True


def test_headless_dcc_namespace_exposes_manifest_and_workflows(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "tech_connector.game_engine.integration.dcc_capability_manifest_service.workflow_receipt_ledger",
        lambda _path=None: {"receipts": {}},
    )
    monkeypatch.setattr(
        "tech_connector.game_engine.integration.dcc_capability_manifest_service.qualification_ledger",
        lambda _path=None: {"receipts": {}},
    )

    namespace = DccAPINamespace(object())
    manifest = namespace.capabilities("maya")
    workflows = namespace.host("maya").workflows()
    assert list(manifest["hosts"]) == ["maya"]
    assert workflows[0]["key"] == "maya.character_asset"


def test_host_mcp_facade_exposes_workflow_discovery_without_live_execution(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "tech_connector.game_engine.integration.dcc_capability_manifest_service.workflow_receipt_ledger",
        lambda _path=None: {"receipts": {}},
    )
    monkeypatch.setattr(
        "tech_connector.game_engine.integration.dcc_capability_manifest_service.qualification_ledger",
        lambda _path=None: {"receipts": {}},
    )

    facade = HostMcpFacade("godot", bridge=object(), environment={})
    manifest = facade.capability_manifest()
    workflows = facade.workflow_catalog()
    assert manifest["hosts"]["godot"]["official_references"]["entry_point_count"] == 1
    assert workflows["workflows"][0]["key"] == "godot.scene_assembly"
    assert workflows["workflows"][0]["requires_mutation_confirmation"] is True
