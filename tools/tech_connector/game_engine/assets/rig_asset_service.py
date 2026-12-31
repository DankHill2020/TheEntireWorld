"""First-class rig authoring assets built from preserved DCC relationships."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping

from .asset_metadata_service import _write_asset_json
from .asset_family_types import RIG_ASSET_TYPES
from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties


RIG_ASSET_SCHEMA = "tech_connector.rig_asset.v1"
RIG_RUNTIME_SCHEMA = "tech_connector.rig_runtime.v1"
RIG_MAPPING_MARKER_SCHEMA = "tech_connector.rig_mapping_identity.v1"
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
        edges = self._dependency_edges("", values)
        return self.operations._create_document(resolved, name, folder, values, edges)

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
        _write_asset_json(record.source_path, payload)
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

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Evaluate a portable rig asset without requiring its source DCC."""
        from tech_connector.game_engine.runtime.rig_asset_runtime_service import execute_rig_asset

        record = self._require(asset_id)
        return execute_rig_asset(record.asset_type, self.properties(asset_id), context)

    def ingest_dcc_rig(
        self, source_asset_id: str, document: Mapping[str, Any], *,
        folder: str | Path = "Assets/Rigging/Converted",
    ) -> RigIngestReceipt:
        """Save the rig as one reviewed set, including all child definitions and links."""
        from .rig_import_service import import_rig

        return import_rig(self, source_asset_id, document, folder)

    def capture_live_maya_rig(
        self, source_asset_id: str, *, port: int = 7001,
        target_native_ids: Iterable[str] = (), folder: str | Path = "Assets/Rigging/Converted",
        bridge: Any = None,
    ) -> RigIngestReceipt:
        """Capture Maya once, then convert the durable packet without bridge-owned assets."""
        if bridge is None:
            from tech_connector.bridges.maya.maya_bridge import MayaBridge
            bridge = MayaBridge()
        targets = [str(value) for value in target_native_ids if str(value)]
        snapshot: dict[str, Any] = {}
        if not targets:
            ok, payload = bridge.get_scene_snapshot(
                port=int(port), selected_only=True, meshes_only=False, include_geometry=False,
                include_cameras=False, include_faces=False, limit=5000, timeout=60.0,
            )
            if not ok or not isinstance(payload, Mapping):
                raise RuntimeError(f"Maya selection capture failed: {payload}")
            snapshot = dict(payload)
            targets = [
                str(item.get("native_id") or "") for item in snapshot.get("objects") or ()
                if isinstance(item, Mapping) and str(item.get("native_id") or "")
            ]
        if not targets:
            raise ValueError("Select a Maya rig root, control, joint, or bound mesh before capture.")
        ok, payload = bridge.get_rig_topology(
            port=int(port), target_native_ids=targets, include_attribute_values=True,
            timeout=180.0,
        )
        if not ok or not isinstance(payload, Mapping):
            raise RuntimeError(f"Maya rig topology capture failed: {payload}")
        document = rig_document_from_maya_capture(snapshot, dict(payload))
        return self.ingest_dcc_rig(source_asset_id, document, folder=folder)

    def export_rig_document(self, rig_definition_asset_id: str) -> dict[str, Any]:
        """Rehydrate the portable rig packet used for DCC round-trip and auditing."""
        def kind(key):
            record = self.database.asset(key)
            return record.asset_type if record else ""

        name = self._require(rig_definition_asset_id).source_path.name.split(".", 1)[0]
        return _portable_rig(rig_definition_asset_id, name, kind, self.properties)

    def build_corrective_transfer_package(
        self, blend_shape_rig_asset_id: str, *,
        destinations: Iterable[str] = ("maya", "blender", "unreal"),
        vertex_count: int | None = None,
    ) -> dict[str, Any]:
        """Compile driven corrective blend shapes into package-specific transfer manifests."""
        record = self._require(blend_shape_rig_asset_id)
        if record.asset_type != "tc.blend_shape_rig":
            raise TypeError("Corrective transfer requires a tc.blend_shape_rig asset.")
        values = self.properties(blend_shape_rig_asset_id)
        corrective_values: dict[str, Any] = {}
        corrective_id = str(values.get("corrective_shape_set_asset_id") or "")
        if corrective_id:
            corrective_record = self.database.asset(corrective_id)
            if corrective_record is None or corrective_record.asset_type != "tc.corrective_shape_set":
                raise ValueError("The linked corrective shape set is missing or has the wrong type.")
            corrective_values = self.properties(corrective_id)
        targets, inferred_count = _corrective_blend_shape_targets(values, corrective_values)
        resolved_count = int(vertex_count or values.get("vertex_count") or inferred_count)
        if resolved_count <= 0:
            raise ValueError("Corrective transfer requires a positive base-mesh vertex count.")
        from tech_connector.game_engine.deformation import build_blend_shape_destination_manifest

        manifests: dict[str, Any] = {}
        for destination in dict.fromkeys(str(value).strip().lower() for value in destinations if str(value).strip()):
            manifests[destination] = build_blend_shape_destination_manifest(
                targets, resolved_count, destination, deformer_id=record.asset_id,
            )
        package = {
            "schema": "tech_connector.corrective_transfer.v1",
            "blend_shape_rig_asset_id": record.asset_id,
            "corrective_shape_set_asset_id": corrective_id,
            "vertex_count": resolved_count,
            "target_count": len(targets),
            "destinations": manifests,
            "fallback_policy": "native_morphs_then_baked_correctives_then_point_cache",
        }
        package["sha256"] = hashlib.sha256(
            json.dumps(package, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return package

    def build_facial_transfer_package(
        self, facial_rig_asset_id: str, destination: str,
    ) -> dict[str, Any]:
        """Validate a facial asset as a whole before creating its loss-aware transfer package."""

        record = self._require(facial_rig_asset_id)
        if record.asset_type != "tc.facial_rig":
            raise TypeError("Facial transfer requires a tc.facial_rig asset.")
        values = self.properties(facial_rig_asset_id)
        errors = [
            issue for issue in validate_rig_asset(record.asset_type, values, self.database)
            if issue.severity == "error"
        ]
        if errors:
            raise ValueError(
                "Facial transfer validation failed: "
                + "; ".join(f"{issue.code}: {issue.message}" for issue in errors)
            )
        from tech_connector.game_engine.authoring.facs_facial_rig_service import (
            build_facial_dcc_transfer_package,
        )

        package = build_facial_dcc_transfer_package(values, destination)
        package["facial_rig_asset_id"] = record.asset_id
        core = dict(package); core.pop("content_hash", None)
        package["content_hash"] = hashlib.sha256(
            json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        ).hexdigest()
        return package

    def rebuild_dependencies(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        record = self._require(asset_id); values = self.properties(asset_id)
        edges = self._dependency_edges(asset_id, values)
        self.database.register_asset(
            record.source_path, record.asset_type, asset_id=record.asset_id,
            metadata=record.metadata, dependencies=edges,
        )
        return tuple(edges)

    def _dependency_edges(self, asset_id: str, values: Mapping[str, Any]) -> list[tuple[str, str]]:
        return [(key, role) for key, role in _rig_links(asset_id, values)
                if self.database.asset(key) is not None]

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
        shapes = _rows(values.get("shapes")); _unique_named(shapes, "corrective shape", issues)
        _unique_named(_rows(values.get("drivers")), "corrective driver", issues)
        for index, shape in enumerate(shapes):
            if shape.get("deltas") is None and not shape.get("frames") and not shape.get("source_target"):
                issues.append(RigAssetIssue(
                    "error", "missing_corrective_data",
                    "Corrective shapes require sparse deltas, in-between frames, or a source target for baking.",
                    f"shapes[{index}]",
                ))
    elif resolved == "tc.pose_library":
        _unique_named(_rows(values.get("poses")), "pose", issues)
    elif resolved == "tc.rig_test_pose_set":
        _unique_named(_rows(values.get("tests")), "test pose", issues)
    elif resolved == "tc.rig_calibration_profile":
        if not isinstance(values.get("measurements"), Mapping):
            issues.append(RigAssetIssue("error", "measurements", "Calibration measurements must be a named value map.", "measurements"))
    elif resolved == "tc.blend_shape_rig":
        channels = _rows(values.get("channels")); _unique_named(channels, "blend shape channel", issues)
        for index, channel in enumerate(channels):
            weights = [float(row.get("weight", 1.0)) for row in channel.get("in_betweens") or () if isinstance(row, Mapping)]
            if len(weights) != len(set(weights)):
                issues.append(RigAssetIssue(
                    "error", "duplicate_inbetween", "Blend-shape in-between weights must be unique.",
                    f"channels[{index}]",
                ))
    elif resolved == "tc.pose_space_deformer":
        _unique_named(_rows(values.get("deformers")), "pose-space deformer", issues)
    elif resolved == "tc.muscle_rig":
        _unique_named(_rows(values.get("muscles")), "muscle", issues)
    elif resolved in {"tc.facial_rig", "tc.body_rig"}:
        _unique_named(_rows(values.get("controls")), "rig control", issues)
        if resolved == "tc.facial_rig" and str(dict(values.get("solver") or {}).get("type") or "") == "facs":
            from tech_connector.game_engine.assets.character_surface_material_service import (
                validate_character_surface_bindings,
                validate_character_surface_material_set,
            )
            from tech_connector.game_engine.authoring.facs_facial_rig_service import facs_control_from_dict
            from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
                build_facial_corrective_joint_rig,
            )
            from tech_connector.game_engine.authoring.pose_space_deformer_service import (
                build_pose_space_deformer, pose_space_corrective_from_dict,
            )

            control_ids: set[str] = set()
            for index, control in enumerate(_rows(values.get("controls"))):
                try:
                    parsed = facs_control_from_dict(control)
                    control_ids.add(parsed.control_id)
                except (TypeError, ValueError) as exc:
                    issues.append(RigAssetIssue(
                        "error", "invalid_facs_control", str(exc), subject=f"controls[{index}]",
                    ))
            correctives = _rows(values.get("correctives"))
            corrective_ids: set[str] = set()
            for index, corrective in enumerate(correctives):
                try:
                    parsed = pose_space_corrective_from_dict(corrective)
                    corrective_ids.add(parsed.corrective_id)
                    unknown = sorted(set(parsed.center) - control_ids)
                    if unknown:
                        issues.append(RigAssetIssue(
                            "error", "unknown_corrective_control",
                            "Facial corrective references unknown controls: " + ", ".join(unknown),
                            subject=f"correctives[{index}].center",
                        ))
                except (TypeError, ValueError) as exc:
                    issues.append(RigAssetIssue(
                        "error", "invalid_facial_corrective", str(exc), subject=f"correctives[{index}]",
                    ))
            try:
                build_pose_space_deformer(correctives)
            except (TypeError, ValueError) as exc:
                issues.append(RigAssetIssue(
                    "error", "invalid_facial_corrective_set", str(exc), subject="correctives",
                ))

            for index, expression in enumerate(_rows(values.get("expressions") or values.get("poses"))):
                authored = expression.get("controls") or expression.get("values") or {}
                if not isinstance(authored, Mapping):
                    issues.append(RigAssetIssue(
                        "error", "invalid_facial_expression", "Facial expression controls must be a named map.",
                        subject=f"expressions[{index}]",
                    ))
                    continue
                for name, raw in authored.items():
                    try: number = float(raw)
                    except (TypeError, ValueError): number = float("nan")
                    if str(name) not in control_ids:
                        issues.append(RigAssetIssue(
                            "error", "unknown_expression_control",
                            f"Facial expression references unknown control '{name}'.",
                            subject=f"expressions[{index}].controls.{name}",
                        ))
                    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
                        issues.append(RigAssetIssue(
                            "error", "invalid_expression_weight",
                            f"Facial expression weight for '{name}' must be finite and between zero and one.",
                            subject=f"expressions[{index}].controls.{name}",
                        ))

            joint_rig = values.get("corrective_joint_rig")
            if isinstance(joint_rig, Mapping):
                try:
                    built_joint_rig = build_facial_corrective_joint_rig(
                        joints=list(joint_rig.get("joints") or ()),
                        drivers=list(joint_rig.get("drivers") or ()),
                        rig_id=str(joint_rig.get("rig_id") or "face_corrective_joints"),
                    )
                    allowed_driver_controls = control_ids | corrective_ids
                    for index, driver in enumerate(built_joint_rig["drivers"]):
                        name = str(driver.get("control_id") or "")
                        if name not in allowed_driver_controls:
                            issues.append(RigAssetIssue(
                                "error", "unknown_corrective_joint_control",
                                f"Facial corrective joint driver references unknown control '{name}'.",
                                subject=f"corrective_joint_rig.drivers[{index}].control_id",
                            ))
                    calibration = joint_rig.get("calibration")
                    if calibration is not None:
                        row = dict(calibration) if isinstance(calibration, Mapping) else {}
                        try:
                            scale = float(row.get("uniform_scale"))
                            origin = tuple(float(value) for value in row.get("head_origin") or ())
                        except (TypeError, ValueError):
                            scale = float("nan"); origin = ()
                        if not math.isfinite(scale) or not 0.1 <= scale <= 10.0 or len(origin) != 3 or not all(math.isfinite(value) for value in origin):
                            issues.append(RigAssetIssue(
                                "error", "invalid_facial_calibration",
                                "Facial calibration requires a finite scale from 0.1 to 10 and a three-value head origin.",
                                subject="corrective_joint_rig.calibration",
                            ))
                except (TypeError, ValueError) as exc:
                    issues.append(RigAssetIssue(
                        "error", "invalid_corrective_joint_rig", str(exc), subject="corrective_joint_rig",
                    ))
            else:
                issues.append(RigAssetIssue(
                    "warning", "missing_corrective_joint_rig",
                    "Facial rig has no corrective skeleton; volume preservation will use blend shapes only.",
                    subject="corrective_joint_rig",
                ))

            surface_profile = values.get("surface_material_profile")
            if isinstance(surface_profile, Mapping) and surface_profile:
                for surface_issue in validate_character_surface_material_set(surface_profile):
                    issues.append(RigAssetIssue(
                        str(surface_issue.get("severity") or "error"),
                        "surface_" + str(surface_issue.get("code") or "invalid"),
                        "Character surface material profile is invalid at " + str(surface_issue.get("subject") or "profile") + ".",
                        subject="surface_material_profile." + str(surface_issue.get("subject") or ""),
                    ))
            else:
                issues.append(RigAssetIssue(
                    "warning", "missing_surface_material_profile",
                    "Facial rig has no unified skin, eye, mouth, and hair surface profile.",
                    subject="surface_material_profile",
                ))

            try:
                from tech_connector.game_engine.authoring.facial_performance_service import (
                    resolve_oral_cavity_profile,
                )
                resolve_oral_cavity_profile(values.get("oral_cavity_profile"))
            except (TypeError, ValueError) as exc:
                issues.append(RigAssetIssue(
                    "error", "invalid_oral_cavity_profile", str(exc),
                    subject="oral_cavity_profile",
                ))

            surface_bindings = values.get("surface_bindings")
            if isinstance(surface_bindings, Mapping) and surface_bindings:
                binding_plan = deepcopy(dict(surface_bindings))
                if isinstance(surface_profile, Mapping) and surface_profile:
                    binding_plan["surface_material_profile"] = deepcopy(dict(surface_profile))
                for binding_issue in validate_character_surface_bindings(binding_plan):
                    issues.append(RigAssetIssue(
                        str(binding_issue.get("severity") or "error"),
                        "surface_binding_" + str(binding_issue.get("code") or "invalid"),
                        "Character surface binding requires attention at " + str(binding_issue.get("subject") or "binding") + ".",
                        subject="surface_bindings." + str(binding_issue.get("subject") or ""),
                    ))

            for index, wrinkle in enumerate(_rows(values.get("wrinkle_drivers"))):
                channels = wrinkle.get("controls") or {}
                if not isinstance(channels, Mapping) or not channels:
                    issues.append(RigAssetIssue(
                        "error", "invalid_wrinkle_driver", "Wrinkle drivers require a non-empty control map.",
                        subject=f"wrinkle_drivers[{index}]",
                    ))
                    continue
                for name, raw in channels.items():
                    try: gain = float(raw)
                    except (TypeError, ValueError): gain = float("nan")
                    if not math.isfinite(gain) or gain < 0.0:
                        issues.append(RigAssetIssue(
                            "error", "invalid_wrinkle_gain", f"Wrinkle gain for '{name}' must be finite and nonnegative.",
                            subject=f"wrinkle_drivers[{index}].controls.{name}",
                        ))
                    if str(name) not in control_ids:
                        issues.append(RigAssetIssue(
                            "warning", "unknown_wrinkle_control",
                            f"Wrinkle driver uses legacy or unknown control '{name}'.",
                            subject=f"wrinkle_drivers[{index}].controls.{name}",
                        ))
            if not str(values.get("fallback_policy") or ""):
                issues.append(RigAssetIssue(
                    "warning", "missing_facial_fallback",
                    "Facial rig should declare a shape, joint, or cache fallback for limited destinations.",
                    subject="fallback_policy",
                ))
    elif resolved == "tc.retarget_profile":
        if not isinstance(values.get("chain_mapping"), (list, tuple)):
            issues.append(RigAssetIssue("error", "chain_mapping", "Retarget chain mapping must be a list.", "chain_mapping"))

    if database is not None:
        for key in (
            "source_asset_id", "skeleton_asset_id", "mapping_asset_id", "control_shape_library_asset_id",
            "constraint_graph_asset_id", "deformer_graph_asset_id", "corrective_shape_set_asset_id",
            "pose_library_asset_id", "test_pose_set_asset_id", "calibration_profile_asset_id", "base_mesh_asset_id",
            "source_rig_asset_id", "target_rig_asset_id",
        ):
            asset_id = str(values.get(key) or "")
            if asset_id and database.asset(asset_id) is None:
                issues.append(RigAssetIssue("error", "missing_dependency", f"{key} references an unknown asset.", key))
    return issues


def rig_document_from_maya_capture(snapshot: Mapping[str, Any], topology: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize Maya's DAG/DG capture into the canonical rig-ingestion contract."""
    nodes = _rows(topology.get("nodes")); connections = _rows(topology.get("connections"))
    by_id = {str(row.get("native_id") or ""): row for row in nodes}
    joints: list[dict[str, Any]] = []; controls: list[dict[str, Any]] = []
    deformers: list[dict[str, Any]] = []; unsupported: list[dict[str, Any]] = []
    custom_attributes: list[dict[str, Any]] = []; control_shapes: list[dict[str, Any]] = []
    blend_shapes: list[dict[str, Any]] = []
    marker: dict[str, Any] = {}
    for row in sorted(nodes, key=lambda item: int(item.get("source_order") or 0)):
        native_id = str(row.get("native_id") or ""); name = str(row.get("name") or native_id.split("|")[-1])
        node_type = str(row.get("node_type") or ""); source_type = str(row.get("source_type") or "unknown")
        parent_id = str(row.get("dag_parent_native_id") or "")
        parent_name = str(by_id.get(parent_id, {}).get("name") or parent_id.split("|")[-1]) if parent_id else ""
        attributes = deepcopy(dict(row.get("attributes") or {}))
        specs = deepcopy(dict(row.get("attribute_specs") or {}))
        if source_type == "joint" or node_type == "dag.joint":
            joints.append({"name": name, "native_id": native_id, "parent": parent_name, "attributes": attributes})
        if node_type == "dag.control":
            controls.append({
                "name": name, "native_id": native_id, "parent": parent_name,
                "attributes": attributes, "channels": sorted(specs),
            })
        if node_type == "control.curve" or row.get("curve_paths"):
            control_shapes.append({
                "name": name, "native_id": native_id,
                "paths": deepcopy(list(row.get("curve_paths") or ())),
                "color": deepcopy(row.get("display_color")),
            })
        if node_type.startswith("deformer."):
            deformers.append({
                "name": name, "native_id": native_id, "type": node_type.split(".", 1)[-1],
                "source_type": source_type, "attributes": attributes,
                "source_owned": node_type == "deformer.opaque",
                **({"bake_policy": "geometry_cache"} if node_type == "deformer.opaque" else {}),
            })
        if node_type == "deformer.blend_shape":
            for channel in _rows(row.get("blend_shape_channels")):
                channel.setdefault("deformer", name)
                driven = next((
                    connection for connection in connections
                    if str(connection.get("target_node") or "") == native_id
                    and str(connection.get("target_attribute") or "") in {
                        str(channel.get("plug") or "").split(".", 1)[-1],
                        f"weight[{int(channel.get('index') or 0)}]",
                    }
                ), None)
                if driven:
                    channel["driver"] = {
                        "driver_id": str(driven.get("source_node") or "") + "." + str(driven.get("source_attribute") or ""),
                        "center": 1.0, "width": 0.2, "gain": 1.0, "mode": "replace",
                    }
                blend_shapes.append(channel)
        if node_type in {"source.opaque", "deformer.opaque"}:
            unsupported.append({
                "name": name, "native_id": native_id, "type": source_type,
                "source_owned": True, "bake_policy": "preserve_or_bake",
            })
        for attribute_name, descriptor in specs.items():
            custom_attributes.append({
                "name": f"{name}.{attribute_name}", "node": name,
                "attribute": str(attribute_name), **deepcopy(dict(descriptor or {})),
            })
        if name in {"tcRigMappingMarker", "tc_rig_mapping_marker"}:
            candidate = dict(attributes)
            candidate.update({key: dict(value).get("value") for key, value in specs.items() if isinstance(value, Mapping)})
            if str(candidate.get("schema") or "") == RIG_MAPPING_MARKER_SCHEMA:
                marker = candidate
    constraint_connections = [row for row in connections if str(row.get("connection_type") or "") == "constraint"]
    deformation_connections = [row for row in connections if str(row.get("connection_type") or "") == "deformation"]
    root_joint = next((row["name"] for row in joints if not row.get("parent")), "")
    scene = str(topology.get("scene") or snapshot.get("scene") or "")
    return {
        "name": Path(scene).stem or "MayaRig", "root_node": root_joint,
        "rig_mapping_identity": marker, "joints": joints, "controls": controls,
        "control_shapes": control_shapes, "custom_attributes": custom_attributes,
        "constraints": _rows(topology.get("constraints")), "constraint_connections": constraint_connections,
        "deformers": deformers, "deformer_connections": deformation_connections,
        "blend_shapes": blend_shapes,
        "deformer_evaluation_order": [str(row.get("native_id") or "") for row in deformers],
        "evaluation_order": [str(row.get("native_id") or "") for row in sorted(nodes, key=lambda item: int(item.get("source_order") or 0))],
        "unsupported_nodes": unsupported,
        "capture_metadata": {
            "provider": "maya", "schema": str(topology.get("schema") or ""),
            "truncated": bool(topology.get("truncated")), "timings_ms": deepcopy(dict(topology.get("timings_ms") or {})),
        },
    }


def _corrective_blend_shape_targets(
    blend_values: Mapping[str, Any], corrective_values: Mapping[str, Any],
) -> tuple[list[Any], int]:
    """Merge first-class channel and corrective rows into portable BlendShapeTarget values."""
    from tech_connector.game_engine.deformation import blend_shape_target_from_dict

    channels = {str(row.get("target_id") or row.get("name") or ""): deepcopy(row)
                for row in _rows(blend_values.get("channels")) if str(row.get("target_id") or row.get("name") or "")}
    drivers = _rows(corrective_values.get("drivers"))
    for shape in _rows(corrective_values.get("shapes")):
        identity = str(shape.get("target_id") or shape.get("name") or "")
        if not identity:
            continue
        channel = channels.setdefault(identity, {"target_id": identity, "name": identity})
        for key in ("frames", "deltas", "in_betweens", "mask", "weight", "minimum", "maximum", "animation_keys"):
            if key in shape and key not in channel:
                channel[key] = deepcopy(shape[key])
        driver = shape.get("driver")
        if not isinstance(driver, Mapping):
            driver = next((row for row in drivers if str(row.get("target") or row.get("shape") or "") == identity), None)
        if isinstance(driver, Mapping):
            channel["driver"] = {
                "driver_id": str(driver.get("driver_id") or driver.get("source") or driver.get("name") or ""),
                "center": float(driver.get("center", driver.get("value", 1.0))),
                "width": float(driver.get("width", driver.get("falloff", 0.2))),
                "gain": float(driver.get("gain", 1.0)),
                "mode": str(driver.get("mode") or "replace"),
            }
    targets = []
    highest_index = -1
    for identity, channel in channels.items():
        frames = list(channel.get("frames") or ())
        if not frames and channel.get("deltas") is not None:
            frames = [{"weight": float(channel.get("frame_weight", 1.0)), "deltas": channel.get("deltas")}]
        for in_between in channel.get("in_betweens") or ():
            if isinstance(in_between, Mapping) and in_between.get("deltas") is not None:
                frames.append({"weight": float(in_between.get("weight", 1.0)), "deltas": in_between.get("deltas")})
        normalized_frames = []
        for frame in frames:
            raw_deltas = frame.get("deltas") if isinstance(frame, Mapping) else None
            if isinstance(raw_deltas, Mapping):
                deltas = {str(index): list(value) for index, value in raw_deltas.items()}
            else:
                deltas = {}
                for row in raw_deltas or ():
                    if isinstance(row, (list, tuple)) and len(row) >= 4:
                        deltas[str(int(row[0]))] = [float(row[1]), float(row[2]), float(row[3])]
            if deltas:
                highest_index = max(highest_index, max(int(index) for index in deltas))
            normalized_frames.append({"weight": float(frame.get("weight", 1.0)), "deltas": deltas})
        if not normalized_frames:
            raise ValueError(f"Blend-shape channel '{identity}' has no portable target deltas. Capture or bake its target geometry first.")
        payload = {
            "target_id": identity, "name": str(channel.get("name") or identity),
            "frames": normalized_frames, "weight": float(channel.get("weight", 0.0)),
            "minimum": float(channel.get("minimum", -1.0)), "maximum": float(channel.get("maximum", 1.0)),
            "mask": deepcopy(channel.get("mask")), "driver": deepcopy(channel.get("driver")),
            "animation_keys": deepcopy(list(channel.get("animation_keys") or ())),
        }
        targets.append(blend_shape_target_from_dict(payload))
    if not targets:
        raise ValueError("The blend-shape rig has no corrective or blend-shape targets to transfer.")
    return targets, highest_index + 1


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
def ordered_rig_bones(bones):
    """Resolve parent names and IDs before authoring. Preserve an already ordered hierarchy."""
    rows = {}
    aliases = {}
    for item in bones:
        bone = dict(item) if isinstance(item, Mapping) else {"name": str(item)}
        name = str(bone.get("name") or bone.get("id") or "")
        if not name.strip() or name in rows:
            raise ValueError("Rig bones require distinct names.")
        rows[name] = bone
        for key in (name, str(bone.get("id") or name)):
            if aliases.setdefault(key, name) != name:
                raise ValueError(f"Ambiguous rig bone identity: {key}")
    parents = {}
    for name, bone in rows.items():
        keys = [str(bone[k]) for k in ("parent", "parent_id") if bone.get(k)]
        if any(key not in aliases for key in keys) or len({aliases[key] for key in keys}) > 1:
            raise ValueError(f"Unresolved or inconsistent parent for bone: {name}")
        parents[name] = aliases[keys[0]] if keys else ""
    ordered = {}
    for name in rows:
        pending = {}
        while name and name not in ordered:
            if name in pending:
                raise ValueError(f"Cycle in skeleton at bone: {name}")
            pending[name] = (name, parents[name], rows[name])
            name = parents[name]
        for key in reversed(pending):
            ordered[key] = pending[key]
    return list(ordered.values())


def automatic_ik_chains(bones: Iterable[Mapping[str, Any] | str]) -> list[dict[str, Any]]:
    import re

    names = [str(item.get("name") or item.get("id") or "").strip() if isinstance(item, Mapping)
             else str(item).strip() for item in bones]

    def find(part: str, side: str = "") -> str:
        # The "r" in upperarm does not establish right-sidedness. Match
        # anatomical markers only at a side boundary or next to the limb.
        matches = []
        for name in names:
            local = name.rsplit(":", 1)[-1]
            lower = local.casefold()
            compact = "".join(c for c in lower if c.isalnum())
            if part not in compact:
                continue
            if side:
                tokens = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", local).casefold()
                words = set(re.findall("[a-z]+", tokens))
                sides = {k for k, label in (("l", "left"), ("r", "right"))
                         if k in words or label in words or label + part in compact
                         or part + label in compact or compact in (k + part, part + k)}
                if sides != {side}:
                    continue
            matches.append(name)
        if not matches:
            return ""
        matches.sort(key=lambda value: (len(value), value.casefold(), value))
        if len(matches) > 1 and len(matches[0]) == len(matches[1]):
            raise ValueError(f"Multiple candidates for {part}. Specify the IK chains explicitly.")
        return matches[0]

    definitions = (
        ("Left Arm", find("upperarm", "l"), find("hand", "l"), "two_bone"),
        ("Right Arm", find("upperarm", "r"), find("hand", "r"), "two_bone"),
        ("Left Leg", find("thigh", "l"), find("foot", "l") or find("ankle", "l"), "two_bone"),
        ("Right Leg", find("thigh", "r"), find("foot", "r") or find("ankle", "r"), "two_bone"),
        ("Spine", find("pelvis") or find("hips"), find("head"), "fabrik"),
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
    "rig_document_from_maya_capture",
    "validate_control_rig_properties", "validate_ik_retargeter_properties", "validate_ik_rig_properties",
    "validate_rig_asset",
]


def _rig_links(asset_id, values):
    """List declared links before checking them against the project or a pending import."""
    fields = {
        "source_asset_id": "source", "skeleton_asset_id": "skeleton",
        "mapping_asset_id": "mapping", "control_shape_library_asset_id": "control_shapes",
        "constraint_graph_asset_id": "constraints", "deformer_graph_asset_id": "deformers",
        "corrective_shape_set_asset_id": "correctives", "pose_library_asset_id": "poses",
        "test_pose_set_asset_id": "tests", "calibration_profile_asset_id": "calibration",
        "base_mesh_asset_id": "base_mesh",
        "source_rig_asset_id": "source_rig", "target_rig_asset_id": "target_rig",
    }
    candidates = [(str(values.get(key) or ""), kind) for key, kind in fields.items()]
    candidates.extend((str(row["layer_asset_id"]), "base_mesh") for row in values.get("deformers") or ()
                      if isinstance(row, Mapping) and row.get("layer_asset_id"))
    candidates.extend((str(value), "module") for value in values.get("module_asset_ids") or ())
    candidates.extend((str(value), "specialist_rig") for value in values.get("specialist_asset_ids") or ())
    return list(dict.fromkeys((key, role) for key, role in candidates if key and key != asset_id))


def _describe_rig(source_asset_id, document, stage):
    """Reserve the complete rig hierarchy. All document writes happen after validation."""
    marker = dict(document.get("rig_mapping_identity") or {})
    marker_match = str(marker.get("schema") or "") == RIG_MAPPING_MARKER_SCHEMA
    match_mode = "mapping_system" if marker_match else "auto_detected"
    name = str(document.get("name") or "ConvertedRig")
    created: list[str] = []
    warnings: list[str] = []

    root_values = {
        "source_asset_id": source_asset_id, "match_mode": match_mode,
        "mapping_identity": marker, "root_node": str(document.get("root_node") or ""),
        "joints": _rows(document.get("joints")), "controls": _rows(document.get("controls")),
        "custom_attributes": _rows(document.get("custom_attributes")),
        "evaluation_order": [str(value) for value in document.get("evaluation_order") or ()],
        "unsupported_nodes": _preserve_unsupported(document.get("unsupported_nodes")),
        "capture_metadata": deepcopy(dict(document.get("capture_metadata") or {})),
    }
    definition = stage("tc.rig_definition", name, properties=root_values)
    created.append(definition)

    mapping = stage("tc.rig_mapping", f"{name}_Mapping", properties={
        "rig_definition_asset_id": definition, "match_mode": match_mode,
        "mapping_identity": marker, "roles": deepcopy(dict(document.get("mapping") or {})),
        "confidence": float(document.get("mapping_confidence", 1.0 if marker_match else 0.0)),
        "unmapped_nodes": [str(value) for value in document.get("unmapped_nodes") or ()],
    })
    created.append(mapping)

    shapes = stage("tc.control_shape_library", f"{name}_ControlShapes", properties={
        "rig_definition_asset_id": definition, "shapes": _rows(document.get("control_shapes")),
        "source_colors": deepcopy(dict(document.get("control_colors") or {})),
    })
    created.append(shapes)

    constraints = []
    for row in _rows(document.get("constraints")):
        item = deepcopy(row); kind = str(item.get("type") or "unknown")
        if kind not in PORTABLE_CONSTRAINTS:
            item.setdefault("source_owned", True); item.setdefault("bake_policy", "bake_animation")
            warnings.append(f"Constraint '{item.get('name') or kind}' ({kind}) is preserved with a bake fallback.")
        constraints.append(item)
    constraint_graph = stage("tc.constraint_graph", f"{name}_Constraints", properties={
        "rig_definition_asset_id": definition, "constraints": constraints,
        "connections": _rows(document.get("constraint_connections")),
    })
    created.append(constraint_graph)

    deformers = []
    for row in _rows(document.get("deformers")):
        item = deepcopy(row); kind = str(item.get("type") or "unknown")
        if kind not in PORTABLE_RIG_DEFORMERS:
            item.setdefault("source_owned", True); item.setdefault("bake_policy", "geometry_cache")
            warnings.append(f"Deformer '{item.get('name') or kind}' ({kind}) is preserved with a cache/bake fallback.")
        deformers.append(item)
    deformer_graph = stage("tc.deformer_graph", f"{name}_Deformers", properties={
        "rig_definition_asset_id": definition, "deformers": deformers,
        "connections": _rows(document.get("deformer_connections")),
        "evaluation_order": [str(value) for value in document.get("deformer_evaluation_order") or ()],
    })
    created.append(deformer_graph)

    correctives = stage("tc.corrective_shape_set", f"{name}_Correctives", properties={
        "rig_definition_asset_id": definition,
        "base_mesh_asset_id": str(document.get("base_mesh_asset_id") or ""),
        "shapes": _rows(document.get("corrective_shapes")),
        "drivers": _rows(document.get("corrective_drivers")),
    })
    created.append(correctives)

    module_ids: list[str] = []
    for index, row in enumerate(_rows(document.get("modules"))):
        module = stage("tc.rig_module", str(row.get("name") or f"{name}_Module{index + 1}"), properties={
            **row, "rig_definition_asset_id": definition,
        })
        created.append(module)
        module_ids.append(module)

    pose_library = stage("tc.pose_library", f"{name}_Poses", properties={
        "rig_definition_asset_id": definition, "poses": _rows(document.get("poses")),
    })
    test_poses = stage("tc.rig_test_pose_set", f"{name}_Tests", properties={
        "rig_definition_asset_id": definition,
        "tests": _rows(document.get("test_poses")) or _default_test_poses(document),
    })
    calibration = stage("tc.rig_calibration_profile", f"{name}_Calibration", properties={
        "rig_definition_asset_id": definition,
        "neutral_pose": deepcopy(dict(document.get("neutral_pose") or {})),
        "measurements": deepcopy(dict(document.get("measurements") or {})),
        "axis_conventions": deepcopy(dict(document.get("axis_conventions") or {})),
    })
    created.extend((pose_library, test_poses, calibration))

    specialist_asset_ids: list[str] = []
    for key, type_id, suffix, payload_key in (
        ("blend_shapes", "tc.blend_shape_rig", "BlendShapes", "channels"),
        ("pose_space_deformers", "tc.pose_space_deformer", "PoseSpace", "deformers"),
        ("muscles", "tc.muscle_rig", "Muscles", "muscles"),
    ):
        rows = _rows(document.get(key))
        if not rows:
            continue
        specialist_properties = {
            "rig_definition_asset_id": definition,
            "base_mesh_asset_id": str(document.get("base_mesh_asset_id") or ""),
            payload_key: rows,
        }
        if type_id in {"tc.blend_shape_rig", "tc.pose_space_deformer"}:
            specialist_properties["corrective_shape_set_asset_id"] = correctives
        if type_id == "tc.blend_shape_rig":
            specialist_properties["vertex_count"] = int(document.get("vertex_count") or document.get("base_mesh_vertex_count") or 0)
            specialist_properties["evaluation_order"] = [
                str(value) for value in document.get("blend_shape_evaluation_order") or ()
            ]
        specialist = stage(type_id, f"{name}_{suffix}", properties=specialist_properties)
        created.append(specialist)
        specialist_asset_ids.append(specialist)
    for key, type_id, suffix in (
        ("facial_rig", "tc.facial_rig", "Face"),
        ("body_rig", "tc.body_rig", "Body"),
        ("retarget_profile", "tc.retarget_profile", "Retarget"),
    ):
        payload = document.get(key)
        if not isinstance(payload, Mapping) or not payload:
            continue
        normalized_payload = deepcopy(dict(payload))
        if type_id == "tc.facial_rig" and str(dict(normalized_payload.get("solver") or {}).get("type") or "").casefold() == "facs":
            normalized_controls = []
            for index, raw_control in enumerate(_rows(normalized_payload.get("controls"))):
                control = dict(raw_control)
                control_name = str(control.get("name") or control.get("id") or f"face_control_{index + 1}")
                identifier = str(control.get("control_id") or control.get("id") or control_name)
                target = str(control.get("target") or control_name)
                control.setdefault("control_id", identifier)
                control.setdefault("label", control_name.replace("_", " ").strip().title() or identifier)
                control.setdefault("action_unit", "CUSTOM")
                control.setdefault("region", "face")
                control.setdefault("side", "left" if identifier.casefold().endswith(("_l", "left")) else "right" if identifier.casefold().endswith(("_r", "right")) else "center")
                control.setdefault("minimum", 0.0)
                control.setdefault("maximum", 1.0)
                control.setdefault("outputs", [{"target": target, "scale": 1.0, "combine": "add"}])
                normalized_controls.append(control)
            normalized_payload["controls"] = normalized_controls
        specialist = stage(type_id, f"{name}_{suffix}", properties={
            **normalized_payload, "rig_definition_asset_id": definition,
        })
        created.append(specialist)
        specialist_asset_ids.append(specialist)

    root_values.update({
        "mapping_asset_id": mapping, "module_asset_ids": module_ids,
        "control_shape_library_asset_id": shapes,
        "constraint_graph_asset_id": constraint_graph,
        "deformer_graph_asset_id": deformer_graph,
        "corrective_shape_set_asset_id": correctives,
        "pose_library_asset_id": pose_library,
        "test_pose_set_asset_id": test_poses,
        "calibration_profile_asset_id": calibration,
        "specialist_asset_ids": specialist_asset_ids,
    })
    if not marker_match:
        warnings.append("No TC mapping marker matched; preserved graph relationships were converted using auto-detection and require validation.")
    return RigIngestReceipt(source_asset_id, definition, tuple(created), match_mode, tuple(warnings))


def _portable_rig(rig_definition_asset_id, name, kind, properties_for):
    """Reconstruct the captured packet from either staged or persisted relationships."""
    definition = properties_for(rig_definition_asset_id)
    output = {
        "schema": "tech_connector.rig_interchange.v1",
        "name": name,
        "root_node": str(definition.get("root_node") or ""),
        "rig_mapping_identity": deepcopy(dict(definition.get("mapping_identity") or {})),
        "joints": deepcopy(list(definition.get("joints") or ())),
        "controls": deepcopy(list(definition.get("controls") or ())),
        "custom_attributes": deepcopy(list(definition.get("custom_attributes") or ())),
        "evaluation_order": deepcopy(list(definition.get("evaluation_order") or ())),
        "unsupported_nodes": deepcopy(list(definition.get("unsupported_nodes") or ())),
    }
    child_fields = {
        "mapping_asset_id": (("mapping", "roles"), ("mapping_confidence", "confidence"), ("unmapped_nodes", "unmapped_nodes")),
        "control_shape_library_asset_id": (("control_shapes", "shapes"), ("control_colors", "source_colors")),
        "constraint_graph_asset_id": (("constraints", "constraints"), ("constraint_connections", "connections")),
        "deformer_graph_asset_id": (("deformers", "deformers"), ("deformer_connections", "connections"), ("deformer_evaluation_order", "evaluation_order")),
        "corrective_shape_set_asset_id": (("corrective_shapes", "shapes"), ("corrective_drivers", "drivers")),
        "pose_library_asset_id": (("poses", "poses"),),
        "test_pose_set_asset_id": (("test_poses", "tests"),),
        "calibration_profile_asset_id": (("neutral_pose", "neutral_pose"), ("measurements", "measurements"), ("axis_conventions", "axis_conventions")),
    }
    for asset_field, mappings in child_fields.items():
        child_id = str(definition.get(asset_field) or "")
        if not child_id or not kind(child_id):
            continue
        child = properties_for(child_id)
        if asset_field == "corrective_shape_set_asset_id" and child.get("base_mesh_asset_id"):
            output["base_mesh_asset_id"] = child["base_mesh_asset_id"]
        for output_key, child_key in mappings:
            output[output_key] = deepcopy(child.get(child_key))
    output["modules"] = [
        properties_for(asset_id) for asset_id in definition.get("module_asset_ids") or ()
        if kind(str(asset_id))
    ]
    specialist_fields = {
        "tc.blend_shape_rig": ("blend_shapes", "channels"),
        "tc.pose_space_deformer": ("pose_space_deformers", "deformers"),
        "tc.muscle_rig": ("muscles", "muscles"),
        "tc.facial_rig": ("facial_rig", ""),
        "tc.body_rig": ("body_rig", ""),
        "tc.retarget_profile": ("retarget_profile", ""),
    }
    specialist_assets: list[dict[str, Any]] = []
    for asset_id in definition.get("specialist_asset_ids") or ():
        asset_type = kind(str(asset_id))
        if not asset_type:
            continue
        properties = properties_for(str(asset_id))
        if asset_type == "tc.blend_shape_rig":
            output["vertex_count"] = properties.get("vertex_count", 0)
            output["blend_shape_evaluation_order"] = deepcopy(properties.get("evaluation_order") or [])
        specialist_assets.append({"type_id": asset_type, "properties": deepcopy(properties)})
        output_key, property_key = specialist_fields.get(asset_type, ("", ""))
        if output_key:
            output[output_key] = deepcopy(properties.get(property_key) if property_key else properties)
    output["specialist_assets"] = specialist_assets
    if definition.get("capture_metadata"):
        output["capture_metadata"] = deepcopy(definition["capture_metadata"])
    return output
