"""Independent checks for Garden's JSONL wheel pose captures."""
from copy import deepcopy
import math

import pytest

from tech_connector.game_engine.integration.vehicle_motion_review import review_vehicle_motion
from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import vehicle_rig_preset


def _recording(axles):
    rig = vehicle_rig_preset(axles)
    rig["chassis_binding"] = "Carrier"
    for wheel in rig["wheels"]:
        wheel["mesh_binding"] = "Hub_" + wheel["wheel_id"]
    frames = []
    # A quarter-turned chassis. Independent world coordinates follow +X.
    for tick, motion in enumerate([0, 1, 2, 0]):
        travel = motion * .34
        rows = []
        for spec in rig["wheels"]:
            x, _, z = spec["mount_position"]
            cx, cz = travel + z, -x
            angle = 0.
            if spec["steerable"] and motion == 2:
                span = 2.5 if axles == 2 else 1.875
                angle = math.atan(span / (10. - x))
            rows.append(dict(
                wheel_id=spec["wheel_id"], radius=.34, mount_world=[cx, .6, cz],
                center_world=[cx, .34, cz], contact_point=[cx, 0., cz], contact_normal=[0., 1., 0.],
                contact_entity=1, grounded=True, suspension_length=.26, compression=.06,
                suspension_force=1920., drive_force=0., brake_force=0., steering_angle=angle,
                spin_angle=motion, angular_velocity=1. if motion else 0., mesh_binding=spec["mesh_binding"],
                mesh_position=[cx, .34, cz], mesh_scale=[.68, .68, .68],
                mesh_rotation=[math.degrees(motion), 90. + math.degrees(angle), 0.],
            ))
        frames.append(dict(frame=tick, chassis="Carrier", position=[travel, .04, 0.],
                           rotation=[0., 90., 0.], wheels=rows if tick % 2 else rows[::-1]))
    return rig, frames


def test_surface_review_needs_independent_grip_only_on_treated_levels():
    rig, frames = _recording(2)
    assert review_vehicle_motion(rig, frames, ground_responses={"Road": "dry"})["verified"]
    settings = {"Road": "snow", "Apron": None}
    assert not review_vehicle_motion(rig, frames, ground_responses=settings)["verified"]
    for frame in frames:
        for row in frame["wheels"]:
            row.update(force_surface="Road", ground_grip=.48, force_load_n=1920.)
    result = review_vehicle_motion(rig, frames, ground_responses=settings)
    assert result["verified"] and result["metrics"]["surface_samples"] == {"Road": 16}
    for receiver, factor in [("Road", 1.), ("", 1.), ("Other", 1.), ("Apron", .48)]:
        frames[-1]["wheels"][0].update(force_surface=receiver, ground_grip=factor)
        assert not review_vehicle_motion(rig, frames, ground_responses=settings)["verified"]


@pytest.mark.parametrize("axles", [2, 3])
def test_independent_wheel_poses_accept_reordered_rows_and_reset(axles):
    rig, frames = _recording(axles)
    original = deepcopy((rig, frames))
    result = review_vehicle_motion(rig, iter(frames), ground_height=0., require_motion=True,
                                   require_meshes=True, require_steering=True)
    assert result["verified"], result
    assert result["metrics"]["wheel_count"] == 2 * axles
    assert result["metrics"]["mesh_samples"] == 8 * axles
    assert result["metrics"]["travel_m"] == pytest.approx(.68)
    assert (rig, frames) == original


@pytest.mark.parametrize(("field", "value"), [
    ("wheel_id", "front_r"),
    ("wheel_id", "missing"),
    ("mesh_binding", "Hub_front_r"),
    ("mesh_position", [0, 0, 0]),
    ("mesh_rotation", [0, 0, 0]),
    ("mesh_scale", [1, 0, 1]),
    ("steering_angle", .1),
    ("spin_angle", 3.14),
    ("suspension_length", .24),
    ("mount_world", [0, .6, 0]),
    ("center_world", [0, .34, 0]),
    ("contact_point", [0, .1, 0]),
    ("contact_normal", [0, -1, 0]),
    ("radius", .3),
    ("drive_force", 1.e6),
    ("suspension_force", -200.),
    ("brake_force", 50.),
    ("compression", float("nan")),
    ("grounded", False),
    ("contact_entity", 0),
])
def test_corrupt_wheel_measurements_fail_closed(field, value):
    rig, frames = _recording(3)
    frames[1]["wheels"][0][field] = value
    result = review_vehicle_motion(rig, frames)
    assert result["issues"] and not result["verified"]


def test_required_motion_and_steering_cannot_be_proved_by_static_reset_or_empty_data():
    rig, frames = _recording(3)
    for recording in ([], [frames[0]], [frames[0], frames[-1]]):
        assert not review_vehicle_motion(rig, recording, require_motion=True)["verified"]
        assert not review_vehicle_motion(rig, recording, require_steering=True)["verified"]
    assert not review_vehicle_motion(rig, frames, ground_height=.25)["verified"]
    assert not review_vehicle_motion(rig, frames[::-1])["verified"]
    frames[-1]["chassis"] = "Different"
    assert not review_vehicle_motion(rig, frames)["verified"]


def test_reverse_motion_and_consistently_but_incorrectly_reversed_mesh_spin():
    rig, frames = _recording(2)
    for frame in frames:
        for wheel in frame["wheels"]:
            wheel["spin_angle"] *= -1.
            wheel["angular_velocity"] *= -1.
            wheel["mesh_rotation"][0] *= -1.
    # All three wheel telemetry fields agree, but the vehicle went forward.
    result = review_vehicle_motion(rig, frames, ground_height=0., require_motion=True)
    assert not result["verified"]
    for frame in frames:
        distance = frame["position"][0]
        frame["position"][0] = -distance
        for wheel in frame["wheels"]:
            for field in ("mount_world", "center_world", "mesh_position", "contact_point"):
                wheel[field][0] -= 2 * distance
    result = review_vehicle_motion(rig, frames, ground_height=0., require_motion=True)
    assert result["verified"], result


def _link_recording(axles, compression_at_start=.06):
    """Straight jounce, then a 40 mm rack turn at rest length on flat ground."""
    rig = vehicle_rig_preset(axles)
    rig["linkage"] = dict(
        arm_length=.48, upright_height=.3, steering_arm=.16, steering_inset=.03,
        shaft_length=.62, rack_travel=.064, max_plunge=.05, max_inboard_angle=23.,
        max_outboard_angle=50., bindings={},
    )
    for spec in rig["wheels"]:
        spec["driven"] = spec["axle"] != "rear"
    # Two roots of the left and right 480 mm rod constraints at -40 mm rack.
    turn = {-1: .24677669484390224, 1: .26037200477733324}
    frames = []
    for i, compression in enumerate((compression_at_start, 0.)):
        position = (2., .10 - compression, -3. + .34 * i)
        rows = []
        for spec in rig["wheels"]:
            x, _, z = spec["mount_position"]
            side = 1 if x > 0 else -1
            wid = spec["wheel_id"]
            wheel_x = position[0] + x
            wheel_z = position[2] + z
            y = .34 - compression
            cx = wheel_x - side * (.48 - math.sqrt(.48**2 - compression**2))
            steering = turn[side] * i if spec["steerable"] else 0.
            rack = -.04 * i if spec["steerable"] else 0.
            spin = i + .25
            pins = {}
            for role, dy in (("upper_arm", .15), ("lower_arm", -.15)):
                pins[role] = ((wheel_x - side * .48, y + dy, wheel_z),
                              (cx, .34 + dy, wheel_z))
            if spec["steerable"]:
                dx = -side * .03 * math.cos(steering) - .16 * math.sin(steering)
                dz = side * .03 * math.sin(steering) - .16 * math.cos(steering)
                pins["tie_rod"] = ((wheel_x - side * .51 + rack, y, wheel_z - .16),
                                   (cx + dx, .34, wheel_z + dz))
            if spec["driven"]:
                pins["halfshaft"] = ((wheel_x - side * .62, y, wheel_z), (cx, .34, wheel_z))
            links = {}
            for role, (a, b) in pins.items():
                dx, dy, dz = (v - u for u, v in zip(a, b))
                roll = side * math.degrees(spin) if role == "halfshaft" else 0.
                # Planar fixtures have either elevation or yaw, never both.
                yaw = math.degrees(math.atan2(-dz, dx))
                rise = side * math.degrees(math.atan2(dy, abs(dx)))
                links[role] = dict(
                    mesh_binding=wid + "_" + role,
                    mesh_position=[.5 * (v + u) for u, v in zip(a, b)],
                    mesh_rotation=[roll, yaw, rise], mesh_scale=[math.dist(a, b), .02, .02],
                )
            rig["linkage"]["bindings"][wid] = {key: link["mesh_binding"] for key, link in links.items()}
            rows.append(dict(
                wheel_id=wid, radius=.34, mount_world=[wheel_x, position[1] + .56, wheel_z],
                center_world=[cx, .34, wheel_z], contact_point=[cx, 0., wheel_z],
                contact_normal=[0., 1., 0.], grounded=True, contact_entity=1, rack_offset=rack,
                suspension_length=.32 - compression, compression=compression,
                suspension_force=32000. * compression, drive_force=0., brake_force=0.,
                steering_angle=steering, spin_angle=spin, angular_velocity=60.,
                mesh_binding="Hub_" + wid, mesh_position=[cx, .34, wheel_z], mesh_scale=[.68] * 3,
                mesh_rotation=[math.degrees(spin), math.degrees(steering), 0.], links=links,
            ))
        frames.append(dict(frame=i, chassis="Truck", steering=.625 * i, position=position,
                           rotation=[0., 0., 0.], wheels=rows))
    return rig, frames


@pytest.mark.parametrize("axles", [2, 3])
def test_constraints_accept_independent_linkage_recording(axles):
    rig, frames = _link_recording(axles)
    original = deepcopy((rig, frames))
    result = review_vehicle_motion(rig, frames, ground_height=0., require_meshes=True,
                                   require_steering=True, require_motion=True)
    assert result["verified"], result
    assert result["metrics"]["link_counts_by_role"] == {
        "upper_arm": 4 * axles, "lower_arm": 4 * axles, "tie_rod": 4, "halfshaft": 4 * (axles - 1),
    }
    assert result["metrics"]["max_lateral_shift_m"] > .003
    assert result["metrics"]["max_link_endpoint_error_m"] < 1e-9
    assert result["metrics"]["max_outboard_angle_deg"] > 14.
    assert (rig, frames) == original


@pytest.mark.parametrize("fault", [
    "dislocated", "stretched", "spin", "duplicate", "missing", "undriven", "frozen_rack",
    "inverted_scale", "width", "displaced_track", "nonfinite", "tie_rod", "inboard", "outboard", "plunge",
])
def test_constraint_corruption_fails_even_when_wheel_telemetry_agrees(fault):
    rig, frames = _link_recording(3)
    row = frames[0]["wheels"][0]
    links = row["links"]
    if fault == "dislocated":
        links["upper_arm"]["mesh_position"][0] += .001
    elif fault == "stretched":
        links["lower_arm"]["mesh_scale"][0] += .002
    elif fault == "spin":
        links["halfshaft"]["mesh_rotation"][0] *= -1.
    elif fault == "duplicate":
        links["tie_rod"]["mesh_binding"] = links["upper_arm"]["mesh_binding"]
    elif fault == "missing":
        del links["tie_rod"]
    elif fault == "undriven":
        frames[0]["wheels"][-1]["links"]["halfshaft"] = links["halfshaft"]
    elif fault == "frozen_rack":
        frames[1]["steering"] = 0.
    elif fault == "inverted_scale":
        links["lower_arm"]["mesh_scale"][0] *= -1.
    elif fault == "width":
        frames[1]["wheels"][0]["links"]["halfshaft"]["mesh_scale"][1] *= 2.
    elif fault == "displaced_track":
        for key in ("contact_point", "center_world", "mesh_position"):
            row[key][0] = row["mount_world"][0]
    elif fault == "nonfinite":
        links["halfshaft"]["mesh_rotation"][2] = math.nan
    elif fault == "tie_rod":
        row["steering_angle"] = .02
        row["mesh_rotation"][1] = math.degrees(.02)
    elif fault == "plunge":
        rig["linkage"]["max_plunge"] = .0001
    else:
        rig["linkage"][f"max_{fault}_angle"] = 2.
    result = review_vehicle_motion(rig, frames)
    assert not result["verified"] and result["issues"]


def test_chassis_roll_and_full_droop_preserve_both_link_pins():
    rig, frames = _link_recording(3, compression_at_start=-.18)
    frame = frames[0]
    # Rotate the entire fixture 90 degrees around the world Z axis.
    def roll(v):
        return [-v[1], v[0], v[2]]

    frame["position"] = roll(frame["position"])
    frame["rotation"][2] += 90.
    for row in frame["wheels"]:
        row.update(contact_entity=0, grounded=False, suspension_force=0.)
        for key in ("center_world", "mount_world", "contact_point", "contact_normal"):
            row[key] = roll(row[key])
        for measured in [row, *row["links"].values()]:
            measured["mesh_position"] = roll(measured["mesh_position"])
            measured["mesh_rotation"][2] += 90.
    review = review_vehicle_motion(rig, [frame], require_meshes=True)
    assert review["verified"], review
    assert review["metrics"]["max_inboard_angle_deg"] > 16.
    assert review["metrics"]["grounded_samples"] == 0


def test_unbound_links_must_not_claim_visual_proof_or_swap_actors():
    rig, frames = _link_recording(2)
    rig["linkage"]["bindings"].clear()
    rod = frames[-1]["wheels"][0]["links"]["tie_rod"]
    rod["mesh_binding"] = "ReplacementRod"
    assert not review_vehicle_motion(rig, frames)["verified"]
    for frame in frames:
        for row in frame["wheels"]:
            row["links"] = {}
    result = review_vehicle_motion(rig, frames)
    assert result["verified"] and result["metrics"]["link_samples"] == 0
    assert not review_vehicle_motion(rig, frames, require_meshes=True)["verified"]
    frames[0]["wheels"][0]["steering_angle"] = .01
    frames[0]["wheels"][0]["mesh_rotation"][1] = math.degrees(.01)
    assert not review_vehicle_motion(rig, frames)["verified"]


def _instrumented_turn(*, reverse=False, braking=True, grip=False, support=None, rates=None):
    from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import (
        VehicleControlInput, VehicleDynamicsRuntime, normalize_vehicle_rig, vehicle_rig_preset,
    )

    rig = vehicle_rig_preset(3)
    rig.update(drivetrain={}, abs={}, torque_split={
        "center_lock": .26, "axles": [
            {"axle": "middle", "share": .21, "lock": .4},
            {"axle": "rear", "share": .54, "lock": .14},
            {"axle": "front", "share": .25, "lock": .23},
        ],
    })
    for wheel in rig["wheels"]:
        wheel.update(radial_stiffness=180000., brake_torque=1600.)
        if grip:
            wheel.update(tire_width=.23, pressure_kpa=180., reference_pressure_kpa=235.)
    if grip:
        rig["traction_control"] = {}
        rig["torque_split"]["center_locked"] = True
        rig["torque_split"]["axles"][1]["locked"] = True
    rig = normalize_vehicle_rig(rig)
    driver = VehicleDynamicsRuntime.from_definition(rig)
    direction = -1. if reverse else 1.
    # Controlled, unequal initial shaft rates exercise all lock reactions.
    for wheel, rate in zip(rig["wheels"], rates or (9., 11., 25., 23., 30., 29.)):
        driver._wheel_angular_velocity[wheel["wheel_id"]] = direction * rate
        driver._pressures[wheel["wheel_id"]] = .64
    if grip:
        driver.gearbox.gear = -1 if reverse else 1
        driver.gearbox.traction_multiplier = .7

    def ground(start, *_):
        if support is not None and not support(*start):
            return None
        return {"distance": start[1] - .018 * start[0]}

    controls = VehicleControlInput(brake=.31, handbrake=.61) if braking else VehicleControlInput(throttle=.45 * direction)
    frame = driver.step_definition([0.]*3, [0., 0., direction*8.], controls, ground, delta_time=1./120.).to_dict()
    frame.update(frame=1, chassis="Truck", position=[0.]*3, rotation=[0.]*3)
    for row, wheel in zip(frame["wheels"], rig["wheels"]):
        row.update(radius=wheel["radius"], contact_entity=2 if row["grounded"] else 0)
    return rig, frame


@pytest.mark.parametrize("reverse", [False, True])
def test_loaded_contact_and_per_wheel_abs_preserve_parking_brake(reverse):
    rig, frame = _instrumented_turn(reverse=reverse)
    frame["wheels"].reverse()
    result = review_vehicle_motion(rig, [frame])
    assert result["verified"], result["issues"]
    metrics = result["metrics"]
    assert metrics["abs_modulated_samples"] == 6 and metrics["loaded_radius_samples"] == 6
    assert metrics["max_radial_balance_error_n"] < 1.e-7
    front, middle, rear = frame["wheels"][5], frame["wheels"][3], frame["wheels"][1]
    assert front["abs_pressure"] < .64 < middle["abs_pressure"]
    assert abs(rear["tire"]["brake_torque"]) == pytest.approx(1600. * .61)
    # Pose refresh can follow the force substep. Preserve the preload
    # evidence while updating the support and geometric deflection.
    front["deflection"] += .0007
    front["contact_point"] = list(front["contact_point"])
    front["contact_point"][1] += .0007
    assert review_vehicle_motion(rig, [frame])["verified"]


@pytest.mark.parametrize("fault", [
    "force_radius", "deflection", "normal_load", "spring", "pressure", "previous_pressure",
    "no_previous_pressure", "parking", "pedal", "brake_limit", "missing_support",
])
def test_changed_tire_pressure_and_load_measurements_fail(fault):
    rig, frame = _instrumented_turn()
    first = frame["wheels"][0]
    if fault in ("force_radius", "deflection"):
        first[fault] += .003
    elif fault == "normal_load":
        first["tire"]["normal_load"] += 17.
        first["suspension_force"] += 17.
    elif fault == "spring":
        first["suspension_force"] += .8
    elif fault == "pressure":
        first["abs_pressure"] = .64
    elif fault == "previous_pressure":
        first["abs_input_pressure"] = .82
    elif fault == "no_previous_pressure":
        first.pop("abs_input_pressure")
    elif fault == "parking":
        frame["handbrake"] = 0.
    elif fault == "pedal":
        frame["brake"] += .1
    elif fault == "brake_limit":
        first["tire"]["brake_torque"] *= .5
    elif fault == "missing_support":
        first["deflection"] = -.0001
    assert not review_vehicle_motion(rig, [frame])["verified"]


@pytest.mark.parametrize("fault", ["unweighted", "wrong_split", "axle_lock", "center_lock", "swap_bias"])
def test_differential_verification_rejects_wrong_shaft_and_torque_even_if_sum_balances(fault):
    rig, frame = _instrumented_turn(braking=False)
    result = review_vehicle_motion(rig, [frame])
    assert result["verified"], result["issues"]
    gearbox = frame["gearbox"]
    assert gearbox["mean_omega"] == pytest.approx(.25*10. + .21*24. + .54*29.5)
    if fault == "unweighted":
        gearbox["mean_omega"] = (10. + 24. + 29.5) / 3.
    elif fault == "wrong_split":
        rig["torque_split"]["axles"][0]["share"] += .05
        rig["torque_split"]["axles"][1]["share"] -= .05
    elif fault == "axle_lock":
        rig["torque_split"]["axles"][1]["lock"] = 0.
    elif fault == "center_lock":
        rig["torque_split"]["center_lock"] = 0.
    elif fault == "swap_bias":
        # Keep net engine torque and both wheel angular impulses intact.
        for row, change in zip(frame["wheels"], (7., -7.)):
            tire = row["tire"]
            tire["drive_torque"] += change
            row["drive_force"] += change / row["force_radius"]
            tire["longitudinal_force"] += change / row["force_radius"]
    assert not review_vehicle_motion(rig, [frame])["verified"]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("braking", [False, True])
def test_traction_abs_patch_and_locked_differentials_in_both_directions(braking, reverse):
    rig, frame = _instrumented_turn(grip=True, braking=braking, reverse=reverse)
    frame["wheels"].reverse()
    result = review_vehicle_motion(rig, [frame])
    assert result["verified"], result["issues"]
    m = result["metrics"]
    assert m["patch_samples"] == m["locked_wheel_samples"] == 6
    assert 0. < m["max_patch_area_m2"] < .1
    assert m["max_lock_error_nm"] < 1.e-8
    assert m["traction_samples"] == 1 and m["traction_cut_samples"] == int(not braking)
    assert m["min_traction_multiplier"] == pytest.approx(.7 + (2. if braking else -8.) / 120.)
    rear, middle, front = [[r["tire"]["omega"] for r in frame["wheels"][i:i+2]] for i in range(0, 6, 2)]
    assert rear[0] == pytest.approx(rear[1])
    assert sum(rear) == pytest.approx(sum(middle))
    assert sum(rear) == pytest.approx(sum(front))
    assert front[0] != pytest.approx(front[1])


@pytest.mark.parametrize("fault", [
    "raw_output_torque", "traction_before", "traction_multiplier", "traction_slip",
    "lock_torque", "free_omega", "pressure_kpa", "force_load_n", "patch_width_m",
    "patch_length_m", "patch_area_m2", "force_patch_hits", "patch_hits", "fractional_hits",
    "missing_lock", "missing_controller", "unlocked_axle", "unlocked_center", "unloaded_patch",
])
def test_independent_grip_review_rejects_tampered_measurements(fault):
    rig, frame = _instrumented_turn(grip=True, braking=False)
    wheel = frame["wheels"][0]
    if fault in frame["gearbox"]:
        frame["gearbox"][fault] += .01
    elif fault in wheel["tire"]:
        wheel["tire"][fault] += .01
    elif fault == "fractional_hits":
        wheel["patch_hits"] = 3.5
    elif fault == "missing_lock":
        wheel["tire"].pop("lock_torque")
    elif fault == "missing_controller":
        frame["gearbox"].pop("traction_before")
    elif fault == "unlocked_center":
        rig["torque_split"]["center_locked"] = False
    elif fault == "unlocked_axle":
        rig["torque_split"]["axles"][1]["locked"] = False
    elif fault == "unloaded_patch":
        wheel["force_patch_hits"] = 0
    elif fault == "force_patch_hits":
        wheel[fault] = 4
    elif fault == "patch_hits":
        wheel[fault] = 0
    else:
        wheel[fault] += .01
    assert not review_vehicle_motion(rig, [frame])["verified"]


def test_equal_and_opposite_shaft_tamper_cannot_hide_an_unlocked_pair():
    rig, frame = _instrumented_turn(grip=True, braking=False)
    # Preserve axle and center momentum, the free tire solution and the
    # local angular impulse. Violate only the rigid rear axle constraint.
    for row, change in zip(frame["wheels"][-2:], (1., -1.)):
        tire = row["tire"]
        tire["omega"] += change
        tire["lock_torque"] += change * rig["drivetrain"]["wheel_inertia"] / frame["step_seconds"]
        row["angular_velocity"] = tire["omega"]
    result = review_vehicle_motion(rig, [frame])
    assert not result["verified"] and "axle lock" in result["issues"][0]


@pytest.mark.parametrize("edge,hits", [(-.81, 4), (-.79, 1), (0., 0)])
def test_partial_pressure_patch_requires_a_supported_centroid(edge, hits):
    rig, frame = _instrumented_turn(grip=True, braking=False, support=lambda x, y, z: x >= edge)
    review = review_vehicle_motion(rig, [frame])
    assert review["verified"], review["issues"]
    left = frame["wheels"][0]
    assert left["patch_hits"] == left["force_patch_hits"] == hits
    if hits:
        assert review["metrics"]["partial_patch_samples"] == 3
        assert review["metrics"]["max_patch_offset_m"] == pytest.approx(.85 * .23 / (4 * hits))
        left["contact_point"] = list(left["contact_point"])
        left["contact_point"][0] += .003
    else:
        assert left["patch_area_m2"] == 0.
        left["patch_area_m2"] = .004
    assert not review_vehicle_motion(rig, [frame])["verified"]


def test_motion_review_accepts_pre_grip_traces_without_optional_fields():
    rig, frame = _instrumented_turn(braking=False)
    for key in ("raw_output_torque", "traction_before", "traction_multiplier", "traction_slip"):
        frame["gearbox"].pop(key)
    for row in frame["wheels"]:
        for key in ("free_omega", "lock_torque"):
            row["tire"].pop(key)
        for key in ("pressure_kpa", "force_patch_hits", "patch_hits", "patch_length_m",
                    "patch_width_m", "patch_area_m2", "force_load_n"):
            row.pop(key, None)
    assert review_vehicle_motion(rig, [frame])["verified"]


def test_brake_reaction_precedes_differential_impulse_when_wheel_changes_direction():
    rig, frame = _instrumented_turn(grip=True, rates=(-12., -13., 25., 23., 30., 29.))
    tire = frame["wheels"][0]["tire"]
    assert tire["brake_torque"] > 0. and tire["free_omega"] < 0. < tire["omega"]
    review = review_vehicle_motion(rig, [frame])
    assert review["verified"], review["issues"]


def test_force_footprint_survives_transition_to_airborne_pose_without_powertrain():
    rig, frame = _instrumented_turn(grip=True, braking=False)
    for key in ("abs", "traction_control", "drivetrain", "torque_split"):
        rig.pop(key)
    for row in frame["wheels"]:
        row.pop("tire")
        row.update(drive_force=0., brake_force=0.)
    # The latest pose loses the road while the force sample still records load.
    left = frame["wheels"][0]
    spec = rig["wheels"][0]
    length = spec["suspension_rest_length"] + spec["suspension_travel"]
    x, y, z = left["mount_world"]
    left.update(grounded=False, patch_hits=0, contact_entity=0, deflection=0., suspension_force=0.,
                suspension_length=length, compression=-spec["suspension_travel"], center_world=[x, y - length, z])
    assert left["force_patch_hits"] == 5 and left["force_load_n"] > 0.
    result = review_vehicle_motion(rig, [frame])
    assert result["verified"], result["issues"]
    left["force_load_n"] = 0.
    assert not review_vehicle_motion(rig, [frame])["verified"]
