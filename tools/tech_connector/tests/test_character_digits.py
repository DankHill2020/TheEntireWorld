"""Unlabelled branch geometry, unsupported hands and independent curl checks."""
import json

import numpy as np
import pytest

from tech_connector.game_engine.authoring.character_digits import (
    check_finger_motion, finger_test_poses, fit_character_digits, refine_digit_weights,
    thumb_test_poses, wrist_section,
)
from tech_connector.game_engine.authoring.character_fitting import fit_character_template
from tech_connector.game_engine.authoring.character_limbs import solve_character_pose
from tech_connector.game_engine.deformation.character_binding import evaluate_skin, inspect_deformation
from tech_connector.tests.test_character_fitting import _human, _surface


def _hand(portable=True):
    # One palm, a shorter opposable branch and four independently connected digits.
    parts = [((-2, 12), (-2, 2), (-8, 6)), ((2, 6), (-4, 0), (5, 10)),
             ((6, 16), (-4, -2), (8, 10))]
    for z, length in zip((4, 0, -4, -8), (28, 30, 27, 24)):
        parts.append(((12, length), (-1, 1), (z, z+2)))
    points, faces = _surface(parts)
    fit = fit_character_template("biped", *_human(), template_id="tc_biped_v1" if portable else None)
    wrist = fit["positions"][fit["slots"]["LeftHand"]]
    return fit, points*.1 + wrist, faces


@pytest.mark.parametrize("portable", [True, False])
def test_connected_hand_measured_chains_curl_and_saved_pose(portable):
    fit, bind, faces = _hand(portable)
    digits = fit_character_digits(fit, bind, faces)
    assert json.loads(json.dumps(digits, allow_nan=False)) == digits
    assert digits["unresolved"] == ["Right"]
    hand = digits["hands"]["Left"]
    assert set(hand) == {"Index", "Thumb", "Middle", "Ring", "Pinky"}
    for row in fit["joints"]:
        assert row["position"] == fit["positions"][row["name"]]
    for finger in hand.values():
        assert len(finger["chain"]) == 4
        assert set(finger["tips"]) <= set(range(len(bind)))
    left = fit["slots"]["LeftHand"]
    rows = [{left: 1.} for _ in bind]
    refined = refine_digit_weights(fit, bind, faces, rows, set())
    assert all(row == {left: 1.} for row in rows)
    assert all(len(row) <= 4 and np.isclose(sum(row.values()), 1.) for row in refined)
    poses = finger_test_poses(fit)
    assert len(poses) == 2
    restored = {key: fit[key] for key in ("slots", "parents", "positions", "family")}
    for label, pose in poses.items():
        solution = solve_character_pose(restored, pose)
        moved = evaluate_skin(bind, refined, solution["matrices"])
        report = inspect_deformation(bind, faces, moved)
        check_finger_motion(fit, bind, moved, label, solution, report)
        assert not report["issues"]
        metrics = report["finger_motion"]
        assert all(row["relative_movement"] > .2 for row in metrics.values() if row["active"])
        assert all(row["relative_movement"] < 1.e-6 for row in metrics.values() if not row["active"])


def test_wrist_constriction_requires_closed_sections_and_is_equivariant():
    # Tubular forearm narrowing before the palm, with a seed too far distal.
    x = np.linspace(-.45, .25, 51)
    angle = np.arange(24)*np.pi/12.
    r = np.interp(x, [-.45, -.16, -.12, .06], [.13, .08, .08, .145])
    rings = np.array([np.column_stack((np.full_like(angle, t), width*np.cos(angle),
                                       .7*width*np.sin(angle))) for t, width in zip(x, r)])
    i = np.arange((len(x)-1)*len(angle))
    j = np.where((i+1) % len(angle) == 0, i+1-len(angle), i+1)
    faces = np.vstack((np.column_stack((i, j, i+24)), np.column_stack((i+24, j, j+24))))
    v = rings.reshape(-1, 3)
    wrist, elbow = np.zeros(3), np.array([-1., 0., 0.])
    pivot = wrist_section(v, faces, wrist, elbow)
    assert -.16 < pivot[0] < -.09
    assert np.allclose(pivot[1:], 0., atol=1.e-8)
    basis, _ = np.linalg.qr([[1., -1., 3.], [2., 1., 0.], [-1., 0., 1.]])
    def transform(p):
        return p @ basis * 15. + np.array([7., 2., -4.])
    order = np.random.default_rng(128).permutation(len(v))
    other = wrist_section(transform(v[order]), np.argsort(order)[faces[::-1]],
                          transform(wrist), transform(elbow))
    assert np.allclose(other, transform(pivot))
    assert wrist_section(v, faces[1::2], wrist, elbow) is None
    assert wrist_section(v, faces, pivot, elbow) is None
    assert wrist_section(v, faces, wrist, wrist) is None


def test_thumb_pad_needs_a_continuous_mound_and_supported_distal_direction():
    from tech_connector.game_engine.authoring.character_digits import _thenar_chain

    def section(point, axis):
        if axis == 1:
            return -.5, .9
        x = point[0]
        return -.1, .5 - (x-.5)**2

    index = np.array([1., .3, 0.])
    ip, tip = np.array([.84, .60, .39]), np.array([1., .68, .49])
    root, hinge, corrected = _thenar_chain(section, index, ip, tip)
    assert np.isclose(root[0], .25)
    assert np.allclose(hinge, .5*(root+corrected))
    assert np.linalg.norm(tip-corrected) > np.linalg.norm(tip-ip)
    assert _thenar_chain(lambda p, a: (-.1, .4), index, ip, tip) is None
    assert _thenar_chain(section, index, ip, tip * [1., 1., .8]) is None

    def split(point, axis):
        return None if .4 < point[0] < .5 else section(point, axis)
    assert _thenar_chain(split, index, ip, tip) is None


def test_short_template_reach_cannot_clip_the_middle_finger():
    fit, points, faces = _hand()
    key = fit["slots"]["LeftHandMiddle4"]
    wrist = np.array(fit["positions"][fit["slots"]["LeftHand"]])
    elbow = fit["slots"]["LeftForeArm"]
    fit["positions"][elbow] = (wrist - [.17, 0., 0.]).tolist()
    fit["positions"][key] = (wrist + [.07, 0., 0.]).tolist()
    digits = fit_character_digits(fit, points, faces)
    assert "Left" in digits["hands"]
    assert fit["positions"][key][0] - wrist[0] > .14


def test_independent_thumb_checks_leave_shared_webs_alone():
    fit, bind, faces = _hand()
    hand = fit_character_digits(fit, bind, faces)["hands"]["Left"]
    poses = thumb_test_poses(fit)
    assert set(poses) == {"left_thumb_curl", "left_thumb_opposition"}
    rows = [{fit["slots"]["LeftHand"]: 1.} for _ in bind]
    weights = refine_digit_weights(fit, bind, faces, rows, set())
    for label, pose in poses.items():
        assert set(pose["fk"]) == set(hand["Thumb"]["chain"][:-1])
        solution = solve_character_pose(fit, pose)
        moved = evaluate_skin(bind, weights, solution["matrices"])
        report = inspect_deformation(bind, faces, moved)
        check_finger_motion(fit, bind, moved, label, solution, report)
        metrics = report["finger_motion"]
        assert not report["issues"]
        assert metrics["Thumb"]["relative_error"] < .01
        assert all(m["relative_movement"] < 1.e-6 for d, m in metrics.items() if d != "Thumb")
    hand["Index"]["group"] = hand["Thumb"]["group"] = 1
    assert not thumb_test_poses(fit)


def test_palm_cannot_retain_a_proximity_only_finger_influence():
    fit, bind, faces = _hand()
    hand = fit_character_digits(fit, bind, faces)["hands"]["Left"]
    wrist = fit["slots"]["LeftHand"]
    wrong = hand["Pinky"]["chain"][2]
    base = refine_digit_weights(fit, bind, faces, [{wrist: 1.} for _ in bind], set())
    stray = [{wrist: .6, wrong: .4} for _ in bind]
    repaired = refine_digit_weights(fit, bind, faces, stray, set())
    assert repaired == base
    locked = refine_digit_weights(fit, bind, faces, stray, {wrong})
    assert all(row[wrong] == pytest.approx(.4) for row in locked)


def test_knuckles_follow_individual_webs_before_the_shared_cut():
    fit, bind, faces = _hand()
    wrist = fit["slots"]["LeftHand"]
    center = np.array(fit["positions"][wrist])
    finger_names = ("Index", "Middle", "Ring", "Pinky")

    def solve(points, triangles):
        hand = fit_character_digits(fit, points, triangles)["hands"]["Left"]
        return np.array([[fit["positions"][key] for key in hand[n]["chain"]] for n in finger_names])-center

    neutral = solve(bind, faces)
    assert np.all(neutral[:, 0, 0] < .060)
    assert np.all(neutral[:, 1, 0] > .060)
    assert neutral[0, 0, 0] > neutral[-1, 0, 0]
    # Raise just the web between ring and pinky. Knuckles on the far
    # side of the hand must not follow the last fingers to separate.
    bridge, triangles = _surface([
        ((-2, 12), (-2, 2), (-8, 6)), ((2, 6), (-4, 0), (5, 10)),
        ((6, 16), (-4, -2), (8, 10)), ((12, 15), (-1, 1), (-6, -4)),
        *(((12, tip), (-1, 1), (z, z+2)) for z, tip in zip((4, 0, -4, -8), (28, 30, 27, 24))),
    ])
    bridge = bridge*.1 + center
    raised = solve(bridge, triangles)
    assert abs(raised[0, 0, 0]-neutral[0, 0, 0]) < .002
    assert raised[-1, 0, 0] > neutral[-1, 0, 0] + .010
    order = np.random.default_rng(23).permutation(len(bridge))
    shuffled = solve(bridge[order], np.argsort(order)[triangles[::-1]])
    np.testing.assert_allclose(raised, shuffled, atol=1.e-8)


def test_curl_does_not_pull_the_forearm_or_detached_sleeve():
    fit, bind, faces = _hand()
    wrist = fit["slots"]["LeftHand"]
    center = np.array(fit["positions"][wrist])
    hand = fit_character_digits(fit, bind, faces)["hands"]["Left"]
    thumb = hand["Thumb"]["chain"][0]
    forearm = fit["slots"]["LeftForeArm"]
    mask = bind[:, 0] < center[0]
    rows = [{forearm: .99, thumb: .01} if back else {wrist: 1.} for back in mask]
    repaired = refine_digit_weights(fit, bind, faces, rows, set())
    assert mask.any()
    assert all(thumb not in repaired[i] for i in np.flatnonzero(mask))
    assert all(repaired[i][forearm] == pytest.approx(.99) for i in np.flatnonzero(mask))
    locked = refine_digit_weights(fit, bind, faces, rows, {thumb})
    assert all(locked[i][thumb] == .01 for i in np.flatnonzero(mask))

    sleeve, sleeve_faces = _surface([((0, 2), (0, 2), (0, 2))])
    sleeve = center + [.06, .012, .004] + sleeve*.005
    new_bind = np.vstack((bind, sleeve))
    new_faces = np.vstack((faces, sleeve_faces + len(bind)))
    original = rows + [{wrist: 1.} for _ in sleeve]
    refined = refine_digit_weights(fit, new_bind, new_faces, original, set())
    assert refined[len(bind):] == original[len(bind):]


def test_thumb_base_is_seated_in_the_palm_and_weighted_across_web():
    fit, bind, faces = _hand()
    thumb = fit_character_digits(fit, bind, faces)["hands"]["Left"]["Thumb"]
    wrist = fit["slots"]["LeftHand"]
    center = np.asarray(fit["positions"][wrist])
    chain = np.asarray([fit["positions"][k] for k in thumb["chain"]])
    relative = chain-center
    # The synthetic thenar block spans x=.01 to .03 in mesh units.
    # Its detached extension starts beyond that. The first two hinges
    # need distinct support in the palm and in the exposed branch.
    assert .01 < relative[0, 0] < .03 < relative[1, 0]
    assert .025 < relative[0, 2] < .05
    assert np.all(np.diff(relative[:, 0]) > 0.)
    assert .075 < relative[-1, 0] < .08
    rows = refine_digit_weights(fit, bind, faces, [{wrist: 1.} for _ in bind], set())
    assert any(p[0]-center[0] < thumb["cut"] and thumb["chain"][0] in row and wrist in row
               for p, row in zip(bind, rows))


def test_rotated_scaled_renumbered_hand_retains_palm_and_tip():
    fit, bind, faces = _hand()
    thumb = fit_character_digits(fit, bind, faces)["hands"]["Left"]["Thumb"]
    before = np.asarray([fit["positions"][k] for k in thumb["chain"]])
    fit, _, _ = _hand()
    a, b = np.cos(.47), np.sin(.47)
    frame = np.array([[a, b, 0], [-b, a, 0], [0, 0, 1.]]) * 1.7
    shift = np.array([.5, -.003, -.12])
    order = np.random.default_rng(42).permutation(len(bind))
    bind = bind[order] @ frame + shift
    faces = np.argsort(order)[faces]
    fit["positions"] = {key: (np.asarray(p) @ frame + shift).tolist() for key, p in fit["positions"].items()}
    thumb = fit_character_digits(fit, bind, faces)["hands"]["Left"]["Thumb"]
    after = np.asarray([fit["positions"][k] for k in thumb["chain"]])
    np.testing.assert_allclose(after, before @ frame + shift, atol=1.e-7)


def test_thumb_guides_take_precedence_and_reversed_guides_do_not_apply():
    fit, bind, faces = _hand()
    thumb = fit_character_digits(fit, bind, faces)["hands"]["Left"]["Thumb"]
    chain = thumb["chain"]
    fit["landmarks"] = [chain[1]]
    fit["positions"][chain[1]][1] += .0005
    target = list(fit["positions"][chain[1]])
    assert "Left" in fit_character_digits(fit, bind, faces)["hands"]
    assert fit["positions"][chain[1]] == target
    fit["landmarks"] = list(chain)
    fit["positions"][chain[1]] = fit["positions"][chain[2]]
    before = dict(fit["positions"])
    with pytest.raises(ValueError, match="ordered"):
        fit_character_digits(fit, bind, faces)
    assert fit["positions"] == before


def test_separate_shell_touching_the_thumb_web_is_not_a_connected_digit():
    fit, bind, faces = _hand()
    wrist = fit["positions"][fit["slots"]["LeftHand"]]
    x, _, z = (bind-wrist).T
    # Split the thumb off by duplicating a ring at the web, opening a
    # tiny gap while keeping both the palm and detached branch in place.
    branch = (x > .0301) & (z > .039)
    selected = branch[faces].any(axis=1)
    ring = np.unique(faces[selected])
    ring = ring[~branch[ring]]
    remap = np.arange(len(bind))
    remap[ring] = len(bind)+np.arange(len(ring))
    faces[selected] = remap[faces[selected]]
    bind = np.vstack((bind, bind[ring]+[.00001, 0., 0.]))
    before = dict(fit["positions"])
    assert "Left" in fit_character_digits(fit, bind, faces)["unresolved"]
    assert fit["positions"] == before


def test_weight_locks_and_independent_missing_or_unintended_motion():
    fit, bind, faces = _hand()
    hand = fit_character_digits(fit, bind, faces)["hands"]["Left"]
    wrist = fit["slots"]["LeftHand"]
    rows = [{wrist: 1.} for _ in bind]
    assert refine_digit_weights(fit, bind, faces, rows, {wrist}) == rows
    poses = finger_test_poses(fit)
    label = "left_index_ring"
    solution = solve_character_pose(fit, poses[label])
    wrong = bind.copy()
    wrong[hand["Thumb"]["tips"], 1] += .05
    report = {"issues": []}
    check_finger_motion(fit, bind, wrong, label, solution, report)
    assert set(report["issues"]) == {"thumb_moved_unexpectedly", "index_motion_mismatch", "ring_motion_mismatch"}


def test_mitten_and_quadruped_get_no_invented_finger_tests():
    bind, faces = _human()
    fit = fit_character_template("biped", bind, faces)
    original = dict(fit["positions"])
    assert fit_character_digits(fit, bind, faces) == {"hands": {}, "unresolved": ["Left", "Right"]}
    assert fit["positions"] == original
    assert not finger_test_poses(fit)
    assert fit_character_digits({"family": "quadruped"}, [], []) == {"hands": {}, "unresolved": []}



def test_isolated_curls_have_an_anatomical_hand_view():
    from tech_connector.ui.game_engine.character_dialog import _hand_frame

    fit, bind, faces = _hand()
    fit["digits"] = fit_character_digits(fit, bind, faces)
    poses = finger_test_poses(fit)
    for pose in poses.values():
        basis, controls, side = _hand_frame(fit, pose)
        np.testing.assert_allclose(basis.T @ basis, np.eye(3), atol=1.e-9)
        assert side == "Left" and set(pose["fk"]) <= controls
        assert fit["slots"]["LeftHand"] in controls
        mixed = {**pose["fk"], fit["slots"]["RightArm"]: [0, 0, -40]}
        assert _hand_frame(fit, {"fk": mixed}) is None
    assert _hand_frame(fit, {}) is None
