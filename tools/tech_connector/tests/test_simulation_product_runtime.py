from __future__ import annotations

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def _api(tmp_path):
    return TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))


def test_particle_modules_parameters_and_caches_execute(tmp_path):
    api = _api(tmp_path); source = api.create_asset("tc.data", "Source")
    module = api.create_simulation_asset("tc.fx_module", "Scale", properties={"graph": {"nodes": [{"id": "x", "type": "input", "name": "x"}, {"id": "double", "type": "multiply", "a": "$x", "b": 2}, {"id": "out", "type": "output", "value": "$double"}], "connections": []}})
    assert api.execute_simulation_asset(module.asset_id, context={"parameters": {"x": 3}})["outputs"]["result"] == 6
    parameters = api.create_simulation_asset("tc.fx_parameter_collection", "Globals", properties={"parameters": [{"name": "wind", "default": 1.0}]})
    assert api.execute_simulation_asset(parameters.asset_id, context={"overrides": {"wind": 4.0}})["parameters"]["wind"] == 4
    emitter = api.create_simulation_asset("tc.emitter", "Sparks", properties={"modules": [{"module_asset_id": module.asset_id}], "renderers": [{"type": "sprite"}], "capacity": 10})
    assert api.execute_simulation_asset(emitter.asset_id, context={"delta_time": 0.5, "spawn_rate": 8})["spawned"] == 4
    system = api.create_simulation_asset("tc.particle_system", "Impact", properties={"emitter_asset_ids": [emitter.asset_id]})
    assert api.execute_simulation_asset(system.asset_id)["emitter_count"] == 1
    generic = api.create_simulation_asset("tc.simulation_cache", "Cache", properties={"frame_range": [0, 30], "sample_rate": 30, "channels": ["position"]})
    cloth = api.create_simulation_asset("tc.cloth_cache", "Cloth", properties={"cloth_asset_id": source.asset_id, "frame_range": [0, 30]})
    groom = api.create_simulation_asset("tc.groom_cache", "Groom", properties={"groom_asset_id": source.asset_id, "frame_range": [0, 30]})
    for asset in (generic, cloth, groom): assert api.execute_simulation_asset(asset.asset_id, context={"time": 0.5})["frame"] == 15


def test_physics_fluids_destruction_crowds_and_fields_execute(tmp_path):
    api = _api(tmp_path); source = api.create_asset("tc.data", "Source")
    rigid = api.create_simulation_asset("tc.rigid_body_simulation", "Rigid", properties={"body_asset_ids": [source.asset_id], "solver": {"gravity": [0, -10, 0]}})
    assert api.execute_simulation_asset(rigid.asset_id, context={"delta_time": 0.1})["bodies"][0]["position"][1] == -0.1
    soft = api.create_simulation_asset("tc.soft_body_simulation", "Soft", properties={"mesh_asset_id": source.asset_id})
    assert api.execute_simulation_asset(soft.asset_id, context={"positions": [[0, 1, 0]]})["positions"][0][1] < 1
    rope = api.create_simulation_asset("tc.rope_cable", "Rope", properties={"points": [[0, 0, 0], [1, 0, 0], [2, 0, 0]]})
    assert api.execute_simulation_asset(rope.asset_id, context={"sag": 1})["points"][1][1] == -1
    fluid = api.create_simulation_asset("tc.fluid_simulation", "Water", properties={"domain": {"resolution": [16, 16, 16]}, "sources": [{"rate": 6}]})
    assert api.execute_simulation_asset(fluid.asset_id, context={"delta_time": 0.5})["mass"] == 3
    pyro = api.create_simulation_asset("tc.pyro_simulation", "Fire", properties={"domain": {"resolution": [16, 16, 16]}, "sources": [{"density": 2, "temperature": 900}]})
    assert api.execute_simulation_asset(pyro.asset_id, context={"delta_time": 0.5})["density"] == 1
    ocean = api.create_simulation_asset("tc.ocean_simulation", "Ocean", properties={"spectrum": {"amplitude": 2, "wavelength": 10}})
    assert abs(api.execute_simulation_asset(ocean.asset_id, context={"point": [2.5, 0, 0]})["height"] - 2) < 1e-6
    fracture = api.create_simulation_asset("tc.destruction_fracture", "Break", properties={"source_mesh_asset_id": source.asset_id, "pieces": [{"id": "a", "damage_threshold": 5}, {"id": "b", "damage_threshold": 10}]})
    assert api.execute_simulation_asset(fracture.asset_id, context={"damage": 7})["broken_piece_ids"] == ["a"]
    crowd = api.create_simulation_asset("tc.crowd_simulation", "Crowd", properties={"agent_asset_ids": [source.asset_id]})
    assert api.execute_simulation_asset(crowd.asset_id, context={"agents": [{"position": [0, 0, 0], "goal": [2, 0, 0]}], "speed": 3})["agents"][0]["velocity"] == [3, 0, 0]
    force = api.create_simulation_asset("tc.force_field", "Wind", properties={"field_type": "directional", "parameters": {"strength": 2, "direction": [1, 0, 0]}})
    assert api.execute_simulation_asset(force.asset_id)["force"] == [2, 0, 0]
    vector = api.create_simulation_asset("tc.vector_field", "Vector", properties={"dimensions": [1, 1, 1], "vectors": [[0, 2, 0]]})
    assert api.execute_simulation_asset(vector.asset_id)["vector"] == [0, 2, 0]


def test_baked_fx_procedural_graph_and_prompt_surface_execute(tmp_path):
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog, native_editor_operation_from_text
    api = _api(tmp_path); source = api.create_asset("tc.data", "Source")
    flipbook = api.create_simulation_asset("tc.flipbook", "Smoke", properties={"texture_asset_id": source.asset_id, "frame_grid": [4, 2], "frame_rate": 4})
    assert api.execute_simulation_asset(flipbook.asset_id, context={"time": 0.75})["frame"] == 3
    vat = api.create_simulation_asset("tc.vertex_animation_texture", "VAT", properties={"mesh_asset_id": source.asset_id, "position_texture_asset_id": source.asset_id, "frame_range": [0, 30], "sample_rate": 30})
    assert api.execute_simulation_asset(vat.asset_id, context={"time": 0.5})["texture_row"] == 15
    graph = api.create_simulation_asset("tc.procedural_simulation_graph", "Graph", properties={"graph": {"nodes": [{"id": "out", "type": "output", "value": 9}], "connections": []}, "outputs": [{"name": "result"}]})
    assert api.execute_simulation_asset(graph.asset_id)["outputs"]["result"] == 9
    assert "execute_simulation_asset" in api.capability_contract()["simulation_asset_operations"]
    assert native_editor_operation_catalog()["native.execute_simulation_asset"].mutates_project is False
    assert native_editor_operation_from_text("Preview this pyro simulation") == "native.execute_simulation_asset"
