"""First-class rig authoring assets built from preserved DCC relationships."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
from typing import Any, Iterable, Mapping

from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties


RIG_ASSET_SCHEMA = "tech_connector.rig_asset.v1"
RIG_RUNTIME_SCHEMA = "tech_connector.rig_runtime.v1"
RIG_MAPPING_MARKER_SCHEMA = "tech_connector.rig_mapping_identity.v1"
RIG_ASSET_TYPES = frozenset({
    "tc.rig_definition", "tc.rig_mapping", "tc.rig_module", "tc.control_shape_library",
    "tc.constraint_graph", "tc.deformer_graph", "tc.corrective_shape_set", "tc.pose_library",
    "tc.rig_test_pose_set", "tc.rig_calibration_profile",
})
IK_SOLVERS = ("two_bone", "fabrik", "ccd", "spline", "full_body")
CONTROL_RIG_NODE_TYPES = (
    "control", "get_transform", "set_transform", "two_bone_ik", "fabrik", "aim",
    "parent_constraint", "blend_transform", "float_math", "vector_math", "sequence", "output_pose",
)
PORTABLE_CONSTRAINTS = frozenset({
    "parent", "point", "orient", "scale", "aim", "pole_vector", "matrix", "ik", "space_switch",
})
PORTABLE_RIG_DEFORMERS = frozenset({
    "skin", "blend_shape", "corrective", "lattice", "delta_mush", "smooth", "wrap", "wire",
    "cluster", "muscle", "jiggle", "flesh", "bend", "twist", "squash", "taper", "wave",
})


@dataclass(frozen=True)
class RigAssetIssue:
    severity: str
    code: str
    message: str
    fix: str = ""
    subject: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RigIngestReceipt:
    source_asset_id: str
    rig_definition_asset_id: str
    asset_ids: tuple[str, ...]
    match_mode: str
    warnings: tuple[str, ...]


class RigAssetService:
    """Own editable rig intent independently from a live DCC bridge."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.operations = AssetOperationsService(self.project_root, database)

    def create(
        self, type_id: str, name: str, *, properties: Mapping[str, Any] | None = None,
        folder: str | Path = "Assets/Rigging",
    ):
        resolved = str(type_id).casefold()
        if resolved not in RIG_ASSET_TYPES:
            raise ValueError(f"Unsupported rig asset type: {type_id}")
        values = default_asset_properties(resolved)
        values.update(deepcopy(dict(properties or {})))
        errors = [item.message for item in validate_rig_asset(resolved, values, self.database) if item.severity == "error"]
        if errors:
            raise ValueError("Invalid rig asset: " + " ".join(errors))
        receipt = self.operations.create_asset(resolved, name, folder=folder, properties=values)
        self.rebuild_dependencies(receipt.asset_id)
        return receipt

    def properties(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id)
        try:
            payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Rig asset is unreadable: {exc}") from exc
        values = default_asset_properties(record.asset_type)
        values.update(deepcopy(dict(payload.get("properties") or {})))
        return values

    def update(self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False) -> dict[str, Any]:
        record = self._require(asset_id)
        properties = default_asset_properties(record.asset_type) if replace else self.properties(asset_id)
        properties.update(deepcopy(dict(values or {})))
        errors = [item.message for item in validate_rig_asset(record.asset_type, properties, self.database) if item.severity == "error"]
        if errors:
            raise ValueError("Invalid rig asset: " + " ".join(errors))
        payload = {
            "schema": RIG_ASSET_SCHEMA, "type_id": record.asset_type,
            "name": record.source_path.name.split(".", 1)[0], "properties": properties,
        }
        temporary = record.source_path.with_name(f".{record.source_path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, record.source_path)
        self.database.register_asset(
            record.source_path, record.asset_type, asset_id=record.asset_id,
            metadata=record.metadata, dependencies=self._dependency_edges(record.asset_id, properties),
        )
        return properties

    def validate(self, asset_id: str) -> list[RigAssetIssue]:
        record = self._require(asset_id)
        return validate_rig_asset(record.asset_type, self.properties(asset_id), self.database)

    def cook(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self._require(asset_id)
        properties = self.properties(asset_id)
        errors = [item.message for item in validate_rig_asset(record.asset_type, properties, self.database) if item.severity == "error"]
        if errors:
            raise ValueError("Rig asset is not cookable: " + " ".join(errors))
        payload = {
            "schema": RIG_RUNTIME_SCHEMA, "asset_id": asset_id, "type_id": record.asset_type,
            "platform": str(platform), "quality": str(quality),
            "dependencies": [
                {"asset_id": dependency, "kind": kind}
                for dependency, kind in self.database.dependency_edges(asset_id)
            ],
            "properties": properties,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(
            asset_id, f"rig_asset:{platform}:{quality}", encoded,
            metadata={"type_id": record.asset_type, "platform": platform, "quality": quality},
            extension=".tcrig",
        )

    def ingest_dcc_rig(
        self, source_asset_id: str, document: Mapping[str, Any], *,
        folder: str | Path = "Assets/Rigging/Converted",
    ) -> RigIngestReceipt:
        source = self.database.asset(str(source_asset_id))
        if source is None:
            raise KeyError(f"Unknown source asset: {source_asset_id}")
        marker = dict(document.get("rig_mapping_identity") or {})
        marker_match = str(marker.get("schema") or "") == RIG_MAPPING_MARKER_SCHEMA
        match_mode = "mapping_system" if marker_match else "auto_detected"
        name = str(document.get("name") or "ConvertedRig")
        created: list[str] = []
        warnings: list[str] = []

        definition = self.create("tc.rig_definition", name, folder=folder, properties={
            "source_asset_id": source_asset_id, "match_mode": match_mode,
            "mapping_identity": marker, "root_node": str(document.get("root_node") or ""),
            "joints": _rows(document.get("joints")), "controls": _rows(document.get("controls")),
            "custom_attributes": _rows(document.get("custom_attributes")),
            "evaluation_order": [str(value) for value in document.get("evaluation_order") or ()],
            "unsupported_nodes": _preserve_unsupported(document.get("unsupported_nodes")),
        })
        created.append(definition.asset_id)

        mapping = self.create("tc.rig_mapping", f"{name}_Mapping", folder=folder, properties={
            "rig_definition_asset_id": definition.asset_id, "match_mode": match_mode,
            "mapping_identity": marker, "roles": deepcopy(dict(document.get("mapping") or {})),
            "confidence": float(document.get("mapping_confidence", 1.0 if marker_match else 0.0)),
            "unmapped_nodes": [str(value) for value in document.get("unmapped_nodes") or ()],
        })
        created.append(mapping.asset_id)

        shapes = self.create("tc.control_shape_library", f"{name}_ControlShapes", folder=folder, properties={
            "rig_definition_asset_id": definition.asset_id, "shapes": _rows(document.get("control_shapes")),
            "source_colors": deepcopy(dict(document.get("control_colors") or {})),
        })
        created.append(shapes.asset_id)

        constraints = []
        for row in _rows(document.get("constraints")):
            item = deepcopy(row); kind = str(item.get("type") or "unknown")
            if kind not in PORTABLE_CONSTRAINTS:
                item.setdefault("source_owned", True); item.setdefault("bake_policy", "bake_animation")
                warnings.append(f"Constraint '{item.get('name') or kind}' ({kind}) is preserved with a bake fallback.")
            constraints.append(item)
        constraint_graph = self.create("tc.constraint_graph", f"{name}_Constraints", folder=folder, properties={
            "rig_definition_asset_id": definition.asset_id, "constraints": constraints,
            "connections": _rows(document.get("constraint_connections")),
        })
        created.append(constraint_graph.asset_id)

        deformers = []
        for row in _rows(document.get("deformers")):
            item = deepcopy(row); kind = str(item.get("type") or "unknown")
            if kind not in PORTABLE_RIG_DEFORMERS:
                item.setdefault("source_owned", True); item.setdefault("bake_policy", "geometry_cache")
                warnings.append(f"Deformer '{item.get('name') or kind}' ({kind}) is preserved with a cache/bake fallback.")
            deformers.append(item)
        deformer_graph = self.create("tc.deformer_graph", f"{name}_Deformers", folder=folder, properties={
            "rig_definition_asset_id": definition.asset_id, "deformers": deformers,
            "connections": _rows(document.get("deformer_connections")),
            "evaluation_order": [str(value) for value in document.get("deformer_evaluation_order") or ()],
        })
        created.append(deformer_graph.asset_id)

        correctives = self.create("tc.corrective_shape_set", f"{name}_Correctives", folder=folder, properties={
            "rig_definition_asset_id": definition.asset_id,
            "base_mesh_asset_id": str(document.get("base_mesh_asset_id") or ""),
            "shapes": _rows(document.get("corrective_shapes")),
            "drivers": _rows(document.get("corrective_drivers")),
        })
        created.append(correctives.asset_id)

        module_ids: list[str] = []
        for index, row in enumerate(_rows(document.get("modules"))):
            module = self.create("tc.rig_module", str(row.get("name") or f"{name}_Module{index + 1}"), folder=folder, properties={
                **row, "rig_definition_asset_id": definition.asset_id,
            })
            created.append(module.asset_id); module_ids.append(module.asset_id)

        pose_library = self.create("tc.pose_library", f"{name}_Poses", folder=folder, properties={
            "rig_definition_asset_id": definition.asset_id, "poses": _rows(document.get("poses")),
        })
        test_poses = self.create("tc.rig_test_pose_set", f"{name}_Tests", folder=folder, properties={
            "rig_definition_asset_id": definition.asset_id,
            "tests": _rows(document.get("test_poses")) or _default_test_poses(document),
        })
        calibration = self.create("tc.rig_calibration_profile", f"{name}_Calibration", folder=folder, properties={
            "rig_definition_asset_id": definition.asset_id,
            "neutral_pose": deepcopy(dict(document.get("neutral_pose") or {})),
            "measurements": deepcopy(dict(document.get("measurements") or {})),
            "axis_conventions": deepcopy(dict(document.get("axis_conventions") or {})),
        })
        created.extend((pose_library.asset_id, test_poses.asset_id, calibration.asset_id))

        self.update(definition.asset_id, {
            "mapping_asset_id": mapping.asset_id, "module_asset_ids": module_ids,
            "control_shape_library_asset_id": shapes.asset_id,
            "constraint_graph_asset_id": constraint_graph.asset_id,
            "deformer_graph_asset_id": deformer_graph.asset_id,
            "corrective_shape_set_asset_id": correctives.asset_id,
            "pose_library_asset_id": pose_library.asset_id,
            "test_pose_set_asset_id": test_poses.asset_id,
            "calibration_profile_asset_id": calibration.asset_id,
        })
        if not marker_match:
            warnings.append("No TC mapping marker matched; preserved graph relationships were converted using auto-detection and require validation.")
        return RigIngestReceipt(source_asset_id, definition.asset_id, tuple(created), match_mode, tuple(warnings))

    def rebuild_dependencies(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        record = self._require(asset_id); values = self.properties(asset_id)
        edges = self._dependency_edges(asset_id, values)
        self.database.register_asset(
            record.source_path, record.asset_type, asset_id=record.asset_id,
            metadata=record.metadata, dependencies=edges,
        )
        return tuple(edges)

    def _dependency_edges(self, asset_id: str, values: Mapping[str, Any]) -> list[tuple[str, str]]:
        fields = {
            "source_asset_id": "source", "skeleton_asset_id": "skeleton",
            "mapping_asset_id": "mapping", "control_shape_library_asset_id": "control_shapes",
            "constraint_graph_asset_id": "constraints", "deformer_graph_asset_id": "deformers",
            "corrective_shape_set_asset_id": "correctives", "pose_library_asset_id": "poses",
            "test_pose_set_asset_id": "tests", "calibration_profile_asset_id": "calibration",
            "base_mesh_asset_id": "base_mesh",
        }
        candidates = [(str(values.get(key) or ""), kind) for key, kind in fields.items()]
        candidates.extend((str(value), "module") for value in values.get("module_asset_ids") or ())
        result: list[tuple[str, str]] = []; seen: set[tuple[str, str]] = set()
        for dependency, kind in candidates:
            edge = (dependency, kind)
            if dependency and dependency != asset_id and edge not in seen and self.database.asset(dependency) is not None:
                seen.add(edge); result.append(edge)
        return result

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None:
            raise KeyError(f"Unknown asset: {asset_id}")
        if record.asset_type not in RIG_ASSET_TYPES:
            raise ValueError(f"Asset is not a first-class rig asset: {record.asset_type}")
        return record


def validate_rig_asset(type_id: str, values: Mapping[str, Any], database: AssetDatabase | None = None) -> list[RigAssetIssue]:
    resolved = str(type_id).casefold(); issues: list[RigAssetIssue] = []
    if resolved == "tc.rig_definition":
        joints = _rows(values.get("joints")); controls = _rows(values.get("controls"))
        _unique_named(joints, "joint", issues); _unique_named(controls, "control", issues)
        joint_names = {str(row.get("name") or "") for row in joints}
        for index, row in enumerate(joints):
            parent = str(row.get("parent") or "")
            if parent and parent not in joint_names:
                issues.append(RigAssetIssue("error", "missing_parent", f"Joint '{row.get('name')}' references missing parent '{parent}'.", f"joints[{index}]"))
        if _has_parent_cycle(joints):
            issues.append(RigAssetIssue("error", "joint_cycle", "Joint hierarchy contains a parent cycle.", "joints"))
        if str(values.get("match_mode") or "") not in {"mapping_system", "auto_detected", "custom"}:
            issues.append(RigAssetIssue("error", "match_mode", "Rig match mode must be mapping_system, auto_detected, or custom.", "match_mode"))
    elif resolved == "tc.rig_mapping":
        roles = dict(values.get("roles") or {})
        if any(not str(key) or not str(value) for key, value in roles.items()):
            issues.append(RigAssetIssue("error", "mapping_roles", "Mapping roles and node names must be non-empty.", "roles"))
        confidence = float(values.get("confidence", 0.0))
        if confidence < 0.0 or confidence > 1.0:
            issues.append(RigAssetIssue("error", "mapping_confidence", "Mapping confidence must be between 0 and 1.", "confidence"))
    elif resolved == "tc.rig_module":
        if not str(values.get("module_type") or values.get("type") or ""):
            issues.append(RigAssetIssue("error", "module_type", "Rig module requires a module type.", "module_type"))
    elif resolved == "tc.control_shape_library":
        _unique_named(_rows(values.get("shapes")), "control shape", issues)
    elif resolved == "tc.constraint_graph":
        _unique_named(_rows(values.get("constraints")), "constraint", issues)
    elif resolved == "tc.deformer_graph":
        _unique_named(_rows(values.get("deformers")), "deformer", issues)
        for index, row in enumerate(_rows(values.get("deformers"))):
            if bool(row.get("source_owned")) and not str(row.get("bake_policy") or ""):
                issues.append(RigAssetIssue("error", "missing_fallback", "Source-owned deformers require an explicit bake policy.", f"deformers[{index}]"))
    elif resolved == "tc.corrective_shape_set":
        _unique_named(_rows(values.get("shapes")), "corrective shape", issues)
    elif resolved == "tc.pose_library":
        _unique_named(_rows(values.get("poses")), "pose", issues)
    elif resolved == "tc.rig_test_pose_set":
        _unique_named(_rows(values.get("tests")), "test pose", issues)
    elif resolved == "tc.rig_calibration_profile":
        if not isinstance(values.get("measurements"), Mapping):
            issues.append(RigAssetIssue("error", "measurements", "Calibration measurements must be a named value map.", "measurements"))

    if database is not None:
        for key in (
            "source_asset_id", "skeleton_asset_id", "mapping_asset_id", "control_shape_library_asset_id",
            "constraint_graph_asset_id", "deformer_graph_asset_id", "corrective_shape_set_asset_id",
            "pose_library_asset_id", "test_pose_set_asset_id", "calibration_profile_asset_id", "base_mesh_asset_id",
        ):
            asset_id = str(values.get(key) or "")
            if asset_id and database.asset(asset_id) is None:
                issues.append(RigAssetIssue("error", "missing_dependency", f"{key} references an unknown asset.", key))
    return issues


def _rows(value: Any) -> list[dict[str, Any]]:
    return [deepcopy(dict(row)) for row in value or () if isinstance(row, Mapping)]


def _preserve_unsupported(value: Any) -> list[dict[str, Any]]:
    rows = _rows(value)
    for row in rows:
        row.setdefault("source_owned", True); row.setdefault("bake_policy", "preserve_or_bake")
    return rows


def _unique_named(rows: list[dict[str, Any]], label: str, issues: list[RigAssetIssue]) -> None:
    names = [str(row.get("name") or row.get("id") or "") for row in rows]
    if any(not name for name in names):
        issues.append(RigAssetIssue("error", "missing_name", f"Every {label} requires a stable name or ID.", label))
    if len(names) != len(set(names)):
        issues.append(RigAssetIssue("error", "duplicate_name", f"{label.title()} names must be unique.", label))


def _has_parent_cycle(joints: list[dict[str, Any]]) -> bool:
    parents = {str(row.get("name") or ""): str(row.get("parent") or "") for row in joints}
    for name in parents:
        visited: set[str] = set(); current = name
        while current:
            if current in visited:
                return True
            visited.add(current); current = parents.get(current, "")
    return False


def _default_test_poses(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {"name": "Neutral", "pose": deepcopy(dict(document.get("neutral_pose") or {})), "purpose": "bind_and_rest_validation"},
        {"name": "Control Sweep", "pose": {}, "purpose": "control_range_and_dependency_validation"},
    ]


# Compatibility contracts for the existing Control Rig / IK Rig / Retargeter APIs.
def automatic_ik_chains(bones: Iterable[Mapping[str, Any] | str]) -> list[dict[str, Any]]:
    rows: list[dict[str, str]] = []
    for value in bones:
        if isinstance(value, Mapping):
            name = str(value.get("name") or value.get("id") or "").strip()
            parent = str(value.get("parent") or value.get("parent_id") or "").strip()
        else:
            name, parent = str(value).strip(), ""
        if name:
            rows.append({"name": name, "parent": parent})
    names = {item["name"] for item in rows}

    def find(*tokens: str) -> str:
        candidates = [name for name in names if all(token in name.casefold() for token in tokens)]
        return sorted(candidates, key=lambda value: (len(value), value.casefold()))[0] if candidates else ""

    definitions = (
        ("Left Arm", find("upperarm", "l"), find("hand", "l"), "two_bone"),
        ("Right Arm", find("upperarm", "r"), find("hand", "r"), "two_bone"),
        ("Left Leg", find("thigh", "l"), find("foot", "l"), "two_bone"),
        ("Right Leg", find("thigh", "r"), find("foot", "r"), "two_bone"),
        ("Spine", find("pelvis"), find("head"), "fabrik"),
    )
    return [
        {"name": name, "start_bone": start, "end_bone": end, "solver": solver,
         "goal": name.replace(" ", "_") + "_Goal", "pole": name.replace(" ", "_") + "_Pole",
         "settings": {"iterations": 12, "precision": 0.001, "stretch": 0.0}}
        for name, start, end, solver in definitions if start and end and start != end
    ]


def validate_control_rig_properties(properties: Mapping[str, Any]) -> tuple[RigAssetIssue, ...]:
    values = dict(properties or {}); issues: list[RigAssetIssue] = []
    if not values.get("skeleton_id"):
        issues.append(RigAssetIssue("error", "missing_skeleton", "Assign the Skeleton evaluated by this Control Rig."))
    graph = dict(values.get("graph") or {})
    nodes = [dict(item) for item in graph.get("nodes") or () if isinstance(item, Mapping)]
    node_ids = [str(item.get("id") or "") for item in nodes]
    if not nodes:
        issues.append(RigAssetIssue("warning", "empty_graph", "Control Rig contains no graph nodes.", "Add controls and an Output Pose node."))
    if len(node_ids) != len(set(node_ids)) or any(not value for value in node_ids):
        issues.append(RigAssetIssue("error", "invalid_node_ids", "Control Rig node IDs must be non-empty and unique."))
    unknown = sorted({str(item.get("opcode") or item.get("type") or "") for item in nodes} - set(CONTROL_RIG_NODE_TYPES))
    if unknown:
        issues.append(RigAssetIssue("error", "unsupported_nodes", "Unsupported Control Rig nodes: " + ", ".join(unknown)))
    for edge in graph.get("connections") or graph.get("edges") or ():
        if str(edge.get("source") or "") not in node_ids or str(edge.get("target") or "") not in node_ids:
            issues.append(RigAssetIssue("error", "broken_edge", "Control Rig graph contains an edge with a missing node.")); break
    if nodes and not any(str(item.get("opcode") or item.get("type") or "") == "output_pose" for item in nodes):
        issues.append(RigAssetIssue("error", "missing_output", "Control Rig requires an Output Pose node."))
    return tuple(issues)


def validate_ik_rig_properties(properties: Mapping[str, Any]) -> tuple[RigAssetIssue, ...]:
    values = dict(properties or {}); issues: list[RigAssetIssue] = []
    if not values.get("skeleton_id"):
        issues.append(RigAssetIssue("error", "missing_skeleton", "Assign the Skeleton used by this IK Rig."))
    chains = [dict(item) for item in values.get("chains") or () if isinstance(item, Mapping)]
    names = [str(item.get("name") or "") for item in chains]
    if not chains:
        issues.append(RigAssetIssue("error", "missing_chains", "IK Rig contains no solver chains.", "Run Auto Generate Chains or add a chain."))
    if len(names) != len(set(names)) or any(not name for name in names):
        issues.append(RigAssetIssue("error", "invalid_chain_names", "IK chain names must be non-empty and unique."))
    known_bones = {str(item.get("name") or item.get("id") or "") for item in values.get("skeleton_bones") or () if isinstance(item, Mapping)}
    for chain in chains:
        name = str(chain.get("name") or "IK Chain"); start = str(chain.get("start_bone") or ""); end = str(chain.get("end_bone") or "")
        if not start or not end or start == end:
            issues.append(RigAssetIssue("error", "invalid_chain", f"{name} requires different start and end bones."))
        if known_bones and ({start, end} - known_bones):
            issues.append(RigAssetIssue("error", "missing_chain_bone", f"{name} references a bone absent from the Skeleton."))
        solver = str(chain.get("solver") or "two_bone")
        if solver not in IK_SOLVERS:
            issues.append(RigAssetIssue("error", "unsupported_solver", f"{name} uses unsupported solver '{solver}'."))
    return tuple(issues)


def validate_ik_retargeter_properties(properties: Mapping[str, Any]) -> tuple[RigAssetIssue, ...]:
    values = dict(properties or {}); issues: list[RigAssetIssue] = []
    if not values.get("source_ik_rig_id") or not values.get("target_ik_rig_id"):
        issues.append(RigAssetIssue("error", "missing_rig", "Assign both Source IK Rig and Target IK Rig."))
    mappings = [dict(item) for item in values.get("chain_mapping") or () if isinstance(item, Mapping)]
    sources: set[str] = set(); targets: set[str] = set()
    if not mappings:
        issues.append(RigAssetIssue("error", "missing_mapping", "No retarget chain mappings are authored."))
    for item in mappings:
        source = str(item.get("source") or ""); target = str(item.get("target") or "")
        if not source or not target:
            issues.append(RigAssetIssue("error", "invalid_mapping", "Every chain mapping requires source and target names."))
        if source in sources or target in targets:
            issues.append(RigAssetIssue("error", "duplicate_mapping", "A retarget chain may be mapped only once."))
        sources.add(source); targets.add(target)
    return tuple(issues)


def automatic_chain_mapping(source_chains: Iterable[Mapping[str, Any]], target_chains: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    target_by_key = {_chain_key(item.get("name")): str(item.get("name") or "") for item in target_chains}
    result = []
    for item in source_chains:
        source = str(item.get("name") or ""); target = target_by_key.get(_chain_key(source), "")
        if source and target:
            result.append({"source": source, "target": target, "translation_mode": "scaled", "rotation_mode": "interpolated", "weight": 1.0})
    return result


def compile_rig_asset_payload(type_id: str, properties: Mapping[str, Any], *, platform: str = "desktop", quality: str = "high") -> bytes:
    values = dict(properties or {})
    validators = {
        "tc.control_rig": validate_control_rig_properties,
        "tc.ik_rig": validate_ik_rig_properties,
        "tc.ik_retargeter": validate_ik_retargeter_properties,
    }
    if type_id not in validators:
        raise KeyError(f"Unsupported rig asset type: {type_id}")
    errors = [item.message for item in validators[type_id](values) if item.severity == "error"]
    if errors:
        raise ValueError(f"{type_id} cannot be cooked: " + "; ".join(errors))
    if type_id == "tc.control_rig":
        body = {"skeleton_id": str(values["skeleton_id"]), "graph": dict(values.get("graph") or {}),
                "controls": list(values.get("controls") or ()), "variables": dict(values.get("variables") or {}),
                "lod_policy": dict(values.get("lod_policy") or {})}
    elif type_id == "tc.ik_rig":
        body = {"skeleton_id": str(values["skeleton_id"]), "retarget_root": str(values.get("retarget_root") or ""),
                "chains": list(values.get("chains") or ()), "goals": list(values.get("goals") or ()),
                "excluded_bones": list(values.get("excluded_bones") or ())}
    else:
        body = {"source_ik_rig_id": str(values["source_ik_rig_id"]), "target_ik_rig_id": str(values["target_ik_rig_id"]),
                "chain_mapping": list(values.get("chain_mapping") or ()),
                "source_retarget_pose": dict(values.get("source_retarget_pose") or {}),
                "target_retarget_pose": dict(values.get("target_retarget_pose") or {}),
                "root_settings": dict(values.get("root_settings") or {})}
    return json.dumps({"schema": f"tech_connector.cooked_{type_id.removeprefix('tc.')}.v1", "platform": str(platform), "quality": str(quality), **body}, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _chain_key(value: Any) -> str:
    return "".join(character for character in str(value or "").casefold() if character.isalnum())


__all__ = [
    "CONTROL_RIG_NODE_TYPES", "IK_SOLVERS", "PORTABLE_CONSTRAINTS", "PORTABLE_RIG_DEFORMERS", "RIG_ASSET_SCHEMA", "RIG_ASSET_TYPES",
    "RIG_MAPPING_MARKER_SCHEMA", "RIG_RUNTIME_SCHEMA", "RigAssetIssue", "RigAssetService",
    "RigIngestReceipt", "automatic_chain_mapping", "automatic_ik_chains", "compile_rig_asset_payload",
    "validate_control_rig_properties", "validate_ik_retargeter_properties", "validate_ik_rig_properties",
    "validate_rig_asset",
]
