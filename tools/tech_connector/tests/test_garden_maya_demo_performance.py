from tech_connector.game_engine.scene.tc_scene_conversion_service import _maya_topology_cache_key, convert_to_tc
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_04 import adaptive_live_refresh_interval_ms


def test_live_refresh_applies_backpressure_to_slow_maya_samples():
    assert adaptive_live_refresh_interval_ms(8.0) == 200
    assert adaptive_live_refresh_interval_ms(450.0) == 1350
    assert adaptive_live_refresh_interval_ms(900.0) == 1500


def test_maya_topology_cache_survives_pose_edits():
    common = {
        "scene": "C:/demo/demo.ma",
        "process_id": 42,
        "structure_revision": 7,
        "scene_modified": True,
    }
    first = _maya_topology_cache_key({**common, "scene_revision": 10}, 7001, ["|hero|body"], True)
    moved = _maya_topology_cache_key({**common, "scene_revision": 99}, 7001, ["|hero|body"], True)
    rebuilt = _maya_topology_cache_key(
        {**common, "scene_revision": 100, "structure_revision": 8}, 7001, ["|hero|body"], True
    )
    assert first == moved
    assert rebuilt != first


def test_unsaved_maya_scenes_can_reuse_topology_within_one_process():
    inventory = {"scene": "", "process_id": 55, "structure_revision": 3, "scene_modified": True}
    assert _maya_topology_cache_key(inventory, 7001, ["|hero|body"], False) is not None


def test_tc_conversion_reports_demo_phase_timings():
    result = convert_to_tc(
        scene_snapshot={
            "provider_id": "maya:7001",
            "objects": [{"native_id": "|demo", "name": "demo", "type": "transform"}],
        },
        source_provider="maya",
        include_animation=False,
        include_materials=False,
    )
    timings = result.report["timings_ms"]
    assert timings["tc_compile"] >= 0.0
    assert timings["package_write"] == 0.0
    assert timings["total"] >= timings["tc_compile"]
