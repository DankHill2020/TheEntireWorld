from tech_connector.game_engine.integration.production_profiling_qualification_service import (
    _prepare_profiling_scene,
    summarize_correlated_profile,
)


def test_correlated_profiler_requires_every_production_subsystem():
    rows = [{
        "frame_ms": 4.0, "gpu_ms": 5.0, "physics_ms": 0.5, "graph_ms": 1.0,
        "ui_draw_ms": 0.4, "ui_text_ms": 0.2, "ui_compositions": 3,
        "gpu_adapter_name": "Hardware GPU", "gpu_dedicated_video_memory_bytes": 8 * 1024**3,
        "streaming_resident_memory_mb": 64,
    } for _ in range(150)]
    network = {"qualified": True, "trial": {"network": {"peak_queued_packets": 12}}}
    assets = {"status": "passed", "metrics": {
        "large_depot_sample_count": 50_000, "large_depot_maximum_query_ms": 100,
    }}
    result = summarize_correlated_profile(rows, [256 * 1024**2] * 10, [0.1] * 5000, network, assets)

    assert all(result["checks"].values())
    assert {row["subsystem"] for row in result["drilldown"]} == {
        "cpu", "gpu", "memory", "ui", "audio", "network", "assets",
    }


def test_correlated_profiler_fails_closed_when_a_subsystem_is_missing():
    result = summarize_correlated_profile([], [], [], {}, {})
    assert not all(result["checks"].values())
    assert result["checks"]["correlated_actionable_drilldown"]


def test_profiling_scene_adds_real_ui_without_changing_source(tmp_path):
    source = tmp_path / "source.tcruntime"
    source.write_text("TCRUNTIME\t1\nSAVE\tautosave\n", encoding="utf-8")
    (tmp_path / "Assets").mkdir()
    (tmp_path / "Assets" / "mesh.bin").write_bytes(b"mesh")
    destination = tmp_path / "qualification" / "profile.tcruntime"

    fixture = _prepare_profiling_scene(source, destination)

    assert fixture["injected_profiler_hud"] is True
    assert fixture["ui_widget_count"] == 1
    assert "UIWIDGET\tprofiling_status\ttext\t" in destination.read_text(encoding="utf-8")
    assert "\tProfiler.elapsed\tFrame \t" in destination.read_text(encoding="utf-8")
    assert "GRAPH\ttick\tprofiling_ui_clock\tvariable.add\t" in destination.read_text(encoding="utf-8")
    assert (destination.parent / "Assets" / "mesh.bin").read_bytes() == b"mesh"
    assert fixture["packaged_assets_present"] is True
    assert source.read_text(encoding="utf-8") == "TCRUNTIME\t1\nSAVE\tautosave\n"


def test_profiling_scene_preserves_existing_ui(tmp_path):
    source = tmp_path / "source.tcruntime"
    source.write_text(
        "TCRUNTIME\t1\nUICANVAS\t1280\t720\n"
        "UIWIDGET\tstatus\ttext\t1\t2\t3\t4\tReady\tStatus\t\nSAVE\tautosave\n",
        encoding="utf-8",
    )
    destination = tmp_path / "profile.tcruntime"

    fixture = _prepare_profiling_scene(source, destination)

    assert fixture["injected_profiler_hud"] is False
    assert fixture["ui_widget_count"] == 1
    assert destination.read_text(encoding="utf-8") == source.read_text(encoding="utf-8")
