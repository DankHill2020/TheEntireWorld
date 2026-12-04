"""Editable canonical geometry assets and loss-aware DCC geometry ingestion."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

from tech_connector.game_engine.authoring.tc_mesh_modeling_service import MeshTopology

from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties
from tech_connector.game_engine.runtime.canonical_geometry_runtime_service import execute_canonical_geometry


CANONICAL_GEOMETRY_SCHEMA = "tech_connector.canonical_geometry.v1"
CANONICAL_GEOMETRY_RUNTIME_SCHEMA = "tech_connector.canonical_geometry_runtime.v1"
CANONICAL_GEOMETRY_TYPES = frozenset({
    "tc.editable_mesh", "tc.curve", "tc.nurbs_surface", "tc.morph_target_set",
    "tc.vertex_attribute_set", "tc.uv_layout", "tc.mesh_lod_set", "tc.instancer_set",
    "tc.mesh_deformer_stack",
    "tc.mesh_collection", "tc.subdivision_surface", "tc.point_cloud", "tc.volume_geometry",
    "tc.heightfield", "tc.cad_model", "tc.photogrammetry_source", "tc.sculpt_layer_stack",
    "tc.procedural_modeling_graph",
})
PORTABLE_DEFORMERS = frozenset({
    "blend_shape", "skin", "lattice", "delta_mush", "smooth", "wrap", "wire",
    "bend", "twist", "squash", "taper", "wave", "cluster", "corrective",
})


@dataclass(frozen=True)
class GeometryIssue:
    severity: str
    code: str
    message: str
    subject: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GeometryIngestReceipt:
    source_asset_id: str
    asset_ids: tuple[str, ...]
    source_to_asset: dict[str, str]
    warnings: tuple[str, ...]


class CanonicalGeometryService:
    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.operations = AssetOperationsService(self.project_root, database)

    def create(self, type_id: str, name: str, *, properties: Mapping[str, Any] | None = None, folder: str | Path = "Assets/Geometry"):
        resolved = str(type_id).casefold()
        if resolved not in CANONICAL_GEOMETRY_TYPES:
            raise ValueError(f"Unsupported canonical geometry type: {type_id}")
        values = default_asset_properties(resolved); values.update(deepcopy(dict(properties or {})))
        errors = [item.message for item in validate_canonical_geometry(resolved, values, self.database) if item.severity == "error"]
        if errors:
            raise ValueError("Invalid canonical geometry: " + " ".join(errors))
        receipt = self.operations.create_asset(resolved, name, folder=folder, properties=values)
        self.rebuild_dependencies(receipt.asset_id)
        return receipt

    def properties(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id)
        try:
            payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Canonical geometry asset is unreadable: {exc}") from exc
        values = default_asset_properties(record.asset_type)
        values.update(deepcopy(dict(payload.get("properties") or {})))
        return values

    def update(self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False) -> dict[str, Any]:
        record = self._require(asset_id)
        properties = default_asset_properties(record.asset_type) if replace else self.properties(asset_id)
        properties.update(deepcopy(dict(values or {})))
        errors = [item.message for item in validate_canonical_geometry(record.asset_type, properties, self.database) if item.severity == "error"]
        if errors:
            raise ValueError("Invalid canonical geometry: " + " ".join(errors))
        payload = {"schema": CANONICAL_GEOMETRY_SCHEMA, "type_id": record.asset_type, "name": record.source_path.name.split(".", 1)[0], "properties": properties}
        temporary = record.source_path.with_name(f".{record.source_path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, record.source_path)
        self.database.register_asset(record.source_path, record.asset_type, asset_id=record.asset_id, metadata=record.metadata, dependencies=self._dependency_edges(record.asset_id, properties))
        return properties

    def mesh_topology(self, asset_id: str) -> MeshTopology:
        record = self._require(asset_id)
        if record.asset_type != "tc.editable_mesh":
            raise ValueError("Asset is not an Editable Mesh.")
        topology = dict(self.properties(asset_id).get("topology") or {})
        return MeshTopology.from_data(topology.get("vertices") or (), topology.get("faces") or ())

    def replace_mesh_topology(self, asset_id: str, topology: MeshTopology, *, operation: str = "replace") -> dict[str, Any]:
        topology.validate(); values = self.properties(asset_id)
        history = list(values.get("history") or ())
        history.append({"operation": str(operation), "vertex_count": len(topology.vertices), "face_count": len(topology.faces)})
        return self.update(asset_id, {"topology": {"vertices": [list(row) for row in topology.vertices], "faces": [list(row) for row in topology.faces]}, "history": history})

    def validate(self, asset_id: str) -> list[GeometryIssue]:
        record = self._require(asset_id)
        return validate_canonical_geometry(record.asset_type, self.properties(asset_id), self.database)

    def cook(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self._require(asset_id); properties = self.properties(asset_id)
        errors = [item.message for item in validate_canonical_geometry(record.asset_type, properties, self.database) if item.severity == "error"]
        if errors:
            raise ValueError("Canonical geometry is not cookable: " + " ".join(errors))
        payload = {
            "schema": CANONICAL_GEOMETRY_RUNTIME_SCHEMA, "asset_id": asset_id,
            "type_id": record.asset_type, "platform": str(platform), "quality": str(quality),
            "properties": properties,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(asset_id, f"canonical_geometry:{platform}:{quality}", encoded, metadata={"type_id": record.asset_type, "platform": platform, "quality": quality}, extension=".tcgeom")

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        record = self._require(asset_id); issues = self.validate(asset_id)
        errors = [issue.message for issue in issues if issue.severity == "error"]
        if errors: raise ValueError("Canonical geometry is not executable: " + " ".join(errors))
        return execute_canonical_geometry(record.asset_type, self.properties(asset_id), context)

    def ingest_dcc_geometry(self, source_asset_id: str, document: Mapping[str, Any], *, folder: str | Path = "Assets/Geometry/Converted") -> GeometryIngestReceipt:
        source = self.database.asset(str(source_asset_id))
        if source is None:
            raise KeyError(f"Unknown source asset: {source_asset_id}")
        created: list[str] = []; mapping: dict[str, str] = {}; warnings: list[str] = []

        for row in document.get("meshes") or ():
            item = dict(row); source_id = str(item.get("source_id") or item.get("name") or f"mesh_{len(mapping)}")
            mesh = self.create("tc.editable_mesh", str(item.get("name") or "Mesh"), folder=folder, properties={
                "source_asset_id": source_asset_id,
                "topology": {"vertices": deepcopy(list(item.get("vertices") or ())), "faces": deepcopy(list(item.get("faces") or ()))},
                "normals": deepcopy(list(item.get("normals") or ())),
                "material_asset_ids": deepcopy(list(item.get("material_asset_ids") or ())),
                "history": [{"operation": "dcc_ingest", "source_id": source_id}],
            })
            created.append(mesh.asset_id); mapping[source_id] = mesh.asset_id
            linked: dict[str, str] = {}
            for key, type_id, suffix, property_name in (
                ("uv_sets", "tc.uv_layout", "UVs", "uv_layout_asset_id"),
                ("attributes", "tc.vertex_attribute_set", "Attributes", "attribute_set_asset_id"),
                ("morph_targets", "tc.morph_target_set", "Morphs", "morph_target_set_asset_id"),
                ("deformers", "tc.mesh_deformer_stack", "Deformers", "deformer_stack_asset_id"),
                ("lods", "tc.mesh_lod_set", "LODs", "lod_set_asset_id"),
            ):
                content = item.get(key)
                if not content:
                    continue
                child_properties = _child_properties(type_id, mesh.asset_id, content)
                child = self.create(type_id, f"{item.get('name') or 'Mesh'}_{suffix}", folder=folder, properties=child_properties)
                created.append(child.asset_id); linked[property_name] = child.asset_id
                if type_id == "tc.mesh_deformer_stack":
                    for deformer in content:
                        kind = str(dict(deformer).get("type") or "unknown")
                        if kind not in PORTABLE_DEFORMERS:
                            warnings.append(f"{source_id}: deformer '{kind}' preserved as source-proxy/bake fallback.")
            if linked:
                self.update(mesh.asset_id, linked)

        for row in document.get("curves") or ():
            item = dict(row); source_id = str(item.get("source_id") or item.get("name") or f"curve_{len(mapping)}")
            asset = self.create("tc.curve", str(item.get("name") or "Curve"), folder=folder, properties={**item, "source_asset_id": source_asset_id})
            created.append(asset.asset_id); mapping[source_id] = asset.asset_id
        for row in document.get("surfaces") or ():
            item = dict(row); source_id = str(item.get("source_id") or item.get("name") or f"surface_{len(mapping)}")
            asset = self.create("tc.nurbs_surface", str(item.get("name") or "Surface"), folder=folder, properties={**item, "source_asset_id": source_asset_id})
            created.append(asset.asset_id); mapping[source_id] = asset.asset_id
        for row in document.get("instancers") or ():
            item = dict(row); source_id = str(item.get("source_id") or item.get("name") or f"instancer_{len(mapping)}")
            prototypes = [mapping.get(str(value), str(value)) for value in item.get("prototype_asset_ids") or item.get("prototypes") or ()]
            asset = self.create("tc.instancer_set", str(item.get("name") or "Instances"), folder=folder, properties={**item, "source_asset_id": source_asset_id, "prototype_asset_ids": prototypes})
            created.append(asset.asset_id); mapping[source_id] = asset.asset_id

        return GeometryIngestReceipt(str(source_asset_id), tuple(created), mapping, tuple(warnings))

    def rebuild_dependencies(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        record = self._require(asset_id); values = self.properties(asset_id)
        edges = self._dependency_edges(asset_id, values)
        self.database.register_asset(record.source_path, record.asset_type, asset_id=record.asset_id, metadata=record.metadata, dependencies=edges)
        return tuple(edges)

    def _dependency_edges(self, asset_id: str, values: Mapping[str, Any]) -> list[tuple[str, str]]:
        fields = {
            # Mesh-owned sub-assets retain a weak owner field but do not add a reverse
            # dependency; the mesh depends on them, avoiding an artificial cycle.
            "source_asset_id": "source", "uv_layout_asset_id": "uv_layout",
            "attribute_set_asset_id": "attributes", "morph_target_set_asset_id": "morph_targets",
            "deformer_stack_asset_id": "deformers", "lod_set_asset_id": "lods",
            "control_mesh_asset_id": "control_mesh",
            "sprite_atlas_asset_id": "atlas",
        }
        candidates = [(str(values.get(key) or ""), kind) for key, kind in fields.items()]
        candidates.extend((str(value), "material") for value in values.get("material_asset_ids") or ())
        candidates.extend((str(value), "prototype") for value in values.get("prototype_asset_ids") or ())
        candidates.extend((str(value), "mesh") for value in values.get("mesh_asset_ids") or ())
        level_rows = values.get("levels") or ()
        for row in level_rows if isinstance(level_rows, (list, tuple)) else ():
            if isinstance(row, Mapping): candidates.append((str(row.get("mesh_asset_id") or ""), "lod_mesh"))
        result = []; seen = set()
        for dependency, kind in candidates:
            edge = (dependency, kind)
            if dependency and dependency != asset_id and edge not in seen and self.database.asset(dependency) is not None:
                seen.add(edge); result.append(edge)
        return result

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None: raise KeyError(f"Unknown asset: {asset_id}")
        if record.asset_type not in CANONICAL_GEOMETRY_TYPES: raise ValueError(f"Asset is not canonical geometry: {record.asset_type}")
        return record


def _child_properties(type_id: str, mesh_asset_id: str, content: Any) -> dict[str, Any]:
    if type_id == "tc.uv_layout": return {"mesh_asset_id": mesh_asset_id, "sets": deepcopy(list(content))}
    if type_id == "tc.vertex_attribute_set": return {"mesh_asset_id": mesh_asset_id, "attributes": deepcopy(list(content))}
    if type_id == "tc.morph_target_set": return {"base_mesh_asset_id": mesh_asset_id, "targets": deepcopy(list(content))}
    if type_id == "tc.mesh_deformer_stack":
        rows = []
        for value in content:
            item = deepcopy(dict(value)); kind = str(item.get("type") or "unknown")
            if kind not in PORTABLE_DEFORMERS:
                item.setdefault("source_owned", True); item.setdefault("bake_policy", "bake")
            rows.append(item)
        return {"mesh_asset_id": mesh_asset_id, "deformers": rows}
    if type_id == "tc.mesh_lod_set": return {"source_mesh_asset_id": mesh_asset_id, "levels": deepcopy(list(content))}
    raise KeyError(type_id)


def validate_canonical_geometry(type_id: str, values: Mapping[str, Any], database: AssetDatabase | None = None) -> list[GeometryIssue]:
    resolved = str(type_id).casefold(); issues: list[GeometryIssue] = []
    if resolved == "tc.editable_mesh":
        topology = dict(values.get("topology") or {})
        try: MeshTopology.from_data(topology.get("vertices") or (), topology.get("faces") or ())
        except (ValueError, TypeError, IndexError, OverflowError) as exc: issues.append(GeometryIssue("error", "invalid_topology", str(exc), "topology"))
    elif resolved == "tc.curve":
        points = list(values.get("control_points") or ()); degree = int(values.get("degree") or 1)
        if len(points) < degree + 1: issues.append(GeometryIssue("error", "insufficient_control_points", "Curve requires at least degree + 1 control points.", "control_points"))
        if str(values.get("form") or "open") not in {"open", "closed", "periodic"}: issues.append(GeometryIssue("error", "invalid_form", "Curve form must be open, closed, or periodic.", "form"))
    elif resolved == "tc.nurbs_surface":
        u_count = int(values.get("u_count") or 0); v_count = int(values.get("v_count") or 0); points = list(values.get("control_points") or ())
        if u_count <= int(values.get("u_degree") or 0) or v_count <= int(values.get("v_degree") or 0): issues.append(GeometryIssue("error", "invalid_surface_degree", "Control counts must exceed surface degrees.", "control_points"))
        if len(points) != u_count * v_count: issues.append(GeometryIssue("error", "surface_hull_size", "Control hull size must equal U count × V count.", "control_points"))
    elif resolved == "tc.morph_target_set":
        names = [str(dict(row).get("name") or "") for row in values.get("targets") or ()]
        if any(not name for name in names) or len(names) != len(set(names)): issues.append(GeometryIssue("error", "morph_names", "Morph target names must be non-empty and unique.", "targets"))
    elif resolved == "tc.vertex_attribute_set":
        for index, row in enumerate(values.get("attributes") or ()):
            item = dict(row)
            if str(item.get("domain") or "") not in {"point", "corner", "edge", "face", "object"}: issues.append(GeometryIssue("error", "attribute_domain", "Attribute domain must be point, corner, edge, face, or object.", f"attributes[{index}]"))
    elif resolved == "tc.uv_layout":
        names = [str(dict(row).get("name") or "") for row in values.get("sets") or ()]
        if any(not name for name in names) or len(names) != len(set(names)): issues.append(GeometryIssue("error", "uv_names", "UV set names must be non-empty and unique.", "sets"))
    elif resolved == "tc.mesh_lod_set":
        thresholds = [float(dict(row).get("screen_size", 1.0)) for row in values.get("levels") or ()]
        if thresholds and any(not math.isfinite(value) or value < 0.0 or value > 1.0 for value in thresholds): issues.append(GeometryIssue("error", "lod_threshold", "LOD screen sizes must be finite values from 0 to 1.", "levels"))
        if thresholds != sorted(thresholds, reverse=True): issues.append(GeometryIssue("error", "lod_order", "LOD levels must be ordered from highest to lowest screen size.", "levels"))
    elif resolved == "tc.instancer_set":
        prototypes = list(values.get("prototype_asset_ids") or ())
        for index, row in enumerate(values.get("instances") or ()):
            prototype = int(dict(row).get("prototype_index", -1))
            if prototype < 0 or prototype >= len(prototypes): issues.append(GeometryIssue("error", "instance_prototype", "Instance references an invalid prototype index.", f"instances[{index}]"))
    elif resolved == "tc.mesh_deformer_stack":
        for index, row in enumerate(values.get("deformers") or ()):
            item = dict(row); kind = str(item.get("type") or "")
            if not kind: issues.append(GeometryIssue("error", "deformer_type", "Deformer type is required.", f"deformers[{index}]"))
            elif kind not in PORTABLE_DEFORMERS and not (item.get("source_owned") or item.get("bake_policy")): issues.append(GeometryIssue("error", "unsupported_deformer_policy", f"Unsupported deformer '{kind}' requires source_owned or bake_policy.", f"deformers[{index}]"))
            elif kind not in PORTABLE_DEFORMERS: issues.append(GeometryIssue("warning", "source_proxy_deformer", f"Deformer '{kind}' requires source evaluation or baking.", f"deformers[{index}]"))
    elif resolved == "tc.subdivision_surface":
        if int(values.get("levels", -1)) < 0: issues.append(GeometryIssue("error", "subdivision_levels", "Subdivision levels cannot be negative.", "levels"))
        if str(values.get("scheme") or "") not in {"catmull_clark", "loop", "bilinear"}: issues.append(GeometryIssue("error", "subdivision_scheme", "Choose Catmull-Clark, Loop, or bilinear subdivision.", "scheme"))
    elif resolved == "tc.point_cloud":
        if int(values.get("point_count", 0)) < 0: issues.append(GeometryIssue("error", "point_count", "Point count cannot be negative.", "point_count"))
    elif resolved == "tc.volume_geometry":
        voxel = values.get("voxel_size") or ()
        if len(voxel) != 3 or any(float(value) <= 0 for value in voxel): issues.append(GeometryIssue("error", "voxel_size", "Voxel size must contain three positive values.", "voxel_size"))
    elif resolved == "tc.heightfield":
        dimensions = values.get("dimensions") or ()
        if len(dimensions) != 2 or any(int(value) < 1 for value in dimensions): issues.append(GeometryIssue("error", "heightfield_dimensions", "Heightfield dimensions must be positive.", "dimensions"))
    elif resolved == "tc.cad_model":
        tessellation = dict(values.get("tessellation") or {})
        if float(tessellation.get("chord_tolerance", 0)) <= 0: issues.append(GeometryIssue("error", "cad_tolerance", "CAD chord tolerance must be positive.", "tessellation"))
    elif resolved == "tc.sculpt_layer_stack":
        if int(values.get("subdivision_levels", -1)) < 0: issues.append(GeometryIssue("error", "sculpt_levels", "Sculpt subdivision levels cannot be negative.", "subdivision_levels"))
    elif resolved == "tc.procedural_modeling_graph":
        ids = [str(dict(row).get("id") or "") for row in values.get("nodes") or ()]
        if any(not item for item in ids) or len(ids) != len(set(ids)): issues.append(GeometryIssue("error", "node_ids", "Modeling node IDs must be unique and non-empty.", "nodes"))
        if str(values.get("output_node_id") or "") not in ids: issues.append(GeometryIssue("error", "output_node", "Output node must reference a graph node.", "output_node_id"))
    if database is not None:
        reference_keys = ("source_asset_id", "base_mesh_asset_id", "mesh_asset_id", "source_mesh_asset_id", "control_mesh_asset_id")
        for key in reference_keys:
            reference = str(values.get(key) or "")
            if reference and database.asset(reference) is None: issues.append(GeometryIssue("error", "missing_reference", f"Referenced asset does not exist: {reference}", key))
    return issues


__all__ = [
    "CANONICAL_GEOMETRY_RUNTIME_SCHEMA", "CANONICAL_GEOMETRY_SCHEMA", "CANONICAL_GEOMETRY_TYPES",
    "PORTABLE_DEFORMERS", "CanonicalGeometryService", "GeometryIngestReceipt", "GeometryIssue",
    "validate_canonical_geometry",
]
