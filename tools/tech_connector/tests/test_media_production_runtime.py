from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.asset_type_registry import builtin_asset_type_registry
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def test_media_production_catalog_executes_and_routes(tmp_path):
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog, native_editor_operation_from_text

    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))
    source = api.create_asset("tc.data", "MediaSourceData")
    assets = [
        api.create_media_production_asset("tc.media_source", "Source", properties={"uri": "movie.mp4", "source_kind": "file", "duration": 2, "frame_rate": [24, 1]}),
        api.create_media_production_asset("tc.media_playlist", "Playlist", properties={"items": [{"asset_id": source.asset_id}, {"asset_id": "second"}], "loop": True, "shuffle": False}),
        api.create_media_production_asset("tc.media_proxy_set", "Proxies", properties={"source_asset_id": source.asset_id, "default_tier": "preview", "proxies": [{"asset_id": source.asset_id, "tier": "preview", "platform": "desktop", "bitrate_mbps": 2}]}),
        api.create_media_production_asset("tc.subtitle_track", "Captions", properties={"locale": "en", "kind": "captions", "cues": [{"start": 0, "end": 1, "text": "Hello"}]}),
        api.create_media_production_asset("tc.image_sequence", "Sequence", properties={"pattern": "shot_{frame:04d}.png", "first_frame": 10, "last_frame": 20, "frame_rate": [10, 1]}),
        api.create_media_production_asset("tc.capture_profile", "Capture", properties={"source": "viewport", "resolution": [1920, 1080], "frame_rate": [30, 1], "codec": "h264", "container": "mp4"}),
        api.create_media_production_asset("tc.compositing_graph", "Composite", properties={"output_node_id": "out", "nodes": [{"id": "fg", "kind": "source", "color": [1, 0, 0, 0.5]}, {"id": "bg", "kind": "source", "color": [0, 0, 1, 1]}, {"id": "out", "kind": "over", "inputs": ["fg", "bg"]}], "resolution": [1920, 1080]}),
        api.create_media_production_asset("tc.camera_profile", "Camera", properties={"sensor_size": [36, 24], "focal_length": 50, "aperture": 2.8}),
        api.create_media_production_asset("tc.lens_distortion_profile", "Lens", properties={"model": "brown_conrady", "coefficients": {"k1": 0.1, "k2": 0, "k3": 0, "p1": 0, "p2": 0}, "principal_point": [0.5, 0.5]}),
        api.create_media_production_asset("tc.color_transform", "Color", properties={"input_space": "srgb", "output_space": "linear_srgb", "matrix": [[2, 0, 0], [0, 1, 0], [0, 0, 1]], "offset": [0, 0, 0]}),
    ]
    contexts = {
        "tc.media_source": {"time_seconds": 1.5}, "tc.media_playlist": {"index": 3},
        "tc.media_proxy_set": {"tier": "preview", "platform": "desktop", "bandwidth_mbps": 3},
        "tc.subtitle_track": {"time_seconds": 0.5}, "tc.image_sequence": {"time_seconds": 0.5},
        "tc.capture_profile": {"encoder_opened": False}, "tc.lens_distortion_profile": {"point": [1, 0.5]},
        "tc.color_transform": {"rgb": [0.25, 0.5, 1]},
    }
    results = {}
    for asset in assets:
        type_id = api.database.asset(asset.asset_id).asset_type
        results[type_id] = api.execute_media_production_asset(asset.asset_id, context=contexts.get(type_id))

    assert results["tc.media_source"]["frame_index"] == 36
    assert results["tc.media_playlist"]["source_index"] == 1
    assert results["tc.media_proxy_set"]["fell_back_to_source"] is False
    assert results["tc.subtitle_track"]["active_cues"][0]["text"] == "Hello"
    assert results["tc.image_sequence"]["path"] == "shot_0015.png"
    assert results["tc.capture_profile"]["encoder_opened"] is False
    assert builtin_asset_type_registry().require("tc.capture_profile").maturity == "runtime_ready"
    assert results["tc.compositing_graph"]["pixel"] == [0.5, 0.0, 0.5, 1.0]
    assert round(results["tc.camera_profile"]["horizontal_fov_degrees"], 3) == 39.598
    assert results["tc.lens_distortion_profile"]["point"][0] > 1.0
    assert results["tc.color_transform"]["rgb"] == [0.5, 0.5, 1.0]
    assert all(result["status"] == "succeeded" for result in results.values())
    assert "execute_media_production_asset" in api.capability_contract()["media_production_operations"]
    assert native_editor_operation_catalog()["native.execute_media_production_asset"].mutates_project is False
    assert native_editor_operation_from_text("Evaluate this lens distortion profile") == "native.execute_media_production_asset"
