from tech_connector.game_engine.integration.native_editor_asset_qualification_service import (
    qualify_native_editor_assets,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    build_unreal_parity_scorecard,
)


def test_native_editor_assets_qualify_prompt_and_content_browser_workflows(tmp_path):
    result = qualify_native_editor_assets(tmp_path / "qualification", scale_sample_count=1_000)

    assert result["status"] == "passed"
    assert result["success_rate"] == 1.0
    assert all(result["tasks"].values())
    assert result["performance"]["qualified"] is True
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=[result["receipt"]])
    editor = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "traditional_editor_ux")
    asset_gate = next(gate for gate in editor["gates"] if gate["gate_id"] == "ux.assets")
    assert asset_gate["status"] == "passed"
    assert editor["score"] == 15


def test_native_editor_asset_qualification_is_exposed_by_public_api(tmp_path):
    from tech_connector.api import qualify_native_editor_assets as qualify

    result = qualify(tmp_path / "public", scale_sample_count=1_000)

    assert result["status"] == "passed"
    assert result["receipt"]["gate_id"] == "ux.assets"
