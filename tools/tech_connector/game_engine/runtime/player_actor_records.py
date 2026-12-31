"""Write attachments and actors for the player."""

from __future__ import annotations

import math
from typing import Any, Mapping

from .player_record_values import (
    _encode,
    _flag,
    _number,
    _real,
    _vector,
    stable_runtime_asset_id,
)


def _attachment_records(entities: list[dict[str, Any]]) -> list[str]:
    names = {str(item.get("name") or item.get("id") or "Entity") for item in entities}
    attachments: dict[str, tuple[str, list[float], list[float], bool]] = {}
    for entity in entities:
        raw_attachment = entity.get("attachment")
        # Saved character surfaces share a skeleton, but their mesh transforms
        # also need to follow the owner during movement and respawn.
        if raw_attachment is None and entity.get("role") == "character_surface_component" and entity.get("owner"):
            raw_attachment = {"parent": entity["owner"]}
        if raw_attachment is None:
            continue
        if not isinstance(raw_attachment, Mapping):
            raise ValueError("Runtime attachment must be an object.")
        attachment = dict(raw_attachment)
        child = str(entity.get("name") or entity.get("id") or "Entity")
        parent = str(attachment.get("parent") or "").strip()
        if not parent or parent not in names:
            raise ValueError(f"Runtime attachment for {child!r} references an unknown parent: {parent!r}")
        if parent == child:
            raise ValueError(f"Runtime attachment cannot parent {child!r} to itself.")
        position = _vector(
            attachment.get("position_offset", attachment.get("offset")), 3, (0.0, 0.0, 0.0),
        )
        rotation = _vector(attachment.get("rotation_offset"), 3, (0.0, 0.0, 0.0))
        if not all(math.isfinite(float(value)) for value in (*position, *rotation)):
            raise ValueError(f"Runtime attachment for {child!r} contains non-finite offsets.")
        attachments[child] = (
            parent, [float(value) for value in position], [float(value) for value in rotation],
            bool(attachment.get("inherit_rotation", True)),
        )
    for child in attachments:
        visited: set[str] = set()
        current = child
        while current in attachments:
            if current in visited:
                raise ValueError(f"Runtime attachment hierarchy contains a cycle at {child!r}.")
            visited.add(current)
            current = attachments[current][0]
            if len(visited) > 128:
                raise ValueError("Runtime attachment hierarchy exceeds 128 levels.")
    return [
        "\t".join((
            "ATTACH", _encode(child), _encode(parent),
            *(_number(value) for value in position), *(_number(value) for value in rotation),
            _flag(inherit_rotation),
        ))
        for child, (parent, position, rotation, inherit_rotation) in sorted(
            attachments.items(), key=lambda row: row[0].casefold(),
        )
    ]


def _terrain_wave_fields(collider: Mapping[str, Any]) -> tuple[str, ...]:
    """Append optional wave parameters without changing existing collider records."""
    if "terrain_wave" not in collider:
        return ()
    wave = collider["terrain_wave"]
    if not isinstance(wave, Mapping) or set(wave) - {"amplitude", "wavelength", "period", "direction", "phase", "surface_grid"}:
        raise ValueError("terrain_wave expects amplitude, wavelength, period, optional XZ direction and phase.")
    if (collider.get("shape") != "triangle_mesh" or not collider.get("collision_asset")
            or collider.get("trigger") or any(_vector(collider.get("center_offset"), 3, (0, 0, 0)))):
        raise ValueError("terrain_wave requires a cooked, centered, non-trigger triangle mesh.")
    direction = wave.get("direction", (1, 0))
    if not isinstance(direction, (tuple, list)) or len(direction) != 2:
        raise ValueError("terrain_wave direction must have two XZ components.")
    values = (wave.get("amplitude"), wave.get("wavelength"), wave.get("period"), *direction, wave.get("phase", 0))
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        raise ValueError("terrain_wave parameters must be finite numbers.")
    length = math.hypot(*direction)
    if min(values[:3]) <= 0 or not 0 < length < math.inf:
        raise ValueError("terrain_wave requires positive amplitude, wavelength and period and a nonzero direction.")
    grid = wave.get("surface_grid", False)
    if type(grid) is not bool:
        raise ValueError("terrain_wave.surface_grid requires a Boolean.")
    return tuple(map(_real, values)) + (("1",) if grid else ())


# Name, default, minimum, maximum, exclusive lower limit. Keep the patch schema,
# saved-level UI and runtime cooker on the same units and ranges.
_WATER_SCALARS = {
    "density": (1000., 0., 50000., True),
    "depth": (4., 0., 1e5, True),
    "drag": (1., 0., 10., False),
    "angular_damping": (2., 0., 100., False),
    "wake_strength": (.35, 0., 1., False),
}
_FLOW_LIMIT = 1000.


def water_schema() -> dict[str, Any]:
    properties = {
        key: {"type": "number", "default": default, "maximum": high,
              "exclusiveMinimum" if positive else "minimum": low}
        for key, (default, low, high, positive) in _WATER_SCALARS.items()
    }
    properties["flow"] = {
        "type": "array", "default": [0., 0.], "minItems": 2, "maxItems": 2,
        "items": {"type": "number", "minimum": -_FLOW_LIMIT, "maximum": _FLOW_LIMIT},
        "description": "Current along world X and Z in metres per second.",
    }
    return {"type": "object", "properties": properties, "additionalProperties": False,
            "description": "Replace solid contact on a static horizontal wave grid with a buoyant volume. "
                           "Density in kg/m³, depth in metres, angular damping per second. "
                           "Omit for solid waves."}


def water_settings(values: Mapping[str, Any]) -> dict[str, Any]:
    """Validate artist input before any collision data is changed."""
    if not isinstance(values, Mapping) or any(k not in _WATER_SCALARS and k != "flow" for k in values):
        raise ValueError("Water accepts density, depth, drag, angular_damping, flow and wake_strength.")
    settings = {}
    for key, (default, low, high, positive) in _WATER_SCALARS.items():
        value = values.get(key, default)
        if (type(value) not in (int, float) or not low <= value <= high or (positive and value == low)):
            relation = "above" if positive else "at least"
            raise ValueError(f"Water {key} must be {relation} {low:g} and at most {high:g}.")
        settings[key] = float(value)
    flow = values.get("flow", [0., 0.])
    if (not isinstance(flow, (list, tuple)) or len(flow) != 2 or
            any(type(v) not in (int, float) or not -_FLOW_LIMIT <= v <= _FLOW_LIMIT for v in flow)):
        raise ValueError(f"Water flow requires world X and Z speeds from -{_FLOW_LIMIT:g} to {_FLOW_LIMIT:g} m/s.")
    settings["flow"] = list(map(float, flow))
    return settings


def water_record(entity: Mapping[str, Any]) -> str:
    """A separate opt-in record leaves existing terrain, solids and triggers intact."""
    name = entity.get("name") or entity.get("id") or "Entity"
    collider = entity["collider"]
    wave = collider.get("terrain_wave")
    if not isinstance(wave, Mapping) or not wave.get("surface_grid"):
        raise ValueError(f"Water on {name} requires a wave grid. Create it with set_wave_surface first.")
    _terrain_wave_fields(collider)
    transform = entity.get("transform") or {}
    pitch, _, roll = _vector(transform.get("rotation"), 3, (0., 0., 0.))
    scale = _vector(transform.get("scale"), 3, (1., 1., 1.))
    render = entity.get("render") or {}
    if (pitch or roll or any(not math.isfinite(s) or s <= 0 for s in scale)
            or render.get("mesh", "builtin:cube") != "builtin:cube" or render.get("skin_binding")
            or "mesh_deformers" in entity
            or entity.get("rigid_body") or entity.get("attachment") or entity.get("navigation_obstacle")
            or "ground_response" in collider):
        raise ValueError(f"Water on {name} needs a static horizontal grid with zero pitch and roll, "
                         "positive scale and no rig, deformer, attachment, obstacle or ground response.")
    water = water_settings(collider["water"])
    values = (water["density"], water["depth"], water["drag"], water["angular_damping"],
              *water["flow"], water["wake_strength"])
    return "\t".join(("WATER_V1", _encode(name), *map(_real, values)))


def _mask_record(program):
    return "\t".join(_number(n) for instruction in program for n in instruction)


def _render_records(name: str, render: Mapping, layer: Mapping | None = None,
                    shader_table: dict[str | tuple[str, str], int] | None = None, *,
                    kernel_source: str | None = None, prepared: Mapping[str, str] | None = None) -> list[str]:
    records = []
    mesh = str(render.get("mesh") or "builtin:cube")
    material = str(render.get("material") or "builtin:default_pbr")
    base = _vector(render.get("base_color"), 3, (0.18, 0.62, 0.82))
    texture_ids = [stable_runtime_asset_id("texture", str(render.get(key))) if render.get(key) else "" for key in (
        "base_color_texture", "normal_texture", "roughness_texture", "metallic_texture", "emission_texture",
    )]
    subsurface_color = _vector(render.get("subsurface_color"), 3, (1.0, 0.61, 0.53))
    records.append("\t".join((
        "LAYER_RENDER_V1" if layer else "RENDER", _encode(name), stable_runtime_asset_id("mesh", mesh), stable_runtime_asset_id("material", material),
        *map(_number, base), _number(render.get("metallic", 0.0)), _number(render.get("roughness", 0.45)), _flag(render.get("casts_shadow", True)), *texture_ids,
        _encode(str(render.get("skin_binding") or "")),
        _encode(str(render.get("shading_model") or "pbr")),
        _number(render.get("subsurface_weight", 0.0)), *map(_number, subsurface_color),
        _number(render.get("clear_coat", 0.0)),
        _number(render.get("clear_coat_roughness", 0.1)),
        _number(render.get("sheen", 0.0)), _number(render.get("anisotropy", 0.0)),
        _number(render.get("transmission", 0.0)), _number(render.get("ior", 1.5)),
        _number(render.get("pupil_radius", 0.34)), _number(render.get("limbus_strength", 0.0)),
        _number(render.get("iris_parallax", 0.0)), _number(render.get("caustic_strength", 0.0)),
        _number(render.get("micro_normal_strength", 0.0)),
        _number(render.get("detail_normal_strength", 0.0)),
        _encode(str(render.get("surface_role") or "")),
        _number(render.get("maximum_draw_distance", 0.0)),
        _flag(render.get("hide_inside_camera_owner", False)),
        stable_runtime_asset_id("texture", str(render.get("wrinkle_forehead_texture"))) if render.get("wrinkle_forehead_texture") else "",
        stable_runtime_asset_id("texture", str(render.get("wrinkle_eye_texture"))) if render.get("wrinkle_eye_texture") else "",
        stable_runtime_asset_id("texture", str(render.get("wrinkle_mouth_texture"))) if render.get("wrinkle_mouth_texture") else "",
        _number(render.get("pupil_min_radius", 0.16)),
        _number(render.get("pupil_max_radius", 0.58)),
        _number(render.get("pupil_adaptation_speed", 2.5)),
        _number(render.get("skin_primary_specular", 0.0)),
        _number(render.get("skin_secondary_specular", 0.0)),
        _number(render.get("skin_secondary_roughness", 0.24)),
        _encode(str(render.get("character_surface_quality") or "")),
        _encode(str(render.get("character_surface_fallback") or "")),
        str(max(0, int(render.get("character_texture_limit", 0) or 0))),
        _number(render.get("minimum_draw_distance", 0.0)),
    )))
    if layer or "emissive_radiance" in render:
        radiance = _vector(render.get("emissive_radiance"), 3, (0., 0., 0.))
        records[-1] += "\t" + "\t".join(map(_number, radiance))
    if layer:
        records[-1] += "\t" + _mask_record(layer["mask"])
        if "shader" in layer or kernel_source:
            from ..rendering.material_shader import compile_layer, compile_mask

            custom = "shader" in layer
            source = layer["shader"] if custom else kernel_source
            key = source if custom else ("mask", source)
            if shader_table is not None and key in shader_table:
                records.append("\t".join(("LAYER_SHADER_REF_V1", _encode(name), str(shader_table[key]))))
            else:
                if custom:
                    code, inputs = compile_layer(source)
                else:
                    code = prepared[source] if prepared and source in prepared else compile_mask(source)
                    inputs = ()
                if code:
                    if shader_table is not None:
                        shader_table[key] = len(shader_table)
                    tag = "LAYER_SHADER_V1" if custom else "LAYER_KERNEL_V1"
                    records.append("\t".join((tag, _encode(name), _flag("seconds" in inputs),
                                              _flag("volume" in inputs), code)))
        if layer.get("mask_animation"):
            from ..rendering.material_animation import clip_records

            records.extend(clip_records(_encode(name), layer["mask_animation"], "LAYER_MASK_KEYS"))
        state = layer.get("state")
        if state:
            records.append("\t".join((
                "LAYER_STATE_V1", _encode(name), str(state["resolution"]),
                _number(state["decay"]), *map(_number, state["flow"]),
                str(len(state["program"])), _mask_record(state["program"]),
                *map(_number, state["initial"]),
            )))
    if "surface_detail" in render:
        from ..rendering.surface_authoring import surface_fields, surface_record_type

        fields = surface_fields(render["surface_detail"])
        version = surface_record_type(render["surface_detail"].get("family", "plain"))
        records.append("\t".join(("LAYER_"+version if layer else version, _encode(name), *map(_number, fields))))
    if "material_animation" in render:
        from ..rendering.material_animation import keyframe_records

        records.extend(("LAYER_" if layer else "") + row for row in keyframe_records(_encode(name), render))
    return records


def _entity_records(entity: dict[str, Any], assets: list[dict[str, str]], warnings: list[str],
                    shader_table: dict[str | tuple[str, str], int] | None = None, *,
                    mask_kernels: bool = True) -> list[str]:
    name = str(entity.get("name") or entity.get("id") or "Entity")
    transform = dict(entity.get("transform") or {})
    position = _vector(transform.get("position"), 3, (0.0, 0.0, 0.0))
    rotation = _vector(transform.get("rotation"), 3, (0.0, 0.0, 0.0))
    scale = _vector(transform.get("scale"), 3, (1.0, 1.0, 1.0))
    records = ["ENTITY\t" + _encode(name)]
    role = str(entity.get("role") or "")
    if role:
        records.append("\t".join(("ROLE", _encode(name), _encode(role))))
    records.append("\t".join((
        "TRANSFORM", _encode(name), *map(_real, position), *map(_number, rotation + scale),
    )))
    render = dict(entity.get("render") or {})
    if render:
        records.extend(_render_records(name, render))
        layers = render.get("material_layers", ())
        if layers:
            sources, prepared = [None] * len(layers), None
            if mask_kernels:
                from ..rendering.material_shader import mask_shader_body, prepare_mask_kernels

                sources = [
                    None if "shader" in layer else mask_shader_body(
                        layer["mask"], layer["surface"].get("surface_detail"))
                    for layer in layers
                ]
                prepared = prepare_mask_kernels(
                    body for body in sources if body and (not shader_table or ("mask", body) not in shader_table))
            for layer, source in zip(layers, sources):
                records.extend(_render_records(name, layer["surface"], layer, shader_table,
                                               kernel_source=source, prepared=prepared))
    groom_simulation = dict(entity.get("groom_simulation") or {})
    if groom_simulation:
        records.append("\t".join((
            "GROOMSIM", _encode(name),
            _encode(str(groom_simulation.get("solver") or "angular_spring")),
            _number(groom_simulation.get("bend_stiffness", 0.12)),
            _number(groom_simulation.get("damping", 0.12)),
            _number(groom_simulation.get("gravity_scale", 0.12)),
            _number(groom_simulation.get("maximum_displacement", 0.18)),
            _number(groom_simulation.get("collision_radius", 0.08)),
            _flag(groom_simulation.get("enabled", True)),
            *map(_real, _vector(groom_simulation.get("representative_tip"), 3, (0.0, 0.0, 0.0))),
        )))
        collision_spheres = list(groom_simulation.get("collision_spheres") or ())
        if len(collision_spheres) > 16:
            raise ValueError(f"Runtime Groom {name!r} supports at most 16 collision spheres.")
        for raw_sphere in collision_spheres:
            sphere = dict(raw_sphere or {})
            center = _vector(sphere.get("center"), 3, (0.0, 0.0, 0.0))
            radius = float(sphere.get("radius", 0.08))
            if not math.isfinite(radius) or not 0.001 <= radius <= 2.0:
                raise ValueError(f"Runtime Groom {name!r} has an invalid collision-sphere radius.")
            records.append("\t".join((
                "GROOMCOLLIDER", _encode(name), _encode(str(sphere.get("joint_id") or "")),
                *map(_real, center), _real(radius),
            )))
        collision_sdfs = list(groom_simulation.get("collision_sdfs") or ())
        if len(collision_sdfs) > 4:
            raise ValueError(f"Runtime Groom {name!r} supports at most 4 collision SDFs.")
        for raw_sdf in collision_sdfs:
            sdf = dict(raw_sdf or {})
            source = str(sdf.get("source") or "").strip()
            center = _vector(sdf.get("center"), 3, (0.0, 0.0, 0.0))
            half_extents = _vector(sdf.get("half_extents"), 3, (0.25, 0.25, 0.25))
            dimensions = tuple(int(value) for value in sdf.get("dimensions") or ())
            if not source or len(dimensions) != 3 or any(value < 2 or value > 32 for value in dimensions):
                raise ValueError(f"Runtime Groom {name!r} has an invalid collision SDF.")
            if math.prod(dimensions) > 32_768 or any(
                not math.isfinite(value) or not 0.001 <= value <= 10.0 for value in half_extents
            ):
                raise ValueError(f"Runtime Groom {name!r} has an invalid collision SDF extent or size.")
            records.append("\t".join((
                "GROOMSDF", _encode(name), _encode(str(sdf.get("joint_id") or "")), _encode(source),
                *map(_real, center), *map(_real, half_extents), *map(str, dimensions),
            )))
    rigid = dict(entity.get("rigid_body") or {})
    if rigid:
        velocity = _vector(rigid.get("velocity"), 3, (0.0, 0.0, 0.0))
        angular_velocity = _vector(rigid.get("angular_velocity"), 3, (0.0, 0.0, 0.0))
        records.append("\t".join((
            "RIGID", _encode(name), *map(_real, velocity), _real(rigid.get("mass", 1.0)),
            _number(rigid.get("restitution", 0.2)), _flag(rigid.get("dynamic", True)),
            *map(_real, angular_velocity), _number(rigid.get("linear_damping", 0.01)),
            _number(rigid.get("angular_damping", 0.05)), _number(rigid.get("gravity_scale", 1.0)),
            _flag(rigid.get("kinematic", False)), _flag(rigid.get("continuous_collision", False)),
            *map(_real, _vector(rigid.get("inertia_diagonal"), 3, (1.0, 1.0, 1.0))),
            _flag(rigid.get("allow_sleep", True)), _flag(rigid.get("start_sleeping", False)),
        )))
        if "shuttle" in rigid:
            trip = rigid["shuttle"]
            surface = entity.get("collider") or {}
            if (not rigid.get("kinematic") or not surface or surface.get("trigger")
                    or surface.get("shape", "box") != "box" or entity.get("navigation_obstacle")):
                raise ValueError(f"{name} needs a kinematic walkable box for shuttle motion.")
            if not isinstance(trip, Mapping) or set(trip) != {"offset", "travel_seconds", "dwell_seconds"}:
                raise ValueError(f"Set offset, travel_seconds and dwell_seconds on {name}'s shuttle.")
            offset = _vector(trip["offset"], 3, (0., 0., 0.))
            travel = float(trip["travel_seconds"])
            dwell = float(trip["dwell_seconds"])
            if (not all(math.isfinite(x) for x in (*offset, travel, dwell)) or not any(offset)
                    or min(travel, dwell) <= 0):
                raise ValueError(f"{name} needs a nonzero shuttle offset and positive travel and dwell times.")
            records.append("\t".join(("SHUTTLE", _encode(name), *map(_real, offset),
                                      _real(travel), _real(dwell))))
    collider = dict(entity.get("collider") or {})
    if collider:
        wave = collider.get("terrain_wave")
        if isinstance(wave, Mapping):
            mesh = render.get("mesh") or "builtin:cube"
            if render.get("skin_binding") or mesh == "builtin:sphere" or "mesh_deformers" in entity:
                raise ValueError(f"{name} needs a static wave surface, without skinning or other deformers.")
            if wave.get("surface_grid") and mesh != "builtin:cube":
                raise ValueError(f"{name} needs a generated wave grid. Detach the wave before replacing its mesh.")
        extents = _vector(collider.get("half_extents"), 3, (0.5, 0.5, 0.5))
        collision_source = str(collider.get("collision_asset") or "")
        records.append("\t".join((
            "COLLIDER", _encode(name), *map(_real, extents), _flag(collider.get("trigger", False)),
            _encode(str(collider.get("shape") or "box")), _real(collider.get("radius", 0.5)),
            _real(collider.get("half_height", 0.5)), str(max(0, int(collider.get("layer", 1)))),
            str(max(0, int(collider.get("mask", 0xFFFFFFFF)))), _number(collider.get("friction", 0.5)),
            _number(collider.get("restitution", 0.2)),
            stable_runtime_asset_id("collision", collision_source) if collision_source else "",
            _flag(collider.get("world_up", False)),
            *map(_real, _vector(collider.get("center_offset"), 3, (0.0, 0.0, 0.0))),
            *_terrain_wave_fields(collider),
        )))
        if "water" in collider:
            records.append(water_record(entity))
        if "ground_response" in collider:
            from .ground_response import normalize_ground_response, require_ground_collider
            require_ground_collider(entity)
            if collider["ground_response"] is None:
                raise ValueError(f"Choose a ground response on {name} or omit the setting.")
            response = normalize_ground_response(collider["ground_response"])
            if response["kind"] != "dry":
                records.append("\t".join((
                    "GROUNDRESPONSE", _encode(name), response["kind"], _real(response["grip"]),
                    _real(response["depth_m"]), _real(response["opacity"]), _real(response["lifetime"]),
                    _real(response["transfer_m"]), *map(_real, response["color"]),
                )))
    particle = dict(entity.get("particle_physics") or {})
    if particle:
        records.append("\t".join((
            "PARTICLE", _encode(name), _real(particle.get("radius_meters", 1.0e-9)),
            _real(particle.get("charge_coulombs", 0.0)), _real(particle.get("lennard_jones_epsilon_joules", 0.0)),
            _real(particle.get("lennard_jones_sigma_meters", 1.0e-9)),
            _real(particle.get("rest_density_kg_per_m3", 1000.0)),
            _real(particle.get("viscosity_pascal_seconds", 0.001)),
            _real(particle.get("pressure_stiffness", 2000.0)), _flag(particle.get("thermal_motion", True)), "0",
        )))
    camera = dict(entity.get("camera") or {})
    if camera:
        look_at = _vector(camera.get("look_at"), 3, (0.0, 1.0, 0.0))
        records.append("\t".join(("CAMERA", _encode(name), _number(camera.get("field_of_view", 55.0)), _number(camera.get("near_plane", 0.05)), _number(camera.get("far_plane", 5000.0)), _flag(camera.get("active", True)), *map(_real, look_at))))
    light = dict(entity.get("light") or {})
    if light:
        light_type = str(light.get("type") or "directional").strip().casefold()
        if light_type not in {"directional", "point", "spot"}:
            raise ValueError(f"Runtime light {name!r} type must be directional, point, or spot.")
        direction = _vector(light.get("direction"), 3, (-0.4, -1.0, -0.25))
        color = _vector(light.get("color"), 3, (1.0, 0.95, 0.85))
        intensity = float(light.get("intensity", 4.0))
        light_range = float(light.get("range", 10.0))
        outer_cone = float(light.get("outer_cone_degrees", light.get("cone_degrees", 36.0)))
        inner_cone = float(light.get("inner_cone_degrees", max(0.0, outer_cone * 0.67)))
        if not math.isfinite(intensity) or not 0.0 <= intensity <= 100_000.0:
            raise ValueError(f"Runtime light {name!r} intensity must be between 0 and 100000.")
        if not math.isfinite(light_range) or not 0.01 <= light_range <= 100_000.0:
            raise ValueError(f"Runtime light {name!r} range must be between 0.01 and 100000.")
        if (not math.isfinite(inner_cone) or not math.isfinite(outer_cone) or
                not 0.0 <= inner_cone <= outer_cone <= 179.0):
            raise ValueError(f"Runtime light {name!r} cone angles must satisfy 0 <= inner <= outer <= 179.")
        records.append("\t".join((
            "LIGHT", _encode(name), *map(_number, direction + color), _number(intensity),
            _flag(light.get("casts_shadow", True)),
            _number(light.get("angular_radius_degrees", 0.266)), light_type,
            _number(light_range), _number(inner_cone), _number(outer_cone),
            _flag(light.get("enabled", True)),
        )))
    probe = dict(entity.get("reflection_probe") or {})
    if probe:
        source = str(probe.get("environment_texture") or "")
        extents = _vector(probe.get("half_extents"), 3, (5.0, 5.0, 5.0))
        records.append("\t".join((
            "PROBE", _encode(name), stable_runtime_asset_id("texture", source) if source else "",
            *map(_number, extents), _number(probe.get("intensity", 1.0)), str(int(probe.get("priority", 0))),
        )))
    return records
