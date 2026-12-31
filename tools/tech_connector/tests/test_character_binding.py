"""In-process skin binding and measured repairs without a host or model."""
from copy import deepcopy
import json

import numpy as np
import pytest

from tech_connector.game_engine.deformation.character_binding import (
    bind_character, evaluate_skin, inspect_deformation, inspect_skin_locality,
)


def delta(dx=0., dy=0.):
    return [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, dx, dy, 0, 1]


POINTS = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
FACES = [(0, 1, 2), (0, 2, 3)]
FIT = dict(family="biped", positions={"hub": POINTS[0], "tip": POINTS[1], "control": POINTS[2]},
           parents={"hub": "", "tip": "control", "control": "hub"},
           slots={"LeftArm": "hub", "LeftForeArm": "tip", "LeftHandIK": "control"})
POSES = {"press": {"hub": delta(1)}, "pull": {"hub": delta(-4)}, "hold": {"hub": delta(0, .1)}}


def test_repair_only_bad_weights_without_disturbing_locks_and_retest_every_pose():
    rows = [{"control": .2, "hub": .8} for _ in POINTS]
    rows[1] = {"control": .2, "tip": .8}
    source = deepcopy(rows)
    report = bind_character(FIT, POINTS, FACES, POSES, weights=rows, locked_joints=["control"])
    assert rows == source
    assert report["before"]["poses"]["pull"]["max_stretch"] == pytest.approx(4.2)
    assert report["before"]["distortion_count"] and report["after"]["distortion_count"] == 0
    assert report["ok"] and any(step["accepted"] for step in report["repairs"])
    assert report["weights"] == [rows[0]] * 4
    for pose, transforms in POSES.items():
        posed = evaluate_skin(POINTS, report["weights"], transforms)
        assert inspect_deformation(POINTS, FACES, posed)["ok"]
        assert report["after"]["poses"][pose]["max_stretch"] == pytest.approx(1.)
    again = bind_character(FIT, POINTS, FACES, POSES, weights=report["weights"])
    assert again["weights"] == report["weights"] and not again["repairs"]
    json.dumps(report, allow_nan=False)


def test_locked_failure_and_inspection_only_do_not_publish_a_bad_skin():
    rows = [{"tip" if i == 1 else "hub": 1.} for i in range(4)]
    for options in ({"locked_joints": ("tip",)}, {"repair": False}):
        result = bind_character(FIT, POINTS, FACES, POSES, weights=rows, **options)
        assert not result["ok"] and result["warnings"]
        assert not any(r["accepted"] for r in result["repairs"])
        assert result["weights"] == rows


def test_reject_a_repair_that_would_hide_a_motionless_joint():
    rows = [{"tip" if i == 1 else "hub": 1.} for i in range(4)]
    poses = dict(POSES, other={"tip": delta(.1)})
    result = bind_character(FIT, POINTS, FACES, poses, weights=rows)
    assert not result["repairs"][0]["accepted"]
    assert result["after"]["poses"]["other"]["moved_vertices"] > 0


@pytest.mark.parametrize("family,roles", [("biped", ["LeftArm", "LeftForeArm", "LeftHandIK"]),
                                          ("quadruped", ["R_hind_hip", "R_hind_stifle", "R_hind_rfl"])])
def test_generate_mixed_weights_on_a_continuous_strip_and_ignore_pivots(family, roles):
    points = [(x, y, 0) for x in range(20) for y in [-.2, .2]]
    faces = [t for i in range(0, 38, 2) for t in ((i, i+1, i+2), (i+1, i+2, i+3))]
    fit = dict(FIT, family=family, positions={"hub": (0, 0, 0), "tip": (18, 0, 0), "control": points[-1]},
               slots=dict(zip(roles, ("hub", "tip", "control"))))
    poses = {"lift": {"tip": delta(0, .2)}}
    result = bind_character(fit, points, faces, poses)
    rows = result["weights"]
    assert result["ok"]
    assert all("control" not in row and sum(row.values()) == pytest.approx(1) for row in rows)
    assert rows[0]["hub"] > .9 and rows[-1]["tip"] > .9
    assert any(.1 < row.get("hub", 0) < .9 for row in rows)
    missing = bind_character(fit, points, faces, poses, weights=[{"hub": 1.}] * len(points))
    assert missing["before"]["issues"] == ["no_movement:lift"] and missing["ok"]


def test_row_vector_affine_transforms_follow_the_actual_named_joint():
    rotation = [0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1, 0, .5, -.5, 1, 1]
    names = {"right:elbow": delta(2.), "left:elbow": rotation}
    got = evaluate_skin([(2, 3, 4)], [{"left:elbow": .75, "right:elbow": .25}], names)
    np.testing.assert_allclose(got, [[-.875, 1.875, 4.75]])


def test_no_op_pose_cannot_pass_inspection():
    report = bind_character(FIT, POINTS, FACES, {"inactive": {"tip": delta()}})
    assert not report["ok"] and report["after"]["issues"] == ["no_movement:inactive"]


@pytest.mark.parametrize("override", [dict(weights=[{"unknown": 1}] * 4), dict(weights=[{"hub": .1}] * 4),
                                      dict(weights=[{"hub": None}] * 4), dict(locked_joints=["missing"]),
                                      dict(poses={}), dict(poses={"bend": {"missing": delta()}}),
                                      dict(poses={"bad": {"tip": [1] * 16}}),
                                      dict(faces=[(0, 1, -1)]), dict(faces=[(0, 1, 2)]),
                                      dict(faces=[(0, 0, 1), (1, 2, 3)]),
                                      dict(fit=dict(FIT, parents={**FIT["parents"], "hub": "tip"}))])
def test_reject_ambiguous_measurements_before_repair(override):
    args = dict(fit=FIT, vertices=POINTS, faces=FACES, poses=POSES)
    with pytest.raises(ValueError):
        bind_character(**{**args, **override})


@pytest.mark.parametrize("family", ["biped", "quadruped"])
def test_locality_detects_misplaced_but_normalized_weights_and_respects_locks(family):
    from tech_connector.game_engine.authoring.character_fitting import fit_character_template
    from tech_connector.game_engine.authoring.character_limbs import character_test_poses, solve_character_pose
    from tech_connector.tests.test_character_fitting import _animal, _human

    p, faces = _human("angled") if family == "biped" else _animal()
    fit = fit_character_template(family, p, faces)
    poses = {key: solve_character_pose(fit, pose)["matrices"] for key, pose in character_test_poses(fit).items()}
    roles = ("LeftLeg", "RightLeg", "LeftForeArm", "RightForeArm") if family == "biped" else (
        "L_front_elbow", "R_front_elbow", "L_hind_hock", "R_hind_hock")
    wrong = {fit["slots"][key]: .25 for key in roles}
    supplied = [wrong.copy() for _ in p]
    report = bind_character(fit, p, faces, poses, weights=supplied)
    assert report["before"]["locality"]["count"] == len(p)
    assert report["before"]["distortion_count"] == 0  # Edge lengths alone would have passed
    assert report["ok"] and inspect_skin_locality(fit, p, report["weights"])["count"] == 0
    assert supplied == [wrong] * len(p)
    reversed_weights = [dict(reversed(row.items())) for row in report["weights"]]
    replay = bind_character(fit, p, faces, poses, weights=reversed_weights)
    assert replay["after"] == report["after"] and not replay["repairs"]
    locked = bind_character(fit, p, faces, poses, weights=supplied, locked_joints=tuple(wrong))
    assert not locked["ok"] and "remote_influences" in locked["after"]["issues"]
    assert locked["weights"] == supplied


def test_junctions_use_actual_deltas_across_pose_names_and_scales():
    from tech_connector.game_engine.authoring.character_fitting import fit_character_template
    from tech_connector.game_engine.authoring.character_limbs import character_test_poses, solve_character_pose
    from tech_connector.game_engine.deformation.character_junctions import check_junction_motion, junction_probes
    from tech_connector.tests.test_character_fitting import _human

    p, faces = _human("angled")
    fit = fit_character_template("biped", p, faces)
    poses = character_test_poses(fit)
    actual = solve_character_pose(fit, poses["left_arm_lift"])["matrices"]
    probes = junction_probes(fit, p)
    torso, remote = probes.torso[0], probes.neighbors["left_arm"][0]
    posed = p.copy()
    posed[torso, 0] += .04 * probes.span
    posed[remote, 2] += .02 * probes.span
    report = inspect_deformation(p, faces, posed)
    assert report["ok"]
    check_junction_motion(probes, p, posed, actual, report)
    assert set(report["issues"]) == {"torso_motion", "adjacent_motion"}
    assert report["junctions"]["limb"] == "left_arm"
    assert report["junctions"]["torso"]["violations"] == 1
    assert report["affected_vertices"] == sorted([torso, remote])

    # A coordinated pose is allowed to move the spine and nearby limbs.
    spine = solve_character_pose(fit, poses["spine_bend"])["matrices"]
    report = inspect_deformation(p, faces, posed)
    check_junction_motion(probes, p, posed, spine, report)
    assert report["ok"] and "junctions" not in report


@pytest.mark.parametrize("scale", [1., .1])
def test_torso_repair_preserves_solved_anchors_during_correctives(scale):
    from tech_connector.game_engine.authoring.character_fitting import fit_character_template
    from tech_connector.game_engine.authoring.character_limbs import character_test_poses, solve_character_pose
    from tech_connector.game_engine.deformation.character_correctives import deform_character, fit_correctives
    from tech_connector.game_engine.deformation.character_junctions import check_junction_motion, junction_probes
    from tech_connector.tests.test_character_fitting import _animal

    p, faces = _animal()
    p = p * scale
    fit = fit_character_template("quadruped", p, faces)
    poses = {str(i): solve_character_pose(fit, pose)["matrices"]
             for i, pose in enumerate(character_test_poses(fit).values())}
    result = bind_character(fit, p, faces, poses)
    assert result["ok"] and any(issue.startswith("torso_motion:") for issue in result["before"]["issues"])
    assert any(step["accepted"] and step["method"] == "isolate_torso" for step in result["repairs"])
    rows = result["weights"]
    targets, drivers, trials = fit_correctives(fit, p, faces, rows, poses)
    assert targets and any(t["accepted"] for t in trials)
    doc = dict(deformers=[dict(weights=rows)], blend_shapes=targets, pose_space_deformers=drivers)
    probes = junction_probes(fit, p)
    for matrices in poses.values():
        points, _ = deform_character(fit, p, doc, matrices)
        report = inspect_deformation(p, faces, points)
        check_junction_motion(probes, p, points, matrices, report)
        assert report["ok"]
        if "junctions" in report:
            previous = evaluate_skin(p, rows, matrices)
            unmoved = probes.torso[np.linalg.norm(previous[probes.torso] - p[probes.torso], axis=1) < 1.e-10]
            assert len(unmoved)
            np.testing.assert_allclose(points[unmoved], p[unmoved], atol=1.e-10)


def test_preserve_unrelated_paint_during_local_recovery():
    from tech_connector.game_engine.authoring.character_fitting import fit_character_template
    from tech_connector.game_engine.authoring.character_limbs import character_test_poses, solve_character_pose
    from tech_connector.game_engine.deformation.character_junctions import junction_probes
    from tech_connector.tests.test_character_fitting import _animal

    p, faces = _animal()
    fit = fit_character_template("quadruped", p, faces)
    poses = {k: solve_character_pose(fit, pose)["matrices"] for k, pose in character_test_poses(fit).items()}
    initial = bind_character(fit, p, faces, poses, repair=False)
    artist = deepcopy(initial["weights"])
    torso = junction_probes(fit, p).torso
    center = int(torso[np.argmin(np.abs(p[torso, 2]))])
    paint = {fit["slots"]["spine_01"]: .43, fit["slots"]["spine_02"]: .57}
    artist[center] = paint
    recovery = bind_character(fit, p, faces, poses, weights=artist)
    assert recovery["ok"], recovery["after"]["issues"]
    assert recovery["weights"][center] == artist[center] == paint


def test_a_healthy_peak_can_still_fold_halfway_through_an_arbitrary_rotation():
    from tech_connector.game_engine.authoring.character_limbs import _rotation, iter_pose_samples

    p, faces = POINTS[:2] + [POINTS[3]], [(0, 1, 2)]
    fit = dict(family="biped", positions={"hub": p[0], "tip": p[0]},
               parents={"hub": "", "tip": "hub"}, slots={"LeftArm": "hub", "LeftForeArm": "tip"})
    transform = np.eye(4)
    transform[:3, :3] = _rotation([0., -20., -170.], "hinge")
    matrices = {"hub": delta(), "tip": transform.ravel().tolist()}
    poses = {"custom_turn": matrices}
    painted = [{"hub": 1.}, {"hub": 1.}, {"hub": .3, "tip": .7}]
    assert inspect_deformation(p, faces, evaluate_skin(p, painted, matrices))["ok"]
    for options in ({"repair": False}, {"locked_joints": ["tip"]}):
        result = bind_character(fit, p, faces, poses, weights=painted, **options)
        assert not result["ok"] and result["weights"] == painted
        assert result["after"]["issues"] == ["distorted_between_poses:custom_turn"]
    fixed = bind_character(fit, p, faces, poses, weights=painted)
    assert fixed["ok"] and fixed["weights"][:2] == painted[:2]
    assert set(fixed["weights"][2]) == set(painted[2])
    assert fixed["repairs"][0]["vertices"] == 1
    for sample in [*iter_pose_samples(fit, matrices), matrices]:
        assert inspect_deformation(p, faces, evaluate_skin(p, fixed["weights"], sample))["ok"]


@pytest.mark.parametrize("scale,order", [(1., [0, 1, 2, 3]), (100., [1, 3, 0, 2])])
def test_extra_bend_range_corrects_a_fold_beyond_the_nominal_pose(scale, order):
    from tech_connector.game_engine.authoring.character_limbs import _rotation
    from tech_connector.game_engine.deformation.character_binding import _Surface, _condition_bends, _matrix_table

    # A narrow strip on the inside of a bend. At 80 degrees the two edges
    # meet despite entirely healthy skin at the original 38-degree sample.
    points = scale * np.array([[-.01, .06, 0], [.01, .06, 0], [.01, .06, .02], [-.01, .06, .02]])[order]
    faces = np.argsort(order)[FACES]
    fit = dict(family="biped", positions={"base": [-.3 * scale, 0, 0], "pivot": [0., 0., 0.]},
               parents={"base": "", "pivot": "base"}, slots={"LeftArm": "pivot"})
    names = {"base": 0, "pivot": 1}
    rows = [{"pivot": w, "base": 1. - w} for w in np.array([.4, .6, .6, .4])[order]]
    surface = _Surface.from_mesh(points, faces)

    def pose(angle):
        transform = np.eye(4)
        transform[:3, :3] = _rotation([0., 0., angle], "hinge")
        return {"base": delta(), "pivot": transform.ravel().tolist()}

    def check(weights, angle):
        return inspect_deformation(points, faces, evaluate_skin(points, weights, pose(angle)))["ok"]

    assert check(rows, 38) and not check(rows, 80)
    table = _matrix_table(names, pose(38))
    for invalid in ({"base": delta(), "pivot": delta(.1)}, dict(pose(38), base=delta(.1))):
        kept, probes = _condition_bends(fit, surface, names, rows, {"turn": _matrix_table(names, invalid)}, set())
        assert kept == rows and not probes
    locked, probes = _condition_bends(fit, surface, names, rows, {"turn": table}, {"pivot"})
    assert locked == rows and probes["turn"]["before"] == probes["turn"]["after"] > 0
    tuned, probes = _condition_bends(fit, surface, names, rows, {"turn": table}, set())
    assert probes["turn"]["after"] == 0
    assert all(check(tuned, angle) for angle in range(1, 91))
    assert all(set(x) == set(y) and sum(x.values()) == pytest.approx(1.) for x, y in zip(tuned, rows))
    assert not check(rows, 80)
