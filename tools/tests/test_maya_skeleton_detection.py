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
    rfl_ids = {row["id"] for row in plan["modules"] if row["kind"] == "reverse_foot"}
    assert rfl_ids == {"front_l_rfl", "front_r_rfl", "hind_l_rfl", "hind_r_rfl"}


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


def test_biped_is_the_ui_default_and_quadruped_is_explicitly_available():
    from pathlib import Path

    source = Path("maya_tools/Rigging/mocap/hik_ui.py").read_text(encoding="utf-8")
    assert 'addItem("Biped (Default)", "biped")' in source
    assert 'addItem("Quadruped", "quadruped")' in source
    assert 'addItem("Auto Detect", "auto")' in source
    assert "setCurrentIndex(0)" in source
    assert '"quadruped": "Build Quadruped Modules"' in source


def test_quadruped_placement_runs_orientation_cleanup_after_positions():
    from pathlib import Path

    source = Path("maya_tools/Rigging/quadruped_joint_placer.py").read_text(encoding="utf-8")
    assert "def clean_quadruped_limb_orientations(" in source
    assert 'report["orientation_cleanup"] = clean_quadruped_limb_orientations(' in source
    assert 'BEND_AXIS_ATTR, "z"' in source
    assert "four_limb_exact_x_reference_z_plane_v2" in source
