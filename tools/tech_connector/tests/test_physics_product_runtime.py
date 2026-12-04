from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def test_all_physics_products_execute_through_api_and_prompts(tmp_path):
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog, native_editor_operation_from_text
    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")); source = api.create_asset("tc.data", "Source")
    profile = api.create_physics_product("tc.collision_profile", "Collision", properties={"default_response": "block", "channel_responses": {"Camera": "ignore"}})
    channels = api.create_physics_product("tc.collision_channel_set", "Channels", properties={"channels": [{"name": "Player"}]})
    mask = api.create_physics_product("tc.physical_material_mask", "Mask", properties={"texture_asset_id": source.asset_id, "materials": [{"index": 2, "material": "Mud"}]})
    joint = api.create_physics_product("tc.joint_profile", "Joint", properties={"joint_type": "hinge", "drive": {"strength": 10, "damping": 1, "force_limit": 100}})
    fracture = api.create_physics_product("tc.fracture_collection", "Fracture", properties={"source_mesh_asset_id": source.asset_id, "pieces": [{"id": "piece", "strain_threshold": 2}]})
    destructible = api.create_physics_product("tc.destructible_asset", "Destructible", properties={"source_mesh_asset_id": source.asset_id, "fracture_collection_asset_id": fracture.asset_id, "damage": {"threshold": 5}})
    field = api.create_physics_product("tc.physics_field", "Field", properties={"field_type": "force", "shape": {"origin": [0, 0, 0], "radius": 10}, "parameters": {"magnitude": 2, "direction": [1, 0, 0]}})
    tire = api.create_physics_product("tc.vehicle_tire", "Tire", properties={"radius": 35, "width": 20, "friction_curve": [[0, 1], [1, 0.5]]})
    drive = api.create_physics_product("tc.vehicle_drive_profile", "Drive", properties={"tire_asset_ids": [tire.asset_id], "engine": {"torque": 400}, "transmission": {"ratios": [3], "final_drive": 4}})
    buoyancy = api.create_physics_product("tc.buoyancy_profile", "Float", properties={"density": 1, "pontoons": [{"position": [0, 0, 0], "radius": 1, "coefficient": 2}]})
    assert api.execute_physics_product(profile.asset_id, context={"channel": "Camera"})["response"] == "ignore"
    assert api.execute_physics_product(channels.asset_id, context={"channel": "Player"})["channel"]["name"] == "Player"
    assert api.execute_physics_product(mask.asset_id, context={"mask_index": 2})["material"]["material"] == "Mud"
    assert api.execute_physics_product(joint.asset_id, context={"target": 2})["drive_force"] == 20
    assert api.execute_physics_product(fracture.asset_id, context={"strain": 3})["released_piece_ids"] == ["piece"]
    assert api.execute_physics_product(destructible.asset_id, context={"damage": 6})["broken"] is True
    assert api.execute_physics_product(field.asset_id, context={"point": [5, 0, 0]})["value"] == [1, 0, 0]
    assert api.execute_physics_product(tire.asset_id, context={"slip": 0.5})["friction"] == 0.75
    assert api.execute_physics_product(drive.asset_id, context={"throttle": 1})["wheel_torque"] == 4800
    assert api.execute_physics_product(buoyancy.asset_id, context={"water_height": 1, "position": [0, 0, 0]})["buoyant_force"] > 0
    assert "execute_physics_product" in api.capability_contract()["physics_product_operations"]
    assert native_editor_operation_catalog()["native.execute_physics_product"].mutates_project is False
    assert native_editor_operation_from_text("Test this vehicle tire") == "native.execute_physics_product"
