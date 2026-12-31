"""Load-limited tire forces and a geared drivetrain for the Garden wheel runtime.

Keep state per vehicle. SI units, wheel rates in radians per second, engine
speed in RPM. This reduced-coordinate tire law uses effective mass per wheel,
not a fitted Pacejka curve. See native/src/tc_drivetrain.h for the player path.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields


@dataclass(frozen=True)
class DrivetrainSettings:
    idle_rpm: float = 850.
    upshift_rpm: float = 5400.
    downshift_rpm: float = 1900.
    redline_rpm: float = 6200.
    shift_time: float = .18
    final_drive: float = 3.6
    reverse_ratio: float = 3.2
    efficiency: float = .90
    wheel_inertia: float = 1.35
    friction: float = 1.
    longitudinal_stiffness: float = 11.
    cornering_stiffness: float = 8.
    differential_lock: float = 0.
    camber_stiffness: float = .9
    forward_gears: tuple[float, ...] = (3.6, 2.05, 1.36, 1., .82)
    torque_curve: tuple[tuple[float, float], ...] = (
        (850., 145.), (2200., 225.), (4000., 250.), (5400., 214.), (6200., 175.),
    )


DRIVETRAIN_FIELDS = tuple(field.name for field in fields(DrivetrainSettings)
                          if field.name not in ("forward_gears", "torque_curve"))


@dataclass(frozen=True)
class AxleSplit:
    axle: str
    share: float
    lock: float = 0.
    locked: bool = False


@dataclass(frozen=True)
class TorqueSplitSettings:
    center_lock: float = 0.
    axles: tuple[AxleSplit, ...] = ()
    center_locked: bool = False

    def __post_init__(self):
        # Accept the JSON form produced by normalize_torque_split.
        axes = tuple(a if isinstance(a, AxleSplit) else AxleSplit(**a) for a in self.axles)
        object.__setattr__(self, "axles", axes)


@dataclass(frozen=True)
class AbsSettings:
    """Brake slip thresholds, minimum speed (m/s) and pressure rates (/s)."""

    slip_limit: float = .18
    slip_restore: float = .10
    min_speed: float = 2.
    release_rate: float = 16.
    apply_rate: float = 5.


@dataclass(frozen=True)
class TractionControlSettings:
    """Propulsion slip thresholds, speed floor (m/s) and torque rates (/s)."""

    slip_limit: float = .18
    slip_restore: float = .10
    min_speed: float = 2.
    release_rate: float = 8.
    apply_rate: float = 2.


@dataclass
class DrivetrainState:
    gear: int = 1
    rpm: float = 0.
    shift_remaining: float = 0.
    mean_omega: float = 0.
    output_torque: float = 0.
    raw_output_torque: float = 0.
    traction_before: float = 1.
    traction_multiplier: float = 1.
    traction_slip: float = 0.


@dataclass(frozen=True)
class TireState:
    omega: float = 0.
    drive_torque: float = 0.
    brake_torque: float = 0.
    slip_ratio: float = 0.
    slip_angle: float = 0.
    longitudinal_force: float = 0.
    lateral_force: float = 0.
    longitudinal_speed: float = 0.
    lateral_speed: float = 0.
    normal_load: float = 0.
    camber: float = 0.
    input_omega: float = 0.
    free_omega: float = 0.
    lock_torque: float = 0.


def _number(value, label):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"Drivetrain {label} must be a finite number.")
    return float(value)


def _settings_object(settings, keys, name):
    if not isinstance(settings, Mapping):
        raise ValueError(f"{name} settings must be an object.")
    extras = set(settings) - set(keys)
    if extras:
        raise ValueError(f"Unknown {name} settings: " + ", ".join(sorted(map(str, extras))))


def _normalize_slip_settings(settings, defaults, name):
    data = asdict(defaults)
    _settings_object(settings, data, name)
    data.update({key: _number(value, f"{name} {key}") for key, value in settings.items()})
    if not 0. <= data["slip_restore"] < data["slip_limit"] <= 1.:
        raise ValueError(f"{name} slip thresholds must satisfy 0 <= slip_restore < slip_limit <= 1.")
    for key in ("min_speed", "release_rate", "apply_rate"):
        if data[key] <= 0.:
            raise ValueError(f"{name} {key} must be positive.")
    return data


def normalize_abs(settings: Mapping) -> dict:
    """One calibration, independent pressure control at each wheel."""
    return _normalize_slip_settings(settings, AbsSettings(), "ABS")


def normalize_traction_control(settings: Mapping) -> dict:
    return _normalize_slip_settings(settings, TractionControlSettings(), "Traction control")


def _lock_flag(values, name):
    if name not in values:
        return {}
    if not isinstance(values[name], bool):
        raise ValueError(f"Torque split {name} must be true or false.")
    return {name: values[name]}


def _fraction(value, label):
    result = _number(value, label)
    if not 0. <= result <= 1.:
        raise ValueError(f"{label} must be between zero and one.")
    return result


def normalize_torque_split(settings: Mapping, driven_axles) -> dict:
    """Match one explicit share to each driven axle. Never invent a missing split."""
    _settings_object(settings, ("center_lock", "axles", "center_locked"), "torque split")
    axles = settings.get("axles")
    if not isinstance(axles, (tuple, list)) or not axles:
        raise ValueError("Torque split requires a list of driven axles.")
    driven = set(driven_axles)
    if not driven:
        raise ValueError("A torque split requires driven wheels.")
    names = {}
    for name in driven:
        names.setdefault(name.casefold(), []).append(name)
    remaining = set(driven)
    result = []
    for row in axles:
        _settings_object(row, ("axle", "share", "lock", "locked"), "axle split")
        name = row.get("axle")
        if not isinstance(name, str) or not name.strip() or any(ord(c) < 32 for c in name):
            raise ValueError("A torque split requires a nonempty axle name.")
        name = name.strip()
        if name not in driven:
            matches = names.get(name.casefold(), ())
            if len(matches) != 1:
                raise ValueError(f"Unknown or ambiguous driven axle: {name}.")
            name = matches[0]
        if name not in remaining:
            raise ValueError(f"Duplicate torque split for axle {name}.")
        remaining.remove(name)
        result.append({
            "axle": name, "share": _fraction(row.get("share"), "Axle share"),
            "lock": _fraction(row.get("lock", 0.), "Axle lock"), **_lock_flag(row, "locked"),
        })
    if remaining:
        raise ValueError("Torque split omits driven axles: " + ", ".join(sorted(remaining)))
    if abs(sum(row["share"] for row in result) - 1.) > 1.e-9:
        raise ValueError("Axle torque shares must sum to one.")
    return {"center_lock": _fraction(settings.get("center_lock", 0.), "Center lock"),
            "axles": result, **_lock_flag(settings, "center_locked")}


def normalize_drivetrain(settings: Mapping) -> dict:
    """Validate the complete transmission and tire data before simulation."""
    data = asdict(DrivetrainSettings())
    _settings_object(settings, data, "Drivetrain")
    data.update(settings)
    for key in DRIVETRAIN_FIELDS:
        data[key] = _number(data[key], key)
    if not 0. < data["idle_rpm"] < data["downshift_rpm"] < data["upshift_rpm"] <= data["redline_rpm"]:
        raise ValueError("Use positive engine RPM in order from idle through downshift, upshift and redline.")
    for key in ("final_drive", "reverse_ratio", "wheel_inertia", "longitudinal_stiffness", "cornering_stiffness"):
        if data[key] <= 0.:
            raise ValueError(f"Drivetrain {key} must be positive.")
    for key in ("shift_time", "friction", "camber_stiffness"):
        if data[key] < 0.:
            raise ValueError(f"Drivetrain {key} cannot be negative.")
    if not 0. < data["efficiency"] <= 1.:
        raise ValueError("Transmission efficiency must be greater than zero and at most one.")
    if not 0. <= data["differential_lock"] <= 1.:
        raise ValueError("Differential lock must be between zero and one.")
    gears = data["forward_gears"]
    if not isinstance(gears, (tuple, list)) or not gears:
        raise ValueError("Drivetrain requires at least one forward gear.")
    ratios = [_number(r, "forward gear") for r in gears]
    if ratios[-1] <= 0. or any(a <= b for a, b in zip(ratios, ratios[1:])):
        raise ValueError("Forward gear ratios must be positive and strictly descending.")
    curve = data["torque_curve"]
    if not isinstance(curve, (tuple, list)) or len(curve) < 2:
        raise ValueError("Supply at least two torque curve points.")
    points = []
    for point in curve:
        if not isinstance(point, (tuple, list)) or len(point) != 2:
            raise ValueError("Each torque curve point requires RPM and torque in Nm.")
        rpm, torque = _number(point[0], "torque curve RPM"), _number(point[1], "engine torque")
        if rpm < 0. or torque < 0. or (points and rpm <= points[-1][0]):
            raise ValueError("Torque curve needs increasing RPM and non-negative torque.")
        points.append([rpm, torque])
    data.update(forward_gears=ratios, torque_curve=points)
    return data


def engine_torque(d: DrivetrainSettings, rpm: float) -> float:
    """Piecewise linear interpolation with constant endpoints, before fuel cut."""
    low_rpm, low_torque = d.torque_curve[0]
    if rpm <= low_rpm:
        return low_torque
    for high_rpm, high_torque in d.torque_curve[1:]:
        if rpm <= high_rpm:
            fraction = (rpm - low_rpm) / (high_rpm - low_rpm)
            return low_torque + (high_torque - low_torque) * fraction
        low_rpm, low_torque = high_rpm, high_torque
    return low_torque


def shift(d: DrivetrainSettings, state: DrivetrainState, mean_driven_omega: float,
          throttle: float, dt: float, road_omega: float | None = None, resistance_watts: float = 0.) -> None:
    """Use rolling road speed for shift decisions and shaft speed for torque.

    The two speeds differ under wheelspin or braking. A shift based on a spinning
    tire alone can drop the next gear below its downshift point immediately.
    """
    if state.gear != -1 and not 1 <= state.gear <= len(d.forward_gears):
        raise ValueError("Gear index outside available transmission ratios.")
    state.mean_omega = mean_driven_omega
    state.shift_remaining = max(0., state.shift_remaining - dt)

    def ratio(gear):
        return d.final_drive * (-d.reverse_ratio if gear == -1 else d.forward_gears[gear - 1])

    def shaft_rpm(gear):
        return mean_driven_omega * ratio(gear) * (30. / math.pi)

    if (throttle < 0. and state.gear > 0) or (throttle > 0. and state.gear < 0):
        state.gear = -1 if throttle < 0. else 1
        state.shift_remaining = d.shift_time if abs(mean_driven_omega) > .1 else 0.
    elif state.gear > 0 and state.shift_remaining == 0.:
        rolling = mean_driven_omega if road_omega is None else road_omega
        rpm = rolling * ratio(state.gear) * (30. / math.pi)
        if state.gear < len(d.forward_gears) and rpm >= d.upshift_rpm:
            # At light throttle the next gear may lack power to overcome tire scrub.
            next_ratio = ratio(state.gear + 1)
            projected = min(d.redline_rpm, max(d.idle_rpm, rolling * next_ratio * (30. / math.pi)))
            available = engine_torque(d, projected) * min(1., throttle) * d.efficiency * next_ratio * max(0., rolling)
            if throttle == 0. or available >= resistance_watts:
                state.gear += 1
                state.shift_remaining = d.shift_time
        elif (state.gear > 1 and rpm <= d.downshift_rpm
              and rolling * ratio(state.gear - 1) * (30. / math.pi) < .90 * d.upshift_rpm):
            state.gear -= 1
            state.shift_remaining = d.shift_time
    coupled = shaft_rpm(state.gear)
    state.rpm = min(d.redline_rpm, max(d.idle_rpm, coupled))
    state.output_torque = 0.
    if state.shift_remaining == 0. and coupled < d.redline_rpm:
        state.output_torque = min(1., abs(throttle)) * engine_torque(d, state.rpm) * ratio(state.gear) * d.efficiency
    state.raw_output_torque = state.output_torque


def _coupling_gain(lock: float, dt: float) -> float:
    return -math.expm1(-20. * lock * dt) / dt if lock > 0. and dt > 0. else 0.


def axle_torque(d: DrivetrainSettings, state: DrivetrainState, omega: float, driven_count: int,
                axle_mean: float, axle_count: int, driven_mean: float, share: float, axle_lock: float,
                center_lock: float, dt: float) -> float:
    """Apply axle shares and dissipative center and cross-axle coupling.

    The shaft uses the share-weighted speed. Center coupling instead uses
    the mean of all individual driven wheel rates so opposing biases cancel.
    Both means must be calculated before any tire is advanced.
    """
    if not 0 < axle_count <= driven_count:
        return 0.
    center = _coupling_gain(center_lock, dt) * (driven_mean - axle_mean)
    axle = _coupling_gain(axle_lock, dt) * (axle_mean - omega)
    return state.output_torque * share / axle_count + d.wheel_inertia * (center + axle)


def abs_pressure(settings: AbsSettings, previous_pressure: float, pedal: float, omega: float,
                 radius: float, longitudinal_speed: float, normal_load: float, dt: float) -> float:
    """Fraction of the requested service brake pressure for this wheel.

    Release, hold and rebuild pressure using signed braking slip. The same
    calculation works in reverse. Reset at rest, off the pedal or off the road.
    """
    speed = abs(longitudinal_speed)
    if pedal <= 0. or normal_load <= 0. or speed < settings.min_speed or speed == 0.:
        return 1.
    slip = 1. - omega * radius / longitudinal_speed
    pressure = previous_pressure
    if slip >= settings.slip_limit:
        pressure -= settings.release_rate * dt
    elif slip <= settings.slip_restore:
        pressure += settings.apply_rate * dt
    return min(1., max(0., pressure))


def lock_torque(d: DrivetrainSettings, omega: float, axle_mean: float, driven_mean: float,
                locked: bool, center_locked: bool, dt: float) -> float:
    """Torque in Nm projecting post-contact rates onto rigid constraints.

    Use all post-contact wheel rates before applying any correction. Each
    driven wheel has the same inertia. A locked center alone enforces equal
    axle means while preserving speed differences within each open axle.
    """
    if not (locked or center_locked) or dt <= 0.:
        return 0.
    if locked:
        delta = (driven_mean if center_locked else axle_mean) - omega
    else:
        delta = driven_mean - axle_mean
    return d.wheel_inertia * delta / dt


def traction_slip(settings: TractionControlSettings, drive_torque: float, omega: float,
                  radius: float, longitudinal_speed: float, normal_load: float) -> float:
    """Measure acceleration slip in the requested direction, including launch."""
    if normal_load <= 0. or drive_torque == 0.:
        return 0.
    delta = omega * radius - longitudinal_speed
    return max(0., -delta if drive_torque < 0. else delta) / max(settings.min_speed, abs(longitudinal_speed))


def traction_multiplier(settings: TractionControlSettings, previous_multiplier: float,
                        drive_torque: float, worst_slip: float, dt: float) -> float:
    """Update one torque fraction per vehicle from the worst driven contact.

    Recover progressively during shifts or limiter cuts. An abrupt reset
    could otherwise restore all torque in a single wheelspin episode.
    """
    fraction = previous_multiplier
    if drive_torque == 0. or worst_slip <= settings.slip_restore:
        fraction += settings.apply_rate * dt
    elif worst_slip >= settings.slip_limit:
        fraction -= settings.release_rate * dt
    return min(1., max(0., fraction))


def wheel_torque(d: DrivetrainSettings, state: DrivetrainState, wheel_omega: float,
                 driven_count: int, dt: float = 1. / 60.) -> float:
    """One open differential across driven wheels with optional viscous coupling."""
    if not driven_count:
        return 0.
    # Integrate viscous coupling exactly. Slow frames cannot reverse the wheel speed difference.
    gain = _coupling_gain(d.differential_lock, dt)
    bias = gain * d.wheel_inertia * (state.mean_omega - wheel_omega)
    return state.output_torque / driven_count + bias


def evaluate(d: DrivetrainSettings, omega: float, drive_torque: float, brake_limit_nm: float,
             radius: float, normal_load: float, longitudinal_speed: float, lateral_speed: float,
             mass_share: float, dt: float, camber: float = 0., *, ground_grip: float = 1.) -> TireState:
    """Resolve a wheel's finite inertia, combined grip and brake lock.

    Signed slip is sampled before integration. Camber is positive with the top
    leaning toward tire right. The lateral slip angle follows contact velocity.
    """
    normal_load = max(0., normal_load)
    speed = max(1., abs(longitudinal_speed))
    capacity = d.friction * normal_load * ground_grip
    slip_ratio = (omega * radius - longitudinal_speed) / speed if normal_load else 0.
    slip_angle = math.atan2(lateral_speed, speed) if normal_load else 0.
    angular_step = dt / d.wheel_inertia
    body_step = dt / mass_share
    unbraked_omega = omega + drive_torque * angular_step
    kx = d.longitudinal_stiffness * normal_load / speed
    ky = d.cornering_stiffness * normal_load / speed
    # A stationary, steered tire cannot generate sustained camber thrust.
    rolling = abs(longitudinal_speed) / speed
    side_demand = normal_load * (rolling * d.camber_stiffness * math.sin(camber)
                                 - d.cornering_stiffness * slip_angle)

    def contact(fraction):
        # Brake hold and angular acceleration must use the same combined grip.
        stiffness = fraction * kx / (1. + fraction * kx * body_step)
        hold = -unbraked_omega / angular_step - radius * stiffness * longitudinal_speed
        brake = min(brake_limit_nm, max(-brake_limit_nm, hold))
        rate = (brake - hold) * angular_step / (1. + stiffness * radius * radius * angular_step)
        x = stiffness * (radius * rate - longitudinal_speed)
        y = fraction * side_demand / (1. + fraction * ky * body_step)
        return rate, brake, x, y

    next_omega, brake_torque, fx, fy = contact(1. if capacity else 0.)
    if fx * fx + fy * fy > capacity * capacity:
        low, high = 0., 1.
        for _ in range(36):
            mid = (low + high) * .5
            _, _, fx, fy = contact(mid)
            if fx * fx + fy * fy <= capacity * capacity:
                low = mid
            else:
                high = mid
        next_omega, brake_torque, fx, fy = contact(low)
    return TireState(next_omega, drive_torque, brake_torque, slip_ratio, slip_angle, fx, fy,
                     longitudinal_speed, lateral_speed, normal_load, camber, omega, next_omega)
