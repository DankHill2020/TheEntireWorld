from __future__ import annotations

import json

from tech_connector.game_engine.integration import unreal_parity_readiness_service as service


def test_readiness_discovers_evidence_and_returns_executable_external_steps(monkeypatch, tmp_path):
    evidence = tmp_path / ".tech_connector" / "qualification"
    evidence.mkdir(parents=True)
    (evidence / "receipt.json").write_text(json.dumps({
        "schema": "tech_connector.unreal_parity_evidence.v1",
        "gate_id": "prompt.cloud_models",
        "status": "failed",
        "unreal_reference": "5.8",
        "benchmark_id": "cloud",
        "verified_at": "2026-11-26T00:00:00+00:00",
        "artifacts": [],
    }), encoding="utf-8")
    monkeypatch.setattr(service, "load_latest_playable_project_qualification", lambda *_args: {})

    result = service.assess_unreal_parity_readiness(tmp_path)

    cloud = next(row for row in result["blocked_gates"] if row["gate_id"] == "prompt.cloud_models")
    assert result["evidence_receipt_count"] == 1
    assert cloud["closure"]["preview_operation"] == "native.preview_cloud_model_parity"
    assert cloud["closure"]["qualification_operation"] == "native.qualify_cloud_model_parity"
    assert "Explicit approval" in cloud["closure"]["required_inputs"][1]


def test_readiness_is_available_from_editor_and_natural_prompt():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )

    operation = native_editor_operation_catalog()["native.assess_unreal_parity"]
    assert operation.mutates_project is False
    assert native_editor_operation_from_text(
        "Show our Unreal parity status and what is left"
    ) == "native.assess_unreal_parity"
