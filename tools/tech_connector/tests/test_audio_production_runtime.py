from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.asset_type_registry import builtin_asset_type_registry
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def test_audio_production_catalog_executes_and_routes(tmp_path):
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog, native_editor_operation_from_text
    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")); source = api.create_asset("tc.data", "AudioSource")
    graph = api.create_audio_production_asset("tc.audio_graph", "Graph", properties={"output_node_id": "out", "nodes": [{"id": "gain", "kind": "gain", "gain_db": 6}, {"id": "out", "kind": "output", "inputs": ["gain"]}]})
    assets = [graph,
        api.create_audio_production_asset("tc.audio_submix", "Submix", properties={"sends": [{"target": "reverb", "level": 0.5}], "gain_db": -6}),
        api.create_audio_production_asset("tc.dsp_effect_chain", "DSP", properties={"effects": [{"type": "gain", "gain_db": 6}, {"type": "clip", "threshold": 1}]}),
        api.create_audio_production_asset("tc.audio_modulation_patch", "Mod", properties={"inputs": [{"name": "x"}], "operators": [{"id": "double", "type": "multiply", "a": "x", "b": 2}], "outputs": [{"name": "gain", "source": "double"}]}),
        api.create_audio_production_asset("tc.audio_parameter_collection", "Params", properties={"parameters": [{"name": "intensity", "default": 0.5}]}),
        api.create_audio_production_asset("tc.audio_concurrency_profile", "Concurrency", properties={"max_voices": 2, "resolution_rule": "stop_oldest"}),
        api.create_audio_production_asset("tc.dialogue_wave", "Dialogue", properties={"speaker_asset_id": source.asset_id, "text_key": "line.hello", "takes": [{"locale": "en", "audio_asset_id": source.asset_id}, {"locale": "es", "audio_asset_id": source.asset_id}]}),
        api.create_audio_production_asset("tc.voice_profile", "Voice", properties={"speaker_id": "hero", "language": "en"}),
        api.create_audio_production_asset("tc.music_sequence", "Music", properties={"tempo": 120, "time_signature": [4, 4], "sections": [{"name": "A", "start_beat": 0, "end_beat": 8}]}),
        api.create_audio_production_asset("tc.impulse_response", "IR", properties={"audio_asset_id": source.asset_id, "channels": 1, "length_seconds": 1}),
        api.create_audio_production_asset("tc.audio_bus", "Bus", properties={"channels": 2, "format": "stereo", "gain_db": 6}),
        api.create_audio_production_asset("tc.audio_capture_profile", "Capture", properties={"device": "default", "channels": 1, "buffer_frames": 256}),
    ]
    contexts = {"tc.audio_graph": {"samples": [0.25]}, "tc.audio_submix": {"samples": [1]}, "tc.dsp_effect_chain": {"samples": [0.75]}, "tc.audio_modulation_patch": {"inputs": {"x": 3}}, "tc.audio_parameter_collection": {"overrides": {"intensity": 1}}, "tc.audio_concurrency_profile": {"requested_voices": 5}, "tc.dialogue_wave": {"locale": "es"}, "tc.music_sequence": {"time": 2}, "tc.impulse_response": {"samples": [1, 0], "impulse": [1, 0.5]}, "tc.audio_bus": {"samples": [0.25]}, "tc.audio_capture_profile": {"hardware_opened": False}}
    results = {api.database.asset(asset.asset_id).asset_type: api.execute_audio_production_asset(asset.asset_id, context=contexts.get(api.database.asset(asset.asset_id).asset_type)) for asset in assets}
    assert round(results["tc.audio_graph"]["samples"][0], 3) == round(0.25 * 10 ** (6 / 20), 3)
    assert results["tc.dsp_effect_chain"]["samples"] == [1]
    assert results["tc.audio_modulation_patch"]["outputs"]["gain"] == 6
    assert results["tc.audio_concurrency_profile"]["active_voices"] == 2
    assert results["tc.dialogue_wave"]["take"]["locale"] == "es"
    assert results["tc.music_sequence"]["beat"] == 4
    assert results["tc.impulse_response"]["samples"] == [1, 0.5, 0]
    assert results["tc.audio_capture_profile"]["hardware_opened"] is False
    assert builtin_asset_type_registry().require("tc.audio_capture_profile").maturity == "runtime_ready"
    assert all(result["status"] == "succeeded" for result in results.values())
    assert "execute_audio_production_asset" in api.capability_contract()["audio_production_operations"]
    assert native_editor_operation_catalog()["native.execute_audio_production_asset"].mutates_project is False
    assert native_editor_operation_from_text("Process this DSP effect chain") == "native.execute_audio_production_asset"
