"""Read a single registered body in mesh-local space for non-destructive fitting."""
from __future__ import annotations

import json
import math
from numbers import Real
from pathlib import Path
import struct

import numpy as np

from tech_connector.services.state_inspection import inspect_project_output

from ..assets.asset_operations_service import _safe_asset_name
from ..assets.mesh_lod_readback import _accessor, _entry, _read_glb, _values
from ..assets.static_mesh_runtime_service import decode_obj
from .tc_mesh_modeling_service import MeshTopology, inspect_mesh_topology, triangulate_faces


def _glb_geometry(data):
    """Read bind-space positions and UV0, independently of any source rig or animation."""
    doc, start, length = _read_glb(data)
    nodes = doc["nodes"]
    pending = list(_entry(doc["scenes"], doc.get("scene", 0))["nodes"])
    visited, bodies = set(), []
    while pending:
        index = pending.pop()
        node = _entry(nodes, index)
        if index in visited:
            raise ValueError("Ambiguous GLB hierarchy.")
        visited.add(index)
        pending.extend(node.get("children", ()))
        if "mesh" in node:
            bodies.append(_entry(doc["meshes"], node["mesh"]))
    if len(bodies) != 1:
        raise ValueError("Select a single body mesh in the active GLB scene before fitting.")

    def stream(index, shape, *formats):
        return _values(data, _accessor(doc, index, shape, formats, start, length))

    points, faces, uvs = [], [], []
    for part in bodies[0]["primitives"]:
        if part.get("mode", 4) != 4:
            raise ValueError("Only triangle primitives can be bound.")
        attrs = part["attributes"]
        first = len(points)
        points.extend(stream(attrs["POSITION"], "VEC3", 5126))
        count = len(points) - first
        if "TEXCOORD_0" in attrs:
            idx = attrs["TEXCOORD_0"]
            info = _entry(doc["accessors"], idx)
            code = info["componentType"]
            if info["count"] != count or ((code != 5126) != info.get("normalized", False)):
                raise ValueError("Invalid UV stream on the imported body.")
            divisor = {5121: 255, 5123: 65535, 5126: 1}[code]
            uvs.extend((u / divisor, v / divisor) for u, v in stream(idx, "VEC2", 5121, 5123, 5126))
        indices = range(count)
        if "indices" in part:
            indices = [i for i, in stream(part["indices"], "SCALAR", 5121, 5123, 5125)]
        if not indices or len(indices) % 3 or max(indices) >= count:
            raise ValueError("Incomplete GLB triangles or missing vertices.")
        faces.extend([i + first for i in indices[j:j + 3]] for j in range(0, len(indices), 3))
    return points, faces, uvs or None


def _geometry(record, data):
    suffix = record.source_path.suffix.casefold()
    if record.asset_type == "tc.editable_mesh":
        doc = json.loads(data)
        props = doc["properties"]
        if doc.get("type_id", record.asset_type) != record.asset_type:
            raise ValueError("Editable mesh type does not match its registry entry.")
        if props.get("uv_layout_asset_id"):
            raise ValueError("Bake the separate UV Layout into the mesh before fitting.")
        shape = props["topology"]
        mesh = MeshTopology.from_data(shape["vertices"], shape["faces"])
        return mesh.vertices, triangulate_faces(mesh).topology.faces, shape.get("uvs")
    if suffix == ".obj":
        mesh = decode_obj(data.decode("utf-8-sig"))
        points = [v["position"] for v in mesh["vertices"]]
        uvs = [v["uv"] for v in mesh["vertices"]] if mesh["has_uvs"] else None
        return points, mesh["triangles"], uvs
    if suffix == ".glb":
        return _glb_geometry(data)
    raise ValueError("Import a single OBJ, binary glTF, or Garden Editable Mesh body.")


def _axis(name):
    token = str(name).strip().upper()
    if token not in {prefix + letter for prefix in ("", "+", "-") for letter in "XYZ"}:
        raise ValueError("Choose a signed X, Y or Z axis.")
    return np.eye(3)["XYZ".index(token[-1])] * (-1 if token.startswith("-") else 1)


def _clean_triangles(points, triangles):
    """Discard only redundant triangles on the disposable solve and render copy."""
    xyz = np.asarray(points, dtype=float)
    if xyz.ndim != 2 or xyz.shape[1] != 3 or not np.isfinite(xyz).all():
        raise ValueError("Character positions must be finite XYZ coordinates.")
    faces = np.asarray(triangles)
    if (faces.ndim != 2 or faces.shape[1] != 3 or faces.dtype.kind not in "iu"
            or faces.min() < 0 or faces.max() >= len(xyz)):
        raise ValueError("Character triangles must reference existing positions.")
    a, b, c = xyz[faces.T]
    empty = ~np.any(np.cross(b-a, c-a), axis=1)
    # Preserve distinct UV/normal corners. Reverse faces or overlapping
    # sheets with different render IDs need an artist to choose a side.
    seen = set()
    kept = []
    for index, triangle in enumerate(triangles):
        if empty[index]:
            continue
        i, j, k = triangle
        oriented = min((i, j, k), (j, k, i), (k, i, j))
        if oriented not in seen:
            seen.add(oriented)
            kept.append(triangle)
    if not kept:
        raise ValueError("Repair the mesh before rigging. No non-degenerate triangles remain.")
    return kept, int(empty.sum()), len(triangles)-len(kept)-int(empty.sum())


def _weld(points, triangles, uvs, scale, up_axis, forward_axis):
    """Separate the continuous solve surface from indexed, seam-split render data."""
    if isinstance(scale, bool) or not isinstance(scale, Real) or not math.isfinite(scale) or scale <= 0:
        raise ValueError("Provide a positive scale to convert source units to metres.")
    up, forward = _axis(up_axis), _axis(forward_axis)
    if up @ forward:
        raise ValueError("Choose perpendicular up and forward axes.")
    basis = np.column_stack((np.cross(up, forward), up, forward))
    if uvs is not None:
        uvs = np.asarray(uvs, dtype=float)
        if uvs.shape != (len(points), 2) or not np.isfinite(uvs).all():
            raise ValueError("Provide one finite UV pair per render vertex.")
    if not triangles:
        raise ValueError("A character requires triangle geometry.")
    triangles, empty, duplicates = _clean_triangles(points, triangles)
    used = {i for face in triangles for i in face}
    render_order = [i for i in range(len(points)) if i in used]
    compact = {index: i for i, index in enumerate(render_order)}
    render_faces = [[compact[i] for i in face] for face in triangles]
    rows = np.asarray(points, dtype=float)[render_order] @ basis * float(scale)
    if not np.isfinite(rows).all():
        raise ValueError("Character positions must be finite.")
    unique = {}
    render_indices = []
    for xyz in rows.tolist():
        render_indices.append(unique.setdefault(tuple(xyz), len(unique)))
    faces = [[render_indices[i] for i in face] for face in render_faces]
    vertices = [list(p) for p in unique]
    # Validate seam joins before sending the welded graph to the contour
    # fitter or surface-distance skinning. Coincident points can otherwise
    # let weights jump from a hand to a thigh or between garment layers.
    info = inspect_mesh_topology(MeshTopology.from_data(vertices, faces))
    if info["duplicate_faces"]:
        raise ValueError("Overlapping faces after seam welding. Separate the sheets or remove duplicate faces.")
    if info["non_manifold_edges"] or info["shared_vertices"]:
        raise ValueError("Touching shells or non-manifold edges after welding. Separate parts or repair the mesh.")
    if info["zero_area_faces"]:
        raise ValueError("Repair the degenerate body triangles after unit conversion.")
    cleanup = dict(zero_area_faces=empty, duplicate_faces=duplicates, unused_vertices=len(points)-len(rows),
                   seam_corners=len(rows)-len(vertices), components=len(info["components"]),
                   boundary_edges=len(info["boundary_edges"]), winding_conflicts=len(info["winding_conflicts"]))
    return dict(vertices=vertices, faces=faces, render_indices=render_indices, render_faces=render_faces,
                uvs=uvs[render_order].tolist() if uvs is not None else None, cleanup=cleanup)


def load_character_mesh(project_root, database, source_asset_id, *, scale=1., up_axis="Y", forward_axis="Z"):
    """Capture exactly the registered revision and solve in +Y up, +Z forward metres.

    Positions come from the mesh itself. Object placement, source armatures,
    cameras and animation tracks never enter the fitting data.
    """
    record = database.asset(source_asset_id)
    if (record is None or record.status != "ready"
            or record.asset_type not in {"tc.static_mesh", "tc.skeletal_mesh", "tc.editable_mesh"}):
        raise ValueError("Choose a ready, registered static, skeletal or editable mesh.")
    root = Path(project_root).resolve(strict=True)
    source = record.source_path
    if not source.is_relative_to(root / "Assets"):
        raise ValueError("Import the character under this project's Assets folder first.")
    data = bytearray()
    observed = inspect_project_output(root, str(source), capture=data)
    if observed["state"].get("sha256") != record.content_hash:
        raise ValueError("Character source changed. Reimport the mesh before fitting.")
    try:
        points, triangles, uvs = _geometry(record, data)
        geometry = _weld(points, triangles, uvs, scale, up_axis, forward_axis)
    except (struct.error, OverflowError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError("Unreadable character topology or geometry buffer.") from exc
    if database.asset(source_asset_id) != record:
        raise ValueError("The character registration changed during fitting.")
    stem = source.resolve(strict=True).stem.removesuffix(".editmesh")
    return dict(geometry, source_hash=record.content_hash, name=_safe_asset_name(stem))
