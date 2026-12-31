"""Chassis-local double wishbones, rear-steer rack and plunging CV shafts.

Distances are metres. Static camber and caster are degrees, runtime angles
are radians. Missing upper length preserves parallel, equal wishbones.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from copy import deepcopy

DEFAULT_GEOMETRY = {
    "arm_length": .48, "upright_height": .30, "steering_arm": .16,
    "steering_inset": .03, "shaft_length": .62, "max_plunge": .025,
    "max_inboard_angle": 23., "max_outboard_angle": 47.,
}
LINKAGE_FIELDS = (*DEFAULT_GEOMETRY, "rack_travel", "upper_arm_length", "static_camber", "caster")


def link_roles(wheel: Mapping) -> tuple[str, ...]:
    roles = ["upper_arm", "lower_arm"]
    if wheel["steerable"]:
        roles.append("tie_rod")
    if wheel["driven"]:
        roles.append("halfshaft")
    return tuple(roles)


def _upright(geometry, compression):
    """Outward travel, upright roll and travel derivative on the open four-bar branch."""
    lower = geometry["arm_length"]
    upper = geometry.get("upper_arm_length", lower)
    c = compression
    if upper == lower:
        if abs(c) >= lower:
            raise ValueError("Suspension stroke reaches the arm pivot limit.")
        reach = math.sqrt(lower * lower - c * c)
        return reach - lower, 0., -c / reach
    h = geometry["upright_height"] * .5
    # Both arm pivots are fixed. The projected separation of the pins on
    # the upright is 2h. Solve their horizontal closure at prescribed hub Y.
    phi = 0.
    for _ in range(12):
        sn, cs = math.sin(phi), math.cos(phi)
        dy = h * (cs - 1.)
        yu, yl = c + dy, c - dy
        if abs(yu) >= upper or abs(yl) >= lower:
            break
        xu, xl = math.sqrt(upper*upper - yu*yu), math.sqrt(lower*lower - yl*yl)
        residual = (xu - upper) - (xl - lower) - 2.*h*sn
        du, dl = -yu/xu, -yl/xl
        jacobian = -h * (sn * (du + dl) + 2.*cs)
        if jacobian >= -1.e-9 or cs <= 0.:
            break
        if abs(residual) < 1.e-12:
            tilt_rate = (dl - du) / jacobian
            derivative = .5 * (du + dl + h*sn*tilt_rate*(dl - du))
            return .5 * (xu - upper + xl - lower), phi, derivative
        phi -= residual / jacobian
    raise ValueError("Wishbone cannot close at this travel. Increase arm length or reduce suspension stroke.")


def wheel_offset(arm, side: int, compression: float) -> float:
    """Signed hub shift. A scalar length selects the original parallel-arm case."""
    if isinstance(arm, Mapping):
        return side * _upright(arm, compression)[0]
    return side * (math.sqrt(arm * arm - compression * compression) - arm)


def contact_offset(geometry, travel, rest, side, measured, previous, slope):
    """Intersect a support plane with the hub path before verifying by raycast."""
    lower = geometry["arm_length"]
    if geometry.get("upper_arm_length", lower) == lower:
        k = slope * side
        constant = measured + slope * previous + k * lower
        det = (1. + k*k) * lower*lower - constant*constant
        if det >= 0. and abs(k)*travel < math.sqrt(lower*lower - travel*travel):
            measured = (constant - k*math.sqrt(det)) / (1. + k*k)
        return wheel_offset(lower, side, min(max(measured, -travel), rest, travel))
    c = min(max(measured, -travel), rest, travel)
    for _ in range(6):
        offset, _, rate = _upright(geometry, c)
        derivative = 1. + side*slope*rate
        if derivative <= 1.e-6:
            break
        error = c - measured + slope * (side*offset - previous)
        if abs(error) < 1.e-10:
            break
        c = min(max(c - error/derivative, -travel), rest, travel)
    return side * _upright(geometry, c)[0]


def _roll(v, angle):
    x, y, z = v
    co, sn = math.cos(angle), math.sin(angle)
    return co*x - sn*y, sn*x + co*y, z


def _steer(vector, geometry, angle):
    # Rotate a vector around the aft-leaning kingpin in the upright frame.
    x, y, z = vector
    caster = math.radians(geometry.get("caster", 0.))
    ct, st = math.cos(caster), math.sin(caster)
    co, sn = math.cos(angle), math.sin(angle)
    vertical = ct*y - st*z
    forward = st*y + ct*z
    rotated = co*forward - sn*x
    return co*x + sn*forward, ct*vertical + st*rotated, ct*rotated - st*vertical


def hub_axes(geometry, side, compression, steer):
    """Unspun wheel axes in the chassis frame. Positive camber tips the top outward."""
    _, phi, _ = _upright(geometry, compression)
    camber = -side * math.radians(geometry.get("static_camber", 0.))
    return tuple(_roll(_steer(_roll(v, camber), geometry, steer), -side*phi)
                 for v in ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.)))


def measure_hub_angles(geometry, side, compression, axes, roll_channel):
    """Recover physical steer and spin from an evaluated local basis and its turn count."""
    _, phi, _ = _upright(geometry, compression)
    caster = math.radians(geometry["caster"])
    spindle, radial, _ = axes

    # Project both spindles onto the plane normal to the inclined steering axis.
    def heading(v):
        return math.atan2(-math.sin(caster) * v[1] - math.cos(caster) * v[2], v[0])

    rest = _roll((1., 0., 0.), -side * math.radians(geometry["static_camber"]))
    steer = math.remainder(heading(_roll(spindle, side * phi)) - heading(rest), math.tau)
    _, up, forward = hub_axes(geometry, side, compression, steer)
    spin = math.atan2(sum(a*b for a, b in zip(radial, forward)), sum(a*b for a, b in zip(radial, up)))
    return steer, roll_channel + math.remainder(spin - roll_channel, math.tau)


def _rod_tip(geometry, side, compression, angle):
    _, phi, _ = _upright(geometry, compression)
    point = (-side * geometry["steering_inset"], 0., -geometry["steering_arm"])
    return _roll(_steer(point, geometry, angle), -side * phi)


def rack_from_angle(geometry, side, compression, angle):
    """Invert the steering linkage on the uncrossed side of the rack."""
    arm = geometry["arm_length"]
    dx, dy, dz = _rod_tip(geometry, side, compression, angle)
    dy += compression
    dz += geometry["steering_arm"]
    reach = arm*arm - dy*dy - dz*dz
    if reach <= 0.:
        raise ValueError("Tie rod cannot reach the steering arm at this angle.")
    return (wheel_offset(geometry, side, compression) + dx
            + side * (arm + geometry["steering_inset"] - math.sqrt(reach)))


def steering_from_rack(geometry, side, compression, offset):
    """Intersect the tie rod and inclined steering-arm circles, retaining the rest branch."""
    arm = geometry["arm_length"]
    inset = geometry["steering_inset"]
    lever = geometry["steering_arm"]
    shift, phi, _ = _upright(geometry, compression)
    if offset == 0. and phi == 0.:
        return 0.
    # Transform hub-minus-rack into the kingpin frame. In this frame only
    # transverse X and forward Z rotate, so the rod closure remains analytic.
    dx = side * (arm + shift + inset) - offset
    x, y, z = _roll((dx, compression, lever), side * phi)
    caster = math.radians(geometry.get("caster", 0.))
    ct, st = math.cos(caster), math.sin(caster)
    vertical = ct*y - st*z + st*lever
    forward = st*y + ct*z
    px, pz = -side*inset, -ct*lever
    a, b = x*px + forward*pz, x*pz - forward*px
    rhs = .5 * (arm*arm - x*x - vertical*vertical - forward*forward - px*px - pz*pz)
    radius = math.hypot(a, b)
    if radius <= abs(rhs) + 1.e-12:
        raise ValueError("Steering linkage reaches a toggle. Reduce rack travel or change the steering arm.")
    return math.remainder(math.atan2(b, a) + side * math.acos(rhs / radius), math.tau)


def _strokes(geometry, travel):
    lower = geometry["arm_length"]
    if lower == geometry.get("upper_arm_length", lower) and not geometry.get("caster"):
        # Static camber can put the maximum outer CV bend at full rebound.
        return (-travel, 0., travel) if geometry.get("static_camber") else (0., travel)
    return tuple(i * travel / 8. for i in range(-8, 9))


def _rack_limit(geometry, wheels, angle):
    # Tilted pins and bump steer make either end of the stroke limiting.
    travel = max((w["suspension_travel"] for w in wheels if w["steerable"]), default=0.)
    limit = math.inf
    for c in _strokes(geometry, travel):
        for direction in (-1, 1):
            low, high = 0., angle
            for iteration in range(40):
                m = high if iteration == 0 else .5 * (low + high)
                try:
                    offset = rack_from_angle(geometry, 1, c, direction*m)
                    solved = steering_from_rack(geometry, 1, c, offset)
                except ValueError:
                    high = m
                    continue
                if abs(solved - direction*m) <= 1.e-7:
                    low = m
                    if low == angle:
                        break
                else:
                    high = m
            limit = min(limit, -direction * rack_from_angle(geometry, 1, c, direction*low))
    if limit < -1.e-9:
        raise ValueError("Bump steer exceeds the steering stop. Adjust the arms or steering stops.")
    return max(0., limit)


def _check_travel(geometry, wheel, steer_limit):
    shaft = geometry["shaft_length"]
    side = 1 if wheel["mount_position"][0] > 0. else -1
    for c in _strokes(geometry, wheel["suspension_travel"]):
        flat = shaft + wheel_offset(geometry, 1, c)
        if wheel["driven"]:
            length = math.hypot(flat, c)
            if flat <= 0. or abs(length - shaft) > geometry["max_plunge"] + 1.e-9:
                raise ValueError("CV shaft exceeds its plunge allowance.")
            if math.degrees(math.atan2(abs(c), flat)) > geometry["max_inboard_angle"] + 1.e-7:
                raise ValueError("CV inboard joint exceeds its articulation limit.")
        lock = geometry["rack_travel"] if wheel["steerable"] else 0.
        for travel in (-lock, lock) if lock else (0.,):
            angle = steering_from_rack(geometry, side, c, travel) if wheel["steerable"] else 0.
            if abs(angle) > steer_limit + 1.e-7:
                raise ValueError("Rack travel exceeds the wheel steering stop.")
            if wheel["steerable"] and abs(travel - rack_from_angle(geometry, side, c, angle)) > 1.e-7:
                raise ValueError("Steering linkage would cross the upright.")
            if wheel["driven"]:
                x_axis = hub_axes(geometry, side, c, angle)[0]
                cosine = (flat*x_axis[0] + side*c*x_axis[1]) / length
                outer = math.degrees(math.acos(min(1., max(-1., cosine))))
                if outer > geometry["max_outboard_angle"] + 1.e-7:
                    raise ValueError("CV outboard joint cannot reach full steering and suspension travel.")


def normalize_linkage(rig: Mapping) -> dict:
    """Validate the full suspension and steering envelope before editing a scene."""
    supplied = rig["linkage"]
    if not isinstance(supplied, Mapping):
        raise ValueError("Vehicle linkage must be an object.")
    if supplied.get("type", "parallel_wishbone") not in ("parallel_wishbone", "double_wishbone"):
        raise ValueError("Unsupported suspension linkage type.")
    geo = {**DEFAULT_GEOMETRY, **supplied}
    geo.setdefault("upper_arm_length", geo["arm_length"])
    geo.setdefault("static_camber", 0.)
    geo.setdefault("caster", 0.)
    for key in LINKAGE_FIELDS:
        if key not in geo:
            continue
        number = geo[key]
        if type(number) not in (float, int) or not math.isfinite(number):
            raise ValueError(f"Linkage {key} must be a finite number.")
        if key in ("static_camber", "caster"):
            if abs(number) > 45.:
                raise ValueError(f"Linkage {key} must be within +/-45 degrees.")
        elif number < 0.:
            raise ValueError(f"Linkage {key} must be a finite non-negative number.")
        geo[key] = float(number)
    inclined = geo["upper_arm_length"] != geo["arm_length"] or geo["caster"] or geo["static_camber"]
    geo["type"] = "double_wishbone" if inclined else "parallel_wishbone"
    if min(geo[k] for k in ("arm_length", "upper_arm_length", "upright_height", "steering_arm", "shaft_length")) < .0001:
        raise ValueError("Arm, upright, steering arm and shaft lengths must be positive.")
    if not all(0. < geo[k] < 90. for k in ("max_inboard_angle", "max_outboard_angle")):
        raise ValueError("CV articulation limits must be between 0 and 90 degrees.")
    wheels = {w["wheel_id"]: w for w in rig["wheels"]}
    for key, w in wheels.items():
        if abs(w["mount_position"][0]) < 1.e-6:
            raise ValueError(f"{key} needs a left or right mount for a wishbone.")
        if w["suspension_travel"] >= min(geo["arm_length"], geo["upper_arm_length"]):
            raise ValueError(f"{key} travel reaches the arm pivot limit.")
    stop = math.radians(rig["maximum_steer_angle"])
    if "rack_travel" not in geo:
        geo["rack_travel"] = _rack_limit(geo, wheels.values(), stop)
    assigned = {w["mesh_binding"] for w in wheels.values()} | {rig["chassis_binding"]}
    bindings = geo.get("bindings", {})
    if not isinstance(bindings, Mapping) or set(bindings) - wheels.keys():
        raise ValueError("Link bindings must be keyed by existing wheel IDs.")
    for key, wheel in wheels.items():
        try:
            _check_travel(geo, wheel, stop)
        except ValueError as exc:
            raise ValueError(f"{key}: {exc}") from exc
        roles = bindings.get(key, {})
        if not isinstance(roles, Mapping) or set(roles) - set(link_roles(wheel)):
            raise ValueError(f"Check mechanical link roles for {key}.")
        for target in roles.values():
            if (not isinstance(target, str) or not target or target != target.strip()
                    or target in assigned or any(ord(c) < 32 for c in target)):
                raise ValueError(f"Use distinct nonempty binding names for links on {key}.")
            assigned.add(target)
    geo["bindings"] = deepcopy(dict(bindings))
    return geo


def with_vehicle_linkage(definition: Mapping, **dimensions) -> dict:
    """Return a validated copy. Recalculate the steering stop after geometry edits."""
    from .tc_vehicle_dynamics_service import normalize_vehicle_rig

    geometry = dict(definition.get("linkage", {}))
    if "arm_length" in dimensions and geometry.get("upper_arm_length") == geometry.get("arm_length"):
        geometry.pop("upper_arm_length", None)
    if {"steering_inset", "steering_arm", "arm_length", "upper_arm_length",
            "upright_height", "caster"}.intersection(dimensions):
        geometry.pop("rack_travel", None)
    geometry.update(dimensions)
    return normalize_vehicle_rig({**definition, "linkage": geometry})


def _steering_layout(definition):
    """Resolve wheelbase and track for a single mirrored front steering axle."""
    from .tc_vehicle_dynamics_service import normalize_vehicle_rig

    source = dict(definition)
    geometry = {**DEFAULT_GEOMETRY, **source.pop("linkage", {})}
    rig = normalize_vehicle_rig(source)
    pair = sorted((w["mount_position"] for w in rig["wheels"] if w["steerable"]))
    fixed = [w["mount_position"][2] for w in rig["wheels"] if not w["steerable"]]
    if (len(pair) != 2 or not fixed or pair[0][0] >= 0.
            or abs(pair[0][0] + pair[1][0]) > 1.e-5 or abs(pair[0][2] - pair[1][2]) > 1.e-5
            or pair[0][2] <= max(fixed) or rig["maximum_steer_angle"] <= 0.):
        raise ValueError("Fit requires two mirrored front steering wheels and a fixed rear axle group.")
    base = pair[0][2] - sum(fixed) / len(fixed)
    track = pair[1][0] - pair[0][0]
    geometry.pop("rack_travel", None)
    geometry["steering_inset"] = 0.
    # Check the neutral dimensions independently of the old rack stop.
    with_vehicle_linkage(rig, **geometry, rack_travel=0.)
    return rig, geometry, base, track


def _heading(geometry, side, angle, compression=0.):
    """Tire heading on flat ground, measured perpendicular to the projected spindle."""
    spindle = hub_axes(geometry, side, compression, angle)[0]
    return math.atan2(-spindle[2], spindle[0])


def _knuckle_for_heading(geometry, side, target, limit, compression=0.):
    if not compression and not geometry.get("caster") and 0. <= target <= limit:
        return target
    low, high = 0., limit
    for _ in range(48):
        angle = .5 * (low + high)
        error = _heading(geometry, side, angle, compression) - target
        if abs(error) < 1.e-12:
            return angle
        if error < 0.:
            low = angle
        else:
            high = angle
    raise ValueError("The tire cannot reach the required heading. Check alignment and stop angles.")


def _fit_inset(geometry, track, inner, outer, compression=0.):
    """Solve one simultaneous rack displacement for both requested wheel angles."""
    low, high = 0., min(track / 2., geometry["steering_arm"])
    for _ in range(48):
        geometry["steering_inset"] = .5 * (low + high)
        try:
            rack = rack_from_angle(geometry, 1, compression, inner)
            difference = rack - rack_from_angle(geometry, -1, compression, outer)
        except ValueError:
            high = geometry["steering_inset"]
            continue
        if abs(difference) < 1.e-13:
            if rack >= 0. or any(abs(steering_from_rack(geometry, side, compression, rack) - angle) > 1.e-7
                                 for side, angle in ((1, inner), (-1, outer))):
                raise ValueError("Steering would cross a toggle at the requested lock.")
            return -rack
        if difference > 0.:
            high = geometry["steering_inset"]
        else:
            low = geometry["steering_inset"]
    raise ValueError("Cannot fit these steering stops. Adjust steering arm length or reduce the lock angle.")


def fit_steering_linkage(definition: Mapping) -> dict:
    """Fit the steering arm inset for low-speed Ackermann at two-thirds lock.

    One symmetric front axle and a fixed rear axle group. The mean Z of the
    fixed wheels is an approximation for tandem trucks with tire scrub.
    """
    rig, geometry, base, track = _steering_layout(definition)
    limit = math.radians(rig["maximum_steer_angle"])
    inner = limit * (2. / 3.)
    outer_heading = math.atan(1. / (1. / math.tan(_heading(geometry, 1, inner)) + track / base))
    outer = _knuckle_for_heading(geometry, -1, outer_heading, limit)
    _fit_inset(geometry, track, inner, outer)
    return with_vehicle_linkage(rig, **geometry)


def _turning_distances(rig, axle_loads):
    """Estimate front path and steering lever lengths with rigid, nonsteering rear axles.

    Assume quasi-static yaw balance, small tire slip, equal lateral stiffness
    per unit tire load and no compliance or saturation. Rear lateral velocities
    vary with axle Z. Their load-weighted second moment gives the resisting
    couple. The front tires supply the counter-moment and need extra heading.
    """
    axles = {}
    for wheel in rig["wheels"]:
        axle = wheel["axle"]
        position = wheel["mount_position"][2]
        steering = wheel["steerable"]
        z, steer = axles.setdefault(axle, (position, steering))
        if abs(z - position) > 1.e-5 or steer != steering:
            raise ValueError("Use one axle ID per wheel station for a load-weighted turn fit.")
    if not isinstance(axle_loads, Mapping) or axle_loads.keys() != axles.keys():
        raise ValueError("Provide one static load for every axle ID, without extra IDs.")
    if any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0. for v in axle_loads.values()):
        raise ValueError("Use positive finite axle loads in consistent units.")
    scale = max(axle_loads.values())
    fixed = [(z, axle_loads[name] / scale) for name, (z, steer) in axles.items() if not steer]
    front_z = next(z for z, steer in axles.values() if steer)
    front = math.fsum(axle_loads[name] / scale for name, (_, steer) in axles.items() if steer)
    rear = math.fsum(weight for _, weight in fixed)
    if not front or not rear:
        raise ValueError("The relative axle loads cannot be resolved.")
    center = math.fsum(z * weight for z, weight in fixed) / rear
    variance = math.fsum(weight * (z - center)**2 for z, weight in fixed) / rear
    base = front_z - center
    # In a steady low-speed turn the yaw center moves aft by V/L.
    # Front slip adds the remaining (rear load / front load) * V/L.
    path = base + variance / base
    steering = base + variance / (base * (front / (front + rear)))
    return path, steering


def fit_turning_circle(definition: Mapping, curb_diameter: float, tire_width: float, *,
                       ride_compression: float = 0., axle_loads: Mapping | None = None) -> dict:
    """Fit full rack travel to a curb-to-curb diameter in metres on flat ground.

    At the specified symmetric front compression the outside tire
    centerline follows a circle half a tread width in from the curb.
    Use the measured sag in metres for a loaded chassis. Zero retains the
    original uncompressed fit. By default both spindles project to
    the fixed axle group. To estimate tandem scrub, supply total static
    load per axle ID in consistent units. This changes the target headings,
    without modifying runtime tire forces or guaranteeing a measured circle.
    """
    if not all(type(v) in (int, float) and math.isfinite(v) and v > 0.
               for v in (curb_diameter, tire_width)):
        raise ValueError("Curb diameter and tire width must be positive finite metres.")
    rig, geometry, base, track = _steering_layout(definition)
    fronts = [wheel for wheel in rig["wheels"] if wheel["steerable"]]
    if (type(ride_compression) not in (int, float) or not math.isfinite(ride_compression)
            or any(abs(ride_compression) > w["suspension_travel"] or ride_compression > w["suspension_rest_length"]
                   for w in fronts)):
        raise ValueError("Ride compression must be within the travel of both front wheels in metres.")
    if ride_compression:
        track += 2. * wheel_offset(geometry, 1, ride_compression)
    path = base
    if axle_loads is not None:
        path, base = _turning_distances(rig, axle_loads)
    radius = .5 * (curb_diameter - tire_width)
    if tire_width >= track or radius <= math.hypot(path, track):
        raise ValueError("The turning circle is too tight for this wheelbase, track or tire width.")
    outside = math.sqrt((radius - path) * (radius + path))
    inner = _knuckle_for_heading(geometry, 1, math.atan2(base, outside - track), math.pi * .5, ride_compression)
    outer = _knuckle_for_heading(geometry, -1, math.atan2(base, outside), math.pi * .5, ride_compression)
    rack = _fit_inset(geometry, track, inner, outer, ride_compression)
    geometry["rack_travel"] = rack
    # A leaned steering axis and suspension travel can demand more joint
    # angle at the same rack position. Preserve the fitted rack throw.
    travel = max(w["suspension_travel"] for w in fronts)
    strokes = (*_strokes(geometry, travel), ride_compression)
    limit = max(abs(steering_from_rack(geometry, 1, c, offset)) for c in strokes for offset in (-rack, rack))
    rig["maximum_steer_angle"] = math.degrees(limit)
    return with_vehicle_linkage(rig, **geometry)


def _segment(start, end, rest, roll=0.):
    """Center a +X-aligned mesh between joints. Preserve rotation about the shaft."""
    vector = tuple(b - a for a, b in zip(start, end))
    length = math.hypot(*vector)
    x = tuple(v / length for v in vector)
    projection = math.hypot(x[0], x[2])
    z = (-x[2] / projection, 0., x[0] / projection)
    y = (-x[1] * z[2], projection, x[1] * z[0])
    if roll:
        co, si = math.cos(roll), math.sin(roll)
        y, z = (tuple(a * co + b * si for a, b in zip(y, z)),
                tuple(b * co - a * si for a, b in zip(y, z)))
    return {"position": tuple((a + b) * .5 for a, b in zip(start, end)),
            "axes": (x, y, z), "length": length, "rest_length": rest}


def solve_wheel_linkage(definition: Mapping, wheel: Mapping, sample: Mapping | None = None) -> dict:
    """Evaluate a normalized wheel and captured angles in chassis coordinates."""
    geo = definition["linkage"]
    x, y, z = wheel["mount_position"]
    side = 1 if x > 0. else -1
    rest = wheel["suspension_rest_length"]
    arm = geo["arm_length"]
    if sample is None:
        sample = dict(suspension_length=rest, steering_angle=0., spin_angle=0.)
    length, angle, spin = (sample[k] for k in ("suspension_length", "steering_angle", "spin_angle"))
    if not all(type(v) in (int, float) and math.isfinite(v) for v in (length, angle, spin)):
        raise ValueError("Expected finite suspension, steering and spin samples.")
    compression = rest - length
    if length < 0. or abs(compression) > wheel["suspension_travel"] + 1.e-7:
        raise ValueError("Wheel travel exceeds the suspension stops.")
    shift, phi, _ = _upright(geo, compression)
    cx = x + side * shift
    cy = y - length
    center = (cx, cy, z)
    links = {}
    half = .5 * geo["upright_height"]
    for role, rise in (("upper_arm", half), ("lower_arm", -half)):
        length = geo.get("upper_arm_length", arm) if role == "upper_arm" else arm
        pin_z = z - rise * math.tan(math.radians(geo.get("caster", 0.)))
        base = (x - side * length, y - rest + rise, pin_z)
        tip = (cx + side * rise * math.sin(phi), cy + rise * math.cos(phi), pin_z)
        links[role] = _segment(base, tip, length)
    if wheel["steerable"]:
        lever, inset = geo["steering_arm"], geo["steering_inset"]
        rack = sample.get("rack_offset")
        if rack is None:
            rack = rack_from_angle(geo, side, compression, angle)
        if (type(rack) not in (int, float) or not math.isfinite(rack)
                or abs(rack) > geo["rack_travel"] + 1.e-6
                or abs(steering_from_rack(geo, side, compression, rack) - angle) > 1.e-6):
            raise ValueError("Steering angle disagrees with rack travel or steering branch.")
        inner = (x - side * (arm + inset) + rack, y - rest, z - lever)
        outer = tuple(a + b for a, b in zip(center, _rod_tip(geo, side, compression, angle)))
        links["tie_rod"] = _segment(inner, outer, arm)
    elif abs(angle) > 1.e-7:
        raise ValueError("A fixed wheel cannot steer.")
    if wheel["driven"]:
        shaft = geo["shaft_length"]
        links["halfshaft"] = _segment((x - side * shaft, y - rest, z), center, shaft, spin * side)
    return {"center": center, "axes": hub_axes(geo, side, compression, angle), "links": links}
