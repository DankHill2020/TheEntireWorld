"""Exercise repeated limb modules on continuous and separate skin regions."""
import json

import numpy as np
import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.mesh_lod_readback import _inspect_glb
from tech_connector.game_engine.authoring.character_limbs import (
    character_limbs, character_test_poses, match_character_limb, solve_character_pose,
)
from tech_connector.game_engine.authoring.character_mesh import load_character_mesh
from tech_connector.game_engine.authoring.character_modules import fit_character_with_modules
from tech_connector.game_engine.deformation.character_binding import bind_character, inspect_skin_locality
from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
from tech_connector.services import engine_editor_operation_service as ops
from tech_connector.tests.test_character_fitting import _animal, _surface


def _four_arms():
    boxes = [((-5, 5), (14, 25), (-3, 3)), ((-2, 2), (25, 26), (-2, 2)),
             ((-3, 3), (26, 30), (-3, 3)), ((-16, 18), (21, 25), (-2, 2)),
             ((-15, 16), (16, 19), (-1, 2))]
    for x in ((-4, -1), (1, 4)):
        boxes.extend(((x, (0, 14), (-2, 2)), (x, (0, 2), (2, 5))))
    vertices, faces = _surface(boxes)
    specs = []
    for side, sign in (("left", 1), ("right", -1)):
        ids = np.flatnonzero((sign*vertices[:, 0] > .25) & (vertices[:, 1] >= .8) & (vertices[:, 1] <= .95))
        specs.append(dict(name=side+"_middle", parent="Spine1", copy_from=side+"_arm",
                          points=[[sign*x, .87, .025] for x in (.32, .49, .69)], vertices=ids.tolist()))
    return vertices, faces, specs


def test_four_arms_survive_publication_and_share_one_rig(tmp_path):
    vertices, faces, specs = _four_arms()
    api = TCEditorAPI(tmp_path)
    path = tmp_path / "Shape.obj"
    path.write_text("".join("v {} {} {}\n".format(*p) for p in vertices)
                    + "".join("f {} {} {}\n".format(*face) for face in faces+1))
    api.import_asset(path, folder="Assets/Source")
    body = api.database.asset_for_path(tmp_path / "Assets/Source/Shape.obj")
    mesh = load_character_mesh(tmp_path, api.database, body.asset_id)
    lookup = {tuple(pos): i for i, pos in enumerate(mesh["vertices"])}
    for spec in specs:
        spec["vertices"] = [lookup[tuple(vertices[i])] for i in spec["vertices"]]
    args = dict(source_asset_id=body.asset_id, family="biped", limb_modules=specs)
    assert not validate_dcc_operation_arguments("tech_connector", "editor.preview_character_rig", args)
    preview = ops.call_preview_character_rig(project_root=tmp_path, **args)
    assert preview["ok"], preview["warnings"]
    assert len(preview["after"]["poses"]) == 13
    assert preview["fit"]["open_edges"] == 0
    assert not any("non-manifold" in w for w in preview["warnings"])
    doc = json.loads(json.dumps(preview["document"], sort_keys=True))
    receipt = api.ingest_dcc_rig(body.asset_id, doc)
    identity = receipt["rig_definition_asset_id"]
    api = TCEditorAPI(tmp_path)
    saved = api.export_rig_document(identity)
    assert saved["capture_metadata"]["modules"] == preview["fit"]["modules"]
    for spec, other in zip(specs, reversed(specs)):
        name = spec["name"]
        pose = preview["test_poses"][name+"_bend"]
        args = dict(project_root=tmp_path, rig_definition_asset_id=identity)
        ik = ops.call_match_character_limb(**args, pose=pose, limb=name, mode="ik")
        result = ops.call_evaluate_character_pose(**args, pose=ik)
        assert result["metrics"]["ok"] and result["limbs"][name]["target_error"] < 1.e-7
        reference = api.evaluate_character_pose(identity, pose)
        np.testing.assert_allclose(reference["posed_vertices"], result["posed_vertices"], atol=1.e-8)
        delta = np.subtract(result["posed_vertices"], mesh["vertices"])
        assert np.max(np.abs(delta[spec["vertices"]])) > .08
        np.testing.assert_allclose(delta[other["vertices"]], 0., atol=1.e-8)
    assert _inspect_glb(api.character_glb_bytes(identity), require_animation=True)[0] == len(faces)


def test_additional_leg_keeps_hock_and_rejects_unrelated_weights():
    xyz, faces = _animal()
    leg, triangles = _surface([((1, 4), (0, 10), (-1, 2))])
    spec = dict(name="middle", parent="spine_02", copy_from="left_front",
                points=[[.125, .46, .025], [.125, .3, .025], [.125, .18, .025], [.125, .05, .025]])
    vertices, faces = np.vstack((xyz, leg)), np.vstack((faces, triangles + len(xyz)))
    fit = fit_character_with_modules("quadruped", vertices, faces, limb_modules=[spec])
    assert fit["modules"][0]["vertices"] == list(range(len(xyz), len(vertices)))
    limbs = character_limbs(fit)
    assert len(limbs) == 5 and len(limbs["middle"]) == 4
    tests = character_test_poses(fit)
    solved = {key: solve_character_pose(fit, pose)["matrices"] for key, pose in tests.items()}
    skin = bind_character(fit, vertices, faces, solved)
    assert skin["after"]["ok"]
    ik = match_character_limb(fit, tests["middle_bend"], "middle", "ik")
    assert "hock" in ik["ik"]["middle"]
    matched = solve_character_pose(fit, ik)
    for key in limbs["middle"]:
        np.testing.assert_allclose(matched["matrices"][key], solved["middle_bend"][key], atol=1.e-8)
    skin["weights"][-1] = {limbs["left_front"][1]: 1.}
    assert inspect_skin_locality(fit, vertices, skin["weights"])["affected_vertices"] == [len(vertices)-1]


def test_parent_control_solved_before_appended_limb_regardless_of_input_order():
    xyz, faces, specs = _four_arms()
    specs[0]["parent"] = "LeftArm"
    fit = fit_character_with_modules("biped", xyz, faces, limb_modules=specs)
    fk = {"fk": {"LeftArm": [0, 0, 26], "LeftForeArm": [0, 33, 0], "left_middle_2": [0, 46, 0]}}
    matched = match_character_limb(fit, fk, "left_middle", "ik")
    controls = match_character_limb(fit, matched, "left_arm", "ik")["ik"]
    expected = solve_character_pose(fit, fk)
    for order in (controls, dict(reversed(list(controls.items())))):
        result = solve_character_pose(fit, {"ik": order})
        assert result["limbs"]["left_middle"]["target_error"] < 1.e-8
        for joint in character_limbs(fit)["left_middle"]:
            np.testing.assert_allclose(result["positions"][joint], expected["positions"][joint], atol=1.e-8)


def test_invalid_extra_limb_fails_before_binding():
    vertices, faces, specs = _four_arms()
    for invalid in (dict(name="left_arm"), dict(parent="missing"), dict(name="spine"),
                    dict(vertices=specs[1]["vertices"]), dict(copy_from="front_leg"),
                    dict(points=[[0., 0., 0.]]*3), dict(vertices=[0, 1, 2, 10**8])):
        with pytest.raises(ValueError):
            fit_character_with_modules("biped", vertices, faces, limb_modules=[dict(specs[0], **invalid), specs[1]])
    del specs[0]["vertices"]
    with pytest.raises(ValueError, match="connected geometry"):
        fit_character_with_modules("biped", vertices, faces, limb_modules=specs[:1])
