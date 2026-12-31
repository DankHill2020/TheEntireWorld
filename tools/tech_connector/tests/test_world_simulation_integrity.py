"""Offline regressions for the simulation and world audit probes."""
from copy import deepcopy
import json

import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.world_asset_service import (
    WorldAssetService, apply_terrain_brush, build_terrain_preview, terrain_defaults, validate_world_asset,
)
from tech_connector.game_engine.assets.world_build_service import WorldBuildService
from tech_connector.game_engine.authoring.procedural_spatial_service import HeightField
from tech_connector.game_engine.runtime.player_world_records import _world_streaming_records
from tech_connector.game_engine.runtime.tc_cloth_authoring_service import (
    apply_cloth_property_maps, configure_cloth_collision_layers, configure_cloth_quality, create_cloth_seams,
)
from tech_connector.game_engine.runtime.tc_simulation_service import (
    AttachmentConstraint, DihedralBendingConstraint, DistanceConstraint, SimulationParticle, SimulationWorld,
)
from tech_connector.game_engine.runtime.world_streaming_runtime_service import StreamingSource, WorldStreamingRuntime
from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument, save_federated_scene


@pytest.fixture
def services(tmp_path):
    db = AssetDatabase(tmp_path / "world.sqlite", tmp_path / "derived")
    return WorldAssetService(tmp_path, db), WorldBuildService(tmp_path, db)


def test_brush_edits_only_the_footprint_and_never_re_erodes_a_sculpted_surface():
    values = dict(terrain_defaults(), resolution=[17, 17], source="painted",
                  height_data=[100.0 if i == 144 else 0.0 for i in range(289)])
    before = build_terrain_preview(values)["heights"]
    assert 0.0 < before[144] < 100.0
    brush = dict(center=(0.0, 0.0), radius=0.01)
    for mode in ("raise", "paint", "smooth", "flatten"):
        assert apply_terrain_brush(values, mode=mode, strength=0.0, **brush) == values
    first = apply_terrain_brush(values, strength=0.5, **brush)
    second = apply_terrain_brush(first, strength=0.5, **brush)
    after = build_terrain_preview(second)["heights"]
    assert after[1:] == before[1:]
    assert after[0] > first["height_data"][0] > before[0]
    assert second["edit_revision"] == 2
    assert values["height_data"][144] == 100.0


def test_zero_brush_does_not_write_or_invalidate_an_asset(tmp_path, monkeypatch):
    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / "assets.sqlite"))
    terrain = api.create_world_asset("tc.terrain", "Plateau").asset_id
    original = api.world.properties(terrain)
    monkeypatch.setattr(api.world, "update", lambda *a, **kw: pytest.fail("No-op wrote an asset"))
    brush = dict(center=(0.0, 0.0), radius=0.1, strength=0.0)
    assert api.sculpt_terrain(terrain, **brush) == original
    assert api.paint_terrain_layer(terrain, "Base", **brush) == original


def test_painted_extent_survives_quality_caps_collision_and_scalar_cook(services):
    world, builds = services
    samples = [float(x + 2 * z) for z in range(33) for x in range(129)]
    terrain = world.create("tc.terrain", "Ramp", properties={
        "resolution": [129, 33], "cell_size": 2, "height_data": samples,
        "source": "painted", "noise": {"octaves": 1}, "erosion": {"mode": "none"},
        "collision": {"enabled": False},
    }).asset_id
    receipt = builds.build(terrain, quality="low")
    product = json.loads(receipt.artifact.path.read_bytes())
    scalar = json.loads(world.compile(terrain, quality="low").path.read_bytes())["generated"]
    field = HeightField.from_dict(scalar)
    assert (field.width, field.depth) == (65, 33)
    assert (field.cell_size, field.spacing_z) == (4.0, 2.0)
    assert field.sample_height(256.0, 64.0) == 192.0
    assert field.sample_height(81, 21) == 61.5
    assert product["bounds"] == [0, 0, 0, 256, 192, 64]
    portable = world.execute(terrain, context={"uv": [1, 1], "maximum_resolution": 65})
    assert portable["sample"]["world_position"] == [256, 192, 64]
    assert [vertex[1] for vertex in product["lods"][0]["vertices"]] == list(field.heights)
    assert all(mesh["vertices"][-1] == [256, 192, 64] for mesh in product["lods"])
    assert receipt.statistics["collision_triangles"] == 0
    assert not product["collision"]["indices"] and not product["collision"]["vertices"]
    values = dict(world.properties(terrain), height_data=[1.0])
    assert any(issue.code == "height_data" for issue in validate_world_asset("tc.terrain", values))
    with pytest.raises(ValueError, match="height count"):
        build_terrain_preview(values)


def test_navigation_uses_both_faces_blocked_tiles_and_agent_clearance(services):
    world, builds = services
    terrain = dict(resolution=[9, 9], cell_size=1.0, erosion={"mode": "none"},
                   height_data=[1000 if i == 40 else 0 for i in range(81)])
    spike = world.create("tc.terrain", "Peak", properties=terrain).asset_id
    decorative = world.create("tc.terrain", "Sky", properties=dict(
        terrain, navigation={"affects_navigation": False})).asset_id
    nav = world.create("tc.navigation_mesh", "Routes", properties={
        "terrain_asset_ids": [spike, decorative], "tile_size": 1, "blocked_cells": [[0, 0]],
        "agents": [dict(name=name, radius=radius, height=2, maximum_slope=10)
                   for name, radius in (("Small", 0.1), ("Large", 1.1))],
    }).asset_id
    tiles = json.loads(builds.build(nav).artifact.path.read_bytes())["tiles"]
    assert all(tile["terrain_asset_id"] == spike and (tile["x"], tile["z"]) != (0, 0) for tile in tiles)
    polygons = [poly for tile in tiles for poly in tile["polygons"]]
    assert not any(vertex[1] for poly in polygons for vertex in poly["vertices"])
    assert len([tile for tile in tiles if tile["agent"] == "Small"]) == 59
    assert 0 < len([tile for tile in tiles if tile["agent"] == "Large"]) < 59


def test_cooked_layers_use_actor_coordinates_and_independent_activation(services):
    world, builds = services
    level = world.operations.create_asset("tc.level", "Valley")
    mesh = world.operations.create_asset("tc.data", "Oak").asset_id
    actors = [{"name": "Player"},
              {"name": "Tree", "transform": {"position": [-0.25, 0, 20]}, "render": {"mesh": mesh}},
              {"name": "Snow", "transform": {"position": [-1, 0, 21]}}]
    save_federated_scene(world.database.asset(level.asset_id).source_path,
                         FederatedSceneDocument(metadata={"runtime_world": {"entities": actors}}))
    trees = world.create("tc.data_layer", "Trees", properties={
        "asset_ids": [mesh], "initial_state": "activated"}).asset_id
    snow = world.create("tc.data_layer", "Winter", properties={
        "actor_paths": ["/Snow"], "initial_state": "unloaded"}).asset_id
    partition = world.create("tc.world_partition", "Grid", properties={
        "source_level_id": level.asset_id, "data_layer_ids": [trees, snow],
        "cell_size": 10, "loading_range": 12, "budgets": {"maximum_loaded_cells": 2,
        "maximum_requests": 2, "memory_mb": 8, "io_mb_per_second": 64, "unload_hysteresis_frames": 0},
    }).asset_id
    data = json.loads(builds.build(partition).artifact.path.read_bytes())
    assert data["budgets"]["memory_mb"] == 8 and data["budgets"]["loading_range"] == 12
    assert data["sources"] == [{"entity": "Player", "priority": 100, "loading_range": 12.0}]
    assert not data["unresolved_actor_paths"]
    assert len(data["cells"]) == 2
    assert all(cell["bounds"] == [-10, 20, 0, 30] for cell in data["cells"])
    records = _world_streaming_records({"world_streaming": data}, {actor["name"] for actor in actors})
    assert len([row for row in records if row.startswith("STREAMCELLLAYER\t")]) == 2
    ids = {cell["entities"][0]: cell["id"] for cell in data["cells"]}
    runtime = WorldStreamingRuntime.from_manifest(data)
    sources = [StreamingSource("Player", (-1, 21), 1)]
    assert runtime.tick(sources).active == (ids["Tree"],)
    runtime.set_data_layer_state(snow, "loaded")
    result = runtime.tick(sources)
    assert result.active == (ids["Tree"],) and result.memory_mb == 8
    runtime.set_data_layer_state(snow, "activated")
    assert runtime.tick(sources).activated == (ids["Snow"],)
    runtime.set_data_layer_state(snow, "unloaded")
    assert runtime.tick(sources).unloaded == (ids["Snow"],)


def test_streaming_teleport_preserves_destination_and_normal_motion_predicts():
    runtime = WorldStreamingRuntime.from_manifest({
        "budgets": {"maximum_loaded_cells": 1, "preload_seconds": 1},
        "cells": [{"id": "here", "bounds": [20, 0, 21, 1]},
                  {"id": "ahead", "bounds": [30, 0, 31, 1]},
                  {"id": "overshoot", "bounds": [1020, 0, 1021, 1]}]})
    assert runtime.tick([StreamingSource("Player", (20, 0), 1, velocity=(1000, 0))]).resident == ("here",)
    assert runtime.tick([StreamingSource("Player", (20, 0), 1, velocity=(10, 0))]).resident == ("ahead",)


def test_cloth_paint_maps_and_quality_preserve_other_domains():
    particles = [SimulationParticle((float(i), 0.0, 0.0), phase="cloth" if i % 2 else "fluid")
                 for i in range(8)]
    foreign_bend = DihedralBendingConstraint(0, 2, 4, 6, 0.2)
    world = SimulationWorld(particles=particles, attachments=[AttachmentConstraint(2, (0, 0, 0), tag="cloth_pin_map")],
                            constraints=[DistanceConstraint(0, 2, 1.0, 0.25), DistanceConstraint(1, 3, 2.0, 0.1)],
                            bending_constraints=[foreign_bend], surface_faces=[(0, 2, 4, 6)])
    saved = deepcopy((particles[::2], world.constraints[0], world.attachments[0], foreign_bend))
    result = apply_cloth_property_maps(world, {"pin": [1, 0.5, 0, 0], "stretch_stiffness": [0.5] * 4})
    assert result["particle_count"] == 4 and result["constraint_count"] == 1
    assert result["pinned_vertices"] == 1 and result["soft_pins"] == 1
    assert [item.particle for item in world.attachments] == [2, 3]
    configure_cloth_collision_layers(world, [1, 2, 3, 4], priorities=[0.0] * 8, mode="same_layer")
    assert [particle.collision_group for particle in particles[1::2]] == [2, 4, 8, 16]
    configure_cloth_quality(world, "hero", collision_thickness_scale=2.0)
    base = particles[1].effect_attributes["cloth_base_radius"]
    apply_cloth_property_maps(world, {"pin": [1.0, 0.0] * 4, "collision_thickness": [0.25] * 4})
    assert particles[1].radius == pytest.approx(base * 0.5)
    assert not particles[1].pinned and len(world.attachments) == 1
    assert world.bending_constraints == [foreign_bend]
    assert (particles[::2], world.constraints[0], world.attachments[0], foreign_bend) == saved
    with pytest.raises(IndexError):
        create_cloth_seams(world, [(1, 3), (1, 2)])
    assert len(world.constraints) == 2
    snapshot = deepcopy(world.particles)
    with pytest.raises(ValueError, match="finite"):
        apply_cloth_property_maps(world, {"pin": [1, 1, float("nan"), 1]})
    assert snapshot == world.particles
