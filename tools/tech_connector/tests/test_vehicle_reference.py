"""Verify vehicle reference dimensions, authored settings and independent take checks."""
from __future__ import annotations

import os
from copy import deepcopy

import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.vehicle_motion_review import review_vehicle_motion
from tech_connector.game_engine.runtime.player_vehicle_records import vehicle_records
from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import VehicleControlInput, VehicleDynamicsRuntime


@pytest.mark.parametrize("name,mass,base,front,rear,count,gears,driven", [
    ("mx5_2020_at", 2403*.45359237, 90.9*.0254, 58.9*.0254, 59.17*.0254, 4, 6, 2),
    ("mtvr_mk23", 12655., 4.673, 2.052, 2.052, 6, 7, 6),
])
def test_reference_rig_inputs_and_cooked_fields(tmp_path, name, mass, base, front, rear, count, gears, driven):
    api = TCEditorAPI(tmp_path)
    source = api.vehicle_reference_rig(name)
    asset = api.create_asset("tc.vehicle_rig", "Sample", properties=source)
    rig = api.get_vehicle_rig(asset.asset_id)
    assert rig["mass"] == pytest.approx(mass)
    wheels = rig["wheels"]
    assert len(wheels) == count
    assert sum(w["driven"] for w in wheels) == driven
    fitted = api.vehicle_reference_rig(name, fit_published_turn=True)
    assert fitted["linkage"]["rack_travel"] != rig["linkage"]["rack_travel"]
    assert fitted["drivetrain"] == rig["drivetrain"]
    unsprung = [w["mount_position"] for w in wheels]
    assert unsprung[1][0] - unsprung[0][0] == pytest.approx(front)
    assert unsprung[-1][0] - unsprung[-2][0] == pytest.approx(rear)
    assert unsprung[0][2] - sum(v[2] for v in unsprung[2:])/(count-2) == pytest.approx(base)
    assert rig["linkage"]["upper_arm_length"] < rig["linkage"]["arm_length"]
    rows = [line.split("\t") for line in vehicle_records("Vehicle", rig)]
    link, = [r for r in rows if r[0] == "VEHICLELINKAGE"]
    drive, = [r for r in rows if r[0] == "VEHICLEDRIVE"]
    assert list(map(float, link[-3:])) == pytest.approx([rig["linkage"][k] for k in
                                                       ("upper_arm_length", "static_camber", "caster")])
    assert int(drive[16]) == gears
    assert list(map(float, drive[17:17+gears])) == pytest.approx(rig["drivetrain"]["forward_gears"])
    assert int(drive[17+gears]) == len(rig["drivetrain"]["torque_curve"])


@pytest.mark.parametrize("name", ["mx5_2020_at", "mtvr_mk23"])
def test_measured_dynamics_with_invalid_measurements(name):
    rig = TCEditorAPI.vehicle_reference_rig(name)
    runtime = VehicleDynamicsRuntime.from_definition(rig)
    frame = runtime.step_definition([0.]*3, [0., 0., 2.], VehicleControlInput(throttle=.48, steering=.2),
                                    lambda origin, *_: {"distance": origin[1]}, delta_time=1./120.).to_dict()
    frame.update(chassis="Carrier", frame=1, position=[0.]*3, rotation=[0.]*3, steering=.2)
    for wheel, spec in zip(frame["wheels"], rig["wheels"]):
        wheel.update(radius=spec["radius"], contact_entity=1, links={})
    before = deepcopy(frame)
    result = review_vehicle_motion(rig, [frame], ground_height=0.)
    assert result["verified"], result["issues"]
    assert result["metrics"]["tire_samples"] == len(rig["wheels"])
    assert frame == before
    for field in ("omega", "drive_torque", "brake_torque", "slip_angle", "slip_ratio",
                  "longitudinal_force", "lateral_force", "normal_load", "camber"):
        damaged = deepcopy(frame)
        damaged["wheels"][0]["tire"][field] = -1.e6
        assert not review_vehicle_motion(rig, [damaged])["verified"], field
    for field in ("rpm", "mean_omega", "output_torque", "gear", "shift_remaining"):
        damaged = deepcopy(frame)
        damaged["gearbox"][field] = -2
        assert not review_vehicle_motion(rig, [damaged])["verified"], field
    frame["wheels"][0]["camber"] += .02
    assert not review_vehicle_motion(rig, [frame])["verified"]


@pytest.mark.parametrize("reference", ["mx5_2020_at", "mtvr_mk23"])
def test_load_splits_between_tire_and_suspension_and_releases_in_air(reference):
    rig = TCEditorAPI.vehicle_reference_rig(reference, fit_published_turn=True)
    runtime = VehicleDynamicsRuntime.from_definition(rig)
    ground = lambda origin, *_: {"distance": origin[1]}
    frame = runtime.step_definition((0., 0., 0.), (0., 0., 12.), VehicleControlInput(brake=1.),
                                    ground, delta_time=1./120.)
    assert sum(row.suspension_force for row in frame.wheels) == pytest.approx(rig["mass"] * 9.81)
    for spec, row in zip(rig["wheels"], frame.wheels):
        load = row.suspension_force
        assert spec["radial_stiffness"] * row.deflection == pytest.approx(load)
        assert spec["spring_stiffness"] * row.compression == pytest.approx(load)
        assert row.center_world[1] == pytest.approx(spec["radius"] - row.deflection)
        assert row.abs_pressure < 1.
    # Free flight cannot carry forward a patch, load or modulated pressure.
    airborne = runtime.step_definition((0., 5., 0.), (0., 0., 12.), VehicleControlInput(brake=1.),
                                       ground, delta_time=1./120.)
    for spec, row in zip(rig["wheels"], airborne.wheels):
        assert not row.grounded
        assert row.deflection == row.suspension_force == 0.
        assert row.force_radius == spec["radius"]
        assert row.abs_pressure == 1.
    rows = [row.split("\t") for row in vehicle_records("Chassis", rig)]
    settings, = [row for row in rows if row[0] == "VEHICLEABS"]
    assert list(map(float, settings[2:])) == pytest.approx([.18, .10, 2., 16., 5.])
    split, = [row for row in rows if row[0] == "VEHICLESPLIT"]
    assert dict(zip(split[3::3], map(float, split[4::3]))) == {
        axle["axle"]: axle["share"] for axle in rig["torque_split"]["axles"]}
    assert [float(row[17]) for row in rows if row[0] == "VEHICLEWHEEL"] == [
        wheel["radial_stiffness"] for wheel in rig["wheels"]]


def test_xzl_reference_deflection_at_rated_single_tire_load():
    rig = TCEditorAPI.vehicle_reference_rig("mtvr_mk23")
    wheel = rig["wheels"][0]
    assert wheel["radius"] == pytest.approx(1.343 / 2.)
    assert wheel["radius"] - 6500. * 9.81 / wheel["radial_stiffness"] == pytest.approx(.609)
    assert wheel["tire_width"] == pytest.approx(.438)
    assert {axle["axle"]: axle["share"] for axle in rig["torque_split"]["axles"]} == {
        "front": .32, "middle": .34, "rear": .34}


def test_traction_rejects_invalid_rigs_before_cooking():
    rig = TCEditorAPI.vehicle_reference_rig("mx5_2020_at")
    rig["wheels"][2]["radial_stiffness"] = -1.
    with pytest.raises(ValueError, match="radial_stiffness"):
        VehicleDynamicsRuntime.from_definition(rig)
    rig["wheels"][2]["radial_stiffness"] = 0.
    rig.pop("drivetrain")
    with pytest.raises(ValueError, match="drivetrain"):
        VehicleDynamicsRuntime.from_definition(rig)


def test_measure_curvature_rejects_straight_or_missing_contact():
    import math
    from tech_connector.game_engine.integration.vehicle_motion_review import measure_turning_circle

    frames = [{"frame": i, "wheels": [{"wheel_id": "Outer", "grounded": True,
               "contact_point": [3. + 7.*math.cos(i/20.), 0., -5. + 7.*math.sin(i/20.)]}]} for i in range(40)]
    result = measure_turning_circle(frames, "Outer", .2)
    assert result["diameter_m"] == pytest.approx(14.2)
    with pytest.raises(ValueError):
        measure_turning_circle(frames, "Missing", .2)
    for i, frame in enumerate(frames):
        frame["wheels"][0]["contact_point"] = [0., 0., i]
    with pytest.raises(ValueError, match="curvature"):
        measure_turning_circle(frames, "Outer", .2)


def test_editor_drive_validation_and_undo(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QCoreApplication, QEvent
    from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor
    from tech_connector.ui.game_engine.asset_editors.rigs import (
        VehicleDriveDialog, VehicleLinkageDialog, VehicleRigEditorWidget,
    )
    app = widgets.QApplication.instance() or widgets.QApplication([])
    api = TCEditorAPI(tmp_path)
    original = api.vehicle_reference_rig("mx5_2020_at")
    asset = api.create_asset("tc.vehicle_rig", "Car", properties=original)
    editor = DedicatedAssetEditor(tmp_path, api.database)
    try:
        assert editor.open_asset(asset.asset_id)
        app.processEvents()
        page = editor.findChild(VehicleRigEditorWidget)
        assert page.use_drive.isChecked()
        page.use_drive.setChecked(False)
        assert "drivetrain" not in editor._collect_editor_values()
        assert editor.undo() and page.use_drive.isChecked()
        settings = VehicleDriveDialog(page.drive, page)
        settings.gears.setText("1,2,3")
        settings.accept()
        assert settings.problem.text() and settings.result() != widgets.QDialog.Accepted
        settings.gears.setText("4, 2.2, 1")
        settings.fields["friction"].setText("0.85")
        settings.accept()
        assert settings.result() == widgets.QDialog.Accepted
        page.drive = settings.drive
        dialog = VehicleLinkageDialog(editor._collect_editor_values(), page)
        dialog.fields["static_camber"].setValue(-1.2)
        dialog.accept()
        assert dialog.result() == widgets.QDialog.Accepted, dialog.problem.text()
        page.linkage = dialog.geometry_values
        page._changed()
        assert editor.save(), editor.diagnostics.text()
        updated = api.get_vehicle_rig(asset.asset_id)
        assert updated["drivetrain"]["friction"] == .85
        assert updated["drivetrain"]["forward_gears"] == [4., 2.2, 1.]
        assert updated["linkage"]["static_camber"] == -1.2
        assert updated["wheels"] == original["wheels"]
    finally:
        editor.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
