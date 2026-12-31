"""Offline wheel, gearbox and load-transfer contracts for the opt-in drivetrain."""
from dataclasses import replace
import math
import random

import pytest

from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import (
    VehicleControlInput, VehicleDynamicsRuntime, normalize_vehicle_rig, vehicle_rig_preset,
)
from tech_connector.game_engine.runtime.vehicle_drivetrain import (
    AbsSettings, DrivetrainSettings, DrivetrainState, TorqueSplitSettings,
    abs_pressure, axle_torque, engine_torque, evaluate, normalize_abs, normalize_drivetrain,
    normalize_torque_split, shift, wheel_torque, TractionControlSettings,
    lock_torque, normalize_traction_control, traction_multiplier, traction_slip,
)
from tech_connector.game_engine.runtime.vehicle_linkage import with_vehicle_linkage


@pytest.mark.parametrize("bad", [
    None, True, {"idle_rpm": 0}, {"final_drive": -3}, {"friction": float("inf")},
    {"wheel_inertia": False}, {"wheel_inertia": 0}, {"differential_lock": 1.1},
    {"forward_gears": [3., 3.]}, {"forward_gears": []}, {"torque_curve": [[0, 100]]},
    {"torque_curve": [[0, 10], [2000, 30], [2000, 60]]}, {"wrong_key": 1},
])
def test_reject_invalid_settings(bad):
    with pytest.raises(ValueError):
        normalize_drivetrain(bad)


def test_require_driven_wheels_only_for_an_engine():
    definition = vehicle_rig_preset()
    for wheel in definition["wheels"]:
        wheel["driven"] = False
    normalize_vehicle_rig(definition)
    with pytest.raises(ValueError, match="driven wheel"):
        normalize_vehicle_rig(dict(definition, drivetrain={}))


def test_torque_curve_transmission_ratio_shift_delay_and_rev_limiter():
    d = DrivetrainSettings(final_drive=4., forward_gears=(3., 1.5), reverse_ratio=2.,
                           torque_curve=((1000., 100.), (3000., 200.)), shift_time=.15, efficiency=.8)
    state = DrivetrainState()
    assert engine_torque(d, 0.) == 100.
    assert engine_torque(d, 2000.) == 150.
    assert engine_torque(d, 7000.) == 200.
    shift(d, state, 2000. * math.pi / 360., .5, .01)
    assert state.rpm == pytest.approx(2000.)
    assert state.output_torque == pytest.approx(150. * .5 * 4. * 3. * .8)
    shift(d, state, 50., 1., .01)
    assert state.gear == 2 and state.output_torque == 0.
    shift(d, state, 50., 1., .10)
    assert state.output_torque == 0.
    shift(d, state, 50., 1., .06)
    assert state.output_torque > 0.
    shift(d, state, 150., 1., .01)
    assert state.rpm == d.redline_rpm and state.output_torque == 0.
    shift(d, state, 15., 1., .01)
    assert state.gear == 1 and state.output_torque == 0.
    shift(d, state, 0., -.25, .01)
    assert state.gear == -1 and state.output_torque == pytest.approx(-.25 * 2. * 4. * .8 * 100.)


@pytest.mark.parametrize("count", [2, 4, 6])
def test_differential_redistributes_but_never_creates_torque(count):
    d = DrivetrainSettings()
    wheels = [20.] + [40.] * (count - 1)
    state = DrivetrainState(mean_omega=sum(wheels) / count, output_torque=870.)
    assert {wheel_torque(d, state, w, count) for w in wheels} == {870. / count}
    locked = replace(d, differential_lock=.5)
    outputs = [wheel_torque(locked, state, w, count) for w in wheels]
    assert outputs[0] > 870. / count > outputs[-1]
    assert sum(outputs) == pytest.approx(870.)


def test_viscous_differential_has_no_overshoot_on_slow_frames():
    d = DrivetrainSettings(differential_lock=1.)
    state = DrivetrainState(mean_omega=50.)
    for dt in (1/120, 1/30, .1, .25):
        speed = 30. + wheel_torque(d, state, 30., 2, dt) * dt / d.wheel_inertia
        assert 30. < speed <= 50.
        assert speed == pytest.approx(50. - 20. * math.exp(-20. * dt))


def test_rolling_slip_signs_low_grip_and_camber_thrust():
    d = DrivetrainSettings(friction=.3)

    def sample(omega, lateral=0., camber=0.):
        return evaluate(d, omega, 0., 0., .4, 2000., 10., lateral, 300., 1/60, camber)

    stationary = evaluate(d, 0., 0., 0., .4, 2000., 0., 0., 300., 1/60, .08)
    assert stationary.longitudinal_force == stationary.lateral_force == 0.
    rolling = sample(25.)
    assert rolling.slip_ratio == 0. and abs(rolling.longitudinal_force) < 1.e-8
    assert sample(25., camber=.04).lateral_force > 0.
    assert sample(25., camber=-.04).lateral_force < 0.
    skid = sample(10., -5.)
    assert skid.slip_ratio == pytest.approx(-.6)
    assert skid.longitudinal_force < 0. and skid.lateral_force > 0. and skid.slip_angle < 0.
    spinning = sample(85., 3.)
    assert spinning.slip_ratio > 0. and spinning.longitudinal_force > 0. and spinning.lateral_force < 0.
    assert math.hypot(spinning.longitudinal_force, spinning.lateral_force) == pytest.approx(600.)


def test_spinning_or_locked_wheels_do_not_force_an_automatic_shift():
    d = DrivetrainSettings(forward_gears=(6., 2.), final_drive=5., shift_time=.25)
    state = DrivetrainState()
    # A high shaft speed during a stationary burnout must not trigger a shift.
    shift(d, state, 19., 1., .01, road_omega=0.)
    assert d.upshift_rpm < state.rpm < d.redline_rpm and state.gear == 1
    shift(d, state, 19., 1., .01, road_omega=19.)
    assert state.gear == 2 and state.output_torque == 0.
    # Even if the shaft locks, the car still has enough road speed to remain in 2nd.
    shift(d, state, 0., 0., .26, road_omega=19.)
    assert state.gear == 2 and state.rpm == d.idle_rpm
    shift(d, state, 5., 0., .01, road_omega=5.)
    assert state.gear == 1


def test_opposite_direction_controls_brake_before_reverse():
    runtime = VehicleDynamicsRuntime.from_definition(dict(vehicle_rig_preset(), drivetrain={}))

    def tick(speed):
        return runtime.step_definition((0., 0., 0.), (0., 0., speed), VehicleControlInput(-1.),
                                       lambda origin, *_: {"distance": origin[1]}, delta_time=.02)

    rolling = tick(6.)
    assert rolling.gearbox.gear == 1 and rolling.gearbox.output_torque == 0.
    assert rolling.total_force[2] < 0. and all(w.brake_force < 0. for w in rolling.wheels)
    reverse = tick(0.)
    assert reverse.gearbox.gear == -1 and reverse.total_force[2] < 0.


def test_upshift_requires_available_power_in_the_next_gear():
    d = DrivetrainSettings(final_drive=4., efficiency=.8, forward_gears=(3., 1.5),
                           torque_curve=((1000., 100.), (3000., 200.), (6000., 150.)))
    rolling = 6000. * math.pi / (30. * 12.)
    # Road speed corresponds to 6000 RPM in first, 3000 RPM in second.
    available = 200. * .2 * .8 * 6. * rolling
    state = DrivetrainState()
    shift(d, state, rolling, .2, .01, rolling, available + 1.)
    assert state.gear == 1 and state.output_torque > 0.
    shift(d, state, rolling, .2, .01, rolling, available - 1.)
    assert state.gear == 2 and state.output_torque == 0.
    shift(d, state, rolling, 0., .2, rolling, available * 10.)
    assert state.output_torque == 0.


@pytest.mark.parametrize("steering, expected_gear", [(0., 2), (1., 1)])
def test_previous_tire_scrub_defers_light_throttle_shift_until_straight(steering, expected_gear):
    runtime = VehicleDynamicsRuntime.from_definition(dict(vehicle_rig_preset(3), drivetrain={}))

    def tick(speed, steer=0.):
        return runtime.step_definition((0., 0., 0.), (0., 0., speed), VehicleControlInput(.2, steer),
                                       lambda origin, *_: {"distance": origin[1]}, delta_time=.02)

    assert tick(14.75, steering).gearbox.gear == 1
    assert tick(15.).gearbox.gear == expected_gear
    assert tick(15.).gearbox.gear == 2


@pytest.mark.parametrize("bad", [
    None, [], {"slip_limit": -1.}, {"slip_limit": 1.2}, {"slip_restore": .19},
    {"min_speed": 0.}, {"min_speed": float("inf")}, {"apply_rate": True}, {"release_rate": 0.},
    {"unknown": 1.},
])
def test_reject_invalid_abs_controls(bad):
    with pytest.raises(ValueError):
        normalize_abs(bad)


@pytest.mark.parametrize("bad", [
    {}, {"axles": [None]}, {"axles": [{"axle": "front", "share": 1.}]},
    {"axles": [{"axle": "rear", "share": .5}, {"axle": "REAR", "share": .5}]},
    {"axles": [{"axle": "rear", "share": .5}, {"axle": "front", "share": .3}]},
    {"axles": [{"axle": "rear", "share": .5}, {"axle": "other", "share": .5}]},
    {"axles": [{"axle": "rear", "share": .5}, {"axle": "front", "share": .5, "lock": -1.}]},
    {"axles": [{"axle": "rear", "share": .5}, {"axle": "front", "share": .5}], "center_lock": 1.1},
])
def test_explicit_torque_shares_must_cover_driven_axles_once(bad):
    with pytest.raises(ValueError):
        normalize_torque_split(bad, ["front", "front", "rear", "rear"])


@pytest.mark.parametrize("axles, shares", [
    (["rear"], [1.]),
    (["front", "rear"], [.4, .6]),
    (["front", "middle", "rear"], [.32, .34, .34]),
])
def test_open_differentials_use_the_specified_torque_shares(axles, shares):
    data = {"axles": [{"axle": name.upper(), "share": part} for name, part in zip(axles, shares)]}
    normalized = normalize_torque_split(data, axles * 2)
    assert normalize_torque_split(normalized, axles) == normalized
    split = TorqueSplitSettings(**normalized)
    d = DrivetrainSettings(differential_lock=.6)
    state = DrivetrainState(output_torque=1000.)
    for item, label, share in zip(split.axles, axles, shares):
        assert item.axle == label
        value = axle_torque(d, state, 10., len(axles) * 2, 5., 2, 0., item.share, item.lock, split.center_lock, 1/60)
        assert value == pytest.approx(share * 500.)


def test_axle_and_center_locks_act_on_independent_speed_differences():
    d = DrivetrainSettings()
    state = DrivetrainState()
    # Fast axle at 60, slow at 20. Fast wheel on fast axle at 80.
    center = axle_torque(d, state, 80., 4, 60., 2, 40., .4, 0., 1., .02)
    same_axle = axle_torque(d, state, 40., 4, 60., 2, 40., .4, 0., 1., .02)
    other_axle = axle_torque(d, state, 20., 4, 20., 2, 40., .6, 0., 1., .02)
    assert center == same_axle == -other_axle and center < 0.
    fast = axle_torque(d, state, 80., 4, 60., 2, 40., .4, .8, 0., .02)
    slow = axle_torque(d, state, 40., 4, 60., 2, 40., .4, .8, 0., .02)
    assert fast == -slow and fast < 0.


def test_coupling_conserves_total_torque_and_never_creates_energy():
    rng = random.Random(1701)
    for _ in range(128):
        d = DrivetrainSettings(wheel_inertia=rng.uniform(.5, 40.))
        dt = rng.choice((1/120, 1/60, .2))
        axles = [[rng.uniform(-120., 120.) for _ in range(rng.randint(1, 4))] for _ in range(3)]
        wheels = [w for pair in axles for w in pair]
        mean = sum(wheels) / len(wheels)
        shares = [.2, .45, .35]
        state = DrivetrainState(output_torque=rng.uniform(-3500., 3500.))
        shaft_rate = sum(part * sum(pair) / len(pair) for pair, part in zip(axles, shares))
        center = rng.random()
        power, total, after = 0., 0., 0.
        for pair, part in zip(axles, shares):
            lock = rng.random()
            for omega in pair:
                torque = axle_torque(d, state, omega, len(wheels), sum(pair)/len(pair), len(pair),
                                     mean, part, lock, center, dt)
                power += torque * omega
                total += torque
                bias = torque - state.output_torque * part / len(pair)
                after += (omega + bias * dt / d.wheel_inertia)**2
        assert total == pytest.approx(state.output_torque, abs=1.e-8)
        assert power <= shaft_rate * state.output_torque + 1.e-8
        assert after <= sum(omega**2 for omega in wheels) + 1.e-8


@pytest.mark.parametrize("direction", [-1., 1.])
def test_abs_releases_holds_rebuilds_and_resets_independently(direction):
    a = AbsSettings(**normalize_abs({}))

    def pressure(previous, slip, speed=20., load=4000., pedal=1.):
        vx = direction * speed
        return abs_pressure(a, previous, pedal, (1. - slip) * vx / .32, .32, vx, load, .01)

    left = pressure(1., .30)
    right = pressure(1., .02)
    assert left == pytest.approx(.84) and right == 1.
    assert pressure(left, .14) == left
    assert pressure(left, .05) == pytest.approx(.89)
    assert pressure(left, -.4) == pytest.approx(.89)
    assert pressure(.05, 1.) == 0.
    assert pressure(left, 1., speed=.2) == 1.
    assert pressure(left, 1., load=0.) == 1.
    assert pressure(left, 1., pedal=0.) == 1.


@pytest.mark.parametrize("hz", [30, 60, 120])
def test_abs_keeps_wheel_rolling_under_a_hard_stop(hz):
    d = DrivetrainSettings(friction=.45)
    controls = AbsSettings()
    speed, mass, radius = 26., 350., .34
    dt = 1. / hz
    pressure = 1.
    omega = speed / radius
    released = rebuilt = False
    for _ in range(8 * hz):
        previous = pressure
        pressure = abs_pressure(controls, pressure, 1., omega, radius, speed, mass*9.81, dt)
        tire = evaluate(d, omega, 0., 1800. * pressure, radius, mass*9.81, speed, 0., mass, dt)
        if speed > 5.:
            released |= pressure < previous
            rebuilt |= pressure > previous
            assert tire.omega > 0.
        assert abs(tire.brake_torque) <= pressure * 1800. + 1.e-8
        omega = tire.omega
        speed += tire.longitudinal_force * dt / mass
        if speed < .01:
            break
    assert released and rebuilt and speed < .01


@pytest.mark.parametrize("invalid", [
    False, None, [], {"min_speed": 0.}, {"release_rate": -1.}, {"slip_limit": float("nan")},
    {"slip_restore": .24}, {"slip_limit": False}, {"apply_rate": float("inf")}, {"other": 1.},
])
def test_reject_invalid_traction_settings(invalid):
    with pytest.raises(ValueError):
        normalize_traction_control(invalid)


def test_rigid_locks_are_opt_in_and_distinct_from_the_viscous_coupling():
    base = {"center_lock": .45, "axles": [
        {"axle": "left", "share": .2, "lock": .1}, {"axle": "right", "share": .8, "lock": .9},
    ]}
    names = ["left", "right"]
    original = normalize_torque_split(base, names)
    assert original == base
    split = TorqueSplitSettings(**original)
    assert not split.center_locked and not any(a.locked for a in split.axles)
    base["axles"][1]["locked"] = True
    base["center_locked"] = True
    new = normalize_torque_split(base, names)
    assert new == base and new != original
    assert TorqueSplitSettings(**new).axles[1].locked
    for key, owner in (("locked", base["axles"][1]), ("center_locked", base)):
        for invalid in ("false", 1, {}, None):
            owner[key] = invalid
            with pytest.raises(ValueError):
                normalize_torque_split(base, names)
        owner[key] = True


@pytest.mark.parametrize("center_locked", [False, True])
@pytest.mark.parametrize("axle_locked", [
    (False, False, False), (True, False, True), (False, True, False), (True, True, True),
])
def test_hard_lock_projects_post_contact_rates_without_gaining_energy(center_locked, axle_locked):
    d = DrivetrainSettings(wheel_inertia=4.2)
    # Different wheel counts catch accidentally averaging axle means instead of wheel speeds.
    values = [[-9., 37.], [55., 16., -1.], [8.]]
    speeds = [w for group in values for w in group]
    mean = sum(speeds) / len(speeds)
    for dt in (1/240, 1/60, .12):
        final, corrections = [], []
        for rates, locked in zip(values, axle_locked):
            axle_mean = sum(rates) / len(rates)
            torques = [lock_torque(d, omega, axle_mean, mean, locked, center_locked, dt) for omega in rates]
            projected = [w + t * dt / d.wheel_inertia for w, t in zip(rates, torques)]
            assert sum(projected) / len(rates) == pytest.approx(mean if center_locked else axle_mean)
            for i in range(1, len(rates)):
                spread = 0. if locked else rates[i] - rates[0]
                assert projected[i] - projected[0] == pytest.approx(spread, abs=1.e-10)
            final.extend(projected)
            corrections.extend(torques)
        assert sum(corrections) == pytest.approx(0., abs=1.e-9)
        assert sum(final) == pytest.approx(sum(speeds))
        # Inelastic projection removes exactly the energy in constrained motion.
        lost = sum(w*w for w in speeds) - sum(w*w for w in final)
        assert lost == pytest.approx(sum((w-v)**2 for w, v in zip(speeds, final)), abs=1.e-8)
        if not center_locked and not any(axle_locked):
            assert corrections == [0.] * len(speeds)


def test_post_contact_projection_uses_actual_free_rates_and_keeps_the_tire_impulse_balance():
    d = DrivetrainSettings()
    dt = .02
    samples = [evaluate(d, 16., 600., 0., .36, load, 5., 0., 320., dt) for load in (0., 5000.)]
    free = [t.free_omega for t in samples]
    assert free[0] > free[1]
    axle_mean = sum(free) / 2.
    for tire in samples:
        assert tire.free_omega == tire.omega and tire.lock_torque == 0.
        lock = lock_torque(d, tire.free_omega, axle_mean, axle_mean, True, False, dt)
        torque = tire.drive_torque + tire.brake_torque - .36 * tire.longitudinal_force + lock
        assert tire.input_omega + torque * dt / d.wheel_inertia == pytest.approx(axle_mean)


@pytest.mark.parametrize("direction", [-1., 1.])
def test_traction_control_ignores_braking_and_unsupported_wheels(direction):
    settings = TractionControlSettings(**normalize_traction_control({}))
    spring_load = 3500.
    power = direction * 800.
    assert traction_slip(settings, power, direction*30., .4, direction*10., spring_load) == pytest.approx(.2)
    assert traction_slip(settings, power, direction*8., .4, direction*10., spring_load) == 0.
    assert traction_slip(settings, power, direction*5., .4, 0., spring_load) == pytest.approx(1.)
    assert traction_slip(settings, power, direction*30., .4, 0., 0.) == 0.
    assert traction_slip(settings, 0., direction*30., .4, direction*10., spring_load) == 0.
    assert traction_multiplier(settings, .7, power, .2, .05) == pytest.approx(.3)
    assert traction_multiplier(settings, .7, power, .14, .05) == .7
    assert traction_multiplier(settings, .7, power, .09, .05) == pytest.approx(.8)
    assert traction_multiplier(settings, .7, 0., .6, .05) == pytest.approx(.8)
    assert traction_multiplier(settings, .1, power, .3, .05) == 0.
    assert traction_multiplier(settings, .9, power, 0., .2) == 1.


@pytest.mark.parametrize("hz", [30, 60, 120])
def test_traction_controller_reduces_measured_wheelspin_during_launch(hz):
    d, settings = DrivetrainSettings(friction=.45), TractionControlSettings()

    def launch(controlled):
        speed, omega, total = 0., 0., 0.
        multiplier, dt = 1., 1. / hz
        for _ in range(hz * 3):
            slip = traction_slip(settings, 1200., omega, .34, speed, 3200.)
            if controlled:
                multiplier = traction_multiplier(settings, multiplier, 1200., slip, dt)
            sample = evaluate(d, omega, 1200. * multiplier, 0., .34, 3200., speed, 0., 350., dt)
            total += abs(sample.slip_ratio)
            speed += sample.longitudinal_force * dt / 350.
            omega = sample.omega
        return speed, total

    base, spinning = launch(False)
    controlled, slip = launch(True)
    assert controlled > .8 * base > 0.
    assert slip < .1 * spinning


def test_stationary_hold_airborne_drive_and_airborne_braking():
    d = DrivetrainSettings(wheel_inertia=2.)
    for direction in (-1., 1.):
        t = evaluate(d, 0., direction * 300., 400., .34, 4000., 0., 0., 350., .02)
        assert t.omega == t.longitudinal_force == t.lateral_force == 0.
        assert t.brake_torque == pytest.approx(-direction * 300.)
        t = evaluate(d, 0., direction * 300., 0., .34, 0., 15., -3., 350., .02)
        assert t.omega == pytest.approx(direction * 3.)
        assert t.longitudinal_force == t.lateral_force == 0.
        t = evaluate(d, t.omega, 0., 1000., .34, 0., 15., -3., 350., .02)
        assert t.omega == 0.


def test_randomized_braking_respects_grip_and_energy_even_on_inconsistent_wheel_speeds():
    rng = random.Random(3312)
    d = DrivetrainSettings(friction=.82)
    for _ in range(256):
        vx, vy, w = rng.uniform(-45., 45.), rng.uniform(-20., 20.), rng.uniform(-145., 145.)
        radius, brake = rng.uniform(.2, .71), rng.uniform(0., 15000.)
        load, mass = rng.uniform(0., 12000.), rng.uniform(180., 3000.)
        dt = rng.choice((1/30, 1/60, 1/120, 1/240))
        t = evaluate(d, w, 0., brake, radius, load, vx, vy, mass, dt)
        fx, fy = t.longitudinal_force, t.lateral_force
        assert math.hypot(fx, fy) <= load * d.friction + 1.e-8
        assert t.omega * t.brake_torque <= 1.e-8
        assert t.omega == pytest.approx(w + (t.brake_torque - radius * fx) * dt / d.wheel_inertia)
        initial = mass*(vx**2 + vy**2) + d.wheel_inertia*w**2
        final = mass*((vx + fx*dt/mass)**2 + (vy + fy*dt/mass)**2) + d.wheel_inertia*t.omega**2
        assert final <= initial + 1.e-8


@pytest.mark.parametrize("axles", [2, 3])
def test_all_wheels_respect_final_antiroll_load_and_contact_frame(axles):
    rig = with_vehicle_linkage(vehicle_rig_preset(axles), arm_length=.5, upper_arm_length=.4, caster=5.)
    rig["drivetrain"] = {"friction": .45}
    rig["wheels"][0]["driven"] = False
    runtime = VehicleDynamicsRuntime.from_definition(rig)

    def banked_road(start, *_):
        return dict(distance=start[1] - .04*start[0], normal=(-.04, 1., 0.), surface_velocity=(0., 0., 1.))

    frame = runtime.step_definition((0., 0., 0.), (0., 0., 3.), VehicleControlInput(.4, .2),
                                    banked_road, delta_time=1/60)
    assert frame.grounded_wheels == axles * 2
    assert frame.wheels[0].tire.drive_torque == 0.
    assert all(row.steering_angle == 0. for row in frame.wheels[2:])
    assert sum(row.tire.drive_torque for row in frame.wheels) == pytest.approx(frame.gearbox.output_torque)
    for row in frame.wheels:
        assert row.tire.normal_load == row.suspension_force
        assert row.suspension_force != pytest.approx(row.compression * rig["wheels"][0]["spring_stiffness"])
        assert math.hypot(row.tire.longitudinal_speed, row.tire.lateral_speed) == pytest.approx(2.)
        assert row.camber < 0. and row.tire.camber > 0.
        assert abs(row.contact_point[1] - .04*row.contact_point[0]) < 1.e-7
        assert math.hypot(row.tire.longitudinal_force, row.tire.lateral_force) <= .45 * row.suspension_force + 1.e-8


@pytest.mark.parametrize("axles", [2, 3])
def test_split_surface_limits_grip_per_contact_and_does_not_change_other_wheels(axles):
    rig = dict(vehicle_rig_preset(axles), drivetrain={"friction": .8})
    runtime = VehicleDynamicsRuntime.from_definition(rig)

    def road(start, *_):
        return dict(distance=start[1], normal=(0., 1., 0.), collider="Lane" if start[0] > 0. else "Shoulder",
                    ground_response="dry" if start[0] > 0. else "ice")

    frame = runtime.step_definition((0., 0., 0.), (2., 0., 3.), VehicleControlInput(.7), road, delta_time=1/60)
    assert frame.grounded_wheels == axles * 2
    assert {wheel.force_surface for wheel in frame.wheels} == {"Lane", "Shoulder"}
    for wheel in frame.wheels:
        expected = 1. if wheel.contact_point[0] > 0. else .14
        assert wheel.ground_grip == expected
        demand = math.hypot(wheel.tire.longitudinal_force, wheel.tire.lateral_force)
        assert 0. < demand <= .8 * expected * wheel.suspension_force + 1.e-8


def test_rejected_ground_query_does_not_advance_transmission_and_previous_frame_is_stable():
    runtime = VehicleDynamicsRuntime.from_definition(dict(vehicle_rig_preset(), drivetrain={}))

    def tick(throttle, ground=lambda *_: None):
        return runtime.step_definition((0., 0., 0.), (0., 0., 0.), VehicleControlInput(throttle),
                                       ground, delta_time=.02)

    first = tick(1.)
    saved = first.to_dict()
    assert saved["gearbox"]["gear"] == 1 and saved["step_seconds"] == .02
    with pytest.raises(ValueError, match="distance"):
        tick(-1., lambda *_: {"hit": True})
    assert runtime.gearbox == first.gearbox
    assert tick(-1.).gearbox.gear == -1
    assert saved == first.to_dict()
