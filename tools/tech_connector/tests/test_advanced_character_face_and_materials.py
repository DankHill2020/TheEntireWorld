from __future__ import annotations

from pathlib import Path
import math
from time import perf_counter

import pytest

from tech_connector import api
from tech_connector.game_engine.assets.character_surface_material_service import (
    compile_character_surface_bindings,
    compile_character_surface_material_set,
    default_character_surface_material_set,
    evaluate_eye_pupil_adaptation,
    evaluate_character_surface_materials,
    infer_character_surface_bindings,
    resolve_character_surface_runtime_profile,
    validate_character_surface_bindings,
    validate_character_surface_material_set,
)
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.rig_asset_service import validate_rig_asset
from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
    build_facial_corrective_joint_rig,
    calibrate_facial_corrective_joint_rig,
    evaluate_facial_corrective_joints,
    resolve_facial_control_interactions,
)
from tech_connector.game_engine.authoring.facs_facial_rig_service import (
    build_facial_dcc_application_plan,
    build_facial_dcc_transfer_package,
    build_facs_facial_rig,
    compile_facs_evaluation_plan,
    default_facs_controls,
    evaluate_facs_controls,
    validate_facial_dcc_transfer_package,
    verify_facial_dcc_readback,
)
from tech_connector.game_engine.runtime.tc_player_build_service import _facs_control_records
from tech_connector.game_engine.assets.starter_character_service import (
    _starter_facial_corrective_rows,
    _world_joint_positions,
)
from tech_connector.game_engine.authoring.tc_rig_template_service import expanded_tc_rig_template_joints
from tech_connector.game_engine.authoring.facial_performance_service import (
    evaluate_facial_performance,
    eye_gaze_facs_controls,
    solve_eye_gaze,
    solve_tongue_chain,
    solve_tongue_oral_contact,
)


def test_binocular_gaze_drives_facs_lids_and_eye_materials_as_one_safe_evaluation() -> None:
    rig = build_facs_facial_rig()
    rig["surface_material_profile"] = default_character_surface_material_set()
    result = evaluate_facial_performance(
        rig,
        left_eye_position=(-0.032, 1.62, 0.08),
        right_eye_position=(0.032, 1.62, 0.08),
        gaze_target=(0.30, 1.78, 1.0),
        eye_wetness=0.85,
    )

    assert result["controls"]["eye_look_in_L"] > 0.0
    assert result["controls"]["eye_look_out_R"] > 0.0
    assert result["controls"]["eye_look_up_L"] > 0.0
    assert result["shape_weights"]["eyeLookInLeft"] > 0.0
    assert result["eye_region"]["collision_safe"] is True
    assert all(row["lid_aperture"] >= 0.04 for row in result["eye_region"]["eyes"].values())
    assert result["surface_materials"]["eyes"]["tearline_opacity"] > 0.0


def test_eye_gaze_respects_animator_override_and_clamps_closed_lid_contact() -> None:
    gaze = solve_eye_gaze((-0.03, 1.6, 0.0), (0.03, 1.6, 0.0), (0.4, 0.8, 0.5))
    eye = eye_gaze_facs_controls(
        gaze,
        existing_controls={"eye_look_out_L": 0.75, "blink_L": 1.0, "lid_tighten_L": 1.0},
        minimum_lid_aperture=0.06,
    )

    assert "eye_look_out_L" not in eye["generated_controls"]
    assert eye["eyes"]["left"]["lid_aperture"] == pytest.approx(0.06)
    assert eye["eyes"]["left"]["collision_limited"] is True
    assert eye["collision_safe"] is True


def test_tongue_oral_contact_preserves_volume_and_bounds_aggressive_motion() -> None:
    tongue = solve_tongue_chain(7, curl=1.0, side=1.0, extension=1.0)
    closed = solve_tongue_oral_contact(tongue, jaw_open=0.0)
    opened = solve_tongue_oral_contact(tongue, jaw_open=1.0)

    assert closed["collision_safe"] is True
    assert closed["volume_preserving"] is True
    assert closed["correction_count"] > 0
    half_width = closed["cavity"]["width_m"] * 0.5 - closed["cavity"]["minimum_clearance_m"]
    for row in closed["joints"]:
        x, y, z = row["local_position"]
        assert abs(x) <= half_width + 1.0e-9
        assert abs(y) <= 0.028 * 0.5 - 0.0015 + 1.0e-9
        assert -0.0015 <= z <= closed["cavity"]["maximum_forward_m"]
        assert row["volume_determinant"] == pytest.approx(1.0)
    assert opened["cavity"]["maximum_forward_m"] > closed["cavity"]["maximum_forward_m"]
    assert opened["cavity"]["palate_y_m"] == closed["cavity"]["palate_y_m"]
    assert opened["cavity"]["mouth_floor_y_m"] < closed["cavity"]["mouth_floor_y_m"]


def test_tongue_oral_contact_is_in_unified_face_and_rejects_invalid_cavities() -> None:
    rig = build_facs_facial_rig()
    result = evaluate_facial_performance(
        rig, {"jaw_open": 0.2}, tongue_joint_count=5,
        tongue_curl=0.9, tongue_side=-1.0, tongue_extension=1.0,
    )
    assert result["tongue_oral_contact"]["collision_safe"] is True
    assert result["tongue_oral_contact"]["correction_count"] > 0
    tongue = solve_tongue_chain(5)
    with pytest.raises(ValueError, match="physically usable"):
        solve_tongue_oral_contact(tongue, cavity_width_m=0.001)


def test_combined_facial_controls_reconcile_opposition_contact_and_opening() -> None:
    result = resolve_facial_control_interactions({
        "jaw_left": 0.8, "jaw_right": 0.3,
        "eye_look_up_L": 0.7, "eye_look_down_L": 0.2,
        "blink_L": 0.75, "upper_lid_raise_L": 0.8,
        "jaw_open": 0.9, "lips_part": 0.7, "lip_press": 1.0,
    })

    assert result["controls"]["jaw_left"] == pytest.approx(0.5)
    assert result["controls"]["jaw_right"] == 0.0
    assert result["controls"]["eye_look_up_L"] == pytest.approx(0.5)
    assert result["controls"]["eye_look_down_L"] == 0.0
    assert result["controls"]["upper_lid_raise_L"] < 0.3
    assert result["controls"]["lip_press"] < 0.2
    assert {row["type"] for row in result["reconciled"]} == {
        "opposed_direction", "lid_contact", "lip_contact",
    }

    rig = build_facs_facial_rig()
    evaluated = evaluate_facs_controls(rig, {
        "eye_look_up_L": 0.7, "eye_look_down_L": 0.2,
        "blink_L": 0.75, "upper_lid_raise_L": 0.8,
    })
    assert evaluated["shape_weights"]["eyeLookDownLeft"] == 0.0
    assert evaluated["control_interactions"]["reconciled_count"] == 2


def test_character_surface_response_adapts_pupil_tear_film_and_skin_oil_physically() -> None:
    profile = default_character_surface_material_set()
    dark = evaluate_eye_pupil_adaptation(
        profile["eye_iris"], scene_luminance_lux=0.02,
        previous_pupil_radius=0.34, delta_seconds=0.5,
    )
    bright = evaluate_eye_pupil_adaptation(
        profile["eye_iris"], scene_luminance_lux=12_000.0,
        focus_distance_m=0.25, previous_pupil_radius=dark["pupil_radius"], delta_seconds=0.5,
    )
    assert dark["pupil_radius"] > 0.34
    assert bright["pupil_radius"] < dark["pupil_radius"]
    assert bright["near_focus"] is True

    result = evaluate_character_surface_materials(
        profile, {"blink_L": 1.0}, scene_luminance_lux=500.0,
        previous_pupil_radius=0.5, delta_seconds=0.1,
        eye_wetness=0.75, skin_flush=0.6, skin_moisture=0.8,
    )
    assert result["eyes"]["pupil_adaptation"]["scene_luminance_lux"] == 500.0
    assert result["eyes"]["tear_film_replenishment"] > 0.0
    assert result["eyes"]["wetness"] > 0.75
    assert result["skin"]["oil_roughness"] < profile["skin"]["oil_roughness"]
    assert result["skin"]["primary_specular"] > profile["skin"]["primary_specular"]

    with pytest.raises(ValueError, match="finite"):
        evaluate_character_surface_materials(profile, {}, skin_moisture=float("nan"))


def test_compiled_facial_plan_reuses_validated_static_data_without_quality_loss() -> None:
    rig = build_facs_facial_rig()
    plan = compile_facs_evaluation_plan(rig)
    assert isinstance(plan["controls"], tuple)
    assert isinstance(plan["corrective_joint_plan"]["joints"], tuple)
    assert isinstance(plan["corrective_joint_plan"]["drivers"], tuple)

    controls = {"smile_L": 0.82, "blink_L": 0.35, "jaw_open": 0.4}
    baseline = evaluate_facs_controls(rig, controls)
    compiled = evaluate_facs_controls(rig, controls, evaluation_plan=plan)
    assert compiled["shape_weights"] == baseline["shape_weights"]
    assert compiled["joint_transforms"] == baseline["joint_transforms"]

    started = perf_counter()
    for _index in range(200):
        evaluate_facs_controls(rig, controls, evaluation_plan=plan, lod_level=1)
    assert (perf_counter() - started) < 1.5


def test_public_and_editor_apis_expose_fast_eye_and_interaction_contracts(tmp_path: Path) -> None:
    rig = build_facs_facial_rig()
    plan = api.compile_facial_evaluation_plan(rig)
    gaze = api.solve_eye_gaze((-0.03, 0.08, 0.08), (0.03, 0.08, 0.08), (0.2, 0.15, 1.0))
    eye_controls = api.evaluate_eye_gaze_controls(gaze)
    pupil = api.evaluate_eye_pupil_adaptation(
        default_character_surface_material_set()["eye_iris"],
        scene_luminance_lux=250.0, previous_pupil_radius=0.45, delta_seconds=0.1,
    )
    interactions = api.resolve_facial_control_interactions({"jaw_left": 0.8, "jaw_right": 0.3})

    assert plan["schema"].endswith("evaluation_plan")
    assert eye_controls["collision_safe"] is True
    assert pupil["pupil_radius"] > 0.0
    assert interactions["controls"]["jaw_left"] == pytest.approx(0.5)

    editor = TCEditorAPI(tmp_path)
    operations = set(editor.capability_contract()["rigging_facial_operations"])
    assert {
        "compile_facial_evaluation_plan", "evaluate_eye_gaze_controls",
        "evaluate_eye_pupil_adaptation", "resolve_facial_control_interactions",
    } <= operations
    assert editor.evaluate_eye_gaze_controls(editor.solve_eye_gaze(
        (-0.03, 0.08, 0.08), (0.03, 0.08, 0.08), (0.2, 0.15, 1.0),
    ))["collision_safe"] is True


def test_default_facs_surface_covers_arkit_52_targets() -> None:
    rig = build_facs_facial_rig()
    targets = {
        output["target"]
        for control in rig["controls"]
        for output in control["outputs"]
    }
    expected = {
        "eyeBlinkLeft", "eyeBlinkRight", "eyeLookDownLeft", "eyeLookDownRight",
        "eyeLookInLeft", "eyeLookInRight", "eyeLookOutLeft", "eyeLookOutRight",
        "eyeLookUpLeft", "eyeLookUpRight", "eyeSquintLeft", "eyeSquintRight",
        "eyeWideLeft", "eyeWideRight", "jawForward", "jawLeft", "jawRight", "jawOpen",
        "mouthClose", "mouthFunnel", "mouthPucker", "mouthLeft", "mouthRight",
        "mouthSmileLeft", "mouthSmileRight", "mouthFrownLeft", "mouthFrownRight",
        "mouthDimpleLeft", "mouthDimpleRight", "mouthStretchLeft", "mouthStretchRight",
        "mouthRollLower", "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper",
        "mouthPressLeft", "mouthPressRight", "mouthLowerDownLeft", "mouthLowerDownRight",
        "mouthUpperUpLeft", "mouthUpperUpRight", "browDownLeft", "browDownRight",
        "browInnerUp", "browOuterUpLeft", "browOuterUpRight", "cheekPuff",
        "cheekSquintLeft", "cheekSquintRight", "noseSneerLeft", "noseSneerRight", "tongueOut",
    }
    assert expected <= targets
    assert len(default_facs_controls()) >= 52


def test_corrective_joint_rig_is_symmetric_hierarchical_and_bounded() -> None:
    rig = build_facial_corrective_joint_rig()
    joint_ids = {row["joint_id"] for row in rig["joints"]}
    assert len(rig["joints"]) >= 40
    assert len(rig["drivers"]) >= 40
    assert "lip_corner_l_corrective" in joint_ids
    assert "lip_corner_r_corrective" in joint_ids
    joint_rows = {row["joint_id"]: row for row in rig["joints"]}
    assert joint_rows["face_root"]["bind_translation"] != [0.0, 0.0, 0.0]
    assert joint_rows["lip_corner_l_corrective"]["bind_translation"][0] == pytest.approx(
        -joint_rows["lip_corner_r_corrective"]["bind_translation"][0]
    )

    solution = evaluate_facial_corrective_joints(
        rig, {"smile_L": 1.0, "smile_R": 1.0, "jaw_open": 1.0},
    )
    left = solution["joint_transforms"]["lip_corner_l_corrective"]
    right = solution["joint_transforms"]["lip_corner_r_corrective"]
    assert left["translation"][0] == pytest.approx(-right["translation"][0])
    assert left["translation"][1] == pytest.approx(right["translation"][1])
    assert solution["joint_transforms"]["jaw_corrective"]["rotation"][0] == pytest.approx(22.0)
    assert all(0.5 <= axis <= 1.5 for row in solution["joint_transforms"].values() for axis in row["scale"])
    for row in solution["joint_transforms"].values():
        assert row["scale"][0] * row["scale"][1] * row["scale"][2] == pytest.approx(1.0, abs=0.03)

    controls = {"brow_inner_up": 1.0, "smile_L": 1.0, "jaw_open": 1.0}
    active_by_lod = [
        len(evaluate_facial_corrective_joints(rig, controls, lod_level=level)["active_drivers"])
        for level in range(4)
    ]
    assert active_by_lod[0] > active_by_lod[1] > active_by_lod[2] > active_by_lod[3] == 0


def test_corrective_joint_rig_calibrates_to_character_landmarks_and_scales_motion() -> None:
    rig = build_facial_corrective_joint_rig()
    calibrated = calibrate_facial_corrective_joint_rig(rig, {
        "eye_left": (0.04, 0.08, 0.10), "eye_right": (-0.04, 0.08, 0.10),
        "nose_tip": (0.0, 0.01, 0.16), "mouth_corner_left": (0.055, -0.045, 0.12),
        "mouth_corner_right": (-0.055, -0.045, 0.12),
    })

    assert calibrated["calibration"]["matched_count"] == 5
    assert calibrated["calibration"]["uniform_scale"] == pytest.approx(0.08 / 0.13)
    rows = {row["joint_id"]: row for row in calibrated["joints"]}
    assert rows["eye_ball_l_corrective"]["bind_translation"] != rows["eye_ball_r_corrective"]["bind_translation"]
    result = evaluate_facial_corrective_joints(calibrated, {"smile_L": 1.0, "smile_R": 1.0})
    assert result["joint_transforms"]["lip_corner_l_corrective"]["translation"][0] > 0.055


def test_corrective_joint_solver_clamps_combined_expression_instability() -> None:
    rig = build_facial_corrective_joint_rig(
        joints=[{
            "joint_id": "stress_cheek", "parent_id": "head", "region": "cheek",
            "side": "center", "bind_translation": (0.0, 0.0, 0.0),
        }],
        drivers=[{
            "driver_id": "stress_a", "control_id": "stress_a", "joint_id": "stress_cheek",
            "translation": (1.0, 1.0, 1.0), "rotation": (90.0, 90.0, 90.0),
            "scale": (0.5, 0.5, 0.5),
        }, {
            "driver_id": "stress_b", "control_id": "stress_b", "joint_id": "stress_cheek",
            "translation": (1.0, -1.0, 1.0), "rotation": (90.0, -90.0, 90.0),
            "scale": (0.5, 0.5, 0.5),
        }],
    )
    result = evaluate_facial_corrective_joints(rig, {"stress_a": 1.0, "stress_b": 1.0})
    transform = result["joint_transforms"]["stress_cheek"]
    assert math.dist(transform["translation"], (0.0, 0.0, 0.0)) <= 0.0260001
    assert all(abs(value) <= 24.0 for value in transform["rotation"])
    assert transform["scale"][0] * transform["scale"][1] * transform["scale"][2] == pytest.approx(1.0, abs=0.03)
    assert result["stability"]["saturated_joints"] == ["stress_cheek"]
    assert result["stability"]["maximum_translation_m"] <= 0.0260001
    assert result["stability"]["maximum_volume_error"] < 0.03
    with pytest.raises(ValueError, match="must be finite"):
        evaluate_facial_corrective_joints(rig, {"stress_a": float("nan")})


def test_starter_corrective_joints_have_anatomical_bind_pivots() -> None:
    rows = expanded_tc_rig_template_joints() + _starter_facial_corrective_rows()
    positions = _world_joint_positions(rows)
    assert positions["face_root"] != positions["tc_head"]
    assert positions["lip_corner_l_corrective"] != positions["lip_corner_r_corrective"]
    assert positions["tongue_tip_corrective"][2] > positions["tongue_base_corrective"][2]


def test_facs_solver_emits_shapes_correctives_and_joint_transforms() -> None:
    rig = build_facs_facial_rig(correctives=({
        "corrective_id": "smile_jaw", "target_id": "smileJawCorrective",
        "center": {"smile_L": 1.0, "jaw_open": 1.0}, "radius": 0.4,
    },))
    result = evaluate_facs_controls(rig, {"smile_L": 1.0, "jaw_open": 1.0})
    assert result["shape_weights"]["mouthSmileLeft"] == pytest.approx(1.0)
    assert result["corrective_weights"]["smileJawCorrective"] == pytest.approx(1.0)
    assert result["joint_transforms"]["jaw_corrective"]["rotation"][0] > 0.0
    assert result["active_joint_drivers"]


def test_facial_corrective_joint_drivers_compile_for_native_runtime() -> None:
    rig = build_facs_facial_rig(blend_shape_deformer_id="hero_face")
    warnings: list[str] = []
    records = _facs_control_records({
        "metadata": {"facial_rigs": {"hero": rig}},
    }, warnings)
    control_records = [row for row in records if row.startswith("FACSCONTROL\t")]
    joint_records = [row for row in records if row.startswith("FACSJOINTDRIVER\t")]
    oral_records = [row for row in records if row.startswith("ORALCAVITY\t")]
    assert len(control_records) >= 52
    assert len(joint_records) >= 80
    assert all(len(row.split("\t")) == 16 for row in joint_records)
    assert {int(row.rsplit("\t", 1)[-1]) for row in joint_records} == {0, 1, 2}
    assert any("eye_look_up_L" in row and "eye_ball_l_corrective" in row for row in joint_records)
    assert len(oral_records) == 1
    assert "tongue_base_corrective" in oral_records[0]
    assert "tongue_tip_corrective" in oral_records[0]
    assert not warnings


def test_character_surface_profile_covers_skin_eyes_mouth_hair_and_dynamic_outputs() -> None:
    profile = default_character_surface_material_set()
    assert validate_character_surface_material_set(profile) == []
    assert set(profile) >= {
        "skin", "eye_sclera", "eye_iris", "eye_cornea", "tearline",
        "eye_occlusion", "eye_caruncle", "teeth", "tongue", "gums", "saliva",
        "hair", "eyelashes", "eyebrows",
    }
    result = evaluate_character_surface_materials(
        profile, {"smile_l": 1.0, "blink_L": 0.5},
        pupil_response=0.25, skin_flush=0.4, eye_wetness=0.8,
    )
    assert result["skin"]["wrinkle_regions"]["nasolabial_l"]["activation"] > 0.0
    assert profile["eye_iris"]["pupil_min"] <= result["eyes"]["pupil_radius"] <= profile["eye_iris"]["pupil_max"]
    assert result["eyes"]["tearline_opacity"] > 0.0
    assert len(compile_character_surface_material_set(profile)) > 1_000
    assert b'"eye_refraction":false' in compile_character_surface_material_set(profile, platform="mobile")
    exposed = evaluate_character_surface_materials(
        profile, {"jaw_open": 0.8, "tongue_out": 1.0}, eye_wetness=1.0,
    )["mouth"]
    assert exposed["exposure"] == 1.0
    assert exposed["saliva_stretch"] == 1.0
    assert exposed["tongue_wetness"] < profile["tongue"]["wetness"]
    assert exposed["teeth_roughness"] > profile["teeth"]["roughness"]


def test_character_surface_quality_lods_are_explicit_and_platform_safe() -> None:
    profile = default_character_surface_material_set(quality="cinematic")
    assert resolve_character_surface_runtime_profile(profile, distance_m=1.0)["quality"] == "cinematic"
    assert resolve_character_surface_runtime_profile(profile, distance_m=5.0)["quality"] == "high"
    assert resolve_character_surface_runtime_profile(profile, distance_m=12.0)["quality"] == "medium"
    far = resolve_character_surface_runtime_profile(profile, distance_m=25.0)
    assert far["quality"] == "low"
    assert far["fallback_active"] == "pbr_baked_scatter"
    mobile = resolve_character_surface_runtime_profile(profile, platform="android")
    assert mobile["quality"] == "mobile"
    assert mobile["eye_refraction"] is False
    assert mobile["strand_hair"] is False
    compiled = compile_character_surface_material_set(profile, platform="desktop", quality="medium")
    assert b'"compiled_quality":"medium"' in compiled
    assert api.resolve_character_surface_material_lod(profile, distance_m=9.0)["quality"] == "medium"
    assert TCEditorAPI.resolve_character_surface_material_lod(profile, platform="web")["quality"] == "mobile"
    with pytest.raises(ValueError):
        resolve_character_surface_runtime_profile(profile, distance_m=-1.0)


def test_imported_character_surface_slots_infer_specific_roles_and_block_ambiguous_eyes() -> None:
    slots = [
        {"mesh_id": "Body_Geo", "slot_name": "FaceSkin", "material_name": "M_Skin"},
        {"mesh_id": "EyeWhite_L", "slot_name": "Sclera", "material_name": "M_EyeWhite"},
        {"mesh_id": "Iris_L", "slot_name": "PupilIris", "material_name": "M_Iris"},
        {"mesh_id": "EyeWet_L", "slot_name": "Cornea", "material_name": "M_EyeWet"},
        {"mesh_id": "Mouth", "slot_name": "Teeth", "material_name": "M_Enamel"},
        {"mesh_id": "Mouth", "slot_name": "Tongue", "material_name": "M_Tongue"},
        {"mesh_id": "Mouth", "slot_name": "Gingiva", "material_name": "M_Gums"},
        {"mesh_id": "Scalp", "slot_name": "Hair", "material_name": "M_Hair"},
        {"mesh_id": "Lashes", "slot_name": "EyeLashes", "material_name": "M_Lashes"},
        {"mesh_id": "Brows", "slot_name": "EyeBrows", "material_name": "M_Brows"},
    ]
    plan = infer_character_surface_bindings(slots)
    assert not [issue for issue in validate_character_surface_bindings(plan) if issue["severity"] == "error"]
    assert {row["surface"] for row in plan["bindings"]} >= {
        "skin", "eye_sclera", "eye_iris", "eye_cornea", "teeth", "tongue", "gums",
        "hair", "eyelashes", "eyebrows",
    }
    assert len(compile_character_surface_bindings(plan)) > 1_000

    ambiguous = infer_character_surface_bindings([
        {"mesh_id": "EyeMesh", "slot_name": "Eye", "material_name": "M_Eye"},
    ])
    assert ambiguous["bindings"][0]["status"] == "needs_review"
    with pytest.raises(ValueError, match="Invalid character surface bindings"):
        compile_character_surface_bindings(ambiguous)
    resolved = infer_character_surface_bindings(
        [{"mesh_id": "EyeMesh", "slot_name": "Eye", "material_name": "M_Eye"}],
        overrides={"EyeMesh::Eye": "eye_sclera"},
    )
    assert resolved["bindings"][0]["surface"] == "eye_sclera"
    assert resolved["bindings"][0]["confidence"] == 1.0


def test_editor_and_public_apis_expose_advanced_character_authoring(tmp_path: Path) -> None:
    editor = TCEditorAPI(tmp_path)
    created = editor.create_character_surface_materials("Hero")
    assert set(created["materials"]) == {
        "skin", "eye_sclera", "eye_iris", "eye_cornea", "tearline", "eye_occlusion", "eye_caruncle",
        "teeth", "tongue", "gums", "saliva", "hair", "eyelashes", "eyebrows",
    }
    for asset_id in created["materials"].values():
        assert not [issue for issue in editor.validate_material(asset_id) if issue["severity"] == "error"]
        assert editor.cook_material(asset_id).path.is_file()
    contract = editor.capability_contract()["rigging_facial_operations"]
    assert "facial_corrective_joint_catalog" in contract
    assert "create_character_surface_materials" in contract
    assert "evaluate_facial_performance" in contract
    assert "facial_expression_controls" in contract
    assert api.facial_corrective_joint_rig()["joints"]
    profile = api.character_surface_material_profile()
    assert api.evaluate_character_surface_material_profile(profile, {})["eyes"]
    tongue = api.solve_tongue_oral_contact(solve_tongue_chain(5, extension=1.0), jaw_open=0.25)
    assert tongue["collision_safe"] is True
    assert editor.solve_tongue_oral_contact(solve_tongue_chain(5), jaw_open=0.5)["collision_safe"] is True
    assert "solve_tongue_oral_contact" in contract

    face = editor.create_facs_facial_rig("HeroFace")
    face_values = editor.rig_assets.properties(face.asset_id)
    assert face_values["oral_cavity_profile"]["cavity_depth_m"] > 0.0
    assert validate_character_surface_material_set(face_values["surface_material_profile"]) == []
    saved_transfer = editor.build_facial_asset_transfer_package(face.asset_id, "unreal")
    assert saved_transfer["facial_rig_asset_id"] == face.asset_id
    assert editor.validate_facial_dcc_transfer_package(saved_transfer) == []
    assert "build_facial_asset_transfer_package" in editor.capability_contract()["rig_operations"]
    face_values["poses"] = [{"name": "Happy", "controls": {"smile_L": 0.8, "smile_R": 0.8}}]
    complete = api.evaluate_facial_performance(face_values, expression="Happy", lod_level=1)
    assert complete["shape_weights"]["mouthSmileLeft"] == pytest.approx(0.8)
    assert complete["active_joint_drivers"]
    assert complete["wrinkle_regions"]["nasolabial_l"]["activation"] > 0.0
    assert complete["surface_materials"]["eyes"]["pupil_radius"] > 0.0


@pytest.mark.parametrize(
    ("destination", "expected_bake", "expected_adapter"),
    [
        ("maya", False, True), ("blender", False, True), ("houdini", False, True),
        ("unreal", False, True), ("unity", False, True), ("usd", True, True),
        ("fbx", True, False), ("gltf", True, False),
    ],
)
def test_facial_transfer_package_preserves_every_layer_and_reports_loss_routes(
    destination: str, expected_bake: bool, expected_adapter: bool,
) -> None:
    rig = build_facs_facial_rig(correctives=({
        "corrective_id": "smile_jaw", "target_id": "smileJawCorrective",
        "center": {"smile_L": 1.0, "jaw_open": 0.5}, "radius": 0.35,
    },))
    rig["expressions"] = [{"name": "Happy", "controls": {"smile_L": 0.8, "smile_R": 0.8}}]
    rig["surface_material_profile"] = default_character_surface_material_set()
    package = build_facial_dcc_transfer_package(rig, destination)

    assert validate_facial_dcc_transfer_package(package) == []
    assert package == build_facial_dcc_transfer_package(rig, destination)
    assert len(package["content_hash"]) == 64
    assert package["facial_assets"]["controls"]
    assert package["facial_assets"]["expressions"][0]["name"] == "Happy"
    assert package["facial_assets"]["pose_space_deformer"]["correctives"]
    assert package["facial_assets"]["corrective_joint_rig"]["joints"]
    assert package["facial_assets"]["wrinkle_drivers"]
    assert package["facial_assets"]["surface_material_profile"]["eye_cornea"]
    assert package["facial_assets"]["oral_cavity_profile"]["minimum_clearance_m"] > 0.0
    assert bool(package["requires_bake"]) is expected_bake
    assert bool(package["requires_adapter"]) is expected_adapter


def test_facial_asset_validation_blocks_cross_layer_reference_and_surface_failures() -> None:
    rig = build_facs_facial_rig(correctives=({
        "corrective_id": "bad", "target_id": "badShape",
        "center": {"not_a_control": 1.0}, "radius": 0.25,
    },))
    rig.update({
        "expressions": [{"name": "Bad", "controls": {"missing_control": 1.2}}],
        "wrinkle_drivers": [{"id": "bad", "controls": {"smile_L": float("inf")}}],
        "surface_material_profile": {"skin": {"shading_model": "subsurface_profile"}},
        "fallback_policy": "blend_shapes_then_joint_animation_then_cache",
        "oral_cavity_profile": {"cavity_width_m": 0.001, "minimum_clearance_m": 0.001},
    })
    issues = validate_rig_asset("tc.facial_rig", rig)
    codes = {issue.code for issue in issues if issue.severity == "error"}
    assert "unknown_corrective_control" in codes
    assert "unknown_expression_control" in codes
    assert "invalid_expression_weight" in codes
    assert "invalid_wrinkle_gain" in codes
    assert "surface_missing_surface" in codes
    assert "invalid_oral_cavity_profile" in codes


def test_public_and_editor_apis_expose_loss_aware_facial_transfer(tmp_path: Path) -> None:
    rig = build_facs_facial_rig()
    rig["surface_material_profile"] = default_character_surface_material_set()
    package = api.build_facial_dcc_transfer_package(rig, "unreal")
    assert api.validate_facial_dcc_transfer_package(package) == []
    editor = TCEditorAPI(tmp_path)
    assert editor.validate_facial_dcc_transfer_package(
        editor.build_facial_dcc_transfer_package(rig, "gltf")
    ) == []
    operations = editor.capability_contract()["rigging_facial_operations"]
    assert "build_facial_dcc_transfer_package" in operations
    assert "validate_facial_dcc_transfer_package" in operations


@pytest.mark.parametrize("destination", [
    "portable", "maya", "blender", "houdini", "unreal", "unity", "usd", "fbx", "gltf",
])
def test_facial_application_plan_is_transactional_and_readback_is_fail_closed(destination: str) -> None:
    rig = build_facs_facial_rig(correctives=({
        "corrective_id": "smile_jaw", "target_id": "smileJawCorrective",
        "center": {"smile_L": 1.0, "jaw_open": 0.5}, "radius": 0.35,
    },))
    rig["surface_material_profile"] = default_character_surface_material_set()
    package = build_facial_dcc_transfer_package(rig, destination)
    plan = build_facial_dcc_application_plan(package)
    assert plan["transaction"]["checkpoint_before_apply"] is True
    assert plan["transaction"]["stale_context_guard"]
    assert len(plan["steps"]) == 9
    assert all(step["failure_policy"] == "rollback_transaction" for step in plan["steps"])

    expected = plan["readback_spec"]
    readback = {
        "destination": destination,
        "package_content_hash": package["content_hash"],
        "feature_statuses": expected["feature_statuses"],
        "counts": expected["counts"],
        "artifact_ids": [f"{destination}:hero_face"],
    }
    receipt = verify_facial_dcc_readback(package, readback)
    assert receipt["status"] == "passed"
    assert receipt["proof_level"] == "contract_readback"
    assert receipt["live_host_verified"] is False

    tampered = {**readback, "feature_statuses": {**readback["feature_statuses"], "surface_materials": "skipped"}}
    failed = verify_facial_dcc_readback(package, tampered)
    assert failed["status"] == "failed"
    assert "feature_surface_materials" in failed["failed_checks"]


def test_facial_readback_requires_explicit_live_session_for_live_host_claim(tmp_path: Path) -> None:
    rig = build_facs_facial_rig(); rig["surface_material_profile"] = default_character_surface_material_set()
    package = api.build_facial_dcc_transfer_package(rig, "maya")
    plan = api.build_facial_dcc_application_plan(package)
    readback = {
        "destination": "maya", "package_content_hash": package["content_hash"],
        "feature_statuses": plan["readback_spec"]["feature_statuses"],
        "counts": plan["readback_spec"]["counts"], "artifact_ids": ["maya:HeroFace"],
        "live_host_session_id": "maya-session-verified-001",
    }
    assert api.verify_facial_dcc_readback(package, readback)["live_host_verified"] is True
    editor = TCEditorAPI(tmp_path)
    assert editor.verify_facial_dcc_readback(package, readback)["proof_level"] == "live_host"
    operations = editor.capability_contract()["rigging_facial_operations"]
    assert "build_facial_dcc_application_plan" in operations
    assert "verify_facial_dcc_readback" in operations
    binding_plan = api.plan_character_surface_bindings(["BodySkin", "Eye"])
    assert binding_plan["bindings"][0]["surface"] == "skin"
    assert any(issue["code"] == "ambiguous_surface" for issue in api.validate_character_surface_bindings(binding_plan))
    assert "plan_character_surface_bindings" in operations
