"""Reusable collision, destruction, vehicle, and buoyancy authoring products."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Any, Mapping

from .asset_metadata_service import _write_asset_json
from .asset_family_types import PHYSICS_PRODUCT_TYPES
from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties
from tech_connector.game_engine.runtime.physics_product_runtime_service import execute_physics_product
from tech_connector.game_engine.runtime.fracture_collection import damage_threshold, sample_field, validate_collection


PHYSICS_PRODUCT_SCHEMA = "tech_connector.physics_product.v1"
PHYSICS_PRODUCT_RUNTIME_SCHEMA = "tech_connector.physics_product.runtime.v1"


@dataclass(frozen=True)
class PhysicsProductIssue:
    severity: str
    code: str
    message: str
    subject: str = ""
    fix: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PhysicsProductService:
    """Uses dependency-local authoring updates and resolves closure only while cooking."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.operations = AssetOperationsService(self.project_root, database)

    def create(self, type_id: str, name: str, *, folder: str | Path = "Assets/Physics",
               properties: Mapping[str, Any] | None = None):
        resolved = str(type_id).casefold()
        if resolved not in PHYSICS_PRODUCT_TYPES:
            raise ValueError(f"{type_id} is not a reusable physics product type.")
        values = default_asset_properties(resolved)
        values.update(deepcopy(dict(properties or {})))
        receipt = self.operations.create_asset(resolved, name, folder=folder, properties=values)
        self.rebuild_dependencies(receipt.asset_id)
        return receipt

    def properties(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id)
        payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        values = default_asset_properties(record.asset_type)
        values.update(deepcopy(dict(payload.get("properties") or {})))
        return values

    def update(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        record = self._require(asset_id)
        properties = self.properties(asset_id)
        properties.update(deepcopy(dict(values or {})))
        payload = {"schema": PHYSICS_PRODUCT_SCHEMA, "type_id": record.asset_type,
                   "name": record.source_path.name.split(".", 1)[0], "properties": properties}
        _write_asset_json(record.source_path, payload)
        self._register_dependencies(record, properties)
        return properties

    def validate(self, asset_id: str) -> list[PhysicsProductIssue]:
        record = self._require(asset_id)
        values = self.properties(asset_id)
        return self._validate_values(record.asset_type, values)[0]

    def _validate_values(self, asset_type, values):
        collection = None
        issues: list[PhysicsProductIssue] = []
        for dependency, kind in self._dependency_edges(values):
            if self.database.asset(dependency) is None:
                issues.append(PhysicsProductIssue("error", "missing_dependency", f"Missing {kind}: {dependency}", dependency,
                                                  "Choose a registered project asset."))
        required = {
            "tc.collision_profile": ("default_response",),
            "tc.collision_channel_set": ("channels",),
            "tc.physical_material_mask": ("texture_asset_id", "materials"),
            "tc.joint_profile": ("joint_type",),
            "tc.destructible_asset": ("source_mesh_asset_id", "fracture_collection_asset_id"),
            "tc.fracture_collection": ("source_mesh_asset_id", "pieces"),
            "tc.physics_field": ("field_type", "shape"),
            "tc.vehicle_tire": ("radius", "width", "friction_curve"),
            "tc.vehicle_drive_profile": ("tire_asset_ids", "engine", "transmission"),
            "tc.buoyancy_profile": ("density", "pontoons"),
        }[asset_type]
        for key in required:
            if values.get(key) in (None, "", [], {}):
                issues.append(PhysicsProductIssue("error", "required_value", f"{key} is required.", key))
        if not issues:
            try:
                if asset_type == "tc.fracture_collection":
                    validate_collection(values)
                elif asset_type == "tc.physics_field":
                    sample_field(values, {})
                elif asset_type == "tc.destructible_asset":
                    damage_threshold(values)
                    linked = self.database.asset(values["fracture_collection_asset_id"])
                    if linked is None or linked.asset_type != "tc.fracture_collection":
                        raise ValueError("Select a registered fracture collection for this destructible.")
                    collection = self.properties(linked.asset_id)
                    if collection["source_mesh_asset_id"] != values["source_mesh_asset_id"]:
                        raise ValueError("The destructible and collection must use the same source mesh.")
                    validate_collection(collection)
            except ValueError as exc:
                issues.append(PhysicsProductIssue("error", "invalid_physics_definition", str(exc), asset_type))
        if asset_type == "tc.collision_profile" and str(values.get("default_response")) not in {"block", "overlap", "ignore"}:
            issues.append(PhysicsProductIssue("error", "collision_response", "Default response must be block, overlap, or ignore.", "default_response"))
        if asset_type == "tc.collision_channel_set":
            channels = [str(row.get("name") or "") for row in values.get("channels") or () if isinstance(row, Mapping)]
            if any(not name for name in channels) or len(channels) != len(set(channels)):
                issues.append(PhysicsProductIssue("error", "channel_names", "Collision channel names must be unique and non-empty.", "channels"))
        if asset_type == "tc.vehicle_tire" and (float(values.get("radius", 0.0)) <= 0.0 or float(values.get("width", 0.0)) <= 0.0):
            issues.append(PhysicsProductIssue("error", "tire_dimensions", "Tire radius and width must be positive."))
        if asset_type == "tc.buoyancy_profile" and float(values.get("density", 0.0)) <= 0.0:
            issues.append(PhysicsProductIssue("error", "density", "Buoyancy density must be positive.", "density"))
        fallback = str(values.get("fallback_policy") or "bake")
        if fallback not in {"native", "bake", "cache", "source_proxy", "disable", "error"}:
            issues.append(PhysicsProductIssue("error", "fallback", "Choose a supported fallback policy.", "fallback_policy"))
        return issues, collection

    def cook(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self._require(asset_id)
        values = self.properties(asset_id)
        issues, collection = self._validate_values(record.asset_type, values)
        errors = [issue.message for issue in issues if issue.severity == "error"]
        if errors:
            raise ValueError("Physics product is not cookable: " + " ".join(errors))
        payload = {"schema": PHYSICS_PRODUCT_RUNTIME_SCHEMA, "asset_id": asset_id,
                   "type_id": record.asset_type, "platform": str(platform), "quality": str(quality),
                   "properties": values,
                   "dependency_closure": list(self.database.dependency_closure((asset_id,))),
                   "warnings": [issue.to_dict() for issue in issues if issue.severity == "warning"]}
        if collection is not None:
            payload["fracture_collection"] = collection
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(asset_id, f"physics_product:{platform}:{quality}", encoded,
                                           metadata={"type_id": record.asset_type, "platform": platform, "quality": quality},
                                           extension=".tcphysicsproduct")

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        record = self._require(asset_id)
        values = self.properties(asset_id)
        issues, collection = self._validate_values(record.asset_type, values)
        errors = [issue.message for issue in issues if issue.severity == "error"]
        if errors: raise ValueError("Physics product is not executable: " + " ".join(errors))
        runtime = dict(context or {})
        if "field_asset_id" in runtime and record.asset_type in {"tc.destructible_asset", "tc.fracture_collection"}:
            field = self.database.asset(str(runtime.pop("field_asset_id")))
            if "field" in runtime or field is None or field.asset_type != "tc.physics_field":
                raise ValueError("Use one registered physics field or one inline strain field.")
            runtime["field"] = self.properties(field.asset_id)
        return execute_physics_product(record.asset_type, values, runtime, collection=collection)

    def rebuild_dependencies(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        record = self._require(asset_id)
        return self._register_dependencies(record, self.properties(asset_id))

    def _register_dependencies(self, record: Any, values: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
        edges = [edge for edge in self._dependency_edges(values) if self.database.asset(edge[0]) is not None]
        self.database.register_asset(record.source_path, record.asset_type, asset_id=record.asset_id,
                                     metadata=record.metadata, dependencies=edges)
        return tuple(edges)

    @staticmethod
    def _dependency_edges(values: Mapping[str, Any]) -> list[tuple[str, str]]:
        result: list[tuple[str, str]] = []
        seen: set[str] = set()
        for key, value in values.items():
            candidates = [value] if key.endswith("_asset_id") else list(value or ()) if key.endswith("_asset_ids") else []
            for candidate in candidates:
                dependency = str(candidate or "")
                if dependency and dependency not in seen:
                    seen.add(dependency)
                    result.append((dependency, key.removesuffix("_asset_id").removesuffix("_asset_ids")))
        return result

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None:
            raise KeyError(asset_id)
        if record.asset_type not in PHYSICS_PRODUCT_TYPES:
            raise ValueError(f"{record.asset_type} is not a reusable physics product type.")
        return record


__all__ = ["PHYSICS_PRODUCT_SCHEMA", "PHYSICS_PRODUCT_RUNTIME_SCHEMA", "PHYSICS_PRODUCT_TYPES",
           "PhysicsProductIssue", "PhysicsProductService"]
