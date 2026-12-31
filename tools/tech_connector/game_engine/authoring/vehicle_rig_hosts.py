"""Bind and bake Garden vehicle wheels and links on existing DCC transforms.

Run on the host thread. Supply wheel transforms with clean, axis-aligned channels
under a unit-scale chassis. Mesh rotation and pivot offsets can live on children.
These operations do not replace the chassis controller or existing animation.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import math
import threading
import uuid
from typing import NamedTuple, Optional

from ..runtime.tc_vehicle_dynamics_service import normalize_vehicle_rig


_RIG = "tcVehicleBinding"
_OWNER = "tcVehicleWheelOwner"


def _host(name):
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("Run vehicle authoring on the host's main thread.")
    if name == "maya":
        from maya_tools.Rigging.vehicle_binding import MayaVehicle
        return MayaVehicle()
    if name == "blender":
        from blender_tools.Rigging.vehicle_binding import BlenderVehicle
        return BlenderVehicle()
    if name in ("3dsmax", "max"):
        from max_tools.Rigging.vehicle_binding import MaxVehicle
        return MaxVehicle()
    raise ValueError("Choose maya, blender or 3dsmax for vehicle binding.")


def _targets(scene, root, setup):
    """Resolve each logical part once. Never fall back to the current selection."""
    result = {}
    rig = setup["definition"]
    wheel_ids = [wheel["wheel_id"] for wheel in rig["wheels"]]
    if setup["bindings"].keys() != set(wheel_ids):
        raise ValueError("The stored wheel assignments no longer match the definition.")
    bindings = {key: setup["bindings"][key] for key in wheel_ids}
    if "link_bindings" in setup:
        from ..runtime.vehicle_linkage import link_roles

        links = setup["link_bindings"]
        if not rig.get("linkage"):
            raise ValueError("Enable mechanical linkage on this rig before assigning links.")
        if not isinstance(links, Mapping) or links.keys() != bindings.keys():
            raise ValueError("Provide linkage targets for every wheel.")
        for wheel in rig["wheels"]:
            identifier = wheel["wheel_id"]
            roles = links[identifier]
            if not isinstance(roles, Mapping) or roles.keys() != set(link_roles(wheel)):
                raise ValueError("Provide every defined mechanical link for {}".format(identifier))
            bindings.update({(identifier, role): name for role, name in roles.items()})
    for identifier, target in bindings.items():
        if not isinstance(target, str) or not target.strip():
            raise ValueError("Provide a transform for {}".format(identifier))
        node = scene.wheel(root, target)
        if node in result.values():
            raise ValueError("A vehicle transform cannot be used twice: {}".format(target))
        result[identifier] = node
    return result


def _part_owner(owner, key):
    if isinstance(key, tuple):
        return owner + "/link/" + json.dumps(key)
    return owner + ":" + key


def _read_binding(scene, root):
    serialized = scene.property(root, _RIG)
    if not serialized:
        raise ValueError("Bind a vehicle to this chassis first.")
    saved = json.loads(serialized)
    if saved.get("version") != 1:
        raise ValueError("Unsupported vehicle binding version.")
    saved["definition"] = normalize_vehicle_rig(saved["definition"])
    nodes = _targets(scene, root, saved)
    for identifier, node in nodes.items():
        if scene.property(node, _OWNER) != _part_owner(saved["owner"], identifier):
            raise ValueError("Wheel binding changed for {}. Check the scene hierarchy.".format(identifier))
    return saved, nodes


def read_vehicle_rig(host: str, chassis: str) -> dict:
    """Read the portable definition. A Maya template root reads its live joint attributes."""
    scene = _host(host)
    root = scene.root(chassis)
    if host == "maya" and scene.property(root, "tcVehicleSchema"):
        from maya_tools.Rigging.vehicle_rig import read_vehicle_template
        return read_vehicle_template(root)
    return _read_binding(scene, root)[0]["definition"]


def _wheel_pose(wheel, sample=None):
    x, y, z = wheel["mount_position"]
    rest = wheel["suspension_rest_length"]
    if sample is None:
        return (x, y - rest, z), 0.0, 0.0
    length, steer, spin = (sample.get(key) for key in ("suspension_length", "steering_angle", "spin_angle"))
    if not all(type(v) in (float, int) and math.isfinite(v) for v in (length, steer, spin)):
        raise ValueError("Each wheel needs finite suspension_length, steering_angle and spin_angle.")
    travel = wheel["suspension_travel"]
    if length < max(0, rest - travel) - 1e-5 or length > rest + travel + 1e-5:
        raise ValueError("Suspension outside the authored travel for " + wheel["wheel_id"])
    return (x, y - length, z), steer, spin


class _LinkPose(NamedTuple):
    position: tuple
    axes: tuple
    scale_x: float
    angles: tuple
    spin: float


def _convert_axes(axes, *, to_z_up):
    # Convert the local and parent coordinate frames together.
    x, y, z = axes
    if to_z_up:
        return tuple((a, -c, b) for a, b, c in (x, [-v for v in z], y))
    return tuple((a, c, -b) for a, b, c in (x, z, [-v for v in y]))


def _xyz_channels(axes, reference):
    """Choose the nearest XYZ representation without losing full shaft turns."""
    x, y, z = axes
    horizontal = math.hypot(x[0], x[1])
    pitch = math.atan2(-x[2], horizontal)
    if horizontal < 1e-9:
        yaw = reference[2]
        roll = (yaw - math.atan2(-y[0], y[1])) * math.copysign(1, pitch)
    else:
        roll = math.atan2(y[2], z[2])
        yaw = math.atan2(x[1], x[0])

    def nearby(rx, ry, rz):
        return tuple(ref + math.remainder(v - ref, math.tau)
                     for v, ref in zip((rx, ry, rz), reference))

    return min(nearby(roll, pitch, yaw), nearby(roll + math.pi, math.pi - pitch, yaw + math.pi),
               key=lambda angles: math.dist(angles, reference))


def _inclined(definition):
    return definition and definition.get("linkage", {}).get("type") == "double_wishbone"


def _part_pose(center, axes, scale, phase, z_up, before):
    rx, ry, rz = before.angles if before else (0., 0., 0.)
    target = (rx + phase - (before.spin if before else 0.), ry, rz)
    channels = _xyz_channels(_convert_axes(axes, to_z_up=True) if z_up else axes, target)
    return _LinkPose(tuple(center), tuple(axes), scale, channels, phase)


def _add_poses(poses, definition, wheel, sample, *, include_links, z_up, previous=None):
    key = wheel["wheel_id"]
    center, steer, spin = _wheel_pose(wheel, sample)
    if definition.get("linkage"):
        from ..runtime.vehicle_linkage import solve_wheel_linkage

        solved = solve_wheel_linkage(definition, wheel, sample)
        center = tuple(solved["center"])
        if include_links:
            for role, link in solved["links"].items():
                part = (key, role)
                phase = 0.
                if role == "halfshaft":
                    phase = spin if wheel["mount_position"][0] > 0 else -spin
                before = previous[part] if previous else None
                poses[part] = _part_pose(link["position"], link["axes"], link["length"] / link["rest_length"],
                                         phase, z_up, before)
        if _inclined(definition):
            x, y, z = solved["axes"]
            co, sn = math.cos(spin), math.sin(spin)
            axes = (x, tuple(co*a + sn*b for a, b in zip(y, z)), tuple(co*b - sn*a for a, b in zip(y, z)))
            poses[key] = _part_pose(center, axes, 1., spin, z_up, previous[key] if previous else None)
            return
    elif include_links:
        raise ValueError("Enable mechanical linkage on this rig before assigning links.")
    poses[key] = center, steer, spin


def _rest_poses(definition, *, include_links, z_up=False):
    poses = {}
    for wheel in definition["wheels"]:
        _add_poses(poses, definition, wheel, None, include_links=include_links, z_up=z_up)
    return poses


def _prepare_frames(definition, frames, *, include_links=False, z_up=False):
    wheels = {w["wheel_id"]: w for w in definition["wheels"]}
    poses = []
    previous = _rest_poses(definition, include_links=True, z_up=z_up) if include_links else None
    for sample in frames:
        frame = sample.get("frame")
        if type(frame) is not int or (poses and frame <= poses[-1][0]):
            raise ValueError("Use increasing integer frame numbers.")
        values = {}
        for row in sample["wheels"]:
            key = row["wheel_id"]
            if key not in wheels or key in values:
                raise ValueError("Unexpected or repeated wheel ID: {}".format(key))
            _add_poses(values, definition, wheels[key], row, include_links=include_links,
                       z_up=z_up, previous=previous)
        if not wheels.keys() <= values.keys():
            raise ValueError("Include every bound wheel on every frame.")
        poses.append((frame, values))
        previous = values
    if not poses:
        raise ValueError("Supply wheel motion to bake.")
    return poses


def _read_transform(scene, node):
    position, axes = scene.measure_link(node)
    scale = math.hypot(*axes[0])
    if scale < 1e-9 or not all(math.isfinite(v) for column in (position, *axes) for v in column):
        raise RuntimeError("Invalid transform on vehicle part {}".format(node))
    axes = (tuple(v / scale for v in axes[0]), axes[1], axes[2])
    if scene.z_up:
        axes = _convert_axes(axes, to_z_up=False)
    return dict(position=position, axes=axes, scale_x=scale)


def _read_hub(scene, node, wheel, geometry):
    from ..runtime.vehicle_linkage import measure_hub_angles

    actual = _read_transform(scene, node)
    center, axes = actual["position"], actual["axes"]
    mount = wheel["mount_position"]
    side = math.copysign(1., mount[0])
    compression = center[1] + wheel["suspension_rest_length"] - mount[1]
    steer, spin = measure_hub_angles(geometry, side, compression, axes, scene.read_roll(node))
    camber = -side * math.asin(min(1., max(-1., axes[0][1])))
    return dict(wheel_id=wheel["wheel_id"], center=list(center), steering_angle=steer, spin_angle=spin,
                axes=axes, camber=camber)


def _verify_pose(scene, nodes, poses):
    for key, node in nodes.items():
        target = poses[key]
        if isinstance(target, _LinkPose):
            actual = _read_transform(scene, node)
            if (math.dist(actual["position"], target.position) > 1e-5
                    or abs(actual["scale_x"] - target.scale_x) > 1e-5
                    or any(math.dist(a, b) > 1e-5 for a, b in zip(actual["axes"], target.axes))):
                raise RuntimeError("Host transform readback disagrees for vehicle part {}".format(key))
            if not isinstance(key, tuple) and not math.isclose(scene.read_roll(node), target.angles[0],
                                                               rel_tol=1e-6, abs_tol=1e-5):
                raise RuntimeError("Wheel turn count disagrees for " + key)
            continue
        center, steer, spin = target
        pos, yaw, roll = scene.measure(node)
        if (not all(math.isfinite(v) for v in (*pos, yaw, roll))
                or math.dist(pos, center) > 1e-5 or abs(yaw - steer) > 1e-5
                or not math.isclose(roll, spin, rel_tol=1e-6, abs_tol=1e-5)):
            raise RuntimeError("Host transform readback disagrees for wheel " + key)


def read_vehicle_pose(host: str, chassis: str) -> list:
    """Measure centers and physical angles in the chassis frame at the current time."""
    scene = _host(host)
    saved, nodes = _read_binding(scene, scene.root(chassis))
    definition = saved["definition"]
    if _inclined(definition):
        if hasattr(scene, "refresh_transforms"):
            scene.refresh_transforms()
        return [_read_hub(scene, nodes[w["wheel_id"]], w, definition["linkage"]) for w in definition["wheels"]]
    result = []
    for identifier, node in nodes.items():
        if not isinstance(identifier, tuple):
            center, steer, spin = scene.measure(node)
            result.append(dict(wheel_id=identifier, center=list(center), steering_angle=steer, spin_angle=spin))
    return result


def read_vehicle_link_pose(host: str, chassis: str) -> dict:
    """Read evaluated link positions, basis vectors and axial scale in Garden coordinates."""
    scene = _host(host)
    _, nodes = _read_binding(scene, scene.root(chassis))
    if hasattr(scene, "refresh_transforms"):
        scene.refresh_transforms()
    result = {}
    for key, node in nodes.items():
        if isinstance(key, tuple):
            wheel, role = key
            result.setdefault(wheel, {})[role] = _read_transform(scene, node)
    return result


def _preflight(scene, root, nodes, previous=None, definition=None):
    links = [node for key, node in nodes.items() if isinstance(key, tuple)]
    parts = list(nodes.values()) if _inclined(previous) or _inclined(definition) else links
    if parts:
        scene.preflight(root, nodes.values(), links=parts, bound=bool(previous))
        if previous:
            _verify_pose(scene, nodes, _rest_poses(previous, include_links=bool(links), z_up=scene.z_up))
    else:
        scene.preflight(root, nodes.values())


def _apply(scene, node, pose, frame):
    if isinstance(pose, _LinkPose):
        scene.apply_link(node, pose.position, pose.angles, pose.scale_x, frame=frame)
    else:
        scene.apply(node, *pose, frame=frame)


def bind_vehicle_rig(host: str, chassis: str, definition: Mapping, *, bindings: Optional[Mapping] = None,
                     link_bindings: Optional[Mapping] = None) -> dict:
    """Map wheel IDs to nodes and optionally every wheel ID to its role-to-link-node map.

    Bind each link at its midpoint with unit scale, length along local X.
    Separate children hold visual mesh offsets. All targets must be clean,
    direct children of the chassis. Binding without links still fits the hubs.
    """
    rig = normalize_vehicle_rig(definition)
    names = {wheel["wheel_id"]: wheel.get("mesh_binding") for wheel in rig["wheels"]}
    if bindings is not None:
        if set(bindings) - names.keys():
            raise ValueError("Bindings contain unknown wheel IDs.")
        names.update(bindings)
    scene = _host(host)
    root = scene.root(chassis)
    setup = dict(version=1, definition=rig, bindings=names, owner=uuid.uuid4().hex)
    if link_bindings is not None:
        setup["link_bindings"] = link_bindings
    previous = None
    if scene.property(root, _RIG):
        previous, nodes = _read_binding(scene, root)
        if previous["bindings"] != names or previous.get("link_bindings") != link_bindings:
            raise ValueError("Existing wheel assignments differ. Bind on a clean chassis.")
        if previous["definition"] == rig:
            return rig
        setup["owner"] = previous["owner"]
    else:
        nodes = _targets(scene, root, setup)
        if any(scene.property(node, _OWNER) for node in nodes.values()):
            raise ValueError("An assigned wheel already belongs to another rig.")
    serialized = json.dumps(setup, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":"))
    poses = _rest_poses(rig, include_links=link_bindings is not None, z_up=getattr(scene, "z_up", False))
    if nodes.keys() != poses.keys():
        raise ValueError("The wheel or link roles changed. Bind on a clean chassis.")
    _preflight(scene, root, nodes, previous and previous["definition"], rig)
    with scene.edit(root, nodes.values(), (_RIG, _OWNER)):
        for identifier, node in nodes.items():
            _apply(scene, node, poses[identifier], None)
            scene.set_property(node, _OWNER, _part_owner(setup["owner"], identifier))
        scene.set_property(root, _RIG, serialized)
        if (link_bindings or _inclined(rig)) and hasattr(scene, "refresh_transforms"):
            scene.refresh_transforms()
        _verify_pose(scene, nodes, poses)
        if _read_binding(scene, root)[0] != json.loads(serialized):
            raise RuntimeError("Vehicle definition did not persist correctly.")
    return rig


def bake_vehicle_motion(host: str, chassis: str, frames: Sequence[Mapping]) -> dict:
    """Write and measure each frame by wheel ID. Existing keyed targets are protected."""
    scene = _host(host)
    root = scene.root(chassis)
    saved, nodes = _read_binding(scene, root)
    _preflight(scene, root, nodes, saved["definition"])
    samples = _prepare_frames(saved["definition"], frames, include_links="link_bindings" in saved,
                              z_up=getattr(scene, "z_up", False))
    with scene.edit(root, nodes.values(), ()):
        for frame, poses in samples:
            for key, node in nodes.items():
                _apply(scene, node, poses[key], frame)
        for frame, poses in samples:
            scene.seek(frame)
            _verify_pose(scene, nodes, poses)
    wheel_ids = [key for key in nodes if not isinstance(key, tuple)]
    result = dict(frames=len(samples), wheel_ids=wheel_ids, samples=len(wheel_ids) * len(samples))
    if "link_bindings" in saved:
        result.update(link_samples=(len(nodes) - len(wheel_ids)) * len(samples))
    return result
