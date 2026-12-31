"""World-production assets shared by editor tools, Python automation, and cooks.

The module deliberately keeps authoring data declarative.  Expensive native terrain,
navigation, lighting, HLOD, and streaming backends can consume the same deterministic
runtime manifests without teaching each editor its own private format.
"""

from __future__ import annotations

from copy import deepcopy
from collections import deque
from dataclasses import asdict, dataclass
import hashlib
import json
import math


def directional_grid_route(grid, start, goal, heading, action_tiles):
    """Shortest command sequence. North increases y. Entry triggers exactly one warp."""
    names = ("north", "east", "south", "west")
    vectors = ((0, 1), (1, 0), (0, -1), (-1, 0))
    def clear(x, y):
        return 0 <= y < len(grid) and 0 <= x < len(grid[0]) and grid[y][x] == "."
    if heading not in names or not clear(*start) or not clear(*goal):
        raise ValueError("Choose a cardinal heading and open endpoints")
    tiles = [] if action_tiles is None else action_tiles
    if not isinstance(tiles, list) or len(tiles) > len(grid)*len(grid[0]):
        raise ValueError("Expected at most one action per tile")
    jumps = {}
    for row in tiles:
        if not isinstance(row, list) or len(row) != 4 or any(type(n) is not int for n in row):
            raise ValueError("Use [entry_x, entry_y, exit_x, exit_y]")
        src, dst = tuple(row[:2]), tuple(row[2:])
        if src in jumps or not clear(*src) or not clear(*dst):
            raise ValueError("Action tiles need unique entries and open endpoints")
        jumps[src] = dst
    root = (*start, names.index(heading))
    queue = deque([root])
    parents = {root: None}
    while queue:
        state = queue.popleft()
        x, y, direction = state
        if (x, y) == tuple(goal):
            moves = []
            while state != root:
                state, move = parents[state]
                moves.append(move)
            return dict(reachable=True, moves=moves[::-1], cost=len(moves))
        dx, dy = vectors[direction]
        for turn, command in ((0, "forward"), (-1, "left"), (1, "right")):
            facing = (direction + turn) % 4
            sx, sy = vectors[facing] if turn else (0, 0)
            entry = (x + dx + sx, y + dy + sy)
            if not clear(*entry):
                continue
            landing = jumps.get(entry, entry)
            nxt = (*landing, facing)
            if nxt not in parents:
                parents[nxt] = state, dict(command=command, entry=list(entry),
                                           landing=list(landing), heading=names[facing])
                queue.append(nxt)
    return dict(reachable=False, moves=[], cost=None)
from pathlib import Path
from typing import Any, Mapping, Sequence

from tech_connector.game_engine.authoring.procedural_biome_service import (
    BiomeDefinition,
    BiomeSpecies,
    generate_noise_heightfield,
    hydraulic_erode_heightfield,
    scatter_biome,
    thermal_erode_heightfield,
)

from tech_connector.game_engine.authoring.procedural_spatial_service import HeightField

from .asset_metadata_service import _write_asset_json
from .asset_family_types import WORLD_ASSET_TYPES, WORLD_PRODUCT_TYPES
from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties


WORLD_ASSET_SCHEMA = "tech_connector.world_asset.v1"
WORLD_RUNTIME_SCHEMA = "tech_connector.world_runtime.v1"
WORLD_EXECUTABLE_TYPES = WORLD_ASSET_TYPES


@dataclass(frozen=True)
class WorldAssetIssue:
    severity: str
    code: str
    message: str
    subject: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def terrain_defaults() -> dict[str, Any]:
    return {
        "terrain_version": 1, "source": "procedural", "resolution": [129, 129],
        "cell_size": 100.0, "height_scale": 2000.0, "seed": 1337,
        "noise": {"frequency": 0.018, "octaves": 6, "lacunarity": 2.0, "gain": 0.5},
        "erosion": {"mode": "thermal", "iterations": 8, "strength": 0.35},
        "heightmap_asset_id": "", "layers": [
            {"name": "Base", "material_asset_id": "", "weight": 1.0, "paintable": True},
        ],
        "lod": {"levels": 6, "screen_error": 1.0, "skirt_depth": 100.0},
        "collision": {"enabled": True, "lod": 1},
        "navigation": {"affects_navigation": True},
        "edit_layers": True, "runtime_virtual_texture": False,
    }


def foliage_type_defaults() -> dict[str, Any]:
    return {
        "foliage_version": 1, "mesh_asset_id": "", "density": 1.0,
        "scale_range": [0.85, 1.2], "yaw_range": [0.0, 360.0],
        "align_to_normal": True, "random_pitch": 4.0, "minimum_spacing": 100.0,
        "slope_range": [0.0, 50.0], "elevation_range": [-100000.0, 100000.0],
        "moisture_range": [0.0, 1.0], "temperature_range": [0.0, 1.0],
        "cull_distance": [5000.0, 30000.0], "cast_shadows": True,
        "collision": "none", "affects_navigation": False,
        "instance_lods": True, "wind": {"enabled": True, "strength": 1.0},
    }


def biome_defaults() -> dict[str, Any]:
    return {
        "biome_version": 1, "terrain_asset_id": "", "seed": 1337,
        "density": 0.55, "samples_per_cell": 1, "species": [],
        "exclusion_masks": [], "regeneration": "on_dependency_change",
        "partition_cell_size": 6400.0,
    }


def navigation_mesh_defaults() -> dict[str, Any]:
    return {
        "navigation_version": 1, "source_level_ids": [], "terrain_asset_ids": [], "bounds": [],
        "agents": [{"name": "Humanoid", "radius": 34.0, "height": 180.0,
                    "step_height": 45.0, "maximum_slope": 45.0}],
        "voxel_size": 10.0, "tile_size": 1024.0, "region_minimum_area": 2.0,
        "areas": [{"name": "Walkable", "cost": 1.0, "color": "#45d6bb"},
                  {"name": "Blocked", "cost": -1.0, "color": "#d95763"}],
        "modifiers": [], "off_mesh_links": [], "dynamic_obstacles": True,
        "runtime_generation": "dynamic_modifiers",
        "draw": {"polygons": True, "links": True, "tile_bounds": False},
    }


def lighting_scenario_defaults() -> dict[str, Any]:
    return {
        "lighting_version": 1, "mode": "hybrid", "source_level_ids": [], "terrain_asset_ids": [],
        "global_illumination": "dynamic", "lightmap_resolution": 64,
        "texel_density": 10.24, "indirect_bounces": 3, "quality": "production",
        "environment": {"sky_asset_id": "", "intensity": 1.0, "rotation": 0.0},
        "reflection_captures": [], "volumetric_samples": True,
        "virtual_shadow_maps": True, "denoise": True, "compression": True,
    }


def data_layer_defaults() -> dict[str, Any]:
    return {
        "data_layer_version": 1, "kind": "runtime", "parent_layer_id": "",
        "initial_state": "loaded", "asset_ids": [], "actor_paths": [],
        "runtime_rules": {"priority": 0, "distance": 0.0}, "color": "#50a8ff",
        "locked": False,
    }


def hlod_layer_defaults() -> dict[str, Any]:
    return {
        "hlod_version": 1, "method": "merged_mesh", "source_data_layer_ids": [],
        "transition_distance": 50000.0, "loading_range": 75000.0,
        "cell_size": 25600.0, "reduction_ratio": 0.25, "minimum_actor_count": 2,
        "merge_materials": True, "material_texture_size": 1024,
        "generate_collision": False, "include_impostors": True,
    }


def world_partition_defaults() -> dict[str, Any]:
    return {
        "partition_version": 1, "source_level_id": "", "enabled": True,
        "cell_size": 12800.0, "loading_range": 76800.0,
        "data_layer_ids": [], "hlod_layer_ids": [],
        "streaming_sources": [{"name": "Player", "shape": "sphere", "priority": 100,
                               "range_multiplier": 1.0}],
        "budgets": {"maximum_loaded_cells": 256, "memory_mb": 2048,
                    "io_mb_per_second": 256, "maximum_requests": 16},
        "always_loaded_asset_ids": [], "cook_empty_cells": False,
    }


_DEFAULT_FACTORIES = {
    "tc.terrain": terrain_defaults, "tc.foliage_type": foliage_type_defaults,
    "tc.biome": biome_defaults, "tc.navigation_mesh": navigation_mesh_defaults,
    "tc.lighting_scenario": lighting_scenario_defaults, "tc.data_layer": data_layer_defaults,
    "tc.hlod_layer": hlod_layer_defaults, "tc.world_partition": world_partition_defaults,
}


def defaults_for_world_asset(type_id: str) -> dict[str, Any]:
    resolved = str(type_id).casefold()
    if resolved in WORLD_PRODUCT_TYPES:
        return default_asset_properties(resolved)
    try:
        return _DEFAULT_FACTORIES[resolved]()
    except KeyError as exc:
        raise ValueError(f"Unsupported world asset type: {type_id}") from exc


class WorldAssetService:
    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.operations = AssetOperationsService(self.project_root, database)

    def create(self, type_id: str, name: str, *, folder: str | Path = "Assets/World",
               properties: Mapping[str, Any] | None = None):
        values = defaults_for_world_asset(type_id)
        values.update(deepcopy(dict(properties or {})))
        receipt = self.operations.create_asset(type_id, name, folder=folder, properties=values)
        self.update(receipt.asset_id, values, replace=True)
        return receipt

    def properties(self, asset_id: str) -> dict[str, Any]:
        record, payload = self._load(asset_id)
        values = defaults_for_world_asset(record.asset_type)
        values.update(deepcopy(dict(payload.get("properties") or {})))
        return values

    def update(self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False) -> dict[str, Any]:
        record, payload = self._load(asset_id)
        properties = defaults_for_world_asset(record.asset_type) if replace else self.properties(asset_id)
        properties.update(deepcopy(dict(values or {})))
        payload["properties"] = properties
        _write_asset_json(record.source_path, payload)
        dependencies = tuple((reference, "world_reference") for reference in sorted(_asset_references(properties))
                             if reference != asset_id and self.database.asset(reference) is not None)
        self.database.register_asset(record.source_path, record.asset_type, asset_id=asset_id,
                                     metadata=record.metadata, dependencies=dependencies)
        return properties

    def validate(self, asset_id: str) -> list[WorldAssetIssue]:
        record, _payload = self._load(asset_id)
        values = self.properties(asset_id)
        issues = validate_world_asset(record.asset_type, values)
        for reference in _asset_references(values):
            if self.database.asset(reference) is None:
                issues.append(WorldAssetIssue("error", "missing_reference",
                                              f"Referenced asset does not exist: {reference}", reference))
        return _unique_issues(issues)

    def build_preview(self, asset_id: str, *, maximum_resolution: int = 257) -> dict[str, Any]:
        record, _payload = self._load(asset_id)
        values = self.properties(asset_id)
        if record.asset_type == "tc.terrain":
            return _build_terrain(values, maximum_resolution=maximum_resolution)
        if record.asset_type == "tc.biome":
            terrain_id = str(values.get("terrain_asset_id") or "")
            terrain = self.database.asset(terrain_id)
            if terrain is None or terrain.asset_type != "tc.terrain":
                raise ValueError("Biome preview requires a valid Terrain asset.")
            terrain_payload = _build_terrain(self.properties(terrain_id), maximum_resolution=maximum_resolution)
            return _build_biome(values, terrain_payload, self)
        return compile_world_payload(record.asset_type, values, platform="editor", quality="preview")

    def compile(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record, _payload = self._load(asset_id)
        errors = [item.message for item in self.validate(asset_id) if item.severity == "error"]
        if errors:
            raise ValueError(f"{record.source_path.name} is not cookable: " + "; ".join(errors))
        values = self.properties(asset_id)
        payload = compile_world_payload(record.asset_type, values, platform=platform, quality=quality)
        if record.asset_type == "tc.terrain":
            cap = _resolution_cap(platform, quality)
            payload["generated"] = _build_terrain(values, maximum_resolution=cap)
        elif record.asset_type == "tc.biome":
            terrain_id = str(values.get("terrain_asset_id") or "")
            terrain = self.database.asset(terrain_id)
            if terrain is not None and terrain.asset_type == "tc.terrain":
                terrain_payload = _build_terrain(self.properties(terrain_id), maximum_resolution=_resolution_cap(platform, quality))
                payload["generated"] = _build_biome(values, terrain_payload, self)
        extension = ".tcworldbin"
        return self.database.store_derived(
            asset_id, f"world:{record.asset_type}:{platform}:{quality}",
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"),
            metadata={"platform": platform, "quality": quality, "type_id": record.asset_type},
            extension=extension,
        )

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Evaluate portable world-product behavior without a viewport session."""
        from tech_connector.game_engine.runtime.world_product_runtime_service import execute_world_product

        record, _payload = self._load(asset_id)
        runtime = deepcopy(dict(context or {}))
        if record.asset_type in {"tc.terrain", "tc.biome"}:
            runtime["generated_preview"] = self.build_preview(asset_id, maximum_resolution=int(runtime.get("maximum_resolution", 65)))
        return execute_world_product(record.asset_type, self.properties(asset_id), runtime)

    def _load(self, asset_id: str):
        record = self.database.asset(asset_id)
        if record is None or record.asset_type not in WORLD_ASSET_TYPES:
            raise KeyError(f"Unknown world-production asset: {asset_id}")
        try:
            payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Could not read {record.source_path.name}: {exc}") from exc
        return record, payload


def validate_world_asset(type_id: str, values: Mapping[str, Any]) -> list[WorldAssetIssue]:
    issues: list[WorldAssetIssue] = []
    def error(code: str, message: str, subject: str = "") -> None:
        issues.append(WorldAssetIssue("error", code, message, subject))
    if type_id == "tc.terrain":
        resolution = list(values.get("resolution") or ())
        if len(resolution) != 2 or any(int(value) < 2 for value in resolution):
            error("resolution", "Terrain resolution must contain two values of at least 2.", "resolution")
        elif any((int(value) - 1) & (int(value) - 2) for value in resolution):
            issues.append(WorldAssetIssue("warning", "patch_alignment",
                                          "Power-of-two-plus-one terrain dimensions stream most efficiently.", "resolution"))
        heights = values.get("height_data") or ()
        if heights and len(resolution) == 2 and len(heights) != int(resolution[0]) * int(resolution[1]):
            error("height_data", "Painted height count does not match terrain resolution.", "height_data")
        if float(values.get("cell_size", 0.0)) <= 0.0:
            error("cell_size", "Terrain cell size must be positive.", "cell_size")
        layers = [dict(row) for row in values.get("layers") or ()]
        names = [str(row.get("name") or "") for row in layers]
        if not layers or any(not name for name in names) or len(names) != len(set(names)):
            error("layers", "Terrain needs uniquely named paint layers.", "layers")
    elif type_id == "tc.foliage_type":
        if not str(values.get("mesh_asset_id") or ""):
            error("mesh", "Choose a mesh for this Foliage Type.", "mesh_asset_id")
        scale = list(values.get("scale_range") or ())
        if len(scale) != 2 or float(scale[0]) <= 0.0 or float(scale[1]) < float(scale[0]):
            error("scale_range", "Foliage scale range must be positive and ordered.", "scale_range")
        if float(values.get("minimum_spacing", 0.0)) < 0.0:
            error("spacing", "Minimum spacing cannot be negative.", "minimum_spacing")
    elif type_id == "tc.biome":
        if not str(values.get("terrain_asset_id") or ""):
            error("terrain", "Choose a Terrain asset for biome generation.", "terrain_asset_id")
        species = [dict(row) for row in values.get("species") or ()]
        if not species:
            error("species", "Add at least one Foliage Type to the biome.", "species")
        if any(not str(row.get("foliage_type_id") or "") for row in species):
            error("species_reference", "Every biome species needs a Foliage Type asset.", "species")
        if not 0.0 <= float(values.get("density", 0.0)) <= 1.0:
            error("density", "Biome density must be between zero and one.", "density")
    elif type_id == "tc.navigation_mesh":
        agents = [dict(row) for row in values.get("agents") or ()]
        if not agents:
            error("agents", "Add at least one navigation agent profile.", "agents")
        agent_names = [str(row.get("name") or "").strip() for row in agents]
        if any(not name for name in agent_names) or len(set(agent_names)) != len(agent_names):
            error("agent_names", "Navigation agent names must be present and unique.", "agents")
        for row in agents:
            size = row.get("footprint_cells", (1, 1))
            if (not isinstance(size, (list, tuple)) or len(size) != 2
                    or any(type(v) is not int or v < 1 for v in size)):
                error("agent_footprint", "Use positive integer width and depth in cells.", "agents")
            if float(row.get("radius", 0.0)) <= 0.0 or float(row.get("height", 0.0)) <= 0.0:
                error("agent_size", "Navigation agents require positive radius and height.", str(row.get("name") or "agents"))
            if float(row.get("step_height", 0.0)) < 0.0 or not 0.0 <= float(row.get("maximum_slope", 0.0)) <= 90.0:
                error("agent_movement", "Agent step height cannot be negative and slope must be between 0 and 90 degrees.", str(row.get("name") or "agents"))
        if float(values.get("voxel_size", 0.0)) <= 0.0 or float(values.get("tile_size", 0.0)) <= 0.0:
            error("navigation_grid", "Navigation voxel and tile sizes must be positive.")
        areas = [dict(row) for row in values.get("areas") or ()]
        area_names = [str(row.get("name") or "").strip() for row in areas]
        if "Walkable" not in area_names or any(not name for name in area_names) or len(set(area_names)) != len(area_names):
            error("navigation_areas", "Navigation areas must be uniquely named and include Walkable.", "areas")
        known_areas = set(area_names)
        for modifier in values.get("modifiers") or ():
            row = dict(modifier)
            if str(row.get("area") or "Walkable") not in known_areas:
                error("modifier_area", "Every navigation modifier must reference a known area.", str(row.get("id") or "modifiers"))
            minimum, maximum = list(row.get("minimum") or ()), list(row.get("maximum") or ())
            if len(minimum) < 2 or len(maximum) < 2 or float(minimum[0]) > float(maximum[0]) or float(minimum[-1]) > float(maximum[-1]):
                error("modifier_bounds", "Navigation modifier bounds must contain ordered minimum and maximum points.", str(row.get("id") or "modifiers"))
        for link in values.get("off_mesh_links") or ():
            row = dict(link); start, end = list(row.get("start") or ()), list(row.get("end") or ())
            if len(start) < 2 or len(end) < 2:
                error("navigation_link", "Off-mesh links require start and end points.", str(row.get("id") or "links"))
            if str(row.get("area") or "Walkable") not in known_areas:
                error("link_area", "Every off-mesh link must reference a known area.", str(row.get("id") or "links"))
    elif type_id == "tc.lighting_scenario":
        if str(values.get("mode") or "") not in {"baked", "dynamic", "hybrid"}:
            error("mode", "Lighting mode must be baked, dynamic, or hybrid.", "mode")
        if int(values.get("lightmap_resolution", 0)) <= 0 or int(values.get("indirect_bounces", -1)) < 0:
            error("bake_settings", "Lighting bake resolution must be positive and bounces non-negative.")
    elif type_id == "tc.data_layer":
        if str(values.get("kind") or "") not in {"runtime", "editor"}:
            error("kind", "Data Layer kind must be runtime or editor.", "kind")
        if str(values.get("initial_state") or "") not in {"unloaded", "loaded", "activated"}:
            error("initial_state", "Data Layer state must be unloaded, loaded, or activated.", "initial_state")
    elif type_id == "tc.hlod_layer":
        if str(values.get("method") or "") not in {"instancing", "merged_mesh", "simplified_mesh", "impostor"}:
            error("method", "Choose a supported HLOD generation method.", "method")
        ratio = float(values.get("reduction_ratio", 0.0))
        if not 0.0 < ratio <= 1.0:
            error("reduction_ratio", "HLOD reduction ratio must be above zero and at most one.", "reduction_ratio")
    elif type_id == "tc.world_partition":
        if not str(values.get("source_level_id") or ""):
            error("source_level", "Choose the Level managed by this World Partition.", "source_level_id")
        if float(values.get("cell_size", 0.0)) <= 0.0 or float(values.get("loading_range", 0.0)) <= 0.0:
            error("streaming_grid", "World Partition cell size and loading range must be positive.")
        budgets = dict(values.get("budgets") or {})
        if any(float(budgets.get(key, 0.0)) <= 0.0 for key in ("maximum_loaded_cells", "memory_mb", "io_mb_per_second", "maximum_requests")):
            error("budgets", "All World Partition streaming budgets must be positive.", "budgets")
    elif type_id in WORLD_PRODUCT_TYPES:
        required = {
            "tc.level_instance": ("level_asset_id",),
            "tc.world_template": ("root_level_asset_id",),
            "tc.spline_asset": ("points",),
            "tc.landscape_layer": ("layer_type", "data"),
            "tc.landscape_material_layer": ("material_asset_id",),
            "tc.water_body": ("shape",),
            "tc.sky_atmosphere_profile": ("planet_radius", "atmosphere_height"),
            "tc.navigation_query_filter": ("area_costs",),
            "tc.navigation_link_set": ("links",),
            "tc.spawn_set": ("entries",),
            "tc.streaming_source_profile": ("shape", "loading_range"),
            "tc.world_data_registry": ("entries",),
            "tc.procedural_content_rule_set": ("graph",),
        }.get(type_id, ())
        for key in required:
            if values.get(key) in (None, "", [], {}):
                error("required_value", f"{key} is required.", key)
        if type_id == "tc.spline_asset" and values.get("points") and len(list(values.get("points") or ())) < 2:
            error("spline_points", "A spline requires at least two points.", "points")
        if type_id == "tc.water_body" and float(values.get("depth", 0.0)) <= 0.0:
            error("water_depth", "Water depth must be positive.", "depth")
        if type_id == "tc.sky_atmosphere_profile" and any(float(values.get(key, 0.0)) <= 0.0 for key in ("planet_radius", "atmosphere_height")):
            error("atmosphere_dimensions", "Planet radius and atmosphere height must be positive.")
        if type_id == "tc.streaming_source_profile" and float(values.get("loading_range", 0.0)) <= 0.0:
            error("loading_range", "Streaming range must be positive.", "loading_range")
        if type_id in {"tc.world_data_registry", "tc.spawn_set"}:
            rows = [dict(row) for row in values.get("entries") or () if isinstance(row, Mapping)]
            keys = [str(row.get("key") or row.get("name") or row.get("id") or "") for row in rows]
            if any(not key for key in keys) or len(keys) != len(set(keys)):
                error("entry_keys", "Entries need unique, non-empty keys.", "entries")
    else:
        error("type", f"Unsupported world asset type: {type_id}")
    return issues


def compile_world_payload(type_id: str, values: Mapping[str, Any], *, platform: str, quality: str) -> dict[str, Any]:
    runtime = deepcopy(dict(values))
    runtime.pop("draw", None)
    if type_id == "tc.terrain":
        runtime.pop("height_data", None)
        runtime.pop("height_data_erosion", None)
        runtime.pop("layer_weights", None)
    if type_id == "tc.world_partition":
        budgets = dict(runtime.get("budgets") or {})
        scale = {"low": 0.5, "medium": 0.75, "high": 1.0, "epic": 1.25}.get(str(quality).casefold(), 1.0)
        budgets["maximum_loaded_cells"] = max(1, int(float(budgets.get("maximum_loaded_cells", 256)) * scale))
        budgets["memory_mb"] = max(1.0, float(budgets.get("memory_mb", 2048)) * scale)
        runtime["budgets"] = budgets
    return {"schema": WORLD_RUNTIME_SCHEMA, "type_id": type_id, "platform": str(platform),
            "quality": str(quality), "runtime": runtime}


def apply_terrain_brush(
    values: Mapping[str, Any], *, center: tuple[float, float], radius: float, strength: float,
    mode: str = "raise", layer: str = "Base", target_height: float | None = None,
) -> dict[str, Any]:
    """Apply a normalized UV-space sculpt or paint stroke to editable terrain samples."""
    result = deepcopy(dict(values))
    amount = float(strength)
    if amount == 0.0:
        return result
    generated = _editable_terrain(result)
    width, depth = int(generated["width"]), int(generated["depth"])
    heights = [float(value) for value in generated["heights"]]
    cx = max(0.0, min(1.0, float(center[0]))) * (width - 1)
    cz = max(0.0, min(1.0, float(center[1]))) * (depth - 1)
    sample_radius = max(0.5, float(radius) * max(width - 1, depth - 1))
    source = list(heights)
    weights = deepcopy(dict(result.get("layer_weights") or {}))
    paint_values = [float(value) for value in weights.get(str(layer), [0.0] * (width * depth))]
    if len(paint_values) != width * depth:
        paint_values = [0.0] * (width * depth)
    changed = False
    for z in range(max(0, int(cz - sample_radius)), min(depth, int(cz + sample_radius) + 2)):
        for x in range(max(0, int(cx - sample_radius)), min(width, int(cx + sample_radius) + 2)):
            distance = math.hypot(x - cx, z - cz) / sample_radius
            if distance > 1.0:
                continue
            falloff = (1.0 - distance) ** 2 * (3.0 - 2.0 * (1.0 - distance))
            index = z * width + x
            if mode == "paint":
                old = paint_values[index]
                paint_values[index] = max(0.0, min(1.0, old + amount * falloff))
                changed |= old != paint_values[index]
            elif mode == "flatten":
                target = float(target_height if target_height is not None else source[int(round(cz)) * width + int(round(cx))])
                heights[index] += (target - heights[index]) * max(0.0, min(1.0, abs(amount) * falloff))
            elif mode == "smooth":
                neighbors = [source[nz * width + nx]
                             for nz in range(max(0, z - 1), min(depth, z + 2))
                             for nx in range(max(0, x - 1), min(width, x + 2))]
                average = sum(neighbors) / len(neighbors)
                heights[index] += (average - heights[index]) * max(0.0, min(1.0, abs(amount) * falloff))
            else:
                direction = -1.0 if mode == "lower" else 1.0
                heights[index] += direction * abs(amount) * falloff * float(result.get("height_scale", 1.0)) * 0.02
    if mode == "paint":
        if not changed:
            return result
        weights[str(layer)] = paint_values
        result["layer_weights"] = weights
    else:
        if heights == source:
            return result
        result["height_data"] = heights
        result["height_data_erosion"] = deepcopy(dict(result.get("erosion") or {}))
        result["source"] = "painted"
    result["edit_revision"] = int(result.get("edit_revision", 0)) + 1
    return result


def build_terrain_preview(values: Mapping[str, Any], *, maximum_resolution: int = 257) -> dict[str, Any]:
    return _build_terrain(values, maximum_resolution=maximum_resolution)


def apply_foliage_brush(
    values: Mapping[str, Any], *, center: tuple[float, float], radius: float,
    density: float = 1.0, erase: bool = False, seed: int = 0,
) -> dict[str, Any]:
    """Paint stable manual foliage instances in normalized terrain space."""
    result = deepcopy(dict(values))
    instances = [dict(row) for row in result.get("manual_instances") or ()]
    center_x, center_z = (max(0.0, min(1.0, float(value))) for value in center)
    brush_radius = max(0.001, float(radius))
    if erase:
        instances = [row for row in instances if math.hypot(float(row.get("u", 0.0)) - center_x,
                                                              float(row.get("v", 0.0)) - center_z) > brush_radius]
    else:
        attempts = max(1, int(max(0.0, float(density)) * 24.0 * brush_radius * brush_radius + 1))
        stroke = int(result.get("paint_revision", 0))
        spacing = max(0.002, float(result.get("minimum_spacing", 100.0)) / 100000.0)
        for index in range(attempts):
            digest = hashlib.sha256(f"{seed}|{stroke}|{index}".encode("utf-8")).digest()
            angle = int.from_bytes(digest[:4], "big") / 2**32 * math.tau
            radial = math.sqrt(int.from_bytes(digest[4:8], "big") / 2**32) * brush_radius
            u = max(0.0, min(1.0, center_x + math.cos(angle) * radial))
            v = max(0.0, min(1.0, center_z + math.sin(angle) * radial))
            if any(math.hypot(float(row.get("u", 0.0)) - u, float(row.get("v", 0.0)) - v) < spacing for row in instances):
                continue
            instances.append({"id": f"paint:{stroke}:{index}", "u": u, "v": v,
                              "yaw": int.from_bytes(digest[8:12], "big") / 2**32 * 360.0,
                              "scale": 0.85 + int.from_bytes(digest[12:16], "big") / 2**32 * 0.35})
    result["manual_instances"] = instances
    result["paint_revision"] = int(result.get("paint_revision", 0)) + 1
    return result


def build_navigation_preview(values: Mapping[str, Any], *, extent: tuple[float, float] = (10000.0, 10000.0)) -> dict[str, Any]:
    tile_size = max(1.0, float(values.get("tile_size", 1024.0)))
    columns = max(1, min(128, math.ceil(float(extent[0]) / tile_size)))
    rows = max(1, min(128, math.ceil(float(extent[1]) / tile_size)))
    areas = {str(row.get("name") or "Walkable"): dict(row) for row in values.get("areas") or ()}
    areas.setdefault("Walkable", {"name": "Walkable", "cost": 1.0, "color": "#45d6bb"})
    modifiers = [dict(row) for row in values.get("modifiers") or () if bool(dict(row).get("enabled", True))]
    tiles = []
    for z in range(rows):
        for x in range(columns):
            center = ((x + 0.5) / columns, (z + 0.5) / rows)
            area_name = "Walkable"
            for modifier in modifiers:
                minimum = _navigation_point(modifier.get("minimum"), extent)
                maximum = _navigation_point(modifier.get("maximum"), extent)
                if minimum[0] <= center[0] <= maximum[0] and minimum[1] <= center[1] <= maximum[1]:
                    area_name = str(modifier.get("area") or "Walkable")
            descriptor = areas.get(area_name, areas["Walkable"])
            cost = float(descriptor.get("cost", 1.0))
            tiles.append({"id": f"nav:{x}:{z}", "x": x, "z": z,
                          "bounds": [x * tile_size, z * tile_size,
                                     min((x + 1) * tile_size, extent[0]), min((z + 1) * tile_size, extent[1])],
                          "center": [center[0], center[1]], "area": area_name, "cost": cost,
                          "color": str(descriptor.get("color") or "#45d6bb"),
                          "state": "built" if cost >= 0.0 else "blocked"})
    for cell in values.get("blocked_cells", ()):
        if (not isinstance(cell, (tuple, list)) or len(cell) != 2
                or any(type(v) is not int or not 0 <= v < n for v, n in zip(cell, (columns, rows)))):
            raise ValueError("Blocked cell outside navigation grid")
        x, z = cell
        tiles[z * columns + x].update(cost=-1.0, state="blocked", area="Blocked", color="#b94a48")
    return {"schema": "tech_connector.navigation_preview.v1", "columns": columns, "rows": rows,
            "tiles": tiles, "agents": deepcopy(list(values.get("agents") or ())),
            "areas": list(areas.values()), "modifiers": deepcopy(modifiers),
            "off_mesh_links": deepcopy(list(values.get("off_mesh_links") or ()))}


def query_navigation_path(
    values: Mapping[str, Any], *, start: tuple[float, float], goal: tuple[float, float],
    agent_name: str = "", extent: tuple[float, float] = (10000.0, 10000.0),
) -> dict[str, Any]:
    """Run a deterministic cost-aware path query over the authored preview tiles."""
    preview = build_navigation_preview(values, extent=extent)
    columns, rows = int(preview["columns"]), int(preview["rows"])
    agents = [dict(row) for row in preview.get("agents") or ()]
    if agent_name:
        matches = [row for row in agents if row.get("name") == agent_name]
        if len(matches) != 1:
            raise ValueError("Expected one navigation profile named " + str(agent_name))
        chosen = matches[0]
    else:
        chosen = agents[0] if agents else {}
    start_cell = _navigation_cell(start, columns, rows); goal_cell = _navigation_cell(goal, columns, rows)
    tiles = {(int(row["x"]), int(row["z"])): row for row in preview["tiles"]}
    # A cell denotes the low-x, low-z corner of an explicitly sized agent.
    # Integral image keeps clearance checks constant-time even for large footprints.
    size = chosen.get("footprint_cells", (1, 1))
    if (not isinstance(size, (list, tuple)) or len(size) != 2
            or any(type(v) is not int or v < 1 for v in size)):
        raise ValueError("footprint_cells requires positive integer width and depth")
    width, depth = size
    if width > 1 or depth > 1:
        blocked = [[0] * (columns + 1) for _ in range(rows + 1)]
        for z in range(rows):
            total = 0
            for x in range(columns):
                total += tiles[x, z]["cost"] < 0
                blocked[z+1][x+1] = blocked[z][x+1] + total
        for (x,z), tile in tiles.items():
            right, bottom = x + width, z + depth
            if (right > columns or bottom > rows or
                    blocked[bottom][right] - blocked[z][right] - blocked[bottom][x] + blocked[z][x]):
                tile["cost"] = -1.0
    if tiles[start_cell]["cost"] < 0.0 or tiles[goal_cell]["cost"] < 0.0:
        return {"schema": "tech_connector.navigation_query.v1", "status": "blocked", "agent": chosen,
                "start": list(start), "goal": list(goal), "cells": [], "points": [], "cost": None,
                "visited": 0, "used_links": []}
    adjacency: dict[tuple[int, int], list[tuple[tuple[int, int], float, str]]] = {}
    for cell, tile in tiles.items():
        if float(tile["cost"]) < 0.0:
            continue
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            neighbor = (cell[0] + dx, cell[1] + dz)
            if neighbor in tiles and float(tiles[neighbor]["cost"]) >= 0.0:
                adjacency.setdefault(cell, []).append((neighbor, max(0.001, float(tiles[neighbor]["cost"])), ""))
    for index, raw in enumerate(preview.get("off_mesh_links") or ()):
        link = dict(raw)
        if not bool(link.get("enabled", True)):
            continue
        a = _navigation_cell(_navigation_point(link.get("start"), extent), columns, rows)
        b = _navigation_cell(_navigation_point(link.get("end"), extent), columns, rows)
        if a not in tiles or b not in tiles or float(tiles[a]["cost"]) < 0.0 or float(tiles[b]["cost"]) < 0.0:
            continue
        link_id = str(link.get("id") or f"link:{index}"); cost = max(0.001, float(link.get("cost", 1.0)))
        adjacency.setdefault(a, []).append((b, cost, link_id))
        if bool(link.get("bidirectional", True)):
            adjacency.setdefault(b, []).append((a, cost, link_id))
    import heapq
    frontier = [(0.0, start_cell)]; best = {start_cell: 0.0}
    previous: dict[tuple[int, int], tuple[tuple[int, int], str]] = {}; visited = 0
    while frontier:
        cost, cell = heapq.heappop(frontier)
        if cost != best.get(cell):
            continue
        visited += 1
        if cell == goal_cell:
            break
        for neighbor, edge_cost, link_id in adjacency.get(cell, ()):
            candidate = cost + edge_cost
            if candidate < best.get(neighbor, math.inf):
                best[neighbor] = candidate; previous[neighbor] = (cell, link_id)
                heapq.heappush(frontier, (candidate, neighbor))
    if goal_cell not in best:
        return {"schema": "tech_connector.navigation_query.v1", "status": "unreachable", "agent": chosen,
                "start": list(start), "goal": list(goal), "cells": [], "points": [], "cost": None,
                "visited": visited, "used_links": []}
    cells = [goal_cell]; used_links: list[str] = []
    while cells[-1] != start_cell:
        parent, link_id = previous[cells[-1]]
        if link_id: used_links.append(link_id)
        cells.append(parent)
    cells.reverse(); used_links.reverse()
    points = [[(x + width * 0.5) / columns, (z + depth * 0.5) / rows] for x, z in cells]
    return {"schema": "tech_connector.navigation_query.v1", "status": "success", "agent": chosen,
            "start": list(start), "goal": list(goal), "cells": [list(cell) for cell in cells],
            "points": points, "cost": round(best[goal_cell], 6), "visited": visited,
            "used_links": used_links}


def plan_navigation_rebuild(
    previous: Mapping[str, Any], current: Mapping[str, Any], *,
    extent: tuple[float, float] = (10000.0, 10000.0),
) -> dict[str, Any]:
    """Describe the minimum preview-tile rebuild needed after an authoring change."""
    before = build_navigation_preview(previous, extent=extent)
    after = build_navigation_preview(current, extent=extent)
    reasons: list[str] = []
    structural_keys = ("tile_size", "voxel_size", "agents", "terrain_asset_ids", "source_level_ids")
    full = any(previous.get(key) != current.get(key) for key in structural_keys)
    if full:
        reasons.append("grid, source, or agent settings changed")
    old_tiles = {row["id"]: (row["area"], row["cost"]) for row in before["tiles"]}
    new_tiles = {row["id"]: (row["area"], row["cost"]) for row in after["tiles"]}
    dirty = sorted(new_tiles) if full else sorted(key for key in set(old_tiles) | set(new_tiles) if old_tiles.get(key) != new_tiles.get(key))
    if previous.get("off_mesh_links") != current.get("off_mesh_links"):
        reasons.append("off-mesh links changed")
    if previous.get("areas") != current.get("areas") and not dirty:
        dirty = sorted(new_tiles); reasons.append("area costs changed")
    if previous.get("modifiers") != current.get("modifiers") and not reasons:
        reasons.append("area modifiers changed")
    changed = (bool(dirty) or previous.get("off_mesh_links") != current.get("off_mesh_links")
               or previous.get("modifiers") != current.get("modifiers"))
    return {"schema": "tech_connector.navigation_rebuild_plan.v1", "status": "dirty" if changed else "clean",
            "full_rebuild": full, "dirty_tiles": dirty, "dirty_tile_count": len(dirty),
            "reused_tile_count": max(0, len(new_tiles) - len(dirty)), "total_tile_count": len(new_tiles),
            "reasons": reasons}


def _navigation_point(value: Any, extent: tuple[float, float]) -> tuple[float, float]:
    point = list(value or (0.0, 0.0)); x = float(point[0]) if point else 0.0
    z = float(point[-1]) if len(point) > 1 else 0.0
    if abs(x) > 1.0 or abs(z) > 1.0:
        x /= max(1.0, float(extent[0])); z /= max(1.0, float(extent[1]))
    return max(0.0, min(1.0, x)), max(0.0, min(1.0, z))


def _navigation_cell(point: tuple[float, float], columns: int, rows: int) -> tuple[int, int]:
    return min(columns - 1, max(0, int(float(point[0]) * columns))), min(rows - 1, max(0, int(float(point[1]) * rows)))


def build_lighting_preview(values: Mapping[str, Any]) -> dict[str, Any]:
    resolution = max(1, int(values.get("lightmap_resolution", 64)))
    captures = list(values.get("reflection_captures") or ())
    stages = [
        {"name": "Geometry", "weight": 0.12}, {"name": "Direct Lighting", "weight": 0.18},
        {"name": "Indirect Lighting", "weight": 0.42}, {"name": "Reflections", "weight": 0.16},
        {"name": "Denoise & Package", "weight": 0.12},
    ]
    return {"schema": "tech_connector.lighting_build.v1", "mode": values.get("mode", "hybrid"),
            "quality": values.get("quality", "production"), "stages": stages,
            "estimated_texels": resolution * resolution * max(1, len(values.get("source_level_ids") or ()) or 1),
            "reflection_capture_count": len(captures), "status": "ready_to_build"}


def build_partition_preview(values: Mapping[str, Any], *, extent: tuple[float, float] = (100000.0, 100000.0)) -> dict[str, Any]:
    cell_size = max(1.0, float(values.get("cell_size", 12800.0)))
    columns = max(1, min(128, math.ceil(extent[0] / cell_size)))
    rows = max(1, min(128, math.ceil(extent[1] / cell_size)))
    sources = [dict(row) for row in values.get("streaming_sources") or ()]
    loading_range = max(0.0, float(values.get("loading_range", 0.0)))
    cells = []
    for z in range(rows):
        for x in range(columns):
            center = ((x + 0.5) * cell_size, (z + 0.5) * cell_size)
            active = any(math.hypot(center[0] - float(source.get("x", extent[0] * 0.5)),
                                    center[1] - float(source.get("z", extent[1] * 0.5))) <=
                         loading_range * float(source.get("range_multiplier", 1.0)) for source in sources)
            cells.append({"id": f"cell:{x}:{z}", "x": x, "z": z,
                          "bounds": [x * cell_size, z * cell_size, (x + 1) * cell_size, (z + 1) * cell_size],
                          "state": "loaded" if active else "unloaded"})
    return {"schema": "tech_connector.world_partition_preview.v1", "columns": columns, "rows": rows,
            "cells": cells, "loaded_cells": sum(row["state"] == "loaded" for row in cells),
            "budgets": deepcopy(dict(values.get("budgets") or {}))}


def build_hlod_preview(values: Mapping[str, Any], *, source_triangles: int = 100000) -> dict[str, Any]:
    ratio = max(0.001, min(1.0, float(values.get("reduction_ratio", 0.25))))
    proxy = max(12, int(source_triangles * ratio))
    return {"schema": "tech_connector.hlod_preview.v1", "method": values.get("method", "merged_mesh"),
            "source_triangles": int(source_triangles), "proxy_triangles": proxy,
            "triangle_reduction_percent": round((1.0 - proxy / max(1, source_triangles)) * 100.0, 2),
            "material_bake": bool(values.get("merge_materials", True)),
            "texture_size": int(values.get("material_texture_size", 1024)),
            "transition_distance": float(values.get("transition_distance", 50000.0))}


def _resolution_cap(platform: str, quality: str) -> int:
    platform_cap = {"mobile": 129, "web": 129, "switch": 129}.get(str(platform).casefold(), 513)
    quality_cap = {"low": 65, "medium": 129, "high": 257, "epic": 513}.get(str(quality).casefold(), 257)
    return min(platform_cap, quality_cap)


def _build_terrain(values: Mapping[str, Any], *, maximum_resolution: int) -> dict[str, Any]:
    resolution = list(values.get("resolution") or [129, 129])
    width, depth = int(resolution[0]), int(resolution[1])
    if min(width, depth, maximum_resolution) < 2:
        raise ValueError("Terrain requires at least two samples per axis.")
    authored = values.get("height_data") or ()
    if authored and len(authored) != width * depth:
        raise ValueError("Painted height count does not match terrain resolution.")

    noise = dict(values.get("noise") or {})
    erosion = dict(values.get("erosion") or {})
    mode = str(erosion.get("mode") or "none")
    if authored and values.get("height_data_erosion") == erosion:
        # A sculpt stroke edits the displayed, already-eroded surface.
        mode = "none"
    # Nonlinear erosion must precede downsampling. Keep a common bounded work
    # grid across quality levels, even when an import exceeds the editor limit.
    work_limit = max(513, maximum_resolution) if mode in {"thermal", "hydraulic"} else maximum_resolution
    work_width, work_depth = min(width, work_limit), min(depth, work_limit)
    spacing = float(values.get("cell_size", 100.0))
    field = generate_noise_heightfield(
        work_width, work_depth, source_resolution=(width, depth), cell_size=spacing, seed=int(values.get("seed", 0)),
        amplitude=float(values.get("height_scale", 2000.0)), frequency=float(noise.get("frequency", 0.018)),
        octaves=int(noise.get("octaves", 6)), lacunarity=float(noise.get("lacunarity", 2.0)),
        gain=float(noise.get("gain", 0.5)),
    )
    if authored:
        painted = HeightField(width, depth, spacing, tuple(map(float, authored))).resample(work_width, work_depth)
        field = HeightField(work_width, work_depth, painted.cell_size, painted.heights,
                            field.origin, field.attributes, painted.cell_size_z)
    if mode == "thermal":
        field = thermal_erode_heightfield(field, iterations=int(erosion.get("iterations", 8)),
                                          strength=float(erosion.get("strength", 0.35)))
    elif mode == "hydraulic":
        field = hydraulic_erode_heightfield(field, iterations=int(erosion.get("iterations", 16)))
    field = field.resample(min(width, maximum_resolution), min(depth, maximum_resolution))
    return {"schema": "tech_connector.terrain_heightfield.v1", "width": field.width, "depth": field.depth,
            "cell_size": field.cell_size, "cell_size_z": field.spacing_z,
            "origin": list(field.origin), "heights": list(field.heights),
            "attributes": {key: list(rows) for key, rows in field.attributes.items()},
            "source_resolution": [width, depth], "preview_limited": (field.width, field.depth) != (width, depth)}


def _editable_terrain(values: Mapping[str, Any]) -> dict[str, Any]:
    resolution = list(values.get("resolution") or [129, 129])
    if int(resolution[0]) > 513 or int(resolution[1]) > 513:
        raise ValueError("Interactive terrain editing is limited to 513x513 samples per component; split larger worlds into components.")
    return _build_terrain(values, maximum_resolution=513)


def _build_biome(values: Mapping[str, Any], terrain: Mapping[str, Any], service: WorldAssetService) -> dict[str, Any]:
    species: list[BiomeSpecies] = []
    for entry in values.get("species") or ():
        row = dict(entry); foliage_id = str(row.get("foliage_type_id") or "")
        record = service.database.asset(foliage_id)
        if record is None or record.asset_type != "tc.foliage_type":
            continue
        foliage = service.properties(foliage_id)
        species.append(BiomeSpecies(
            asset=str(foliage.get("mesh_asset_id") or foliage_id), weight=float(row.get("weight", 1.0)),
            minimum_elevation=float(foliage.get("elevation_range", [-100000.0, 100000.0])[0]),
            maximum_elevation=float(foliage.get("elevation_range", [-100000.0, 100000.0])[1]),
            minimum_slope=float(foliage.get("slope_range", [0.0, 90.0])[0]),
            maximum_slope=float(foliage.get("slope_range", [0.0, 90.0])[1]),
            minimum_moisture=float(foliage.get("moisture_range", [0.0, 1.0])[0]),
            maximum_moisture=float(foliage.get("moisture_range", [0.0, 1.0])[1]),
            minimum_temperature=float(foliage.get("temperature_range", [0.0, 1.0])[0]),
            maximum_temperature=float(foliage.get("temperature_range", [0.0, 1.0])[1]),
            minimum_spacing=float(foliage.get("minimum_spacing", 0.0)),
            scale_range=tuple(float(value) for value in foliage.get("scale_range", [1.0, 1.0])),
            generation_grid=float(values.get("partition_cell_size", 6400.0)),
        ))
    field = HeightField.from_dict(terrain)
    result = scatter_biome(field, BiomeDefinition("Biome", tuple(species),
                           int(values.get("samples_per_cell", 1)), float(values.get("density", 1.0)),
                           int(values.get("seed", 0))))
    return {"schema": "tech_connector.biome_instances.v1", "metadata": result.metadata,
            "instances": [asdict(row) for row in result.instances]}


def _asset_references(value: Any) -> set[str]:
    references: set[str] = set()
    if isinstance(value, Mapping):
        for key, nested in value.items():
            if str(key).endswith("_id") or str(key).endswith("_ids"):
                candidates = nested if isinstance(nested, (list, tuple, set)) else (nested,)
                references.update(str(candidate) for candidate in candidates if str(candidate))
            references.update(_asset_references(nested))
    elif isinstance(value, (list, tuple, set)):
        for nested in value:
            references.update(_asset_references(nested))
    return references


def _unique_issues(issues: Sequence[WorldAssetIssue]) -> list[WorldAssetIssue]:
    return list(dict.fromkeys(issues))


__all__ = [
    "WORLD_ASSET_SCHEMA", "WORLD_RUNTIME_SCHEMA", "WORLD_ASSET_TYPES", "WORLD_PRODUCT_TYPES", "WORLD_EXECUTABLE_TYPES", "WorldAssetIssue",
    "WorldAssetService", "biome_defaults", "compile_world_payload", "data_layer_defaults",
    "defaults_for_world_asset", "foliage_type_defaults", "hlod_layer_defaults",
    "lighting_scenario_defaults", "navigation_mesh_defaults", "terrain_defaults",
    "validate_world_asset", "world_partition_defaults", "apply_terrain_brush", "apply_foliage_brush",
    "build_terrain_preview", "build_navigation_preview", "query_navigation_path", "plan_navigation_rebuild",
    "build_lighting_preview", "build_partition_preview", "build_hlod_preview",
]
