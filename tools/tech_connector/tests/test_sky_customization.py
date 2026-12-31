from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tech_connector.game_engine.rendering.lighting_profile_service import resolve_sky_customization
from tech_connector.ui.game_engine.engine_workspace import WorldSettingsPanel


def _application() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_sky_customization_resolves_complete_preset_and_explicit_horizon() -> None:
    rendering, sun = resolve_sky_customization({
        "lighting_profile": "golden_hour",
        "horizon_color": [0.8, 0.3, 0.1],
        "cloud_coverage": 0.7,
    })

    assert rendering["lighting_profile"] == "golden_hour"
    assert rendering["horizon_color"] == [0.8, 0.3, 0.1]
    assert rendering["cloud_coverage"] == 0.7
    assert rendering["realistic_sky"] is True
    assert sun["intensity"] > 0.0


def test_world_settings_round_trip_updates_runtime_sky_and_sun() -> None:
    _application()
    panel = WorldSettingsPanel()
    panel.load_settings({}, {
        "rendering": {
            "quality": "high", "lighting_profile": "golden_hour",
            "sky_color": [0.1, 0.2, 0.3], "horizon_color": [0.8, 0.3, 0.1],
            "cloud_coverage": 0.7,
        },
        "entities": [{
            "name": "Sun", "role": "directional_light",
            "light": {"direction": [-0.8, -0.2, -0.3], "color": [1.0, 0.4, 0.1], "intensity": 5.0},
        }],
    })

    saved = panel.settings()
    runtime = panel.apply_to_runtime_world({"rendering": {"quality": "high"}, "entities": []})

    assert saved["lighting_profile"] == "golden_hour"
    assert saved["sky_rendering"]["horizon_color"] == pytest.approx([0.8, 0.3, 0.1], abs=2e-5)
    assert runtime["rendering"]["quality"] == "high"
    assert runtime["rendering"]["cloud_coverage"] == 0.7
    assert runtime["entities"][0]["role"] == "directional_light"
    assert runtime["entities"][0]["light"]["intensity"] == 5.0


def test_sky_uses_texture_source_for_player_and_retains_editor_identity(tmp_path):
    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
    from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime, _decode
    from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument, save_federated_scene
    from PySide6.QtGui import QImage

    _application()
    texture = tmp_path / "Blue sky.png"
    image = QImage(32, 16, QImage.Format.Format_RGB32)
    image.fill(0xff2080ff)
    assert image.save(str(texture))
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    record = database.register_asset(texture, "tc.texture")
    panel = WorldSettingsPanel(tmp_path, database)
    panel.skybox.setText(record.asset_id)
    assert panel.settings()["skybox_asset_id"] == record.asset_id
    assert texture.samefile(panel.sky_rendering_settings()["environment_texture"])
    panel.load_settings({}, {"rendering": {"environment_texture": str(texture)}})
    assert panel.skybox.text() == record.asset_id
    for source in (record.asset_id, texture.name):
        scene = tmp_path / "day.tcscene"
        runtime = {"rendering": {"environment_texture": source}}
        save_federated_scene(scene, FederatedSceneDocument(name="Day", metadata={"runtime_world": runtime}))
        receipt = compile_tcscene_for_runtime(scene, tmp_path / "cache" / "game.tcruntime")
        rows = [line.split("\t") for line in receipt.runtime_manifest.read_text(encoding="utf-8").splitlines()]
        panorama = next(row[6] for row in rows if row[0] == "RENDERSETTINGS")
        assert texture.samefile(_decode(next(row[3] for row in rows if row[:2] == ["ASSET", panorama])))
    database.unregister_asset(record.asset_id)
    with pytest.raises(ValueError, match="Sky texture"):
        compile_tcscene_for_runtime(scene, _document=FederatedSceneDocument(name="Missing", metadata={
            "runtime_world": {"rendering": {"environment_texture": record.asset_id}}
        }))


def test_time_of_day_and_weather_are_independent_edits():
    from tech_connector.game_engine.rendering.lighting_profile_service import lighting_at_hour

    _application()
    panel = WorldSettingsPanel()
    panel.load_settings({}, {"rendering": {"render_look": "filmic", "cloud_speed": 0.067,
                                           "weather": "snow", "exposure": 1.45}})
    panel.time_of_day.setValue(18)
    panel.apply_hour.click()
    sunset = panel.sky_sun_settings()
    panel.time_of_day.setValue(12)
    panel.apply_hour.click()
    noon = panel.sky_sun_settings()
    assert noon["direction"][1] < sunset["direction"][1]
    assert noon["color"] != sunset["color"]
    rendering = panel.sky_rendering_settings()
    assert rendering["weather"] == "snow"
    assert rendering["cloud_speed"] == pytest.approx(0.067)
    assert rendering["exposure"] == pytest.approx(1.45)
    assert lighting_at_hour(0) == lighting_at_hour(24)
    with pytest.raises(ValueError):
        lighting_at_hour(float("nan"))


def test_weather_round_trip_reaches_pie_and_packaged_settings(tmp_path):
    from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
    from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument, save_federated_scene

    _application()
    panel = WorldSettingsPanel()
    initial = {"render_look": "filmic", "weather_intensity": 0.87, "wind_speed": -4.3,
               "skybox_visible": False, "skybox_rotation": 154.5, "reflection_strength": 0.84,
               "surface_wetness": 0.23, "distance_fog": 0.0095}
    panel.load_settings({}, {"rendering": initial})
    panel.look.weather.setCurrentIndex(panel.look.weather.findData("rain"))
    runtime = panel.apply_to_runtime_world({"rendering": initial}, look_only=True)
    assert runtime["rendering"] == {**initial, "weather": "rain"}
    panel.look.revert.click()
    assert panel.look.apply_to(runtime["rendering"]) == initial
    scene = tmp_path / "rain.tcscene"
    save_federated_scene(scene, FederatedSceneDocument(name="Rain", metadata={"runtime_world": runtime}))
    for fast in (False, True):
        receipt = compile_tcscene_for_runtime(scene, _pie_fast=fast)
        row = next(line.split("\t") for line in receipt.runtime_manifest.read_text(encoding="utf-8").splitlines()
                   if line.startswith("RENDERSETTINGS\t"))
        assert row[54:] == ["1", "0.84", "0.0095", "0", "154.5", "rain", "0.87", "-4.3", "0.23"]


@pytest.mark.parametrize("setting", [
    {"weather": "typo"}, {"weather_intensity": 1.1}, {"surface_wetness": -1.0},
    {"wind_speed": float("nan")}, {"skybox_rotation": float("inf")}, {"reflection_strength": -0.1},
    {"distance_fog": True}, {"skybox_visible": 1}, {"sky_lighting": "yes"},
])
def test_invalid_environment_controls_are_rejected(setting):
    with pytest.raises(ValueError):
        resolve_sky_customization(setting)


@pytest.mark.parametrize("flags", [
    {"screen_space_reflections": True}, {"screen_space_bounce": True},
    {"weather_shelter": True, "initial_snow_cover": 0.25, "snow_accumulation_seconds": 75},
    {"screen_space_reflections": True, "screen_space_bounce": True, "weather_shelter": True},
])
def test_editor_lighting_and_full_player_use_same_records(tmp_path, flags):
    from tech_connector.game_engine.runtime.tc_player_build_service import (
        compile_preview_lighting, compile_tcscene_for_runtime,
    )
    from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument

    world = {
        "rendering": {"render_look": "filmic", "weather": "rain", **flags},
        "entities": [{"name": "Lantern", "light": {"type": "point", "range": 6}},
                     {"name": "Key", "light": {"type": "directional"}},
                     {"name": "Solid", "render": {"mesh": "builtin:cube"}}],
    }
    scene = tmp_path / "Lantern.tcscene"
    document = FederatedSceneDocument(name="Lantern", metadata={"runtime_world": world})
    look = tmp_path / "lights.tcruntime"
    assert compile_preview_lighting(scene, document, look)
    data = look.read_text(encoding="utf8").splitlines()
    assert len(data) == 4 and data[0] == "TCRUNTIME\t1"
    columns = data[1].split("\t")
    assert columns[63:65] == [str(int(flags.get(key, False))) for key in (
        "screen_space_reflections", "screen_space_bounce")]
    if flags.get("weather_shelter"):
        assert columns[65:] == ["1", str(flags.get("initial_snow_cover", 0)),
                                str(flags.get("snow_accumulation_seconds", 0))]
    for fast in (True, False):
        receipt = compile_tcscene_for_runtime(scene, _document=document, _pie_fast=fast)
        full = receipt.runtime_manifest.read_text(encoding="utf8").splitlines()
        assert sorted(data[1:]) == sorted(row for row in full if row.startswith(("LIGHT\t", "RENDERSETTINGS\t")))


@pytest.mark.parametrize("change", [
    {"screen_space_bounce": 1}, {"screen_space_reflections": "yes"}, {"weather_shelter": 0},
    {"snow_accumulation_seconds": -1}, {"initial_snow_cover": float("nan")},
])
def test_invalid_preview_light_controls(change):
    from tech_connector.game_engine.rendering.lighting_profile_service import resolve_lighting_settings

    with pytest.raises(ValueError):
        resolve_lighting_settings(change)


def test_shared_material_content_is_hashed_once_per_compile(monkeypatch, tmp_path):
    from tech_connector.game_engine.runtime import tc_player_build_service as player

    texture = tmp_path / "paint.png"
    texture.write_bytes(b"version one")
    shared = {"base_color_texture": str(texture)}
    sources = []
    read_hash = player._source_hash

    def counted(source, blobs):
        sources.append(source)
        return read_hash(source, blobs)

    monkeypatch.setattr(player, "_source_hash", counted)

    def compile_hash():
        rows = player._runtime_assets([{"render": shared}] * 16, {}, {}, [])
        return next(row["content_hash"] for row in rows if row["source"] == str(texture))

    previous = compile_hash()
    assert sources.count(str(texture)) == 1
    texture.write_bytes(b"version two")
    assert compile_hash() != previous
    assert sources.count(str(texture)) == 2
