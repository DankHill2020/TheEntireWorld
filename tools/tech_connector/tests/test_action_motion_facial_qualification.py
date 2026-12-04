from pathlib import Path

from tech_connector.game_engine.integration.action_motion_facial_qualification_service import (
    REQUIRED_ACTION_CLIPS,
    _native_runtime_command,
    qualify_action_motion_facial,
)


def test_action_motion_breadth_and_native_morph_curves_qualify(tmp_path):
    result = qualify_action_motion_facial(Path(__file__).resolve().parents[2], tmp_path / "evidence")
    assert result["checks"]["action_clip_family_complete"] is True
    assert result["checks"]["action_semantic_events_complete"] is True
    assert result["metrics"]["action_clip_count"] == len(REQUIRED_ACTION_CLIPS)
    assert result["checks"]["starter_face_targets_present"] is True
    assert result["checks"]["native_morph_records_compiled"] is True
    assert result["checks"]["native_morph_state_loaded"] is True
    assert result["checks"]["native_renderer_applies_morphs"] is True
    assert result["checks"]["speech_viseme_set_present"] is True
    assert result["checks"]["facial_animation_curves_present"] is True
    assert result["checks"]["native_morph_curves_compiled"] is True
    assert result["checks"]["native_morph_curves_loaded"] is True
    assert result["checks"]["native_morph_curves_sampled"] is True
    assert result["checks"]["native_binocular_gaze_evaluation"] is True
    assert result["status"] == "passed"
    assert result["failed_checks"] == []


def test_action_motion_facial_qualification_is_prompt_accessible():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )
    assert native_editor_operation_catalog()["native.qualify_action_motion_facial"].mutates_project is False
    assert native_editor_operation_from_text(
        "Confirm our action motion and facial animation quality against Unreal"
    ) == "native.qualify_action_motion_facial"


def test_native_facial_runtime_uses_player_cli_for_build_and_packaged_names(tmp_path):
    manifest = tmp_path / "face.tcruntime"
    for name in ("tc_player.exe", "TCPlayer.exe"):
        command = _native_runtime_command(tmp_path / name, manifest)
        assert command[1:] == [
            "--headless", "--scene", str(manifest), "--frames", "30",
        ]
