"""Portable deterministic execution for canonical geometry products."""

from __future__ import annotations

from copy import deepcopy
import math
from typing import Any, Mapping


def execute_canonical_geometry(type_id: str, properties: Mapping[str, Any], context: Mapping[str, Any] | None = None) -> dict[str, Any]:
    values = deepcopy(dict(properties or {})); runtime = deepcopy(dict(context or {})); resolved = str(type_id).casefold()
    handlers = {
        "tc.editable_mesh": _mesh, "tc.curve": _curve, "tc.nurbs_surface": _surface,
        "tc.morph_target_set": _morph, "tc.vertex_attribute_set": _attributes,
        "tc.uv_layout": _uv, "tc.mesh_lod_set": _lod, "tc.instancer_set": _instances,
        "tc.mesh_deformer_stack": _deformers, "tc.mesh_collection": _collection,
        "tc.subdivision_surface": _subdivision, "tc.point_cloud": _point_cloud,
        "tc.volume_geometry": _volume, "tc.heightfield": _heightfield,
        "tc.cad_model": _cad, "tc.photogrammetry_source": _photogrammetry,
        "tc.sculpt_layer_stack": _sculpt, "tc.procedural_modeling_graph": _procedural,
    }
    handler = handlers.get(resolved)
    if handler is None: raise ValueError(f"No portable canonical geometry runtime is registered for {type_id}.")
    return {"schema": "tech_connector.canonical_geometry_execution.v1", "type_id": resolved,
            "status": "succeeded", "runtime_state": runtime, **handler(values, runtime)}


def _vec3(value):
    row = list(value or (0, 0, 0)); row += [0.0] * (3 - len(row)); return [float(v) for v in row[:3]]


def _bounds(points):
    rows = [_vec3(row) for row in points]
    return [[min((p[i] for p in rows), default=0.0) for i in range(3)], [max((p[i] for p in rows), default=0.0) for i in range(3)]]


def _mesh(values, runtime):
    topology = dict(values.get("topology") or {})
    extra = {}
    if runtime.get("inspect_topology"):
        from tech_connector.game_engine.authoring.tc_mesh_modeling_service import (
            MeshTopology, inspect_mesh_topology,
        )

        mesh = MeshTopology.from_data(topology.get("vertices") or (), topology.get("faces") or ())
        extra["inspection"] = inspect_mesh_topology(mesh)
    vertices = [_vec3(row) for row in topology.get("vertices") or ()]
    faces = [list(map(int, row)) for row in topology.get("faces") or ()]
    return {"vertices": vertices, "faces": faces, "vertex_count": len(vertices),
            "face_count": len(faces), "bounds": _bounds(vertices),
            "material_asset_ids": list(map(str, values.get("material_asset_ids") or ())), **extra}


def _curve(values, runtime):
    points = [_vec3(row) for row in values.get("control_points") or ()]; closed = str(values.get("form") or "open") in {"closed", "periodic"}; segments = list(zip(points, points[1:] + ([points[0]] if closed and points else []))); lengths = [math.dist(a, b) for a, b in segments]; total = sum(lengths); distance = max(0.0, min(total, float(runtime.get("distance", total * float(runtime.get("alpha", 0.0)))))); cursor = 0.0; sample = points[0] if points else [0, 0, 0]
    for (a, b), length in zip(segments, lengths):
        if distance <= cursor + length or (a, b) == segments[-1]:
            t = 0.0 if length <= 1e-9 else (distance - cursor) / length; sample = [a[i] + (b[i] - a[i]) * t for i in range(3)]; break
        cursor += length
    return {"position": sample, "length": total, "segment_count": len(segments)}


def _surface(values, runtime):
    u_count, v_count = int(values.get("u_count") or 0), int(values.get("v_count") or 0); points = [_vec3(row) for row in values.get("control_points") or ()]; u = max(0.0, min(0.999999, float(runtime.get("u", 0.0)))); v = max(0.0, min(0.999999, float(runtime.get("v", 0.0)))); ui, vi = min(u_count - 1, int(u * u_count)), min(v_count - 1, int(v * v_count)); index = max(0, vi * u_count + ui)
    return {"position": points[index] if index < len(points) else [0, 0, 0], "control_index": [ui, vi], "tessellation": deepcopy(dict(values.get("tessellation") or {}))}


def _morph(values, runtime):
    positions = [_vec3(row) for row in runtime.get("positions") or ()]; weights = dict(runtime.get("weights") or {}); applied = []
    for target in values.get("targets") or ():
        if not isinstance(target, Mapping): continue
        weight = float(weights.get(str(target.get("name") or ""), 0.0));
        for delta in target.get("deltas") or ():
            if isinstance(delta, Mapping):
                index = int(delta.get("index", -1)); offset = _vec3(delta.get("position"));
                if 0 <= index < len(positions): positions[index] = [positions[index][i] + offset[i] * weight for i in range(3)]
        if weight: applied.append(str(target.get("name") or ""))
    return {"positions": positions, "applied_targets": applied}


def _attributes(values, runtime):
    name = str(runtime.get("name") or ""); index = int(runtime.get("index", 0)); rows = {str(row.get("name")): dict(row) for row in values.get("attributes") or () if isinstance(row, Mapping)}; row = rows.get(name); data = list(row.get("values") or ()) if row else []
    return {"attribute": deepcopy(row), "value": deepcopy(data[index]) if 0 <= index < len(data) else None, "attribute_count": len(rows)}


def _uv(values, runtime):
    sets = {str(row.get("name")): row for row in values.get("sets") or () if isinstance(row, Mapping)}
    name = str(runtime.get("set_name") or values.get("lightmap_set") or "")
    if runtime.get("set_name") and name not in sets:
        raise ValueError(f"Unknown UV set {name}.")
    row = sets.get(name) or next(iter(sets.values()), {})
    corner = int(runtime.get("corner_index", 0))
    coordinates = row.get("coordinates") or row.get("uvs") or ()
    index = corner
    if "face_vertex_indices" in row:
        indices = row["face_vertex_indices"]
        if 0 <= corner < len(indices):
            index = indices[corner]
            if type(index) is not int or not 0 <= index < len(coordinates):
                raise ValueError(f"Invalid UV index at polygon corner {corner}.")
        else:
            index = -1
    return {"set_name": str(row.get("name") or ""), "set_count": len(sets),
            "uv": deepcopy(coordinates[index]) if 0 <= index < len(coordinates) else None}


def _lod(values, runtime):
    screen = max(0.0, min(1.0, float(runtime.get("screen_size", 1.0)))); levels = [dict(row) for row in values.get("levels") or () if isinstance(row, Mapping)]; selected = next((row for row in reversed(levels) if screen <= float(row.get("screen_size", 1.0))), levels[0] if levels else None)
    return {"screen_size": screen, "level": deepcopy(selected), "level_count": len(levels)}


def _instances(values, runtime):
    prototypes = list(map(str, values.get("prototype_asset_ids") or ())); rows = [deepcopy(dict(row)) for row in values.get("instances") or () if isinstance(row, Mapping)]; expanded = [{**row, "prototype_asset_id": prototypes[int(row.get("prototype_index", 0))]} for row in rows]
    return {"instances": expanded, "instance_count": len(expanded), "hierarchical": bool(values.get("hierarchical"))}


def _deformers(values, runtime):
    positions = [_vec3(row) for row in runtime.get("positions") or ()]; applied = []
    for row in values.get("deformers") or ():
        if not isinstance(row, Mapping) or not bool(row.get("enabled", True)): continue
        kind = str(row.get("type") or ""); strength = float(row.get("strength", 1.0)); offset = _vec3(row.get("offset"));
        if kind in {"cluster", "corrective", "blend_shape"}: positions = [[p[i] + offset[i] * strength for i in range(3)] for p in positions]
        elif kind == "bend": positions = [[p[0], p[1] + math.sin(p[0]) * strength, p[2]] for p in positions]
        elif kind in {"smooth", "delta_mush"} and positions:
            center = [sum(p[i] for p in positions) / len(positions) for i in range(3)]; positions = [[p[i] + (center[i] - p[i]) * min(1.0, strength) for i in range(3)] for p in positions]
        applied.append(kind)
    return {"positions": positions, "applied_deformers": applied, "evaluation_mode": str(values.get("evaluation_mode") or "automatic")}


def _collection(values, runtime):
    meshes = list(map(str, values.get("mesh_asset_ids") or ())); transforms = list(values.get("transforms") or ()); return {"draws": [{"mesh_asset_id": mesh, "transform": deepcopy(transforms[i]) if i < len(transforms) else {}} for i, mesh in enumerate(meshes)], "merge_policy": str(values.get("merge_policy") or "preserve")}


def _subdivision(values, runtime):
    levels = max(0, int(runtime.get("levels", values.get("levels", 0)))); base_faces = max(0, int(runtime.get("base_face_count", 0))); factor = 4 if str(values.get("scheme")) == "catmull_clark" else 4 if str(values.get("scheme")) == "loop" else 1
    return {"levels": levels, "estimated_face_count": base_faces * factor ** levels, "scheme": str(values.get("scheme") or "catmull_clark"), "control_mesh_asset_id": str(values.get("control_mesh_asset_id") or "")}


def _point_cloud(values, runtime):
    points = [_vec3(row.get("position") if isinstance(row, Mapping) else row) for row in values.get("points") or ()]; query = _vec3(runtime.get("point")); nearest = min(points, key=lambda p: math.dist(p, query)) if points else None
    return {"nearest_point": nearest, "point_count": len(points) or int(values.get("point_count") or 0), "bounds": _bounds(points)}


def _volume(values, runtime):
    name = str(runtime.get("grid") or "density"); grids = {str(row.get("name")): dict(row) for row in values.get("grids") or () if isinstance(row, Mapping)}; grid = grids.get(name); samples = list(grid.get("samples") or ()) if grid else []; index = max(0, min(len(samples) - 1, int(runtime.get("index", 0)))) if samples else 0
    return {"grid": deepcopy(grid), "value": deepcopy(samples[index]) if samples else None, "grid_count": len(grids), "voxel_size": list(values.get("voxel_size") or ())}


def _heightfield(values, runtime):
    width, height = [max(1, int(v)) for v in list(values.get("dimensions") or (1, 1))[:2]]; heights = list(map(float, values.get("heights") or ())); x, y = int(runtime.get("x", 0)), int(runtime.get("y", 0)); x, y = max(0, min(width - 1, x)), max(0, min(height - 1, y)); index = y * width + x
    return {"height": heights[index] if index < len(heights) else 0.0, "index": [x, y], "dimensions": [width, height]}


def _cad(values, runtime):
    bodies = [deepcopy(dict(row)) for row in values.get("bodies") or () if isinstance(row, Mapping)]; return {"body_count": len(bodies), "tessellation_jobs": [{"body_id": str(row.get("id") or i), "settings": deepcopy(dict(values.get("tessellation") or {}))} for i, row in enumerate(bodies)], "preserve_hierarchy": bool(values.get("preserve_hierarchy"))}


def _photogrammetry(values, runtime):
    return {"image_count": len(values.get("images") or ()), "camera_count": len(values.get("cameras") or ()), "control_point_count": len(values.get("control_points") or ()), "reconstruction_plan": deepcopy(dict(values.get("reconstruction") or {}))}


def _sculpt(values, runtime):
    positions = [_vec3(row) for row in runtime.get("positions") or ()]; applied = []
    for layer in values.get("layers") or ():
        if not isinstance(layer, Mapping) or not bool(layer.get("visible", True)): continue
        strength = float(layer.get("strength", 1.0));
        for delta in layer.get("deltas") or ():
            if isinstance(delta, Mapping):
                index = int(delta.get("index", -1)); offset = _vec3(delta.get("position"));
                if 0 <= index < len(positions): positions[index] = [positions[index][i] + offset[i] * strength for i in range(3)]
        applied.append(str(layer.get("name") or "layer"))
    return {"positions": positions, "applied_layers": applied, "subdivision_levels": int(values.get("subdivision_levels") or 0)}


def _procedural(values, runtime):
    state = {}; parameters = {str(row.get("name")): row.get("default") for row in values.get("parameters") or () if isinstance(row, Mapping)}; parameters.update(dict(runtime.get("parameters") or {}))
    for source in values.get("nodes") or ():
        if not isinstance(source, Mapping): continue
        row = dict(source); node_id = str(row.get("id") or ""); kind = str(row.get("kind") or "output"); inputs = list(row.get("inputs") or ())
        if kind == "cube": state[node_id] = {"primitive": "cube", "size": float(row.get("size", 1.0))}
        elif kind == "points": state[node_id] = {"points": deepcopy(list(row.get("points") or ())) }
        elif kind == "output": state[node_id] = deepcopy(state.get(str(inputs[0]), {})) if inputs else deepcopy(dict(row.get("value") or {}))
        else: state[node_id] = {"operation": kind, "inputs": [deepcopy(state.get(str(value))) for value in inputs]}
    output = deepcopy(state.get(str(values.get("output_node_id") or "output"), {})); return {"output": output, "node_count": len(state), "parameters": parameters, "seed": int(values.get("seed") or 0)}


__all__ = ["execute_canonical_geometry"]
