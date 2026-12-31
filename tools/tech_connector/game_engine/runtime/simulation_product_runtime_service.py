"""Deterministic portable execution for first-class simulation and FX products."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import math
import random
import struct
from typing import Any, Mapping

from .fracture_collection import evaluate_fracture as _fracture


def execute_simulation_product(type_id: str, properties: Mapping[str, Any], context: Mapping[str, Any] | None = None) -> dict[str, Any]:
    values = deepcopy(dict(properties or {})); runtime = deepcopy(dict(context or {})); resolved = str(type_id).casefold()
    if resolved == "tc.procedural_simulation_graph" and isinstance(values.get("graph"), Mapping):
        graph = values["graph"]
        if str(graph.get("schema", "")).startswith("tc.science."):
            from .scientific_simulation import from_graph, simulate

            if set(runtime) - {"checkpoint", "until_step"}:
                raise ValueError("Scientific runtime accepts checkpoint and until_step only.")
            result = simulate(from_graph(graph), **runtime)
            return {"schema": "tech_connector.simulation_product_execution.v1", "type_id": resolved,
                    "status": "succeeded" if result["verified"] else result["status"],
                    "runtime_state": {"checkpoint": result["checkpoint"]}, "experiment": result}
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


def _soft_number(value, label):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"Soft body {label} must be finite.")
    return float(value)


def _soft_vector(value, label):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"Soft body {label} requires three coordinates.")
    return tuple(_soft_number(v, label) for v in value)


def _soft(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    """Step a portable particle network, refusing unsupported constraints before simulation."""
    from .tc_simulation_service import (
        AttachmentConstraint, DistanceConstraint, ForceField, SimulationParticle, SimulationWorld,
    )

    positions = [_soft_vector(v, "position") for v in runtime.get("positions", ())]
    velocities = runtime.get("velocities", [(0., 0., 0.)] * len(positions))
    if len(velocities) != len(positions):
        raise ValueError("Soft body velocities must match the vertex count.")
    solver = values.get("solver") or {}
    constraints = values.get("constraints") or ()
    if not isinstance(solver, Mapping) or not isinstance(constraints, (list, tuple)):
        raise ValueError("Soft body solver must be an object and constraints must be a list.")
    counts = {"vertex_count": len(positions), "constraint_count": len(constraints)}

    def incomplete(status, message):
        return dict(counts, status=status, error=message, success=False, applied_constraints=0)

    if not positions:
        return incomplete("missing_slots", "Supply soft body vertex positions before simulation.")
    extra = set(solver) - {"gravity", "damping", "substeps", "iterations"}
    if extra:
        return incomplete("unsupported", f"Unsupported portable soft body solver options: {sorted(extra)}.")
    delta = _soft_number(runtime.get("delta_time", 1 / 60), "delta_time")
    damping = _soft_number(solver.get("damping", .02), "damping")
    gravity = _soft_vector(solver.get("gravity", (0., -9.81, 0.)), "gravity")
    steps, iterations = solver.get("substeps", 1), solver.get("iterations", 12)
    if delta <= 0 or not 0 <= damping <= 1:
        raise ValueError("Soft body delta_time must be positive and damping must be between zero and one.")
    if any(type(n) is not int or not 1 <= n <= 256 for n in (steps, iterations)):
        raise ValueError("Soft body substeps and iterations must be integers from 1 to 256.")
    world = SimulationWorld(substeps=steps, constraint_iterations=iterations, self_collision=False,
                            fields=[ForceField(vector=gravity)])
    world.materials["jello"].damping = damping
    world.particles = [SimulationParticle(p, _soft_vector(v, "velocity"), material="jello", phase="softbody")
                       for p, v in zip(positions, velocities)]

    def vertex(index):
        if type(index) is not int or not 0 <= index < len(positions):
            raise ValueError(f"Soft body vertex {index!r} is outside this mesh.")
        return index

    for i, row in enumerate(constraints):
        if not isinstance(row, Mapping) or type(row.get("enabled", True)) is not bool:
            raise ValueError(f"Invalid soft body constraint {i}.")
        if not row.get("enabled", True):
            continue
        kind = str(row.get("type") or row.get("constraint_type") or "").casefold()
        common = {"name", "id", "type", "constraint_type", "enabled", "compliance"}
        if kind in {"distance", "stretch"}:
            fields = {"first", "second", "a", "b", "rest_length"}
        elif kind in {"pin", "attachment"}:
            fields = {"particle", "vertex", "target"}
        else:
            return incomplete("unsupported", f"Constraint {i} ({kind}) needs a different solver or baked geometry.")
        extra = set(row) - common - fields
        if extra:
            return incomplete("unsupported", f"Constraint {i} ({kind}) has unsupported options: {sorted(extra)}.")
        compliance = _soft_number(row.get("compliance", 0.), "compliance")
        if compliance < 0:
            raise ValueError("Soft body compliance cannot be negative.")
        if kind in {"distance", "stretch"}:
            first = vertex(row.get("first", row.get("a")))
            second = vertex(row.get("second", row.get("b")))
            length = _soft_number(row.get("rest_length"), "rest length")
            if first == second or length <= 0:
                raise ValueError("A distance constraint needs two distinct vertices and a positive rest length.")
            world.constraints.append(DistanceConstraint(first, second, length, compliance))
        else:
            index = vertex(row.get("particle", row.get("vertex")))
            point = world.particles[index]
            if kind == "attachment" and "target" not in row:
                return incomplete("missing_slots", f"Provide a world-space target for attachment {i}.")
            target = _soft_vector(row.get("target", point.position), "attachment target")
            if not compliance:
                point.pinned = True
                point.position = target
            world.attachments.append(AttachmentConstraint(index, target, compliance))
    world.step(delta)
    # Projection may leave incompatible pins or a collapsed link unresolved.
    # Keep the last accepted state if the attempted step violates a hard constraint.
    for link in world.constraints:
        length = math.dist(world.particles[link.first].position, world.particles[link.second].position)
        if not link.compliance and not math.isclose(length, link.rest_length, rel_tol=1.e-4, abs_tol=1.e-8):
            return incomplete("validation_failed", f"Distance {link.first} to {link.second} did not converge.")
    for pin in world.attachments:
        if not pin.compliance and math.dist(world.particles[pin.particle].position, pin.target) > 1.e-8:
            return incomplete("validation_failed", f"Conflicting targets at vertex {pin.particle}.")
    solved = [list(_soft_vector(p.position, "solved position")) for p in world.particles]
    speeds = [list(_soft_vector(p.velocity, "solved velocity")) for p in world.particles]
    runtime.update(positions=solved, velocities=speeds)
    applied = len(world.constraints) + len(world.attachments)
    return dict(counts, positions=solved, velocities=speeds, applied_constraints=applied,
                solver_mode="particle_constraints" if applied else "free_particles")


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


def encode_vertex_animation_texture(frames, *, start_frame=0, sample_rate=30.0):
    """Pack linear XYZ samples as little-endian RGBA32F, one row per frame.

    Upload the returned bytes without sRGB conversion or mipmaps. Use
    Texture2D.Load(int3(vertex_index, frame - start_frame, 0)) to read XYZ.
    """
    rate = float(sample_rate)
    if not math.isfinite(rate) or rate <= 0 or type(start_frame) is not int:
        raise ValueError("Expected an integer start frame and positive finite rate")
    data = bytearray()
    width = height = 0
    for row in frames:
        count = 0
        for point in row:
            x, y, z = map(float, point)
            if not all(math.isfinite(v) and abs(v) <= 3.4028234663852886e38 for v in (x, y, z)):
                raise ValueError("Vertex samples must be finite float32 values")
            data.extend(struct.pack("<4f", x, y, z, 1.0))
            count += 1
        if not count or (height and count != width):
            raise ValueError("All frames must share a nonempty vertex layout")
        width = count
        height += 1
    if not height:
        raise ValueError("At least one frame is required")
    return ({"encoding": {"format": "RGBA32_FLOAT", "width": width, "height": height},
             "frame_range": [start_frame, start_frame + height - 1], "sample_rate": rate}, bytes(data))


def _vat_dds_header(width: int, height: int) -> bytes:
    if not (type(width) is type(height) is int and 1 <= width <= 16384 and 1 <= height <= 16384):
        raise ValueError("Expected 2D texture dimensions between 1 and 16384")
    # DDS_HEADER with pitch, DX10 pixel format and one linear RGBA32_FLOAT surface.
    return struct.pack("<4s20I4s15I", b"DDS ", 124, 0x100F, height, width, width * 16,
                       0, 1, *([0] * 11), 32, 4, b"DX10", *([0] * 5), 0x1000, 0, 0, 0, 0,
                       2, 3, 0, 1, 0)


def bake_vertex_animation_texture(frames, *, mesh_asset_id: str, position_texture_asset_id: str,
                                  start_frame=0, sample_rate=30.0):
    """Return VAT properties, companion texture import settings and DDS file bytes."""
    from ..assets.asset_schema_service import merge_asset_properties, merge_import_settings

    ids = (mesh_asset_id, position_texture_asset_id)
    if any(not isinstance(key, str) or not key.strip() for key in ids) or len(set(ids)) != 2:
        raise ValueError("Expected separate mesh and position texture IDs")
    props, pixels = encode_vertex_animation_texture(frames, start_frame=start_frame, sample_rate=sample_rate)
    layout = props["encoding"]
    data = _vat_dds_header(layout["width"], layout["height"]) + pixels
    layout["dds_sha256"] = hashlib.sha256(data).hexdigest()
    props.update(mesh_asset_id=mesh_asset_id, position_texture_asset_id=position_texture_asset_id)
    settings = merge_import_settings("tc.texture", {"color_space": "linear", "generate_mips": False,
                                                     "compression": "none"})
    return merge_asset_properties("tc.vertex_animation_texture", props), settings, data


def load_vertex_animation_pixels(properties: Mapping[str, Any], data: bytes) -> bytes:
    """Validate a baked companion once on load, outside the playback loop."""
    layout = properties["encoding"]
    width, height = layout["width"], layout["height"]
    header = _vat_dds_header(width, height)
    if (layout.get("format") != "RGBA32_FLOAT" or not data.startswith(header)
            or len(data) != len(header) + width * height * 16
            or hashlib.sha256(data).hexdigest() != layout.get("dds_sha256")):
        raise ValueError("Position texture does not match this animation bake")
    return data[len(header):]


def _vat(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    bounds = values.get("frame_range", (0, 1))
    if (not isinstance(bounds, (list, tuple)) or len(bounds) != 2
            or any(type(v) is not int for v in bounds) or bounds[0] > bounds[1]):
        raise ValueError("Expected two ordered integer frame bounds")
    start, end = bounds
    rate = float(values.get("sample_rate", 30))
    seconds = float(runtime.get("time", 0.0))
    if not math.isfinite(rate) or rate <= 0 or not math.isfinite(seconds):
        raise ValueError("Expected finite playback time and positive finite sample rate")
    # Compare in seconds at the next boundary to avoid rounding i/rate*rate down.
    elapsed = max(0.0, seconds)
    offset = int(min(end - start, elapsed * rate))
    if offset < end - start and elapsed >= (offset + 1) / rate:
        offset += 1
    elif offset and elapsed < offset / rate:
        offset -= 1
    frame = start + offset
    result = {"frame": frame, "texture_row": frame - start, "mesh_asset_id": str(values.get("mesh_asset_id") or ""), "encoding": deepcopy(dict(values.get("encoding") or {}))}


    if "vat_pixels" in runtime:
        pixels = runtime.pop("vat_pixels")
        encoding = result["encoding"]
        width = encoding.get("width")
        if (encoding.get("format") != "RGBA32_FLOAT" or type(width) is not int or width <= 0
                or end < start or encoding.get("height") != end - start + 1
                or not isinstance(pixels, bytes) or len(pixels) != width * (end - start + 1) * 16):
            raise ValueError("Vertex texture layout does not match the supplied RGBA32F buffer")
        if runtime.get("sample_frame") is True:
            if "vertex_index" in runtime:
                raise ValueError("Select either a full frame or a single vertex")
            begin = offset * width * 16
            row = memoryview(pixels)[begin:begin + width * 16]
            positions = list(struct.iter_unpack("<3f4x", row))
            if not all(math.isfinite(v) for point in positions for v in point):
                raise ValueError("Nonfinite vertex texture sample")
            result["vertex_positions"] = positions
            return result
        index = runtime.get("vertex_index")
        if type(index) is not int or not 0 <= index < width:
            raise ValueError("Vertex index outside the texture row")
        xyz = struct.unpack_from("<3f", pixels, ((frame - start) * width + index) * 16)
        if not all(map(math.isfinite, xyz)):
            raise ValueError("Nonfinite vertex texture sample")
        result["vertex_sample"] = list(xyz)
    return result


__all__ = ["execute_simulation_product", "encode_vertex_animation_texture",
           "bake_vertex_animation_texture", "load_vertex_animation_pixels"]
