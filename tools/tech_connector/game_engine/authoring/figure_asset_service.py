"""Publish an editable Garden level from the portable, Z-up figure contract.

Each part is a static mesh actor. Its pivot stays at the authored origin, so
the same local geometry is usable by the viewport and by the native player.
"""
from __future__ import annotations

from copy import deepcopy
from itertools import product
import math
from pathlib import Path
import re
from uuid import UUID, uuid5

from blender_tools.asset_assembly import _cross, _members, _unit, _unit_mesh, validate_asset
from blender_tools.figure_profiles import FIGURE_SHAPES
from tech_connector.services.state_inspection import _file_identity, _project_target

from ..assets.asset_batch_readback import Review, _bytes, _hash, _publication_keys, active_review, publish
from ..assets.asset_database_service import AssetDatabase
from ..assets.static_mesh_runtime_service import decode_obj
from ..assets.validation_world_service import _archive, _check_archive
from ..scene.federated_scene_service import FederatedSceneDocument, load_federated_scene
from .tc_mesh_modeling_service import MeshTopology


_METHOD = "build_figure"
_SHAPES = frozenset(FIGURE_SHAPES).union({"box", "cylinder", "cone", "sphere", "torus"})


def _level_path(root, name):
    if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,27}", name)
            or re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", name, re.I)):
        raise ValueError("Use a unique figure name of up to 28 letters, digits and underscores.")
    return _project_target(root, str(root / "Assets" / "Figures" / name / (name + ".tcscene")))


def _garden(point):
    x, y, z = point
    return [x, z, -y]


def _oriented(part, points):
    """Apply the local XYZ orientation before converting to Garden's Y-up frame."""
    rx, ry, rz = map(math.radians, part.get("rotation", (0, 0, 0)))
    cx, cy, cz = map(math.cos, (rx, ry, rz))
    sx, sy, sz = map(math.sin, (rx, ry, rz))
    for point in points:
        x, y, z = (v * extent for v, extent in zip(point, part["size"]))
        y, z = y * cx - z * sx, y * sx + z * cx
        x, z = x * cy + z * sy, z * cy - x * sy
        yield x * cz - y * sz, x * sz + y * cz, z


def _geometry(part):
    vertices, faces = _unit_mesh(part["shape"])
    return MeshTopology.from_data(map(_garden, _oriented(part, vertices)), faces)


def _obj(mesh, flat):
    lines = ["v {} {} {}".format(*point) for point in mesh.vertices]
    for index, face in enumerate(mesh.faces, 1):
        suffix = ""
        if flat:
            a, b, c = (mesh.vertices[i] for i in face[:3])
            normal = _unit(_cross(tuple(y - x for x, y in zip(a, b)), tuple(z - x for x, z in zip(a, c))))
            lines.append("vn {} {} {}".format(*normal))
            suffix = f"//{index}"
        lines.append("f " + " ".join(str(i + 1) + suffix for i in face))
    return ("\n".join(lines) + "\n").encode("ascii")


def _check_mesh(data, mesh):
    """Run the runtime decoder and check every triangle, including winding."""
    decoded = decode_obj(data.decode("ascii"))
    triangles = iter(decoded["triangles"])
    positions = [tuple(row["position"]) for row in decoded["vertices"]]
    for face in mesh.faces:
        for offset in range(1, len(face) - 1):
            expected = (mesh.vertices[face[0]], mesh.vertices[face[offset]], mesh.vertices[face[offset + 1]])
            if tuple(positions[i] for i in next(triangles, ())) != expected:
                raise ValueError("The saved triangles do not match the requested figure geometry.")
    if next(triangles, None) is not None:
        raise ValueError("The saved mesh has unexpected triangles.")


def _render(path, material):
    result = {
        "mesh": str(path), "preserve_source_units": True, "visible": True,
        "material": material["name"], "base_color": material["color"],
        "metallic": material["metallic"], "roughness": material["roughness"],
    }
    if "emission" in material:
        result["emission_color"] = [v * material["emission"] for v in material["color"]]
    if "bump" in material:
        result["micro_normal_strength"] = material["bump"]
    return result


class FigureReview(Review):
    """Bind approval, atomic publication and interrupted-call readback to one assembly."""

    def __init__(self, root, method, params, publication=None, database=None):
        if method != _METHOD or set(params) != {"name", "materials", "parts"}:
            raise ValueError("Expected a figure name, materials and parts.")
        self._initialize(root, method, params, publication, database)
        name = self.params["name"]
        self.path = _level_path(self.root, name)
        validate_asset(**self.params)
        materials = {row["name"]: row for row in self.params["materials"]}
        for rows in (self.params["parts"], self.params["materials"]):
            if len({row["name"].casefold() for row in rows}) != len(rows):
                raise ValueError("Garden actor and material names must be distinct regardless of case.")
        entities, corners, links = [], [], []
        vertex_count = polygon_count = 0
        for index, (part, repeat, label) in enumerate(_members(self.params["parts"])):
            if part["shape"] not in _SHAPES or "bevel" in part:
                raise ValueError("Use a figure profile or an unbevelled primitive.")
            path = _project_target(self.root, str(self.path.with_name(f"SM_{index:03}_{label}.obj")))
            mesh = _geometry(part)
            flat = part["shape"].startswith("facet_") or part["shape"] == "box"
            content = _obj(mesh, flat)
            self.documents[path] = ({"type_id": "tc.static_mesh", "source_bytes": content},
                                    {"importer_settings": {}}, [])
            links.append((path, "actor_mesh:" + label))
            location = [a + repeat * delta for a, delta in zip(part["location"], part.get("step", (0, 0, 0)))]
            entities.append({
                "entity_id": uuid5(UUID(self.publication), label).hex, "name": label, "role": "static_mesh",
                "transform": {"position": _garden(location), "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                "render": _render(path, materials[part["material"]]),
            })
            vertex_count += len(mesh.vertices)
            polygon_count += len(mesh.faces)
            for point in _oriented(part, product((-0.5, 0.5), repeat=3)):
                corners.append(tuple(a + b for a, b in zip(location, point)))
        scene = FederatedSceneDocument(
            name=name, scene_id=str(uuid5(UUID(self.publication), "level")),
            metadata={"runtime_world": {
                "entities": entities, "figure": {"publication": self.publication, "source": self.params},
            }},
        )
        self.manifest = scene.to_dict()
        archive = _archive(scene)
        _check_archive(archive, self.manifest)
        keys = _publication_keys(self.publication, [*self.documents, self.path])
        edges = sorted((keys[path], relation) for path, relation in links)
        self.documents[self.path] = ({"type_id": "tc.level", "source_bytes": archive}, {}, edges)
        self.conversion = {
            "ok": True, **self.params, "level_asset_id": keys[self.path], "path": str(self.path),
            "material_count": len(materials), "part_count": len(self.params["parts"]),
            "object_count": len(entities), "vertices": vertex_count, "polygons": polygon_count,
            "has_geometry": bool(vertex_count and polygon_count),
            "world_bounds": [[fn(axis) for axis in zip(*corners)] for fn in (min, max)],
        }
        self._approved = _hash(_bytes([self.expected(), self.conversion]))

    def read(self):
        observed = super().read()
        if observed["outputs"][str(self.path)] is None:
            return observed
        digest = _hash(self.documents[self.path][0]["source_bytes"])
        saved, blobs = load_federated_scene(self.path, expected_sha256=digest)
        if blobs or _bytes(saved.to_dict()) != _bytes(self.manifest):
            raise ValueError("The saved figure actors, transforms or shaders differ from the requested level.")
        for actor, (part, _, _) in zip(saved.metadata["runtime_world"]["entities"], _members(self.params["parts"])):
            path = _project_target(self.root, actor["render"]["mesh"])
            _check_mesh(path.read_bytes(), _geometry(part))
        if any(list(_file_identity(Path(path)) or ()) != revision
               for path, revision in observed["file_revisions"].items()):
            raise ValueError("The figure changed during inspection.")
        return observed


def _saved_figure(result):
    """Publish the same explicit readback fields on creation and after reopening."""
    return dict(
        ok=result["ok"], name=result["name"], path=result["path"], level_asset_id=result["level_asset_id"],
        parts=deepcopy(result["parts"]), materials=deepcopy(result["materials"]),
        material_count=result["material_count"], part_count=result["part_count"],
        object_count=result["object_count"], vertices=result["vertices"], polygons=result["polygons"],
        has_geometry=result["has_geometry"], world_bounds=deepcopy(result["world_bounds"]),
    )


def build_figure(name: str, materials: list, parts: list, *, project_root, database=None) -> dict:
    """Create a new level and its component meshes, refusing any occupied output."""
    root = Path(project_root).resolve(strict=True)
    params = {"name": name, "materials": materials, "parts": parts}
    db = database or AssetDatabase(_project_target(root, str(root / ".tech_connector" / "assets.sqlite3")))
    review = active_review(_METHOD, root) or FigureReview(root, _METHOD, params, database=db.database_path)
    if _bytes(review.params) != _bytes(params):
        raise ValueError("The figure changed after its creation was approved.")
    with review.guard():
        publish(db, review.documents)
    return _saved_figure(review.conversion)


def inspect_figure(name: str, *, project_root, database=None) -> dict:
    """Verify saved actors against their registered, revision-bound mesh assets."""
    root = Path(project_root).resolve(strict=True)
    path = _level_path(root, name)
    db_path = database.database_path if database is not None else root / ".tech_connector" / "assets.sqlite3"
    with AssetDatabase.read_only_snapshot(_project_target(root, str(db_path))) as snapshot:
        record = snapshot.asset_for_path(path)
        if record is None or record.asset_type != "tc.level":
            raise ValueError("No registered figure level named " + name)
        saved, _ = load_federated_scene(path, expected_sha256=record.content_hash)
    figure = saved.metadata.get("runtime_world", {}).get("figure") or {}
    if not isinstance(figure.get("source"), dict) or figure["source"].get("name") != name:
        raise ValueError("The level does not identify the requested figure.")
    review = FigureReview(root, _METHOD, figure["source"], publication=figure["publication"], database=db_path)
    observed = review.read()
    observed.pop("file_revisions", None)
    if observed != review.expected():
        raise ValueError("One or more saved assets differ from the registered figure.")
    return _saved_figure(review.conversion)
