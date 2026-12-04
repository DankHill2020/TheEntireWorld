"""Canonical static-mesh decoding, cooking and portable geometry queries."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from .asset_database_service import AssetDatabase, DerivedArtifact


class StaticMeshRuntimeService:
    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).resolve(); self.database = database

    def inspect(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id)
        if record.source_path.suffix.casefold() != ".obj":
            raise ValueError(f"Static mesh runtime decode is not registered for {record.source_path.suffix or 'this source format'}.")
        mesh = decode_obj(record.source_path.read_text(encoding="utf-8", errors="strict"))
        return {"schema": "tech_connector.static_mesh_runtime.v1", "asset_id": asset_id,
                "source_format": "obj", **mesh}

    def cook(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        mesh = self.inspect(asset_id)
        encoded = json.dumps({"platform": str(platform), "quality": str(quality), **mesh}, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(asset_id, f"static_mesh:{platform}:{quality}", encoded,
                                           metadata={"platform": platform, "quality": quality, "source_format": mesh["source_format"], "triangle_count": mesh["triangle_count"]}, extension=".tcmesh")

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        mesh = self.inspect(asset_id); runtime = dict(context or {}); result = {"status": "succeeded", "runtime_state": runtime, **mesh}
        if "ray_origin" in runtime and "ray_direction" in runtime:
            result["ray_hit"] = raycast_mesh(mesh, runtime["ray_origin"], runtime["ray_direction"], maximum_distance=float(runtime.get("maximum_distance", math.inf)))
        return result

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None or record.asset_type != "tc.static_mesh": raise KeyError(asset_id)
        return record


def decode_obj(source: str) -> dict[str, Any]:
    positions: list[list[float]] = []; texcoords: list[list[float]] = []; source_normals: list[list[float]] = []
    vertices: list[dict[str, Any]] = []; triangles: list[list[int]] = []; remap: dict[tuple[int, int, int], int] = {}
    def resolve(raw: str, size: int) -> int:
        value = int(raw); index = value - 1 if value > 0 else size + value
        if index < 0 or index >= size: raise ValueError(f"OBJ index {value} is outside a {size}-element stream.")
        return index
    for line_number, raw in enumerate(source.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"): continue
        parts = line.split(); kind = parts[0]
        if kind == "v" and len(parts) >= 4: positions.append([float(parts[1]), float(parts[2]), float(parts[3])])
        elif kind == "vt" and len(parts) >= 3: texcoords.append([float(parts[1]), float(parts[2])])
        elif kind == "vn" and len(parts) >= 4: source_normals.append(_normalize([float(parts[1]), float(parts[2]), float(parts[3])]))
        elif kind == "f":
            if len(parts) < 4: raise ValueError(f"OBJ face on line {line_number} has fewer than three corners.")
            face: list[int] = []
            for token in parts[1:]:
                fields = token.split("/"); pi = resolve(fields[0], len(positions)); ti = resolve(fields[1], len(texcoords)) if len(fields) > 1 and fields[1] else -1; ni = resolve(fields[2], len(source_normals)) if len(fields) > 2 and fields[2] else -1; key = (pi, ti, ni)
                if key not in remap:
                    remap[key] = len(vertices); vertices.append({"position": positions[pi], "uv": texcoords[ti] if ti >= 0 else [0.0, 0.0], "normal": source_normals[ni] if ni >= 0 else [0.0, 0.0, 0.0], "normal_authored": ni >= 0})
                face.append(remap[key])
            for index in range(1, len(face) - 1): triangles.append([face[0], face[index], face[index + 1]])
    if not positions or not triangles: raise ValueError("OBJ contains no renderable triangle geometry.")
    accum = [[0.0, 0.0, 0.0] for _ in vertices]
    for triangle in triangles:
        a, b, c = [vertices[index]["position"] for index in triangle]; normal = _normalize(_cross(_sub(b, a), _sub(c, a)))
        for index in triangle:
            if not vertices[index]["normal_authored"]: accum[index] = [accum[index][axis] + normal[axis] for axis in range(3)]
    for index, vertex in enumerate(vertices):
        if not vertex.pop("normal_authored"): vertex["normal"] = _normalize(accum[index])
    minimum = [min(vertex["position"][axis] for vertex in vertices) for axis in range(3)]; maximum = [max(vertex["position"][axis] for vertex in vertices) for axis in range(3)]
    return {"vertices": vertices, "triangles": triangles, "vertex_count": len(vertices), "triangle_count": len(triangles), "bounds": {"minimum": minimum, "maximum": maximum}, "has_uvs": bool(texcoords), "authored_normal_count": len(source_normals)}


def raycast_mesh(mesh: Mapping[str, Any], origin: Sequence[float], direction: Sequence[float], *, maximum_distance: float = math.inf) -> dict[str, Any] | None:
    ray_origin = [float(value) for value in origin[:3]]; ray_direction = _normalize([float(value) for value in direction[:3]]); best = None
    vertices = list(mesh.get("vertices") or ())
    for triangle_index, triangle in enumerate(mesh.get("triangles") or ()):
        a, b, c = [vertices[int(index)]["position"] for index in triangle]; edge1, edge2 = _sub(b, a), _sub(c, a); h = _cross(ray_direction, edge2); determinant = _dot(edge1, h)
        if abs(determinant) < 1e-9: continue
        inverse = 1.0 / determinant; s = _sub(ray_origin, a); u = inverse * _dot(s, h)
        if u < 0.0 or u > 1.0: continue
        q = _cross(s, edge1); v = inverse * _dot(ray_direction, q)
        if v < 0.0 or u + v > 1.0: continue
        distance = inverse * _dot(edge2, q)
        if distance < 0.0 or distance > maximum_distance or (best is not None and distance >= best["distance"]): continue
        best = {"triangle_index": triangle_index, "distance": distance, "barycentric": [1.0 - u - v, u, v], "position": [ray_origin[axis] + ray_direction[axis] * distance for axis in range(3)]}
    return best


def _sub(a, b): return [float(a[i]) - float(b[i]) for i in range(3)]
def _dot(a, b): return sum(float(a[i]) * float(b[i]) for i in range(3))
def _cross(a, b): return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
def _normalize(value):
    length = math.sqrt(_dot(value, value)); return [float(component) / length for component in value] if length > 1e-12 else [0.0, 1.0, 0.0]


__all__ = ["StaticMeshRuntimeService", "decode_obj", "raycast_mesh"]
