from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def test_legacy_world_products_execute_portable_runtime_contracts(tmp_path):
    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))
    level = api.create_asset("tc.level", "Level")
    mesh = api.create_asset("tc.data", "Mesh")
    terrain = api.create_world_asset("tc.terrain", "Terrain", properties={"resolution": [17, 17], "cell_size": 100, "height_scale": 20, "seed": 7, "erosion": {"mode": "none"}})
    foliage = api.create_world_asset("tc.foliage_type", "Foliage", properties={"mesh_asset_id": mesh.asset_id, "scale_range": [0.8, 1.2], "slope_range": [0, 45]})
    biome = api.create_world_asset("tc.biome", "Biome", properties={"terrain_asset_id": terrain.asset_id, "density": 0.3, "species": [{"foliage_type_id": foliage.asset_id, "weight": 1.0}]})
    layer = api.create_world_asset("tc.data_layer", "Layer", properties={"asset_ids": [mesh.asset_id]})
    navigation = api.create_world_asset("tc.navigation_mesh", "Navigation", properties={"terrain_asset_ids": [terrain.asset_id], "tile_size": 800, "agents": [{"name": "Human", "radius": 34, "height": 180, "maximum_slope": 45}]})
    lighting = api.create_world_asset("tc.lighting_scenario", "Lighting", properties={"mode": "hybrid", "environment": {"intensity": 1.2, "rotation": 20}})
    hlod = api.create_world_asset("tc.hlod_layer", "HLOD", properties={"source_data_layer_ids": [layer.asset_id], "method": "merged_mesh", "transition_distance": 1000, "reduction_ratio": 0.25})
    partition = api.create_world_asset("tc.world_partition", "Partition", properties={"source_level_id": level.asset_id, "data_layer_ids": [layer.asset_id], "hlod_layer_ids": [hlod.asset_id], "cell_size": 1000, "loading_range": 1500, "budgets": {"maximum_loaded_cells": 2, "memory_mb": 16, "io_mb_per_second": 64, "maximum_requests": 1}})

    terrain_result = api.execute_world_asset(terrain.asset_id, context={"uv": [0.5, 0.5]})
    assert terrain_result["status"] == "succeeded" and terrain_result["resolution"] == [17, 17]
    assert api.execute_world_asset(foliage.asset_id, context={"slope": 20, "seed": 3})["accepted"] is True
    assert api.execute_world_asset(biome.asset_id, context={"maximum_instances": 4})["status"] == "succeeded"
    assert api.execute_world_asset(layer.asset_id, context={"requested_state": "activated"})["state"] == "activated"
    assert api.execute_world_asset(navigation.asset_id, context={"start": [0.1, 0.1], "goal": [0.8, 0.8], "extent": [3200, 3200]})["query"]["status"] == "success"
    assert api.execute_world_asset(lighting.asset_id, context={"rotation_offset": 15})["environment"]["rotation"] == 35
    assert api.execute_world_asset(hlod.asset_id, context={"distance": 1200})["representation"] == "hlod"
    partition_result = api.execute_world_asset(partition.asset_id, context={"sources": [{"position": [500, 0, 500]}]})
    assert partition_result["status"] == "succeeded"
    assert len(partition_result["resident_cells"]) == 2 and partition_result["budget_limited"] is True
