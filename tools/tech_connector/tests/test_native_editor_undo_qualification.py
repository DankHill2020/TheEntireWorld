from tech_connector.game_engine.integration.native_editor_undo_qualification_service import (
    qualify_native_editor_undo_recovery,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    build_unreal_parity_scorecard,
)


def test_native_editor_undo_recovery_qualifies_real_public_workflows(tmp_path):
    result = qualify_native_editor_undo_recovery(tmp_path / "qualification")

    assert result["status"] == "passed"
    assert result["success_rate"] == 1.0
    assert result["tasks"] == {
        "restart_persistent_undo": True,
        "restart_persistent_redo": True,
        "modified_asset_round_trip": True,
        "grouped_sequence_single_undo": True,
        "active_tab_target_lock": True,
        "failed_edit_does_not_commit_checkpoint": True,
        "atomic_checkpoint_manifests": True,
    }
    scorecard = build_unreal_parity_scorecard(
        tmp_path,
        receipts=[result["receipt"]],
    )
    editor = next(
        row
        for row in scorecard["dimensions"]
        if row["dimension_id"] == "traditional_editor_ux"
    )
    undo_gate = next(
        gate for gate in editor["gates"] if gate["gate_id"] == "ux.undo_recovery"
    )
    assert undo_gate["status"] == "passed"
    assert editor["score"] == 15


def test_native_editor_undo_qualification_is_exposed_by_public_api(tmp_path):
    from tech_connector.api import qualify_native_editor_undo_recovery as qualify

    result = qualify(tmp_path / "public")

    assert result["status"] == "passed"
    assert result["receipt"]["gate_id"] == "ux.undo_recovery"
