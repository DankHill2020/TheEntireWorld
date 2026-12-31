"""Exercise hard-surface authoring through the same API used by Garden levels."""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.material_asset_service import material_finish, material_preset
from tech_connector.game_engine.authoring.game_template_service import preview_template_world
from tech_connector.game_engine.runtime.player_actor_records import _attachment_records
from tech_connector.game_engine.runtime.player_vehicle_records import prepare_vehicle_rigs
from tech_connector.game_engine.runtime.tc_player_build_service import _entity_records
from tech_connector.ui.game_engine.asset_editors.materials import MaterialPreviewEditorWidget


def test_material_instances_keep_their_finish_in_render_records(tmp_path):
    api = TCEditorAPI(tmp_path)
    assert {"car_paint", "brushed_aluminum", "tire_rubber"} <= set(api.material_presets())
    paint = api.create_material("Paint", preset="car_paint")
    satin = api.create_material_instance(
        "Satin", paint.asset_id, overrides={"clear_coat_roughness": 0.56, "anisotropy": -0.65},
    )
    surface = api.material_finish(satin.asset_id)
    assert surface["metallic"] == 0.38
    assert surface["base_color"][0] == pytest.approx(0.01680737575)
    assert api.material_finish(paint.asset_id)["clear_coat_roughness"] == 0.16
    records = _entity_records({"name": "Panel", "render": surface}, [], [])
    render = next(line.split("\t") for line in records if line.startswith("RENDER\t"))
    assert render[16] == "clear_coat"
    assert render[21:25] == ["1", "0.56", "0", "-0.65"]
    assert not {"base_color", "roughness", "metallic"} & api.material_finish(
        satin.asset_id, preserve_maps=True,
    ).keys()


@pytest.mark.parametrize("key,invalid", [
    ("clear_coat", 1.1), ("roughness", -0.2), ("ior", float("nan")),
    ("anisotropy", -1.3), ("base_color", "not a color"), ("shading_model", "hair"),
])
def test_surface_properties_must_be_executable(key, invalid):
    with pytest.raises(ValueError):
        material_finish({key: invalid})


def test_material_editor_controls_round_trip_and_respond():
    application = QApplication.instance() or QApplication([])
    editor = MaterialPreviewEditorWidget()
    for preset in ("car_paint", "brushed_aluminum", "tire_rubber", "tinted_glass", "glass"):
        editor.preset.setCurrentText(preset)
        editor._apply_preset()
        assert material_finish(editor.settings()) == material_finish(material_preset(preset))
    clear = editor.canvas.grab().toImage()
    editor.finish_controls["transmission"].setValue(0.3)
    assert editor.canvas.grab().toImage() != clear
    editor.load_settings(material_preset("brushed_aluminum"))
    before = editor.canvas.grab().toImage()
    editor.finish_controls["anisotropy"].setValue(-0.68)
    assert editor.settings()["anisotropy"] == -0.68
    assert editor.canvas.grab().toImage() != before
    editor.deleteLater()
    application.processEvents()


def test_starter_keeps_its_atlas_and_retro_vehicles_keep_existing_shading():
    def vehicle(style):
        world = preview_template_world("vehicle", "none", visual_style=style)
        return next(e["render"] for e in world["entities"] if e.get("role") == "player_vehicle")

    car = vehicle("")
    assert car["clear_coat"] == 1 and car["clear_coat_roughness"] == 0.16
    assert car["roughness_texture"] and car["metallic_texture"]
    assert car["roughness"] == car["metallic"] == 1
    assert car["base_color"] == [1, 1, 1]
    assert not vehicle("pixel_8bit").get("clear_coat")


def test_window_tint_and_roughness_are_independent_of_body_finish(tmp_path):
    api = TCEditorAPI(tmp_path)
    glass = api.create_material("Canopy", preset="tinted_glass")
    clear = api.create_material_instance(
        "Clear", glass.asset_id, overrides={"base_color": "#e0faff", "roughness": .05, "transmission": .95},
    )
    pane = api.material_finish(glass.asset_id)
    assert pane["transmission"] == pytest.approx(.52)
    assert api.material_finish(clear.asset_id)["transmission"] == pytest.approx(.76)
    assert api.material_finish(clear.asset_id)["base_color"] != pane["base_color"]
    assert api.material_finish(clear.asset_id)["roughness"] == .05
    assert api.material_finish(glass.asset_id) == pane
    assert pane["shading_model"] == "thin_translucent"
    for invalid in ({"opacity": 2}, {"transmission": -.1}, {"blend_mode": "opaque"}):
        with pytest.raises(ValueError):
            material_finish({**material_preset("tinted_glass"), **invalid})


@pytest.mark.parametrize("style", ("", "pixel_8bit"))
def test_coupe_materials_and_wheels_follow_their_own_bindings(tmp_path, style):
    world = preview_template_world("vehicle", "none", visual_style=style)
    actors = world["entities"]
    car = next(e for e in actors if e.get("role") == "player_vehicle")
    panels = [e for e in actors if e.get("role") == "vehicle_surface"]
    assert len(panels) == 2
    mounts = _attachment_records(actors)
    for part in panels:
        assert any(row.startswith(f"ATTACH\t{part['name']}\t{car['name']}\t") and row.endswith("\t1")
                   for row in mounts)
    glass = next(e for e in panels if e["name"].endswith(".Glass"))
    trim = next(e for e in panels if e["name"].endswith(".Trim"))
    assert len({e["render"]["mesh"] for e in (car, trim, glass)}) == 3
    assert trim["render"]["emission_texture"]
    if style:
        assert all("summit_pixel_" in e["render"]["mesh"] for e in (car, trim, glass))
        assert "transmission" not in glass["render"]
    else:
        records = _entity_records(glass, [], [])
        render = next(line.split("\t") for line in records if line.startswith("RENDER\t"))
        assert render[16] == "thin_translucent"
        assert render[9] == "0" and render[25:27] == ["0.52", "1.52"]
        assert not any(render[10:15])
    graphs = [("tick", operation) for operation in world["tick"]]
    prepare_vehicle_rigs(tmp_path / "Assets" / "garage.tcscene", world, actors, graphs)
    wheels = [e for e in actors if e.get("role") == "vehicle_wheel"]
    assert len(wheels) == 4
    for wheel in wheels:
        mesh = Path(wheel["render"]["mesh"])
        assert mesh.is_file() and mesh.name.endswith("_v1.obj" if style else "_v2.obj")
    rig = car["vehicle_rig"]
    for wheel in rig["wheels"]:
        crush = rig["mass"] * 9.81 / (len(wheels) * wheel["radial_stiffness"])
        assert wheel["mount_position"][1] + crush == pytest.approx(0.56)

