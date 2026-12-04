import math
from copy import deepcopy
from types import SimpleNamespace

import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.authoring.animation_learning_service import (
    generate_temporal_animation,
    apply_temporal_animation,
    predict_temporal_animation,
    solve_environment_pose_collisions,
    solve_multi_actor_interactions,
    train_temporal_animation_model,
)
from tech_connector.game_engine.authoring.animation_assistant_service import undo_assisted_pose
from tech_connector.game_engine.authoring.tc_animation_take_service import create_take
from tech_connector.game_engine.integration.adaptive_scene_command_service import SceneCommandTarget, resolve_adaptive_scene_command
from tech_connector.game_engine.integration import viewer_commands
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_02 import ThreeDMeshPainterViewportMixin02


EXAMPLES = [
    {
        "source_id": "calm_walk", "style": {"calm": 1.0, "aggressive": 0.0},
        "pose": {"hips": [0, 1, 0], "hand": [0.5, 1.4, 0], "foot": [0.2, 0, 0]},
        "rotations": {"hips": [0, 0, 0, 1], "hand": [0, 0, 0, 1]},
        "trajectory": [{"time": 0, "x": 0, "z": 0, "facing": 0}, {"time": 1, "x": 1, "z": 0, "facing": 0}],
        "contacts": ["foot"],
    },
    {
        "source_id": "aggressive_turn", "style": {"calm": 0.0, "aggressive": 1.0},
        "pose": {"hips": [0, 0.9, 0], "hand": [1.2, 1.1, 0.2], "foot": [0.3, 0, 0]},
        "rotations": {"hips": [0, 0.7071068, 0, 0.7071068], "hand": [0.3826834, 0, 0, 0.9238795]},
        "trajectory": [{"time": 0, "x": 0, "z": 0, "facing": 0}, {"time": 1, "x": 0, "z": 2, "facing": 90}],
        "contacts": ["foot"],
    },
]


def _model():
    return train_temporal_animation_model(EXAMPLES)


def test_temporal_model_is_portable_rotation_style_and_trajectory_aware():
    first, second = _model(), _model()
    assert first == second
    assert first["kind"] == "local_temporal_knn"
    assert first["model_id"].startswith("anim_temporal_")
    assert first["rotation_controls"] == ["hand", "hips"]
    assert first["style_channels"] == ["aggressive", "calm"]


def test_prediction_uses_style_trajectory_and_quaternion_features():
    result = predict_temporal_animation(
        _model(), EXAMPLES[0]["pose"], {"hips": [0, 0.9, 0]},
        rotation_targets={"hips": [0, 0.7071068, 0, 0.7071068]},
        desired_style={"aggressive": 1.0},
        desired_trajectory=EXAMPLES[1]["trajectory"], neighbors=1,
    )
    assert result["selected_examples"] == ["aggressive_turn"]
    assert result["candidate_pose"]["hand"][0] == pytest.approx(1.2)
    assert math.sqrt(sum(value * value for value in result["candidate_rotations"]["hips"])) == pytest.approx(1.0)
    assert result["distance_breakdown"]["rotation"] == pytest.approx(0.0, abs=1e-5)


def test_environment_solver_projects_ground_sphere_and_box_penetration():
    result = solve_environment_pose_collisions(
        {"foot": [0, -0.2, 0], "hand": [1, 1, 0], "head": [3, 1, 0]},
        [
            {"type": "plane", "height": 0},
            {"type": "sphere", "center": [1, 1, 0], "radius": 0.5},
            {"type": "aabb", "minimum": [2.5, 0.5, -0.5], "maximum": [3.5, 1.5, 0.5]},
        ], control_radii={"foot": 0.1, "hand": 0.1, "head": 0.1},
    )
    assert result["pose"]["foot"][1] == pytest.approx(0.1)
    assert math.dist(result["pose"]["hand"], [1, 1, 0]) == pytest.approx(0.6)
    assert result["pose"]["head"] != [3.0, 1.0, 0.0]
    assert result["maximum_penetration"] > 0


def test_prediction_falls_back_cleanly_when_onnx_model_is_unavailable(tmp_path):
    result = predict_temporal_animation(
        _model(), EXAMPLES[0]["pose"], {"hand": [1.2, 1.1, 0.2]},
        neural_model_path=tmp_path / "missing.onnx",
        neural_manifest={"controls": ["hips", "hand"]},
    )
    assert result["status"] == "predicted"
    assert result["inference"]["backend"] == "local_temporal_knn"
    assert result["inference"]["fallback_used"] is True
    assert "does not exist" in result["inference"]["diagnostic"]


def test_temporal_generation_slerps_rotations_follows_trajectory_and_holds_contact():
    generated = generate_temporal_animation(
        _model(), EXAMPLES[0]["pose"], EXAMPLES[1]["pose"], frame_count=5,
        start_rotations=EXAMPLES[0]["rotations"], end_rotations=EXAMPLES[1]["rotations"],
        trajectory=[{"time": 0, "x": 0, "z": 0}, {"time": 1, "x": 4, "z": 2}],
        contact_holds={"foot": {"hold": "start", "until": 0.75}},
    )
    middle = generated["frames"][2]
    assert middle["pose"]["hips"][0] == pytest.approx(2.0)
    assert middle["pose"]["hips"][2] == pytest.approx(1.0)
    assert middle["pose"]["foot"] == EXAMPLES[0]["pose"]["foot"]
    assert math.sqrt(sum(value * value for value in middle["rotations"]["hips"])) == pytest.approx(1.0)


def test_multi_actor_and_prop_contacts_converge_without_moving_locked_endpoint():
    result = solve_multi_actor_interactions(
        {"hero": {"hand": [0, 1, 0]}, "prop": {"grip": [2, 1, 0]}},
        [{"actor_a": "hero", "control_a": "hand", "actor_b": "prop", "control_b": "grip", "distance": 0, "lock_b": True}],
    )
    assert result["actors"]["prop"]["grip"] == [2.0, 1.0, 0.0]
    assert result["actors"]["hero"]["hand"] == pytest.approx([2.0, 1.0, 0.0])
    assert result["maximum_residual"] <= 1e-5


def test_temporal_apply_writes_quaternion_channels_is_atomic_and_undoable():
    generated = generate_temporal_animation(
        _model(), EXAMPLES[0]["pose"], EXAMPLES[1]["pose"], frame_count=3,
        start_rotations=EXAMPLES[0]["rotations"], end_rotations=EXAMPLES[1]["rotations"],
    )
    graph = SimpleNamespace(nodes={key: {} for key in EXAMPLES[0]["pose"]}, animation={})
    take_id = create_take(graph, "Temporal", start_frame=1, end_frame=24)
    before = deepcopy(graph.animation)
    receipt = apply_temporal_animation(
        graph, take_id, generated, start_frame=4,
        current_start_pose=EXAMPLES[0]["pose"], current_end_pose=EXAMPLES[1]["pose"],
    )
    curves = graph.animation[take_id]["layers"][receipt["layer"]]["curves"]
    assert "hips.rotationQuaternionW" in curves
    assert curves["hips.rotationQuaternionW"]["keys"][0]["frame"] == 4
    undo_assisted_pose(graph, receipt)
    assert graph.animation == before

    broken_graph = SimpleNamespace(nodes={"hips": {}}, animation=deepcopy(before))
    with pytest.raises(KeyError, match="no longer exists"):
        apply_temporal_animation(
            broken_graph, take_id, generated, start_frame=4,
            current_start_pose=EXAMPLES[0]["pose"], current_end_pose=EXAMPLES[1]["pose"],
        )
    assert broken_graph.animation == before


def test_public_api_exposes_temporal_training_prediction_and_solvers():
    model = TCEditorAPI.train_temporal_animation_assistant(EXAMPLES)
    predicted = TCEditorAPI.predict_temporal_animation_pose(
        model, EXAMPLES[0]["pose"], {"hand": [1.2, 1.1, 0.2]}, neighbors=1,
    )
    generated = TCEditorAPI.generate_temporal_animation_frames(
        model, EXAMPLES[0]["pose"], EXAMPLES[1]["pose"], frame_count=3,
    )
    assert predicted["status"] == "predicted"
    assert generated["frame_count"] == 3
    assert "predict_temporal_animation_pose" in TCEditorAPI.__dict__


def test_temporal_workflows_are_registered_for_prompt_and_viewer_routing():
    target = SceneCommandTarget(provider="tech_connector", object_type="character")
    commands = {
        "animation.train_temporal_model": "train_temporal_model",
        "animation.temporal_pose_preview": "temporal_pose_preview",
        "animation.temporal_inbetween_preview": "temporal_inbetween_preview",
        "animation.temporal_inbetween_apply": "temporal_inbetween_apply",
        "animation.solve_interactions": "solve_interactions",
    }
    for command, callable_name in commands.items():
        route = resolve_adaptive_scene_command(command, target, {})
        assert route.status == "routable"
        assert route.execution_mode == "tc_native"
        assert callable(getattr(viewer_commands, callable_name))


def test_viewer_executes_temporal_train_preview_generate_and_apply_transaction():
    graph = SimpleNamespace(
        nodes={key: {"attributes": {"translate": list(value)}} for key, value in EXAMPLES[0]["pose"].items()},
        animation={},
    )
    take_id = create_take(graph, "Viewer Temporal", start_frame=1, end_frame=30)
    viewer = SimpleNamespace(
        editable_rig_graph=graph, active_animation_take_id=take_id, _current_dcc_frame=3,
        push_rig_undo_state=lambda _command: None, refresh_scene_outliner=lambda: None,
    )
    model = ThreeDMeshPainterViewportMixin02._execute_tc_animation_command(
        viewer, "animation.train_temporal_model", {"examples": EXAMPLES},
    )
    predicted = ThreeDMeshPainterViewportMixin02._execute_tc_animation_command(
        viewer, "animation.temporal_pose_preview", {
            "model": model, "sparse_targets": {"hand": [1.2, 1.1, 0.2]}, "neighbors": 1,
        },
    )
    generated = ThreeDMeshPainterViewportMixin02._execute_tc_animation_command(
        viewer, "animation.temporal_inbetween_preview", {
            "model": model, "start_pose": EXAMPLES[0]["pose"], "end_pose": EXAMPLES[1]["pose"],
            "start_rotations": EXAMPLES[0]["rotations"], "end_rotations": EXAMPLES[1]["rotations"],
            "frame_count": 3,
        },
    )
    applied = ThreeDMeshPainterViewportMixin02._execute_tc_animation_command(
        viewer, "animation.temporal_inbetween_apply", {
            "generation": generated, "current_start_pose": EXAMPLES[0]["pose"],
            "current_end_pose": EXAMPLES[1]["pose"], "start_frame": 3,
        },
    )
    assert predicted["status"] == "predicted"
    assert generated["frame_count"] == 3
    assert applied["status"] == "applied"
    assert "hips.rotationQuaternionW" in graph.animation[take_id]["layers"][applied["layer"]]["curves"]
