from tech_connector.bridges.maya.maya_bridge import MayaBridge
from tech_connector.bridges.maya.rig_topology_extract import _dag_root_path
from tech_connector.game_engine.scene.tc_scene_conversion_service import (
    _maya_topology_cache_key,
    capture_maya_scene,
    convert_scene_packets_to_tc,
    convert_to_tc,
    promote_curve_parent_controls,
)
from tech_connector.game_engine.integration import tc_hik_ui_host
from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_04 import adaptive_live_refresh_interval_ms


def test_live_refresh_applies_backpressure_to_slow_maya_samples():
    assert adaptive_live_refresh_interval_ms(8.0) == 200
    assert adaptive_live_refresh_interval_ms(450.0) == 1350
    assert adaptive_live_refresh_interval_ms(900.0) == 1500


def test_maya_rig_control_capture_uses_the_complete_target_dag_root():
    assert _dag_root_path("|hero_rig|origin_ctrl|pelvis_ctrl") == "|hero_rig"
    assert _dag_root_path("dependencyNode") == ""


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


def test_tc_conversion_preserves_maya_control_hierarchy_and_curves():
    topology = {
        "provider_id": "maya",
        "nodes": [
            {
                "native_id": "|rig|origin_ctrl_pad", "name": "origin_ctrl_pad",
                "node_type": "dag.transform", "source_type": "transform",
                "dag_parent_native_id": "", "portable": True,
            },
            {
                "native_id": "|rig|origin_ctrl_pad|origin_ctrl", "name": "origin_ctrl",
                "node_type": "dag.control", "source_type": "transform",
                "dag_parent_native_id": "|rig|origin_ctrl_pad", "portable": True,
                "attributes": {"translate": [0.0, 0.0, 0.0], "visibility": True},
            },
            {
                "native_id": "|rig|origin_ctrl_pad|origin_ctrl|origin_ctrlShape", "name": "origin_ctrlShape",
                "node_type": "control.curve", "source_type": "nurbsCurve",
                "dag_parent_native_id": "|rig|origin_ctrl_pad|origin_ctrl", "portable": True,
                "curve_paths": [[[0.0, 0.0, 0.0], [10.0, 0.0, 0.0]]],
                "display_color": [0.0, 1.0, 0.0],
            },
        ],
        "connections": [],
    }
    result = convert_scene_packets_to_tc(
        {"provider_id": "maya", "unit_linear": "cm", "up_axis": "y",
         "objects": [{"native_id": "|mesh", "name": "mesh", "type": "mesh"}]},
        rig_topology=topology,
        source_provider="maya",
        include_animation=False,
        include_materials=False,
    )
    controls = [item for item in result.scene_snapshot["objects"] if item.get("rig_control")]
    assert len(controls) == 1
    assert controls[0]["name"] == "origin_ctrl"
    assert controls[0]["display_color"] == [0.0, 1.0, 0.0]
    assert controls[0]["curve_paths"] == [[[0.0, 0.0, 0.0], [10.0, 0.0, 0.0]]]
    control_node = next(node for node in result.document.rig_graph.nodes.values()
                        if node.get("name") == "origin_ctrl")
    pad_node = next(node for node in result.document.rig_graph.nodes.values()
                    if node.get("name") == "origin_ctrl_pad")
    assert control_node["contract_node_type"] == "dag.control"
    assert control_node["dag_parent_id"] == pad_node["id"]


def test_tc_conversion_never_drops_a_control_when_curve_sampling_is_empty():
    result = convert_scene_packets_to_tc(
        {"provider_id": "maya", "unit_linear": "cm", "up_axis": "y",
         "objects": [{"native_id": "|mesh", "name": "mesh", "type": "mesh"}]},
        rig_topology={
            "provider_id": "maya",
            "nodes": [
                {
                    "native_id": "|rig|spine_ctrl", "name": "spine_ctrl",
                    "node_type": "dag.control", "source_type": "transform",
                    "dag_parent_native_id": "", "portable": True,
                    "attributes": {"worldMatrix[0]": [
                        1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 10, 20, 30, 1,
                    ]},
                },
                {
                    "native_id": "|rig|spine_ctrl|spine_ctrlShape", "name": "spine_ctrlShape",
                    "node_type": "control.curve", "source_type": "nurbsCurve",
                    "dag_parent_native_id": "|rig|spine_ctrl", "portable": True,
                    "curve_paths": [],
                },
            ],
            "connections": [],
        },
        source_provider="maya",
        include_animation=False,
        include_materials=False,
    )
    control = next(item for item in result.scene_snapshot["objects"] if item.get("rig_control"))
    assert control["name"] == "spine_ctrl"
    assert control["control_shape_fallback"] is True
    assert len(control["curve_paths"]) == 2
    assert control["bbox"] == [6.0, 16.0, 26.0, 14.0, 24.0, 34.0]


def test_legacy_converted_curve_parent_is_promoted_to_editable_control():
    graph = EditableRigGraph()
    graph.nodes = {
        "ctrl": {
            "id": "ctrl", "name": "pelvis_ctrl", "source_type": "transform",
            "contract_node_type": "dag.transform", "evaluation_mode": "local",
        },
        "shape": {
            "id": "shape", "name": "pelvis_ctrlShape", "source_type": "nurbsCurve",
            "node_type": "tc.extension.source_proxy", "dag_parent_id": "ctrl",
            "evaluation_mode": "source_proxy",
        },
    }

    assert promote_curve_parent_controls(graph) == 1
    assert graph.nodes["ctrl"]["contract_node_type"] == "dag.control"


def test_tc_create_rig_from_mapping_uses_shared_mapping_contract(monkeypatch):
    graph = EditableRigGraph()
    context = tc_hik_ui_host.bind_tc_hik_host(graph)

    class Result:
        ok = True
        message = "ok"
        data = {"modules": ["root", "pelvis"]}

        @staticmethod
        def to_dict():
            return {"ok": True, "modules": ["root", "pelvis"]}

    captured = {}

    def build(payload):
        captured.update(payload)
        return Result()

    monkeypatch.setattr(context.adapter, "_op_rig_build_full", build)
    result = tc_hik_ui_host.create_rig.create_rig_from_mapping(
        {"Reference": {"joint": "origin"}, "Hips": {"joint": "pelvis"}}, {}
    )
    assert result["ok"] is True
    assert captured["definition"]["slots"] == {"Reference": "origin", "Hips": "pelvis"}
    assert captured["options"] == {"set_t_pose": False, "ground": False}
    assert graph.metadata["hik_ui"]["mapping_build"]["body_mapping_count"] == 2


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
    monkeypatch.setattr(MayaBridge, "get_control_curve_geometry", lambda _self, **_kwargs: (True, {"shapes": []}))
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


def test_maya_capture_hydrates_all_control_shapes_in_a_separate_pass(monkeypatch):
    def snapshot(_self, **kwargs):
        if kwargs.get("include_geometry"):
            return True, {"objects": [{"native_id": "|rig|mesh", "bbox": [0, 0, 0, 1, 1, 1]}]}
        return True, {"objects": [{"native_id": "|rig|mesh"}], "structure_revision": 1}

    topology = {
        "nodes": [
            {"native_id": "|rig|ctrl", "name": "ctrl", "node_type": "dag.control",
             "source_type": "transform", "dag_parent_native_id": "", "portable": True},
            {"native_id": "|rig|ctrl|ctrlShape", "name": "ctrlShape", "node_type": "control.curve",
             "source_type": "nurbsCurve", "dag_parent_native_id": "|rig|ctrl", "portable": True,
             "curve_paths": []},
        ],
        "connections": [],
    }
    monkeypatch.setattr(MayaBridge, "get_scene_snapshot", snapshot)
    monkeypatch.setattr(MayaBridge, "get_rig_topology", lambda _self, **_kwargs: (True, topology))
    monkeypatch.setattr(
        MayaBridge,
        "get_control_curve_geometry",
        lambda _self, **_kwargs: (True, {"shapes": [{
            "native_id": "|rig|ctrl|ctrlShape", "parent_native_id": "|rig|ctrl",
            "curve_paths": [[[0, 0, 0], [1, 0, 0]]], "display_color": [1, 0, 0],
        }]}),
    )
    monkeypatch.setattr(
        MayaBridge, "get_deformation_binding",
        lambda _self, **_kwargs: (True, {"provider_id": "maya", "skeletons": [], "meshes": []}),
    )
    scene, captured_topology, _binding, issues = capture_maya_scene(7001)
    shape = next(node for node in captured_topology["nodes"] if node["node_type"] == "control.curve")
    assert shape["curve_paths"] == [[[0, 0, 0], [1, 0, 0]]]
    assert shape["display_color"] == [1, 0, 0]
    assert scene["capture_chunks"]["control_shapes"] == 1
    assert not issues
