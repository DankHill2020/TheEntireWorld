"""Compare Garden player measurements with the source rig and scene geometry.

The verifier deliberately uses basis vectors, independent of the runtime's
quaternion composition and force integrator. Inputs are one chassis per trace.
"""
from __future__ import annotations

import math
from typing import Iterable, Mapping, Optional

from ..runtime.tc_vehicle_dynamics_service import normalize_vehicle_rig


def _number(value):
    if type(value) not in (float, int) or not math.isfinite(value):
        raise ValueError("Expected a finite measurement")
    return value


def _vector(value):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("Expected three coordinates")
    return tuple(map(_number, value))


def _axes(rotation):
    """World directions of local X, Y and Z for Garden's XYZ Euler convention."""
    x, y, z = map(math.radians, rotation)
    cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    return (
        (cz * cy, sz * cy, -sy),
        (cz * sy * sx - sz * cx, sz * sy * sx + cz * cx, cy * sx),
        (cz * sy * cx + sz * sx, sz * sy * cx - cz * sx, cy * cx),
    )


def _offset(point, direction, distance):
    return tuple(p + distance * d for p, d in zip(point, direction))


def _world_point(position, axes, offset):
    for direction, amount in zip(axes, offset):
        position = _offset(position, direction, amount)
    return position


def _difference_deg(first, second):
    # Equivalent Euler representations, including yaw at 90 degrees, are valid.
    return math.degrees(2 * math.asin(min(1., math.dist(first, second) * .5)))


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _local_point(position, axes, measured):
    offset = tuple(x - p for x, p in zip(_vector(measured), position))
    return tuple(_dot(offset, axis) for axis in axes)


def _unit(vector):
    length = math.hypot(*vector)
    if length < 1e-9:
        raise ValueError("Degenerate linkage direction")
    return tuple(x / length for x in vector)


def _cross(a, b):
    return (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])


def _turn(vector, axis, angle):
    """Rotate a measured basis vector around the line through the ball joints."""
    tangent = _cross(axis, vector)
    cosine, sine = math.cos(angle), math.sin(angle)
    projection = _dot(axis, vector) * (1. - cosine)
    return tuple(cosine*x + sine*y + projection*z for x, y, z in zip(vector, tangent, axis))


def _check_patch(spec, row, load, metrics):
    """Compare the force-time ellipse to the pressure-limited area and rim chord."""
    pressure = _number(row["pressure_kpa"])
    hits, force_hits = row["patch_hits"], row["force_patch_hits"]
    if any(type(n) is not int or not 0 <= n <= 5 for n in (hits, force_hits)):
        raise ValueError("Expected zero to five tire contact samples")
    if abs(pressure - spec["pressure_kpa"]) > 1.e-6 or bool(hits) != row["grounded"]:
        raise ValueError("Tire pressure or contact count disagrees with the rig or ground")
    if load < 0. or abs(_number(row.get("force_load_n", load)) - load) > 1.e-4:
        raise ValueError("Tire patch load disagrees with the force step")
    if not force_hits and (load or abs(spec["radius"] - row["force_radius"]) > 1.e-7):
        raise ValueError("A tire without force contacts cannot transfer a load")
    # Derive the limiting area first. The solver calculates length first.
    stiffness = spec["radial_stiffness"] * (.45 + .55 * pressure / spec["reference_pressure_kpa"])
    stiffness *= force_hits / 5.
    width = length = area = 0.
    if load > 0.:
        radius = spec["radius"]
        depth = min(load / stiffness, radius / 4.)
        half_chord = math.sqrt(depth * (2. * radius - depth))
        width = .85 * spec["tire_width"] * force_hits / 5.
        area = min(load / (1000. * pressure), math.pi * .5 * width * half_chord)
        length = area * 4. / (math.pi * width)
    for key, expected in (("patch_width_m", width), ("patch_length_m", length), ("patch_area_m2", area)):
        measured = _number(row[key])
        if measured < 0. or not math.isclose(measured, expected, abs_tol=1.e-8, rel_tol=1.e-6):
            raise ValueError(f"{spec['wheel_id']} {key} disagrees with pressure and contact load")
    metrics["patch_samples"] += 1
    metrics["partial_patch_samples"] += int(0 < hits < 5)
    metrics["max_patch_area_m2"] = max(metrics["max_patch_area_m2"], area)
    return stiffness


def _contact_error(spec, row, center, axes, contact, loaded, metrics, linkage):
    """Check the suspension ray, allowing a bounded horizontal shift on edges."""
    right, up, forward = axes
    delta = tuple(a - b for a, b in zip(contact, _offset(center, up, -loaded)))
    hits = row.get("patch_hits", 0)
    if not spec.get("pressure_kpa") or hits in (0, 5):
        return math.hypot(*delta)
    # The hit centroid averages a central ray and opposing pairs sampled
    # at a quarter width/length. At most one ray from each pair survives
    # cancellation. Probe load can differ from the final anti-roll load.
    vertical = _dot(delta, up)
    offset = math.hypot(*_offset(delta, up, -vertical))
    width = .85 * spec["tire_width"]
    # Maximum chord at the 25 percent deflection limit. Only the steering
    # linkage can change the probe heading after suspension travel is known.
    length = math.sqrt(1.75) * spec["radius"]
    if not linkage or not spec["steerable"]:
        angle = row["steering_angle"]
        lateral = abs(math.cos(angle) * _dot(delta, right) - math.sin(angle) * _dot(delta, forward))
        if min(lateral, abs(lateral - width / (4. * hits))) > 1.e-4:
            raise ValueError("Contact centroid is inconsistent with the lateral tire probes")
        longitudinal = abs(math.sin(angle) * _dot(delta, right) + math.cos(angle) * _dot(delta, forward))
        if lateral > 1.e-4 and hits in (1, 4):
            length = 0.
        if longitudinal > length / (4. * hits) + 1.e-4:
            raise ValueError("Contact centroid is inconsistent with the longitudinal tire probes")
    bound = max(width, length) if hits in (1, 4) else math.hypot(width, length)
    metrics["max_patch_offset_m"] = max(metrics["max_patch_offset_m"], offset)
    if offset > bound / (4. * hits) + 1.e-4:
        raise ValueError("Contact centroid lies outside the sampled tire patch")
    return abs(vertical)


def _check_tire_loads(rig, specs, rows, metrics):
    """Use the force-step radius for spring loads and the latest deflection for contact."""
    groups = {}
    for wid, spec in specs.items():
        groups.setdefault(spec["axle"].casefold(), []).append(wid)
        row = rows[wid]
        radius = spec["radius"]
        if spec.get("radial_stiffness", 0.) == 0.:
            if _number(row.get("deflection", 0.)) != 0. or _number(row.get("force_radius", radius)) != radius:
                raise ValueError(f"{wid} rigid tire reports deflection")
            continue
        delta = _number(row["deflection"])
        force_radius = _number(row["force_radius"])
        if not (0. <= delta <= radius * .25 + 1.e-9 and .75 * radius - 1.e-9 <= force_radius <= radius + 1.e-9):
            raise ValueError(f"{wid} invalid tire deflection or loaded force radius")
        if not row["grounded"] and delta:
            raise ValueError(f"{wid} unloaded tire reports contact deflection")
        metrics["max_tire_deflection_m"] = max(metrics["max_tire_deflection_m"], delta)
        metrics["loaded_radius_samples"] += 1

    # Anti-roll forces redistribute load without changing its sum. Wheel
    # transforms may be from the following pose refresh, so their compression
    # is not a measurement of the transfer during the preceding force step.
    for members in groups.values():
        balance = 0.
        complete = True
        transfer = 0.
        if len(members) == 2:
            transfer = rig["anti_roll_stiffness"] * sum(specs[k]["suspension_travel"] for k in members)
        for wid in members:
            stiffness = specs[wid].get("radial_stiffness", 0.)
            if not stiffness:
                complete = False
                continue
            row = rows[wid]
            if "drivetrain" in rig:
                load = _number(row["tire"]["normal_load"])
            elif row["grounded"] or specs[wid].get("pressure_kpa"):
                load = _number(row["suspension_force"] if row["grounded"]
                               else row.get("force_load_n", row["suspension_force"]))
            else:
                complete = False
                continue
            if specs[wid].get("pressure_kpa"):
                stiffness = _check_patch(specs[wid], row, load, metrics)
            residual = load - stiffness * (specs[wid]["radius"] - row["force_radius"])
            if abs(residual) > transfer + 1.e-4:
                raise ValueError(f"{wid} load exceeds radial spring and anti-roll limits")
            balance += residual
        if complete:
            metrics["max_radial_balance_error_n"] = max(metrics["max_radial_balance_error_n"], abs(balance))
            if abs(balance) > 1.e-4:
                raise ValueError("Axle load disagrees with measured tire compression")


def _shaft_distribution(settings, split, specs, rows, step):
    """Recover shaft speed, wheel torque fractions and zero-sum lock reaction."""
    inputs = {k: _number(rows[k]["tire"]["input_omega"]) for k, w in specs.items() if w["driven"]}
    average = math.fsum(inputs.values()) / len(inputs)

    def coupling(lock):
        return settings["wheel_inertia"] * (1. - math.exp(-20.*step*lock)) / step

    if split is None:
        gain = coupling(settings["differential_lock"])
        return average, {k: (1. / len(inputs), gain * (average - v)) for k, v in inputs.items()}
    center = coupling(split["center_lock"])
    groups = {}
    for key in inputs:
        groups.setdefault(specs[key]["axle"], []).append(key)
    distribution = {}
    shaft = 0.
    for config in split["axles"]:
        keys = groups[config["axle"]]
        mean = math.fsum(inputs[k] for k in keys) / len(keys)
        shaft += config["share"] * mean
        bias = center * (average - mean)
        gain = coupling(config["lock"])
        for key in keys:
            distribution[key] = (config["share"] / len(keys), bias + gain * (mean - inputs[key]))
    return shaft, distribution


def _check_brake_pressure(config, frame, spec, row, radius, step, metrics):
    """Service ABS modulates each tire independently. Parking pressure bypasses it."""
    pedal = _number(frame["brake"])
    parking = _number(frame["handbrake"])
    pressure = _number(row["abs_pressure"])
    before = _number(row["abs_input_pressure"])
    if not all(0. <= value <= 1. for value in (pedal, parking, pressure, before)):
        raise ValueError("Brake request or ABS pressure is outside [0,1]")
    tire = row["tire"]
    speed = _number(tire["longitudinal_speed"])
    expected = 1.
    if pedal and _number(tire["normal_load"]) > 0. and abs(speed) >= config["min_speed"]:
        slip = 1. - _number(tire["input_omega"]) * radius / speed
        expected = before
        if slip >= config["slip_limit"]:
            expected = max(0., before - config["release_rate"] * step)
        elif slip <= config["slip_restore"]:
            expected = min(1., before + config["apply_rate"] * step)
    if abs(pressure - expected) > 1.e-6:
        raise ValueError("ABS pressure disagrees with tire speed, thresholds or release rate")
    metrics["min_abs_pressure"] = min(metrics["min_abs_pressure"], pressure)
    metrics["abs_modulated_samples"] += int(pressure < 1. - 1.e-6)
    return max(pedal * pressure, parking if spec["axle"].casefold() == "rear" else 0.) * spec["brake_torque"]


def _check_traction(config, box, specs, rows, step, output, metrics, friction):
    """Check the controller from loaded wheel speeds, before any wheel is advanced."""
    if config is None:
        if (abs(_number(box.get("raw_output_torque", output)) - output) > 1.e-5
                or _number(box.get("traction_multiplier", 1.)) != 1.
                or _number(box.get("traction_before", 1.)) != 1.
                or _number(box.get("traction_slip", 0.)) != 0.):
            raise ValueError("Unexpected traction intervention on an unassisted rig")
        return output
    raw, before, multiplier, slip = (_number(box[k]) for k in (
        "raw_output_torque", "traction_before", "traction_multiplier", "traction_slip"))
    if not (0. <= before <= 1. and 0. <= multiplier <= 1. and 0. <= slip):
        raise ValueError("Invalid traction multiplier or slip")
    worst = capacity = 0.
    if raw:
        direction = math.copysign(1., raw)
        for wid, spec in specs.items():
            sample = rows[wid]
            tire = sample["tire"]
            if not spec["driven"] or _number(tire["normal_load"]) <= 0.:
                continue
            speed = _number(tire["longitudinal_speed"])
            radius = _number(sample["force_radius"]) if spec.get("radial_stiffness") else spec["radius"]
            capacity += _number(tire["normal_load"]) * radius * friction * _number(sample.get("ground_grip", 1.))
            excess = _number(tire["input_omega"]) * radius - speed
            worst = max(worst, direction * excess / max(abs(speed), config["min_speed"]))
    if abs(worst - slip) > 1.e-6:
        raise ValueError("Traction slip disagrees with the worst driven contact")
    rate = 0.
    if worst <= config["slip_restore"]:
        rate = config["apply_rate"]
    elif worst >= config["slip_limit"]:
        rate = -config["release_rate"]
    expected = min(1., max(0., before + step * rate))
    if capacity > 0.:
        expected = min(expected, capacity / abs(raw))
    if abs(multiplier - expected) > 1.e-6 or abs(raw * multiplier - output) > 1.e-5:
        raise ValueError("Traction control disagrees with throttle reduction or recovery")
    metrics["traction_samples"] += 1
    metrics["traction_cut_samples"] += int(raw != 0. and multiplier < 1. - 1.e-6)
    metrics["min_traction_multiplier"] = min(metrics["min_traction_multiplier"], multiplier)
    return raw


def _check_locks(split, specs, rows, metrics):
    """Check kinematic constraints independently of the runtime impulse projection.

    With equal inertias, any center reaction must preserve the driven mean.
    Open axles retain relative motion, locked axles require equal final speeds.
    """
    center = split and split.get("center_locked")
    locked = {a["axle"] for a in split["axles"] if a.get("locked")} if split else set()
    if not center and not locked:
        return set()
    constrained = set()
    groups = {}
    free = {}
    final = {}
    for wid, spec in specs.items():
        if spec["driven"]:
            tire = rows[wid]["tire"]
            groups.setdefault(spec["axle"], []).append(wid)
            free[wid] = _number(tire["free_omega"])
            final[wid] = _number(tire["omega"])
    mean = math.fsum(free.values()) / len(free)
    for axle, members in groups.items():
        entering = math.fsum(free[k] for k in members) / len(members)
        leaving = math.fsum(final[k] for k in members) / len(members)
        if abs(leaving - (mean if center else entering)) > 1.e-6:
            raise ValueError(f"{axle} differential violates shaft speed or momentum conservation")
        for k in members:
            relative = 0. if axle in locked else free[k] - entering
            if abs(final[k] - leaving - relative) > 1.e-6:
                raise ValueError(f"{k} differential violates the axle lock setting")
            if center or axle in locked:
                constrained.add(k)
    metrics["locked_wheel_samples"] += len(constrained)
    return constrained


def _check_drivetrain(settings, frame, specs, rows, metrics, *, split=None, abs_settings=None,
                      traction_control=None):
    """Check shaft RPM, wheel impulse balance and grip using the force-step samples."""
    box = frame["gearbox"]
    gear, rpm, remaining = (_number(box[k]) for k in ("gear", "rpm", "shift_remaining"))
    ratios = settings["forward_gears"]
    if type(gear) is not int or (gear != -1 and not 1 <= gear <= len(ratios)):
        raise ValueError("Invalid transmission gear")
    step = _number(frame["step_seconds"])
    if step <= 0. or not 0. <= remaining <= settings["shift_time"]:
        raise ValueError("Invalid force step or shift time")
    mean, distribution = _shaft_distribution(settings, split, specs, rows, step)
    ratio = settings["final_drive"] * (-settings["reverse_ratio"] if gear == -1 else ratios[gear-1])
    coupled = mean * ratio * 30. / math.pi
    expected_rpm = min(settings["redline_rpm"], max(settings["idle_rpm"], coupled))
    output = _number(box["output_torque"])
    if abs(mean - _number(box["mean_omega"])) > 1.e-6 or abs(expected_rpm - rpm) > 1.e-4:
        raise ValueError("Engine RPM does not match wheel speeds and gear ratio")
    raw = _check_traction(traction_control, box, specs, rows, step, output, metrics, settings["friction"])
    if (remaining or coupled >= settings["redline_rpm"]) and raw:
        raise ValueError("Engine torque during a shift or at the rev limiter")
    if raw and traction_control is not None:
        curve = settings["torque_curve"]
        available = curve[0][1]
        for (x0, y0), (x1, y1) in zip(curve, curve[1:]):
            if rpm <= x0:
                break
            available = y0 + (y1 - y0) * min(1., (rpm - x0) / (x1 - x0))
        demand = raw / (ratio * settings["efficiency"])
        if not 0. <= demand <= available + 1.e-5:
            raise ValueError("Raw drive torque exceeds the engine curve or has the wrong sign")
        if "throttle" in frame:
            throttle = _number(frame["throttle"])
            if abs(throttle) > 1. or abs(demand - available * abs(throttle)) > 1.e-5:
                raise ValueError("Raw drive torque disagrees with applied throttle")
    constrained = _check_locks(split, specs, rows, metrics)
    metrics["peak_rpm"] = max(metrics["peak_rpm"], rpm)
    if gear not in metrics["gears"]:
        metrics["gears"].append(gear)
    torque_sum = 0.
    for wid, spec in specs.items():
        sample = rows[wid]
        t = sample["tire"]
        load, fx, fy, vx, vy, before, after, drive, brake = (_number(t[k]) for k in (
            "normal_load", "longitudinal_force", "lateral_force", "longitudinal_speed",
            "lateral_speed", "input_omega", "omega", "drive_torque", "brake_torque"))
        radius = sample["force_radius"] if spec.get("radial_stiffness") else spec["radius"]
        slip = (before * radius - vx) / max(1., abs(vx)) if load else 0.
        angle = math.atan2(vy, max(1., abs(vx))) if load else 0.
        if (abs(_number(t["slip_ratio"]) - slip) > 1.e-6 or abs(_number(t["slip_angle"]) - angle) > 1.e-6
                or abs(_number(t["camber"])) > math.pi / 2.):
            raise ValueError(f"{wid} tire angles or slip disagree with contact velocity")
        budget = load * settings["friction"] * _number(sample.get("ground_grip", 1.))
        if load < 0. or math.hypot(fx, fy) > budget + 1.e-5:
            raise ValueError(f"{wid} tire force exceeds available grip")
        if sample["grounded"] and abs(_number(sample["suspension_force"]) - load) > 1.e-4:
            raise ValueError(f"{wid} normal load differs from suspension support")
        fraction, bias = distribution.get(wid, (0., 0.))
        expected_drive = output * fraction + bias
        free = _number(t.get("free_omega", after))
        lock = _number(t["lock_torque"] if wid in constrained else t.get("lock_torque", 0.))
        limit = spec["brake_torque"]
        if abs_settings is not None:
            limit = _check_brake_pressure(abs_settings, frame, spec, sample, radius, step, metrics)
            if abs(free) > 1.e-6 and abs(abs(brake) - limit) > 1.e-5:
                raise ValueError(f"{wid} brake torque disagrees with applied ABS or parking pressure")
        if abs(drive - expected_drive) > 1.e-5 or abs(brake) > limit + 1.e-6 or brake * free > 1.e-5:
            raise ValueError(f"{wid} received invalid drive or brake torque")
        error = abs(settings["wheel_inertia"] * (free - before) / step - (drive + brake - fx * radius))
        constraint_error = abs(settings["wheel_inertia"] * (after - free) / step - lock)
        if constraint_error > 1.e-4 or (lock and wid not in constrained):
            raise ValueError(f"{wid} differential impulse disagrees with measured speeds")
        if constrained:
            metrics["max_lock_error_nm"] = max(metrics["max_lock_error_nm"], constraint_error)
        if error > 1.e-4 or abs(after - _number(sample["angular_velocity"])) > 1.e-6:
            raise ValueError(f"{wid} wheel speed does not balance applied torque")
        if sample["grounded"] and (abs(_number(sample["drive_force"]) * radius - drive) > 1.e-5
                                   or abs(_number(sample["brake_force"]) * radius - brake) > 1.e-5):
            raise ValueError(f"{wid} pedal forces do not correspond to the shaft and brake torques")
        torque_sum += drive
        metrics["tire_samples"] += 1
        metrics["max_torque_error_nm"] = max(metrics["max_torque_error_nm"], error)
        metrics["max_slip_ratio"] = max(metrics["max_slip_ratio"], abs(slip))
        metrics["max_slip_angle_deg"] = max(metrics["max_slip_angle_deg"], abs(math.degrees(angle)))
        if budget:
            metrics["max_grip_fraction"] = max(metrics["max_grip_fraction"], math.hypot(fx, fy) / budget)
    if abs(torque_sum - output) > 1.e-5:
        raise ValueError("Wheel torques do not sum to gearbox output")


def _check_link_mesh(role, mesh, position, axes, start, end, spin, metrics):
    """Recover both pins from the rendered unit bar, then undo any shaft roll."""
    midpoint = _local_point(position, axes, mesh["mesh_position"])
    scale = _vector(mesh["mesh_scale"])
    if min(scale) <= 0.:
        raise ValueError(f"{role} mesh has a collapsed or inverted scale")
    rotation = _axes(_vector(mesh["mesh_rotation"]))
    x, y, z = (tuple(_dot(axis, d) for d in axes) for axis in rotation)
    error = max(math.dist(start, _offset(midpoint, x, -.5 * scale[0])),
                math.dist(end, _offset(midpoint, x, .5 * scale[0])))
    metrics["max_link_endpoint_error_m"] = max(metrics["max_link_endpoint_error_m"], error)
    if error > 1e-4:
        raise ValueError(f"{role} mesh misses a pivot by {error:.6g} m")

    # +Y of an unrolled link is chassis up projected into the link plane.
    forward = _unit(tuple(b - a for a, b in zip(start, end)))
    upright = _unit(_offset((0., 1., 0.), forward, -forward[1]))
    unrolled = tuple(math.cos(spin) * a - math.sin(spin) * b for a, b in zip(y, z))
    angle = max(_difference_deg(forward, x), _difference_deg(upright, unrolled))
    metrics["max_link_rotation_error_deg"] = max(metrics["max_link_rotation_error_deg"], angle)
    if angle > .01:
        raise ValueError(f"{role} mesh orientation or spin is incorrect")
    counts = metrics["link_counts_by_role"]
    counts[role] = counts.get(role, 0) + 1
    metrics["link_samples"] += 1
    return scale[1:]


def _check_linkage(layout, spec, row, position, axes, steering, metrics, claimed, identities, require_meshes):
    """Check constraints on measured points without solving the IK again."""
    wid = spec["wheel_id"]
    x, y, z = spec["mount_position"]
    rest_y = y - spec["suspension_rest_length"]
    side = math.copysign(1., x)
    arm = layout["arm_length"]
    height = .5 * layout["upright_height"]
    steer = _number(row["steering_angle"])
    hub = _local_point(position, axes, row["center_world"])
    shift = hub[0] - x
    metrics["max_lateral_shift_m"] = max(metrics["max_lateral_shift_m"], abs(shift))
    # Subtract the two pivot centres from the measured hub. Squaring each
    # arm constraint gives a linear equation in upright sine and cosine,
    # independent of the forward solver's iterative travel calculation.
    upper = layout["upper_arm_length"]
    a, b = upper + side * shift, hub[1] - rest_y - height
    c, d = arm + side * shift, hub[1] - rest_y + height
    det = a*d - b*c
    if a <= 0 or c <= 0 or abs(det) < 1.e-10:
        raise ValueError("Control arms folded through their inboard pivots")
    u = (upper**2 - a*a - b*b - height**2) / (2.*height)
    v = (c*c + d*d + height**2 - arm**2) / (2.*height)
    sine, cosine = (d*u - b*v) / det, (a*v - c*u) / det
    if cosine <= 0 or abs(math.hypot(sine, cosine) - 1.) * height > 1.e-5:
        raise ValueError("Control arms cannot close at the measured hub")
    lean = math.tan(math.radians(layout["caster"]))
    spans = {}
    for role, dy, reach in (("upper_arm", height, upper), ("lower_arm", -height, arm)):
        pin_z = z - dy * lean
        spans[role] = ((x - side * reach, rest_y + dy, pin_z),
                       (hub[0] + side * dy * sine, hub[1] + dy * cosine, pin_z))
    kingpin = _unit((side * sine, cosine, -lean))
    roll = -side * math.atan2(sine, cosine)
    support = _axes((0., 0., math.degrees(roll)))
    wheel = _axes((0., 0., math.degrees(roll) - side * layout["static_camber"]))
    unspun = tuple(_turn(axis, kingpin, steer) for axis in wheel)
    camber = -side * math.asin(max(-1., min(1., unspun[0][1])))
    if "camber" in row or layout["type"] == "double_wishbone":
        if abs(_number(row["camber"]) - camber) > 1.e-5:
            raise ValueError("Camber disagrees with the measured suspension and steering axis")
    metrics["max_camber_deg"] = max(metrics["max_camber_deg"], abs(math.degrees(camber)))

    rack = _number(row["rack_offset"])
    target = -steering * layout["rack_travel"] if spec["steerable"] else 0.
    if abs(rack - target) > 1e-6:
        raise ValueError("Rack offset disagrees with steering input")
    metrics["max_rack_offset_m"] = max(metrics["max_rack_offset_m"], abs(rack))
    if spec["steerable"]:
        inset, lever = layout["steering_inset"], layout["steering_arm"]
        start = (x - side * (arm + inset) + rack, rest_y, z - lever)
        direction = _world_point((0., 0., 0.), support, (-side * inset, 0., -lever))
        offset = _turn(direction, kingpin, steer)
        pivot = _offset(hub, offset, 1.)
        turn = _dot(_cross(kingpin, offset), tuple(b-a for a, b in zip(start, pivot)))
        if side * turn >= 0.:
            raise ValueError("Steering linkage is crossed or singular")
        spans["tie_rod"] = (start, pivot)
    for role, (start, end) in spans.items():
        error = abs(math.dist(start, end) - (upper if role == "upper_arm" else arm))
        metrics["max_link_length_error_m"] = max(metrics["max_link_length_error_m"], error)
        if error > 1e-5:
            raise ValueError(f"{role} cannot close at its fixed length")

    if spec["driven"]:
        length = layout["shaft_length"]
        start = (x - side * length, rest_y, z)
        plunge = abs(math.dist(start, hub) - length)
        metrics["max_cv_plunge_m"] = max(metrics["max_cv_plunge_m"], plunge)
        if plunge > layout["max_plunge"] + 1e-6:
            raise ValueError("Halfshaft exceeds available CV plunge")
        shaft = _unit(tuple(b - a for a, b in zip(start, hub)))
        for key, direction in (("inboard", (side, 0., 0.)),
                               ("outboard", tuple(side * n for n in unspun[0]))):
            angle = _difference_deg(shaft, direction)
            field = f"max_{key}_angle"
            metrics[field + "_deg"] = max(metrics[field + "_deg"], angle)
            if angle > layout[field] + 1e-5:
                raise ValueError(f"Halfshaft exceeds {key} CV angle")
        spans["halfshaft"] = (start, hub)

    links = row["links"]
    if not isinstance(links, Mapping) or links.keys() - spans.keys():
        raise ValueError("Unexpected mechanical link roles")
    assigned = layout["bindings"].get(wid, {})
    for role, (start, end) in spans.items():
        mesh = links.get(role)
        binding = mesh.get("mesh_binding") if mesh is not None else ""
        if not isinstance(binding, str) or binding in claimed or (role in links and not binding.strip()):
            raise ValueError(f"Invalid or reused {role} mesh")
        if binding != identities.setdefault((wid, role), assigned.get(role) or binding):
            raise ValueError(f"Missing or changed {role} mesh identity")
        if not binding:
            if require_meshes:
                raise ValueError(f"Missing {role} mesh")
            continue
        claimed.add(binding)
        spin = side * _number(row["spin_angle"]) if role == "halfshaft" else 0.
        width = _check_link_mesh(role, mesh, position, axes, start, end, spin, metrics)
        if width != identities.setdefault((wid, role, "width"), width):
            raise ValueError(f"{role} mesh cross section changed during motion")
    return shift, unspun


def measure_turning_circle(frames: Iterable[Mapping], outer_wheel_id: str, tire_width: float) -> dict:
    """Estimate curb diameter from the outside tire during a steady turn on level ground.

    Use a continuous arc after steering and speed settle. Report the spread so a
    changing radius cannot masquerade as precision. Units are metres.
    """
    from statistics import median

    if _number(tire_width) <= 0.:
        raise ValueError("Supply the width of the outside tire in metres.")
    points = []
    last = None
    for frame in frames:
        tick = _number(frame["frame"])
        if last is not None and tick != last + 1:
            raise ValueError("Use consecutive frames of a single turn.")
        last = tick
        tires = [row for row in frame["wheels"] if row["wheel_id"] == outer_wheel_id]
        if len(tires) != 1 or not tires[0]["grounded"]:
            raise ValueError("Expected one continuous outside wheel contact.")
        x, y, z = _vector(tires[0]["contact_point"])
        if not points:
            plane = y
        if abs(y - plane) > .001:
            raise ValueError("Measure the turn on a flat surface.")
        points.append((x, z))

    stride = len(points) // 3
    if not stride:
        raise ValueError("A turn needs at least three wheel contact samples.")
    diameters = []
    direction = None
    for a, b, c in zip(points, points[stride:], points[2*stride:]):
        twice_area = (b[0]-a[0])*(c[1]-a[1]) - (c[0]-a[0])*(b[1]-a[1])
        ab, bc = math.dist(a, b), math.dist(b, c)
        if abs(twice_area) <= max(1.e-10, .01 * ab * bc):
            raise ValueError("Insufficient curvature. Use a longer steady arc.")
        if direction is not None and direction * twice_area <= 0:
            raise ValueError("Direction changed during the measurement.")
        direction = twice_area
        diameters.append(ab * bc * math.dist(a, c) / abs(twice_area) + tire_width)
    return {"diameter_m": median(diameters), "minimum_m": min(diameters),
            "maximum_m": max(diameters), "samples": len(points)}


def review_vehicle_motion(
    definition: Mapping,
    frames: Iterable[Mapping],
    *,
    ground_height: Optional[float] = None,
    require_motion: bool = False,
    require_steering: bool = False,
    require_meshes: bool = False,
    ground_responses: Optional[Mapping] = None,
) -> dict:
    """Verify native wheel samples against the resolved definition.

    Supply ground_height only for an unobstructed horizontal test surface under
    the whole route. Mounted mesh origins are axle centers. Mesh geometry and
    its source radius cannot be inferred from transform telemetry alone.
    For a mechanical rig, require_meshes also requires a measured link for
    every lower arm, upper arm, steerable tie rod and driven halfshaft.
    """
    metrics = dict(frame_count=0, wheel_count=0, grounded_samples=0, mesh_samples=0,
                   max_mount_error_m=0., max_position_error_m=0., max_contact_gap_m=0.,
                   max_rotation_error_deg=0., travel_m=0., rolling_wheels=[], steering_wheels=[])
    issues = []
    rolling, steering = set(), set()
    previous = {}
    bindings = {}
    last_frame, position = -1, None
    location = "Vehicle definition"
    try:
        from ..runtime.ground_response import normalize_ground_response
        surfaces = {name: normalize_ground_response(value)
                    for name, value in (ground_responses or {}).items()}
        grips = {name: surface["grip"] for name, surface in surfaces.items()}
        needs_surface = any(surface["kind"] != "dry" for surface in surfaces.values())
        rig = normalize_vehicle_rig(definition)
        chassis = rig["chassis_binding"]
        layout = rig.get("linkage")
        if layout is not None:
            metrics.update(link_samples=0, link_counts_by_role={}, max_link_endpoint_error_m=0.,
                           max_link_rotation_error_deg=0., max_link_length_error_m=0.,
                           max_cv_plunge_m=0., max_inboard_angle_deg=0., max_outboard_angle_deg=0.,
                           max_lateral_shift_m=0., max_rack_offset_m=0., max_camber_deg=0.)
        drivetrain = rig.get("drivetrain")
        if drivetrain:
            metrics.update(tire_samples=0, max_torque_error_nm=0., max_slip_ratio=0.,
                           max_slip_angle_deg=0., max_grip_fraction=0., peak_rpm=0., gears=[])
        wheels = {wheel["wheel_id"]: wheel for wheel in rig["wheels"]}
        radial = any(w.get("radial_stiffness", 0.) for w in wheels.values())
        if radial:
            metrics.update(loaded_radius_samples=0, max_tire_deflection_m=0., max_radial_balance_error_n=0.)
        if any(w.get("pressure_kpa") for w in wheels.values()):
            metrics.update(patch_samples=0, partial_patch_samples=0, max_patch_area_m2=0., max_patch_offset_m=0.)
        if "abs" in rig:
            metrics.update(min_abs_pressure=1., abs_modulated_samples=0)
        if "traction_control" in rig:
            metrics.update(traction_samples=0, traction_cut_samples=0, min_traction_multiplier=1.)
        split = rig.get("torque_split")
        if split and (split.get("center_locked") or any(a.get("locked") for a in split["axles"])):
            metrics.update(locked_wheel_samples=0, max_lock_error_nm=0.)
        metrics["wheel_count"] = len(wheels)
        drive_limit = rig["engine_force"] / max(1, sum(w["driven"] for w in wheels.values()))
        fixed = [w["mount_position"][2] for w in wheels.values() if not w["steerable"]]
        reference_z = sum(fixed) / len(fixed) if fixed else None
        if ground_height is not None:
            ground_height = _number(ground_height)
        location = "Vehicle capture"
        for frame in frames:
            tick = frame["frame"]
            location = f"Frame {tick}"
            if type(tick) is not int or tick <= last_frame:
                raise ValueError("Frame numbers must be nonnegative and strictly increasing")
            last_frame = tick
            if not isinstance(frame["chassis"], str) or not frame["chassis"].strip():
                raise ValueError("Missing chassis identity")
            chassis = chassis or frame["chassis"]
            if frame["chassis"] != chassis:
                raise ValueError("Unexpected chassis")
            rows = frame["wheels"]
            lookup = {row["wheel_id"]: row for row in rows}
            if len(rows) != len(lookup) or lookup.keys() != wheels.keys():
                raise ValueError("Wheel identifiers are missing, duplicated or unexpected")
            for wid, sample in lookup.items():
                if needs_surface and ("force_surface" not in sample or "ground_grip" not in sample):
                    raise ValueError(f"{wid} lacks surface evidence")
                receiver = sample.get("force_surface", "")
                factor = _number(sample.get("ground_grip", 1.))
                if not isinstance(receiver, str) or abs(factor - grips.get(receiver, 1.)) > 1.e-6:
                    raise ValueError(f"{wid} ground grip disagrees with the level")
                if needs_surface and not receiver:
                    load = sample.get("force_load_n", sample.get("tire", {}).get("normal_load", 0.))
                    if _number(load) > 0.:
                        raise ValueError(f"{wid} lacks a load-bearing surface")
                if grips and receiver:
                    if receiver not in grips:
                        raise ValueError(f"{wid} reports an unknown ground collider")
                    counts = metrics.setdefault("surface_samples", {})
                    counts[receiver] = counts.get(receiver, 0) + 1
            if radial:
                _check_tire_loads(rig, wheels, lookup, metrics)
            if drivetrain:
                _check_drivetrain(drivetrain, frame, wheels, lookup, metrics,
                                  split=split, abs_settings=rig.get("abs"),
                                  traction_control=rig.get("traction_control"))
            before, position = position, _vector(frame["position"])
            axes = _axes(_vector(frame["rotation"]))
            up = axes[1]
            reset = all(_number(row["spin_angle"]) == 0 for row in rows)
            if before is not None and not reset:
                metrics["travel_m"] += math.dist(before, position)
            claimed = {chassis}
            rack_angle = None
            if layout is not None:
                command = _number(frame["steering"])
                if abs(command) > 1.:
                    raise ValueError("Rack command outside the signed control range")
            for wid, spec in wheels.items():
                location = f"Frame {tick}, wheel {wid}"
                row = lookup[wid]
                radius = spec["radius"]
                if not spec.get("pressure_kpa") and any(_number(row.get(key, 0.)) for key in (
                        "pressure_kpa", "patch_hits", "force_patch_hits", "patch_width_m", "patch_length_m", "patch_area_m2")):
                    raise ValueError("Unexpected pressure contact measurements")
                if abs(_number(row["radius"]) - radius) > 1e-6:
                    raise ValueError("Unexpected wheel radius")
                mount = _world_point(position, axes, spec["mount_position"])
                mount_error = math.dist(mount, _vector(row["mount_world"]))
                metrics["max_mount_error_m"] = max(metrics["max_mount_error_m"], mount_error)
                if mount_error > 1e-4:
                    raise ValueError("Mount does not follow the chassis")
                length = _number(row["suspension_length"])
                rest, stroke = spec["suspension_rest_length"], spec["suspension_travel"]
                if not max(0., rest - stroke) - 1e-6 <= length <= rest + stroke + 1e-6:
                    raise ValueError("Suspension length is outside its stroke")
                if abs(_number(row["compression"]) + length - rest) > 1e-6:
                    raise ValueError("Inconsistent suspension compression")
                if layout is not None:
                    shift, unspun = _check_linkage(layout, spec, row, position, axes, command, metrics,
                                           claimed, bindings, require_meshes)
                    mount = _offset(mount, axes[0], shift)
                elif row.get("links"):
                    raise ValueError("Unexpected linkage without an authored layout")
                center = _offset(mount, up, -length)
                error = math.dist(center, _vector(row["center_world"]))
                metrics["max_position_error_m"] = max(metrics["max_position_error_m"], error)
                if error > 1e-4:
                    raise ValueError("Incorrect wheel center")
                grounded, surface = row["grounded"], row["contact_entity"]
                if type(grounded) is not bool or type(surface) is not int or surface < 0 or grounded != bool(surface):
                    raise ValueError("Grounded flag disagrees with support ID")
                contact, normal = _vector(row["contact_point"]), _vector(row["contact_normal"])
                spring, drive, brake = (_number(row[k]) for k in ("suspension_force", "drive_force", "brake_force"))
                steer, spin, speed = (_number(row[k]) for k in ("steering_angle", "spin_angle", "angular_velocity"))
                if ground_height is not None and up[1] > 1e-6:
                    distance = (mount[1] - ground_height) / up[1]
                    if grounded and abs(contact[1] - ground_height) > 1e-4:
                        raise ValueError("Contact misses the reference ground")
                    if not grounded and 0. <= distance < rest + stroke + radius - 1e-5:
                        raise ValueError("Reachable ground was missed")
                if grounded:
                    metrics["grounded_samples"] += 1
                    loaded = radius - row["deflection"] if spec.get("radial_stiffness") else radius
                    gap = _contact_error(spec, row, center, axes, contact, loaded, metrics, layout)
                    metrics["max_contact_gap_m"] = max(metrics["max_contact_gap_m"], gap)
                    if gap > .001:
                        raise ValueError("Tire contact differs from the suspension ray by over 1 mm")
                    if abs(math.hypot(*normal) - 1.) > 1e-4 or sum(a*b for a, b in zip(normal, up)) <= 0:
                        raise ValueError("Invalid support normal")
                    if spring < 0 or (not drivetrain and abs(drive) > (drive_limit if spec["driven"] else 0.) + 1e-5):
                        raise ValueError("Invalid spring or drive force")
                    brake_radius = row["force_radius"] if spec.get("radial_stiffness") else radius
                    free = row["tire"].get("free_omega", speed) if drivetrain else speed
                    if abs(brake) * brake_radius > spec["brake_torque"] + 1e-5 or brake * free > 1e-5:
                        raise ValueError("Invalid brake force")
                elif any(abs(v) > 1e-5 for v in (spring, drive, brake, length - rest - stroke)):
                    raise ValueError("Airborne wheel must be unloaded at full droop")
                if not spec["steerable"] and abs(steer) > 1e-6:
                    raise ValueError("Fixed wheel received steering")
                steer_stop = rig["maximum_steer_angle"] if layout is not None else 89.
                if abs(steer) > math.radians(steer_stop) + 1e-6:
                    raise ValueError("Steering exceeds wheel limit")
                if spec["steerable"] and layout is None:
                    x, _, z = spec["mount_position"]
                    span = abs(z - reference_z) if reference_z is not None else 0.
                    rack = steer
                    if span > 1e-6:
                        rack = math.atan2(span * math.sin(steer), span * math.cos(steer) + x * math.sin(steer))
                    if abs(rack) > math.radians(rig["maximum_steer_angle"]) + 1e-5:
                        raise ValueError("Steering exceeds the authored limit")
                    # Clamped wheels only supply a lower bound on rack angle.
                    if abs(steer) < math.radians(89.) - 1e-6:
                        if rack_angle is not None and abs(rack - rack_angle) > 1e-5:
                            raise ValueError("Steered wheels disagree on turning center")
                        rack_angle = rack
                if abs(steer) > 1e-5:
                    steering.add(wid)
                binding = row.get("mesh_binding", "")
                if not isinstance(binding, str) or (require_meshes and not binding.strip()) or binding in claimed:
                    raise ValueError("Missing or reused wheel mesh")
                if binding != bindings.setdefault(wid, spec["mesh_binding"] or binding):
                    raise ValueError("Wheel mesh changed identity")
                if binding:
                    claimed.add(binding)
                    mesh_error = math.dist(center, _vector(row["mesh_position"]))
                    metrics["max_position_error_m"] = max(metrics["max_position_error_m"], mesh_error)
                    if mesh_error > 1e-4 or any(abs(s) < 1e-9 for s in _vector(row["mesh_scale"])):
                        raise ValueError("Wheel mesh is displaced or collapsed")
                    basis = unspun if layout is not None else _axes((0., math.degrees(steer), 0.))
                    local = tuple(_world_point((0., 0., 0.), basis, d)
                                  for d in _axes((math.degrees(spin), 0., 0.)))
                    actual = _axes(_vector(row["mesh_rotation"]))
                    angle_error = max(_difference_deg(_world_point((0., 0., 0.), axes, d), a)
                                      for d, a in zip(local, actual))
                    metrics["max_rotation_error_deg"] = max(metrics["max_rotation_error_deg"], angle_error)
                    if angle_error > .01:
                        raise ValueError("Wheel mesh does not follow chassis, steering and spin")
                    metrics["mesh_samples"] += 1
                if not reset and grounded and wid in previous:
                    old_center, old_spin = previous[wid]
                    turn = spin - old_spin
                    # With a known static ground plane the observed spin must
                    # agree with travel in the tire's local rolling direction.
                    # Moving platforms have no fixed world-space reference.
                    if ground_height is None:
                        moving = math.dist(center, old_center) > 1e-6
                    else:
                        heading = _world_point((0., 0., 0.), axes, (math.sin(steer), 0., math.cos(steer)))
                        travel = sum((center[i] - old_center[i]) * heading[i] for i in (0, 2))
                        moving = abs(travel) > 1e-6 and travel * turn > 0
                    if moving and abs(turn) > 1e-6 and turn * speed > 0.:
                        rolling.add(wid)
                previous[wid] = (center, spin)
            metrics["frame_count"] += 1
        if not metrics["frame_count"]:
            issues.append("No recorded vehicle frames")
        if require_motion and (metrics["travel_m"] < 1e-4 or len(rolling) != len(wheels)):
            issues.append("Missing chassis travel or grounded wheel rotation")
        requested = {wid for wid, w in wheels.items() if w["steerable"]}
        if require_steering and (not requested or requested != steering):
            issues.append("Missing motion on a steerable wheel")
    except (KeyError, ValueError, TypeError, OverflowError, AttributeError) as exc:
        issues.append(f"{location} {exc}")
    metrics.update(rolling_wheels=sorted(rolling), steering_wheels=sorted(steering))
    return {"verified": not issues, "issues": issues, "metrics": metrics}
