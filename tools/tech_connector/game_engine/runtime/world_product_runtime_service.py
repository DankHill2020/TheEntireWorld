"""Deterministic runtime semantics for portable world-product assets."""

from __future__ import annotations

from copy import deepcopy
import math
import random
from typing import Any, Mapping


def execute_world_product(type_id: str, properties: Mapping[str, Any], context: Mapping[str, Any] | None = None) -> dict[str, Any]:
    values = deepcopy(dict(properties or {})); runtime = deepcopy(dict(context or {}))
    handlers = {
        "tc.level_instance": _level_instance, "tc.world_template": _world_template,
        "tc.spline_asset": _spline, "tc.landscape_layer": _landscape_layer,
        "tc.landscape_material_layer": _landscape_material, "tc.water_body": _water,
        "tc.sky_atmosphere_profile": _sky, "tc.navigation_query_filter": _navigation_filter,
        "tc.navigation_link_set": _navigation_links, "tc.spawn_set": _spawn_set,
        "tc.streaming_source_profile": _streaming_source, "tc.world_data_registry": _registry,
        "tc.procedural_content_rule_set": _procedural_rules,
        "tc.terrain": _terrain, "tc.foliage_type": _foliage, "tc.biome": _biome,
        "tc.navigation_mesh": _navigation_mesh, "tc.lighting_scenario": _lighting,
        "tc.data_layer": _data_layer, "tc.hlod_layer": _hlod,
        "tc.world_partition": _world_partition,
    }
    handler = handlers.get(str(type_id).casefold())
    if handler is None: raise ValueError(f"No portable world runtime is registered for {type_id}.")
    return handler(values, runtime)


def _receipt(type_id: str, status: str, runtime: Mapping[str, Any], **extra: Any) -> dict[str, Any]:
    return {"schema": "tech_connector.world_product_execution.v1", "type_id": type_id,
            "status": status, "runtime_state": deepcopy(dict(runtime)), **extra}


def _vec3(value: Any) -> list[float]:
    row = list(value or (0.0, 0.0, 0.0)); row.extend([0.0] * (3 - len(row)))
    return [float(row[0]), float(row[1]), float(row[2])]


def _terrain(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    preview = dict(runtime.pop("generated_preview", {}) or {}); width = int(preview.get("width", 0)); depth = int(preview.get("depth", 0)); heights = [float(value) for value in preview.get("heights") or ()]
    uv = list(runtime.get("uv") or (0.5, 0.5)); x = max(0, min(width - 1, int(round(float(uv[0]) * max(0, width - 1))))) if width else 0; z = max(0, min(depth - 1, int(round(float(uv[1]) * max(0, depth - 1))))) if depth else 0
    index = z * width + x if heights else -1; height = heights[index] if 0 <= index < len(heights) else 0.0
    step_x = float(preview.get("cell_size", values.get("cell_size", 100.0)))
    step_z = float(preview.get("cell_size_z", step_x))
    origin = _vec3(preview.get("origin"))
    sample = {"uv": [float(uv[0]), float(uv[1])], "grid": [x, z], "height": height,
              "world_position": [origin[0] + x * step_x, origin[1] + height, origin[2] + z * step_z]}
    return _receipt("tc.terrain", "succeeded" if heights else "failed", runtime, sample=sample, resolution=[width, depth], collision_enabled=bool(dict(values.get("collision") or {}).get("enabled", True)), navigation_enabled=bool(dict(values.get("navigation") or {}).get("affects_navigation", True)))


def _foliage(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    slope = float(runtime.get("slope", 0.0)); elevation = float(runtime.get("elevation", 0.0)); moisture = float(runtime.get("moisture", 0.5)); temperature = float(runtime.get("temperature", 0.5))
    def inside(key: str, value: float, fallback: tuple[float, float]) -> bool:
        lo, hi = [float(item) for item in list(values.get(key) or fallback)[:2]]; return lo <= value <= hi
    accepted = inside("slope_range", slope, (0, 90)) and inside("elevation_range", elevation, (-math.inf, math.inf)) and inside("moisture_range", moisture, (0, 1)) and inside("temperature_range", temperature, (0, 1))
    rng = random.Random(int(runtime.get("seed", 0))); scale = list(values.get("scale_range") or (1.0, 1.0)); yaw = list(values.get("yaw_range") or (0.0, 360.0))
    instance = {"mesh_asset_id": str(values.get("mesh_asset_id") or ""), "scale": rng.uniform(float(scale[0]), float(scale[1])), "yaw": rng.uniform(float(yaw[0]), float(yaw[1])), "align_to_normal": bool(values.get("align_to_normal", True))} if accepted else None
    return _receipt("tc.foliage_type", "succeeded", runtime, accepted=accepted, instance=instance, minimum_spacing=float(values.get("minimum_spacing", 0.0)))


def _biome(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    preview = dict(runtime.pop("generated_preview", {}) or {}); instances = [deepcopy(dict(row)) for row in preview.get("instances") or () if isinstance(row, Mapping)]; maximum = max(0, int(runtime.get("maximum_instances", len(instances))))
    return _receipt("tc.biome", "succeeded", runtime, instance_count=len(instances), instances=instances[:maximum], metadata=deepcopy(dict(preview.get("metadata") or {})), seed=int(values.get("seed", 0)))


def _navigation_mesh(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    from tech_connector.game_engine.assets.world_asset_service import query_navigation_path
    start = tuple(float(value) for value in list(runtime.get("start") or (0.0, 0.0))[:2]); goal = tuple(float(value) for value in list(runtime.get("goal") or (1.0, 1.0))[:2]); extent = tuple(float(value) for value in list(runtime.get("extent") or (10000.0, 10000.0))[:2])
    query = query_navigation_path(values, start=start, goal=goal, agent_name=str(runtime.get("agent_name") or ""), extent=extent)
    return _receipt("tc.navigation_mesh", "succeeded" if query.get("status") == "success" else str(query.get("status") or "failed"), runtime, query=query)


def _lighting(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    environment = deepcopy(dict(values.get("environment") or {})); environment["intensity"] = float(environment.get("intensity", 1.0)) * float(runtime.get("intensity_multiplier", 1.0)); environment["rotation"] = (float(environment.get("rotation", 0.0)) + float(runtime.get("rotation_offset", 0.0))) % 360.0
    return _receipt("tc.lighting_scenario", "succeeded", runtime, mode=str(values.get("mode") or "hybrid"), global_illumination=str(values.get("global_illumination") or "dynamic"), environment=environment, virtual_shadow_maps=bool(values.get("virtual_shadow_maps", True)), volumetric_samples=bool(values.get("volumetric_samples", True)))


def _data_layer(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    state = str(runtime.get("requested_state") or values.get("initial_state") or "loaded"); valid = state in {"unloaded", "loaded", "activated"}
    return _receipt("tc.data_layer", "succeeded" if valid else "failed", runtime, state=state, asset_ids=list(map(str, values.get("asset_ids") or ())), actor_paths=list(map(str, values.get("actor_paths") or ())), priority=int(dict(values.get("runtime_rules") or {}).get("priority", 0)))


def _hlod(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    distance = max(0.0, float(runtime.get("distance", 0.0))); transition = max(0.0, float(values.get("transition_distance", 50000.0))); using_hlod = distance >= transition
    return _receipt("tc.hlod_layer", "succeeded", runtime, representation="hlod" if using_hlod else "source", method=str(values.get("method") or "merged_mesh"), distance=distance, transition_distance=transition, reduction_ratio=float(values.get("reduction_ratio", 0.25)), generate_collision=bool(values.get("generate_collision", False)))


def _world_partition(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    cell_size = max(1e-9, float(values.get("cell_size", 12800.0))); loading_range = max(0.0, float(values.get("loading_range", 76800.0))); sources = [dict(row) for row in runtime.get("sources") or () if isinstance(row, Mapping)]; cells = set()
    radius = int(math.ceil(loading_range / cell_size))
    for source in sources:
        position = _vec3(source.get("position")); cx, cz = int(math.floor(position[0] / cell_size)), int(math.floor(position[2] / cell_size))
        for dz in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                if math.hypot(dx * cell_size, dz * cell_size) <= loading_range: cells.add((cx + dx, cz + dz))
    maximum = int(dict(values.get("budgets") or {}).get("maximum_loaded_cells", len(cells) or 1)); selected = sorted(cells)[:maximum]
    return _receipt("tc.world_partition", "succeeded", runtime, requested_cell_count=len(cells), resident_cells=[f"{x}:{z}" for x, z in selected], budget_limited=len(cells) > maximum, maximum_loaded_cells=maximum, source_level_id=str(values.get("source_level_id") or ""))


def _level_instance(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    instance = {"level_asset_id": str(values.get("level_asset_id") or ""),
                "transform": deepcopy(dict(values.get("transform") or {})),
                "data_layer_ids": list(map(str, values.get("data_layer_ids") or ())),
                "packed": bool(values.get("packed", False)),
                "instance_id": str(runtime.get("instance_id") or "level_instance")}
    runtime.setdefault("level_instances", []).append(deepcopy(instance))
    return _receipt("tc.level_instance", "succeeded", runtime, instance=instance)


def _world_template(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    plan = {"root_level_asset_id": str(values.get("root_level_asset_id") or ""),
            "asset_ids": list(map(str, values.get("default_asset_ids") or ())),
            "rules": deepcopy(dict(values.get("rules") or {})),
            "world_name": str(runtime.get("world_name") or "NewWorld")}
    runtime["world_plan"] = deepcopy(plan)
    return _receipt("tc.world_template", "succeeded", runtime, creation_plan=plan)


def _spline(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    points = [_vec3(dict(row).get("position")) for row in values.get("points") or () if isinstance(row, Mapping)]
    segments = list(zip(points, points[1:]))
    if bool(values.get("closed")) and len(points) > 2: segments.append((points[-1], points[0]))
    lengths = [math.dist(first, second) for first, second in segments]; total = sum(lengths)
    distance = min(total, max(0.0, float(runtime.get("distance", total * float(runtime.get("alpha", 0.0))))))
    sample = points[0] if points else [0.0, 0.0, 0.0]; tangent = [0.0, 0.0, 0.0]; cursor = 0.0
    for index, ((first, second), length) in enumerate(zip(segments, lengths)):
        if distance <= cursor + length or index == len(segments) - 1:
            alpha = 0.0 if length <= 1.0e-9 else (distance - cursor) / length
            sample = [a + (b - a) * alpha for a, b in zip(first, second)]
            tangent = [0.0] * 3 if length <= 1.0e-9 else [(b - a) / length for a, b in zip(first, second)]
            break
        cursor += length
    runtime["spline_sample"] = {"position": sample, "tangent": tangent}
    return _receipt("tc.spline_asset", "succeeded" if len(points) >= 2 else "failed", runtime,
                    position=sample, tangent=tangent, length=total, segment_count=len(segments))


def _landscape_layer(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    data = dict(values.get("data") or {}); samples = list(map(float, data.get("samples") or ()))
    index = max(0, min(len(samples) - 1, int(runtime.get("sample_index", 0)))) if samples else 0
    value = samples[index] if samples else float(data.get("default", 0.0))
    return _receipt("tc.landscape_layer", "succeeded", runtime, layer_type=str(values.get("layer_type") or "height"),
                    blend_mode=str(values.get("blend_mode") or "add"), value=value, sample_count=len(samples))


def _landscape_material(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    surface = {"material_asset_id": str(values.get("material_asset_id") or ""),
               "physical_material_asset_id": str(values.get("physical_material_asset_id") or ""),
               "mapping": deepcopy(dict(values.get("mapping") or {}))}
    return _receipt("tc.landscape_material_layer", "succeeded", runtime, surface=surface)


def _water(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    flow = dict(values.get("flow") or {}); height = float(runtime.get("water_height", flow.get("surface_height", 0.0)))
    point = _vec3(runtime.get("point")); depth = max(0.0, float(values.get("depth", 0.0)))
    sample = {"height": height, "depth": depth, "submerged_depth": max(0.0, min(depth, height - point[1])),
              "velocity": _vec3(flow.get("velocity"))}
    runtime["water_sample"] = deepcopy(sample)
    return _receipt("tc.water_body", "succeeded", runtime, shape=str(values.get("shape") or "lake"), sample=sample)


def _sky(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    hour = float(runtime.get("time_of_day", 12.0)) % 24.0; angle = hour / 24.0 * math.tau - math.pi * 0.5
    direction = [round(math.cos(angle), 8), round(math.sin(angle), 8), 0.0]
    environment = {"sun_direction": direction, "daylight": max(0.0, direction[1]),
                   "planet_radius": float(values.get("planet_radius", 0.0)),
                   "atmosphere_height": float(values.get("atmosphere_height", 0.0)),
                   "scattering": deepcopy(dict(values.get("scattering") or {}))}
    runtime["sky"] = deepcopy(environment)
    return _receipt("tc.sky_atmosphere_profile", "succeeded", runtime, environment=environment)


def _navigation_filter(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    costs = {str(key): float(value) for key, value in dict(values.get("area_costs") or {}).items()}
    excluded = set(map(str, values.get("excluded_areas") or ())); path = list(runtime.get("path") or ())
    blocked = any(str(dict(row).get("area") or "Walkable") in excluded for row in path if isinstance(row, Mapping))
    cost = sum(float(dict(row).get("distance", 0.0)) * costs.get(str(dict(row).get("area") or "Walkable"), 1.0)
               for row in path if isinstance(row, Mapping))
    return _receipt("tc.navigation_query_filter", "blocked" if blocked else "succeeded", runtime,
                    traversable=not blocked, path_cost=cost * float(values.get("heuristic_scale", 1.0)))


def _navigation_links(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    agent = str(runtime.get("agent_name") or ""); allowed = set(map(str, values.get("agent_names") or ()))
    links = [deepcopy(dict(row)) for row in values.get("links") or () if isinstance(row, Mapping)]
    return _receipt("tc.navigation_link_set", "succeeded", runtime,
                    usable_links=links if not allowed or agent in allowed else [], agent_name=agent)


def _spawn_set(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    entries = [dict(row) for row in values.get("entries") or () if isinstance(row, Mapping)]
    rng = random.Random(int(runtime.get("seed", values.get("seed", 1337)))); count = max(0, int(runtime.get("count", 1)))
    weights = [max(0.0, float(row.get("weight", 1.0))) for row in entries]
    selected = rng.choices(entries, weights=weights, k=count) if entries and sum(weights) > 0.0 and count else []
    spawns = [{"key": str(row.get("key") or row.get("name") or row.get("id") or ""),
               "asset_id": str(row.get("asset_id") or ""), "transform": deepcopy(dict(row.get("transform") or {}))}
              for row in selected]
    runtime.setdefault("spawns", []).extend(deepcopy(spawns))
    return _receipt("tc.spawn_set", "succeeded", runtime, spawns=spawns, policy=str(values.get("policy") or "on_load"))


def _streaming_source(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    source = {"source_id": str(runtime.get("source_id") or "streaming_source"),
              "position": _vec3(runtime.get("position"))[:2], "shape": str(values.get("shape") or "sphere"),
              "loading_range": float(values.get("loading_range", 0.0)), "priority": int(values.get("priority", 100)),
              "budgets": deepcopy(dict(values.get("budgets") or {}))}
    runtime["streaming_source"] = deepcopy(source)
    return _receipt("tc.streaming_source_profile", "succeeded", runtime, source=source)


def _registry(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    entries = {str(row.get("key") or row.get("name") or row.get("id") or ""): deepcopy(dict(row))
               for row in values.get("entries") or () if isinstance(row, Mapping)}
    key = str(runtime.get("key") or ""); resolved = entries.get(key)
    return _receipt("tc.world_data_registry", "succeeded" if resolved else "not_found", runtime,
                    key=key, entry=resolved, lookup_policy=str(values.get("lookup_policy") or "lazy"))


def _procedural_rules(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    graph = dict(values.get("graph") or {}); parameters = {
        str(row.get("name") or ""): row.get("default") for row in values.get("parameters") or () if isinstance(row, Mapping)}
    parameters.update(dict(runtime.get("parameters") or {}))
    outputs = [deepcopy(dict(row)) for row in values.get("outputs") or () if isinstance(row, Mapping)]
    runtime["procedural_outputs"] = deepcopy(outputs)
    return _receipt("tc.procedural_content_rule_set", "succeeded", runtime, parameters=parameters,
                    node_count=len(graph.get("nodes") or ()), outputs=outputs)


__all__ = ["execute_world_product"]
