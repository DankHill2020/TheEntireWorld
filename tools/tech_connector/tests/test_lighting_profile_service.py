from __future__ import annotations

import pytest

from tech_connector.game_engine.rendering.lighting_profile_service import (
    RENDER_LOOK_LABELS,
    apply_render_look,
    lighting_profile,
    lighting_profile_groups,
    lighting_profiles,
    resolve_lighting_settings,
)


def test_default_profiles_are_stable_and_cover_core_art_directions() -> None:
    assert [item.profile_id for item in lighting_profiles()] == [
        "daylight", "overcast", "golden_hour", "moonlight", "studio_neutral", "toon", "unlit_reference",
        "sunrise", "midday_hard", "sunset", "blue_hour", "storm", "desert", "snow",
        "studio_softbox", "studio_warm", "studio_cool", "product_high_key", "product_low_key",
        "rim_showcase", "cinematic_teal_orange", "noir", "horror", "sci_fi", "candlelight",
        "anime_day", "neon_night", "silhouette",
    ]
    grouped = [p.profile_id for _, profiles in lighting_profile_groups() for p in profiles]
    assert sorted(grouped) == sorted(p.profile_id for p in lighting_profiles())
    assert lighting_profile(None).profile_id == "daylight"


def test_profile_values_are_defaults_and_explicit_scene_values_win() -> None:
    rendering, sun = resolve_lighting_settings({"lighting_profile": "golden-hour", "exposure": 1.8})
    assert rendering["lighting_profile"] == "golden_hour"
    assert rendering["exposure"] == 1.8
    assert rendering["atmosphere_enabled"] is True
    assert sun["intensity"] == 5.0


def test_unknown_profile_is_actionable() -> None:
    with pytest.raises(ValueError, match="Available profiles"):
        lighting_profile("mystery")

@pytest.mark.parametrize("look", RENDER_LOOK_LABELS)
def test_looks_are_reversible_and_preserve_art_direction(look):
    from copy import deepcopy
    original = {
        "quality": "performance", "upscaler": "tc_temporal", "output_width": 1600, "output_height": 900,
        "exposure": 0.8, "lighting_profile": "moonlight", "sky_color": [0.5, 0.4, 0.2],
        "color_saturation": 0.92, "dynamic_resolution": True, "sharpness": 0.25,
    }
    saved = deepcopy(original)
    settings = apply_render_look(original, look)
    assert original == saved
    assert settings["exposure"] == saved["exposure"]
    assert settings["sky_color"] == saved["sky_color"]
    assert resolve_lighting_settings(settings)[1] == resolve_lighting_settings(saved)[1]
    assert apply_render_look(settings, look) == settings
    for other in RENDER_LOOK_LABELS:
        assert apply_render_look(settings, other) == apply_render_look(original, other)
    assert apply_render_look(settings, "classic") == dict(saved, render_look="classic")


@pytest.mark.parametrize("look, size, colors", [
    ("pixel_8bit", (320, 180), 32),
    ("pixel_16bit", (426, 240), 256),
])
def test_pixel_settings_reach_the_same_native_manifest_as_play_in_editor(tmp_path, look, size, colors):
    from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
    from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument, save_federated_scene

    scene = tmp_path / "look.tcscene"
    settings = {"render_look": look, "toon_bands": 6, "exposure": 1.2}
    document = FederatedSceneDocument(name="Look", metadata={"runtime_world": {"rendering": settings}})
    save_federated_scene(scene, document)
    for fast in (False, True):
        receipt = compile_tcscene_for_runtime(scene, tmp_path / f"look{fast}.tcruntime", _pie_fast=fast)
        row = next(line for line in receipt.runtime_manifest.read_text(encoding="utf8").splitlines()
                   if line.startswith("RENDERSETTINGS\t")).split("\t")
        assert (row[1], row[4], row[12], row[21]) == ("native", "1.2", "toon", "6")
        assert tuple(map(int, row[31:33])) == size
        assert row[33:36] == ["nearest", "1", "0"]
        assert row[49:] == ["filmic", str(colors), "ordered", "0", "1"]


@pytest.mark.parametrize("setting", [
    {"render_look": "undefined"}, {"tone_mapper": "undefined"}, {"palette_limit": 33},
    {"contact_occlusion": float("nan")}, {"dithering": "temporal"}, {"pixel_sky": "no"},
])
def test_invalid_look_controls_cannot_silently_select_a_different_render_mode(setting):
    with pytest.raises(ValueError):
        resolve_lighting_settings(setting)
