from __future__ import annotations

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def _api(tmp_path):
    return TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))


def test_graph_parameters_and_material_domains_execute(tmp_path):
    api = _api(tmp_path)
    graph = {"nodes": [
        {"id": "tint", "type": "input", "name": "tint", "default": [1, 1, 1]},
        {"id": "half", "type": "multiply", "a": "$tint", "b": 0.5},
        {"id": "out", "type": "output", "name": "color", "value": "$half"},
    ], "connections": []}
    assets = [
        api.create_rendering_asset("tc.material_function", "Tint", properties={"graph": graph}),
        api.create_rendering_asset("tc.shader_function", "ShaderTint", properties={"graph": graph}),
        api.create_rendering_asset("tc.decal_material", "Decal", properties={"graph": graph, "sort_order": 4}),
        api.create_rendering_asset("tc.post_process_material", "Post", properties={"graph": graph, "stage": "after_tonemap"}),
        api.create_rendering_asset("tc.light_function", "Light", properties={"graph": graph, "domain": "spot"}),
    ]
    for asset in assets:
        result = api.execute_rendering_asset(asset.asset_id, context={"inputs": {"tint": [0.8, 0.4, 0.2]}})
        assert result["outputs"]["color"] == [0.4, 0.2, 0.1]
    collection = api.create_rendering_asset("tc.material_parameter_collection", "Globals", properties={
        "parameters": [{"name": "weather", "type": "scalar", "default": 0.0}, {"name": "tint", "type": "color", "default": [1, 1, 1, 1]}],
    })
    assert api.execute_rendering_asset(collection.asset_id, context={"overrides": {"weather": 0.75}})["parameters"]["weather"] == 0.75


def test_texture_sampling_layout_and_targets_execute(tmp_path):
    api = _api(tmp_path)
    texture = api.create_rendering_asset("tc.texture_2d", "Pixels", properties={"dimensions": [2, 2]})
    assert api.execute_rendering_asset(texture.asset_id, context={"uv": [1, 1], "pixels": [1, 2, 3, 4]})["sample"] == 4
    cube = api.create_rendering_asset("tc.texture_cube", "SkyCube", properties={"source_asset_id": texture.asset_id})
    assert api.execute_rendering_asset(cube.asset_id, context={"direction": [-2, 0, 0]})["face"] == "nx"
    array = api.create_rendering_asset("tc.texture_array", "Layers", properties={"layers": [texture.asset_id], "dimensions": [2, 2]})
    assert api.execute_rendering_asset(array.asset_id, context={"layer": 5})["selected_layer"] == 0
    volume = api.create_rendering_asset("tc.volume_texture", "Fog", properties={"dimensions": [2, 2, 2]})
    assert api.execute_rendering_asset(volume.asset_id, context={"uvw": [1, 1, 1], "voxels": list(range(8))})["sample"] == 7
    virtual = api.create_rendering_asset("tc.virtual_texture", "TerrainVT", properties={"source_asset_id": texture.asset_id, "tile_size": 128})
    assert api.execute_rendering_asset(virtual.asset_id, context={"source_dimensions": [512, 256], "uv": [0.75, 0.25]})["page"] == [3, 0]
    target = api.create_rendering_asset("tc.render_target", "SceneColor", properties={"dimensions": [320, 180], "samples": 4})
    assert api.execute_rendering_asset(target.asset_id)["allocation_bytes"] == 320 * 180 * 16
    atlas = api.create_rendering_asset("tc.texture_atlas", "Atlas", properties={"entries": [{"name": "hero", "asset_id": texture.asset_id, "dimensions": [32, 16]}], "maximum_size": 64})
    assert api.execute_rendering_asset(atlas.asset_id)["placements"][0]["rect"] == [0, 0, 32, 16]
    channels = api.create_rendering_asset("tc.channel_pack", "ORM", properties={"channels": {"r": texture.asset_id, "g": texture.asset_id, "b": texture.asset_id, "a": 1.0}})
    assert api.execute_rendering_asset(channels.asset_id, context={"samples": {texture.asset_id: 0.5}})["sample"] == [0.5, 0.5, 0.5, 1.0]


def test_color_environment_and_light_products_execute(tmp_path):
    api = _api(tmp_path)
    lut = api.create_rendering_asset("tc.color_lut", "Identity", properties={"size": 16})
    assert api.execute_rendering_asset(lut.asset_id, context={"color": [0.25, 0.5, 0.75]})["output"] == [0.25, 0.5, 0.75]
    environment = api.create_rendering_asset("tc.environment_hdri", "Sunset", properties={"rotation": 90, "exposure": 2})
    result = api.execute_rendering_asset(environment.asset_id, context={"direction": [0, 0, 1]})
    assert round(result["sample_direction"][0], 6) == -1.0 and result["intensity_scale"] == 4.0
    light = api.create_rendering_asset("tc.light_profile", "IES", properties={"samples": [1.0, 3.0], "brightness_scale": 2.0})
    assert api.execute_rendering_asset(light.asset_id, context={"angle_degrees": 90})["intensity"] == 4.0
    color = api.create_rendering_asset("tc.color_management_profile", "ACES", properties={"display": "sRGB"})
    display = api.execute_rendering_asset(color.asset_id, context={"color": [0.0, 0.0031308, 1.0]})["display_color"]
    assert display[0] == 0.0 and round(display[2], 6) == 1.0


def test_pipeline_shader_library_and_bake_plans_execute_and_route(tmp_path):
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog, native_editor_operation_from_text,
    )

    api = _api(tmp_path)
    function = api.create_rendering_asset("tc.material_function", "Root", properties={"graph": {"nodes": [{"id": "out", "type": "output", "value": 1.0}], "connections": []}})
    pipeline = api.create_rendering_asset("tc.render_pipeline_profile", "Deferred", properties={"passes": [{"name": "depth", "enabled": True}, {"name": "debug", "enabled": False}, {"name": "main", "enabled": True}]})
    assert api.execute_rendering_asset(pipeline.asset_id)["execution_order"] == ["depth", "main"]
    library = api.create_rendering_asset("tc.shader_library", "ShippingShaders", properties={"root_asset_ids": [function.asset_id], "platforms": ["windows", "linux"], "quality_levels": ["high", "low"]})
    assert api.execute_rendering_asset(library.asset_id)["permutation_count"] == 4
    bake = api.create_rendering_asset("tc.bake_set", "CharacterBake", properties={"resolution": [512, 256], "samples": 8, "outputs": [{"name": "base_color", "format": "rgba8"}, {"name": "normal", "format": "rgba8"}]})
    assert api.execute_rendering_asset(bake.asset_id)["job_count"] == 2
    assert "execute_rendering_asset" in api.capability_contract()["rendering_operations"]
    assert native_editor_operation_catalog()["native.execute_rendering_asset"].mutates_project is False
    assert native_editor_operation_from_text("Sample this color LUT") == "native.execute_rendering_asset"
