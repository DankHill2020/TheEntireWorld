"""Portable simulation/FX authoring products and explicit cache fallbacks."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from .asset_metadata_service import _write_asset_json
from .asset_family_types import SIMULATION_ASSET_TYPES
from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties
from tech_connector.game_engine.runtime.simulation_product_runtime_service import execute_simulation_product


SIMULATION_ASSET_SCHEMA = "tech_connector.simulation_asset.v1"
SIMULATION_RUNTIME_SCHEMA = "tech_connector.simulation_asset.runtime.v1"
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
        from .asset_batch_readback import publish_simulation

        if self.database.asset(str(source_asset_id)) is None: raise KeyError(source_asset_id)
        rows = list(products)
        if not rows:
            return SimulationIngestReceipt(str(provider), str(source_asset_id), (), {})
        return publish_simulation(self, {"provider": provider, "source_asset_id": source_asset_id,
                                         "products": rows, "folder": folder})

    def properties(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id); payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        values = default_asset_properties(record.asset_type); values.update(deepcopy(dict(payload.get("properties") or {}))); return values

    def update(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        record = self._require(asset_id); properties = self.properties(asset_id); properties.update(deepcopy(dict(values or {})))
        payload = {"schema": SIMULATION_ASSET_SCHEMA, "type_id": record.asset_type,
                   "name": record.source_path.name.split(".", 1)[0], "properties": properties}
        _write_asset_json(record.source_path, payload)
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
        graph = values.get("graph")
        if record.asset_type == "tc.procedural_simulation_graph" and isinstance(graph, Mapping):
            from ..runtime.scientific_simulation import from_graph, inspect_spec

            if str(graph.get("schema", "")).startswith("tc.science."):
                try:
                    inspect_spec(from_graph(graph))
                except (TypeError, ValueError, OverflowError) as exc:
                    issues.append(SimulationAssetIssue("error", "invalid_physical_experiment", str(exc), "graph"))
        if record.asset_type == "tc.destruction_fracture" and values.get("pieces"):
            from ..runtime.fracture_collection import validate_collection

            try:
                validate_collection(values)
            except ValueError as exc:
                issues.append(SimulationAssetIssue("error", "invalid_fracture_collection", str(exc), "pieces"))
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
        properties = self.properties(asset_id)
        if record.asset_type == "tc.vertex_animation_texture" and context is not None and (
                "vertex_index" in context or context.get("sample_frame") is True):
            from tech_connector.game_engine.runtime.simulation_product_runtime_service import load_vertex_animation_pixels

            texture = self.database.asset(str(properties.get("position_texture_asset_id") or ""))
            if texture is None or texture.asset_type != "tc.texture":
                raise ValueError("Playback requires a registered position texture")
            path = texture.source_path.resolve(strict=True)
            if self.project_root not in path.parents or path.suffix.lower() != ".dds":
                raise ValueError("Expected a project-local DDS position texture")
            stat = path.stat()
            if stat.st_size > 64 * 1024 * 1024:
                raise ValueError("Position texture exceeds the 64 MiB editor preview budget")
            layout = properties["encoding"]
            key = (path, stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns, stat.st_ino,
                   layout.get("dds_sha256"), layout.get("width"), layout.get("height"), layout.get("format"))
            cached = getattr(self, "_position_cache", None)
            if cached is None or cached[0] != key:
                pixels = load_vertex_animation_pixels(properties, path.read_bytes())
                cached = self._position_cache = (key, pixels)
            context = dict(context, vat_pixels=cached[1])
        return execute_simulation_product(record.asset_type, properties, context)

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
        # Keep the existing first role for shared dependencies, then include
        # typed links deeper in graphs, solver settings and simulation inputs.
        # Provider extensions are opaque round-trip data, including host IDs.
        def nested(value, role):
            if isinstance(value, Mapping):
                for field, item in value.items():
                    if field == "source_extensions":
                        continue
                    if field == "asset_id" or field.endswith("_asset_id"):
                        if item:
                            candidates.append((str(item), role))
                    elif field == "asset_ids" or field.endswith("_asset_ids"):
                        candidates.extend((str(key), role) for key in item or () if key)
                    else:
                        nested(item, role)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    nested(item, role)

        for key, value in values.items():
            if key != "source_extensions" and not key.endswith(("_asset_id", "_asset_ids")):
                nested(value, key.removesuffix("s"))
        result: list[tuple[str, str]] = []; seen: set[str] = set()
        for dependency, kind in candidates:
            if dependency and dependency not in seen: seen.add(dependency); result.append((dependency, kind))
        return result

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None: raise KeyError(asset_id)
        if record.asset_type not in SIMULATION_ASSET_TYPES: raise ValueError(f"{record.asset_type} is not a simulation asset type.")
        return record


def _plan_conversion(plan, payload):
    """Reserve every simulation product before writing documents or dependency rows."""
    warnings = []
    products = {}
    source = str(payload["source_asset_id"])
    for index, product in enumerate(payload["products"]):
        type_id = str(product.get("type_id") or "").casefold()
        if type_id not in SIMULATION_ASSET_TYPES:
            fallback = str(product.get("fallback_type_id") or "tc.simulation_cache")
            if fallback not in CACHE_TYPES:
                fallback = "tc.simulation_cache"
            warnings.append(f"{product.get('name') or index}: unsupported {type_id or 'construct'} preserved as {fallback}.")
            type_id = fallback
        source_id = str(product.get("source_id") or product.get("name") or index)
        path = plan.reserve(type_id, str(product.get("name") or f"Simulation_{index + 1}"), source_id)
        values = default_asset_properties(type_id)
        values.update(deepcopy(dict(product.get("properties") or {})))
        values.update({"source_asset_id": source, "source_provider": plan.provider,
                       "source_id": source_id, "source_extensions": deepcopy(list(product.get("source_extensions") or ())),
                       "fallback_policy": str(product.get("fallback_policy") or values.get("fallback_policy") or "bake")})
        products[path] = type_id, values
    plan.bind()
    for path, (kind, values) in products.items():
        plan.document(path, f"tech_connector.asset.{kind.removeprefix('tc.')}.v1", values,
                      SimulationAssetService._dependency_edges(values))
    return SimulationIngestReceipt(plan.provider, source, tuple(plan.ids.values()), plan.mapping, tuple(warnings))
