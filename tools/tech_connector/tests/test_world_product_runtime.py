from __future__ import annotations

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def _api(tmp_path):
    return TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))


def test_level_template_spline_and_landscape_products_execute(tmp_path):
    api = _api(tmp_path)
    level = api.create_asset("tc.level", "Level")
    material = api.create_asset("tc.data", "GroundMaterial")
    instance = api.create_world_asset("tc.level_instance", "Instance", properties={"level_asset_id": level.asset_id, "packed": True})
    template = api.create_world_asset("tc.world_template", "Template", properties={"root_level_asset_id": level.asset_id, "default_asset_ids": [material.asset_id]})
    spline = api.create_world_asset("tc.spline_asset", "Road", properties={"interpolation": "linear", "points": [
        {"position": [0, 0, 0]}, {"position": [10, 0, 0]}, {"position": [10, 0, 10]},
    ]})
    layer = api.create_world_asset("tc.landscape_layer", "Height", properties={"layer_type": "height", "data": {"samples": [1, 2, 3]}})
    surface = api.create_world_asset("tc.landscape_material_layer", "Ground", properties={"material_asset_id": material.asset_id})

    assert api.execute_world_asset(instance.asset_id, context={"instance_id": "courtyard"})["instance"]["instance_id"] == "courtyard"
    assert api.execute_world_asset(template.asset_id, context={"world_name": "Arena"})["creation_plan"]["world_name"] == "Arena"
    assert api.execute_world_asset(spline.asset_id, context={"distance": 15.0})["position"] == [10.0, 0.0, 5.0]
    assert api.execute_world_asset(layer.asset_id, context={"sample_index": 2})["value"] == 3.0
    assert api.execute_world_asset(surface.asset_id)["surface"]["material_asset_id"] == material.asset_id


def test_water_sky_navigation_and_streaming_products_execute(tmp_path):
    api = _api(tmp_path)
    water = api.create_world_asset("tc.water_body", "Lake", properties={"shape": "lake", "depth": 10.0, "flow": {"surface_height": 2.0, "velocity": [1, 0, 0]}})
    sky = api.create_world_asset("tc.sky_atmosphere_profile", "Sky")
    nav_filter = api.create_world_asset("tc.navigation_query_filter", "NavFilter", properties={"area_costs": {"Walkable": 1.0, "Mud": 3.0}, "excluded_areas": ["Lava"]})
    links = api.create_world_asset("tc.navigation_link_set", "Links", properties={"agent_names": ["Human"], "links": [{"id": "jump", "start": [0, 0, 0], "end": [2, 0, 0]}]})
    streaming = api.create_world_asset("tc.streaming_source_profile", "PlayerStreaming", properties={"shape": "sphere", "loading_range": 1500.0, "priority": 200})

    assert api.execute_world_asset(water.asset_id, context={"point": [0, -3, 0]})["sample"]["submerged_depth"] == 5.0
    assert api.execute_world_asset(sky.asset_id, context={"time_of_day": 12.0})["environment"]["daylight"] == 1.0
    assert api.execute_world_asset(nav_filter.asset_id, context={"path": [{"area": "Walkable", "distance": 2}, {"area": "Mud", "distance": 3}]})["path_cost"] == 11.0
    assert len(api.execute_world_asset(links.asset_id, context={"agent_name": "Human"})["usable_links"]) == 1
    assert api.execute_world_asset(streaming.asset_id, context={"position": [4, 8, 0]})["source"]["position"] == [4.0, 8.0]


def test_spawn_registry_and_procedural_rules_are_deterministic(tmp_path):
    api = _api(tmp_path)
    rock = api.create_asset("tc.data", "Rock")
    tree = api.create_asset("tc.data", "Tree")
    spawns = api.create_world_asset("tc.spawn_set", "Nature", properties={"seed": 7, "entries": [
        {"key": "rock", "asset_id": rock.asset_id, "weight": 1.0},
        {"key": "tree", "asset_id": tree.asset_id, "weight": 2.0},
    ]})
    registry = api.create_world_asset("tc.world_data_registry", "Registry", properties={"entries": [
        {"key": "rock", "asset_id": rock.asset_id}, {"key": "tree", "asset_id": tree.asset_id},
    ]})
    rules = api.create_world_asset("tc.procedural_content_rule_set", "Rules", properties={
        "graph": {"nodes": [{"id": "scatter", "type": "scatter"}, {"id": "output", "type": "output"}], "connections": []},
        "parameters": [{"name": "density", "default": 0.5}], "outputs": [{"name": "instances", "type": "instances"}],
    })

    first = api.execute_world_asset(spawns.asset_id, context={"seed": 99, "count": 6})["spawns"]
    second = api.execute_world_asset(spawns.asset_id, context={"seed": 99, "count": 6})["spawns"]
    assert first == second
    assert api.execute_world_asset(registry.asset_id, context={"key": "tree"})["entry"]["asset_id"] == tree.asset_id
    rule_result = api.execute_world_asset(rules.asset_id, context={"parameters": {"density": 0.8}})
    assert rule_result["parameters"]["density"] == 0.8
    assert rule_result["node_count"] == 2


def test_world_runtime_is_prompt_and_api_accessible(tmp_path):
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog, native_editor_operation_from_text,
    )

    api = _api(tmp_path)
    assert "execute_world_asset" in api.capability_contract()["world_operations"]
    assert native_editor_operation_catalog()["native.execute_world_asset"].mutates_project is False
    assert native_editor_operation_from_text("Sample this water body at the current point") == "native.execute_world_asset"
