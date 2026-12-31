"""Anatomy regressions on continuous unlabelled bodies. No source rig data."""
import numpy as np
import pytest

from tech_connector.game_engine.authoring.character_fitting import fit_character_template
from tech_connector.game_engine.authoring.character_limbs import character_test_poses, solve_character_pose
from tech_connector.tests.test_character_fitting import _animal, _human, _joints, _surface


def _fit(v, faces, family="biped", **options):
    points = v.copy()
    fit = fit_character_template(family, v, faces, **options)
    np.testing.assert_array_equal(points, v)
    assert not fit["uncertain_joints"]
    for pose in character_test_poses(fit).values():
        assert solve_character_pose(fit, pose)["max_length_error"] < 1.e-9
    return _joints(fit)


@pytest.mark.parametrize("scale", [.23, .5, 2.2])
def test_adjust_torso_sampling_to_leg_length_and_knee_depth(scale):
    points, faces = _human()
    y = points[:, 1].copy()
    points[:, 1] += (scale-1)*np.minimum(y, .7)
    if scale == .5:
        points[:, 2] += .27*np.maximum(0., 1-abs(y-.35)/.35)
    joints = _fit(points, faces)
    assert .7*scale < joints["Hips"][1] < .7*scale + .1
    assert joints["LeftArm"][1] - joints["Hips"][1] > .3
    if scale == .5:
        assert joints["LeftLeg"][2] > .2


def test_head_proportions_and_one_raised_hand_do_not_set_the_torso_width():
    vertices, faces = _human()
    vertices[:, 1] += 4.2*np.maximum(vertices[:, 1]-1.25, 0.)
    joints = _fit(vertices, faces)
    assert 1.05 < joints["LeftArm"][1] < 1.25
    raised, faces = _human()
    raised[:, 1] += 1.9*np.maximum(0., raised[:, 0]-.25)
    joints = _fit(raised, faces)
    assert joints["LeftHand"][1] > joints["Head"][1] > joints["LeftArm"][1]
    assert 1.05 < joints["RightHand"][1] < 1.25


@pytest.mark.parametrize("quad", [False, True])
def test_each_ground_contact_is_measured_independently(quad):
    v, f = _animal() if quad else _human()
    moved = (v[:, 0] > .01) & (v[:, 2] > (.25 if quad else -.5))
    v[moved, 1] += np.maximum(0., (.5 if quad else .7) - v[moved, 1]) * .51
    joints = _fit(v, f, "quadruped" if quad else "biped")
    left, right = ("L_front_paw", "R_front_paw") if quad else ("LeftFoot", "RightFoot")
    assert joints[left][1] > .24
    assert 0 < joints[right][1] < .11
    if quad:
        assert joints["R_hind_paw"][1] < .11


def test_wrist_follows_the_narrowing_before_the_palm():
    vertices, faces = _human()
    band = (.55 <= abs(vertices[:, 0])) & (abs(vertices[:, 0]) <= .65)
    vertices[band, 1] = 1.15+.55*(vertices[band, 1]-1.15)
    vertices[band, 2] *= .55
    joints = _fit(vertices, faces)
    assert .55 < joints["LeftHand"][0] < .65
    assert -.65 < joints["RightHand"][0] < -.55


def test_hidden_elbow_requires_valid_landmarks_instead_of_guessing():
    vertices, faces = _human()
    offset = np.maximum(0., vertices[:, 0]-.4)
    vertices[:, 2] += 2.*offset
    vertices[:, 0] -= .9*offset
    hints = {"LeftArm": [.27, 1.15, 0.], "LeftForeArm": [.40, 1.15, 0.], "LeftHand": [.436, 1.15, .72]}
    with pytest.raises(ValueError, match="LeftForeArm"):
        fit_character_template("biped", vertices, faces)
    with pytest.raises(ValueError, match="Landmark"):
        fit_character_template("biped", vertices, faces, landmarks=dict(hints, LeftForeArm=[.21, 1.15, .72]))
    joints = _fit(vertices, faces, landmarks=hints)
    for key, pivot in hints.items():
        np.testing.assert_array_equal(joints[key], pivot)
    assert abs(joints["Spine3"][2]) < .15


def test_joined_leg_contours_require_distinct_interior_endpoints():
    vertices, faces = _surface([((-5, 5), (0, 25), (-3, 3)), ((-2, 2), (25, 26), (-2, 2)),
                                ((-3, 3), (26, 30), (-3, 3)), ((-16, 18), (21, 25), (-2, 2))])
    hints = dict(LeftFoot=[.125, .05, .0], RightFoot=[-.125, .05, .0],
                 LeftUpLeg=[.12, .7, .0], RightUpLeg=[-.12, .7, .0])
    with pytest.raises(ValueError, match="RightFoot"):
        fit_character_template("biped", vertices, faces, landmarks={"LeftFoot": hints["LeftFoot"]})
    with pytest.raises(ValueError, match="distinct"):
        fit_character_template("biped", vertices, faces, landmarks=dict(hints, RightFoot=hints["LeftFoot"]))
    joints = _fit(vertices, faces, landmarks=hints)
    for key, pivot in hints.items():
        np.testing.assert_array_equal(joints[key], pivot)
    assert joints["LeftLeg"][0] > 0 > joints["RightLeg"][0]


def test_cervical_chain_ignores_nested_mouth_across_vertex_order_and_scale():
    body, faces = _human()
    # A small closed shell inside the forward half of the head. Its centre
    # is in empty space, and must never replace the outer cranial contour.
    shell, triangles = _surface([((-1, 1), (27, 29), (1, 2))])
    vertices = np.vstack([body, shell])
    combined = np.vstack([faces, triangles[:, ::-1]+len(body)])
    expected = _fit(body, faces)
    assert expected["LeftArm"][1] < expected["Neck"][1] < expected["Neck1"][1] < expected["Head"][1]
    rng = np.random.default_rng(47)
    order = rng.permutation(len(vertices))
    scrambled = np.argsort(order)[rng.permutation(combined)]
    offset = np.array([7., -12., .015])
    measured = _fit(vertices[order]*.52+offset, scrambled)
    for role in ("Neck", "Neck1", "Head"):
        np.testing.assert_allclose(measured[role], .52*expected[role]+offset, atol=1.e-8)


def test_neck_and_head_guides_are_preserved_and_checked_individually():
    vertices, faces = _human()
    marks = {"Neck": [0., 1.19, -.02], "Head": [.015, 1.37, .03]}
    fit = _fit(vertices, faces, landmarks=marks)
    for role, point in marks.items():
        np.testing.assert_array_equal(fit[role], point)
    assert fit["Neck1"][1] == pytest.approx(1.28)
    with pytest.raises(ValueError, match="Neck1"):
        fit_character_template("biped", vertices, faces, landmarks=dict(marks, Neck1=[0., 1.15, 0.]))
    with pytest.raises(ValueError, match="outside"):
        fit_character_template("biped", vertices, faces, landmarks=dict(marks, Neck1=[.18, 1.28, 0.]))
