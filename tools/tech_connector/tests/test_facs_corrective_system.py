import pytest

from tech_connector.game_engine.authoring.facs_facial_rig_service import (
    FACSControl,
    FACSOutput,
    apply_facs_controls,
    attach_facs_facial_rig,
    build_facs_facial_rig,
    default_facs_controls,
    evaluate_facs_controls,
    facs_dcc_contract,
)
from tech_connector.game_engine.authoring.pose_space_deformer_service import (
    PoseSpaceCorrective,
    evaluate_pose_space_correctives,
)
from tech_connector.game_engine.authoring.facial_performance_service import (
    build_viseme_curves, evaluate_viseme_curves, evaluate_wrinkle_drivers,
    solve_eye_gaze, solve_tongue_chain,
)
from tech_connector.game_engine.deformation.blend_shape import (
    BlendShapeFrame,
    BlendShapeTarget,
    attach_blend_shape_deformer,
)
from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def test_default_facs_catalog_covers_core_action_units_bilaterally():
    controls = default_facs_controls()
    action_units = {control.action_unit for control in controls}

    assert len(controls) >= 35
    assert {"AU1", "AU2", "AU4", "AU6", "AU12", "AU26", "AU43"} <= action_units
    assert {control.side for control in controls} == {"left", "right", "center"}
    assert len({control.control_id for control in controls}) == len(controls)


def test_facs_solver_combines_controls_and_multi_driver_corrective():
    controls = (
        FACSControl("smile_L", "Smile Left", "AU12", "mouth", "left", outputs=(FACSOutput("smile", combine="max"),)),
        FACSControl("blink_L", "Blink Left", "AU43", "eye", "left", outputs=(FACSOutput("blink_l", combine="replace"),)),
    )
    rig = build_facs_facial_rig(
        controls=controls,
        correctives=({
            "corrective_id": "smile_blink_l", "target_id": "corr_smile_blink_l",
            "center": {"smile_L": 1.0, "blink_L": 1.0}, "radius": 0.35,
        },),
    )

    solved = evaluate_facs_controls(rig, {"smile_L": 1.0, "blink_L": 1.0})

    assert solved["shape_weights"]["smile"] == 1.0
    assert solved["shape_weights"]["blink_l"] == 1.0
    assert solved["corrective_weights"]["corr_smile_blink_l"] == pytest.approx(1.0)


def test_pose_space_rbf_falls_off_and_supports_compound_pose_vectors():
    corrective = PoseSpaceCorrective(
        "elbow_bend_twist", "corr_elbow", {"elbow_bend": 1.0, "forearm_twist": 0.5},
        radius=0.5, kernel="gaussian",
    )
    center = evaluate_pose_space_correctives((corrective,), {"elbow_bend": 1.0, "forearm_twist": 0.5})
    away = evaluate_pose_space_correctives((corrective,), {"elbow_bend": 0.0, "forearm_twist": 0.0})

    assert center["corr_elbow"] == pytest.approx(1.0)
    assert 0.0 < away["corr_elbow"] < center["corr_elbow"]


def test_attached_facs_rig_drives_existing_blend_shape_stack():
    graph = EditableRigGraph()
    targets = (
        BlendShapeTarget("smile", "Smile", (BlendShapeFrame(1.0, {0: (0.1, 0.0, 0.0)}),), minimum=0.0),
        BlendShapeTarget("blink_l", "Blink Left", (BlendShapeFrame(1.0, {1: (0.0, -0.1, 0.0)}),), minimum=0.0),
        BlendShapeTarget("corr_smile_blink_l", "Smile Blink Corrective", (BlendShapeFrame(1.0, {2: (0.0, 0.05, 0.0)}),), minimum=0.0),
    )
    attach_blend_shape_deformer(graph, "face_mesh", 3, targets, deformer_id="face_shapes")
    rig = build_facs_facial_rig(
        controls=(
            FACSControl("smile_L", "Smile Left", "AU12", "mouth", "left", outputs=(FACSOutput("smile"),)),
            FACSControl("blink_L", "Blink Left", "AU43", "eye", "left", outputs=(FACSOutput("blink_l"),)),
        ),
        blend_shape_deformer_id="face_shapes",
        correctives=({
            "corrective_id": "combo", "target_id": "corr_smile_blink_l",
            "center": {"smile_L": 1.0, "blink_L": 1.0}, "radius": 0.3,
        },),
    )
    attach_facs_facial_rig(graph, rig)

    result = apply_facs_controls(graph, "face_facs", {"smile_L": 1.0, "blink_L": 1.0})
    weights = graph.deformers["face_shapes"]["settings"]["weights"]

    assert result["corrective_weights"]["corr_smile_blink_l"] == pytest.approx(1.0)
    assert weights == {"smile": 1.0, "blink_l": 1.0, "corr_smile_blink_l": 1.0}
    assert graph.deformers["face_shapes"]["settings"]["driver_values"] == {"smile_L": 1.0, "blink_L": 1.0}


@pytest.mark.parametrize("destination", ["maya", "blender", "houdini", "unreal", "unity"])
def test_facs_contract_has_native_or_baked_dcc_path(destination):
    contract = facs_dcc_contract(build_facs_facial_rig(), destination)
    assert contract["destination"] == destination
    assert contract["control_count"] >= 35
    assert contract["preserve_action_units"] is True
    assert contract["native_mapping"]


def test_editor_api_creates_editable_facs_and_pose_space_assets(tmp_path):
    api = TCEditorAPI(tmp_path)

    facial = api.create_facs_facial_rig("HeroFace")
    pose_space = api.create_pose_space_deformer("HeroFaceCorrectives", ({
        "corrective_id": "smile_blink", "target_id": "corr_smile_blink",
        "center": {"smile_L": 1.0, "blink_L": 1.0}, "radius": 0.4,
    },))

    facial_values = api.rig_assets.properties(facial.asset_id)
    pose_values = api.rig_assets.properties(pose_space.asset_id)
    assert facial_values["solver"]["type"] == "facs"
    assert len(facial_values["controls"]) >= 35
    assert facial_values["facs_schema"] == "tech_connector.facs_facial_rig.v1"
    assert pose_values["deformers"][0]["evaluation"] == "multi_driver_rbf"


def test_viseme_curves_coarticulate_and_normalize_speech_shapes():
    curves = build_viseme_curves([
        {"phoneme": "M", "start": 0.10, "end": 0.18},
        {"phoneme": "AA", "start": 0.17, "end": 0.34},
    ])
    values = evaluate_viseme_curves(curves, 0.175)
    assert values["viseme_mbp"] > 0.0
    assert values["viseme_aa"] > 0.0
    assert sum(value for key, value in values.items() if key.startswith("viseme_")) <= 1.000001
    assert values["jaw_open"] > 0.0


def test_wrinkles_eye_gaze_and_tongue_share_bounded_performance_controls():
    wrinkles = evaluate_wrinkle_drivers({"smile_l": 1.0, "cheek_squint_l": 0.5})
    assert wrinkles["nasolabial_l"]["activation"] == 0.8
    gaze = solve_eye_gaze((-0.03, 1.7, 0.0), (0.03, 1.7, 0.0), (0.0, 1.8, 2.0))
    assert abs(gaze["left"]["yaw"]) <= 38.0
    assert gaze["left"]["yaw"] != gaze["right"]["yaw"]
    assert gaze["focus_distance"] > 0.0
    assert all("upper_lid_follow" in gaze[side] for side in ("left", "right"))
    tongue = solve_tongue_chain(4, curl=1.0, side=-0.5, extension=0.75)
    assert len(tongue["joints"]) == 4
    assert tongue["joints"][-1]["pitch"] == 42.0
    assert tongue["volume_preserving"] is True
    assert all(row["volume_determinant"] == pytest.approx(1.0) for row in tongue["joints"])
