from __future__ import annotations

import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def _api(tmp_path):
    return TCEditorAPI(
        tmp_path,
        database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"),
    )


def test_constraint_graph_executes_portable_transform_constraints(tmp_path):
    api = _api(tmp_path)
    graph = api.create_first_class_rig_asset("tc.constraint_graph", "HandConstraints", properties={
        "constraints": [{
            "name": "PropToHand", "type": "parent", "source": "hand", "target": "prop",
            "weight": 0.5, "enabled": True,
        }],
    })

    result = api.execute_rig_asset(graph.asset_id, context={"transforms": {
        "hand": {"translation": [4, 2, 0], "rotation": [0, 90, 0], "scale": [2, 2, 2]},
        "prop": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
    }})

    assert result["status"] == "succeeded"
    assert result["transforms"]["prop"] == {
        "translation": [2.0, 1.0, 0.0],
        "rotation": [0.0, 45.0, 0.0],
        "scale": [1.5, 1.5, 1.5],
    }


def test_blend_shape_and_deformer_graph_change_runtime_vertices(tmp_path):
    api = _api(tmp_path)
    smile_target = {
        "target_id": "smile", "name": "Smile",
        "frames": [{"weight": 1.0, "deltas": {"0": [0.0, 1.0, 0.0]}}],
    }
    blend = api.create_first_class_rig_asset("tc.blend_shape_rig", "FaceShapes", properties={
        "vertex_count": 2, "channels": [smile_target],
    })
    deformer = api.create_first_class_rig_asset("tc.deformer_graph", "FaceDeformers", properties={
        "deformers": [{
            "name": "FaceBlend", "type": "blend_shape", "enabled": True,
            "settings": {"targets": [smile_target]},
        }],
    })
    context = {"positions": [[0, 0, 0], [1, 0, 0]], "weights": {"smile": 0.5}}

    blend_result = api.execute_rig_asset(blend.asset_id, context=context)
    deformer_result = api.execute_rig_asset(deformer.asset_id, context=context)

    assert blend_result["positions"][0] == pytest.approx((0.0, 0.5, 0.0))
    assert blend_result["active_targets"] == 1
    assert deformer_result["positions"][0] == pytest.approx((0.0, 0.5, 0.0))
    assert deformer_result["executed_deformers"] == ["FaceBlend"]


def test_pose_correctives_facs_body_controls_and_pose_library_execute(tmp_path):
    api = _api(tmp_path)
    corrective = {
        "name": "ElbowFix", "corrective_id": "elbow_fix", "target_id": "elbow_shape",
        "center": {"elbow_bend": 1.0}, "radius": 0.5, "gain": 1.0,
    }
    correctives = api.create_first_class_rig_asset("tc.corrective_shape_set", "Correctives", properties={
        "shapes": [{"name": "ElbowShape", "deltas": {"0": [0.0, 0.1, 0.0]}}],
        "drivers": [corrective],
    })
    pose_space = api.create_first_class_rig_asset("tc.pose_space_deformer", "PoseSpace", properties={
        "deformers": [{"name": "ElbowPSD", "correctives": [corrective]}],
    })
    face = api.create_first_class_rig_asset("tc.facial_rig", "Face", properties={
        "controls": [{
            "name": "Smile Left", "control_id": "smile_l", "label": "Smile Left",
            "action_unit": "AU12", "region": "mouth", "side": "left",
            "minimum": 0.0, "maximum": 1.0,
            "outputs": [{"target": "mouthSmileLeft", "scale": 1.0, "combine": "add"}],
        }],
        "solver": {"type": "facs"},
    })
    body = api.create_first_class_rig_asset("tc.body_rig", "Body", properties={
        "controls": [{"name": "arm_ik_fk", "minimum": 0.0, "maximum": 1.0, "default": 0.0}],
        "modules": [{"name": "left_arm"}],
    })
    poses = api.create_first_class_rig_asset("tc.pose_library", "HeroPoses", properties={
        "poses": [{"name": "Hero", "controls": {"chest": 10.0, "arm": 20.0}}],
    })

    assert api.execute_rig_asset(correctives.asset_id, context={"pose_values": {"elbow_bend": 1.0}})["weights"]["elbow_shape"] == 1.0
    assert api.execute_rig_asset(pose_space.asset_id, context={"pose_values": {"elbow_bend": 1.0}})["weights"]["elbow_shape"] == 1.0
    assert api.execute_rig_asset(face.asset_id, context={"control_values": {"smile_l": 0.75}})["output"]["shape_weights"]["mouthSmileLeft"] == 0.75
    assert api.execute_rig_asset(body.asset_id, context={"control_values": {"arm_ik_fk": 2.0}})["controls"]["arm_ik_fk"] == 1.0
    assert api.execute_rig_asset(poses.asset_id, context={"pose_name": "Hero", "weight": 0.5})["controls"] == {"chest": 5.0, "arm": 10.0}


def test_control_shapes_and_calibration_are_deterministic_and_public(tmp_path):
    api = _api(tmp_path)
    shapes = api.create_first_class_rig_asset("tc.control_shape_library", "Controls", properties={
        "shapes": [{"name": "Circle", "degree": 3, "cvs": [[1, 0, 0], [0, 1, 0]]}],
    })
    calibration = api.create_first_class_rig_asset("tc.rig_calibration_profile", "HeroCalibration", properties={
        "measurements": {"height": 1.8, "arm_span": 1.75},
        "neutral_pose": {"root": [0, 0, 0]}, "axis_conventions": {"up": "Y"},
    })

    shape_result = api.execute_rig_asset(shapes.asset_id, context={"shape_name": "Circle"})
    calibration_result = api.execute_rig_asset(calibration.asset_id, context={"scale": 2.0})

    assert shape_result["selected_shape"]["name"] == "Circle"
    assert calibration_result["measurements"] == {"height": 3.6, "arm_span": 3.5}
    assert "execute_rig_asset" in api.capability_contract()["rig_operations"]
    for asset in (shapes, calibration):
        assert api.validate_rig_asset(asset.asset_id) == []
        assert api.cook_rig_asset(asset.asset_id).path.read_bytes() == api.cook_rig_asset(asset.asset_id).path.read_bytes()


def test_rig_runtime_is_prompt_accessible():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )

    operation = native_editor_operation_catalog()["native.execute_rig_asset"]
    assert operation.mutates_project is False
    assert native_editor_operation_from_text("Debug this facial rig with the current control values") == "native.execute_rig_asset"


def test_definition_mapping_and_module_execute_portably(tmp_path):
    api = _api(tmp_path)
    definition = api.create_first_class_rig_asset("tc.rig_definition", "HeroRig", properties={
        "match_mode": "custom",
        "joints": [{"name": "root", "parent": ""}, {"name": "hand_l", "parent": "root"}],
        "controls": [{"name": "hand_open", "minimum": 0.0, "maximum": 1.0, "default": 0.0}],
    })
    mapping = api.create_first_class_rig_asset("tc.rig_mapping", "HeroMapping", properties={
        "match_mode": "custom", "roles": {"Root": "root", "LeftHand": "hand_l"}, "confidence": 1.0,
    })
    module = api.create_first_class_rig_asset("tc.rig_module", "FingerModule", properties={
        "module_type": "hand", "nodes": [{"name": "finger_solver"}],
        "inputs": [{"name": "curl"}], "outputs": [{"name": "finger_curl", "scale": 2.0}],
        "settings": {"operation": "sum"},
    })

    definition_result = api.execute_rig_asset(definition.asset_id, context={"control_values": {"hand_open": 2.0}})
    mapping_result = api.execute_rig_asset(mapping.asset_id, context={"scene_nodes": ["root", "hand_l"]})
    module_result = api.execute_rig_asset(module.asset_id, context={"inputs": {"curl": 0.25, "offset": 0.25}})

    assert definition_result["roots"] == ["root"]
    assert definition_result["control_values"]["hand_open"] == 1.0
    assert mapping_result["mapping"] == {"Root": "root", "LeftHand": "hand_l"}
    assert mapping_result["missing_roles"] == []
    assert module_result["outputs"] == {"finger_curl": 1.0}


def test_rig_test_pose_muscles_and_retarget_execute_portably(tmp_path):
    api = _api(tmp_path)
    tests = api.create_first_class_rig_asset("tc.rig_test_pose_set", "RigTests", properties={
        "tests": [{"name": "Neutral", "expected": {"root_y": 0.0, "arm": 45.0}, "tolerance": 0.01}],
    })
    muscles = api.create_first_class_rig_asset("tc.muscle_rig", "HeroMuscles", properties={
        "muscles": [{"name": "biceps_l", "activation_driver": "elbow_l", "bulge": 1.5, "slide": 0.2}],
        "tissue_layers": [{"name": "skin", "stiffness": 0.8}],
    })
    retarget = api.create_first_class_rig_asset("tc.retarget_profile", "HeroRetarget", properties={
        "chain_mapping": [{"source": "arm_l", "target": "upperarm_l", "translation_mode": "scaled", "weight": 1.0}],
        "target_pose": {"upperarm_l": {"translation": [0, 0, 0], "rotation": [0, 0, 0]}},
        "root_settings": {"scale": 2.0},
    })

    test_result = api.execute_rig_asset(tests.asset_id, context={"pose_values": {"root_y": 0.0, "arm": 45.005}})
    muscle_result = api.execute_rig_asset(muscles.asset_id, context={"driver_values": {"elbow_l": 0.5}})
    retarget_result = api.execute_rig_asset(retarget.asset_id, context={"source_pose": {
        "arm_l": {"translation": [1, 2, 3], "rotation": [10, 20, 30]},
    }})

    assert test_result["passed"] is True
    assert muscle_result["muscles"]["biceps_l"] == {
        "activation": 0.5, "bulge": 0.75, "slide": 0.1, "jiggle": 0.0,
    }
    assert retarget_result["target_pose"]["upperarm_l"] == {
        "translation": [2.0, 4.0, 6.0], "rotation": [10.0, 20.0, 30.0],
    }


def test_deformer_graph_stops_at_first_bake_and_keeps_valid_prefix(tmp_path):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation

    api = _api(tmp_path)
    target = {"name": "shape", "frames": [{"weight": 1., "deltas": {"0": [0., 0., .3]}}]}
    shape = {"name": "Lift", "native_id": "lift", "type": "blend_shape", "targets": [target]}
    graph = api.create_first_class_rig_asset("tc.deformer_graph", "Weighted", properties={
        "deformers": [
            {"name": "Slide", "type": "muscle", "bake_policy": "geometry_cache"},
            {"name": "Inactive", "type": "opaque", "enabled": False},
            dict(shape, name="End", native_id="end"), shape,
        ],
        "evaluation_order": ["lift", "Slide", "end"],
    })
    context = {"positions": [[1., 0., 0.]], "weights": {"shape": 1.}}
    receipt = api.execute_rig_asset(graph.asset_id, context=context)
    assert receipt["status"] == "partial" and not receipt["success"]
    assert receipt["executed_deformers"] == ["Lift"]
    assert receipt["resume_from"] == "Slide"
    assert [s["name"] for s in receipt["skipped_deformers"]] == ["Slide", "End"]
    assert receipt["skipped_deformers"][0]["bake_policy"] == "geometry_cache"
    assert "Slide" in receipt["skipped_deformers"][1]["reason"]
    assert receipt["positions"] == [(1., 0., .3)]
    assert context["positions"] == [[1., 0., 0.]]
    with pytest.raises(ValueError, match="Slide"):
        execute_native_editor_operation(str(tmp_path), api.database, "native.execute_rig_asset",
                                        {"asset_id": graph.asset_id, "context": context})


def test_required_deformer_cannot_be_ignored_or_reordered():
    from tech_connector.game_engine.runtime.rig_asset_runtime_service import execute_rig_asset
    from tech_connector.services.execution_contracts import receipt_problem

    graph = {"deformers": [{"name": "Smooth", "type": "delta_mush"}]}
    result = execute_rig_asset("tc.deformer_graph", graph, {"positions": [[0., 0., 0.]]})
    assert result["status"] == "requires_bake" and receipt_problem(result, require_signal=False)
    assert result["executed_deformers"] == []
    for order in [["missing"], ["Smooth", "Smooth"]]:
        with pytest.raises(ValueError, match="evaluation_order"):
            execute_rig_asset("tc.deformer_graph", dict(graph, evaluation_order=order))
