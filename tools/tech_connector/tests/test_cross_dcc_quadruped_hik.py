from __future__ import annotations

from tech_connector.game_engine.integration import tc_hik_ui_host
from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph
from unreal_tools.retargeting import QUADRUPED_IK_RIG_SCHEMA, quadruped_ik_rig_spec


def _translation(x: float, y: float, z: float) -> list[float]:
    return [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        x, y, z, 1.0,
    ]


def _quadruped_graph() -> EditableRigGraph:
    graph = EditableRigGraph()

    def add(name, parent, position, role, side=""):
        graph.add_joint(name, parent_id=parent, joint_id=name, local_matrix=_translation(*position))
        attrs = graph.nodes[name].setdefault("attributes", {})
        attrs.update({"tcQuadrupedRole": role, "tcQuadrupedSide": side})
        return name

    add("origin", "", (0, 0, 0), "origin")
    add("pelvis", "origin", (0, 10, 0), "pelvis")
    graph.nodes["pelvis"]["attributes"].update({
        "tcRigTemplateSchema": "tech_connector.quadruped_rig.v1",
        "tcRigTemplateType": "quadruped",
    })
    add("spine1", "pelvis", (0, 2, 0), "spine")
    add("neck", "spine1", (0, 2, 0), "neck")
    add("head", "neck", (0, 1, 0), "head")
    for side, sign in (("l", 1.0), ("r", -1.0)):
        add(f"{side}_clavicle", "spine1", (sign, 0, 0), "clavicle", side)
        parent = f"{side}_clavicle"
        for name, role, offset in (
            ("shoulder", "front_shoulder", (sign, -1, 0)),
            ("elbow", "front_elbow", (0, -2, 0.4)),
            ("carpus", "front_carpus", (0, -2, -0.4)),
            ("paw", "front_paw", (0, -1, 0.5)),
        ):
            joint = add(f"{side}_{name}", parent, offset, role, side)
            parent = joint
        parent = "pelvis"
        for name, role, offset in (
            ("hip", "hind_hip", (sign, -1, 0)),
            ("stifle", "hind_stifle", (0, -2, 0.5)),
            ("hock", "hind_hock", (0, -2, -0.5)),
            ("paw", "hind_paw", (0, -1, 0.5)),
        ):
            joint = add(f"hind_{side}_{name}", parent, offset, role, side)
            parent = joint
    return graph


def test_hik_host_detects_and_builds_quadruped_without_maya():
    graph = _quadruped_graph()
    tc_hik_ui_host.bind_tc_hik_host(graph)

    detection = tc_hik_ui_host.setup_hik.detect_scene_skeleton()
    mapping = tc_hik_ui_host.setup_hik.quadruped_mapping()
    assert detection["skeleton_type"] == "quadruped"
    assert set(mapping["hik_slots"]).issuperset({
        "LeftArm", "RightArm", "LeftUpLeg", "RightUpLeg", "Hips"
    })

    result = tc_hik_ui_host.create_rig.build_quadruped_rig()
    assert result["ok"] is True
    assert set(result["built_modules"]).issuperset({
        "front_l_limb", "front_r_limb", "hind_l_limb", "hind_r_limb"
    })
    assert graph.metadata["hik_ui"]["character_type"] == "quadruped"
    assert "pose_result" not in result


def test_cross_dcc_name_topology_detects_quadruped_without_custom_attributes():
    graph = _quadruped_graph()
    for node in graph.nodes.values():
        attributes = node.get("attributes") or {}
        for key in (
            "tcQuadrupedRole", "tcQuadrupedSide",
            "tcRigTemplateSchema", "tcRigTemplateType",
        ):
            attributes.pop(key, None)
    tc_hik_ui_host.bind_tc_hik_host(graph)
    detection = tc_hik_ui_host.setup_hik.detect_scene_skeleton()
    assert detection["skeleton_type"] == "quadruped"
    assert detection["missing_quadruped_roles"] == []


def test_quadruped_hik_t_pose_is_explicit_and_unreal_spec_has_four_limbs():
    graph = _quadruped_graph()
    tc_hik_ui_host.bind_tc_hik_host(graph)
    mapping = tc_hik_ui_host.setup_hik.quadruped_mapping()

    pose = tc_hik_ui_host.setup_hik.set_quadruped_t_pose(mapping)
    assert pose["data"]["purpose"] == "humanik_characterization"
    assert pose["data"]["applied_during_rig_build"] is False

    spec = quadruped_ik_rig_spec(mapping)
    assert spec["schema"] == QUADRUPED_IK_RIG_SCHEMA
    assert spec["retarget_root"] == "pelvis"
    assert set(spec["required_chain_names"]) == {
        "FrontLeg_L", "FrontLeg_R", "HindLeg_L", "HindLeg_R"
    }
    assert set(spec["required_chain_names"]).issubset({row["name"] for row in spec["chains"]})


def test_quadruped_hik_ui_mapping_prefers_artist_slot_assignments():
    from maya_tools.Rigging.mocap.hik_ui import HIKDefinitionUI

    ui = HIKDefinitionUI.__new__(HIKDefinitionUI)
    ui.quadruped_mapping = {
        "skeleton_type": "quadruped",
        "hik_slots": {"LeftArm": "auto_detected_left_arm"},
        "torso": {"pelvis": "pelvis_joint"},
    }
    ui.default_map = {
        "LeftArm": {"joint": "auto_detected_left_arm"},
        "RightArm": {"joint": "auto_detected_right_arm"},
    }
    ui.fields = {
        "LeftArm": "artist_left_arm",
        "RightArm": "artist_right_arm",
    }

    mapping = ui._quadruped_mapping_values_from_ui()

    assert mapping["mapping_source"] == "user_defined_hik_ui"
    assert mapping["hik_slots"] == {
        "LeftArm": "artist_left_arm",
        "RightArm": "artist_right_arm",
    }
    assert mapping["torso"] == {"pelvis": "pelvis_joint"}
