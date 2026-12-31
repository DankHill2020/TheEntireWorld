"""Turn a horizontal Garden primitive into a travelling, solid triangle surface.

The player already displaces terrain_wave colliders before movement and renders
those same points. The authoring step only prepares a regular rest mesh. Wave
lengths are in level units at application, direction follows the actor's local XZ
axes, and the actor pivot is the still-water level.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import hashlib
import math
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from ..assets.tc_collision_cook_service import _HEADER, cook_collision_asset
from ..runtime.player_actor_records import _terrain_wave_fields, water_settings


def _numbers(values, count, label):
    if (not isinstance(values, (list, tuple)) or len(values) != count or
            any(type(n) not in (float, int) or not math.isfinite(n) for n in values)):
        raise ValueError(f"{label} requires {count} finite numbers.")
    return tuple(map(float, values))


def _actor(world, actor_id):
    matches = [e for e in world["entities"] if actor_id and e.get("entity_id") == actor_id]
    if len(matches) != 1:
        raise ValueError("Choose a single actor in the current level.")
    return matches[0]


def _frame(actor):
    transform = actor.get("transform") or {}
    position = _numbers(transform.get("position", (0., 0., 0.)), 3, "Position")
    scale = _numbers(transform.get("scale", (1., 1., 1.)), 3, "Scale")
    pitch, yaw, roll = _numbers(transform.get("rotation", (0., 0., 0.)), 3, "Rotation")
    if min(scale) <= 0 or pitch % 360 or roll % 360:
        raise ValueError("Use positive scales and keep the surface horizontal. Rotation about Y is supported.")
    return position, scale, math.radians(yaw)


def _check_target(actor):
    render = actor.get("render") or {}
    collider = actor.get("collider") or {}
    if (not render or render.get("mesh", "builtin:cube") != "builtin:cube" or render.get("skin_binding")
            or "mesh_deformers" in actor or actor.get("attachment") or actor.get("rigid_body")):
        raise ValueError("Choose a static Garden cube without a rig, attachment, rigid body or other deformer.")
    replacing_custom_shape = not actor.get("wave_surface") and (
        collider.get("shape", "box") != "box" or collider.get("collision_asset") or "terrain_wave" in collider or "water" in collider)
    if collider.get("trigger") or any(collider.get("center_offset") or ()) or replacing_custom_shape:
        raise ValueError("Use a centered, solid box or a cube without a collider. Existing collision meshes are preserved.")


def _rest_mesh(actor, blobs):
    """Check ownership before reading or replacing a previously generated grid."""
    setup = actor.get("wave_surface")
    if not setup:
        raise ValueError("This actor does not have an editable wave surface.")
    collider = actor.get("collider", {})
    key = f"simulation/mesh-{setup['sha256']}.tccollider"
    data = blobs.get(key)
    if (not data or hashlib.sha256(data).hexdigest() != setup["sha256"] or
            collider.get("collision_asset") != "blobs/" + key or
            not collider.get("terrain_wave", {}).get("surface_grid")):
        raise ValueError("The surface collider changed independently. Restore its matching wave grid first.")
    _terrain_wave_fields(collider)
    return key, data


def _cook_sheet(folder, width, depth, divisions):
    stride = divisions + 1
    coordinates = [i/divisions - .5 for i in range(stride)]
    vertices = ((u*width, 0., v*depth) for v in coordinates for u in coordinates)
    # The shared diagonal runs from (+X,0) to (0,+Z) in each cell.
    indices = (z*stride + x for z in range(divisions) for x in range(divisions))
    triangles = (face for i in indices for face in
                 ((i, i+stride, i+1), (i+1, i+stride, i+stride+1)))
    path = folder / "wave.tccollider"
    cook_collision_asset(path, kind="triangle_mesh", vertices=vertices, triangles=triangles)
    return path.read_bytes()


def set_wave_surface(api, level_asset_id, actor_id, *, amplitude=.12, wavelength=3., period=2.,
                     direction=(0., 1.), phase=0., size=None, divisions=48, enabled=True, water=None):
    """Set solid or buoyant wave interaction on one level actor, or restore its previous collider."""
    from ..runtime.tc_player_build_service import compile_tcscene_for_runtime

    if type(enabled) is not bool:
        raise ValueError("Choose enabled or disabled.")
    record, document, blobs, world = api.level_authoring._load(level_asset_id, editing=True)
    if not record.source_path.resolve().is_relative_to(Path(api.project_root).resolve()):
        raise ValueError("Select a level inside this project.")
    actor = _actor(world, actor_id)
    if actor.get("editor_locked"):
        raise ValueError("Unlock this actor before editing its wave surface.")
    if water is not None and type(water) is not bool and not isinstance(water, Mapping):
        raise ValueError("Set water to True, False or a dictionary of water properties.")
    if not enabled and water is not None and water is not False:
        raise ValueError("Enable the wave surface before adding water.")
    previous = actor.get("wave_surface")
    old_key = _rest_mesh(actor, blobs)[0] if previous else None
    before = deepcopy(actor)
    with TemporaryDirectory(prefix="tc_wave_", dir=api.project_root) as tmp:
        if enabled:
            _check_target(actor)
            collider = actor.setdefault("collider", {})
            if water is False:
                collider.pop("water", None)
            elif water is not None:
                updates = {} if water is True else water
                collider["water"] = water_settings({**collider.get("water", {}), **updates})
            _, (sx, sy, sz), _ = _frame(actor)
            amplitude, wavelength, period, phase = _numbers(
                (amplitude, wavelength, period, phase), 4, "Amplitude, wavelength, period and phase")
            dx, dz = _numbers(direction, 2, "XZ direction")
            if size is None:
                size = previous["size"] if previous else (sx, sz)
            width, depth = _numbers(size, 2, "Width and depth")
            length = math.hypot(dx, dz)
            if min(width, depth, amplitude, wavelength, period, length) <= 0. or not math.isfinite(length):
                raise ValueError("Set positive dimensions, amplitude, wavelength, period and a nonzero direction.")
            if type(divisions) is not int or not 2 <= divisions <= 256:
                raise ValueError("Use 2–256 divisions per side.")
            dx, dz = dx/length, dz/length
            minimum = 4 * max(abs(dx)*width, abs(dz)*depth) / wavelength
            if minimum > divisions:
                raise ValueError("Increase divisions or wavelength to keep at least four samples per wave.")
            # Convert once. The native terrain wave operates before transform scale.
            rate = math.hypot(dx*sx, dz*sz)
            local_wave = dict(amplitude=amplitude/sy, wavelength=wavelength/rate, period=period,
                              direction=[dx*sx/rate, dz*sz/rate], phase=phase, surface_grid=True)
            data = _cook_sheet(Path(tmp), width/sx, depth/sz, divisions)
            digest = hashlib.sha256(data).hexdigest()
            key = f"simulation/mesh-{digest}.tccollider"
            blobs[key] = data
            original = previous["original_collider"] if previous else before.get("collider")
            actor["wave_surface"] = dict(
                amplitude=amplitude, wavelength=wavelength, period=period, direction=[dx, dz], phase=phase,
                size=[width, depth], divisions=divisions, sha256=digest, original_collider=deepcopy(original))
            collider.update(shape="triangle_mesh", terrain_wave=local_wave, collision_asset="blobs/"+key,
                            half_extents=[width/(2*sx), amplitude/sy, depth/(2*sz)])
            _terrain_wave_fields(collider)
        elif previous:
            original = previous["original_collider"]
            collider = actor["collider"]
            for key in ("shape", "half_extents", "terrain_wave", "collision_asset", "water"):
                collider.pop(key, None)
                if original and key in original:
                    collider[key] = original[key]
            if original is None and not collider:
                actor.pop("collider")
            actor.pop("wave_surface")
        if before != actor:
            if old_key and not any((e.get("collider") or {}).get("collision_asset") == "blobs/"+old_key
                                   for e in world["entities"]):
                del blobs[old_key]
            document.metadata["runtime_world"] = world
            compile_tcscene_for_runtime(record.source_path, Path(tmp)/"wave.tcruntime",
                                        _document=document, _blobs=blobs)
            api.level_authoring._save(record, document, blobs)
    _, _, saved_blobs, saved_world = api.level_authoring._load(level_asset_id)
    saved = _actor(saved_world, actor_id)
    if saved != actor:
        raise RuntimeError("The actor changed during publication. Inspect the level before retrying.")
    if enabled:
        _rest_mesh(saved, saved_blobs)
    return dict(level_asset_id=level_asset_id, actor_id=actor_id, enabled=enabled, changed=before != actor,
                water=(saved.get("collider") or {}).get("water"),
                surface=saved.get("wave_surface"), triangles=2*divisions*divisions if enabled else 0,
                verified=True, verification="saved_collider_and_rest_mesh" if enabled else "restored_actor")


def sample_wave_surface(api, level_asset_id, actor_id, *, u=.5, v=.5, time_seconds=0.):
    """Read the indexed rest mesh and interpolate its moving contact triangle at (u,v)."""
    u, v, seconds = _numbers((u, v, time_seconds), 3, "UV and time")
    if not (0. <= u <= 1. and 0. <= v <= 1.) or seconds < 0:
        raise ValueError("Choose UV coordinates in [0, 1] and a nonnegative time in seconds.")
    _, _, blobs, world = api.level_authoring._load(level_asset_id)
    actor = _actor(world, actor_id)
    _check_target(actor)
    _, data = _rest_mesh(actor, blobs)
    position, scale, yaw = _frame(actor)
    n = actor["wave_surface"]["divisions"]
    vertex_count, triangle_count = _HEADER.unpack_from(data)[3:5]
    if vertex_count != (n+1)**2 or triangle_count != 2*n*n:
        raise ValueError("The cooked triangle grid no longer matches the actor's wave divisions.")
    ix, iz = min(int(u*n), n-1), min(int(v*n), n-1)
    s, t = u*n-ix, v*n-iz
    second = s+t > 1.
    weights = (1-t, 1-s, s+t-1.) if second else (1.-s-t, t, s)
    face = 2*(iz*n+ix) + int(second)
    indices = struct.unpack_from("<3I", data, _HEADER.size+12*(vertex_count+face))
    wave = actor["collider"]["terrain_wave"]
    dx, dz = wave["direction"]
    k = math.tau / (wave["wavelength"] * math.hypot(dx, dz))
    shift = math.tau * (wave["phase"]/360. - (seconds % wave["period"])/wave["period"])
    c, sn = math.cos(yaw), math.sin(yaw)
    points = []
    for index in indices:
        x, y, z = struct.unpack_from("<3f", data, _HEADER.size+12*index)
        y += wave["amplitude"] * math.sin(k * (dx*x + dz*z) + shift)
        x, y, z = x*scale[0], y*scale[1], z*scale[2]
        points.append((x*c + z*sn, y, z*c - x*sn))
    point = [origin + sum(w*x for w, x in zip(weights, axis)) for origin, axis in zip(position, zip(*points))]
    ab, ac = ([b-a for a, b in zip(points[0], other)] for other in points[1:])
    normal = [ab[i]*ac[j]-ab[j]*ac[i] for i, j in ((1, 2), (2, 0), (0, 1))]
    length = math.hypot(*normal)
    if not length:
        raise ValueError("The selected wave triangle has no area.")
    return dict(position=point, height=point[1], normal=[x/length for x in normal],
                triangle=face, uv=[u, v], time_seconds=seconds)
