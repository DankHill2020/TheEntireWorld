"""Editable canonical geometry assets and loss-aware DCC geometry ingestion."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from tech_connector.game_engine.authoring.tc_mesh_modeling_service import MeshTopology, inspect_mesh_topology

from .asset_metadata_service import _write_asset_json
from .asset_family_types import CANONICAL_GEOMETRY_TYPES
from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties
from tech_connector.game_engine.runtime.canonical_geometry_runtime_service import execute_canonical_geometry


CANONICAL_GEOMETRY_SCHEMA = "tech_connector.canonical_geometry.v1"
CANONICAL_GEOMETRY_RUNTIME_SCHEMA = "tech_connector.canonical_geometry_runtime.v1"
PORTABLE_DEFORMERS = frozenset({
    "blend_shape", "skin", "lattice", "delta_mush", "smooth", "wrap", "wire",
    "bend", "twist", "squash", "taper", "wave", "cluster", "corrective",
})


# One mapping for intake, editable child ownership, and export.
_MESH_CHILDREN = (
    ("uv_sets", "tc.uv_layout", "UVs", "uv_layout_asset_id", "sets", "mesh_asset_id"),
    ("attributes", "tc.vertex_attribute_set", "Attributes", "attribute_set_asset_id", "attributes", "mesh_asset_id"),
    ("morph_targets", "tc.morph_target_set", "Morphs", "morph_target_set_asset_id", "targets", "base_mesh_asset_id"),
    ("deformers", "tc.mesh_deformer_stack", "Deformers", "deformer_stack_asset_id", "deformers", "mesh_asset_id"),
    ("lods", "tc.mesh_lod_set", "LODs", "lod_set_asset_id", "levels", "source_mesh_asset_id"),
)
_MESH_FIELDS = {"source_id", "name", "vertices", "faces", "normals", "material_asset_ids",
                "face_material_indices", *(row[0] for row in _MESH_CHILDREN)}


def _check_mesh_channels(item: Mapping[str, Any]) -> None:
    """Check associations against the current geometry before ingest or export."""
    faces = item.get("faces") or ()
    corners = sum(map(len, faces))
    slots = item.get("material_asset_ids") or ()
    assignments = item.get("face_material_indices") or ()
    if assignments and (len(assignments) != len(faces) or any(
        type(i) is not int or not 0 <= i < len(slots) for i in assignments
    )):
        raise ValueError("Face material indices must reference one valid slot per face.")
    for uv in item.get("uv_sets") or ():
        coords = uv.get("coordinates") or uv.get("uvs") or ()
        if any(len(point) < 2 or not all(math.isfinite(v) for v in point[:2]) for point in coords):
            raise ValueError("UV coordinates must have finite U and V components.")
        if "face_vertex_indices" in uv:
            indices = uv["face_vertex_indices"]
            if len(indices) != corners or any(type(i) is not int or not 0 <= i < len(coords) for i in indices):
                raise ValueError("UV indices must reference one valid coordinate per polygon corner.")
    point_count = len(item.get("vertices") or ())
    lengths = {"point": point_count, "corner": corners, "face": len(faces)}
    for attr in item.get("attributes") or ():
        expected = lengths.get(attr.get("domain"))
        if expected is not None and "values" in attr and len(attr["values"]) not in (1, expected):
            raise ValueError(f"Attribute {attr.get('name')} requires {expected} entries for this topology.")
    for target in item.get("morph_targets") or ():
        for delta in target.get("deltas") or ():
            if isinstance(delta, Mapping) and "index" in delta:
                index = delta["index"]
                if type(index) is not int or not 0 <= index < point_count:
                    raise ValueError("Morph target delta references a missing vertex.")


def _mesh_warnings(item: Mapping[str, Any], database: AssetDatabase) -> list[str]:
    source = item["source_id"]
    warnings = []
    extras = sorted(item.keys() - _MESH_FIELDS)
    if extras:
        warnings.append(f"{source}: retained as source metadata without translation: {', '.join(extras)}.")
    for slot in item.get("material_asset_ids") or ():
        if not slot or not database.asset(str(slot)):
            warnings.append(f"{source}: unresolved material '{slot}'. Only the slot reference is retained.")
    for deformer in item.get("deformers") or ():
        kind = str(deformer.get("type") or "unknown")
        if kind not in PORTABLE_DEFORMERS:
            warnings.append(f"{source}: deformer '{kind}' preserved as source-proxy/bake fallback.")
    return warnings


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
        _write_asset_json(record.source_path, payload)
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

    def inspect_mesh(self, asset_id: str) -> dict[str, Any]:
        """Return editable component IDs, box bounds and topology issues without changing the asset."""
        return inspect_mesh_topology(self.mesh_topology(asset_id))

    def export_mesh_document(self, asset_ids: Sequence[str]) -> dict[str, Any]:
        """Read editable meshes and their current channels into the DCC ingestion format."""
        meshes = []
        warnings = []
        seen = set()
        for asset_id in asset_ids:
            record = self._require(asset_id)
            if record.asset_type != "tc.editable_mesh":
                raise ValueError("Mesh export requires editable meshes.")
            data = self.properties(asset_id)
            source_id = data.get("dcc_source_id") or asset_id
            if source_id in seen:
                raise ValueError(f"Duplicate mesh source ID: {source_id}")
            seen.add(source_id)
            item = dict(data.get("dcc_extensions") or {})
            item.update({
                "source_id": source_id,
                "name": data.get("dcc_name") or record.source_path.name.split(".", 1)[0],
                "vertices": data["topology"]["vertices"],
                "faces": data["topology"]["faces"],
                "normals": data.get("normals", []),
                "material_asset_ids": data.get("material_asset_ids", []),
            })
            MeshTopology.from_data(item["vertices"], item["faces"])
            if "face_material_indices" in data:
                item["face_material_indices"] = data["face_material_indices"]
            for key, type_id, _, link, field, owner in _MESH_CHILDREN:
                child_id = data.get(link)
                if not child_id:
                    continue
                if self._require(child_id).asset_type != type_id:
                    raise ValueError(f"{source_id}: unexpected asset type for {link}.")
                child = self.properties(child_id)
                if child.get(owner) != asset_id:
                    raise ValueError(f"{source_id}: {link} belongs to a different mesh.")
                item[key] = child[field]
            _check_mesh_channels(item)
            warnings.extend(_mesh_warnings(item, self.database))
            meshes.append(item)
        return {"meshes": meshes, "warnings": warnings}

    def ingest_dcc_geometry(self, source_asset_id: str, document: Mapping[str, Any], *, folder: str | Path = "Assets/Geometry/Converted") -> GeometryIngestReceipt:
        source = self.database.asset(str(source_asset_id))
        if source is None:
            raise KeyError(f"Unknown source asset: {source_asset_id}")
        created: list[str] = []; mapping: dict[str, str] = {}; warnings: list[str] = []

        # Validate all incoming meshes before creating any files. Resolve names
        # once so two parts cannot silently overwrite the same source mapping.
        meshes = []
        seen = set()
        for row in document.get("meshes") or ():
            item = dict(row)
            source_id = str(item.get("source_id") or item.get("name") or f"mesh_{len(meshes)}")
            if source_id in seen:
                raise ValueError(f"Duplicate mesh source ID: {source_id}")
            seen.add(source_id)
            item["source_id"] = source_id
            if isinstance(item.get("attributes"), Mapping):
                # Procedural graph nodes group GeometryField records by domain and name.
                item["attributes"] = [
                    {"domain": domain, "name": name, **field}
                    for domain, fields in item["attributes"].items()
                    for name, field in fields.items()
                ]
            MeshTopology.from_data(item.get("vertices") or (), item.get("faces") or ())
            _check_mesh_channels(item)
            for key, type_id, _, _, _, _ in _MESH_CHILDREN:
                if item.get(key):
                    properties = _child_properties(type_id, "", item[key])
                    errors = [issue.message for issue in validate_canonical_geometry(type_id, properties)
                              if issue.severity == "error"]
                    if errors:
                        raise ValueError(f"{source_id}: " + " ".join(errors))
            warnings.extend(_mesh_warnings(item, self.database))
            meshes.append(item)

        other_rows = {}
        for family, prefix in (("curves", "curve"), ("surfaces", "surface"), ("instancers", "instancer")):
            other_rows[family] = []
            for row in document.get(family) or ():
                item = dict(row)
                identifier = str(item.get("source_id") or item.get("name") or f"{prefix}_{len(seen)}")
                if identifier in seen:
                    raise ValueError(f"Duplicate geometry source ID: {identifier}")
                seen.add(identifier)
                item["source_id"] = identifier
                other_rows[family].append(item)

        for item in meshes:
            source_id = item["source_id"]
            name = str(item.get("name") or "Mesh")
            properties = {
                "source_asset_id": source_asset_id,
                "dcc_source_id": source_id,
                "dcc_name": name,
                "dcc_extensions": {key: item[key] for key in item.keys() - _MESH_FIELDS},
                "topology": {"vertices": item["vertices"], "faces": item.get("faces") or []},
                "normals": item.get("normals") or [],
                "material_asset_ids": item.get("material_asset_ids") or [],
                "history": [{"operation": "dcc_ingest", "source_id": source_id}],
            }
            if "face_material_indices" in item:
                properties["face_material_indices"] = item["face_material_indices"]
            mesh = self.create("tc.editable_mesh", name, folder=folder, properties=properties)
            created.append(mesh.asset_id)
            mapping[source_id] = mesh.asset_id
            linked: dict[str, str] = {}
            for key, type_id, suffix, property_name, _, _ in _MESH_CHILDREN:
                content = item.get(key)
                if not content:
                    continue
                child_properties = _child_properties(type_id, mesh.asset_id, content)
                child = self.create(type_id, f"{name}_{suffix}", folder=folder, properties=child_properties)
                created.append(child.asset_id)
                linked[property_name] = child.asset_id
            if linked:
                self.update(mesh.asset_id, linked)

        for item in other_rows["curves"]:
            source_id = item["source_id"]
            asset = self.create("tc.curve", str(item.get("name") or "Curve"), folder=folder, properties={**item, "source_asset_id": source_asset_id})
            created.append(asset.asset_id); mapping[source_id] = asset.asset_id
        for item in other_rows["surfaces"]:
            source_id = item["source_id"]
            asset = self.create("tc.nurbs_surface", str(item.get("name") or "Surface"), folder=folder, properties={**item, "source_asset_id": source_asset_id})
            created.append(asset.asset_id); mapping[source_id] = asset.asset_id
        for item in other_rows["instancers"]:
            source_id = item["source_id"]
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
    for _, kind, _, _, field, owner in _MESH_CHILDREN:
        if type_id != kind:
            continue
        rows = deepcopy(list(content))
        if kind == "tc.mesh_deformer_stack":
            for item in rows:
                if item.get("type") not in PORTABLE_DEFORMERS:
                    item.setdefault("source_owned", True)
                    item.setdefault("bake_policy", "bake")
        return {owner: mesh_asset_id, field: rows}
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
