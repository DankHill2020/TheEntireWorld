"""Numerical checks against the packaged and, when available, studio skeletons."""
from copy import deepcopy
import json

import numpy as np
import pytest

from tech_connector.game_engine.authoring.tc_rig_template_service import (DEFAULT_TC_BIPED_TEMPLATE,
    DEFAULT_TC_QUADRUPED_TEMPLATE, character_template_joints, default_character_template)
from tech_connector.game_engine.authoring.character_limbs import (
    character_test_poses, match_character_limb, solve_character_pose,
)


def _fit(path):
    identity, rows = character_template_joints(path)
    points = {}
    for r in rows:
        value = (np.array(r["world_position"]) if "world_position" in r
                 else np.array(r["t"]) + points.get(r["parent"], 0))
        points[r["id"]] = value
    return dict(template_id=identity, family="quadruped" if path == DEFAULT_TC_QUADRUPED_TEMPLATE else "biped",
                positions={k: (v/100).tolist() for k, v in points.items()},
                parents={r["id"]: r["parent"] for r in rows},
                slots={r[k]: r["id"] for r in rows for k in ("slot", "face_slot") if r.get(k)})


_PATHS = list(dict.fromkeys([DEFAULT_TC_BIPED_TEMPLATE, default_character_template(), DEFAULT_TC_QUADRUPED_TEMPLATE]))


@pytest.fixture(params=_PATHS, ids=lambda path: path.replace("\\", "/").split("/")[-1])
def fit(request):
    return _fit(request.param)


def _assert_rigid(fit, solution):
    """Compare real link lengths and homogeneous bind-to-pose transformations."""
    posed = solution["positions"]
    bind = fit["positions"]
    matrices = np.array([solution["matrices"][k] for k in bind]).reshape(-1, 4, 4)
    vertices = np.array([bind[k] + [1.] for k in bind])
    np.testing.assert_allclose(np.einsum("ij,ijk->ik", vertices, matrices)[:, :3],
                               [posed[k] for k in bind], atol=1e-10)
    np.testing.assert_allclose(np.linalg.det(matrices), 1., atol=1e-10)
    valid = [(k, p) for k, p in fit["parents"].items() if p]
    def distances(points):
        return np.linalg.norm([np.subtract(points[k], points[p]) for k, p in valid], axis=1)
    np.testing.assert_allclose(distances(bind), distances(posed), atol=1e-10)


def test_all_pose_probes_move_real_joints_and_preserve_lengths(fit):
    initial = deepcopy(fit)
    probes = character_test_poses(fit)
    assert len(probes) == 9
    for pose in probes.values():
        solved = solve_character_pose(fit, pose)
        assert any(np.linalg.norm(np.subtract(point, fit["positions"][k])) > .001
                   for k, point in solved["positions"].items())
        _assert_rigid(fit, solved)
    assert initial == fit


def test_fk_propagates_to_attached_geometry_and_preserves_other_limbs():
    fit = _fit(DEFAULT_TC_BIPED_TEMPLATE)
    solved = solve_character_pose(fit, {"fk": {"LeftForeArm": [0, 90, 0]}})
    elbow, hand, opposite = (fit["slots"][k] for k in ("LeftForeArm", "LeftHand", "RightHand"))
    points = fit["positions"]
    center = np.array(points[elbow])
    offset = np.array(points[hand]) - center
    np.testing.assert_allclose(solved["positions"][hand], center + [offset[2], offset[1], -offset[0]], atol=1e-12)
    np.testing.assert_allclose(solved["positions"][opposite], points[opposite], atol=1e-12)
    for key in fit["parents"]:
        if fit["parents"][key] == hand:
            np.testing.assert_allclose(solved["matrices"][key], solved["matrices"][hand], atol=1e-12)


def _check_match(fit, old, new):
    expected = solve_character_pose(fit, old)
    actual = solve_character_pose(fit, json.loads(json.dumps(new, allow_nan=False)))
    names = sorted(fit["parents"])
    np.testing.assert_allclose([actual["matrices"][k] for k in names],
                               [expected["matrices"][k] for k in names], atol=1e-9)


def test_match_reaches_then_moving_ik_drives_the_limb(fit):
    for key, pose in character_test_poses(fit).items():
        if not key.endswith("_bend") or key.startswith("spine"):
            continue
        limb = key.rsplit("_", 1)[0]
        pose["translation"] = [.021, .04, .06]
        pose["fk"]["Hips" if fit["family"] == "biped" else "root"] = [1, 11, 2]
        old = deepcopy(pose)
        ik = match_character_limb(fit, pose, limb, "ik")
        assert pose == old
        _check_match(fit, pose, ik)
        controller = ik["ik"][limb]
        first = solve_character_pose(fit, ik)
        chain = first["limbs"][limb]["joints"]
        start, end = [np.array(first["positions"][k]) for k in (chain[0], chain[-1])]
        controller["target"] = (.07*start + .93*end).tolist()
        controller["rotation"] = [14., -11., 7.]
        tip = solve_character_pose(fit, ik)
        np.testing.assert_allclose(tip["positions"][chain[-1]], controller["target"], atol=1e-8)
        assert not tip["warnings"]
        _assert_rigid(fit, tip)
        controller["blend"] = .5
        half = solve_character_pose(fit, ik)
        _assert_rigid(fit, half)
        assert not np.allclose(half["positions"][chain[-1]], end)
        assert not np.allclose(half["positions"][chain[-1]], controller["target"])
        fk = match_character_limb(fit, ik, limb, "fk")
        assert limb not in fk["ik"]
        _check_match(fit, ik, fk)
        _check_match(fit, ik, match_character_limb(fit, ik, limb, "ik"))
        controller["blend"] = 0
        _check_match(fit, pose, ik)


def test_pole_changes_bend_not_target_and_handles_singular_reach():
    fit = _fit(DEFAULT_TC_BIPED_TEMPLATE)
    elbow = fit["slots"]["LeftForeArm"]
    root = fit["positions"][fit["slots"]["LeftArm"]]
    end = fit["slots"]["LeftHand"]
    target = np.add(root, [.44, 0, 0]).tolist()
    for sign in (1, -1):
        control = {"target": target, "pole": np.add(root, [0, 0, sign]).tolist()}
        pose = {"ik": {"left_arm": control}}
        solved = solve_character_pose(fit, pose)
        np.testing.assert_allclose(solved["positions"][end], target, atol=1e-10)
        assert sign * (solved["positions"][elbow][2] - root[2]) > 0
    for offset in ([0, 0, 0], [-4, 0, 0], [1, 0, 0]):
        control["target"] = np.add(root, offset).tolist()
        control["pole"] = root
        solved = solve_character_pose(fit, pose)
        assert solved["warnings"] and solved["limbs"]["left_arm"]["clamped"]
        _assert_rigid(fit, solved)


def test_hock_hint_can_choose_alternate_bends():
    fit = _fit(DEFAULT_TC_QUADRUPED_TEMPLATE)
    start = fit["positions"][fit["slots"]["R_hind_hip"]]
    foot = fit["slots"]["R_hind_paw"]
    control = {"target": np.add(start, [0, -.37, 0]).tolist(), "pole": np.add(start, [0, 0, 1]).tolist()}
    for sign in (1, -1):
        control["hock"] = np.add(control["target"], [0, .1, .1*sign]).tolist()
        pose = {"ik": {"right_hind": control}}
        result = solve_character_pose(fit, pose)
        hock = result["positions"][fit["slots"]["R_hind_hock"]]
        assert sign*(hock[2] - start[2]) > 0
        np.testing.assert_allclose(result["positions"][foot], control["target"], atol=1e-9)
        _assert_rigid(fit, result)


@pytest.mark.parametrize("pose", [
    {"ik": {"left_hind": {"target": [0, 0, 0]}}},
    {"ik": {"left_leg": {"target": [0, 0, 0], "blend": 1.2}}},
    {"ik": {"left_arm": {"typo": [0, 0, 0]}}},
    {"fk": {"LeftArm": [45, False, 0]}}, {"fk": {"missing": [1, 2, 3]}},
    {"fk": {"LeftHand": [1, 2, 3], "tc_l_hand": [0, 0, 0]}},
    {"translation": [float("nan"), 1, 2]}, {"FK": {}},
])
def test_invalid_targets_fail_before_returning_a_partial_pose(pose):
    with pytest.raises(ValueError):
        solve_character_pose(_fit(DEFAULT_TC_BIPED_TEMPLATE), pose)
