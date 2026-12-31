"""Portable rigs, steering and editor persistence exercised without a DCC."""
from copy import deepcopy
import json
import math
import os

import pytest

from tech_connector.game_engine.assets.asset_graph_compile_service import AssetGraphCompileService
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import (
    VehicleControlInput, VehicleDynamicsRuntime, normalize_vehicle_rig, vehicle_rig_preset,
)


def _plane(origin, _direction, reach, _mask):
    if 0 <= origin[1] <= reach:
        return {"point": (origin[0], 0, origin[2]), "collider": "floor"}
    return None


def _step(runtime, steer=0, throttle=0, brake=0, velocity=(0, 0, 0), query=_plane, **kwargs):
    controls = VehicleControlInput(throttle, steer, brake)
    return runtime.step_definition((0, 0, 0), velocity, controls, query, delta_time=1 / 60, **kwargs)


@pytest.mark.parametrize("field,value", [
    ("reference_pressure_kpa", 0.), ("pressure_kpa", float("inf")), ("pressure_kpa", .9),
    ("pressure_kpa", 3001.), ("tire_width", 0.), ("radial_stiffness", 0.),
])
def test_pressure_requires_a_finite_pair_and_a_tire(field, value):
    rig = TCEditorAPI.vehicle_reference_rig("mx5_2020_at")
    rig["wheels"][0][field] = value
    with pytest.raises(ValueError):
        normalize_vehicle_rig(rig)


@pytest.mark.parametrize("name", ["mx5_2020_at", "mtvr_mk23"])
def test_traction_uses_loaded_tire_budget_before_initial_wheelspin(name):
    rig = TCEditorAPI.vehicle_reference_rig(name)
    rig["drivetrain"]["friction"] = .18
    frame = _step(VehicleDynamicsRuntime.from_definition(rig), throttle=1.)
    shaft = frame.gearbox
    budget = sum(.18 * row.force_radius * row.force_load_n
                 for spec, row in zip(rig["wheels"], frame.wheels) if spec["driven"])
    assert shaft.traction_slip == 0.
    assert 0. < budget < shaft.raw_output_torque
    assert shaft.output_torque == pytest.approx(budget)
    del rig["traction_control"]
    unrestricted = _step(VehicleDynamicsRuntime.from_definition(rig), throttle=1.)
    assert unrestricted.gearbox.output_torque == pytest.approx(shaft.raw_output_torque)


def test_shoulder_can_ride_a_ledge_and_releases_without_phantom_support():
    rig = vehicle_rig_preset()
    for wheel in rig["wheels"]:
        wheel.update(pressure_kpa=200., reference_pressure_kpa=200., tire_width=.2, radial_stiffness=200000.)
        wheel["mount_position"][1] = wheel["radius"] + wheel["suspension_rest_length"] - .04
    runtime = VehicleDynamicsRuntime.from_definition(rig)
    x = rig["wheels"][0]["mount_position"][0]
    direction = math.copysign(1., x)
    # The centre is outside. One shoulder remains on the ledge, with a
    # lower plane more than 10% of a radius down beside it.
    def step(origin, *_):
        top = direction * (origin[0] - x) < -.02
        return {"distance": origin[1] + (0. if top else .07), "collider": "top" if top else "bottom"}

    w = _step(runtime, query=step).wheels[0]
    assert w.grounded and w.patch_hits == 1 and w.collider == "top"
    assert w.contact_point[0] == pytest.approx(x - direction * .2 * .85 * .25)
    assert w.patch_width_m == pytest.approx(.2 * .85 / 5.)
    assert w.patch_area_m2 > 0 and w.suspension_force > 0
    w = _step(runtime, query=lambda *_: None).wheels[0]
    assert not w.grounded and w.patch_hits == w.patch_area_m2 == w.suspension_force == 0


@pytest.mark.parametrize("name", ["mx5_2020_at", "mtvr_mk23"])
def test_lower_pressure_increases_deflection_and_contact_area(name):
    rows = []
    for scale in (.8, 1., 1.2):
        rig = TCEditorAPI.vehicle_reference_rig(name)
        for wheel in rig["wheels"]:
            wheel["pressure_kpa"] *= scale
        w = _step(VehicleDynamicsRuntime.from_definition(rig)).wheels[0]
        assert w.patch_hits == 5
        estimate = TCEditorAPI.vehicle_tire_footprint(rig["wheels"][0], w.force_load_n)
        assert estimate == pytest.approx({"width_m": w.patch_width_m, "length_m": w.patch_length_m,
                                          "area_m2": w.patch_area_m2})
        assert w.patch_area_m2 * w.pressure_kpa * 1000 == pytest.approx(w.force_load_n)
        rows.append(w)
    assert rows[0].deflection > rows[1].deflection > rows[2].deflection
    assert rows[0].patch_area_m2 > rows[1].patch_area_m2 > rows[2].patch_area_m2


@pytest.mark.parametrize("axles", [2, 3])
def test_legacy_upgrade_is_stable_and_does_not_mutate_the_source(axles):
    rig = vehicle_rig_preset(axles)
    rig["extensions"] = {"vendor": ["keep", False]}
    first = rig["wheels"][0]
    first["name"] = first.pop("wheel_id")
    first["mount"] = first.pop("mount_position")
    first["collision_mask"] = 17
    first["driven"] = "false"
    first["pivot"] = [0, 3, 0]
    original = deepcopy(rig)
    upgraded = normalize_vehicle_rig(rig)
    assert upgraded == normalize_vehicle_rig(json.loads(json.dumps(upgraded)))
    assert upgraded["wheels"][0]["collision_mask"] == "17"
    assert upgraded["wheels"][0]["driven"] is False
    assert upgraded["wheels"][0]["mount_position"] == first["mount"]
    upgraded["wheels"][0]["pivot"][0] = 9
    upgraded["extensions"]["vendor"].append(1)
    assert rig == original


@pytest.mark.parametrize("change", [
    {"version": 2}, {"version": True}, {"wheels": []}, {"wheels": [None]},
    {"mass": 0}, {"maximum_steer_angle": 90}, {"center_of_mass_offset": [0, 1, float("nan")]},
])
def test_invalid_definitions_are_rejected_before_execution(change):
    with pytest.raises(ValueError):
        VehicleDynamicsRuntime.from_definition({**vehicle_rig_preset(), **change})


@pytest.mark.parametrize("change", [
    {"wheel_id": "rear_r"}, {"radius": 0}, {"brake_torque": -1}, {"suspension_travel": "nan"},
    {"mesh_binding": "body"}, {"steerable": "perhaps"}, {"mount_position": [2, 3]},
    {"driven": 0.5}, {"spring_damping": False}, {"collision_mask": 0}, {"collision_mask": 2**32},
    {"mount": [9, 9, 9]}, {"spring_stiffness": math.inf}, {"wheel_id": "left\tright"},
])
def test_invalid_wheel_data_never_reaches_the_asset_database(tmp_path, change):
    api = TCEditorAPI(tmp_path)
    definition = vehicle_rig_preset(3)
    definition["chassis_binding"] = "body"
    definition["wheels"][1].update(change)
    with pytest.raises(ValueError):
        api.create_asset("tc.vehicle_rig", "Broken", properties=definition)
    assert not list(tmp_path.rglob("*.vehicle.tcasset"))


def test_external_invalid_rig_cannot_compile(tmp_path):
    api = TCEditorAPI(tmp_path)
    asset = api.create_asset("tc.vehicle_rig", "Rover", properties=vehicle_rig_preset())
    path = api.database.asset(asset.asset_id).source_path
    document = json.loads(path.read_bytes())
    document["properties"]["wheels"][0]["brake_torque"] = -100
    path.write_text(json.dumps(document), encoding="utf-8")
    assert not api.assets.validate_asset(asset.asset_id).valid
    compiled = AssetGraphCompileService(api.database).compile_asset(asset.asset_id)
    assert not compiled.succeeded and compiled.artifact is None
    assert any("brake_torque" in issue.message for issue in compiled.diagnostics)


@pytest.mark.parametrize("axles", [2, 3])
def test_raycast_and_visible_wheel_follow_chassis_angle_and_radius(axles):
    definition = vehicle_rig_preset(axles)
    definition["wheels"][0].update(collision_mask="custom", mesh_binding="hub", radius=0.42)
    runtime = VehicleDynamicsRuntime.from_definition(definition)
    probes = []

    def ground(*args):
        probes.append(args)
        return _plane(*args)

    speed = math.tau * 0.42
    frame = _step(runtime, query=ground, velocity=(speed, 0, 0), forward=(4, 0, 0))
    assert frame.grounded_wheels == axles * 2
    assert probes[0][0] == pytest.approx((1.25, 0.56, 0.8))
    assert probes[0][1] == pytest.approx((0, -1, 0))
    assert probes[0][3] == "custom"
    assert frame.wheels[0].center_world == pytest.approx((1.25, 0.42, 0.8))
    assert frame.wheels[1].center_world[1] == pytest.approx(0.34)
    assert frame.wheels[0].mesh_binding == "hub"
    for _ in range(59):
        frame = _step(runtime, velocity=(speed, 0, 0), forward=(1, 0, 0))
    assert frame.wheels[0].spin_angle == pytest.approx(math.tau)
    assert frame.wheels[1].spin_angle == pytest.approx(speed / 0.34)
    assert _step(runtime, velocity=(0, 0, -speed)).wheels[0].angular_velocity < 0


@pytest.mark.parametrize("axles", [2, 3])
def test_steering_uses_tire_heading_and_center_of_rotation(axles):
    runtime = VehicleDynamicsRuntime.from_definition(vehicle_rig_preset(axles))
    straight = _step(runtime, throttle=1)
    assert straight.total_torque[1] == pytest.approx(0)
    for sign in (-1, 1):
        frame = _step(runtime, steer=0.5 * sign, throttle=1)
        assert frame.total_torque[1] * sign > 0
        assert frame.total_force[0] * sign > 0
        assert frame.total_force[2] < straight.total_force[2]
        inner, outer = (1, 0) if sign == 1 else (0, 1)
        assert abs(frame.wheels[inner].steering_angle) > abs(frame.wheels[outer].steering_angle)
        assert not any(row.steering_angle for row in frame.wheels[2:])
    turn = _step(runtime, angular_velocity=(0, 1, 0))
    assert turn.wheels[0].angular_velocity > 0 > turn.wheels[1].angular_velocity


def test_unreachable_ground_has_no_drive_braking_or_steering_forces():
    runtime = VehicleDynamicsRuntime.from_definition(vehicle_rig_preset(3))
    frame = _step(runtime, steer=1, throttle=1, brake=1, query=lambda *_: {"distance": 9.0})
    assert frame.grounded_wheels == 0
    assert frame.total_force == frame.total_torque == (0, 0, 0)
    assert all(row.suspension_length == pytest.approx(0.5) for row in frame.wheels)
    braking = _step(runtime, brake=1)
    assert braking.total_force[2] == 0
    assert _step(runtime, brake=1, velocity=(0, 0, -4)).total_force[2] > 0


def test_ground_speed_and_compression_limits_affect_the_pose():
    rig = vehicle_rig_preset()
    runtime = VehicleDynamicsRuntime.from_definition(rig)

    def conveyor(*_args):
        return {"distance": 0.35, "surface_velocity": (0.0, 0.0, 2.0)}

    frame = _step(runtime, query=conveyor, velocity=(0.0, 0.0, 2.0))
    assert all(wheel.spin_angle == 0 for wheel in frame.wheels)
    assert all(wheel.suspension_length == pytest.approx(0.14) for wheel in frame.wheels)


def test_bad_query_cannot_partially_advance_suspension_or_spin():
    runtime = VehicleDynamicsRuntime.from_definition(vehicle_rig_preset())
    first = _step(runtime, velocity=(0, 0, 2))

    def interrupted(origin, *_args):
        if origin[2] < 0:
            raise OSError("caster offline")
        return {"distance": 0.1}

    with pytest.raises(OSError):
        _step(runtime, query=interrupted, velocity=(0, 0, 2))
    second = _step(runtime, velocity=(0, 0, 2))
    assert second.total_force == first.total_force
    assert second.wheels[0].spin_angle == pytest.approx(2 * first.wheels[0].spin_angle)


@pytest.mark.parametrize("axles", [2, 3])
def test_edit_undo_save_reopen_and_compile_match_exactly(tmp_path, axles):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QCoreApplication, QEvent
    from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor
    from tech_connector.ui.game_engine.asset_editors.rigs import VehicleRigEditorWidget

    app = widgets.QApplication.instance() or widgets.QApplication([])
    rig = vehicle_rig_preset(axles)
    rig.update(chassis_binding="123", custom="true")
    rig["wheels"][-1].update(
        brake_torque=731, collision_mask="sand", mesh_binding="hub",
        pivot=[0, 0.15, 0], options={"drivers": ["roll", "yaw"]},
    )
    api = TCEditorAPI(tmp_path)
    asset = api.create_asset("tc.vehicle_rig", "Truck", properties=rig)
    editor = DedicatedAssetEditor(tmp_path, api.database)
    try:
        assert editor.open_asset(asset.asset_id)
        app.processEvents()
        table = editor.findChild(VehicleRigEditorWidget)
        assert editor._collect_editor_values() == rig
        row = len(rig["wheels"]) - 1
        table.table.item(row, 4).setText("invalid")
        assert not editor.save()
        assert editor.undo()
        assert table.wheels() == rig["wheels"]
        table.table.item(row, 1).setText("1.1")
        assert editor.undo()
        assert table.wheels() == rig["wheels"]
        assert editor.redo()
        rig["wheels"][-1]["mount_position"][0] = 1.1
        assert editor.save()
        assert editor.open_asset(asset.asset_id)
        app.processEvents()
        assert editor._collect_editor_values() == rig
        receipt = AssetGraphCompileService(api.database).compile_asset(asset.asset_id)
        assert receipt.succeeded
        artifact = json.loads(receipt.artifact.path.read_bytes())
        assert artifact["executable"]["properties"] == rig
        runtime = VehicleDynamicsRuntime.from_definition(artifact["executable"]["properties"])
        assert _step(runtime).wheels[row].mount_world[0] == pytest.approx(1.1)
    finally:
        editor.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_level_binding_requires_a_saved_rig_and_reviews_existing_setup(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QCoreApplication, QEvent
    from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor
    from tech_connector.ui.game_engine.asset_editors.rigs import VehicleRigBindingDialog, VehicleRigEditorWidget

    app = widgets.QApplication.instance() or widgets.QApplication([])
    api = TCEditorAPI(tmp_path)
    api.create_game_project_from_template(template_id="vehicle")
    level = next(row for row in api.database.list_assets() if row.asset_type == "tc.level")
    vehicle = api.create_asset("tc.vehicle_rig", "NewRig", properties=vehicle_rig_preset(3))
    original = level.source_path.read_bytes()
    editor = DedicatedAssetEditor(tmp_path, api.database)
    confirmations = []

    def confirm(dialog):
        confirmations.append(dialog.selected_level.asset_id)
        assert dialog.chassis.currentText() == "PlayerVehicle"
        assert not dialog.apply_button.isEnabled()
        dialog.replace.setChecked(True)
        assert dialog.apply_button.isEnabled()
        return widgets.QDialog.Accepted

    try:
        monkeypatch.setattr(VehicleRigBindingDialog, "exec", confirm)
        assert editor.open_asset(vehicle.asset_id)
        app.processEvents()
        setup = editor.findChild(VehicleRigEditorWidget)
        bind = next(b for b in setup.findChildren(widgets.QPushButton) if b.text().startswith("Bind"))
        setup.table.item(1, 4).setText("0.38")
        bind.click()
        assert not confirmations
        assert "Save" in editor.diagnostics.text()
        assert editor.save()

        def busy(_path):
            raise ValueError("level is dirty")

        editor.vehicle_level_guard = busy
        bind.click()
        assert "dirty" in editor.diagnostics.text()
        assert level.source_path.read_bytes() == original
        editor.vehicle_level_guard = None
        updates = []
        editor.vehicleRigBound.connect(updates.append)
        bind.click()
        assert "Bound 6 wheels" in editor.diagnostics.text(), editor.diagnostics.text()
        assert updates == [str(level.source_path)]
        assert confirmations == [level.asset_id] * 2
        actor = next(item for item in api.level_actors(level.asset_id) if item.get("role") == "player_vehicle")
        assert actor["vehicle_rig_source"]["asset_id"] == vehicle.asset_id
        assert "vehicle_rig" not in actor
    finally:
        editor.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
