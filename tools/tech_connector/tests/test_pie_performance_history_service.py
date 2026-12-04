import json
from pathlib import Path
from types import SimpleNamespace

from tech_connector.game_engine.runtime.pie_performance_history_service import (
    PIE_PERFORMANCE_HISTORY_SCHEMA,
    load_pie_performance_history,
    record_pie_performance_session,
)


def _session(tmp_path: Path, first_frame_ms: float = 900.0):
    profile = tmp_path / "runtime-profile.jsonl"
    rows = [
        {
            "type": "frame",
            "frame": index,
            "frame_ms": 8.0 + (index % 3),
            "gpu_ms": 6.0,
            "frame_interval_ms": 16.6,
            "render_wall_ms": 8.0,
            "present_wall_ms": 7.0,
            "physics_ms": 0.5,
            "graph_ms": 0.25,
            "gpu_adapter_name": "Test GPU",
            "gpu_dedicated_video_memory_bytes": 8 * 1024**3,
            "renderer_backend": "d3d11",
        }
        for index in range(50)
    ]
    profile.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    return SimpleNamespace(
        profile_log=profile,
        startup_timings={"total_ms": 120.0, "first_frame_ms": first_frame_ms},
        receipt=SimpleNamespace(scene=tmp_path / "Level.tcscene"),
    )


def test_completed_pie_session_records_real_warm_frame_percentiles(tmp_path):
    result = record_pie_performance_session(_session(tmp_path), warmup_frames=10)
    assert result["status"] == "passed"
    assert result["runtime"]["frames"] == 40
    assert result["runtime"]["frame"]["p95_ms"] == 10.0
    assert result["runtime"]["frame_interval"]["p95_ms"] == 16.6
    assert result["renderer"]["gpu_adapter_name"] == "Test GPU"
    history = load_pie_performance_history(result["history_path"])
    assert history["schema"] == PIE_PERFORMANCE_HISTORY_SCHEMA
    assert history["session_count"] == 1


def test_pie_history_is_bounded_and_reports_first_frame_failure(tmp_path):
    session = _session(tmp_path, first_frame_ms=2000.0)
    for _index in range(3):
        result = record_pie_performance_session(session, warmup_frames=10, history_limit=2)
    history = load_pie_performance_history(result["history_path"])
    assert history["session_count"] == 2
    assert len(history["sessions"]) == 2
    assert result["status"] == "over_budget"
    assert result["qualification"]["first_frame_within_1500_ms"] is False
