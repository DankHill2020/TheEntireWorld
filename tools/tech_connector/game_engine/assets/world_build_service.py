"""Deterministic reference builders for terrain, navigation, lighting, and HLOD data."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
import zipfile
from pathlib import Path
from typing import Any, Iterable, Mapping

from tech_connector.game_engine.authoring.procedural_spatial_service import HeightField

from .asset_database_service import AssetDatabase, DerivedArtifact
from .world_asset_service import WorldAssetService, _navigation_point, _resolution_cap, build_terrain_preview, compile_world_payload


WORLD_BUILD_SCHEMA = "tech_connector.world_build.v1"


@dataclass(frozen=True)
class WorldBuildReceipt:
    asset_id: str
    build_kind: str
    artifact: DerivedArtifact
    statistics: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"asset_id": self.asset_id, "build_kind": self.build_kind,
                "artifact": asdict(self.artifact), "statistics": dict(self.statistics)}


class WorldBuildService:
    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.world = WorldAssetService(self.project_root, database)

    def build(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> WorldBuildReceipt:
        record = self.database.asset(asset_id)
        if record is None:
            raise KeyError(f"Unknown asset: {asset_id}")
        if record.asset_type == "tc.terrain":
            payload, statistics = self._terrain_mesh(asset_id, platform=platform, quality=quality)
            kind, extension = "terrain_geometry", ".tcterrain"
        elif record.asset_type == "tc.navigation_mesh":
            payload, statistics = self._navigation_mesh(asset_id, platform=platform, quality=quality)
            kind, extension = "navigation_tiles", ".tcnav"
        elif record.asset_type == "tc.lighting_scenario":
            payload, statistics = self._lighting(asset_id, platform=platform, quality=quality)
            kind, extension = "lighting_bake", ".tclight"
        elif record.asset_type == "tc.hlod_layer":
            payload, statistics = self._hlod(asset_id, platform=platform, quality=quality)
            kind, extension = "hlod_clusters", ".tchlod"
        elif record.asset_type == "tc.world_partition":
            payload, statistics = self._partition(asset_id, platform=platform, quality=quality)
            kind, extension = "streaming_cells", ".tcpartition"
        else:
            raise ValueError(f"{record.asset_type} does not have a generated world backend.")
        artifact = self.database.store_derived(
            asset_id, f"{kind}:{platform}:{quality}",
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"),
            metadata={"platform": platform, "quality": quality, **statistics}, extension=extension,
        )
        return WorldBuildReceipt(asset_id, kind, artifact, statistics)

    def build_many(self, asset_ids: Iterable[str], *, platform: str = "desktop", quality: str = "high") -> tuple[WorldBuildReceipt, ...]:
        return tuple(self.build(asset_id, platform=platform, quality=quality) for asset_id in dict.fromkeys(asset_ids))

    def _terrain_mesh(self, asset_id: str, *, platform: str, quality: str):
        values = self.world.properties(asset_id)
        cap = _resolution_cap(platform, quality)
        source = build_terrain_preview(values, maximum_resolution=cap)
        field = _heightfield(source)
        lod_count = max(1, int(dict(values.get("lod") or {}).get("levels", 1)))
        lods: list[dict[str, Any]] = []
        for level in range(lod_count):
            stride = 2 ** level
            x_indices = _sample_indices(field.width, stride); z_indices = _sample_indices(field.depth, stride)
            vertices = [[x * field.cell_size, field.heights[z * field.width + x], z * field.spacing_z]
                        for z in z_indices for x in x_indices]
            columns = len(x_indices); indices: list[int] = []
            for z in range(len(z_indices) - 1):
                for x in range(columns - 1):
                    a = z * columns + x; b = a + 1; c = a + columns; d = c + 1
                    indices.extend((a, c, b, b, c, d))
            lods.append({"level": level, "stride": stride, "vertices": vertices, "indices": indices,
                         "triangle_count": len(indices) // 3})
            if len(x_indices) <= 2 and len(z_indices) <= 2:
                break
        collision = dict(values.get("collision") or {})
        collision_lod = max(0, min(len(lods) - 1, int(collision.get("lod", 1))))
        enabled = bool(collision.get("enabled", True))
        mesh = lods[collision_lod] if enabled else {"vertices": [], "indices": [], "triangle_count": 0}
        payload = {"schema": WORLD_BUILD_SCHEMA, "kind": "terrain_geometry", "asset_id": asset_id,
                   "platform": platform, "quality": quality, "bounds": _terrain_bounds(field),
                   "lods": lods, "collision": {"enabled": enabled, "lod": collision_lod,
                                                "vertices": mesh["vertices"], "indices": mesh["indices"]}}
        stats = {"lod_count": len(lods), "lod0_vertices": len(lods[0]["vertices"]),
                 "lod0_triangles": lods[0]["triangle_count"], "collision_triangles": mesh["triangle_count"]}
        return payload, stats

    def _navigation_mesh(self, asset_id: str, *, platform: str, quality: str):
        values = self.world.properties(asset_id)
        terrain_ids = _terrain_ids(values, self.database)
        agents = [dict(row) for row in values.get("agents") or ()]
        areas = {str(row.get("name") or "Walkable"): dict(row) for row in values.get("areas") or ()}
        areas.setdefault("Walkable", {"name": "Walkable", "cost": 1.0})
        modifiers = [dict(row) for row in values.get("modifiers") or () if bool(dict(row).get("enabled", True))]
        tiles: list[dict[str, Any]] = []; polygon_count = 0
        tile_size = max(1.0, float(values.get("tile_size", 1024.0)))
        blocked = {tuple(cell) for cell in values.get("blocked_cells") or ()}
        if any(len(cell) != 2 or any(type(v) is not int or v < 0 for v in cell) for cell in blocked):
            raise ValueError("Blocked cells require non-negative integer tile coordinates.")
        for terrain_id in terrain_ids:
            properties = self.world.properties(terrain_id)
            if not dict(properties.get("navigation") or {}).get("affects_navigation", True):
                continue
            terrain = _heightfield(build_terrain_preview(properties, maximum_resolution=_resolution_cap(platform, quality)))
            columns, rows = terrain.width - 1, terrain.depth - 1
            dx, dz = terrain.cell_size, terrain.spacing_z
            extent = (columns * dx, rows * dz)
            regions = [(_navigation_point(region.get("minimum"), extent),
                        _navigation_point(region.get("maximum"), extent), str(region.get("area") or "Walkable"))
                       for region in modifiers]
            # Compute each face slope once. A central derivative at a vertex can
            # cancel opposite cliffs and incorrectly label both faces as flat.
            slopes = [math.inf] * (columns * rows)
            names = ["Walkable"] * (columns * rows)
            for z in range(rows):
                for x in range(columns):
                    if (int(x * dx // tile_size), int(z * dz // tile_size)) in blocked:
                        continue
                    u, v = (x + 0.5) / columns, (z + 0.5) / rows
                    index = z * columns + x
                    for low, high, name in regions:
                        if low[0] <= u <= high[0] and low[1] <= v <= high[1]:
                            names[index] = name
                    if float(areas.get(names[index], areas["Walkable"]).get("cost", 1.0)) < 0.0:
                        continue
                    a = z * terrain.width + x
                    h0, h1 = terrain.heights[a], terrain.heights[a + 1]
                    h3, h2 = terrain.heights[a + terrain.width], terrain.heights[a + terrain.width + 1]
                    steepest = max(math.hypot((h1 - h0) / dx, (h3 - h0) / dz),
                                   math.hypot((h2 - h3) / dx, (h2 - h1) / dz))
                    slopes[index] = math.degrees(math.atan(steepest))
            for agent in agents:
                maximum_slope = float(agent.get("maximum_slope", 45.0))
                agent_name = str(agent.get("name") or "Agent")
                by_tile: dict[tuple[int, int], list[dict[str, Any]]] = {}
                for x, z in _walkable_cells(slopes, columns, rows, dx, dz, maximum_slope, agent):
                    world_x, world_z = x * dx, z * dz
                    index = z * columns + x
                    area_name = names[index]
                    area_cost = float(areas.get(area_name, areas["Walkable"]).get("cost", 1.0))
                    polygon = {"vertices": [[vx * dx, terrain.heights[vz * terrain.width + vx], vz * dz]
                                             for vx, vz in ((x, z), (x+1, z), (x+1, z+1), (x, z+1))],
                               "area": area_name, "cost": area_cost, "slope": slopes[index]}
                    by_tile.setdefault((int(world_x // tile_size), int(world_z // tile_size)), []).append(polygon)
                    polygon_count += 1
                for (tile_x, tile_z), polygons in sorted(by_tile.items()):
                    tiles.append({"id": f"{terrain_id}:{agent_name}:{tile_x}:{tile_z}", "terrain_asset_id": terrain_id,
                                  "agent": agent_name, "x": tile_x, "z": tile_z, "polygons": polygons})
        payload = {"schema": WORLD_BUILD_SCHEMA, "kind": "navigation_tiles", "asset_id": asset_id,
                   "platform": platform, "quality": quality, "tile_size": tile_size, "tiles": tiles,
                   "areas": list(values.get("areas") or ()), "modifiers": modifiers,
                   "off_mesh_links": list(values.get("off_mesh_links") or ())}
        return payload, {"tile_count": len(tiles), "polygon_count": polygon_count,
                         "agent_count": len(agents), "terrain_count": len(terrain_ids)}

    def _lighting(self, asset_id: str, *, platform: str, quality: str):
        values = self.world.properties(asset_id); terrain_ids = _terrain_ids(values, self.database)
        environment = dict(values.get("environment") or {}); intensity = max(0.0, float(environment.get("intensity", 1.0)))
        rotation = math.radians(float(environment.get("rotation", 0.0)))
        direction = (math.cos(rotation) * 0.45, 0.82, math.sin(rotation) * 0.45)
        lightmaps: list[dict[str, Any]] = []; sample_count = 0
        for terrain_id in terrain_ids:
            field = _heightfield(build_terrain_preview(self.world.properties(terrain_id), maximum_resolution=min(257, _resolution_cap(platform, quality))))
            irradiance: list[float] = []
            for z in range(field.depth):
                for x in range(field.width):
                    left = field.heights[z * field.width + max(0, x - 1)]; right = field.heights[z * field.width + min(field.width - 1, x + 1)]
                    down = field.heights[max(0, z - 1) * field.width + x]; up = field.heights[min(field.depth - 1, z + 1) * field.width + x]
                    normal = _normalize(((left - right) / field.cell_size, 2.0, (down - up) / field.spacing_z))
                    direct = max(0.0, sum(a * b for a, b in zip(normal, direction)))
                    ambient = 0.18 + 0.32 * max(0.0, normal[1])
                    irradiance.append(round((ambient + direct * 0.82) * intensity, 6)); sample_count += 1
            lightmaps.append({"terrain_asset_id": terrain_id, "width": field.width, "height": field.depth,
                              "format": "r16f", "irradiance": irradiance})
        payload = {"schema": WORLD_BUILD_SCHEMA, "kind": "lighting_bake", "asset_id": asset_id,
                   "platform": platform, "quality": quality, "mode": values.get("mode", "hybrid"),
                   "lightmaps": lightmaps, "reflection_captures": list(values.get("reflection_captures") or ()),
                   "environment": environment, "denoised": bool(values.get("denoise", True))}
        return payload, {"lightmap_count": len(lightmaps), "sample_count": sample_count,
                         "reflection_capture_count": len(payload["reflection_captures"])}

    def _hlod(self, asset_id: str, *, platform: str, quality: str):
        values = self.world.properties(asset_id); ratio = max(0.001, min(1.0, float(values.get("reduction_ratio", 0.25))))
        members: list[dict[str, Any]] = []
        for layer_id in values.get("source_data_layer_ids") or ():
            record = self.database.asset(str(layer_id))
            if record is None or record.asset_type != "tc.data_layer": continue
            layer = self.world.properties(record.asset_id)
            for member_id in layer.get("asset_ids") or ():
                member = self.database.asset(str(member_id))
                if member is not None:
                    triangles = max(48, int(member.metadata.get("triangle_count", max(48, member.size // 36))))
                    members.append({"asset_id": member.asset_id, "source_triangles": triangles})
        source_triangles = sum(row["source_triangles"] for row in members)
        proxy_triangles = max(12 if members else 0, int(source_triangles * ratio))
        cluster = {"id": f"hlod:{asset_id}:0", "members": members, "source_triangles": source_triangles,
                   "proxy_triangles": proxy_triangles, "method": values.get("method", "merged_mesh"),
                   "material_atlas": {"enabled": bool(values.get("merge_materials", True)),
                                      "size": int(values.get("material_texture_size", 1024))}}
        payload = {"schema": WORLD_BUILD_SCHEMA, "kind": "hlod_clusters", "asset_id": asset_id,
                   "platform": platform, "quality": quality, "clusters": [cluster] if members else [],
                   "transition_distance": float(values.get("transition_distance", 50000.0))}
        return payload, {"cluster_count": int(bool(members)), "member_count": len(members),
                         "source_triangles": source_triangles, "proxy_triangles": proxy_triangles}

    def _partition(self, asset_id: str, *, platform: str, quality: str):
        values = self.world.properties(asset_id)
        cell_size = float(values.get("cell_size", 12800.0))
        if not math.isfinite(cell_size) or cell_size <= 0.0:
            raise ValueError("Partition cell size must be finite and positive.")
        loading_range = float(values.get("loading_range", 76800.0))
        layers = []
        by_asset: dict[str, set[str]] = {}
        by_actor: dict[str, set[str]] = {}
        for layer_id in dict.fromkeys(values.get("data_layer_ids") or ()):
            record = self.database.asset(str(layer_id))
            if record is None or record.asset_type != "tc.data_layer":
                raise ValueError(f"Missing partition data layer: {layer_id}")
            layer = self.world.properties(record.asset_id)
            if layer.get("kind") == "editor":
                continue
            layers.append({"id": record.asset_id, "state": str(layer.get("initial_state") or "loaded")})
            for member_id in layer.get("asset_ids") or ():
                by_asset.setdefault(str(member_id), set()).add(record.asset_id)
            for path in layer.get("actor_paths") or ():
                by_actor.setdefault(str(path).lstrip("/"), set()).add(record.asset_id)
        cells: dict[tuple[int, int, tuple[str, ...]], list[dict[str, Any]]] = {}
        level_id = str(values.get("source_level_id") or "")
        actors = _level_actors(self.database, level_id) if level_id else []
        placed: set[str] = set()
        actor_names: set[str] = set()
        matched_paths: set[str] = set()
        for actor in actors:
            name = str(actor.get("name") or actor.get("id") or "Entity")
            actor_names.add(name)
            paths = {str(actor[key]).lstrip("/") for key in ("name", "path", "entity_id", "id") if actor.get(key)}
            matches = paths.intersection(by_actor)
            matched_paths.update(matches)
            render = dict(actor.get("render") or {})
            assets = {str(key) for key in (actor.get("asset_id"), render.get("mesh_asset_id"), render.get("mesh"))
                      if key and str(key) in by_asset}
            placed.update(assets)
            membership = set().union(*(by_actor[path] for path in matches), *(by_asset[key] for key in assets))
            if not membership:
                continue
            position = dict(actor.get("transform") or {}).get("position") or (0.0, 0.0, 0.0)
            x, z = math.floor(float(position[0]) / cell_size), math.floor(float(position[2]) / cell_size)
            key = tuple(sorted(membership))
            cells.setdefault((x, z, key), []).append({"entity": name, "cell": [x, z],
                "asset_id": min(assets) if assets else str(actor.get("entity_id") or name),
                "data_layers": list(key), "placement": "actor"})
        # Legacy layers may contain asset references without any placed actor.
        # Keep these explicitly marked estimates separate from player entities.
        for member_id in sorted(set(by_asset) - placed):
            digest = int.from_bytes(hashlib.sha256(member_id.encode("utf-8")).digest()[:8], "little")
            x, z = digest % 17, (digest // 17) % 17
            for layer_id in sorted(by_asset[member_id]):
                cells.setdefault((x, z, (layer_id,)), []).append({"asset_id": member_id, "cell": [x, z],
                    "data_layer_id": layer_id, "placement": "unpositioned"})
        rows = [{"id": f"cell:{x}:{z}:" + "+".join(key), "x": x, "z": z, "members": items,
                 "entities": [item["entity"] for item in items if "entity" in item],
                 "data_layers": list(key), "memory_mb": 4.0 * len(items),
                 "bounds": [x * cell_size, z * cell_size, (x + 1) * cell_size, (z + 1) * cell_size]}
                for (x, z, key), items in sorted(cells.items())]
        budgets = compile_world_payload("tc.world_partition", values, platform=platform, quality=quality)["runtime"]["budgets"]
        budgets["loading_range"] = loading_range
        sources = []
        for source in values.get("streaming_sources") or ():
            name = str(source.get("entity") or source.get("name") or "")
            if name in actor_names:
                sources.append({"entity": name, "priority": int(source.get("priority", 0)),
                                "loading_range": loading_range * float(source.get("range_multiplier", 1.0))})
        payload = {"schema": WORLD_BUILD_SCHEMA, "kind": "streaming_cells", "asset_id": asset_id,
                   "platform": platform, "quality": quality, "cell_size": cell_size,
                   "loading_range": loading_range, "cells": rows, "data_layers": layers,
                   "streaming_sources": list(values.get("streaming_sources") or ()), "sources": sources,
                   "unresolved_actor_paths": sorted(set(by_actor) - matched_paths), "budgets": budgets}
        return payload, {"cell_count": len(rows), "member_count": sum(map(len, cells.values())),
                         "unpositioned_assets": len(set(by_asset) - placed)}


def _level_actors(database: AssetDatabase, level_id: str) -> list[dict]:
    """Read only the bounded manifest. Embedded geometry is unnecessary for spatial indexing."""
    from ..runtime.runtime_participation_service import runtime_entity_copy
    from ..scene.federated_scene_service import FederatedSceneDocument

    record = database.asset(level_id)
    if record is None or record.asset_type != "tc.level":
        raise ValueError(f"Missing partition level: {level_id}")
    with zipfile.ZipFile(record.source_path) as archive:
        manifests = [item for item in archive.infolist() if item.filename == "manifest.json"]
        if len(manifests) != 1 or manifests[0].file_size > 32 * 1024 * 1024:
            raise ValueError("A partition requires a single bounded level manifest.")
        document = FederatedSceneDocument.from_dict(json.loads(archive.read(manifests[0])))
    world = document.metadata.get("runtime_world") or {}
    return [actor for item in world.get("entities") or () if (actor := runtime_entity_copy(item)) is not None]


def _heightfield(payload: Mapping[str, Any]) -> HeightField:
    return HeightField.from_dict(payload)


def _terrain_ids(values: Mapping[str, Any], database: AssetDatabase) -> tuple[str, ...]:
    explicit = [str(value) for value in values.get("terrain_asset_ids") or ()]
    return tuple(value for value in explicit if (database.asset(value) and database.asset(value).asset_type == "tc.terrain"))


def _walkable_cells(slopes, columns, rows, dx, dz, maximum_slope, agent):
    """Conservative planar clearance at quad centers, using summed blocker counts."""
    radius = max(0.0, float(agent.get("radius", 0.0)))
    rx, rz = math.ceil(radius / dx - 0.5), math.ceil(radius / dz - 0.5)
    if not rx and not rz:
        for i, slope in enumerate(slopes):
            if slope <= maximum_slope:
                yield i % columns, i // columns
        return
    if 2 * rx >= columns or 2 * rz >= rows:
        return
    blocked = [[0] * (columns + 1) for _ in range(rows + 1)]
    for z in range(rows):
        total = 0
        for x in range(columns):
            total += slopes[z * columns + x] > maximum_slope
            blocked[z + 1][x + 1] = blocked[z][x + 1] + total
    for z in range(rz, rows - rz):
        top, bottom = blocked[z - rz], blocked[z + rz + 1]
        for x in range(rx, columns - rx):
            left, right = x - rx, x + rx + 1
            if bottom[right] - top[right] == bottom[left] - top[left]:
                yield x, z


def _sample_indices(length: int, stride: int) -> list[int]:
    values = list(range(0, length, max(1, stride)))
    if values[-1] != length - 1: values.append(length - 1)
    return values


def _terrain_bounds(field: HeightField) -> list[float]:
    return [0.0, min(field.heights), 0.0, (field.width - 1) * field.cell_size,
            max(field.heights), (field.depth - 1) * field.spacing_z]


def _normalize(vector: tuple[float, float, float]) -> tuple[float, float, float]:
    length = math.sqrt(sum(value * value for value in vector))
    return tuple(value / max(1e-9, length) for value in vector)


__all__ = ["WORLD_BUILD_SCHEMA", "WorldBuildReceipt", "WorldBuildService"]
