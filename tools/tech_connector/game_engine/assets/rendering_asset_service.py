"""First-class rendering sub-assets with deterministic, dependency-aware cooking."""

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
from tech_connector.game_engine.runtime.rendering_product_runtime_service import execute_rendering_product


RENDERING_ASSET_SCHEMA = "tech_connector.rendering_asset.v1"
RENDERING_RUNTIME_SCHEMA = "tech_connector.rendering_runtime.v1"
RENDERING_ASSET_TYPES = frozenset({
    "tc.material_function", "tc.shader_function", "tc.material_parameter_collection",
    "tc.texture_2d", "tc.texture_cube", "tc.texture_array", "tc.volume_texture",
    "tc.virtual_texture", "tc.render_target", "tc.texture_atlas", "tc.channel_pack",
    "tc.color_lut", "tc.environment_hdri", "tc.light_profile", "tc.decal_material",
    "tc.post_process_material", "tc.light_function", "tc.render_pipeline_profile",
    "tc.color_management_profile", "tc.shader_library", "tc.bake_set",
})


@dataclass(frozen=True)
class RenderingAssetIssue:
    severity: str
    code: str
    message: str
    subject: str = ""
    fix: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RenderingAssetService:
    """Edit small authoring documents immediately; compile/closure work happens on cook."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.operations = AssetOperationsService(self.project_root, database)

    def create(
        self, type_id: str, name: str, *, folder: str | Path = "Assets/Rendering",
        properties: Mapping[str, Any] | None = None,
    ):
        resolved = str(type_id).casefold()
        if resolved not in RENDERING_ASSET_TYPES:
            raise ValueError(f"{type_id} is not a specialized rendering asset type.")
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
        payload = {"schema": RENDERING_ASSET_SCHEMA, "type_id": record.asset_type,
                   "name": record.source_path.name.split(".", 1)[0], "properties": properties}
        temporary = record.source_path.with_name(f".{record.source_path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, record.source_path)
        self._register_dependencies(record, properties)
        return properties

    def validate(self, asset_id: str, *, platform: str = "desktop") -> list[RenderingAssetIssue]:
        record = self._require(asset_id)
        values = self.properties(asset_id)
        issues: list[RenderingAssetIssue] = []
        for dependency, kind in self._dependency_edges(values):
            if self.database.asset(dependency) is None:
                issues.append(RenderingAssetIssue("error", "missing_dependency", f"Missing {kind}: {dependency}", dependency, "Choose a registered project asset."))

        type_id = record.asset_type
        if type_id in {"tc.material_function", "tc.shader_function", "tc.light_function", "tc.decal_material", "tc.post_process_material"}:
            graph = dict(values.get("graph") or {})
            if not list(graph.get("nodes") or ()):
                issues.append(RenderingAssetIssue("warning", "empty_graph", "Graph has no operations yet.", "graph", "Add a node or choose a starter template."))
        if type_id == "tc.material_parameter_collection":
            names = [str(row.get("name") or "") for row in values.get("parameters") or () if isinstance(row, Mapping)]
            if any(not name for name in names) or len(names) != len(set(names)):
                issues.append(RenderingAssetIssue("error", "invalid_parameters", "Parameter names must be unique and non-empty.", "parameters", "Rename duplicate or blank parameters."))
        dimensions = list(values.get("dimensions") or ())
        if type_id in {"tc.texture_2d", "tc.render_target"} and (len(dimensions) != 2 or any(int(value) <= 0 for value in dimensions)):
            issues.append(RenderingAssetIssue("error", "invalid_dimensions", "A positive width and height are required.", "dimensions", "Set dimensions such as 1024 × 1024."))
        if type_id == "tc.volume_texture" and (len(dimensions) != 3 or any(int(value) <= 0 for value in dimensions)):
            issues.append(RenderingAssetIssue("error", "invalid_dimensions", "Positive width, height, and depth are required.", "dimensions", "Set three positive dimensions."))
        if type_id == "tc.texture_cube" and not values.get("source_asset_id") and len(values.get("faces") or ()) != 6:
            issues.append(RenderingAssetIssue("error", "cube_source", "Texture Cube requires an equirectangular source or six faces.", "faces", "Assign a source texture or all six cube faces."))
        if type_id == "tc.texture_array" and not list(values.get("layers") or ()):
            issues.append(RenderingAssetIssue("error", "array_layers", "Texture Array requires at least one layer.", "layers", "Add compatible Texture 2D assets."))
        if type_id == "tc.virtual_texture":
            tile = int(values.get("tile_size") or 0)
            if tile < 32 or tile & (tile - 1):
                issues.append(RenderingAssetIssue("error", "invalid_tile_size", "Virtual-texture tile size must be a power of two and at least 32.", "tile_size", "Use 64, 128, or 256."))
        if type_id == "tc.texture_atlas" and not list(values.get("entries") or ()):
            issues.append(RenderingAssetIssue("warning", "empty_atlas", "Atlas has no source entries.", "entries", "Add textures or sprites before building."))
        if type_id == "tc.channel_pack" and not any(dict(values.get("channels") or {}).values()):
            issues.append(RenderingAssetIssue("error", "empty_channels", "Channel Pack has no channel assignments.", "channels", "Assign R, G, B, or A sources."))
        if type_id == "tc.color_lut" and int(values.get("size") or 0) not in {16, 32, 64}:
            issues.append(RenderingAssetIssue("error", "invalid_lut_size", "Color LUT size must be 16, 32, or 64.", "size", "Choose a supported cube size."))
        if type_id == "tc.render_pipeline_profile" and not list(values.get("passes") or ()):
            issues.append(RenderingAssetIssue("error", "missing_passes", "Render pipeline requires at least one pass.", "passes", "Add a main color pass."))
        if type_id == "tc.shader_library" and not list(values.get("root_asset_ids") or ()):
            issues.append(RenderingAssetIssue("error", "missing_shader_roots", "Shader Library requires material or shader roots.", "root_asset_ids", "Add assets whose permutations should be compiled."))
        if type_id == "tc.bake_set" and not list(values.get("outputs") or ()):
            issues.append(RenderingAssetIssue("error", "missing_bake_outputs", "Bake Set requires at least one output map.", "outputs", "Add base color, normal, ORM, lightmap, or another output."))
        if platform in {"mobile", "android", "ios"} and type_id == "tc.render_target" and str(values.get("format")) in {"rgba32f", "rgba16f"}:
            issues.append(RenderingAssetIssue("warning", "expensive_mobile_format", "Floating-point render target is expensive on mobile.", "format", "Use rgba8 or r11g11b10f when acceptable."))
        return issues

    def cook(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self._require(asset_id)
        issues = self.validate(asset_id, platform=platform)
        errors = [item.message for item in issues if item.severity == "error"]
        if errors:
            raise ValueError("Rendering asset is not cookable: " + " ".join(errors))
        payload = {
            "schema": RENDERING_RUNTIME_SCHEMA, "asset_id": asset_id, "type_id": record.asset_type,
            "platform": str(platform), "quality": str(quality), "properties": self.properties(asset_id),
            "dependency_closure": list(self.database.dependency_closure((asset_id,))),
            "warnings": [item.to_dict() for item in issues if item.severity == "warning"],
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(
            asset_id, f"rendering_runtime:{platform}:{quality}", encoded,
            metadata={"type_id": record.asset_type, "platform": platform, "quality": quality},
            extension=".tcrender",
        )

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Execute the portable runtime behavior represented by this rendering product."""
        record = self._require(asset_id)
        errors = [issue.message for issue in self.validate(asset_id) if issue.severity == "error"]
        if errors:
            raise ValueError("Rendering asset is not executable: " + " ".join(errors))
        return execute_rendering_product(record.asset_type, self.properties(asset_id), context)

    def rebuild_dependencies(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        record = self._require(asset_id)
        return self._register_dependencies(record, self.properties(asset_id))

    def _register_dependencies(self, record: Any, values: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
        edges = [edge for edge in self._dependency_edges(values) if self.database.asset(edge[0]) is not None]
        self.database.register_asset(record.source_path, record.asset_type, asset_id=record.asset_id,
                                     metadata=record.metadata, dependencies=edges)
        return tuple(edges)

    def _dependency_edges(self, values: Mapping[str, Any]) -> list[tuple[str, str]]:
        candidates: list[tuple[str, str]] = []
        singular = {
            "source_asset_id": "render_source", "color_profile_asset_id": "color_profile",
            "render_pipeline_asset_id": "render_pipeline", "parameter_collection_asset_id": "parameter_collection",
        }
        plural = {
            "root_asset_ids": "shader_root", "layers": "texture_layer", "faces": "cube_face",
            "input_asset_ids": "render_input", "material_asset_ids": "material_input",
        }
        for key, kind in singular.items():
            if values.get(key): candidates.append((str(values[key]), kind))
        for key, kind in plural.items():
            for value in values.get(key) or ():
                candidate = str(value.get("asset_id") or "") if isinstance(value, Mapping) else str(value)
                if candidate: candidates.append((candidate, kind))
        for row in dict(values.get("channels") or {}).values():
            candidate = str(row.get("asset_id") or "") if isinstance(row, Mapping) else (str(row) if isinstance(row, str) else "")
            if candidate: candidates.append((candidate, "channel_source"))
        for row in values.get("entries") or ():
            if isinstance(row, Mapping) and row.get("asset_id"):
                candidates.append((str(row["asset_id"]), "atlas_entry"))
        result: list[tuple[str, str]] = []
        seen: set[str] = set()
        for dependency, kind in candidates:
            if dependency and dependency not in seen:
                seen.add(dependency); result.append((dependency, kind))
        return result

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None: raise KeyError(asset_id)
        if record.asset_type not in RENDERING_ASSET_TYPES:
            raise ValueError(f"{record.asset_type} is not a specialized rendering asset type.")
        return record
