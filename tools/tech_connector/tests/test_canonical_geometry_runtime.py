from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def test_canonical_geometry_catalog_executes_through_api_and_prompts(tmp_path):
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog, native_editor_operation_from_text
    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))
    mesh = api.create_canonical_geometry("tc.editable_mesh", "Mesh", properties={"topology": {"vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "faces": [[0, 1, 2]]}})
    assets = [mesh,
        api.create_canonical_geometry("tc.curve", "Curve", properties={"degree": 1, "control_points": [[0, 0, 0], [2, 0, 0]]}),
        api.create_canonical_geometry("tc.nurbs_surface", "Surface", properties={"u_degree": 1, "v_degree": 1, "u_count": 2, "v_count": 2, "control_points": [[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]]}),
        api.create_canonical_geometry("tc.morph_target_set", "Morphs", properties={"base_mesh_asset_id": mesh.asset_id, "targets": [{"name": "Up", "deltas": [{"index": 0, "position": [0, 1, 0]}]}]}),
        api.create_canonical_geometry("tc.vertex_attribute_set", "Attributes", properties={"mesh_asset_id": mesh.asset_id, "attributes": [{"name": "weight", "domain": "point", "values": [0.25, 0.5, 1]}]}),
        api.create_canonical_geometry("tc.uv_layout", "UV", properties={"mesh_asset_id": mesh.asset_id, "sets": [{"name": "map1", "coordinates": [[0, 0], [1, 0], [0, 1]]}]}),
        api.create_canonical_geometry("tc.mesh_lod_set", "LODs", properties={"source_mesh_asset_id": mesh.asset_id, "levels": [{"mesh_asset_id": mesh.asset_id, "screen_size": 1.0}, {"mesh_asset_id": mesh.asset_id, "screen_size": 0.25}]}),
        api.create_canonical_geometry("tc.instancer_set", "Instances", properties={"prototype_asset_ids": [mesh.asset_id], "instances": [{"prototype_index": 0, "id": "one"}]}),
        api.create_canonical_geometry("tc.mesh_deformer_stack", "Deformers", properties={"mesh_asset_id": mesh.asset_id, "deformers": [{"type": "cluster", "offset": [1, 0, 0]}]}),
        api.create_canonical_geometry("tc.mesh_collection", "Collection", properties={"mesh_asset_ids": [mesh.asset_id]}),
        api.create_canonical_geometry("tc.subdivision_surface", "Subdivision", properties={"control_mesh_asset_id": mesh.asset_id, "scheme": "catmull_clark", "levels": 2}),
        api.create_canonical_geometry("tc.point_cloud", "Points", properties={"points": [[0, 0, 0], [5, 0, 0]], "point_count": 2}),
        api.create_canonical_geometry("tc.volume_geometry", "Volume", properties={"voxel_size": [1, 1, 1], "grids": [{"name": "density", "samples": [0.2, 0.8]}]}),
        api.create_canonical_geometry("tc.heightfield", "Height", properties={"dimensions": [2, 2], "heights": [1, 2, 3, 4]}),
        api.create_canonical_geometry("tc.cad_model", "CAD", properties={"bodies": [{"id": "body"}], "tessellation": {"chord_tolerance": 0.1}}),
        api.create_canonical_geometry("tc.photogrammetry_source", "Scan", properties={"images": ["a", "b"], "cameras": [{}, {}], "reconstruction": {"quality": "high"}}),
        api.create_canonical_geometry("tc.sculpt_layer_stack", "Sculpt", properties={"base_mesh_asset_id": mesh.asset_id, "layers": [{"name": "Detail", "deltas": [{"index": 0, "position": [0, 0, 1]}]}]}),
        api.create_canonical_geometry("tc.procedural_modeling_graph", "Graph", properties={"output_node_id": "out", "nodes": [{"id": "cube", "kind": "cube", "size": 2}, {"id": "out", "kind": "output", "inputs": ["cube"]}]}),
    ]
    contexts = {
        "tc.curve": {"alpha": 0.5}, "tc.nurbs_surface": {"u": 0.9, "v": 0.9},
        "tc.morph_target_set": {"positions": [[0, 0, 0]], "weights": {"Up": 1}},
        "tc.vertex_attribute_set": {"name": "weight", "index": 1}, "tc.uv_layout": {"set_name": "map1", "corner_index": 2},
        "tc.mesh_lod_set": {"screen_size": 0.2}, "tc.mesh_deformer_stack": {"positions": [[0, 0, 0]]},
        "tc.subdivision_surface": {"base_face_count": 1}, "tc.point_cloud": {"point": [4, 0, 0]},
        "tc.volume_geometry": {"grid": "density", "index": 1}, "tc.heightfield": {"x": 1, "y": 1},
        "tc.sculpt_layer_stack": {"positions": [[0, 0, 0]]},
    }
    results = {api.database.asset(asset.asset_id).asset_type: api.execute_canonical_geometry(asset.asset_id, context=contexts.get(api.database.asset(asset.asset_id).asset_type)) for asset in assets}
    assert results["tc.editable_mesh"]["face_count"] == 1
    assert results["tc.curve"]["position"] == [1, 0, 0]
    assert results["tc.morph_target_set"]["positions"][0] == [0, 1, 0]
    assert results["tc.instancer_set"]["instance_count"] == 1
    assert results["tc.mesh_deformer_stack"]["positions"][0] == [1, 0, 0]
    assert results["tc.subdivision_surface"]["estimated_face_count"] == 16
    assert results["tc.heightfield"]["height"] == 4
    assert results["tc.procedural_modeling_graph"]["output"]["primitive"] == "cube"
    assert all(result["status"] == "succeeded" for result in results.values())
    assert "execute_canonical_geometry" in api.capability_contract()["canonical_geometry_operations"]
    assert native_editor_operation_catalog()["native.execute_canonical_geometry"].mutates_project is False
    assert native_editor_operation_from_text("Preview this point cloud") == "native.execute_canonical_geometry"


def test_uv_query_resolves_corner_indices_and_rejects_invalid_references():
    import pytest
    from tech_connector.game_engine.runtime.canonical_geometry_runtime_service import execute_canonical_geometry

    uv = {"name": "map", "coordinates": [[0, 0], [1, 0], [1, 1]], "face_vertex_indices": [2, 0, 1, 2]}
    result = execute_canonical_geometry("tc.uv_layout", {"sets": [uv]}, {"corner_index": 3})
    assert result["uv"] == [1, 1]
    with pytest.raises(ValueError, match="UV"):
        execute_canonical_geometry("tc.uv_layout", {"sets": [uv]}, {"set_name": "missing"})
    uv["face_vertex_indices"][0] = 3
    with pytest.raises(ValueError, match="UV"):
        execute_canonical_geometry("tc.uv_layout", {"sets": [uv]}, {"corner_index": 0})


def test_optional_topology_inspection_through_editor_api(tmp_path):
    from tech_connector.game_engine.authoring.procedural_mesh_service import create_cube_mesh, mesh_to_data

    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / "geometry.sqlite3"))
    mesh = api.create_canonical_geometry("tc.editable_mesh", "Part", properties={
        "topology": mesh_to_data(create_cube_mesh((2, 4, 8)))
    })
    report = api.execute_canonical_geometry(mesh.asset_id, context={"inspect_topology": True})
    assert report["inspection"]["components"][0]["collision"]["half_extents"] == [1, 2, 4]
    assert "inspection" not in api.execute_canonical_geometry(mesh.asset_id)
