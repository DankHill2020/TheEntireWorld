from pathlib import Path

from tech_connector.game_engine.integration.action_motion_facial_qualification_service import (
    REQUIRED_ACTION_CLIPS,
    qualify_action_motion_facial,
)


def test_action_motion_breadth_passes_while_native_facial_gap_fails_closed(tmp_path):
    result = qualify_action_motion_facial(Path(__file__).resolve().parents[2], tmp_path / "evidence")
    assert result["checks"]["action_clip_family_complete"] is True
    assert result["checks"]["action_semantic_events_complete"] is True
    assert result["metrics"]["action_clip_count"] == len(REQUIRED_ACTION_CLIPS)
    assert result["checks"]["starter_face_targets_present"] is True
    assert result["checks"]["native_morph_records_compiled"] is False
    assert result["status"] == "failed"
    assert "native_morph_records_compiled" in result["failed_checks"]


def test_action_motion_facial_qualification_is_prompt_accessible():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )
    assert native_editor_operation_catalog()["native.qualify_action_motion_facial"].mutates_project is False
    assert native_editor_operation_from_text(
        "Confirm our action motion and facial animation quality against Unreal"
    ) == "native.qualify_action_motion_facial"
