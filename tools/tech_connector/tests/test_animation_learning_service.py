import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.authoring.animation_learning_service import (
    apply_learned_inbetweens,
    generate_learned_inbetweens,
    predict_learned_pose,
    preview_learned_assisted_pose,
    train_animation_learning_model,
)
from tech_connector.game_engine.authoring.animation_assistant_service import undo_assisted_pose
from tech_connector.game_engine.authoring.tc_animation_take_service import create_take
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_02 import ThreeDMeshPainterViewportMixin02


POSES = [
    {
        "hips": [0.0, 1.0, 0.0], "spine": [0.0, 1.6, 0.0],
        "hand_l": [-0.7, 1.5, 0.0], "hand_r": [0.7, 1.5, 0.0],
        "foot_l": [-0.25, 0.0, 0.0], "foot_r": [0.25, 0.0, 0.0],
    },
    {
        "hips": [0.0, 1.0, 0.0], "spine": [0.15, 1.55, 0.0],
        "hand_l": [-0.2, 2.2, 0.0], "hand_r": [0.8, 1.35, 0.0],
        "foot_l": [-0.25, 0.0, 0.0], "foot_r": [0.25, 0.0, 0.0],
    },
    {
        "hips": [0.0, 0.85, 0.0], "spine": [-0.12, 1.35, 0.1],
        "hand_l": [-0.8, 1.1, 0.2], "hand_r": [0.25, 2.0, 0.1],
        "foot_l": [-0.35, 0.0, 0.0], "foot_r": [0.35, 0.0, 0.0],
    },
]


def _model():
    motion = [[POSES[0], POSES[0], POSES[1]]]
    return train_animation_learning_model(POSES, motion_examples=motion, style="reaching")


def test_local_model_is_data_driven_portable_and_reproducible():
    first = _model()
    second = _model()
    assert first["kind"] == "local_knn_pose_and_timing"
    assert first["pose_example_count"] == 3
    assert first["motion_example_count"] == 1
    assert first["model_id"] == second["model_id"]
    assert json.loads(json.dumps(first)) == first
    assert first["timing_profile"][8] < 0.5, "approved held timing must survive training"


def test_sparse_hand_target_completes_body_and_preserves_locked_contact():
    model = _model()
    base = POSES[0]
    target = {"hand_l": [-0.2, 2.2, 0.0]}
    result = predict_learned_pose(
        model, base, target, locked_controls=["foot_l"], strength=1.0,
    )
    candidate = result["candidate_pose"]
    assert candidate["hand_l"] == target["hand_l"]
    assert candidate["spine"][0] > base["spine"][0]
    assert candidate["foot_l"] == base["foot_l"]
    assert result["confidence"] > 0.9


def test_learned_proposal_uses_existing_safe_preview_contract():
    result = preview_learned_assisted_pose(
        _model(), POSES[0], {"hand_l": [-0.2, 2.2, 0.0]},
        pins=[{"control_id": "foot_l", "target": [-0.25, 0.0, 0.0], "contact": True}],
        locked_controls=["foot_l"], pelvis_control="hips", strength=1.0,
    )
    assert result["proposal_kind"] == "learned_pose_completion"
    assert result["safe_to_apply"] is True
    assert result["learning"]["model_id"].startswith("anim_local_")
    assert result["candidate_pose"]["foot_l"][1] == pytest.approx(0.0)


def test_learned_inbetweening_honors_style_timing_and_foot_hold():
    result = generate_learned_inbetweens(
        _model(), POSES[0], POSES[1], frame_count=9,
        contact_holds={"foot_l": {"hold": "start", "until": 0.75}},
    )
    assert result["frame_count"] == 9
    assert result["frames"][0]["pose"] == POSES[0]
    assert result["frames"][-1]["pose"] == POSES[1]
    assert result["frames"][4]["style_alpha"] < 0.5
    assert result["frames"][6]["pose"]["foot_l"] == POSES[0]["foot_l"]


def test_public_api_exposes_training_prediction_and_inbetweening():
    model = TCEditorAPI.train_animation_assistant_model(POSES)
    preview = TCEditorAPI.preview_learned_animation_pose(
        model, POSES[0], {"hand_r": [0.25, 2.0, 0.1]}, strength=1.0,
    )
    generated = TCEditorAPI.generate_animation_inbetweens(
        model, POSES[0], POSES[2], frame_count=5,
    )
    assert preview["safe_to_apply"] is True
    assert generated["frame_count"] == 5


def test_reviewed_inbetweens_apply_to_override_layer_and_undo_exactly():
    model = _model()
    generated = generate_learned_inbetweens(model, POSES[0], POSES[1], frame_count=5)
    controls = set(POSES[0]) | set(POSES[1])
    graph = SimpleNamespace(nodes={name: {} for name in controls}, animation={})
    take_id = create_take(graph, "Learned Motion", start_frame=1, end_frame=24)
    before = deepcopy(graph.animation)

    receipt = apply_learned_inbetweens(
        graph, take_id, generated, start_frame=4,
        current_start_pose=POSES[0], current_end_pose=POSES[1],
    )
    assert receipt["layer"] == "AI Inbetweening"
    assert receipt["frame_count"] == 5
    assert receipt["key_count"] == 5 * len(controls) * 3
    layer = graph.animation[take_id]["layers"][receipt["layer"]]
    assert layer["additive"] is False
    assert layer["curves"]["hand_l.translateY"]["keys"][0]["frame"] == 4
    assert layer["curves"]["hand_l.translateY"]["keys"][-1]["frame"] == 8

    assert undo_assisted_pose(graph, receipt)["status"] == "undone"
    assert graph.animation == before


def test_inbetween_apply_rejects_stale_endpoints_before_writing():
    generated = generate_learned_inbetweens(_model(), POSES[0], POSES[1], frame_count=4)
    graph = SimpleNamespace(nodes={name: {} for name in POSES[0]}, animation={})
    take_id = create_take(graph, "Stale Motion")
    before = deepcopy(graph.animation)
    changed_end = {**POSES[1], "hand_l": [9.0, 9.0, 9.0]}

    with pytest.raises(RuntimeError, match="ending pose changed"):
        apply_learned_inbetweens(
            graph, take_id, generated, start_frame=1,
            current_start_pose=POSES[0], current_end_pose=changed_end,
        )
    assert graph.animation == before


def test_model_and_generation_fail_closed_on_bad_inputs():
    with pytest.raises(ValueError, match="at least two"):
        train_animation_learning_model([POSES[0]])
    with pytest.raises(ValueError, match="between 2 and 240"):
        generate_learned_inbetweens(_model(), POSES[0], POSES[1], frame_count=999)


def test_scene_viewer_learning_preview_and_inbetween_transaction_are_connected():
    graph = SimpleNamespace(
        nodes={name: {"attributes": {"translate": list(position)}} for name, position in POSES[0].items()},
        animation={},
    )
    take_id = create_take(graph, "Viewer Learned Motion", start_frame=1, end_frame=20)
    viewer = SimpleNamespace(
        editable_rig_graph=graph, active_animation_take_id=take_id, _current_dcc_frame=3,
        push_rig_undo_state=lambda _command: None, refresh_scene_outliner=lambda: None,
    )
    learned = ThreeDMeshPainterViewportMixin02._execute_tc_animation_command(
        viewer, "animation.learn_model",
        {"pose_examples": POSES, "motion_examples": [[POSES[0], POSES[0], POSES[1]]]},
    )
    assert learned["model_id"].startswith("anim_local_")

    preview = ThreeDMeshPainterViewportMixin02._execute_tc_animation_command(
        viewer, "animation.learned_pose_preview",
        {"sparse_targets": {"hand_l": POSES[1]["hand_l"]}, "strength": 1.0},
    )
    assert preview["safe_to_apply"] is True

    generated = ThreeDMeshPainterViewportMixin02._execute_tc_animation_command(
        viewer, "animation.inbetween_preview",
        {"start_pose": POSES[0], "end_pose": POSES[1], "frame_count": 5},
    )
    assert generated["frame_count"] == 5
    applied = ThreeDMeshPainterViewportMixin02._execute_tc_animation_command(
        viewer, "animation.inbetween_apply",
        {"current_start_pose": POSES[0], "current_end_pose": POSES[1], "start_frame": 3},
    )
    assert applied["layer"] == "AI Inbetweening"
    assert applied["start_frame"] == 3
