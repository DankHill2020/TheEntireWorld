from maya_tools.Rigging import skeleton_detection


def _joint(name, role="", side="", parent=None, schema=""):
    attrs = {}
    if role:
        attrs["tcQuadrupedRole"] = role
    if side:
        attrs["tcQuadrupedSide"] = side
    if schema:
        attrs["tcRigTemplateSchema"] = schema
        attrs["tcRigTemplateType"] = "quadruped"
    return {"name": name, "path": "|" + name, "parent": parent, "attrs": attrs}


def _quadruped_rows():
    rows = [
        _joint("origin", "origin"),
        _joint("pelvis", "root", parent="|origin", schema=skeleton_detection.QUADRUPED_SCHEMA),
        _joint("spine_01", "spine", parent="|pelvis"),
        _joint("neck_01", "neck", parent="|spine_01"),
        _joint("head", "head", parent="|neck_01"),
        _joint("tail_01", "tail", parent="|pelvis"),
    ]
    for side in ("L", "R"):
        for role in ("front_shoulder", "front_elbow", "front_carpus", "front_paw"):
            rows.append(_joint("{}_{}".format(side, role), role, side))
        for role in ("hind_hip", "hind_stifle", "hind_hock", "hind_paw"):
            rows.append(_joint("{}_{}".format(side, role), role, side))
        for region in ("front", "hind"):
            rows.append(_joint("{}_{}_toeTip".format(region, side)))
            rfl_side = "{}_{}".format(region, side)
            for role in (
                "heel_RFL", "outerBank_RFL", "innerBank_RFL",
                "toeTip_RFL", "toe_RFL", "ankle_RFL",
            ):
                rows.append(_joint("{}_{}_{}".format(region, side, role), role, rfl_side))
    return rows


def test_detects_role_tagged_quadruped_and_generates_four_limbs():
    rows = _quadruped_rows()
    detected = skeleton_detection.classify_joint_rows(rows)
    plan = skeleton_detection.automatic_module_plan(rows)
    assert detected["skeleton_type"] == "quadruped"
    assert detected["confidence"] >= 0.9
    limb_ids = {row["id"] for row in plan["modules"] if row["kind"] == "ik_fk_limb"}
    assert limb_ids == {"front_l_limb", "front_r_limb", "hind_l_limb", "hind_r_limb"}
    assert all(len(row["joints"]) == 5 for row in plan["modules"] if row["kind"] == "ik_fk_limb")
    limb_modules = [row for row in plan["modules"] if row["kind"] == "ik_fk_limb"]
    assert all(len(row.get("rfl_joints") or []) == 6 for row in limb_modules)
    assert not [row for row in plan["modules"] if row["kind"] == "reverse_foot"]

    mapping = skeleton_detection.quadruped_mapping(rows)
    assert mapping["skeleton_type"] == "quadruped"
    assert len(mapping["rfl_helpers"]) == 24
    assert len([m for m in mapping["modules"] if m["kind"] == "ik_fk_limb"]) == 4


def test_untagged_humanik_skeleton_stays_on_legacy_biped_path():
    rows = [_joint(name) for name in (
        "Hips", "LeftUpLeg", "LeftLeg", "RightUpLeg", "RightLeg",
        "LeftArm", "LeftForeArm", "RightArm", "RightForeArm",
    )]
    plan = skeleton_detection.automatic_module_plan(rows)
    assert plan["detection"]["skeleton_type"] == "biped"
    assert plan["strategy"] == "legacy_biped"
    assert plan["modules"] == []


def test_incomplete_quadruped_metadata_does_not_override_biped_fallback():
    rows = [_joint("pelvis", "root", schema=""), _joint("front_L_shoulder", "front_shoulder", "L")]
    detected = skeleton_detection.classify_joint_rows(rows)
    assert detected["skeleton_type"] == "biped"


def test_mirrored_name_repairs_stale_side_and_hock_role_metadata():
    rows = _quadruped_rows()
    for row in rows:
        name = row["name"]
        attrs = row["attrs"]
        if name.startswith(("R_front_", "R_hind_")):
            attrs["tcQuadrupedSide"] = "L"
        if name in {"R_hind_hock", "L_hind_hock"}:
            attrs["tcQuadrupedRole"] = "hind_stifle"

    # Match the production template's region-first naming convention.
    for row in rows:
        name = row["name"]
        if name.startswith("R_front_"):
            row["name"] = row["path"] = "|front_R_" + name[len("R_front_"):]
        elif name.startswith("L_front_"):
            row["name"] = row["path"] = "|front_L_" + name[len("L_front_"):]
        elif name.startswith("R_hind_"):
            row["name"] = row["path"] = "|hind_R_" + name[len("R_hind_"):]
        elif name.startswith("L_hind_"):
            row["name"] = row["path"] = "|hind_L_" + name[len("L_hind_"):]

    plan = skeleton_detection.quadruped_module_plan(rows)
    limbs = {
        module["id"]: module for module in plan["modules"]
        if module["kind"] == "ik_fk_limb"
    }
    assert set(limbs) == {
        "front_l_limb", "front_r_limb", "hind_l_limb", "hind_r_limb"
    }
    assert all(len(module["joints"]) == 5 for module in limbs.values())
    assert all(len(module.get("rfl_joints") or []) == 6 for module in limbs.values())
    assert not [module for module in plan["modules"] if module["kind"] == "reverse_foot"]


def test_short_front_names_repair_stale_metadata_and_keep_integrated_rfl():
    rows = _quadruped_rows()
    for row in rows:
        name = row["name"]
        attrs = row["attrs"]
        if name.startswith(("R_front_", "front_R_")):
            attrs["tcQuadrupedSide"] = "L"
        if name.startswith("L_front_"):
            short_name = "l_" + name[len("L_front_"):]
            row["name"] = short_name
            row["path"] = "|" + short_name
        elif name.startswith("R_front_"):
            short_name = "r_" + name[len("R_front_"):]
            row["name"] = short_name
            row["path"] = "|" + short_name
        elif name.startswith("front_L_"):
            short_name = "l_" + name[len("front_L_"):]
            row["name"] = short_name
            row["path"] = "|" + short_name
        elif name.startswith("front_R_"):
            short_name = "r_" + name[len("front_R_"):]
            row["name"] = short_name
            row["path"] = "|" + short_name

    plan = skeleton_detection.quadruped_module_plan(rows)
    limbs = {
        module["id"]: module for module in plan["modules"]
        if module["kind"] == "ik_fk_limb"
    }
    assert set(limbs) == {
        "front_l_limb", "front_r_limb", "hind_l_limb", "hind_r_limb"
    }
    assert all(len(module["joints"]) == 5 for module in limbs.values())
    assert all(len(module.get("rfl_joints") or []) == 6 for module in limbs.values())
    assert limbs["front_r_limb"]["joints"][-1].endswith("r_toeTip")


def test_quadruped_mapping_populates_hik_limbs_and_front_digits():
    rows = _quadruped_rows()
    rows.extend([
        _joint("l_clavicle"), _joint("r_clavicle"),
        _joint("l_dewclaw"), _joint("l_dewclaw_tip"),
        _joint("r_dewclaw"), _joint("r_dewclaw_tip"),
    ])
    for side in ("l", "r"):
        for digit in range(1, 5):
            rows.append(_joint("{}_toe_{:02d}".format(side, digit)))
            rows.append(_joint("{}_toe_{:02d}_tip".format(side, digit)))
            rows.append(_joint("hind_{}_toe_{:02d}".format(side, digit)))
            rows.append(_joint("hind_{}_toe_{:02d}_tip".format(side, digit)))

    mapping = skeleton_detection.quadruped_mapping(rows)
    slots = mapping["hik_slots"]
    assert slots["LeftShoulder"].endswith("l_clavicle")
    assert slots["LeftArm"].endswith("L_front_shoulder")
    assert slots["LeftForeArm"].endswith("L_front_elbow")
    assert slots["LeftHand"].endswith("L_front_carpus")
    assert slots["RightUpLeg"].endswith("R_hind_hip")
    assert slots["RightLeg"].endswith("R_hind_stifle")
    assert slots["RightFoot"].endswith("R_hind_hock")
    assert slots["RightToeBase"].endswith("R_hind_paw")
    assert slots["LeftHandThumb1"].endswith("l_dewclaw")
    assert slots["RightHandPinky2"].endswith("r_toe_04_tip")
    limbs = {
        module["id"]: module for module in mapping["modules"]
        if module["kind"] == "ik_fk_limb"
    }
    assert len(limbs["front_l_limb"]["toe_chains"]) == 5
    assert len(limbs["front_r_limb"]["toe_chains"]) == 5
    assert all(len(limbs[module_id]["toe_chains"]) == 4 for module_id in (
        "hind_l_limb", "hind_r_limb"
    ))
    assert len(mapping["deformation_joints"]) == 62


def test_quadruped_head_features_separate_eyes_for_biped_aim_setup():
    rows = _quadruped_rows()
    rows.extend([
        _joint("jaw", "jaw"),
        _joint("tongue1", "tongue", parent="|jaw"),
        _joint("tongue2", "tongue", parent="|tongue1"),
        _joint("tongue3", "tongue", parent="|tongue2"),
        _joint("tongue4", "tongue", parent="|tongue3"),
        _joint("l_eye", "eye", "L"),
        _joint("r_eye", "eye", "R"),
        _joint("l_ear", "ear", "L"),
        _joint("r_ear", "ear", "R"),
    ])
    plan = skeleton_detection.quadruped_module_plan(rows)
    head = next(
        module for module in plan["modules"]
        if module["id"] == "quadruped_head_features"
    )
    assert [skeleton_detection._leaf(joint) for joint in head["eye_joints"]] == [
        "l_eye", "r_eye"
    ]
    assert {skeleton_detection._leaf(joint) for joint in head["feature_joints"]} == {
        "jaw", "l_ear", "r_ear"
    }
    assert [skeleton_detection._leaf(joint) for joint in head["tongue_joints"]] == [
        "tongue1", "tongue2", "tongue3", "tongue4"
    ]

    from pathlib import Path
    source = Path("maya_tools/Rigging/quadruped_rig.py").read_text(encoding="utf-8")
    assert "create_rig.create_eye_aim_setup(" in source
    assert '"system": "biped_eye_aim"' in source
    assert 'control_shape="circle"' in source

    template = Path(
        "maya_tools/Rigging/templates/quadruped_rig_template.ma"
    ).read_text(encoding="utf-8")
    assert all('createNode joint -n "tongue{}"'.format(index) in template for index in range(1, 5))

    placer_source = Path(
        "maya_tools/Rigging/quadruped_joint_placer.py"
    ).read_text(encoding="utf-8")
    assert "def place_quadruped_tongue_joints(" in placer_source
    assert '"separate_tongue_mesh_centerline"' in placer_source


def test_biped_is_the_ui_default_and_quadruped_is_explicitly_available():
    from pathlib import Path

    source = Path("maya_tools/Rigging/mocap/hik_ui.py").read_text(encoding="utf-8")
    assert 'addItem("Biped (Default)", "biped")' in source
    assert 'addItem("Quadruped", "quadruped")' in source
    assert 'addItem("Auto Detect", "auto")' in source
    assert "setCurrentIndex(0)" in source
    assert '"quadruped": "Build Quadruped Modules"' in source


def test_quadruped_selector_replaces_biped_granular_module_catalog():
    from pathlib import Path

    source = Path("maya_tools/Rigging/mocap/hik_ui.py").read_text(encoding="utf-8")
    assert '"label": "Left Front Leg"' in source
    assert '"label": "Right Hind Leg"' in source
    assert '"label": "Head Features"' in source
    assert '"label": "Left Front Reverse Foot"' not in source
    assert "self._biped_body_modules_widget.setVisible(not quadruped)" in source
    assert "self._quadruped_body_modules_widget.setVisible(quadruped)" in source
    assert "self._face_modules_group.setVisible(not quadruped)" in source
    assert "build_quadruped_rig(\n                plan=plan, module_ids=[module_id]" in source
    assert '"Auto-Detect Quadruped Mapping"' in source
    assert '"Set Quadruped HIK T-Pose"' in source
    assert "skeleton_detection.quadruped_mapping()" in source
    assert "set_quadruped_hik_t_pose(" in source


def test_quadruped_modules_have_persistent_granular_build_and_remove_support():
    from pathlib import Path

    source = Path("maya_tools/Rigging/quadruped_rig.py").read_text(encoding="utf-8")
    assert 'def build_quadruped_rig(plan=None, module_ids=None):' in source
    assert 'def remove_quadruped_modules(module_ids=None):' in source
    assert '_MODULE_ATTR = "tcQuadrupedModuleId"' in source
    assert 'result["reverse_foot"]' in source


def test_quadruped_placement_runs_orientation_cleanup_after_positions():
    from pathlib import Path

    source = Path("maya_tools/Rigging/quadruped_joint_placer.py").read_text(encoding="utf-8")
    assert "def clean_quadruped_limb_orientations(" in source
    assert 'report["orientation_cleanup"] = clean_quadruped_limb_orientations(' in source
    assert 'BEND_AXIS_ATTR, "z"' in source
    assert "four_limb_exact_x_reference_z_plane_v2" in source
    assert "def set_quadruped_neutral_pose(" in source
    assert 'cmds.setAttr(joint + ".rotate", 0.0, 0.0, 0.0)' in source


def test_quadruped_hik_pose_is_upright_grounded_and_length_preserving():
    from pathlib import Path

    source = Path("maya_tools/Rigging/quadruped_joint_placer.py").read_text(
        encoding="utf-8"
    )
    pose_source = source.split("def set_quadruped_hik_t_pose(", 1)[1]

    assert '"spine_mode": "world_y_upright"' in pose_source
    assert 'spine_chain, (0.0, 1.0, 0.0), allow_zero_length=True' in pose_source
    assert 'neck_chain, (0.0, 1.0, 0.0), allow_zero_length=True' in pose_source
    assert "_level_head_at_current_position" in pose_source
    assert '"head_mode": "level_forward_world_up"' in pose_source
    assert '"skipped_zero_length_spine_joints"' in pose_source
    assert 'right_direction = (-left_direction[0], 0.0, 0.0)' in pose_source
    assert '_existing_slots(("LeftArm", "LeftForeArm", "LeftHand"))' in pose_source
    assert '_existing_slots(("LeftShoulder", "LeftArm"' not in pose_source
    assert 'common_contact_target = min(initial_side_contacts.values())' in pose_source
    assert 'sample_range=20.0' in pose_source
    assert 'hips_position[1] -= ground_before' in pose_source
    assert '"ground_height_after": min(side_contacts_after.values())' in pose_source
    assert '"both_feet_grounded": True' in pose_source
    assert "_flatten_foot_mesh_with_rotation" in pose_source
    assert "paw, toe_base, tip" in pose_source
    assert '"missing_paw_toe_base_or_toe_tip"' in pose_source
    assert '"fallback": "world_space_paw_to_tip_plane"' in pose_source
    assert '"terminal_contacts": sorted(terminal_heights)' in pose_source
    assert "agreement between terminal toe contacts" in pose_source
    assert 'modules_by_id.get("hind_{}_limb".format(side))' in pose_source
    assert '"rfl" not in _leaf(joint).casefold()' in pose_source
    assert '"foot_flattening": foot_flattening' in pose_source
    assert '"segment_lengths_preserved": True' in pose_source
    assert '"scale_preserved": True' in pose_source
    assert "setup_hik.set_t_pose(" not in pose_source


def test_quadruped_hik_character_refreshes_stale_generated_rig_paths():
    from pathlib import Path

    source = Path("maya_tools/Rigging/mocap/hik_ui.py").read_text(encoding="utf-8")
    method = source.split("    def create_hik_character(self):", 1)[1]
    method = method.split("\n    def ", 1)[0]

    assert "skeleton_detection.quadruped_mapping()" in method
    assert '"_driver" in leaf' in method
    assert "not cmds.objExists(current) or generated" in method
    assert 'self.default_map[slot]["joint"] = detected_joint' in method


def test_hik_foot_mesh_lookup_falls_back_to_skin_influence_membership():
    from pathlib import Path

    source = Path("maya_tools/Rigging/mocap/setup_hik.py").read_text(
        encoding="utf-8"
    )
    method = source.split("def _skin_mesh_for_joints(joints):", 1)[1]
    method = method.split("\ndef ", 1)[0]

    assert 'cmds.ls(type="skinCluster")' in method
    assert "query=True, influence=True" in method
    assert "target_paths & influence_paths" in method
