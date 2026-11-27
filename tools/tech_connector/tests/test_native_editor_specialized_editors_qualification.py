from tech_connector.game_engine.integration.native_editor_specialized_editors_qualification_service import (
    qualify_native_editor_specialized_editors,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    build_unreal_parity_scorecard,
)


def test_specialized_editors_qualify_shared_prompt_and_user_tool_workflows(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    result = qualify_native_editor_specialized_editors(tmp_path / "qualification")

    assert result["status"] == "passed", result["errors"]
    assert result["success_rate"] == 1.0
    assert all(result["tasks"].values())
    assert set(result["authored_assets"]) == {"graph", "animation", "effect", "sequence"}

    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=[result["receipt"]])
    editor = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "traditional_editor_ux")
    gate = next(row for row in editor["gates"] if row["gate_id"] == "ux.specialized_editors")
    assert gate["status"] == "passed"
    assert editor["score"] == 20


def test_specialized_editor_qualification_is_exposed_by_public_api(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from tech_connector.api import qualify_native_editor_specialized_editors as qualify

    result = qualify(tmp_path / "public")

    assert result["status"] == "passed", result["errors"]
    assert result["receipt"]["gate_id"] == "ux.specialized_editors"
