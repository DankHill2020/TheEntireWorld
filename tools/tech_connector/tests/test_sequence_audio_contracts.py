"""Offline command dispatch, camera units and audio graph behavior."""

import math
from types import SimpleNamespace

import pytest

from tech_connector.game_engine.assets.sequence_asset_service import new_level_blend_section
from tech_connector.game_engine.runtime.audio_production_runtime_service import execute_audio_production
from tech_connector.game_engine.runtime.level_sequence_render_service import LevelSequenceRenderService
from tech_connector.game_engine.runtime.level_sequence_runtime_service import LevelSequenceRuntimeDirector


def _director(tmp_path, sink):
    database = SimpleNamespace(asset=lambda key: SimpleNamespace(asset_type="tc.level", source_path=key))
    director = LevelSequenceRuntimeDirector(tmp_path, database, command_sink=sink)
    section = new_level_blend_section("A", "Town", 10, 30, ease_in=5, ease_out=5)
    director.sequences = SimpleNamespace(properties=lambda _: {
        "tracks": [{"type": "level_blend", "sections": [section]}],
    })
    return director


def test_sequence_preview_reset_and_skipped_preload(tmp_path):
    sent = []
    director = _director(tmp_path, lambda command: sent.append(command.operation))
    preview = director.tick("track", 12, execute=False)
    assert preview.loaded_levels == () and sent == []
    assert director.tick("track", 12).loaded_levels == ("Town",)
    assert sent == ["preload_level", "set_level_blend"]
    director.reset(execute=False)
    assert director.tick("track", 30).loaded_levels == ()
    assert sent[-1] == "unload_level"
    sent.clear()
    director.tick("track", 5)
    director.tick("track", 30)
    assert sent == ["preload_level", "unload_level"]
    assert _director(tmp_path, None).tick("track", 12).loaded_levels == ()


def test_sequence_retries_only_commands_not_accepted(tmp_path):
    sent = []
    def sink(command):
        sent.append(command.operation)
        if len(sent) == 1:
            return False
        if len(sent) == 3:
            raise RuntimeError("blend unavailable")
    director = _director(tmp_path, sink)
    with pytest.raises(RuntimeError, match="rejected"):
        director.tick("track", 12)
    with pytest.raises(RuntimeError, match="blend unavailable"):
        director.tick("track", 12)
    director.tick("track", 12)
    director.reset()
    assert sent == ["preload_level", "preload_level", "set_level_blend", "set_level_blend", "unload_level"]


@pytest.mark.parametrize("focal,height", [(35, 24), (50, 24), (85, 18)])
def test_camera_track_exports_vertical_fov_for_active_cut(tmp_path, focal, height):
    manifest = tmp_path / "shot.tcruntime"
    manifest.write_text("CAMERA\tMain\t60\t0.1\t300\t0\n", encoding="utf-8")
    cut = {"binding": {"object_id": "Main", "sensor_size": [36, height]}}
    track = {"track_type": "camera", "binding": cut["binding"], "evaluated_channels": {"focal_length": focal}}
    evaluation = {"camera_cut": cut, "active_sections": [track]}
    LevelSequenceRenderService._apply_camera(manifest, evaluation)
    actual = float(manifest.read_text(encoding="utf-8").split("\t")[2])
    assert actual == pytest.approx(math.degrees(2 * math.atan(height / (2 * focal))))
    previous = manifest.read_bytes()
    cut["evaluated_channels"] = {"focal_length": 0}
    with pytest.raises(ValueError, match="focal length"):
        LevelSequenceRenderService._apply_camera(manifest, evaluation)
    assert manifest.read_bytes() == previous


def _graph(nodes, context):
    return execute_audio_production("tc.audio_graph", {"nodes": nodes}, context)


def test_audio_output_is_independent_of_storage_order():
    gain = {"id": "amp", "kind": "gain", "inputs": ["input"], "gain_db": -6.020599913279624}
    output = {"id": "output", "kind": "output", "inputs": ["amp"]}
    for order in ([gain, output], [output, gain]):
        assert _graph(order, {"samples": [1, -1]})["samples"] == pytest.approx([0.5, -0.5])
    with pytest.raises(ValueError, match="missing input"):
        _graph([output], {})
    with pytest.raises(ValueError, match="cycle"):
        _graph([output, dict(gain, inputs=["output"])], {})
    with pytest.raises(ValueError, match="duplicate"):
        _graph([output, gain, gain], {})


def test_oscillator_continues_phase_across_blocks():
    nodes = [{"kind": "oscillator", "frequency_hz": 12000, "id": "output"}]
    first = _graph(nodes, {"frame_count": 3, "sample_rate": 48000})
    second = _graph(nodes, first["runtime_state"])
    assert first["samples"] + second["samples"] == pytest.approx([0, 1, 0, -1, 0, 1])
