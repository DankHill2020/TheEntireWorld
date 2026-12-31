"""Persist, edit, compile and re-open real vehicle assets in an isolated project."""

import json

import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.runtime.tc_player_build_service import _compile_pie_runtime_if_changed
from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import vehicle_rig_preset


def _records(level, output):
    _compile_pie_runtime_if_changed(level.source_path, output)
    return [line.split("\t") for line in output.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("axles", [2, 3])
def test_linked_wheels_survive_reopen_and_invalidate_pie_without_rebinding(tmp_path, axles):
    api = TCEditorAPI(tmp_path)
    api.create_game_project_from_template(template_id="vehicle")
    level = next(row for row in api.database.list_assets() if row.asset_type == "tc.level")
    manifest = tmp_path / "wheel.tcruntime"
    default = _records(level, manifest)
    assert len([row for row in default if row[0] == "VEHICLEWHEEL"]) == 4
    assert not any("locomotion_idle" in row for row in default)
    definition = vehicle_rig_preset(axles)
    source = api.create_asset("tc.vehicle_rig", "Prototype", properties=definition)
    api.bind_level_vehicle_rig(level.asset_id, "PlayerVehicle", source.asset_id)
    rig = api.database.asset(source.asset_id)
    before = level.source_path.read_bytes()
    records = _records(level, manifest)
    wheels = {row[2]: row for row in records if row[0] == "VEHICLEWHEEL"}
    assert set(wheels) == {w["wheel_id"] for w in definition["wheels"]}
    assert all(any(r[:2] == ["RENDER", w[-1]] for r in records) for w in wheels.values())
    # Modify the actual file in the isolated project, keeping its sidecar.
    saved = json.loads(rig.source_path.read_text(encoding="utf-8"))
    row = saved["properties"]["wheels"][-1]
    key = row["wheel_id"]
    row["mount_position"][0] += .2
    row["radius"] = .425
    rig.source_path.write_text(json.dumps(saved), encoding="utf-8")
    refreshed = _records(level, manifest)
    changed = {row[2]: row for row in refreshed if row[0] == "VEHICLEWHEEL"}
    assert [k for k in wheels if wheels[k] != changed[k]] == [key]
    assert float(changed[key][3]) == pytest.approx(row["mount_position"][0])
    assert float(changed[key][6]) == pytest.approx(.425)
    mesh = next(r for r in refreshed if r[:2] == ["TRANSFORM", changed[key][-1]])
    assert list(map(float, mesh[-3:])) == pytest.approx([.85] * 3)
    assert level.source_path.read_bytes() == before
    rig.source_path.unlink()
    with pytest.raises(FileNotFoundError):
        _records(level, manifest)


def test_cargo_body_fit_preserves_surfaces_and_rejects_mismatched_wheels(tmp_path):
    api = TCEditorAPI(tmp_path)
    api.create_game_project_from_template(template_id="vehicle")
    level = next(row for row in api.database.list_assets() if row.asset_type == "tc.level")
    chassis = "PlayerVehicle"
    before = level.source_path.read_bytes()
    bad = api.create_asset("tc.vehicle_rig", "Short", properties=vehicle_rig_preset(3))
    with pytest.raises(ValueError, match="wheel mounts"):
        api.bind_level_vehicle_rig(level.asset_id, chassis, bad.asset_id, fit_cargo_body=True)
    assert before == level.source_path.read_bytes()
    rig = api.vehicle_reference_rig("mtvr_mk23", fit_published_turn=True)
    source = api.create_asset("tc.vehicle_rig", "Hauler", properties=rig)
    api.bind_level_vehicle_rig(level.asset_id, chassis, source.asset_id, fit_cargo_body=True)
    reopened = TCEditorAPI(tmp_path)
    _, _, _, world = reopened.level_authoring._load(level.asset_id)
    parts = {actor["name"]: actor for actor in world["entities"]}
    for name, material in ((chassis, "paint"), (chassis + ".Trim", "trim"), (chassis + ".Glass", "glass")):
        assert parts[name]["render"]["mesh"].endswith(f"summit_hauler_{material}_v1.obj")
        if name != chassis:
            assert parts[name]["attachment"]["parent"] == chassis
    assert parts[chassis]["render"]["shading_model"] == "clear_coat"
    assert parts[chassis + ".Glass"]["render"]["shading_model"] == "thin_translucent"
    assert parts[chassis]["rigid_body"]["mass"] == rig["mass"]
    assert parts[chassis]["collider"]["half_extents"][2] > 3.8
    records = _records(level, tmp_path / "truck.tcruntime")
    assert sum(row[0] == "VEHICLEWHEEL" for row in records) == 6
    assert any(row[0] == "VEHICLEABS" for row in records)
    assert any(row[0] == "VEHICLESPLIT" for row in records)


def test_rejected_vehicle_binding_leaves_level_unchanged(tmp_path):
    api = TCEditorAPI(tmp_path)
    api.create_game_project_from_template(template_id="vehicle")
    level = next(row for row in api.database.list_assets() if row.asset_type == "tc.level")
    source = api.create_asset("tc.vehicle_rig", "Trailer", properties=vehicle_rig_preset(3))
    before = level.source_path.read_bytes()
    for overrides in ({"spare": "Ground"}, {"front_l": "Ground"}, {"front_r": "missing"}):
        with pytest.raises(ValueError):
            api.bind_level_vehicle_rig(level.asset_id, "PlayerVehicle", source.asset_id,
                                       wheel_bindings=overrides)
        assert level.source_path.read_bytes() == before
