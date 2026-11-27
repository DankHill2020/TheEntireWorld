import pytest

from tech_connector.game_engine.assets.audio_asset_service import (
    attenuation_defaults,
    audio_mixer_defaults,
    evaluate_audio_mix,
    evaluate_spatial_audio,
)
from tech_connector.game_engine.assets.ui_document_asset_service import accessible_focus_order
from tech_connector.game_engine.integration.native_editor_operation_service import (
    native_editor_operation_catalog,
    native_editor_operation_from_text,
)


def test_audio_mix_applies_hierarchy_snapshot_solo_and_limiter():
    mixer = audio_mixer_defaults()
    mixer["groups"][1]["volume_db"] = -6.0
    mixer["snapshots"].append({"id": "quiet", "group_overrides": {"music": {"volume_db": -18.0}}})
    normal = evaluate_audio_mix(mixer, {"music": 1.0, "sfx": 1.0})
    quiet = evaluate_audio_mix(mixer, {"music": 1.0, "sfx": 1.0}, snapshot_id="quiet")
    assert quiet["groups"]["music"]["output_linear"] < normal["groups"]["music"]["output_linear"]
    assert normal["master_output_linear"] < normal["master_pre_limiter_linear"]

    mixer["groups"][1]["solo"] = True
    solo = evaluate_audio_mix(mixer, {"music": 0.5, "sfx": 0.5})
    assert solo["groups"]["music"]["audible"]
    assert not solo["groups"]["sfx"]["audible"]
    with pytest.raises(ValueError, match="Unknown mixer group"):
        evaluate_audio_mix(mixer, {"missing": 1.0})


def test_spatial_audio_tracks_distance_side_reverb_and_occlusion():
    attenuation = attenuation_defaults()
    attenuation["occlusion"]["enabled"] = True
    near = evaluate_spatial_audio(attenuation, source_position=(2, 0, 0))
    far = evaluate_spatial_audio(attenuation, source_position=(40, 0, 0))
    left = evaluate_spatial_audio(attenuation, source_position=(-10, 5, 0))
    right = evaluate_spatial_audio(attenuation, source_position=(10, 5, 0))
    blocked = evaluate_spatial_audio(attenuation, source_position=(2, 0, 0), occluded=True)
    assert near["gain"] > far["gain"]
    assert near["reverb_send"] < far["reverb_send"]
    assert left["left_gain"] > left["right_gain"]
    assert right["right_gain"] > right["left_gain"]
    assert blocked["gain"] < near["gain"]


def test_accessible_focus_order_hides_nonresponsive_controls():
    document = {
        "canvas": {"size": [1280, 720], "safe_area": [16, 16, 16, 16]},
        "widgets": [
            {"id": "play", "type": "button", "anchor": [0.5, 0.5], "pivot": [0.5, 0.5], "offset": [0, 0], "size": [160, 52], "accessible_name": "Play", "on_activate": "play", "tab_index": 2},
            {"id": "options", "type": "button", "anchor": [0.5, 0.5], "pivot": [0.5, 0.5], "offset": [0, 70], "size": [160, 52], "accessible_name": "Options", "on_activate": "options", "tab_index": 1, "min_viewport_width": 800},
        ],
    }
    assert [row["id"] for row in accessible_focus_order(document, viewport=(1280, 720))] == ["options", "play"]
    assert [row["id"] for row in accessible_focus_order(document, viewport=(390, 844))] == ["play"]


@pytest.mark.parametrize(("prompt", "operation"), [
    ("Preview this audio mix with the combat snapshot", "native.preview_audio_mix"),
    ("Show the spatial sound falloff and occlusion here", "native.preview_spatial_audio"),
    ("What is the gamepad focus order for this menu?", "native.ui_focus_order"),
    ("Preview this UI at a responsive mobile viewport", "native.preview_ui_document"),
])
def test_audio_ui_prompts_resolve_to_the_user_facing_tools(prompt, operation):
    assert native_editor_operation_from_text(prompt) == operation
    assert operation in native_editor_operation_catalog()
