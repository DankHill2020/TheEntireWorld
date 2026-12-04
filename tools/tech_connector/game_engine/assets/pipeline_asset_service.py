"""Fast, deterministic authoring for build and content-pipeline assets."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
from typing import Any, Mapping

from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties
from tech_connector.game_engine.runtime.pipeline_product_runtime_service import execute_pipeline_product


PIPELINE_ASSET_SCHEMA = "tech_connector.pipeline_asset.v1"
PIPELINE_MANIFEST_SCHEMA = "tech_connector.pipeline_manifest.v1"
PIPELINE_ASSET_TYPES = frozenset({
    "tc.platform_profile", "tc.device_profile", "tc.quality_profile", "tc.asset_bundle",
    "tc.asset_label", "tc.cook_manifest", "tc.packaging_manifest", "tc.patch_definition",
    "tc.localization_build_target", "tc.automated_test", "tc.performance_budget",
    "tc.import_preset", "tc.export_preset", "tc.validation_rule_set", "tc.plugin_manifest",
})


@dataclass(frozen=True)
class PipelineAssetIssue:
    severity: str
    code: str
    message: str
    subject: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PipelineAssetService:
    """Keeps pipeline edits cheap; dependency closure is resolved only on validation/cook."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.operations = AssetOperationsService(self.project_root, database)

    def create(
        self, type_id: str, name: str, *, folder: str | Path = "Assets/Pipeline",
        properties: Mapping[str, Any] | None = None,
    ):
        resolved = str(type_id).casefold()
        if resolved not in PIPELINE_ASSET_TYPES:
            raise ValueError(f"{type_id} is not a pipeline asset type.")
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
        payload = {
            "schema": PIPELINE_ASSET_SCHEMA, "type_id": record.asset_type,
            "name": record.source_path.name.split(".", 1)[0], "properties": properties,
        }
        temporary = record.source_path.with_name(f".{record.source_path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, record.source_path)
        self._register_dependencies(record, properties)
        return properties

    def validate(self, asset_id: str) -> list[PipelineAssetIssue]:
        record = self._require(asset_id)
        values = self.properties(asset_id)
        issues: list[PipelineAssetIssue] = []
        required = {
            "tc.platform_profile": ("platform",), "tc.device_profile": ("device_class",),
            "tc.quality_profile": ("quality_level",), "tc.asset_bundle": ("root_asset_ids",),
            "tc.cook_manifest": ("root_asset_ids",), "tc.packaging_manifest": ("cook_manifest_asset_id",),
            "tc.patch_definition": ("base_version", "target_version"),
            "tc.localization_build_target": ("cultures",), "tc.automated_test": ("steps",),
            "tc.performance_budget": ("budgets",), "tc.import_preset": ("asset_type",),
            "tc.export_preset": ("target",), "tc.validation_rule_set": ("rules",),
            "tc.plugin_manifest": ("plugin_id", "version", "modules"),
        }.get(record.asset_type, ())
        for key in required:
            if not values.get(key):
                issues.append(PipelineAssetIssue("error", "required_value", f"{key} is required.", key))
        for dependency, kind in self._dependency_edges(values):
            if self.database.asset(dependency) is None:
                issues.append(PipelineAssetIssue("error", "missing_dependency", f"Missing {kind}: {dependency}", dependency))
        if record.asset_type == "tc.performance_budget":
            for key, value in dict(values.get("budgets") or {}).items():
                if not isinstance(value, (int, float)) or value < 0:
                    issues.append(PipelineAssetIssue("error", "invalid_budget", f"Budget {key} must be non-negative.", key))
        return issues

    def cook(self, asset_id: str, *, platform: str = "editor", quality: str = "development") -> DerivedArtifact:
        record = self._require(asset_id)
        errors = [issue.message for issue in self.validate(asset_id) if issue.severity == "error"]
        if errors:
            raise ValueError("Pipeline asset is not cookable: " + " ".join(errors))
        closure = self.database.dependency_closure((asset_id,))
        payload = {
            "schema": PIPELINE_MANIFEST_SCHEMA, "asset_id": asset_id, "type_id": record.asset_type,
            "platform": str(platform), "quality": str(quality), "properties": self.properties(asset_id),
            "dependency_closure": list(closure),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(
            asset_id, f"pipeline_manifest:{platform}:{quality}", encoded,
            metadata={"type_id": record.asset_type, "platform": platform, "quality": quality},
            extension=".tcpipeline",
        )

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        record = self._require(asset_id); errors = [issue.message for issue in self.validate(asset_id) if issue.severity == "error"]
        if errors: raise ValueError("Pipeline asset is not executable: " + " ".join(errors))
        return execute_pipeline_product(record.asset_type, self.properties(asset_id), context)

    def rebuild_dependencies(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        record = self._require(asset_id)
        return self._register_dependencies(record, self.properties(asset_id))

    def _register_dependencies(self, record: Any, properties: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
        edges = [edge for edge in self._dependency_edges(properties) if self.database.asset(edge[0]) is not None]
        self.database.register_asset(
            record.source_path, record.asset_type, asset_id=record.asset_id,
            metadata=record.metadata, dependencies=edges,
        )
        return tuple(edges)

    def _dependency_edges(self, values: Mapping[str, Any]) -> list[tuple[str, str]]:
        candidates: list[tuple[str, str]] = []
        for key, kind in (
            ("root_asset_ids", "pipeline_root"), ("asset_ids", "pipeline_member"),
            ("cook_manifest_asset_id", "cook_manifest"), ("base_manifest_asset_id", "base_manifest"),
            ("platform_profile_asset_id", "platform_profile"), ("quality_profile_asset_id", "quality_profile"),
            ("validation_rule_set_asset_id", "validation_rules"),
        ):
            raw = values.get(key)
            entries = raw if isinstance(raw, (list, tuple, set)) else (raw,)
            candidates.extend((str(value), kind) for value in entries if value)
        result: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for edge in candidates:
            if edge not in seen:
                seen.add(edge); result.append(edge)
        return result

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None:
            raise KeyError(asset_id)
        if record.asset_type not in PIPELINE_ASSET_TYPES:
            raise ValueError(f"{record.asset_type} is not a pipeline asset type.")
        return record
