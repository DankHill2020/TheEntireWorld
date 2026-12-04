"""Portable simulation/FX authoring products and explicit cache fallbacks."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties
from tech_connector.game_engine.runtime.simulation_product_runtime_service import execute_simulation_product


SIMULATION_ASSET_SCHEMA = "tech_connector.simulation_asset.v1"
SIMULATION_RUNTIME_SCHEMA = "tech_connector.simulation_asset.runtime.v1"
SIMULATION_ASSET_TYPES = frozenset({
    "tc.particle_system", "tc.emitter", "tc.fx_module", "tc.fx_parameter_collection",
    "tc.simulation_cache", "tc.cloth_cache", "tc.groom_cache", "tc.rigid_body_simulation",
    "tc.soft_body_simulation", "tc.rope_cable", "tc.fluid_simulation", "tc.pyro_simulation",
    "tc.ocean_simulation", "tc.destruction_fracture", "tc.crowd_simulation",
    "tc.force_field", "tc.vector_field", "tc.flipbook", "tc.vertex_animation_texture",
    "tc.procedural_simulation_graph",
})
CACHE_TYPES = frozenset({"tc.simulation_cache", "tc.cloth_cache", "tc.groom_cache", "tc.flipbook", "tc.vertex_animation_texture"})


@dataclass(frozen=True)
class SimulationAssetIssue:
    severity: str
    code: str
    message: str
    subject: str = ""
    fix: str = ""

    def to_dict(self) -> dict[str, Any]: return asdict(self)


@dataclass(frozen=True)
class SimulationIngestReceipt:
    provider: str
    source_asset_id: str
    asset_ids: tuple[str, ...]
    source_to_asset: dict[str, str]
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]: return asdict(self)


class SimulationAssetService:
    """Keeps hot edits local; closure/index generation happens only during cook."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.operations = AssetOperationsService(self.project_root, database)

    def create(self, type_id: str, name: str, *, folder: str | Path = "Assets/Simulation",
               properties: Mapping[str, Any] | None = None):
        resolved = str(type_id).casefold()
        if resolved not in SIMULATION_ASSET_TYPES: raise ValueError(f"{type_id} is not a simulation asset type.")
        values = default_asset_properties(resolved); values.update(deepcopy(dict(properties or {})))
        receipt = self.operations.create_asset(resolved, name, folder=folder, properties=values)
        self.rebuild_dependencies(receipt.asset_id); return receipt

    def ingest_products(self, provider: str, source_asset_id: str, products: Sequence[Mapping[str, Any]], *,
                        folder: str | Path = "Assets/Simulation/Converted") -> SimulationIngestReceipt:
        if self.database.asset(str(source_asset_id)) is None: raise KeyError(source_asset_id)
        created: list[str] = []; mapping: dict[str, str] = {}; warnings: list[str] = []
        for index, raw in enumerate(products):
            product = dict(raw); type_id = str(product.get("type_id") or "").casefold()
            if type_id not in SIMULATION_ASSET_TYPES:
                fallback = str(product.get("fallback_type_id") or "tc.simulation_cache")
                if fallback not in CACHE_TYPES: fallback = "tc.simulation_cache"
                warnings.append(f"{product.get('name') or index}: unsupported {type_id or 'construct'} preserved as {fallback}.")
                type_id = fallback
            source_id = str(product.get("source_id") or product.get("name") or index)
            properties = deepcopy(dict(product.get("properties") or {}))
            properties.update({"source_asset_id": source_asset_id, "source_provider": str(provider),
                               "source_id": source_id, "source_extensions": deepcopy(list(product.get("source_extensions") or ())),
                               "fallback_policy": str(product.get("fallback_policy") or properties.get("fallback_policy") or "bake")})
            receipt = self.create(type_id, str(product.get("name") or f"Simulation_{index + 1}"), folder=folder, properties=properties)
            created.append(receipt.asset_id); mapping[source_id] = receipt.asset_id
        return SimulationIngestReceipt(str(provider), str(source_asset_id), tuple(created), mapping, tuple(warnings))

    def properties(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id); payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        values = default_asset_properties(record.asset_type); values.update(deepcopy(dict(payload.get("properties") or {}))); return values

    def update(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        record = self._require(asset_id); properties = self.properties(asset_id); properties.update(deepcopy(dict(values or {})))
        payload = {"schema": SIMULATION_ASSET_SCHEMA, "type_id": record.asset_type,
                   "name": record.source_path.name.split(".", 1)[0], "properties": properties}
        temporary = record.source_path.with_name(f".{record.source_path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"); os.replace(temporary, record.source_path)
        self._register_dependencies(record, properties); return properties

    def validate(self, asset_id: str) -> list[SimulationAssetIssue]:
        record = self._require(asset_id); values = self.properties(asset_id); issues: list[SimulationAssetIssue] = []
        for dependency, kind in self._dependency_edges(values):
            if self.database.asset(dependency) is None:
                issues.append(SimulationAssetIssue("error", "missing_dependency", f"Missing {kind}: {dependency}", dependency, "Choose a registered project asset."))
        required = {
            "tc.particle_system": ("emitter_asset_ids",), "tc.emitter": ("modules", "renderers"),
            "tc.fx_module": ("graph",), "tc.fx_parameter_collection": ("parameters",),
            "tc.simulation_cache": ("frame_range", "channels"), "tc.cloth_cache": ("cloth_asset_id", "frame_range"),
            "tc.groom_cache": ("groom_asset_id", "frame_range"), "tc.rigid_body_simulation": ("body_asset_ids",),
            "tc.soft_body_simulation": ("mesh_asset_id",), "tc.rope_cable": ("points",),
            "tc.fluid_simulation": ("domain",), "tc.pyro_simulation": ("domain",),
            "tc.ocean_simulation": ("spectrum",), "tc.destruction_fracture": ("source_mesh_asset_id", "pieces"),
            "tc.crowd_simulation": ("agent_asset_ids",), "tc.force_field": ("field_type",),
            "tc.vector_field": ("dimensions", "vectors"), "tc.flipbook": ("texture_asset_id", "frame_grid"),
            "tc.vertex_animation_texture": ("mesh_asset_id", "position_texture_asset_id"),
            "tc.procedural_simulation_graph": ("graph",),
        }.get(record.asset_type, ())
        for key in required:
            if not values.get(key): issues.append(SimulationAssetIssue("error", "required_value", f"{key} is required.", key))
        frame_range = list(values.get("frame_range") or ())
        if frame_range and (len(frame_range) != 2 or float(frame_range[1]) <= float(frame_range[0])):
            issues.append(SimulationAssetIssue("error", "invalid_frame_range", "Frame range end must be after its start.", "frame_range"))
        if values.get("sample_rate") is not None and float(values.get("sample_rate") or 0) <= 0:
            issues.append(SimulationAssetIssue("error", "invalid_sample_rate", "Sample rate must be positive.", "sample_rate"))
        dimensions = list(values.get("dimensions") or ())
        if record.asset_type == "tc.vector_field" and (len(dimensions) != 3 or any(int(value) <= 0 for value in dimensions)):
            issues.append(SimulationAssetIssue("error", "invalid_dimensions", "Vector field dimensions must be three positive values.", "dimensions"))
        if record.asset_type == "tc.fx_parameter_collection":
            names = [str(row.get("name") or "") for row in values.get("parameters") or () if isinstance(row, Mapping)]
            if any(not name for name in names) or len(names) != len(set(names)):
                issues.append(SimulationAssetIssue("error", "invalid_parameters", "FX parameter names must be unique and non-empty.", "parameters"))
        if str(values.get("fallback_policy") or "bake") not in {"native", "bake", "cache", "source_proxy", "disable", "error"}:
            issues.append(SimulationAssetIssue("error", "invalid_fallback", "Fallback must be native, bake, cache, source_proxy, disable, or error.", "fallback_policy"))
        return issues

    def cook(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self._require(asset_id); issues = self.validate(asset_id)
        errors = [issue.message for issue in issues if issue.severity == "error"]
        if errors: raise ValueError("Simulation asset is not cookable: " + " ".join(errors))
        payload = {"schema": SIMULATION_RUNTIME_SCHEMA, "asset_id": asset_id, "type_id": record.asset_type,
                   "platform": str(platform), "quality": str(quality), "properties": self.properties(asset_id),
                   "dependency_closure": list(self.database.dependency_closure((asset_id,))),
                   "warnings": [issue.to_dict() for issue in issues if issue.severity == "warning"]}
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(asset_id, f"simulation_asset:{platform}:{quality}", encoded,
                                           metadata={"type_id": record.asset_type, "platform": platform, "quality": quality},
                                           extension=".tcsimasset")

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        record = self._require(asset_id)
        errors = [issue.message for issue in self.validate(asset_id) if issue.severity == "error"]
        if errors: raise ValueError("Simulation asset is not executable: " + " ".join(errors))
        return execute_simulation_product(record.asset_type, self.properties(asset_id), context)

    def rebuild_dependencies(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        record = self._require(asset_id); return self._register_dependencies(record, self.properties(asset_id))

    def _register_dependencies(self, record: Any, values: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
        edges = [edge for edge in self._dependency_edges(values) if self.database.asset(edge[0]) is not None]
        self.database.register_asset(record.source_path, record.asset_type, asset_id=record.asset_id, metadata=record.metadata, dependencies=edges)
        return tuple(edges)

    @staticmethod
    def _dependency_edges(values: Mapping[str, Any]) -> list[tuple[str, str]]:
        candidates: list[tuple[str, str]] = []
        for key, value in values.items():
            if key.endswith("_asset_id") and value: candidates.append((str(value), key.removesuffix("_asset_id")))
            elif key.endswith("_asset_ids"):
                candidates.extend((str(item), key.removesuffix("_asset_ids")) for item in value or () if item)
        for key in ("modules", "renderers", "pieces", "agents", "inputs", "outputs"):
            for row in values.get(key) or ():
                if isinstance(row, Mapping):
                    for field in ("asset_id", "material_asset_id", "mesh_asset_id", "module_asset_id"):
                        if row.get(field): candidates.append((str(row[field]), key.rstrip("s")))
        result: list[tuple[str, str]] = []; seen: set[str] = set()
        for dependency, kind in candidates:
            if dependency and dependency not in seen: seen.add(dependency); result.append((dependency, kind))
        return result

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None: raise KeyError(asset_id)
        if record.asset_type not in SIMULATION_ASSET_TYPES: raise ValueError(f"{record.asset_type} is not a simulation asset type.")
        return record
