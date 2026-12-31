from __future__ import annotations

import json
import math
import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from tech_connector.game_engine.authoring.tc_rig_template_service import (
    DEFAULT_TC_BIPED_TEMPLATE,
    DEFAULT_TC_QUADRUPED_TEMPLATE,
    default_character_template,
)
from tech_connector.services.dcc.federated_scene_service import EditableRigGraph, IDENTITY_MATRIX
from tech_connector.services.dcc.rig_evaluation_service import rig_runtime_capabilities
from tech_connector.services.dcc.rig_evaluation_service import evaluate_rig_graph
from tech_connector.services.dcc.rigging_workspace_service import (
    CharacterDefinition,
    REQUIRED_BODY_SLOTS,
    validate_character_definition,
)
from tech_connector.services.dcc.tc_hik_ui_host import (
    bind_tc_hik_host,
    create_rig,
    rig_template,
    setup_hik,
    skinning_utils,
)


def _matrix(x: float, y: float, z: float) -> list[float]:
    value = list(IDENTITY_MATRIX)
    value[12:15] = [x, y, z]
    return value


def _humanoid_graph() -> EditableRigGraph:
    graph = EditableRigGraph()

    def add(name: str, parent: str = "", position=(0.0, 0.0, 0.0)) -> str:
        return graph.add_joint(
            name, parent_id=parent, joint_id=name, local_matrix=_matrix(*position)
        )

    root = add("root")
    hips = add("pelvis", root, (0, 10, 0))
    spine = add("spine_01", hips, (0, 4, 0))
    neck = add("neck_01", spine, (0, 6, 0))
    add("head", neck, (0, 3, 0))
    for side, sign in (("l", 1), ("r", -1)):
        shoulder = add(f"{side}_clavicle", spine, (sign * 2, 3, 0))
        arm = add(f"{side}_upperarm", shoulder, (sign * 4, 0, 0))
        forearm = add(f"{side}_forearm", arm, (sign * 5, 0, 0))
        add(f"{side}_hand", forearm, (sign * 4, 0, 0))
        thigh = add(f"{side}_thigh", hips, (sign * 2, -4, 0))
        knee = add(f"{side}_knee", thigh, (0, -6, 0))
        ankle = add(f"{side}_ankle", knee, (0, -6, 1))
        add(f"{side}_ball", ankle, (0, -1, 2))
    add("l_brow1", "head", (1, 1, 1))
    add("r_brow1", "head", (-1, 1, 1))
    graph.add_node("source_mesh", "dag.mesh", node_id="source_mesh")
    graph.add_node("target_mesh", "dag.mesh", node_id="target_mesh")
    return graph


def _body_map(graph: EditableRigGraph) -> dict:
    return setup_hik.guess_joint_map_from_root("root", setup_hik.DEFAULT_JOINT_MAP)


def _close_window(window) -> None:
    assert window.close()
    QCoreApplication.sendPostedEvents(window, QEvent.DeferredDelete)
    assert not isValid(window)


def test_native_hik_reuses_hidden_dialog_and_retires_replaced_rig() -> None:
    from maya_tools.Rigging.mocap import hik_ui
    from tech_connector.services.dcc import tc_hik_ui_host as host

    app = QApplication.instance() or QApplication([])
    owner = QWidget()
    first_graph, second_graph = EditableRigGraph(), EditableRigGraph()
    first = hik_ui.launch_hik_ui(owner, graph=first_graph, selection_provider=lambda: ["first"])
    first_context = host._ctx()
    first.hide()
    assert not first._initial_refresh.isActive()
    assert first_context.selection() == ["first"]
    first.show()
    assert first._initial_refresh.isActive()
    with patch.object(first, "close", return_value=False):
        assert hik_ui.launch_hik_ui(owner, graph=second_graph) is first
        assert host._ctx() is first_context

    second = hik_ui.launch_hik_ui(owner, graph=second_graph)
    assert not first._initial_refresh.isActive()
    QCoreApplication.sendPostedEvents(first, QEvent.DeferredDelete)
    assert not isValid(first)
    assert first_context.selection_provider is None
    assert hik_ui.hik_ui_instance is second and second.isVisible()
    assert host._ctx().graph is second_graph
    # Closing the viewer can destroy its owned window without a dialog close.
    owner.deleteLater()
    QCoreApplication.sendPostedEvents(owner, QEvent.DeferredDelete)
    assert not isValid(second)
    assert hik_ui.hik_ui_instance is None and host._context is None
    assert app is QApplication.instance()


def test_literal_ui_previews_fits_and_rejects_unrelated_joints() -> None:
    from PySide6.QtWidgets import QPushButton
    from maya_tools.Rigging.mocap.hik_ui import launch_hik_ui
    from tech_connector.game_engine.authoring.procedural_mesh_service import (
        create_uv_sphere_mesh, mesh_to_data, transform_mesh,
    )

    graph = EditableRigGraph()
    parent = ""
    for name in ("base", "hips", "spine", "neck"):
        parent = graph.add_joint(name, parent_id=parent, joint_id=name, local_matrix=_matrix(0, 1, 0))
    graph.add_joint("other", joint_id="other")
    mesh = transform_mesh(create_uv_sphere_mesh(3, 24, 12), translation=(1, 2, 0))
    graph.add_node("body", "dag.mesh", node_id="body", attributes=mesh_to_data(mesh))
    graph.add_node("prop", "dag.mesh", node_id="prop")
    selection, undo, refresh = ["body", "hips"], [], []
    app = QApplication.instance() or QApplication([])
    window = launch_hik_ui(graph=graph, selection_provider=lambda: selection,
                           undo_callback=undo.append, refresh_callback=lambda: refresh.append(True))
    try:
        window.fields.update(Reference="base", Hips="hips", Spine="spine", Neck="neck")
        buttons = {b.text(): b for b in window.findChildren(QPushButton)}
        before = graph.evaluate_local().world_matrices
        preview = buttons["Preview Joint Placement"]
        assert preview.isEnabled()
        with patch.object(window, "_notify_operation") as notify:
            preview.click()
            assert "Hips" in notify.call_args.args[1]
            assert graph.evaluate_local().world_matrices == before
            assert not undo and not refresh
            buttons["Fit Mapped Skeleton"].click()
            after = graph.evaluate_local().world_matrices
            assert abs(after["hips"][12] - 1) < 1e-5
            assert all(after[n] == before[n] for n in ("base", "neck", "other"))
            assert len(undo) == len(refresh) == 1
            for invalid in (["body", "other"], ["prop", "body"], ["hips"], ["body", "stale"]):
                selection[:] = invalid
                buttons["Fit Mapped Skeleton"].click()
                assert notify.call_args.args[2] == "error"
            selection[:] = ["body"]
            window.fields["Neck"] = "other"
            buttons["Fit Mapped Skeleton"].click()
            assert notify.call_args.args[2] == "error"
            assert graph.evaluate_local().world_matrices == after
            assert len(undo) == len(refresh) == 1
    finally:
        _close_window(window)


def test_native_definition_round_trip_and_partial_legacy_load(tmp_path) -> None:
    from maya_tools.Rigging.mocap.hik_ui import launch_hik_ui

    graph = _humanoid_graph()
    app = QApplication.instance() or QApplication([])
    window = launch_hik_ui(graph=graph)
    filename = tmp_path / "definition.json"
    try:
        brow = window.face_lists[("LeftBrow", "joints")]
        window._update_list_widget(brow, ["l_brow1"])
        window.fields.update(Reference="root", Hips="pelvis", Neck="neck_01")
        index = window.default_map["Hips"]["index"]
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(filename), "")):
            window.save_definition()
        window.fields["Hips"] = ""
        brow.clear()
        with patch("PySide6.QtWidgets.QFileDialog.getOpenFileName", return_value=(str(filename), "")):
            window.load_definition()
            assert window.fields["Hips"] == "pelvis"
            assert window._mapping_values_from_ui()[1]["LeftBrow"]["joints"] == ["l_brow1"]
            filename.write_text(json.dumps({"Hips": {"index": 555, "joint": "spine_01"}}))
            window.load_definition()
            assert window.fields["Hips"] == "spine_01"
            assert window.default_map["Hips"]["index"] == index
            assert window.fields["Neck"] == "neck_01"
            filename.write_text(json.dumps({"Hips": {"joint": "pelvis"}, "Head": {"joint": 42}}))
            with patch.object(window, "_notify_operation") as notify:
                window.load_definition()
                assert notify.call_args.args[2] == "error"
            assert window.fields["Hips"] == "spine_01"
    finally:
        _close_window(window)


def test_native_full_build_and_character_use_current_assignments() -> None:
    from maya_tools.Rigging.mocap.hik_ui import launch_hik_ui

    graph = _humanoid_graph()
    graph.add_joint("second", joint_id="second")
    graph.add_joint("pelvis", joint_id="aaa_pelvis", parent_id="second")
    app = QApplication.instance() or QApplication([])
    undo = []
    window = launch_hik_ui(graph=graph, undo_callback=undo.append)
    try:
        window.fields["Reference"] = "root"
        assert window.create_rig_mapping()
        assert window.fields["Hips"] == "pelvis"
        assert window.fields["Reference"] == "root"
        window.char_name.setText("Actor")
        window.create_hik_character()
        definition = graph.metadata["hik_ui"]["character_definition"]
        assert definition["name"] == "Actor"
        assert definition["slots"]["Hips"] == "pelvis"
        assert definition["reference_pose"]["pelvis"] == graph.evaluate_local().world_matrices["pelvis"]
        built = window.build_full_rig()
        assert built["ok"] and "left_arm" in built["data"]["modules"]
        assert graph.constraints and graph.metadata["rig_mapping_identity"]
        assert graph.metadata["hik_ui"]["character_definition"]["slots"]["Hips"] == "pelvis"
        assert len(undo) == 2
    finally:
        _close_window(window)


def test_literal_hik_ui_builds_tc_modules_and_automatic_spaces() -> None:
    from maya_tools.Rigging.mocap.hik_ui import launch_hik_ui

    graph = _humanoid_graph()
    bind_tc_hik_host(graph)
    app = QApplication.instance() or QApplication([])
    window = launch_hik_ui(graph=graph, selection_provider=lambda: ["root"])
    assert window.quadruped_template_path_field.isEnabled()
    assert window.quadruped_template_path_field.text() == DEFAULT_TC_QUADRUPED_TEMPLATE
    mapping = window.guess_joint_map_from_root("root")
    for slot, row in mapping.items():
        if row.get("joint"):
            window.fields[slot] = row["joint"]

    for module in ("Root / Origin", "Pelvis & Hips", "Spine", "Left Arm", "Left Leg"):
        window.create_body_module_setup(module, silent=True)
    # Silent builds refresh the limb spaces once after the last module.
    window._refresh_limb_spaces()

    assert window.host_mode == "tech_connector"
    assert [window.tabs.tabText(i) for i in range(window.tabs.count())] == [
        "Human IK", "Rigging", "Skinning", "Mesh", "Facial FACS",
    ]
    assert "left_arm_ik_solver" in graph.constraints
    assert "left_leg_ik_solver" in graph.constraints
    assert any(
        (item.get("settings") or {}).get("auto_space_switch") == "left_arm"
        for item in graph.constraints.values()
    )
    assert "dag.control" not in rig_runtime_capabilities(graph)["unsupported_local_node_types"]
    _close_window(window)
    app.processEvents()


def test_side_specific_face_modules_remove_independently() -> None:
    graph = _humanoid_graph()
    bind_tc_hik_host(graph)
    face = setup_hik.DEFAULT_FACE_JOINT_MAP.copy()
    face["LeftBrow"] = {"index": 0, "joints": ["l_brow1"]}
    face["RightBrow"] = {"index": 1, "joints": ["r_brow1"]}

    create_rig.rig_brows_module("l", face)
    create_rig.rig_brows_module("r", face)
    assert any((node.get("attributes") or {}).get("rig_module") == "l_brows" for node in graph.nodes.values())
    assert any((node.get("attributes") or {}).get("rig_module") == "r_brows" for node in graph.nodes.values())

    create_rig.remove_brows_module("l", face)
    assert not any((node.get("attributes") or {}).get("rig_module") == "l_brows" for node in graph.nodes.values())
    assert any((node.get("attributes") or {}).get("rig_module") == "r_brows" for node in graph.nodes.values())


def test_surface_rig_accepts_the_literal_ui_signature() -> None:
    graph = _humanoid_graph()
    bind_tc_hik_host(graph)
    result = create_rig.setup_surface_rig_with_drivers(
        joint_list=["spine_01", "neck_01"],
        loft_name="neck_ribbon",
        offset=0.75,
        driver_follicle_indices=[0, 1],
        side="c",
        region="neck",
    )
    assert result["ok"]
    assert len(result["created_ids"]) == 2


def test_tc_ribbon_uses_lengthwise_uvs_and_continuous_transport_frames() -> None:
    graph = EditableRigGraph()
    first = graph.add_joint("surface_01", joint_id="surface_01", local_matrix=_matrix(0, 0, 0))
    second = graph.add_joint("surface_02", parent_id=first, joint_id="surface_02", local_matrix=_matrix(0, 10, 0))
    third = graph.add_joint("surface_03", parent_id=second, joint_id="surface_03", local_matrix=_matrix(2, 10, 1))
    bind_tc_hik_host(graph)

    result = create_rig.setup_surface_rig_with_drivers(
        joint_list=[first, second, third], loft_name="stable_surface", offset=1.5,
    )
    settings = [graph.constraints[item]["settings"] for item in result["created_ids"]]
    assert [row["u"] for row in settings] == [0.5, 0.5, 0.5]
    assert [row["v"] for row in settings] == [0.0, 0.5, 1.0]
    assert all(row["frame_method"] == "parallel_transport" for row in settings)

    grid = settings[0]["control_grid"]
    width_vectors = [
        [row[1][axis] - row[0][axis] for axis in range(3)]
        for row in grid
    ]
    assert all(
        sum(first[axis] * second[axis] for axis in range(3)) > 0.0
        for first, second in zip(width_vectors, width_vectors[1:])
    )
    evaluated = evaluate_rig_graph(graph)
    assert evaluated.errors == []
    first_aim = evaluated.world_matrices[first][:3]
    assert abs(first_aim[1]) > 0.99


def test_default_biped_uses_studio_when_available_and_packaged_when_missing(tmp_path, monkeypatch) -> None:
    from tech_connector.game_engine.authoring import studio_biped

    graph = EditableRigGraph()
    bind_tc_hik_host(graph)
    studio = default_character_template() != DEFAULT_TC_BIPED_TEMPLATE
    result = rig_template.load_biped_rig_template(namespace="Default")
    assert result["joint_map"]["Hips"]["joint"] == ("Default:pelvis" if studio else "Default:tc_hips")

    monkeypatch.setattr(studio_biped, "DEFAULT_STUDIO_BIPED_TEMPLATE", str(tmp_path / "missing.ma"))
    fallback = rig_template.load_biped_rig_template(namespace="Fallback")
    assert fallback["joint_map"]["Hips"]["joint"] == "Fallback:tc_hips"


def test_packaged_tc_biped_template_loads_complete_hik_skeleton_with_namespace() -> None:
    graph = EditableRigGraph()
    checkpoints = []
    bind_tc_hik_host(graph, undo_callback=checkpoints.append)

    result = rig_template.load_biped_rig_template(template_path=DEFAULT_TC_BIPED_TEMPLATE, namespace="Hero")
    mapped = {
        slot: row["joint"] for slot, row in result["joint_map"].items() if row.get("joint")
    }
    definition = CharacterDefinition("Hero", slots=mapped)
    validation = validate_character_definition(definition, _scene_joint_rows(graph))

    assert set(REQUIRED_BODY_SLOTS) <= set(mapped)
    assert validation.ok, validation.to_dict()
    assert result["new_node_count"] >= 100
    assert result["finger_joint_count"] == 48
    assert result["roll_joint_count"] == 8
    assert mapped["Reference"] == "Hero:tc_root"
    assert result["face_map"]["TongueChain"]["joints"][-1] == "Hero:tc_tongue_03"
    assert checkpoints == ["Load TC biped skeleton template"]
    assert graph.metadata["rig_templates"][0]["template_id"] == "tc_biped_v1"

    second = rig_template.load_biped_rig_template(template_path=DEFAULT_TC_BIPED_TEMPLATE, namespace="Background")
    assert second["joint_map"]["Hips"]["joint"] == "Background:tc_hips"


def test_literal_ui_loads_tc_template_and_populates_mapping_fields() -> None:
    from maya_tools.Rigging.mocap.hik_ui import launch_hik_ui

    graph = EditableRigGraph()
    app = QApplication.instance() or QApplication([])
    window = launch_hik_ui(graph=graph, selection_provider=lambda: [])
    assert window.rig_template_path_field.text() == default_character_template()
    window.rig_template_path_field.setText(DEFAULT_TC_BIPED_TEMPLATE)
    window.rig_template_namespace_field.setText("UIHero")
    with patch("PySide6.QtWidgets.QMessageBox.information", return_value=0), patch(
        "PySide6.QtWidgets.QMessageBox.critical", return_value=0
    ):
        result = window.load_biped_rig_template(reference=False)

    assert result["template_id"] == "tc_biped_v1"
    assert window.fields["Hips"] == "UIHero:tc_hips"
    assert window.default_face_map["LeftBrow"]["joints"][0] == "UIHero:tc_l_brow_01"
    assert window.rig_template_path_field.text().endswith("tc_biped_v1.tcrig.json")
    window.create_hik_character()
    artist = graph.add_node("Other", "dag.control", node_id="other", attributes={"rig_module": "fingers"})
    original = set(graph.nodes)
    bind = graph.evaluate_local().world_matrices
    result = window.build_full_rig()
    assert result["data"]["max_bind_matrix_error"] < 1e-8
    evaluated = graph.evaluate_local()
    assert evaluated.ok, evaluated.errors
    assert max(math.dist(bind[key], evaluated.world_matrices[key]) for key in graph.joints) < 1e-8
    assert result["ok"] and len(result["data"]["modules"]) == 11
    assert all(f"face_TongueChain{i}_ctrl" in graph.nodes for i in (1, 2, 3))
    counts = len(graph.nodes), len(graph.constraints)
    assert counts[1] and not graph.validate()
    shape = [[1.0, 2.0, 3.0]]
    graph.nodes["root_Reference_ctrl"]["attributes"]["control_cv_positions"] = shape
    before = json.dumps(graph.to_dict(), sort_keys=True)
    assert window.build_full_rig()["data"]["reused"]
    assert json.dumps(graph.to_dict(), sort_keys=True) == before
    saved = EditableRigGraph.from_dict(json.loads(before))
    body, face = window._mapping_values_from_ui()
    window.remove_full_rig()
    assert set(graph.nodes) == original and not graph.constraints and not graph.validate()
    assert artist in graph.nodes and "rig_mapping_identity" not in graph.metadata
    assert create_rig.remove_full_rig(body, face) == 0
    assert artist in graph.nodes
    assert window.build_full_rig()["ok"]
    assert counts == (len(graph.nodes), len(graph.constraints))
    assert max(math.dist(bind[key], values) for key, values in graph.evaluate_local().world_matrices.items()
               if key in graph.joints) < 1e-8
    assert graph.nodes["root_Reference_ctrl"]["attributes"]["control_cv_positions"] == shape
    _close_window(window)
    app.processEvents()

    bind_tc_hik_host(saved)
    assert create_rig.create_rig_from_mapping(body, face)["data"]["reused"]
    assert max(math.dist(bind[key], values) for key, values in saved.evaluate_local().world_matrices.items()
               if key in saved.joints) < 1e-8
    assert create_rig.remove_full_rig(body, face)
    assert set(saved.nodes) == original and not saved.constraints
    assert not saved.validate()


def test_quadruped_build_checks_every_leg_before_commit_and_preserves_paw_contacts():
    graph = EditableRigGraph()
    undo = []
    bind_tc_hik_host(graph, undo_callback=undo.append)
    rig_template.load_quadruped_rig_template(template_path=DEFAULT_TC_QUADRUPED_TEMPLATE, namespace="Test")
    plan = setup_hik.quadruped_module_plan()
    rest = graph.evaluate_local().world_matrices
    original = json.dumps(graph.to_dict(), sort_keys=True)
    invalid = json.loads(json.dumps(plan))
    invalid["modules"][-1]["joints"][-1] = "missing"
    with pytest.raises(ValueError, match="missing"):
        create_rig.build_quadruped_rig(plan=invalid)
    assert len(undo) == 1 and original == json.dumps(graph.to_dict(), sort_keys=True)
    result = create_rig.build_quadruped_rig(plan=plan)
    assert result["control_count"] == 24 and len(result["built_modules"]) == 4
    assert len(undo) == 2
    built = graph.evaluate_local()
    assert built.ok and max(math.dist(rest[n], built.world_matrices[n]) for n in graph.joints) < 1e-8
    for module in plan["modules"]:
        foot = module["id"] + "_foot_ctrl"
        paw = module["joints"][-1]
        matrix = graph.nodes[foot]["attributes"]["matrix"]
        matrix[13] += 0.5
        graph.mark_node_dirty(foot)
        result_pose = graph.evaluate_local()
        assert result_pose.ok, result_pose.errors
        worlds = result_pose.world_matrices
        assert math.dist(worlds[paw][12:15], worlds[foot][12:15]) < 1e-7
        for start, end in zip(module["joints"], module["joints"][1:]):
            assert math.dist(worlds[start][12:15], worlds[end][12:15]) == pytest.approx(
                math.dist(rest[start][12:15], rest[end][12:15]), abs=1e-7
            )
        matrix[13] -= 0.5
        graph.mark_node_dirty(foot)
    assert create_rig.build_quadruped_rig()["reused_modules"] == result["built_modules"]
    assert len(undo) == 2
    create_rig.remove_quadruped_modules(result["built_modules"])
    assert len(undo) == 3 and not graph.constraints and set(graph.nodes) == set(rest)
    assert not graph.validate()


def test_rotated_bind_pose_and_motion_propagate_through_the_correct_branches():
    graph = EditableRigGraph()
    bind_tc_hik_host(graph)
    template = rig_template.load_biped_rig_template(template_path=DEFAULT_TC_BIPED_TEMPLATE, namespace="Rotate")
    for node, rotation in (("tc_root", [20, -25, 50]), ("tc_l_forearm", [7, 0, 0]),
                           ("tc_l_forearm_roll", [10, 8, 15])):
        key = "Rotate:" + node
        graph.nodes[key]["attributes"]["rotate"] = rotation
        graph.mark_node_dirty(key)
    rest = graph.evaluate_local().world_matrices
    result = create_rig.create_rig_from_mapping(template["joint_map"], template["face_map"])
    assert result["data"]["max_bind_matrix_error"] < 1e-8

    def move(control):
        attrs = graph.nodes[control]["attributes"]
        baseline = list(attrs["matrix"])
        attrs["matrix"][12] -= 2
        graph.mark_node_dirty(control)
        evaluated = graph.evaluate_local()
        assert evaluated.ok, evaluated.errors
        attrs["matrix"] = baseline
        graph.mark_node_dirty(control)
        return {key: math.dist(rest[key][12:15], evaluated.world_matrices[key][12:15])
                for key in graph.joints}

    distances = move("root_Reference_ctrl")
    assert all(abs(distance - 2.0) < 1e-7 for distance in distances.values())
    distances = move("head_Head_ctrl")
    assert distances["Rotate:tc_l_eye"] == pytest.approx(2)
    assert distances["Rotate:tc_l_hand"] < 1e-7
    distances = move("fingers_LeftHandIndex1_ctrl")
    assert distances["Rotate:tc_l_index_04"] == pytest.approx(2)
    assert distances["Rotate:tc_l_middle_01"] < 1e-7
    assert distances["Rotate:tc_r_index_01"] < 1e-7
    distances = move("left_arm_ik_ctrl")
    assert distances["Rotate:tc_l_hand"] == pytest.approx(2)
    assert distances["Rotate:tc_l_thumb_04"] == pytest.approx(2)
    assert distances["Rotate:tc_r_hand"] < 1e-7
    restored = graph.evaluate_local().world_matrices
    assert max(math.dist(rest[key], restored[key]) for key in graph.joints) < 1e-8


def test_mapping_build_failures_do_not_touch_existing_controls_or_animation():
    from tech_connector.game_engine.authoring.tc_animation_take_service import create_take, set_keyframe
    from tech_connector.game_engine.authoring.tc_rigging_host_adapter import TCRiggingHostAdapter

    graph = _humanoid_graph()
    undo = []
    bind_tc_hik_host(graph, undo_callback=undo.append)
    body = _body_map(graph)
    before = json.dumps(graph.to_dict(), sort_keys=True)
    build = TCRiggingHostAdapter._build_module

    def interrupt(adapter, module, *args):
        result = build(adapter, module, *args)
        if module == "left_arm":
            raise RuntimeError("interrupted")
        return result

    with patch.object(TCRiggingHostAdapter, "_build_module", interrupt), pytest.raises(RuntimeError, match="interrupted"):
        create_rig.create_rig_from_mapping(body, {})
    assert not undo and json.dumps(graph.to_dict(), sort_keys=True) == before

    def disturb(adapter, module, *args):
        result = build(adapter, module, *args)
        if module == "pelvis":
            adapter.graph.nodes["pelvis_Hips_ctrl"]["attributes"]["matrix"][13] += 10
        return result

    with patch.object(TCRiggingHostAdapter, "_build_module", disturb), pytest.raises(ValueError, match="bind pose"):
        create_rig.create_rig_from_mapping(body, {})
    assert not undo and json.dumps(graph.to_dict(), sort_keys=True) == before
    artist = graph.add_node("Artist", "dag.control", node_id="left_arm_ik_ctrl")
    with pytest.raises(ValueError, match="would be replaced"):
        create_rig.create_rig_from_mapping(body, {})
    assert graph.nodes[artist]["name"] == "Artist" and not graph.constraints and not undo
    del graph.nodes[artist]
    assert create_rig.create_rig_from_mapping(body, {})["ok"]
    with pytest.raises(ValueError, match="Reference"):
        create_rig.remove_full_rig({"Reference": "other"})
    take = create_take(graph, "Animation")
    set_keyframe(graph, take, "left_arm_ik_ctrl", "translateX", 1, 2.0)
    before = json.dumps(graph.to_dict(), sort_keys=True)
    with pytest.raises(ValueError, match="animation"):
        create_rig.remove_full_rig(body)
    assert len(undo) == 1 and json.dumps(graph.to_dict(), sort_keys=True) == before


def test_empty_hik_scene_reports_missing_skeleton_without_a_build():
    from maya_tools.Rigging.mocap.hik_ui import launch_hik_ui

    app = QApplication.instance() or QApplication([])
    graph = EditableRigGraph()
    window = launch_hik_ui(graph=graph)
    try:
        with patch.object(window, "_notify_operation") as notice:
            assert not window.create_rig_mapping()
            assert not window.build_full_rig()
            assert "Reference" in notice.call_args.args[1]
        assert not graph.nodes and "mapping_build" not in graph.metadata["hik_ui"]
    finally:
        _close_window(window)


def test_literal_ui_surface_action_builds_stable_ribbon() -> None:
    from maya_tools.Rigging.mocap.hik_ui import launch_hik_ui

    graph = EditableRigGraph()
    first = graph.add_joint("curve_01", joint_id="curve_01", local_matrix=_matrix(0, 0, 0))
    second = graph.add_joint("curve_02", parent_id=first, joint_id="curve_02", local_matrix=_matrix(0, 8, 0))
    third = graph.add_joint("curve_03", parent_id=second, joint_id="curve_03", local_matrix=_matrix(2, 8, 1))
    app = QApplication.instance() or QApplication([])
    window = launch_hik_ui(graph=graph, selection_provider=lambda: [first, second, third])
    window.surf_name_field.setText("ui_stable_ribbon")
    window.surf_indices_field.setText("0, 1, 2")
    window.create_surface_rig_with_drivers()

    ribbons = [item for item in graph.constraints.values() if item.get("type") == "ribbon"]
    assert len(ribbons) == 3
    assert all((item.get("settings") or {}).get("frame_method") == "parallel_transport" for item in ribbons)
    _close_window(window)
    app.processEvents()


def _scene_joint_rows(graph: EditableRigGraph) -> list[dict]:
    from tech_connector.services.dcc.tc_rigging_host_adapter import TCRiggingHostAdapter

    return TCRiggingHostAdapter(graph).scene_joints()


def test_tc_skin_weights_export_import_and_transfer(tmp_path) -> None:
    graph = _humanoid_graph()
    selection = ["source_mesh"]
    bind_tc_hik_host(graph, selection_provider=lambda: list(selection))
    skin_id = graph.add_skin("source_mesh", ["pelvis", "spine_01"], skin_id="source_skin")
    graph.set_vertex_weights(skin_id, 0, {"pelvis": 0.75, "spine_01": 0.25})

    exported = skinning_utils.export_skin_weights(["source_mesh"], str(tmp_path))
    assert len(exported) == 1
    graph.skins.clear()
    assert skinning_utils.import_skin_weights(["source_mesh"], str(tmp_path)) == ["source_skin"]

    selection[:] = ["source_mesh", "target_mesh"]
    result = skinning_utils.transfer_skin_weights_from_selection()
    assert result["skinCluster"] == "target_mesh_skin"
    assert graph.skins["target_mesh_skin"]["weight_overrides"]["0"]["pelvis"] == 0.75


def test_removing_module_removes_owned_control_constraints() -> None:
    graph = _humanoid_graph()
    bind_tc_hik_host(graph)
    body = _body_map(graph)
    create_rig.rig_arm_module("l", body)
    create_rig.create_arm_space_switches("l", body)
    create_rig.remove_arm_module("l", body)

    assert not any((node.get("attributes") or {}).get("rig_module") == "left_arm" for node in graph.nodes.values())
    assert not any((item.get("settings") or {}).get("rig_module") == "left_arm" for item in graph.constraints.values())


def test_tc_ui_metadata_and_control_shapes_survive_rebinding_and_scene_round_trip() -> None:
    graph = _humanoid_graph()
    bind_tc_hik_host(graph)
    create_rig.save_module_metadata("Spine", {"built": True, "parent": "root"})
    create_rig.hik_map_to_rig_args(_body_map(graph), setup_hik.DEFAULT_FACE_JOINT_MAP)
    graph.nodes["root"].setdefault("attributes", {})["control_cv_positions"] = [[1.0, 2.0, 3.0]]
    create_rig.store_all_control_cv_positions()

    restored_graph = EditableRigGraph.from_dict(graph.to_dict())
    bind_tc_hik_host(restored_graph)
    assert create_rig.load_module_metadata("Spine")["built"] is True
    assert restored_graph.metadata["hik_ui"]["character_definition"]["slots"]["Hips"] == "pelvis"
    assert create_rig.restore_all_control_cv_positions() == 1
    assert restored_graph.nodes["root"]["attributes"]["control_cv_positions"] == [[1.0, 2.0, 3.0]]


def test_unwrapped_tc_rig_actions_create_viewer_undo_checkpoints() -> None:
    graph = _humanoid_graph()
    checkpoints = []
    bind_tc_hik_host(graph, undo_callback=checkpoints.append)

    create_rig.create_joint_controls(["head"])
    create_rig.create_space_switch("head_ctrl", ["root"], constraint_type="orient")

    assert checkpoints == ["Create joint controls", "Create space switch"]
