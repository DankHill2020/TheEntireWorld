from tech_connector.game_engine.integration.native_editor_viewport_qualification_service import (
    qualify_native_editor_viewport,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    build_unreal_parity_scorecard,
)


def test_native_editor_viewport_qualifies_prompt_and_user_tool_workflows(tmp_path):
    result = qualify_native_editor_viewport(tmp_path / "qualification")

    assert result["status"] == "passed"
    assert result["success_rate"] == 1.0
    assert all(result["tasks"].values())
    assert {
        "prompt_actor_placement_and_grid_snap",
        "exact_multi_selection",
        "prompt_snapped_multi_transform",
        "user_tool_snapping_matches_prompt_backend",
        "locked_actor_edit_protection",
        "visibility_isolation_and_restore",
        "duplicate_delete_identity_safety",
        "saved_level_transform_undo",
        "natural_language_operation_resolution",
        "shared_public_capability_contract",
    } == set(result["tasks"])
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=[result["receipt"]])
    editor = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "traditional_editor_ux")
    viewport_gate = next(gate for gate in editor["gates"] if gate["gate_id"] == "ux.viewport")
    assert viewport_gate["status"] == "passed"
    assert editor["score"] == 25


def test_native_editor_viewport_qualification_is_exposed_by_public_api(tmp_path):
    from tech_connector.api import qualify_native_editor_viewport as qualify

    result = qualify(tmp_path / "public")

    assert result["status"] == "passed"
    assert result["receipt"]["gate_id"] == "ux.viewport"
