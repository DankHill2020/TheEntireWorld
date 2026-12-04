from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def test_cinematic_products_execute_and_remain_deterministic(tmp_path):
    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))
    lens = api.create_animation_production_asset("tc.lens_calibration", "Lens", properties={"model": "brown_conrady", "samples": [{"focal_length": 35, "distortion": {"k1": 0.1}}, {"focal_length": 50, "distortion": {"k1": 0.05}}]})
    camera = api.create_animation_production_asset("tc.cinematic_camera", "Camera", properties={"focal_length": 50, "sensor_size": [36, 24], "aperture": 2.8, "focus_distance": 1000, "lens_calibration_asset_id": lens.asset_id})
    animation = api.create_animation_production_asset("tc.camera_animation", "CameraMove", properties={"camera_asset_id": camera.asset_id, "frame_range": [0, 30], "sample_rate": 30, "channels": [{"name": "focal_length", "keys": [{"frame": 0, "value": 35}, {"frame": 30, "value": 50}]}]})
    shots = api.create_animation_production_asset("tc.shot_sequence", "Shots", properties={"display_rate": 24, "shots": [{"name": "Opening", "start_frame": 0, "end_frame": 48, "camera_asset_id": camera.asset_id}]})
    queue = api.create_animation_production_asset("tc.render_queue_preset", "Queue", properties={"resolution": [1920, 1080], "format": "exr", "output_directory": "Renders/{sequence}/{shot}", "temporal_samples": 2, "spatial_samples": 2})

    assert api.execute_animation_production_asset(lens.asset_id, context={"focal_length": 42.5})["sample"]["distortion"]["k1"] == 0.07500000000000001
    assert round(api.execute_animation_production_asset(camera.asset_id)["horizontal_fov_degrees"], 3) == 39.598
    assert api.execute_animation_production_asset(animation.asset_id, context={"frame": 15})["sampled_channels"]["focal_length"] == 42.5
    assert api.execute_animation_production_asset(shots.asset_id, context={"frame": 24})["active_shot"]["local_frame"] == 24
    render = api.execute_animation_production_asset(queue.asset_id, context={"frame_range": [0, 47], "tokens": {"sequence": "Seq", "shot": "A"}})
    assert render["output_directory"] == "Renders/Seq/A"
    assert render["frame_count"] == 48
    assert render["renderer_started"] is False
    for asset in (lens, camera, animation, shots, queue):
        assert not [issue for issue in api.validate_animation_production_asset(asset.asset_id) if issue["severity"] == "error"]
