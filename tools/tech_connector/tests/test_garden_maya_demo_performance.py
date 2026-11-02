from tech_connector.bridges.maya.maya_bridge import MayaBridge
from tech_connector.game_engine.scene.tc_scene_conversion_service import (
    _maya_topology_cache_key,
    capture_maya_scene,
    convert_to_tc,
)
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
    assert result.report["compiler_phases_ms"]["total"] >= 0.0


def _install_capture_probe(monkeypatch, *, reject_batch: bool = False):
    binding_calls = []

    def snapshot(_self, **kwargs):
        targets = list(kwargs.get("target_native_ids") or [])
        if not kwargs.get("include_geometry"):
            return True, {
                "scene": "C:/demo.ma", "process_id": 10, "structure_revision": 2,
                "objects": [{"native_id": "|a"}, {"native_id": "|b"}],
            }
        return True, {"objects": [{"native_id": target} for target in targets]}

    def binding(_self, **kwargs):
        targets = tuple(kwargs.get("target_native_ids") or ())
        binding_calls.append(targets)
        if reject_batch and len(targets) > 1:
            return False, "batch rejected"
        return True, {"provider_id": "maya", "skeletons": [], "meshes": []}

    monkeypatch.setattr(MayaBridge, "get_scene_snapshot", snapshot)
    monkeypatch.setattr(MayaBridge, "get_rig_topology", lambda _self, **_kwargs: (True, {"nodes": [], "connections": []}))
    monkeypatch.setattr(MayaBridge, "get_deformation_binding", binding)
    return binding_calls


def test_skinning_capture_uses_one_bulk_maya_request(monkeypatch):
    calls = _install_capture_probe(monkeypatch)
    _snapshot, _topology, _binding, issues = capture_maya_scene(7001)
    assert calls == [("|a", "|b")]
    assert not issues


def test_skinning_capture_falls_back_per_mesh_when_batch_fails(monkeypatch):
    calls = _install_capture_probe(monkeypatch, reject_batch=True)
    _snapshot, _topology, _binding, issues = capture_maya_scene(7001)
    assert calls == [("|a", "|b"), ("|a",), ("|b",)]
    assert not issues
