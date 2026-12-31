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


def test_pie_needs_complete_frame_timings_and_real_cadence(tmp_path):
    session = _session(tmp_path)
    rows = [json.loads(line) for line in session.profile_log.read_text().splitlines()]

    def result(frames):
        session.profile_log.write_text("\n".join(map(json.dumps, frames)), encoding="utf-8")
        return record_pie_performance_session(session)["status"]

    assert result([{"type": "frame"}] * 50) == "insufficient_evidence"
    assert result([dict(row, frame_ms=1, frame_interval_ms=50) for row in rows]) == "over_budget"
    for missing in (None, -1, 0, "unknown", float("nan"), float("inf")):
        assert result(rows[:-1] + [dict(rows[-1], frame_interval_ms=missing)]) == "insufficient_evidence"
    assert result(rows + rows) == "insufficient_evidence"
    assert result(rows) == "passed"


def test_soak_detects_transient_pressure_and_repeated_measurements(tmp_path):
    from tech_connector.game_engine.integration.production_soak_golden_qualification_service import (
        _memory_stability,
    )
    profile = tmp_path / "soak.jsonl"
    rows = [{"type": "frame", "frame": i, "private_bytes": 256 << 20,
             "working_set_bytes": 150 << 20} for i in range(9)]
    rows[4]["private_bytes"] = 2048 << 20
    profile.write_text("\n".join(map(json.dumps, rows)))
    result = _memory_stability(profile)
    assert result["private_peak_over_budget"] and not result["stable"]
    assert result["private_growth_bytes"] == 0
    profile.write_text("\n".join(map(json.dumps, [rows[0]] * 10)))
    assert not _memory_stability(profile)["stable"]


def test_history_keeps_exact_timings_without_retaining_the_full_trace(tmp_path):
    from tech_connector.game_engine.runtime.tc_player_build_service import summarize_player_profile

    session = _session(tmp_path)
    rows = [json.loads(line) for line in session.profile_log.read_text().splitlines()]
    rows[23]["effects"] = {"simulation_ms": 0}
    rows[26]["effects"] = {"simulation_ms": 1.5}
    rows[-1]["renderer_backend"] = ""
    lines = ["OK " + str(i) for i in range(200)] + [json.dumps(row) for row in rows]
    session.profile_log.write_bytes(("\n".join(lines) + "\n").encode())
    full = summarize_player_profile(session.profile_log, warmup_frames=4)
    compact = summarize_player_profile(session.profile_log, warmup_frames=4, compact=True)
    assert compact.pop("renderer")["renderer_backend"] == "d3d11"
    assert len(full.pop("frame_profiles")) == 46
    assert len(full.pop("graph_trace")) == 200
    assert len(compact.pop("graph_trace")) == 10
    assert compact == full
    assert compact["fx_simulation"]["average_ms"] == .75
    tail = len((lines[-1] + "\n").encode())
    for size in (tail, tail + 5):
        view = summarize_player_profile(session.profile_log, tail_bytes=size)
        assert [row["frame"] for row in view["frame_profiles"]] == [49]
