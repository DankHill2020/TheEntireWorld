"""Geometry, force input and editor contract for the optional mechanical suspension."""
import math
import os
from copy import deepcopy

import pytest

from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import (
    VehicleControlInput, VehicleDynamicsRuntime, normalize_vehicle_rig, vehicle_rig_preset,
)
from tech_connector.game_engine.runtime.vehicle_linkage import (
    fit_steering_linkage, rack_from_angle, solve_wheel_linkage, steering_from_rack, with_vehicle_linkage,
)


@pytest.mark.parametrize("axles", [2, 3])
def test_turning_circles_use_the_actual_axle_spacing(axles):
    setup = vehicle_rig_preset(axles)
    setup["maximum_steer_angle"] = 34.
    for wheel in setup["wheels"]:
        wheel["mount_position"][0] *= .86
        if wheel["steerable"]:
            wheel["mount_position"][2] += .3
    original = deepcopy(setup)
    rig = fit_steering_linkage(setup)
    assert original == setup and normalize_vehicle_rig(rig) == rig
    geo = rig["linkage"]
    inner = math.radians(34. * 2. / 3.)
    rack = rack_from_angle(geo, 1, 0., inner)
    assert -geo["rack_travel"] < rack < 0.
    outer = steering_from_rack(geo, -1, 0., rack)
    base = 1.55 + (1.25 if axles == 2 else .625)
    # Both tire normals should hit the same point on the rear axle line.
    assert .688 + base / math.tan(inner) == pytest.approx(-.688 + base / math.tan(outer), abs=1.e-6)
    for travel in (0., -.18, .18):
        for fraction in (-1., -.4, 0., .4, 1.):
            t = geo["rack_travel"] * fraction
            left = steering_from_rack(geo, -1, travel, t)
            right = steering_from_rack(geo, 1, travel, -t)
            assert left == pytest.approx(-right, abs=1.e-8)
            assert abs(left) <= math.radians(34.) + 1.e-8


@pytest.mark.parametrize("axles", [2, 3])
def test_bank_contact_and_link_pivots_follow_the_simulated_wheel(axles):
    rig = with_vehicle_linkage(vehicle_rig_preset(axles), arm_length=.512)
    rig["wheels"][0]["driven"] = False
    runtime = VehicleDynamicsRuntime.from_definition(rig)
    casts = []

    def cast(start, down, reach, mask):
        casts.append(start)
        return dict(distance=start[1] - .05 * start[0], normal=[-.05, 1, 0])

    frame = runtime.step_definition((0., .06, 0.), (0., 0., 3.),
                                    VehicleControlInput(steering=.7, throttle=.5), cast, delta_time=1/60)
    assert frame.grounded_wheels == 2 * axles
    assert len(casts) <= 6 * axles
    for wheel, row in zip(rig["wheels"], frame.to_dict()["wheels"]):
        x, y, z = row["contact_point"]
        assert y == pytest.approx(.05*x, abs=1.e-8)
        assert row["center_world"] == pytest.approx((x, y + wheel["radius"], z), abs=1.e-7)
        solved = solve_wheel_linkage(rig, wheel, row)
        assert solved["center"] == pytest.approx((x, y + wheel["radius"] - .06, z), abs=1.e-7)
        assert ("halfshaft" in solved["links"]) == wheel["driven"]
        assert ("tie_rod" in solved["links"]) == wheel["steerable"]
        for role, part in solved["links"].items():
            if role != "halfshaft":
                assert part["length"] == pytest.approx(.512)
            for axis in part["axes"]:
                assert math.hypot(*axis) == pytest.approx(1.)
    bad = dict(frame.to_dict()["wheels"][0], rack_offset=.02)
    with pytest.raises(ValueError, match="rack"):
        solve_wheel_linkage(rig, rig["wheels"][0], bad)


@pytest.mark.parametrize("geometry", [
    {"arm_length": .17}, {"max_plunge": .0001}, {"arm_length": True},
    {"max_inboard_angle": 8}, {"max_outboard_angle": 26}, {"shaft_length": float("nan")},
    {"rack_travel": .19}, {"steering_arm": 0}, {"bindings": {"missing": {}}},
    {"bindings": {"rear_l": {"tie_rod": "Rod"}}},
    {"bindings": {"rear_l": {"lower_arm": "Part", "upper_arm": "Part"}}},
])
def test_rejects_impossible_rig_or_binding_before_animation(geometry):
    with pytest.raises(ValueError):
        with_vehicle_linkage(vehicle_rig_preset(3), **geometry)


def test_editing_shaft_or_bindings_preserves_the_authored_rack_stop():
    rig = with_vehicle_linkage(vehicle_rig_preset(), rack_travel=.062)
    updated = with_vehicle_linkage(rig, shaft_length=.61, bindings={"front_l": {"tie_rod": "Rod"}})
    assert updated["linkage"]["rack_travel"] == .062
    assert not rig["linkage"]["bindings"]


def test_unlinked_rig_preserves_straight_suspension_and_single_query():
    base = vehicle_rig_preset()
    calls = []
    runtime = VehicleDynamicsRuntime.from_definition(base)
    def cast(start, *args):
        calls.append(start)
        return {"distance": .59}
    frame = runtime.step_definition([0]*3, [0]*3, VehicleControlInput(), cast, delta_time=.01)
    assert len(calls) == 4 and "linkage" not in base
    assert all(w.center_world[0] == w.mount_world[0] for w in frame.wheels)


def test_mechanical_editor_save_reopen_undo_and_detach(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QCoreApplication, QEvent
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor
    from tech_connector.ui.game_engine.asset_editors.rigs import VehicleRigEditorWidget, VehicleLinkageDialog

    app = widgets.QApplication.instance() or widgets.QApplication([])
    api = TCEditorAPI(tmp_path)
    asset = api.create_asset("tc.vehicle_rig", "Utility", properties=vehicle_rig_preset(3))
    editor = DedicatedAssetEditor(tmp_path, api.database)
    try:
        assert editor.open_asset(asset.asset_id)
        app.processEvents()
        page = editor.findChild(VehicleRigEditorWidget)
        page.use_linkage.setChecked(True)
        assert editor.undo() and not page.use_linkage.isChecked()
        assert editor.redo() and page.use_linkage.isChecked()
        dialog = VehicleLinkageDialog(editor._collect_editor_values(), page)
        dialog.fields["arm_length"].setValue(120)
        dialog.accept()
        assert dialog.problem.text() and dialog.result() != widgets.QDialog.Accepted
        dialog.fields["arm_length"].setValue(507)
        dialog._fit_steering()
        dialog.targets.item(0, 0).setText("ArmLeft")
        dialog.accept()
        assert dialog.result() == widgets.QDialog.Accepted, dialog.problem.text()
        page.linkage = dialog.geometry_values
        page._changed()
        assert editor.save(), editor.diagnostics.text()
        rig = api.get_vehicle_rig(asset.asset_id)
        assert rig["linkage"]["arm_length"] == .507
        assert rig["linkage"]["bindings"] == {"front_l": {"upper_arm": "ArmLeft"}}
        assert editor.open_asset(asset.asset_id)
        # A synchronous offscreen test must deliver the old tabs' deferred deletes.
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()
        assert editor._collect_editor_values() == rig
        page = editor.findChild(VehicleRigEditorWidget)
        page.use_linkage.setChecked(False)
        assert editor.save()
        assert "linkage" not in api.get_vehicle_rig(asset.asset_id)
    finally:
        editor.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.mark.parametrize("axles", [2, 3])
def test_unequal_wishbones_hold_lengths_alignment_and_tie_rod_under_load(axles):
    rig = with_vehicle_linkage(vehicle_rig_preset(axles), upper_arm_length=.382, arm_length=.504,
                               upright_height=.279, static_camber=-1.3, caster=6.8)
    geometry = rig["linkage"]
    assert geometry["type"] == "double_wishbone"
    for wheel in rig["wheels"]:
        side = math.copysign(1., wheel["mount_position"][0])
        for c in (-.17, -.09, 0., .07, .18):
            for direction in (-1., 0., 1.) if wheel["steerable"] else (0.,):
                rack = direction * geometry["rack_travel"]
                angle = steering_from_rack(geometry, side, c, rack) if wheel["steerable"] else 0.
                if wheel["steerable"]:
                    assert rack_from_angle(geometry, side, c, angle) == pytest.approx(rack, abs=1.e-9)
                frame = dict(steering_angle=angle, rack_offset=rack,
                             suspension_length=wheel["suspension_rest_length"] - c, spin_angle=23.)
                hub = solve_wheel_linkage(rig, wheel, frame)
                points = {}
                for role, link in hub["links"].items():
                    if role == "halfshaft":
                        continue
                    expected = .382 if role == "upper_arm" else .504
                    assert link["length"] == pytest.approx(expected, abs=1.e-9)
                    points[role] = tuple(a + .5 * expected * b for a, b in zip(link["position"], link["axes"][0]))
                upper, lower = points["upper_arm"], points["lower_arm"]
                assert tuple(.5 * (a+b) for a, b in zip(upper, lower)) == pytest.approx(hub["center"])
                assert upper[2] - lower[2] == pytest.approx(-.279 * math.tan(math.radians(6.8)))
                assert math.dist(upper[:2], lower[:2]) == pytest.approx(.279)
                # Neither static spindle alignment nor toe should move the ball joints.
                x, y, z = hub["axes"]
                assert [math.hypot(*v) for v in (x, y, z)] == pytest.approx([1.] * 3)
                assert math.dist(x, y) == pytest.approx(math.sqrt(2.))
                if not angle:
                    tilt = side * math.atan2(upper[0] - lower[0], upper[1] - lower[1])
                    assert -side * math.asin(x[1]) == pytest.approx(tilt + math.radians(-1.3))
                    if c:
                        assert tilt < 0.
                if c == 0. and angle:
                    assert -side * math.asin(x[1]) != pytest.approx(math.radians(-1.3))


@pytest.mark.parametrize("side", [-1, 1])
def test_wishbone_plane_intersection_and_inverse_hub_angles(side):
    from tech_connector.game_engine.authoring.vehicle_rig_hosts import _prepare_frames
    from tech_connector.game_engine.runtime.vehicle_linkage import contact_offset, measure_hub_angles, wheel_offset

    rig = with_vehicle_linkage(vehicle_rig_preset(2), upper_arm_length=.397, static_camber=1., caster=5.)
    geometry = rig["linkage"]
    slope, previous, measured = -.41, .012, .131
    shift = contact_offset(geometry, .18, .3, side, measured, previous, slope)
    c = measured - slope * (shift - previous)
    assert shift == pytest.approx(wheel_offset(geometry, side, c), abs=1.e-9)
    frames = []
    for frame, spin in enumerate((0., 11.*math.pi, -18.7), 1):
        rows = []
        for wheel in rig["wheels"]:
            sign = math.copysign(1., wheel["mount_position"][0])
            steer = steering_from_rack(geometry, sign, c, .041) if wheel["steerable"] else 0.
            rows.append(dict(wheel_id=wheel["wheel_id"], steering_angle=steer, spin_angle=spin,
                             suspension_length=wheel["suspension_rest_length"] - c))
        frames.append(dict(frame=frame, wheels=rows))
    for z_up in (False, True):
        for index, poses in _prepare_frames(rig, frames, z_up=z_up):
            for wheel, row in zip(rig["wheels"], frames[index - 1]["wheels"]):
                sign = math.copysign(1., wheel["mount_position"][0])
                pose = poses[row["wheel_id"]]
                steer, spin = measure_hub_angles(geometry, sign, c, pose.axes, pose.angles[0])
                assert steer == pytest.approx(row["steering_angle"])
                assert spin == pytest.approx(row["spin_angle"])


@pytest.mark.parametrize("bad", [
    {"upper_arm_length": .102}, {"upper_arm_length": 0.}, {"caster": 67.},
    {"static_camber": float("nan")}, {"caster": True}, {"upper_arm_length": -.21},
])
def test_damaged_alignment_cannot_be_baked(bad):
    with pytest.raises(ValueError):
        with_vehicle_linkage(vehicle_rig_preset(), **bad)


@pytest.mark.parametrize("axles", [2, 3])
def test_ackermann_uses_tire_heading_with_caster_and_camber(axles):
    from tech_connector.game_engine.runtime.vehicle_linkage import hub_axes

    rig = with_vehicle_linkage(vehicle_rig_preset(axles), upper_arm_length=.415, caster=8., static_camber=-1.6)
    geometry = fit_steering_linkage(rig)["linkage"]
    inner = math.radians(rig["maximum_steer_angle"] * 2. / 3.)
    offset = rack_from_angle(geometry, 1, 0., inner)
    outer = steering_from_rack(geometry, -1, 0., offset)
    wheelbase = 2.5 if axles == 2 else 1.875
    right = hub_axes(geometry, 1, 0., inner)[0]
    left = hub_axes(geometry, -1, 0., outer)[0]
    assert .8 - wheelbase * right[0] / right[2] == pytest.approx(-.8 - wheelbase * left[0] / left[2], abs=1.e-6)


def test_static_camber_can_exceed_cv_limit_only_at_full_rebound():
    with pytest.raises(ValueError, match="outboard"):
        with_vehicle_linkage(vehicle_rig_preset(), static_camber=-16., max_outboard_angle=27., rack_travel=0.)


@pytest.mark.parametrize("axles,diameter,width", [(2, 12.4, .218), (3, 13.7, .232)])
@pytest.mark.parametrize("stroke", [0., .094, -.039])
def test_measured_curb_circle_fits_both_tire_headings_in_both_directions(axles, diameter, width, stroke):
    from tech_connector.game_engine.runtime.vehicle_linkage import fit_turning_circle, hub_axes, wheel_offset

    source = with_vehicle_linkage(vehicle_rig_preset(axles), upper_arm_length=.385, caster=6.3, static_camber=-1.2)
    original = deepcopy(source)
    rig = fit_turning_circle(source, diameter, width, ride_compression=stroke)
    if stroke == 0.:
        assert rig == fit_turning_circle(source, diameter, width)
    assert source == original
    assert normalize_vehicle_rig(rig) == rig
    geometry = rig["linkage"]
    front = [w["mount_position"] for w in rig["wheels"] if w["steerable"]]
    rear = [w["mount_position"][2] for w in rig["wheels"] if not w["steerable"]]
    rear_z = sum(rear) / len(rear)
    for direction in (-1, 1):
        rack = -direction * geometry["rack_travel"]
        centers = []
        for x, _, z in front:
            side = math.copysign(1., x)
            angle = steering_from_rack(geometry, side, stroke, rack)
            spindle = hub_axes(geometry, side, stroke, angle)[0]
            x += wheel_offset(geometry, side, stroke)
            intercept = x + (rear_z - z) * spindle[0] / spindle[2]
            centers.append(intercept)
            assert intercept * direction > 0.
            if side != direction:
                assert 2. * math.hypot(intercept - x, z - rear_z) + width == pytest.approx(diameter, abs=1.e-7)
        assert centers[0] == pytest.approx(centers[1], abs=1.e-7)


@pytest.mark.parametrize("diameter,width", [(4., .25), (0., .22), (12., 2.), (float("inf"), .2), (7., .2)])
def test_impossible_curb_target_is_never_silently_clipped(diameter, width):
    from tech_connector.game_engine.runtime.vehicle_linkage import fit_turning_circle

    with pytest.raises(ValueError):
        fit_turning_circle(vehicle_rig_preset(), diameter, width)


@pytest.mark.parametrize("stroke", [float("inf"), -.23, .3, True])
def test_invalid_ride_compression_rejected_before_steering_fit(stroke):
    from tech_connector.game_engine.runtime.vehicle_linkage import fit_turning_circle

    with pytest.raises(ValueError, match="compression"):
        fit_turning_circle(vehicle_rig_preset(), 12., .195, ride_compression=stroke)


def test_loaded_tandem_steering_balances_lateral_force_and_yaw_moment():
    from tech_connector.game_engine.runtime.vehicle_linkage import fit_turning_circle, hub_axes, wheel_offset

    # Solve force and yaw balance directly from the fitted tire projections.
    rig = with_vehicle_linkage(vehicle_rig_preset(3), upper_arm_length=.418, static_camber=-1.1, caster=4.)
    weights = {"front": 38., "middle": 35., "rear": 27.}
    width, diameter, stroke = .23, 15., .067
    fitted = fit_turning_circle(rig, diameter, width, ride_compression=stroke, axle_loads=weights)
    assert fitted == fit_turning_circle(rig, diameter, width, ride_compression=stroke,
                                        axle_loads={k: v*1000 for k, v in weights.items()})
    geo = fitted["linkage"]
    rack = -geo["rack_travel"]
    # Intersect the two front projections to recover the center's lateral
    # coordinate. The longitudinal coordinate follows from the measured radius.
    half = .8 + wheel_offset(geo, 1, stroke)
    slopes = {}
    for side in (-1, 1):
        steer = steering_from_rack(geo, side, stroke, rack)
        x, _, z = hub_axes(geo, side, stroke, steer)[0]
        slopes[side] = -z/x
    lateral = half * (slopes[1] + slopes[-1]) / (slopes[1] - slopes[-1])
    center = 1.25 - math.sqrt(((diameter-width)/2.)**2 - (lateral + half)**2)
    assert center < 0.
    # Divide out the common corner stiffness and turn rate. A steered
    # tire contributes a lateral term in addition to its rigid-body velocity.
    forces = {"front": weights["front"] * ((lateral - half)*slopes[1] + center - 1.25),
              "middle": weights["middle"] * center, "rear": weights["rear"] * (center + 1.25)}
    assert sum(forces.values()) == pytest.approx(0., abs=1.e-6)
    assert 1.25 * (forces["front"] - forces["rear"]) == pytest.approx(0., abs=1.e-6)
    assert geo["rack_travel"] > fit_turning_circle(
        rig, diameter, width, ride_compression=stroke)["linkage"]["rack_travel"]


def test_one_fixed_axle_has_no_tandem_scrub_correction():
    from tech_connector.game_engine.runtime.vehicle_linkage import fit_turning_circle

    rig = vehicle_rig_preset(2)
    direct = fit_turning_circle(rig, 14., .225, ride_compression=.042)
    weighted = fit_turning_circle(rig, 14., .225, ride_compression=.042, axle_loads={"front": .46, "rear": .54})
    assert direct == weighted


@pytest.mark.parametrize("loads", [
    {"front": 1}, {"front": 1, "rear": 0}, {"front": 1., "rear": float("nan")},
    {"front": 1, "rear": 1, "unknown": 1}, {"front": True, "rear": .5}, [1, 2],
])
def test_missing_or_malformed_axle_loads_are_not_assumed(loads):
    from tech_connector.game_engine.runtime.vehicle_linkage import fit_turning_circle

    with pytest.raises(ValueError, match="axle"):
        fit_turning_circle(vehicle_rig_preset(), 12., .195, axle_loads=loads)
