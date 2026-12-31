"""No model downloads. Project an independent surface into known camera frames."""
import numpy as np
import pytest

from tech_connector.game_engine.authoring.character_digits import fit_character_digits
from tech_connector.game_engine.deformation import character_binding
from tech_connector.scripts.mediapipe_hand_worker import detect, _render
from tech_connector.services import hand_landmark_service as service
from tech_connector.tests.test_character_digits import _hand


@pytest.fixture
def hand():
    fit, vertices, faces = _hand()
    digits = fit_character_digits(fit, vertices, faces)["hands"]["Left"]
    wrist, elbow = [np.array(fit["positions"][fit["slots"]["Left"+k]]) for k in ("Hand", "ForeArm")]
    views = service._hand_views(vertices, faces, wrist, elbow)
    keys = [k for name in ("Thumb", "Index", "Middle", "Ring", "Pinky") for k in digits[name]["chain"]]
    xyz = np.array([wrist]+[fit["positions"][k] for k in keys])
    xyz[6, 0] += .001
    detections = [dict(xy=((xyz-view["center"]) @ view["basis"][:, :2]/view["size"]+.5).tolist(),
                       handedness="Right", side_score=.999) for view in views]
    return fit, vertices, faces, views, detections, xyz


def test_calibrated_3d_and_review_are_independent_of_handedness(hand, monkeypatch):
    fit, v, f, views, detections, xyz = hand
    assert len(views) == 6
    row = service._reconstruct(views, detections)
    assert row["axis_count"] == 3
    np.testing.assert_allclose(row["points"], xyz, atol=1.e-8)
    proposals = service.propose_hinges(fit, v, f, {"hands": {"Left": row}})
    checked = service.review_hinge_motion(fit, v, f, proposals)
    assert checked["motion_review"]["Left"]["passed"]
    poses = checked["motion_review"]["Left"]["poses"]
    assert {"left_thumb_curl", "left_thumb_opposition"} <= poses.keys()
    assert len(poses) == 4
    key = fit["slots"]["LeftHandIndex2"]
    original = fit["positions"][key][0]
    assert checked["landmarks"][key][0] == pytest.approx(original+.0005)
    assert len(checked["landmarks"]) == 9
    assert fit["slots"]["LeftHandThumb2"] not in checked["landmarks"]
    # A proposal can pass both alternating curls and fail only in opposition.
    from tech_connector.game_engine.authoring import character_digits
    real_check = character_digits.check_finger_motion

    def fail_opposition(fit, bind, posed, name, solution, report):
        real_check(fit, bind, posed, name, solution, report)
        if name.endswith("thumb_opposition"):
            report["issues"].append("distorted")

    with monkeypatch.context() as local:
        local.setattr(character_digits, "check_finger_motion", fail_opposition)
        blocked = service.review_hinge_motion(fit, v, f, proposals)
        assert not blocked["landmarks"] and not blocked["reviewed_positions"]
        assert not blocked["motion_review"]["Left"]["passed"]
    monkeypatch.setattr(character_binding, "evaluate_skin", lambda *_: v.copy())
    refused = service.review_hinge_motion(fit, v, f, proposals)
    assert not refused["landmarks"] and not refused["motion_review"]["Left"]["passed"]
    assert "motion_mismatch" in str(refused["motion_review"])
    assert fit["positions"][key][0] == original


@pytest.mark.parametrize("keep", [(), (0,), (0, 3), (0, 1, 3, 4)])
def test_repeated_camera_axes_are_insufficient(hand, keep):
    fit, v, f, views, detections, _ = hand
    row = service._reconstruct(views, [d if i in keep else None for i, d in enumerate(detections)])
    result = service.propose_hinges(fit, v, f, {"hands": {"Left": row}})
    assert not result["landmarks"]
    assert row["axis_count"] < 3
    assert "Left" in result["skipped"]


def test_disagreement_guides_and_coupling_take_precedence(hand):
    fit, v, f, views, detections, _ = hand
    detections[0]["xy"][0][0] = float("nan")
    row = service._reconstruct(views, detections)
    assert row["view_count"] == 5
    row["points"][8][1] += .04
    row["ray_error"][10] = .08
    fit["landmarks"] = [fit["slots"]["LeftHandRing1"]]
    result = service.propose_hinges(fit, v, f, {"hands": {"Left": row, "Right": row}})
    assert "Right" in result["skipped"]
    for slot in ("Index2", "Index3", "Middle2", "Ring2", "Ring3"):
        assert fit["slots"]["LeftHand"+slot] not in result["landmarks"]
    assert fit["slots"]["LeftHandPinky2"] in result["landmarks"]
    fit["digits"]["coupled"] = {"Left": [["Ring", "Pinky"]]}
    assert not service.propose_hinges(fit, v, f, {"hands": {"Left": row}})["landmarks"]


def test_rechecking_in_a_different_frame_cannot_revive_rejected_hinges(hand):
    fit, vertices, faces, views, detections, _ = hand
    row = service._reconstruct(views, detections)
    measurement = {"hands": {"Left": row}, "reviewed_slots": []}
    assert not service.propose_hinges(fit, vertices, faces, measurement)["landmarks"]
    measurement["reviewed_slots"] = ["LeftHandIndex2", "LeftHandThumb1", "RightHandIndex2"]
    candidates = service.propose_hinges(fit, vertices, faces, measurement)
    assert set(candidates["landmarks"]) == {fit["slots"]["LeftHandIndex2"]}
    row["axis_count"] = 1
    assert not service.propose_hinges(fit, vertices, faces, measurement)["landmarks"]


def test_invalid_or_absent_hand_does_not_start_worker(hand, monkeypatch):
    fit, v, f, _, _, _ = hand
    monkeypatch.setattr(service, "_infer", lambda *_: pytest.fail("unexpected worker"))
    with pytest.raises(ValueError, match="triangle mesh"):
        service.measure_hands(fit, v, [[-1, 1, 2]], python="", model="")
    result = service.measure_hands(fit, v[:3], [[0, 1, 2]], python="", model="")
    assert all(not row["points"] for row in result["hands"].values())


def test_worker_validates_bundle_before_import_and_honours_depth(tmp_path):
    model = tmp_path/"wrong.task"
    model.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="unmodified"):
        detect([], model)
    near = np.array([[.1, .1, 1.], [.9, .1, 1.], [.1, .9, 1.]])
    far = near.copy()
    far[:, 2] = [0., .3, 0.]
    a = _render(np.vstack((near, far)), [[0, 1, 2], [3, 4, 5]], 24)
    b = _render(near, [[0, 1, 2]], 24)
    assert (a[5, 5] != a[0, 0]).any()
    np.testing.assert_array_equal(a, b)
