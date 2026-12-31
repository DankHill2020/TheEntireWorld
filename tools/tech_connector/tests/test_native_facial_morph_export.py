from __future__ import annotations

import pytest

from tech_connector.game_engine.runtime.graph_execution_service import (
    GraphExecutionContext,
    create_default_graph_operation_registry,
)
from tech_connector.game_engine.runtime.player_graph_arguments import _graph_arguments
from tech_connector.game_engine.runtime.tc_player_build_service import (
    SUPPORTED_RUNTIME_GRAPH_OPERATIONS,
    _blend_shape_records,
    _facs_control_records,
)


def test_native_morph_export_preserves_sparse_in_betweens_and_current_weight():
    graph = {
        "deformers": {
            "face_shapes": {
                "id": "face_shapes",
                "mesh_id": "face_mesh",
                "type": "blend_shape",
                "settings": {
                    "vertex_count": 4,
                    "weights": {"smile_l": 0.65},
                    "targets": [{
                        "target_id": "smile_l",
                        "name": "Smile Left",
                        "weight": 0.0,
                        "minimum": 0.0,
                        "maximum": 1.0,
                        "frames": [
                            {"weight": 0.5, "deltas": {"1": [0.1, 0.2, 0.0]}},
                            {"weight": 1.0, "deltas": {"1": [0.2, 0.4, 0.0], "3": [0.1, 0.0, 0.0]}},
                        ],
                        "animation_keys": [[0.0, 0.0], [12.0, 1.0]],
                    }],
                },
            },
        },
    }
    warnings: list[str] = []

    records = _blend_shape_records(graph, warnings)

    assert warnings == []
    assert len(records) == 1
    fields = records[0].split("\t")
    assert fields[:9] == [
        "MORPHTARGET", "face_shapes", "smile_l", "face_mesh", "4", "0.65", "0.0", "1.0", "2",
    ]
    assert fields[9:15] == ["0.5", "1", "1", "0.1", "0.2", "0.0"]
    assert fields[-5:] == ["2", "0.0", "0.0", "12.0", "1.0"]


def test_native_morph_export_rejects_out_of_range_sparse_vertex():
    graph = {"deformers": [{
        "id": "bad", "mesh_id": "face_mesh", "type": "blend_shape",
        "settings": {"vertex_count": 2, "targets": [{
            "target_id": "bad_shape", "frames": [{"weight": 1.0, "deltas": {"2": [1.0, 0.0, 0.0]}}],
        }]},
    }]}
    warnings: list[str] = []

    assert _blend_shape_records(graph, warnings) == []
    assert "invalid sparse deltas" in warnings[0]


def test_native_morph_export_rejects_duplicate_animation_frames():
    graph = {"deformers": [{
        "id": "bad", "mesh_id": "face_mesh", "type": "blend_shape",
        "settings": {"vertex_count": 2, "targets": [{
            "target_id": "bad_keys",
            "frames": [{"weight": 1.0, "deltas": {"1": [0.1, 0.0, 0.0]}}],
            "animation_keys": [[4.0, 0.0], [4.0, 1.0]],
        }]},
    }]}
    warnings: list[str] = []

    assert _blend_shape_records(graph, warnings) == []
    assert "animation keys" in warnings[0]


def test_facs_controls_export_and_have_editor_native_graph_parity():
    graph = {"metadata": {"facial_rigs": {"hero_face": {
        "rig_id": "hero_face", "blend_shape_deformer_id": "face_shapes",
        "controls": [{
            "control_id": "smile_l", "minimum": 0.0, "maximum": 1.0,
            "outputs": [{"target": "mouthSmileLeft", "scale": 0.8, "combine": "max"}],
        }],
    }}}}
    warnings: list[str] = []

    records = _facs_control_records(graph, warnings)

    assert warnings == []
    assert records == ["FACSCONTROL\thero_face\tface_shapes\tsmile_l\t0.0\t1.0\t1\tmouthSmileLeft\t0.8\tmax"]
    assert "facial.set_control" in SUPPORTED_RUNTIME_GRAPH_OPERATIONS
    registry = create_default_graph_operation_registry()
    handler = registry.resolve("facial.set_control")
    context = GraphExecutionContext()
    assert handler is not None
    assert handler(context=context, rig="hero_face", control="smile_l", value=0.75) == 0.75
    assert context.metadata["facial_controls"]["hero_face"]["smile_l"] == 0.75


def test_facial_look_at_uses_canonical_binocular_solve_and_bounded_state():
    assert "facial.look_at" in SUPPORTED_RUNTIME_GRAPH_OPERATIONS
    handler = create_default_graph_operation_registry().resolve("facial.look_at")
    context = GraphExecutionContext()
    assert handler is not None

    for target_x in (0.3, -0.3, 0.1):
        result = handler(
            context=context, rig="hero_face",
            left_x=-0.032, left_y=1.62, left_z=0.08,
            right_x=0.032, right_y=1.62, right_z=0.08,
            target_x=target_x, target_y=1.78, target_z=1.0,
        )

    controls = context.metadata["facial_controls"]["hero_face"]
    assert result["focus_distance"] > 0.0
    assert controls["eye_look_in_L"] > 0.0
    assert controls["eye_look_out_R"] > 0.0
    assert controls["eye_look_up_L"] > 0.0
    assert len(context.metadata["facial_gaze"]) == 1
    assert len(context.metadata["facial_gaze"]["hero_face"]["controls"]) <= 8


def test_actor_face_controls_and_gaze_keep_the_same_ownership_in_preview_and_build():
    registry = create_default_graph_operation_registry()
    context = GraphExecutionContext(actors={"A": {}, "B": {}})
    values = {"rig": "expressions", "control": "smile", "value": 0.8, "actor": "B"}
    gaze = {
        "rig": "expressions", "actor": "A",
        "left_x": -0.03, "left_y": 1.5, "left_z": 0,
        "right_x": 0.03, "right_y": 1.5, "right_z": 0,
        "target_x": 0.4, "target_y": 1.8, "target_z": 1,
    }
    for operation, args in (("facial.set_control", values), ("facial.look_at", gaze)):
        handler = registry.resolve(operation)
        handler(context=context, **args)
        with pytest.raises(ValueError, match="target does not exist"):
            handler(context=context, **dict(args, actor="Absent"))
        inputs = {key: {"literal": value} for key, value in args.items()}
        row = _graph_arguments(operation, {"inputs": inputs})
        if operation == "facial.look_at":
            assert row[10:] == [38.0, 28.0, "A"]
        else:
            assert row == ["expressions", "smile", 0.8, "B"]
    assert context.metadata == {}
    assert context.actors["B"] == {"facial_controls": {"expressions": {"smile": 0.8}}}
    assert context.actors["A"]["facial_controls"]["expressions"]["eye_look_in_L"] > 0
    assert "smile" not in context.actors["A"]["facial_controls"]["expressions"]
    assert "expressions" in context.actors["A"]["facial_gaze"]
