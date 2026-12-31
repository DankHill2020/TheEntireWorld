"""Exercise the registered character workflow using independent, unskinned source meshes."""
from copy import deepcopy
import json

import numpy as np
import pytest

from tech_connector.game_engine.assets.asset_batch_readback import review_publication
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.mesh_lod_readback import _inspect_glb
from tech_connector.game_engine.integration.dcc_operation_service import (
    registered_dcc_operation, validate_dcc_operation_arguments,
)
from tech_connector.services import engine_editor_operation_service as tools
from tech_connector.tests.test_character_fitting import _human, _animal


def test_reordered_editable_quads_keep_the_source_and_report_simplified_hands(tmp_path):
    points, faces = _human("angled")
    order = np.random.default_rng(9).permutation(len(points))
    quads = np.argsort(order)[faces.reshape(-1, 6)[:, [0, 1, 2, 4]]]
    topology = dict(vertices=points[order].tolist() + [[9., 9., 9.]],
                    faces=quads[::-1].tolist() + [quads[0].tolist()])
    api = TCEditorAPI(tmp_path)
    path = tmp_path/"Assets"/"Sculpt.editmesh.tcasset"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(dict(type_id="tc.editable_mesh", properties=dict(topology=topology))))
    source = api.database.register_asset(path, "tc.editable_mesh")
    before = path.read_bytes()
    draft = api.preview_character_rig(source.asset_id, "biped")
    assert draft["ok"], draft["warnings"]
    assert draft["placement"]["wrist_only"] == ["Left", "Right"]
    assert draft["cleanup"]["duplicate_faces"] == 2
    assert draft["cleanup"]["unused_vertices"] == 1
    weights = draft["document"]["deformers"][0]["weights"]
    assert len(weights) == len(points)
    assert all(0 < len(w) <= 4 and np.isclose(sum(w.values()), 1.) for w in weights)
    assert path.read_bytes() == before


def _body(root, family):
    points, faces = _human("angled") if family == "biped" else _animal()
    api = TCEditorAPI(root)
    path = root / "Body.obj"
    path.write_text("".join("v {} {} {}\n".format(*p) for p in points)
                    + "".join("f {} {} {}\n".format(*f) for f in faces + 1))
    api.import_asset(path, folder="Assets/Source")
    return api, api.database.asset_for_path(root / "Assets/Source/Body.obj")


def test_character_tools_are_read_only_and_validate_pose_inputs():
    for name in ("preview_character_rig", "match_character_limb", "evaluate_character_pose"):
        op = registered_dcc_operation("tech_connector", "editor." + name)
        assert op and op.context_read_safe and not op.mutates_project
    for pose in ({"ik": {"left_arm": {"taget": [0., 0., 0.]}}},
                 {"ik": {"left_hind": {"target": [1, 2]}}}, {"translation": [0, 0]}):
        assert validate_dcc_operation_arguments("tech_connector", "editor.preview_character_rig",
                                                dict(source_asset_id="Body", family="biped", pose=pose))


@pytest.mark.parametrize(("family", "limb"), [("biped", "left_arm"), ("quadruped", "right_hind")])
def test_pose_rig_save_reopen_and_match_limbs(tmp_path, family, limb):
    api, body = _body(tmp_path, family)
    original = body.source_path.read_bytes()
    preview = tools.call_preview_character_rig(project_root=tmp_path, source_asset_id=body.asset_id, family=family)
    assert preview["ok"], preview["warnings"]
    assert len(preview["after"]["poses"]) == 9
    assert max(preview["document"]["measurements"]["ik_fk_switch_error"].values()) < 1.e-6
    assert preview["after"]["poses"][limb + "_bend"]["opposite_motion_fraction"] < .1
    corrections = [row for row in preview["repairs"] if row["method"] == "pose_space_corrective" and row["accepted"]]
    assert corrections and all(r["proposed_strain"] < r["prior_strain"] for r in corrections)
    document = json.loads(json.dumps(preview["document"], sort_keys=True))
    receipt = api.ingest_dcc_rig(body.asset_id, document)
    rig = receipt["rig_definition_asset_id"]
    args = dict(project_root=tmp_path, rig_definition_asset_id=rig)
    bind = tools.call_evaluate_character_pose(**args, pose={})
    assert bind["metrics"]["ok"] and not any(bind["corrective_weights"].values())
    np.testing.assert_allclose(bind["posed_vertices"], preview["vertices"], atol=1.e-8)
    pose = preview["test_poses"][limb + "_bend"]
    actual = tools.call_evaluate_character_pose(**args, pose=pose)
    assert actual["metrics"]["ok"] and any(actual["corrective_weights"].values())
    for mode in ("ik", "fk"):
        pose = tools.call_match_character_limb(**args, pose=pose, limb=limb, mode=mode)
        switch = tools.call_evaluate_character_pose(**args, pose=pose)
        np.testing.assert_allclose(switch["posed_vertices"], actual["posed_vertices"], atol=1.e-7)
    glb = api.character_glb_bytes(rig)
    assert _inspect_glb(glb, require_animation=True)[0] == len(preview["faces"])
    undo = api.undo_last_editor_operation()
    assert undo["status"] == "undone" and not api.database.asset(rig)
    assert body.source_path.read_bytes() == original
    assert api.redo_last_editor_operation(undo["token"])["status"] == "redone"
    assert api.character_glb_bytes(rig) == glb
    body.source_path.write_bytes(original + b"# changed\n")
    with pytest.raises(ValueError):
        api.character_glb_bytes(rig)


def test_repeated_pose_keeps_prior_corrective_and_sorted_manual_weights(tmp_path):
    api, body = _body(tmp_path, "biped")
    preview = api.preview_character_rig(body.asset_id, "biped", template_id="tc_biped_v1")
    bend = preview["test_poses"]["left_arm_bend"]
    weights = preview["document"]["deformers"][0]["weights"]
    retest = api.preview_character_rig(body.asset_id, "biped", pose=bend, weights=weights,
                                        template_id="tc_biped_v1")
    assert retest["ok"]
    assert retest["document"]["blend_shapes"] == preview["document"]["blend_shapes"]
    original = preview["after"]["poses"]["left_arm_bend"]
    assert retest["after"]["poses"]["left_arm_bend"] == original
    for key in ("strain", "corrective_weights", "min_area_ratio", "max_stretch"):
        assert retest["after"]["poses"]["requested"][key] == original[key]
    args = dict(document=json.loads(json.dumps(retest["document"], sort_keys=True)), source_asset_id=body.asset_id)
    review_publication(tmp_path, "ingest_dcc_rig", args)
    args["document"]["deformers"][0]["weights"][0] = {"missing": 1.}
    with pytest.raises(ValueError):
        review_publication(tmp_path, "ingest_dcc_rig", args)


def test_wrong_body_regions_do_not_pass_on_edge_lengths_alone(tmp_path):
    api, body = _body(tmp_path, "biped")
    baseline = api.preview_character_rig(body.asset_id, "biped")
    slots = baseline["fit"]["slots"]
    wrong = {slots[k]: .25 for k in ("LeftForeArm", "RightForeArm", "LeftLeg", "RightLeg")}
    supplied = [wrong.copy() for _ in baseline["vertices"]]
    locked = deepcopy(supplied)
    result = api.preview_character_rig(body.asset_id, "biped", weights=supplied, locked_joints=list(wrong))
    assert not result["ok"] and result["after"]["distortion_count"] == 0
    assert result["document"]["deformers"][0]["weights"] == locked
    with pytest.raises(ValueError):
        api.ingest_dcc_rig(body.asset_id, result["document"])
    repaired = api.preview_character_rig(body.asset_id, "biped", weights=supplied)
    assert repaired["ok"] and supplied == locked
    assert any(step["accepted"] for step in repaired["repairs"])


@pytest.mark.parametrize("blend", [.5, 1.])
def test_unreachable_ik_cannot_be_published_as_a_success(tmp_path, blend):
    api, body = _body(tmp_path, "quadruped")
    result = api.preview_character_rig(body.asset_id, "quadruped",
                                       pose={"ik": {"left_front": {"target": [0, 40, 0], "blend": blend}}})
    assert "unreachable_target:requested" in result["after"]["issues"]
    assert not result["ok"]
