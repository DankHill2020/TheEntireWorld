from types import SimpleNamespace
from copy import deepcopy

import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.authoring.animation_assistant_service import (
    apply_assisted_pose,
    preview_assisted_pose,
    undo_assisted_pose,
)
from tech_connector.game_engine.authoring.tc_animation_take_service import create_take
from tech_connector.game_engine.integration.adaptive_scene_command_service import (
    SceneCommandTarget,
    resolve_adaptive_scene_command,
)
from tech_connector.game_engine.integration import viewer_commands
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_02 import (
    ThreeDMeshPainterViewportMixin02,
)


def _pose():
    return {
        "hips": [0.8, 1.8, 0.0],
        "left_thigh": [0.4, 1.3, 0.0],
        "left_knee": [0.3, 0.7, 0.2],
        "left_foot": [0.2, 0.08, 0.0],
        "spine": [0.8, 2.4, 0.0],
    }


def _constraints():
    return {
        "pins": [{
            "control_id": "left_foot", "target": [0.2, 0.0, 0.0],
            "contact": True, "ground_height": 0.0,
        }],
        "chains": [{
            "chain_id": "left_leg", "root": "left_thigh",
            "joint": "left_knee", "end": "left_foot", "pole": [0.0, 0.8, 1.0],
            "maximum_stretch": 1.2,
        }],
    }


def test_preview_solves_pin_ground_contact_balance_and_exposes_diff():
    pose = _pose()
    constraints = _constraints()
    preview = preview_assisted_pose(
        pose, **constraints, pelvis_control="hips", balance=1.0,
        masses={"hips": 4.0, "spine": 3.0},
    )

    assert preview["status"] == "ready"
    assert preview["safe_to_apply"] is True
    assert preview["candidate_pose"]["left_foot"][1] == pytest.approx(0.0)
    assert preview["metrics"]["maximum_contact_error"] == pytest.approx(0.0)
    assert preview["metrics"]["balance_shift"][0] < 0.0
    changed = {row["control_id"] for row in preview["changes"]}
    assert {"hips", "left_knee", "left_foot"} <= changed
    assert pose == _pose(), "preview must never mutate the editor pose"


def test_apply_writes_dedicated_layer_rejects_stale_pose_and_undoes_exactly():
    pose = _pose()
    preview = preview_assisted_pose(
        pose, **_constraints(), pelvis_control="hips", balance=1.0,
    )
    graph = SimpleNamespace(nodes={name: {} for name in pose}, animation={})
    take_id = create_take(graph, "Assist Test", start_frame=1, end_frame=48)
    before = deepcopy(graph.animation)

    receipt = apply_assisted_pose(
        graph, take_id, preview, frame=12, current_pose=pose,
    )

    assert receipt["status"] == "applied"
    assert receipt["layer"] == "Animation Assistant"
    assert receipt["key_count"] == len(preview["changes"]) * 3
    curves = graph.animation[take_id]["layers"][receipt["layer"]]["curves"]
    assert curves["left_foot.translateY"]["keys"] == [{
        "frame": 12, "value": pytest.approx(-0.08), "interpolation": "auto",
    }]

    with pytest.raises(RuntimeError, match="pose changed after preview"):
        apply_assisted_pose(
            graph, take_id, preview, frame=13,
            current_pose={**pose, "hips": [9.0, 9.0, 9.0]},
        )

    assert undo_assisted_pose(graph, receipt)["status"] == "undone"
    assert graph.animation == before


def test_public_editor_api_exposes_same_safe_animation_assistant_contract():
    preview = TCEditorAPI.preview_animation_assist(
        _pose(), **_constraints(), pelvis_control="hips",
    )
    assert preview["schema"] == "tech_connector.animation_assistant.v1"
    assert preview["safe_to_apply"] is True


def test_apply_rolls_back_if_a_preview_control_disappears():
    pose = _pose()
    preview = preview_assisted_pose(pose, **_constraints(), pelvis_control="hips")
    graph = SimpleNamespace(nodes={name: {} for name in pose if name != "left_foot"}, animation={})
    take_id = create_take(graph, "Rollback")
    before = deepcopy(graph.animation)

    with pytest.raises(KeyError, match="no longer exists"):
        apply_assisted_pose(graph, take_id, preview, frame=1, current_pose=pose)
    assert graph.animation == before


@pytest.mark.parametrize(
    ("command", "callable_name"),
    [
        ("animation.assist_preview", "assist_preview"),
        ("animation.assist_apply", "assist_apply"),
        ("animation.assist_undo", "assist_undo"),
        ("animation.learn_model", "learn_model"),
        ("animation.learned_pose_preview", "learned_pose_preview"),
        ("animation.inbetween_preview", "inbetween_preview"),
        ("animation.inbetween_apply", "inbetween_apply"),
    ],
)
def test_assistant_commands_are_prompt_routable_and_have_public_viewer_callables(
    command, callable_name,
):
    route = resolve_adaptive_scene_command(
        command, SceneCommandTarget(provider="tech_connector", object_type="joint"), {},
    )
    assert route.status == "routable"
    assert route.execution_mode == "tc_native"
    assert callable(getattr(viewer_commands, callable_name))


def test_scene_viewer_preview_apply_and_undo_use_the_same_assistant_transaction():
    pose = _pose()
    graph = SimpleNamespace(
        nodes={name: {"attributes": {"translate": list(position)}} for name, position in pose.items()},
        animation={},
    )
    take_id = create_take(graph, "Viewer Assist")
    viewer = SimpleNamespace(
        editable_rig_graph=graph,
        active_animation_take_id=take_id,
        _current_dcc_frame=7,
        push_rig_undo_state=lambda _command: None,
        refresh_scene_outliner=lambda: None,
    )

    preview = ThreeDMeshPainterViewportMixin02._execute_tc_animation_command(
        viewer, "animation.assist_preview",
        {**_constraints(), "pelvis_control": "hips"},
    )
    assert preview["safe_to_apply"] is True
    assert "Animation Assistant" not in graph.animation[take_id]["layers"]

    applied = ThreeDMeshPainterViewportMixin02._execute_tc_animation_command(
        viewer, "animation.assist_apply", {},
    )
    assert applied["status"] == "applied"
    assert applied["frame"] == 7
    assert "Animation Assistant" in graph.animation[take_id]["layers"]

    undone = ThreeDMeshPainterViewportMixin02._execute_tc_animation_command(
        viewer, "animation.assist_undo", {},
    )
    assert undone["status"] == "undone"
    assert "Animation Assistant" not in graph.animation[take_id]["layers"]
