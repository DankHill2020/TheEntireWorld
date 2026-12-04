from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from tech_connector import api
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.industry_readiness_report_service import (
    INDUSTRY_READINESS_SCHEMA,
    _load_live_dcc_evidence,
    _animation_character_score,
    _platform_shipping_score,
)


def test_industry_readiness_api_is_fail_closed_and_current() -> None:
    report = api.industry_readiness_report(refresh=True)

    assert report["schema"] == INDUSTRY_READINESS_SCHEMA
    assert report["standalone_industry_parity"] is False
    assert report["overall_percent"] == round(
        sum(report["domain_scores"].values()) / len(report["domain_scores"])
    )
    assert "unreal_parity" in report["score_basis"]
    assert report["evidence"]["asset_type_count"] == 267
    assert report["evidence"]["asset_maturity_counts"] == {
            "runtime_ready": 255,
            "production_ready": 12,
    }
    assert not any(
        "Promote representative preview and experimental asset families" in blocker
        for blocker in report["priority_blockers"]
    )
    assert report["evidence"]["dcc"]["offline_api_qualified"] == 11
    assert report["evidence"]["dcc"]["failed"] == 0
    assert report["evidence"]["dcc"]["typed_operation_count"] == 327
    assert 0 <= report["evidence"]["dcc"]["live_host_verified"] <= 11
    assert report["evidence"]["dcc"]["live_host_verified"] == sum(
        row["valid"] for row in report["evidence"]["dcc"]["live_qualification"]["hosts"]
    )
    assert "realtime_fx" in report["evidence"]
    assert "runtime_platforms" in report["evidence"]
    assert "animation_characters" in report["evidence"]
    assert report["domain_scores"]["animation_characters"] == _animation_character_score(
        report["evidence"]["animation_characters"],
        report["evidence"]["character_production"],
    )
    assert report["domain_scores"]["platforms_shipping"] == _platform_shipping_score(
        report["evidence"]["runtime_platforms"]
    )
    assert report["priority_blockers"]


def test_platform_shipping_score_is_fail_closed_and_evidence_driven() -> None:
    assert _platform_shipping_score({"valid": False}) == 0
    windows = {
        "valid": True,
        "checks": {
            "all_reference_targets_reported": True,
            "supported_claims_have_builders": True,
            "unavailable_targets_not_claimed_supported": True,
            "current_host_package_executed": True,
            "windows_package_executed": True,
            "android_runtime_executed": False,
            "android_app_bundle_deployed": False,
            "web_runtime_executed": False,
            "full_reference_hardware_matrix": False,
        },
    }
    assert _platform_shipping_score(windows) == 36
    windows["checks"].update({
        "android_runtime_executed": True,
        "android_app_bundle_deployed": True,
        "web_runtime_executed": True,
        "full_reference_hardware_matrix": True,
    })
    assert _platform_shipping_score(windows) == 72
    windows["windows_renderer_qualification"] = {
        "valid": True, "status": "passed", "backend": "d3d12",
    }
    assert _platform_shipping_score(windows) == 76


def test_animation_character_score_requires_source_and_native_runtime_evidence() -> None:
    assert _animation_character_score({"valid": False}) == 50
    source = {"valid": True, "source_contract_passed": True, "native_runtime_executed": False}
    assert _animation_character_score(source) == 62
    source["native_runtime_executed"] = True
    assert _animation_character_score(source) == 72
    assert _animation_character_score(source, {"valid": True}) == 84


def test_industry_readiness_credits_only_valid_character_and_fx_authoring_receipts() -> None:
    report = api.industry_readiness_report(refresh=True)

    assert report["evidence"]["character_production"]["valid"] is True
    assert report["evidence"]["fx_authoring"]["valid"] is True
    assert report["domain_scores"]["animation_characters"] == 84
    assert report["domain_scores"]["fx_simulation"] == 82


def test_live_dcc_evidence_counts_only_current_valid_receipts(monkeypatch) -> None:
    import tech_connector.game_engine.integration.industry_readiness_report_service as service

    monkeypatch.setattr(service, "qualification_ledger", lambda: {
        "path": "qualification-ledger.json",
        "receipts": {"maya": {"host": "maya"}, "blender": {"host": "blender"}},
    })
    monkeypatch.setattr(
        service,
        "validate_host_qualification_receipt",
        lambda host, _receipt, **_kwargs: {
            "valid": host == "maya",
            "status": "valid" if host == "maya" else "invalid",
            "gates": [] if host == "maya" else ["live_session_unavailable"],
            "receipt_id": "maya-receipt" if host == "maya" else "",
            "age_seconds": 1.0,
            "live_sessions": [{"port": 7001}] if host == "maya" else [],
        },
    )

    evidence = _load_live_dcc_evidence()

    assert evidence["recorded_hosts"] == 2
    assert evidence["live_host_verified"] == 1
    assert next(row for row in evidence["hosts"] if row["host"] == "maya")["valid"] is True
    assert next(row for row in evidence["hosts"] if row["host"] == "blender")["valid"] is False


def test_industry_readiness_api_includes_performance_health() -> None:
    report = api.industry_readiness_report()

    assert "ui_performance" in report["evidence"]
    assert "local_model_performance" in report["evidence"]


def test_industry_readiness_is_available_through_editor_api() -> None:
    with TemporaryDirectory() as directory:
        editor = TCEditorAPI(Path(directory))
        assert "industry_readiness_report" in editor.capability_contract()["launch_operations"]
        assert editor.industry_readiness_report()["schema"] == INDUSTRY_READINESS_SCHEMA


def test_content_production_qualification_is_public_api() -> None:
    assert callable(api.qualify_content_production)
