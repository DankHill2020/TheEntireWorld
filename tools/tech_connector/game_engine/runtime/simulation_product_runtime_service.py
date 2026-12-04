"""Deterministic portable execution for first-class simulation and FX products."""

from __future__ import annotations

from copy import deepcopy
import math
import random
from typing import Any, Mapping


def execute_simulation_product(type_id: str, properties: Mapping[str, Any], context: Mapping[str, Any] | None = None) -> dict[str, Any]:
    values = deepcopy(dict(properties or {})); runtime = deepcopy(dict(context or {})); resolved = str(type_id).casefold()
    handlers = {
        "tc.particle_system": _particle_system, "tc.emitter": _emitter,
        "tc.fx_module": _graph, "tc.fx_parameter_collection": _parameters,
        "tc.simulation_cache": _cache, "tc.cloth_cache": _cache, "tc.groom_cache": _cache,
        "tc.rigid_body_simulation": _rigid, "tc.soft_body_simulation": _soft,
        "tc.rope_cable": _rope, "tc.fluid_simulation": _fluid, "tc.pyro_simulation": _pyro,
        "tc.ocean_simulation": _ocean, "tc.destruction_fracture": _fracture,
        "tc.crowd_simulation": _crowd, "tc.force_field": _force,
        "tc.vector_field": _vector, "tc.flipbook": _flipbook,
        "tc.vertex_animation_texture": _vat, "tc.procedural_simulation_graph": _graph,
    }
    handler = handlers.get(resolved)
    if handler is None: raise ValueError(f"No portable simulation runtime is registered for {type_id}.")
    return {"schema": "tech_connector.simulation_product_execution.v1", "type_id": resolved,
            "status": "succeeded", "runtime_state": runtime, **handler(values, runtime)}


def _vec3(value: Any) -> list[float]:
    row = list(value or (0, 0, 0)); row += [0.0] * (3 - len(row)); return [float(v) for v in row[:3]]


def _particle_system(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    emitters = list(map(str, values.get("emitter_asset_ids") or ())); events = [deepcopy(dict(row)) for row in values.get("events") or () if isinstance(row, Mapping)]
    return {"emitter_asset_ids": emitters, "emitter_count": len(emitters), "events": events,
            "parameters": deepcopy(dict(runtime.get("parameters") or {}))}


def _emitter(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    delta = max(0.0, float(runtime.get("delta_time", 1 / 60))); rate = max(0.0, float(runtime.get("spawn_rate", 10.0))); prior = max(0, int(runtime.get("live_count", 0))); capacity = max(0, int(values.get("capacity") or 0)); spawned = min(max(0, capacity - prior), int(math.floor(rate * delta + float(runtime.get("spawn_remainder", 0.0)))))
    return {"spawned": spawned, "live_count": prior + spawned, "capacity": capacity,
            "module_count": len(values.get("modules") or ()), "renderer_count": len(values.get("renderers") or ())}


def _graph(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    graph = dict(values.get("graph") or {}); state = deepcopy(dict(runtime.get("parameters") or {})); outputs = {}
    for index, source in enumerate(graph.get("nodes") or ()):
        if not isinstance(source, Mapping): continue
        row = dict(source); name = str(row.get("id") or row.get("name") or f"node_{index}"); op = str(row.get("operation") or row.get("type") or "constant").casefold()
        def value(key: str, default: Any = 0.0):
            item = row.get(key, default); return state.get(item[1:], default) if isinstance(item, str) and item.startswith("$") else item
        if op in {"input", "parameter"}: result = state.get(str(row.get("name") or name), value("default"))
        elif op == "add": result = float(value("a")) + float(value("b"))
        elif op == "multiply": result = float(value("a")) * float(value("b"))
        elif op in {"output", "return"}: result = value("value", state.get(str(row.get("source") or ""), 0.0)); outputs[str(row.get("name") or "result")] = result
        else: result = value("value", row.get("default", 0.0))
        state[name] = deepcopy(result)
    if not outputs and state: outputs["result"] = deepcopy(state[next(reversed(state))])
    runtime["graph_outputs"] = deepcopy(outputs)
    return {"outputs": outputs, "node_count": len(graph.get("nodes") or ())}


def _parameters(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    overrides = dict(runtime.get("overrides") or {}); result = {str(row.get("name")): deepcopy(overrides.get(str(row.get("name")), row.get("default"))) for row in values.get("parameters") or () if isinstance(row, Mapping) and row.get("name")}
    runtime["fx_parameters"] = deepcopy(result); return {"parameters": result}


def _cache(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    frame_range = list(values.get("frame_range") or (0, 1)); start, end = float(frame_range[0]), float(frame_range[1]); rate = float(values.get("sample_rate") or 30); time_seconds = max(0.0, float(runtime.get("time", 0.0))); frame = max(start, min(end, start + time_seconds * rate)); samples = dict(runtime.get("channel_samples") or {})
    return {"frame": frame, "normalized_time": 0.0 if end <= start else (frame - start) / (end - start),
            "channels": {str(name): deepcopy(samples.get(str(name))) for name in values.get("channels") or ()}}


def _rigid(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    delta = max(0.0, float(runtime.get("delta_time", 1 / 60))); gravity = _vec3(dict(values.get("solver") or {}).get("gravity", (0, -9.81, 0))); bodies = []
    states = dict(runtime.get("bodies") or {})
    for asset_id in values.get("body_asset_ids") or ():
        state = dict(states.get(str(asset_id)) or {}); position = _vec3(state.get("position")); velocity = _vec3(state.get("velocity")); velocity = [velocity[i] + gravity[i] * delta for i in range(3)]; position = [position[i] + velocity[i] * delta for i in range(3)]; bodies.append({"asset_id": str(asset_id), "position": position, "velocity": velocity})
    return {"bodies": bodies, "constraint_count": len(values.get("constraints") or ())}


def _soft(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    positions = [_vec3(row) for row in runtime.get("positions") or ()]; delta = max(0.0, float(runtime.get("delta_time", 1 / 60))); damping = max(0.0, min(1.0, float(dict(values.get("solver") or {}).get("damping", 0.02)))); offsets = [[0.0, -9.81 * delta * delta * (1 - damping), 0.0] for _ in positions]
    return {"positions": [[p[i] + offsets[index][i] for i in range(3)] for index, p in enumerate(positions)], "vertex_count": len(positions), "constraint_count": len(values.get("constraints") or ())}


def _rope(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    points = [_vec3(row) for row in values.get("points") or ()]; sag = max(0.0, float(runtime.get("sag", 0.1)))
    solved = [[p[0], p[1] - (math.sin(math.pi * index / max(1, len(points) - 1)) * sag), p[2]] for index, p in enumerate(points)]
    return {"points": solved, "segment_count": max(0, len(points) - 1), "attachment_count": len(values.get("attachments") or ())}


def _fluid(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    domain = deepcopy(dict(values.get("domain") or {})); sources = [deepcopy(dict(row)) for row in values.get("sources") or () if isinstance(row, Mapping)]
    return {"domain": domain, "source_count": len(sources), "mass": sum(float(row.get("rate", 0.0)) for row in sources) * max(0.0, float(runtime.get("delta_time", 1 / 60))), "solver": deepcopy(dict(values.get("solver") or {}))}


def _pyro(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    sources = [dict(row) for row in values.get("sources") or () if isinstance(row, Mapping)]; delta = max(0.0, float(runtime.get("delta_time", 1 / 60)))
    return {"density": sum(float(row.get("density", 0.0)) for row in sources) * delta, "temperature": max((float(row.get("temperature", 0.0)) for row in sources), default=0.0), "domain": deepcopy(dict(values.get("domain") or {})), "shading": deepcopy(dict(values.get("shading") or {}))}


def _ocean(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    spectrum = dict(values.get("spectrum") or {}); amplitude = float(spectrum.get("amplitude", 1.0)); wavelength = max(1e-6, float(spectrum.get("wavelength", 10.0))); speed = float(spectrum.get("speed", 1.0)); point = _vec3(runtime.get("point")); time_seconds = float(runtime.get("time", 0.0)); phase = math.tau * (point[0] / wavelength - time_seconds * speed / wavelength)
    return {"height": amplitude * math.sin(phase), "normal": [-amplitude * math.tau / wavelength * math.cos(phase), 1.0, 0.0], "interaction_count": len(values.get("interactions") or ())}


def _fracture(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    damage = max(0.0, float(runtime.get("damage", 0.0))); pieces = [deepcopy(dict(row)) for row in values.get("pieces") or () if isinstance(row, Mapping)]; broken = [str(row.get("id") or index) for index, row in enumerate(pieces) if damage >= float(row.get("damage_threshold", 1.0))]
    return {"piece_count": len(pieces), "broken_piece_ids": broken, "broken": bool(broken), "cluster_count": len(values.get("clusters") or ())}


def _crowd(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    agents = [dict(row) for row in runtime.get("agents") or () if isinstance(row, Mapping)]; speed = max(0.0, float(runtime.get("speed", 1.0))); solved = []
    for row in agents:
        position = _vec3(row.get("position")); goal = _vec3(row.get("goal")); direction = [goal[i] - position[i] for i in range(3)]; length = math.sqrt(sum(value * value for value in direction)); velocity = [value / length * speed for value in direction] if length > 1e-9 else [0.0, 0.0, 0.0]; solved.append({**deepcopy(row), "velocity": velocity})
    return {"agents": solved, "agent_count": len(solved), "behavior_count": len(values.get("behaviors") or ()), "zone_count": len(values.get("zones") or ())}


def _force(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    parameters = dict(values.get("parameters") or {}); strength = float(parameters.get("strength", 1.0)); direction = _vec3(parameters.get("direction", (0, 1, 0))); field_type = str(values.get("field_type") or "directional")
    if field_type == "point":
        point = _vec3(runtime.get("point")); origin = _vec3(parameters.get("origin")); direction = [point[i] - origin[i] for i in range(3)]; length = math.sqrt(sum(v * v for v in direction)); direction = [v / length for v in direction] if length > 1e-9 else [0, 0, 0]
    return {"force": [value * strength for value in direction], "field_type": field_type}


def _vector(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    dimensions = [max(1, int(v)) for v in list(values.get("dimensions") or (1, 1, 1))[:3]]; vectors = list(values.get("vectors") or ()); uvw = _vec3(runtime.get("uvw")); indexes = [max(0, min(dimensions[i] - 1, int(max(0.0, min(0.999999, uvw[i])) * dimensions[i]))) for i in range(3)]; flat = (indexes[2] * dimensions[1] + indexes[1]) * dimensions[0] + indexes[0]
    return {"vector": _vec3(vectors[min(flat, len(vectors) - 1)]) if vectors else [0, 0, 0], "index": indexes, "dimensions": dimensions}


def _flipbook(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    grid = list(values.get("frame_grid") or (1, 1)); columns, rows = max(1, int(grid[0])), max(1, int(grid[1])); count = columns * rows; frame = int(max(0.0, float(runtime.get("time", 0.0))) * max(0.0, float(values.get("frame_rate") or 0))) % count
    return {"frame": frame, "uv_rect": [frame % columns / columns, frame // columns / rows, 1 / columns, 1 / rows], "frame_count": count}


def _vat(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    frame_range = list(values.get("frame_range") or (0, 1)); start, end = int(frame_range[0]), int(frame_range[1]); frame = max(start, min(end, start + int(float(runtime.get("time", 0.0)) * float(values.get("sample_rate") or 30))))
    return {"frame": frame, "texture_row": frame - start, "mesh_asset_id": str(values.get("mesh_asset_id") or ""), "encoding": deepcopy(dict(values.get("encoding") or {}))}


__all__ = ["execute_simulation_product"]
