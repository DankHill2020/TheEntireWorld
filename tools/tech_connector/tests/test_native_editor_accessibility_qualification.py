from tech_connector.game_engine.integration.native_editor_accessibility_qualification_service import (
    qualify_native_editor_accessibility,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import build_unreal_parity_scorecard


def test_editor_accessibility_and_latency_qualify_fail_closed_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    result = qualify_native_editor_accessibility(
        tmp_path / "qualification", interaction_budget_ms=250.0, sample_count=10,
    )

    assert result["status"] == "passed", result["diagnostics"]
    assert result["success_rate"] == 1.0
    assert all(result["tasks"].values())
    assert result["diagnostics"]["interaction_latency"]["p95_ms"] <= 250.0
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=[result["receipt"]])
    editor = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "traditional_editor_ux")
    gate = next(row for row in editor["gates"] if row["gate_id"] == "ux.accessibility_latency")
    assert gate["status"] == "passed"


def test_editor_accessibility_qualification_is_exposed_by_public_api(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from tech_connector.api import qualify_native_editor_accessibility as qualify

    result = qualify(tmp_path / "public", interaction_budget_ms=250.0, sample_count=10)

    assert result["status"] == "passed", result["diagnostics"]
    assert result["receipt"]["gate_id"] == "ux.accessibility_latency"
