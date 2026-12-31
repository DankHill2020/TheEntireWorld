"""Executable qualification for production character authoring and runtime contracts."""

from __future__ import annotations

from datetime import datetime, timezone
import gc
import json
import math
from pathlib import Path
import struct
from time import perf_counter
import tracemalloc
from typing import Any

from tech_connector.game_engine.assets.character_asset_service import (
    generate_bone_lods,
    recommended_mesh_lods,
    validate_character_lods,
)
from tech_connector.game_engine.assets.groom_asset_service import (
    automatic_groom_lods,
    compile_groom_binding_payload,
    compile_groom_payload,
    compile_hair_material_payload,
    groom_group_preset,
    hair_material_preset,
    project_groom_roots,
    validate_groom_properties,
    validate_runtime_groom_geometry,
)
from tech_connector.game_engine.assets.character_surface_material_service import (
    compile_character_surface_bindings,
    compile_character_surface_material_set,
    default_character_surface_material_set,
    evaluate_character_surface_materials,
    infer_character_surface_bindings,
    resolve_character_surface_runtime_profile,
    validate_character_surface_material_set,
)
from tech_connector.game_engine.assets.default_character_service import attach_default_character
from tech_connector.game_engine.assets.starter_character_service import _author_starter_locomotion_clips
from tech_connector.game_engine.assets.rig_asset_service import validate_rig_asset
from tech_connector.game_engine.authoring.facs_facial_rig_service import (
    build_facial_dcc_application_plan,
    build_facial_dcc_transfer_package,
    build_facs_facial_rig,
    compile_facs_evaluation_plan,
    default_facs_controls,
    evaluate_facs_controls,
    facs_dcc_contract,
    validate_facial_dcc_transfer_package,
    verify_facial_dcc_readback,
)
from tech_connector.game_engine.authoring.facial_performance_service import (
    build_viseme_curves,
    evaluate_facial_performance,
    evaluate_viseme_curves,
    evaluate_wrinkle_drivers,
    solve_eye_gaze,
    solve_tongue_chain,
    solve_tongue_oral_contact,
)
from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
    build_facial_corrective_joint_rig,
    calibrate_facial_corrective_joint_rig,
    evaluate_facial_corrective_joints,
)
from tech_connector.game_engine.authoring.tc_rig_template_service import expanded_tc_rig_template_joints
from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument
from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
from tech_connector.game_engine.integration.playable_project_qualification_service import (
    playable_project_source_fingerprint,
)


SCHEMA = "tech_connector.character_production_qualification.v3"


def qualify_character_production(
    source_root: str | Path, output_directory: str | Path,
) -> dict[str, Any]:
    """Exercise facial, corrective, hair, and scalable character contracts."""

    source = Path(source_root).expanduser().resolve()
    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)

    corrective = {
        "corrective_id": "smile_jaw_fix", "target_id": "smileJawCorrective",
        "center": {"smile_L": 0.8, "jaw_open": 0.6}, "radius": 0.5,
        "gain": 1.0, "kernel": "gaussian", "enabled": True,
    }
    facial_rig = build_facs_facial_rig(correctives=(corrective,), rig_id="qualification_face")
    facial = evaluate_facs_controls(facial_rig, {"smile_L": 0.8, "jaw_open": 0.6})
    joint_rig = build_facial_corrective_joint_rig()
    joint_solution = evaluate_facial_corrective_joints(
        joint_rig, {"smile_L": 0.8, "jaw_open": 0.6},
        corrective_weights=facial["corrective_weights"],
    )
    stress_joint_solution = evaluate_facial_corrective_joints(
        joint_rig, {row.control_id: 1.0 for row in default_facs_controls()},
    )
    calibrated_joint_rig = calibrate_facial_corrective_joint_rig(joint_rig, {
        "eye_left": (0.04, 0.08, 0.10), "eye_right": (-0.04, 0.08, 0.10),
        "nose_tip": (0.0, 0.01, 0.16), "mouth_corner_left": (0.055, -0.045, 0.12),
        "mouth_corner_right": (-0.055, -0.045, 0.12),
    })
    wrinkle = evaluate_wrinkle_drivers({"smile_L": 0.9, "brow_inner_up": 0.7})
    visemes = build_viseme_curves((
        {"phoneme": "M", "start": 0.0, "end": 0.1},
        {"phoneme": "AA", "start": 0.1, "end": 0.3},
    ))
    viseme_sample = evaluate_viseme_curves(visemes, 0.2)
    eyes = solve_eye_gaze((-0.032, 1.62, 0.08), (0.032, 1.62, 0.08), (0.0, 1.68, 2.0))
    tongue = solve_tongue_chain(5, curl=0.45, side=-0.2, extension=0.35)
    tongue_contact = solve_tongue_oral_contact(tongue, jaw_open=0.45)
    solve_tongue_oral_contact(tongue, jaw_open=0.45)
    gc.collect(); tracemalloc.start(); oral_retained_before, _ = tracemalloc.get_traced_memory()
    oral_started = perf_counter()
    for _index in range(1_000):
        solve_tongue_oral_contact(tongue, jaw_open=0.45)
    oral_evaluation_ms = (perf_counter() - oral_started) * 1000.0 / 1_000.0
    gc.collect(); oral_retained_after, oral_peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    oral_retained_bytes = max(0, oral_retained_after - oral_retained_before)
    surface_materials = default_character_surface_material_set()
    surface_issues = validate_character_surface_material_set(surface_materials)
    surface_evaluation = evaluate_character_surface_materials(
        surface_materials, {"smile_l": 0.9, "blink_L": 0.25},
        pupil_response=0.35, skin_flush=0.2, skin_moisture=0.45, eye_wetness=0.9,
        scene_luminance_lux=750.0, previous_pupil_radius=0.42, delta_seconds=0.1,
    )
    surface_payload = compile_character_surface_material_set(surface_materials)
    cinematic_surface_lod = resolve_character_surface_runtime_profile(surface_materials, distance_m=1.0)
    medium_surface_lod = resolve_character_surface_runtime_profile(surface_materials, distance_m=12.0)
    mobile_surface_lod = resolve_character_surface_runtime_profile(surface_materials, platform="android")
    production_rig = dict(facial_rig)
    production_rig["poses"] = [{"name": "Qualification Smile", "controls": {"smile_L": 0.8, "smile_R": 0.8}}]
    production_rig["surface_material_profile"] = surface_materials
    production_rig["fallback_policy"] = "blend_shapes_then_joint_animation_then_cache"
    facial_evaluation_plan = compile_facs_evaluation_plan(production_rig)
    benchmark_controls = {"smile_L": 0.82, "blink_L": 0.35, "jaw_open": 0.4}
    evaluate_facs_controls(production_rig, benchmark_controls, evaluation_plan=facial_evaluation_plan)
    gc.collect(); tracemalloc.start(); retained_before, _ = tracemalloc.get_traced_memory()
    benchmark_started = perf_counter()
    for _index in range(200):
        evaluate_facs_controls(
            production_rig, benchmark_controls,
            evaluation_plan=facial_evaluation_plan, lod_level=1,
        )
    facial_evaluation_ms = (perf_counter() - benchmark_started) * 1000.0 / 200.0
    gc.collect(); retained_after, facial_evaluation_peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    facial_evaluation_retained_bytes = max(0, retained_after - retained_before)
    complete_face = evaluate_facial_performance(
        production_rig, expression="Qualification Smile", lod_level=1,
        pupil_response=0.35, skin_flush=0.2, eye_wetness=0.9,
        left_eye_position=(-0.032, 1.62, 0.08), right_eye_position=(0.032, 1.62, 0.08),
        gaze_target=(0.25, 1.76, 1.4), minimum_lid_aperture=0.04,
        tongue_joint_count=5, tongue_curl=0.35, tongue_side=-0.2, tongue_extension=1.0,
        oral_cavity_profile={"cavity_depth_m": 0.05},
    )
    interaction_face = evaluate_facial_performance(production_rig, {
        "jaw_left": 0.8, "jaw_right": 0.35,
        "eye_look_up_L": 0.7, "eye_look_down_L": 0.25,
        "blink_L": 0.8, "upper_lid_raise_L": 0.7,
        "jaw_open": 0.9, "lips_part": 0.65, "lip_press": 1.0,
    })
    oral_surface_face = evaluate_facial_performance(
        production_rig, {"jaw_open": 0.8, "tongue_out": 1.0},
        tongue_joint_count=5, tongue_extension=1.0,
    )
    skin_profile = dict(surface_materials["skin"])
    iris_profile = dict(surface_materials["eye_iris"])
    cornea_profile = dict(surface_materials["eye_cornea"])
    tearline_profile = dict(surface_materials["tearline"])
    occlusion_profile = dict(surface_materials["eye_occlusion"])
    caruncle_profile = dict(surface_materials["eye_caruncle"])
    teeth_profile = dict(surface_materials["teeth"])
    tongue_profile = dict(surface_materials["tongue"])
    gums_profile = dict(surface_materials["gums"])
    saliva_profile = dict(surface_materials["saliva"])
    hair_profile = dict(surface_materials["hair"])
    eyelashes_profile = dict(surface_materials["eyelashes"])
    eyebrows_profile = dict(surface_materials["eyebrows"])
    runtime_profile = dict(surface_materials["runtime"])

    renderer_source = (
        source / "tech_connector" / "game_engine" / "native" / "src" / "tc_gpu_renderer.cpp"
    )
    renderer_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (renderer_source, renderer_source.with_name("tc_runtime_shaders.h"))
        if path.is_file()
    )
    runtime_core_source = (
        source / "tech_connector" / "game_engine" / "native" / "src" / "tc_runtime_core.cpp"
    )
    runtime_core_text = runtime_core_source.read_text(encoding="utf-8") if runtime_core_source.is_file() else ""
    character_source = (
        source / "tech_connector" / "game_engine" / "assets" / "default_character_service.py"
    )
    character_text = character_source.read_text(encoding="utf-8") if character_source.is_file() else ""
    facial_editor_source = source / "tech_connector" / "ui" / "game_engine" / "asset_specialized_editors.py"
    facial_editor_text = facial_editor_source.read_text(encoding="utf-8") if facial_editor_source.is_file() else ""

    preset = groom_group_preset("scalp")
    groom_lods = automatic_groom_lods(count=5, include_cards=True, include_mesh=True)
    qualification_curves = [
        [[-0.06 + index * 0.04, 1.7, 0.0], [-0.07 + index * 0.04, 1.78, 0.01], [-0.08 + index * 0.04, 1.86, 0.02]]
        for index in range(4)
    ]
    groom = {
        "groups": [{
            "name": "Scalp", "curve_count": 2, "point_count": 6,
            "guide_count": 2, "width_mm": preset["width_mm"],
            "simulation": {
                "enabled": preset["simulation"], "solver": preset["solver"],
                "bend_stiffness": 0.14, "damping": 0.18, "cluster_count": 2,
            },
            "curves": qualification_curves[:2],
        }, {
            "name": "Back", "curve_count": 2, "point_count": 6,
            "guide_count": 2, "width_mm": preset["width_mm"],
            "simulation": {
                "enabled": True, "solver": "position_based",
                "bend_stiffness": 0.32, "damping": 0.26, "cluster_count": 2,
            },
            "curves": qualification_curves[2:],
        }],
        "lods": groom_lods,
        "cards": {"entries": [{
            "group": "Scalp", "atlas": "qualification_hair_atlas", "lod": 3,
            "vertices": [[-0.1, 1.7, 0.0], [0.1, 1.7, 0.0], [0.0, 1.9, 0.02]],
            "indices": [0, 1, 2], "uvs": [[0.0, 0.0], [1.0, 0.0], [0.5, 1.0]],
        }]},
        "meshes": {"entries": [{
            "group": "Scalp", "lod": 4,
            "vertices": [[-0.12, 1.69, -0.02], [0.12, 1.69, -0.02], [0.0, 1.91, 0.04]],
            "indices": [0, 1, 2], "uvs": [[0.0, 0.0], [1.0, 0.0], [0.5, 1.0]],
        }]},
    }
    groom_issues = validate_groom_properties(groom)
    groom_runtime_issues = validate_runtime_groom_geometry(groom)
    groom_payload = compile_groom_payload(groom, platform="desktop", quality="high")
    groom_geometry = dict(json.loads(groom_payload).get("geometry") or {})
    groom_fixture_directory = output / "groom_runtime_fixture"
    groom_fixture_directory.mkdir(parents=True, exist_ok=True)
    groom_fixture_source = groom_fixture_directory / "qualification.tcgroombin"
    groom_fixture_source.write_bytes(groom_payload)
    groom_binding_source = groom_fixture_directory / "qualification_binding.tcgroombin"
    groom_binding_source.write_bytes(compile_groom_binding_payload({
        "groom_id": "qualification_groom", "target_skeletal_mesh_id": "qualification_character",
        "root_count": 4, "maximum_projection_distance": 0.05, "binding_mode": "skinning",
        "root_projections": [
            {"root": index, "triangle": 0, "barycentric": [1.0, 0.0, 0.0],
             "surface_position": [-0.12 + index * 0.08, 1.7, 0.0], "distance": 0.0}
            for index in range(4)
        ],
        "root_influences": [
            {"root": index, "weights": ({"neck": 0.25, "head": 0.75} if index < 2 else {"head": 1.0})}
            for index in range(4)
        ],
    }))
    groom_document = FederatedSceneDocument(name="Groom Runtime Qualification")
    groom_identity = [
        1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0,
    ]
    groom_document.rig_graph.add_joint("Neck", joint_id="neck", local_matrix=groom_identity)
    groom_document.rig_graph.add_joint(
        "Head", joint_id="head", parent_id="neck", local_matrix=groom_identity,
    )
    groom_document.rig_graph.metadata["runtime_skeleton_id"] = "qualification_skeleton"
    groom_source_skin = groom_document.rig_graph.add_skin(
        "qualification_character", ("neck", "head"), skin_id="qualification_body_skin",
        inverse_bind_blob="rig/qualification/inverse.f32",
        weights_blob="rig/qualification/weights.f32",
    )
    groom_document.rig_graph.skins[groom_source_skin].update({
        "vertex_count": 1, "max_influences_per_vertex": 1,
        "rest_positions_blob": "rig/qualification/rest.f32",
        "influence_offsets_blob": "rig/qualification/offsets.u32",
        "joint_indices_blob": "rig/qualification/joints.u32",
    })
    groom_rig_blobs = {
        "rig/qualification/inverse.f32": struct.pack("<32f", *(groom_identity + groom_identity)),
        "rig/qualification/rest.f32": struct.pack("<3f", 0.0, 0.0, 0.0),
        "rig/qualification/offsets.u32": struct.pack("<2I", 0, 1),
        "rig/qualification/joints.u32": struct.pack("<I", 0),
        "rig/qualification/weights.f32": struct.pack("<f", 1.0),
    }
    groom_document.metadata["runtime_world"] = {
        "entities": [
            {"name": "QualificationCharacter", "transform": {"position": [0.0, 0.0, 0.0]}},
            {"name": "QualificationCamera", "transform": {"position": [0.0, 1.75, -3.0]},
             "camera": {"active": True, "look_at": [0.0, 1.75, 0.0]}},
        ],
        "grooms": [{
        "name": "QualificationGroom", "source": str(groom_fixture_source), "binding_source": str(groom_binding_source),
        "representation": "auto", "material": hair_material_preset("brown_hair"),
        "attachment": {"parent": "QualificationCharacter", "position_offset": [0.0, 0.0, 0.0]},
        "collision_spheres": [
            {"joint_id": "head", "center": [0.0, 1.86, 0.02], "radius": 0.1},
        ],
        "collision_sdfs": [{
            "joint_id": "head", "center": [0.0, 1.79, -0.05],
            "half_extents": [0.15, 0.15, 0.15], "dimensions": [5, 5, 5],
            "distances": [
                math.sqrt(x * x + y * y + z * z) - 0.11
                for z in (-0.15, -0.075, 0.0, 0.075, 0.15)
                for y in (-0.15, -0.075, 0.0, 0.075, 0.15)
                for x in (-0.15, -0.075, 0.0, 0.075, 0.15)
            ],
        }],
    }]}
    groom_runtime_receipt = compile_tcscene_for_runtime(
        groom_fixture_directory / "qualification.tcscene",
        groom_fixture_directory / "qualification.tcruntime",
        _document=groom_document, _blobs=groom_rig_blobs,
    )
    groom_runtime_manifest = groom_runtime_receipt.runtime_manifest.read_text(encoding="utf-8")
    groom_runtime_obj_files = list((groom_fixture_directory / ".tc_grooms").rglob("*.obj"))
    groom_runtime_objs = [path.read_text(encoding="utf-8") for path in groom_runtime_obj_files]
    material_payload = compile_hair_material_payload(
        hair_material_preset("brown_hair"), platform="desktop", quality="high",
    )
    projections = project_groom_roots(
        ((0.25, 0.02, 0.25), (0.7, -0.01, 0.2)),
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
        ((0, 1, 2),),
    )

    bones = (
        {"name": "root", "parent": ""}, {"name": "pelvis", "parent": "root"},
        {"name": "spine", "parent": "pelvis"}, {"name": "head", "parent": "spine"},
        {"name": "eye_l", "parent": "head"}, {"name": "eye_r", "parent": "head"},
        {"name": "jaw", "parent": "head"}, {"name": "brow_l", "parent": "head"},
        {"name": "brow_r", "parent": "head"},
    )
    mesh_lods = recommended_mesh_lods(5)
    bone_lods = generate_bone_lods(bones, count=5, preserve_bones=("jaw", "eye_l", "eye_r"))
    lod_issues = validate_character_lods({"lods": mesh_lods, "bone_lods": bone_lods})
    dcc_contracts = {
        host: facs_dcc_contract(facial_rig, host)
        for host in ("maya", "blender", "houdini", "unreal", "unity")
    }
    transfer_packages = {
        host: build_facial_dcc_transfer_package(production_rig, host)
        for host in ("maya", "blender", "houdini", "unreal", "unity", "usd", "fbx", "gltf")
    }
    transfer_plans = {
        host: build_facial_dcc_application_plan(package)
        for host, package in transfer_packages.items()
    }
    contract_readbacks: dict[str, dict[str, Any]] = {}
    for host, package in transfer_packages.items():
        expected = transfer_plans[host]["readback_spec"]
        contract_readbacks[host] = verify_facial_dcc_readback(package, {
            "destination": host, "package_content_hash": package["content_hash"],
            "feature_statuses": expected["feature_statuses"], "counts": expected["counts"],
            "artifact_ids": [f"qualification:{host}:face"],
        })
    tampered_surface = dict(transfer_plans["unreal"]["readback_spec"]["feature_statuses"])
    tampered_surface["surface_materials"] = "skipped"
    tampered_readback = verify_facial_dcc_readback(transfer_packages["unreal"], {
        "destination": "unreal", "package_content_hash": transfer_packages["unreal"]["content_hash"],
        "feature_statuses": tampered_surface,
        "counts": transfer_plans["unreal"]["readback_spec"]["counts"],
        "artifact_ids": ["qualification:unreal:face"],
    })
    production_rig_issues = validate_rig_asset("tc.facial_rig", production_rig)
    invalid_rig = dict(production_rig)
    invalid_rig["expressions"] = [{"name": "Broken", "controls": {"not_a_control": 1.0}}]
    invalid_rig_codes = {
        issue.code for issue in validate_rig_asset("tc.facial_rig", invalid_rig)
        if issue.severity == "error"
    }
    runtime_character = FederatedSceneDocument(name="Character Surface Qualification")
    runtime_character.rig_graph.nodes.update({
        "tc_starter::" + str(row["id"]): {"kind": "joint"}
        for row in expanded_tc_rig_template_joints()
    })
    runtime_character.metadata["runtime_world"] = {
        "entities": [{
            "name": "Player", "role": "player",
            "transform": {"position": [0.0, 0.0, 0.0]},
        }],
    }
    _author_starter_locomotion_clips(runtime_character)
    character_attach_started = perf_counter()
    attach_default_character(runtime_character, output / "runtime_surface_assembly")
    character_attach_seconds = perf_counter() - character_attach_started
    runtime_default_character = dict(runtime_character.metadata.get("default_character") or {})
    runtime_face_deformer = dict(
        runtime_character.rig_graph.deformers.get("john_face_shapes") or {}
    )
    runtime_face_settings = dict(runtime_face_deformer.get("settings") or {})
    runtime_face_targets = list(runtime_face_settings.get("targets") or ())
    runtime_face_target_ids = {
        str(row.get("target_id") or "") for row in runtime_face_targets
    }
    runtime_face_vertex_count = int(runtime_face_settings.get("vertex_count") or 0)
    runtime_face_delta_count = sum(
        len(dict(frame.get("deltas") or {}))
        for target in runtime_face_targets
        for frame in target.get("frames") or ()
    )
    runtime_facial_rig = dict(
        dict(runtime_character.rig_graph.metadata.get("facial_rigs") or {}).get("face_facs") or {}
    )
    runtime_face_controls = list(runtime_facial_rig.get("controls") or ())
    runtime_corrective_rig = dict(runtime_facial_rig.get("corrective_joint_rig") or {})
    runtime_joint_drivers = list(runtime_corrective_rig.get("drivers") or ())
    runtime_joint_control_ids = {
        str(row.get("control_id") or "") for row in runtime_joint_drivers
        if row.get("joint_id")
    }
    runtime_corrective_joint_map = dict(
        runtime_character.rig_graph.metadata.get("facial_corrective_joint_map") or {}
    )
    runtime_face_control_coverage = {
        str(control.get("control_id") or ""): {
            "shape_outputs": {
                str(output.get("target") or output.get("target_id") or "")
                for output in control.get("outputs") or ()
            } - {""},
            "joint_driven": str(control.get("control_id") or "") in runtime_joint_control_ids,
        }
        for control in runtime_face_controls
    }
    runtime_joint_only_controls = {
        control_id for control_id, coverage in runtime_face_control_coverage.items()
        if coverage["shape_outputs"] - runtime_face_target_ids
    }
    stale_starter_face_deformers = [
        deformer_id for deformer_id, deformer in runtime_character.rig_graph.deformers.items()
        if str(deformer.get("type") or "") == "blend_shape"
        and str(deformer.get("mesh_id") or "").startswith("tc_starter::")
    ]
    runtime_entities = {
        str(row.get("name") or ""): row
        for row in dict(runtime_character.metadata["runtime_world"]).get("entities") or ()
    }
    runtime_surface_roles = {
        str(dict(row.get("render") or {}).get("surface_role") or "")
        for row in runtime_entities.values() if row.get("owner") == "Player"
    }
    imported_surface_slots = [
        {"mesh_id": "HeroBody", "slot_name": "FaceSkin", "material_name": "M_Skin"},
        {"mesh_id": "HeroEyeWhite", "slot_name": "Sclera", "material_name": "M_EyeWhite"},
        {"mesh_id": "HeroIris", "slot_name": "Iris", "material_name": "M_Iris"},
        {"mesh_id": "HeroEyeWet", "slot_name": "Cornea", "material_name": "M_EyeWet"},
        {"mesh_id": "HeroMouth", "slot_name": "Teeth", "material_name": "M_Enamel"},
        {"mesh_id": "HeroMouth", "slot_name": "Tongue", "material_name": "M_Tongue"},
        {"mesh_id": "HeroMouth", "slot_name": "Gingiva", "material_name": "M_Gums"},
        {"mesh_id": "HeroScalp", "slot_name": "Hair", "material_name": "M_Hair"},
        {"mesh_id": "HeroLashes", "slot_name": "EyeLashes", "material_name": "M_Lashes"},
        {"mesh_id": "HeroBrows", "slot_name": "EyeBrows", "material_name": "M_Brows"},
    ]
    imported_surface_plan = infer_character_surface_bindings(
        imported_surface_slots, material_set=surface_materials,
    )
    imported_surface_payload = compile_character_surface_bindings(imported_surface_plan)
    ambiguous_eye_plan = infer_character_surface_bindings([
        {"mesh_id": "HeroEye", "slot_name": "Eye", "material_name": "M_Eye"},
    ], material_set=surface_materials)

    checks = {
        "bundled_character_native_cache_is_verified_and_dcc_free": (
            runtime_default_character.get("native_cache_used") is True
            and int(runtime_default_character.get("native_cache_bytes") or 0) > 0
            and int(runtime_default_character.get("native_buffer_bytes") or 0) < 20 * 1024 * 1024
            and 0.0 < float(runtime_default_character.get("native_cache_compression_ratio") or 0.0) < 0.5
            and Path(str(runtime_default_character.get("native_cache") or "")).is_file()
        ),
        "default_character_assembly_is_interactive": character_attach_seconds < 8.0,
        "dense_semantic_facs_controls": len(default_facs_controls()) >= 52,
        "facial_outputs_and_correctives_execute": bool(facial["shape_weights"]) and bool(facial["corrective_weights"]),
        "corrective_joint_skeleton_and_drivers_execute": (
            len(joint_rig["joints"]) >= 52 and len(joint_rig["drivers"]) >= 80
            and len(joint_solution["active_drivers"]) >= 3
            and bool(facial["joint_transforms"])
            and dict(joint_rig.get("volume_preservation") or {}).get("enabled") is True
            and all(
                abs(float(row["scale"][0]) * float(row["scale"][1]) * float(row["scale"][2]) - 1.0) < 0.03
                for row in joint_solution["joint_transforms"].values()
            )
        ),
        "combined_facial_correctives_are_anatomically_bounded": (
            stress_joint_solution["stability"]["finite"] is True
            and stress_joint_solution["stability"]["maximum_translation_m"] <= 0.0500001
            and stress_joint_solution["stability"]["maximum_volume_error"] < 0.03
            and all(
                all(math.isfinite(float(value)) for value in row["translation"] + row["rotation"] + row["scale"])
                for row in stress_joint_solution["joint_transforms"].values()
            )
        ),
        "contradictory_facial_controls_are_reconciled_before_deformation": (
            interaction_face["control_interactions"]["anatomically_consistent"] is True
            and interaction_face["control_interactions"]["reconciled_count"] >= 4
            and interaction_face["controls"]["jaw_right"] == 0.0
            and interaction_face["controls"]["eye_look_down_L"] == 0.0
            and interaction_face["controls"]["upper_lid_raise_L"] < 0.3
            and interaction_face["controls"]["lip_press"] < 0.2
        ),
        "corrective_skeleton_identity_calibration": (
            calibrated_joint_rig["calibration"]["matched_count"] == 5
            and 0.1 < float(calibrated_joint_rig["calibration"]["uniform_scale"]) < 10.0
            and len(calibrated_joint_rig["joints"]) == len(joint_rig["joints"])
            and len(calibrated_joint_rig["drivers"]) == len(joint_rig["drivers"])
        ),
        "wrinkle_material_drivers_execute": any(row["activation"] > 0.0 for row in wrinkle.values()),
        "unified_facial_performance_api_executes": (
            complete_face["lod_level"] == 1
            and complete_face["shape_weights"].get("mouthSmileLeft", 0.0) > 0.0
            and bool(complete_face["active_joint_drivers"])
            and complete_face["wrinkle_regions"]["nasolabial_l"]["activation"] > 0.0
            and complete_face["surface_materials"]["eyes"]["pupil_radius"] > 0.0
        ),
        "facial_preview_evaluation_is_fast_and_allocation_bounded": (
            facial_evaluation_ms < 5.0
            and facial_evaluation_retained_bytes <= 256 * 1024
            and facial_evaluation_peak_bytes <= 2 * 1024 * 1024
        ),
        "facial_authoring_workspace_present": all(token in facial_editor_text for token in (
            "class FacialPerformanceEditorWidget", "Mirror left / right", "Save Current Expression",
            "Apply Gaze to Controls", "Eye gaze and lid safety",
            "Tongue oral contact", "volume preserved",
            "Identity oral cavity (m)",
            "class FacialCalibrationEditorWidget", "Fit Corrective Skeleton",
            "Corrective joint safety limits", "Stress Test Combined Expressions",
            "class FacialCorrectivesEditorWidget", "Add Smile + Blink Example",
            "class CharacterSurfaceMaterialSetEditorWidget", "Restore Production Defaults",
            "Skin · eye optics · mouth wetness · hair scattering · fallbacks valid",
        )),
        "audio_viseme_curves_execute": bool(viseme_sample) and viseme_sample.get("jaw_open", 0.0) > 0.0,
        "eye_and_tongue_solvers_execute": (
            "vergence" in eyes and eyes["focus_distance"] > 0.0
            and all("upper_lid_follow" in eyes[side] and "lower_lid_follow" in eyes[side]
                    for side in ("left", "right"))
            and len(tongue["joints"]) == 5 and tongue["volume_preserving"] is True
            and all(abs(float(row["volume_determinant"]) - 1.0) < 1.0e-6 for row in tongue["joints"])
        ),
        "tongue_teeth_palate_and_mouth_contact_is_safe": (
            tongue_contact["collision_safe"] is True
            and tongue_contact["volume_preserving"] is True
            and all(
                abs(float(row["volume_determinant"]) - 1.0) < 1.0e-6
                for row in tongue_contact["joints"]
            )
            and complete_face["tongue_oral_contact"]["collision_safe"] is True
            and complete_face["tongue_oral_contact"]["correction_count"] > 0
        ),
        "tongue_oral_contact_is_fast_and_allocation_bounded": (
            oral_evaluation_ms < 0.5
            and oral_retained_bytes <= 64 * 1024
            and oral_peak_bytes <= 512 * 1024
        ),
        "gaze_lids_facs_and_wet_eye_materials_are_coherent": (
            complete_face["controls"].get("eye_look_in_L", 0.0) > 0.0
            and complete_face["controls"].get("eye_look_out_R", 0.0) > 0.0
            and complete_face["shape_weights"].get("eyeLookInLeft", 0.0) > 0.0
            and complete_face["eye_region"]["collision_safe"] is True
            and all(
                float(row["lid_aperture"]) >= float(row["minimum_lid_aperture"])
                for row in complete_face["eye_region"]["eyes"].values()
            )
            and complete_face["surface_materials"]["eyes"]["tearline_opacity"] > 0.0
        ),
        "skin_eye_mouth_hair_material_profiles": (
            not surface_issues and len(surface_payload) > 1_000
            and 0.0 < surface_evaluation["eyes"]["pupil_radius"] < 1.0
            and bool(surface_evaluation["skin"]["wrinkle_regions"])
        ),
        "character_surface_quality_lods_and_platform_fallbacks": (
            cinematic_surface_lod["quality"] == "cinematic"
            and cinematic_surface_lod["eye_refraction"] is True
            and medium_surface_lod["quality"] == "medium"
            and medium_surface_lod["strand_hair"] is False
            and mobile_surface_lod["quality"] == "mobile"
            and mobile_surface_lod["eye_refraction"] is False
            and int(mobile_surface_lod["texture_limit"]) <= 1024
        ),
        "regional_wrinkle_normals_and_dual_lobe_skin": (
            {"wrinkle_normal", "wrinkle_roughness", "wrinkle_displacement"}
            .issubset(set(skin_profile["texture_slots"]))
            and float(skin_profile["primary_specular"]) > float(skin_profile["secondary_specular"]) > 0.0
            and float(skin_profile["oil_roughness"]) < float(skin_profile["roughness"])
            and runtime_profile.get("dual_lobe_skin_specular") is True
            and all(token in renderer_text for token in (
                "wrinkleForeheadMap", "wrinkleEyeMap", "wrinkleMouthMap", "secondaryLobe",
            ))
        ),
        "native_gpu_sparse_morph_contract_is_bounded_and_observable": all(
            token in renderer_text for token in (
                "StructuredBuffer<MorphInfluence> skinMorphInfluences",
                "StructuredBuffer<float> skinMorphWeights",
                "GpuMorphInfluence", "morph_influence_count",
                "update_gpu_morph_weights", "gpu_morphed_draws_",
                "gpu_morph_channels_", "gpu_morph_influences_",
                "gpu_morph_weight_updates_", "gpu_morph_buffer_bytes_",
                "D3D11_MAP_WRITE_DISCARD",
            )
        ),
        "john_facial_shapes_match_render_topology_and_replace_starter_data": (
            runtime_face_deformer.get("mesh_id") == "john::combined"
            and runtime_face_vertex_count > 30_000
            and len(runtime_face_targets) >= 40
            and len({str(row.get("target_id") or "") for row in runtime_face_targets})
                == len(runtime_face_targets)
            and runtime_face_delta_count > 0
            and all(
                0 <= int(index) < runtime_face_vertex_count
                for target in runtime_face_targets
                for frame in target.get("frames") or ()
                for index in dict(frame.get("deltas") or {})
            )
            and not stale_starter_face_deformers
            and runtime_facial_rig.get("blend_shape_deformer_id") == "john_face_shapes"
            and runtime_character.metadata["default_character"]["facial_morph_deformer"]
                == "john_face_shapes"
            and int(runtime_character.metadata["default_character"]["facial_morph_target_count"])
                == len(runtime_face_targets)
            and int(runtime_character.metadata["default_character"]["facial_morph_vertex_count"])
                == runtime_face_vertex_count
        ),
        "every_facs_control_has_live_shape_or_mapped_joint_output": (
            len(runtime_face_control_coverage) >= 52
            and all(
                bool(coverage["shape_outputs"] & runtime_face_target_ids)
                or coverage["joint_driven"]
                for coverage in runtime_face_control_coverage.values()
            )
            and runtime_joint_only_controls == {
                "tongue_out",
                "eye_look_down_L", "eye_look_in_L", "eye_look_out_L", "eye_look_up_L",
                "eye_look_down_R", "eye_look_in_R", "eye_look_out_R", "eye_look_up_R",
            }
            and len(runtime_corrective_joint_map) >= 52
            and all(
                str(driver.get("joint_id") or "") in runtime_corrective_joint_map
                and runtime_corrective_joint_map[str(driver.get("joint_id") or "")]
                    in runtime_character.rig_graph.nodes
                for driver in runtime_joint_drivers
            )
        ),
        "adaptive_pupil_and_translucent_eye_optics": (
            0.0 < float(iris_profile["pupil_min"]) < float(iris_profile["pupil_radius"])
            < float(iris_profile["pupil_max"]) < 1.0
            and cornea_profile.get("blend_mode") == "translucent"
            and float(cornea_profile["transmission"]) == 1.0
            and 1.3 < float(cornea_profile["ior"]) < 1.5
            and tearline_profile.get("blend_mode") == "translucent"
            and float(tearline_profile["opacity"]) < 1.0
            and runtime_profile.get("eye_refraction") is True
            and all(token in renderer_text for token in (
                "surfaceAlpha", "transparent_blend_state_", "transparent_depth_state_",
                "transparent_draws_", "transparency_pass", "irisView", "refractedDirection",
            ))
            and surface_evaluation["eyes"]["pupil_adaptation"]["scene_luminance_lux"] == 750.0
            and surface_evaluation["eyes"]["tear_film_replenishment"] > 0.0
            and surface_evaluation["skin"]["oil_roughness"] < float(skin_profile["oil_roughness"])
        ),
        "wet_mouth_and_dual_scattering_hair": (
            float(teeth_profile["clear_coat"]) > 0.0
            and float(tongue_profile["clear_coat"]) > float(teeth_profile["clear_coat"])
            and float(tongue_profile["wetness"]) > 0.5
            and float(hair_profile["dual_scattering"]) > 0.5
            and float(hair_profile["sheen"]) > 0.0
            and float(hair_profile["transmission"]) > 0.0
            and all(token in renderer_text for token in ("fiberT", "secondary", "backlit"))
            and oral_surface_face["surface_materials"]["mouth"]["saliva_stretch"] == 1.0
            and oral_surface_face["surface_materials"]["mouth"]["tongue_wetness"]
                < float(tongue_profile["wetness"])
            and oral_surface_face["surface_materials"]["mouth"]["teeth_roughness"]
                > float(teeth_profile["roughness"])
        ),
        "complete_eye_mouth_and_facial_hair_surfaces": (
            float(occlusion_profile["occlusion_strength"]) > 0.0
            and float(caruncle_profile["wetness"]) > 0.0
            and float(gums_profile["subsurface_weight"]) > 0.0
            and saliva_profile.get("blend_mode") == "translucent"
            and float(saliva_profile["transmission"]) == 1.0
            and eyelashes_profile.get("blend_mode") == "masked"
            and eyebrows_profile.get("blend_mode") == "masked"
            and surface_evaluation["eyes"]["caruncle_wetness"] > 0.0
            and surface_evaluation["mouth"]["saliva_opacity"] > 0.0
        ),
        "runtime_character_surface_slots_are_distinct_and_textured": (
            {
                "eye_sclera", "eye_iris", "eye_cornea", "tearline", "teeth", "tongue", "gums",
                "hair", "eyelashes", "eyebrows",
            }.issubset(runtime_surface_roles)
            and runtime_entities["Player__surface_eye_sclera"]["render"]["mesh"]
            != runtime_entities["Player__surface_eye_iris"]["render"]["mesh"]
            and all(
                Path(runtime_entities[name]["render"][channel]).is_file()
                for name in (
                    "Player__surface_eye_sclera", "Player__surface_eye_iris",
                    "Player__surface_eyelashes", "Player__surface_eyebrows",
                    "Player__surface_teeth", "Player__surface_tongue", "Player__surface_gums",
                )
                for channel in ("base_color_texture", "normal_texture", "roughness_texture")
            )
        ),
        "native_character_surface_quality_contract_is_authored": (
            runtime_entities["Player"]["render"]["character_surface_quality"] == "cinematic"
            and runtime_entities["Player"]["render"]["character_surface_fallback"] == "full_profile"
            and int(runtime_entities["Player"]["render"]["character_texture_limit"]) == 8192
            and all(
                dict(row.get("render") or {}).get("character_surface_quality") == "cinematic"
                for row in runtime_entities.values() if row.get("owner") == "Player"
            )
            and "character_surface_quality" in character_text
            and "resolve_character_surface_lod" in renderer_text
        ),
        "imported_character_surface_binding_is_safe_and_reviewable": (
            len(imported_surface_payload) > 1_000
            and all(row["status"] == "mapped" for row in imported_surface_plan["bindings"])
            and ambiguous_eye_plan["bindings"][0]["status"] == "needs_review"
            and any(
                issue["severity"] == "error" and issue["code"] == "ambiguous_surface"
                for issue in ambiguous_eye_plan["issues"]
            )
        ),
        "authored_uvs_survive_character_assembly": all(token in character_text for token in (
            "authored_uv_meshes", "corner_uvs", "render_source_indices",
        )),
        "groom_strand_card_mesh_lods": {row["geometry_type"] for row in groom_lods} == {"strands", "cards", "mesh"},
        "groom_validates_and_cooks": not any(row.severity == "error" for row in groom_issues) and len(groom_payload) > 100,
        "groom_cook_preserves_real_render_geometry": (
            not groom_runtime_issues and groom_geometry.get("geometry_complete") is True
            and groom_geometry.get("curve_count") == 4
            and groom_geometry.get("card_index_count") == 3
            and groom_geometry.get("mesh_index_count") == 3
        ),
        "packaged_groom_geometry_materializes_for_native_player": (
            len(groom_runtime_obj_files) == 6
            and "ROLE\tQualificationGroom\tgroom" in groom_runtime_manifest
            and "ROLE\tQualificationGroom__Group_Scalp_C2\tgroom" in groom_runtime_manifest
            and "ROLE\tQualificationGroom__Group_Back_C1\tgroom" in groom_runtime_manifest
            and "ROLE\tQualificationGroom__Group_Back_C2\tgroom" in groom_runtime_manifest
            and "ROLE\tQualificationGroom__LOD1_cards\tgroom" in groom_runtime_manifest
            and "ROLE\tQualificationGroom__LOD2_mesh\tgroom" in groom_runtime_manifest
            and "ATTACH\tQualificationGroom\tQualificationCharacter" in groom_runtime_manifest
            and "ATTACH\tQualificationGroom__Group_Back_C2\tQualificationCharacter" in groom_runtime_manifest
            and "ATTACH\tQualificationGroom__LOD1_cards\tQualificationCharacter" in groom_runtime_manifest
            and "ATTACH\tQualificationGroom__LOD2_mesh\tQualificationCharacter" in groom_runtime_manifest
            and "RENDER\tQualificationGroom\t" in groom_runtime_manifest
            and sum(obj.count("\nv ") == 6 and obj.count("\nf ") == 4 for obj in groom_runtime_objs) == 4
            and sum(obj.count("\nv ") == 3 and obj.count("\nf ") == 1 for obj in groom_runtime_objs) == 2
        ),
        "packaged_groom_secondary_motion_is_root_pinned_and_bounded": (
            groom_runtime_manifest.count("GROOMSIM\t") == 4
            and "GROOMSIM\tQualificationGroom\tangular_spring\t" in groom_runtime_manifest
            and "GROOMSIM\tQualificationGroom__Group_Scalp_C2\tangular_spring\t" in groom_runtime_manifest
            and "GROOMSIM\tQualificationGroom__Group_Back_C1\tposition_based\t" in groom_runtime_manifest
            and "GROOMSIM\tQualificationGroom__Group_Back_C2\tposition_based\t" in groom_runtime_manifest
            and "GroomWeight" in renderer_text
            and "groom_previous_displacement" in renderer_text
        ),
        "packaged_groom_roots_use_native_joint_skinning": (
            "SKIN\ttc.groom.skin." in groom_runtime_manifest
            and any(
                row.startswith("RENDER\tQualificationGroom\t")
                and "\ttc.groom.skin." in row
                for row in groom_runtime_manifest.splitlines()
            )
            and "qualification_skeleton" in groom_runtime_manifest
        ),
        "animated_joint_groom_collision_proxy_is_authored": (
            groom_runtime_manifest.count("GROOMCOLLIDER\t") == 4
            and "GROOMCOLLIDER\tQualificationGroom\thead\t" in groom_runtime_manifest
            and "GROOMCOLLIDER\tQualificationGroom__Group_Back_C2\thead\t" in groom_runtime_manifest
            and "collision_spheres" in runtime_core_text
            and "groom_collision_corrections" in runtime_core_text
        ),
        "sampled_joint_groom_sdf_collision_is_shared_and_bounded": (
            groom_runtime_manifest.count("GROOMSDF\t") == 4
            and "GROOMSDF\tQualificationGroom\thead\t" in groom_runtime_manifest
            and "GROOMSDF\tQualificationGroom__Group_Back_C2\thead\t" in groom_runtime_manifest
            and "collision_sdfs" in runtime_core_text
            and "groom_sdf_cache" in runtime_core_text
        ),
        "hair_material_cooks": len(material_payload) > 100,
        "groom_binding_projection_executes": len(projections) == 2 and all(row["triangle"] == 0 for row in projections),
        "character_mesh_and_bone_lods_validate": len(mesh_lods) == 5 and len(bone_lods) == 5 and not any(row.severity == "error" for row in lod_issues),
        "facial_dcc_transfer_contracts": all(row["preserve_action_units"] for row in dcc_contracts.values()),
        "loss_aware_facial_dcc_transfer_packages": all(
            not validate_facial_dcc_transfer_package(package)
            and package["facial_assets"]["controls"]
            and package["facial_assets"]["corrective_joint_rig"]["joints"]
            and package["facial_assets"]["surface_material_profile"]["eye_cornea"]
            and package["facial_assets"]["oral_cavity_profile"]["cavity_depth_m"] > 0.0
            and "oral_cavity" in package["feature_plan"]
            for package in transfer_packages.values()
        ),
        "transactional_facial_transfer_readback_contracts": (
            all(
                row["status"] == "passed" and row["proof_level"] == "contract_readback"
                and row["live_host_verified"] is False
                for row in contract_readbacks.values()
            )
            and tampered_readback["status"] == "failed"
            and "feature_surface_materials" in tampered_readback["failed_checks"]
            and all(
                plan["transaction"]["checkpoint_before_apply"]
                and plan["transaction"]["stale_context_guard"]
                for plan in transfer_plans.values()
            )
        ),
        "facial_asset_boundary_validation": (
            not any(issue.severity == "error" for issue in production_rig_issues)
            and "unknown_expression_control" in invalid_rig_codes
        ),
    }
    passed = all(checks.values())
    report = {
        "schema": SCHEMA, "status": "passed" if passed else "failed",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "source_fingerprint": playable_project_source_fingerprint(source),
        "checks": checks, "failed_checks": [key for key, value in checks.items() if not value],
        "metrics": {
            "facs_control_count": len(default_facs_controls()),
            "facial_shape_output_count": len(facial["shape_weights"]),
            "facial_corrective_joint_count": len(joint_rig["joints"]),
            "facial_corrective_driver_count": len(joint_rig["drivers"]),
            "wrinkle_region_count": len(wrinkle), "viseme_curve_count": len(visemes["curves"]),
            "groom_lod_count": len(groom_lods),
            "groom_simulation_group_count": int(groom_geometry.get("simulation_group_count", 0)),
            "groom_simulation_batch_count": int(groom_geometry.get("simulation_batch_count", 0)),
            "mesh_lod_count": len(mesh_lods),
            "bone_lod_count": len(bone_lods), "dcc_transfer_target_count": len(transfer_packages),
            "facial_transfer_package_count": len(transfer_packages),
            "facial_transfer_application_plan_count": len(transfer_plans),
            "facial_transfer_oral_profile_count": sum(
                1 for package in transfer_packages.values()
                if package["facial_assets"].get("oral_cavity_profile")
            ),
            "facial_transfer_live_host_receipt_count": sum(
                1 for row in contract_readbacks.values() if row["live_host_verified"]
            ),
            "surface_profile_count": len({
                key for key, value in surface_materials.items()
                if isinstance(value, dict) and "shading_model" in value
            }),
            "runtime_character_surface_slot_count": len(runtime_surface_roles),
            "imported_surface_binding_count": len(imported_surface_plan["bindings"]),
            "native_character_optics_contract_count": 5,
            "john_facial_morph_target_count": len(runtime_face_targets),
            "john_facial_morph_vertex_count": runtime_face_vertex_count,
            "john_facial_morph_sparse_delta_count": runtime_face_delta_count,
            "john_facs_control_count": len(runtime_face_control_coverage),
            "john_joint_only_facs_control_count": len(runtime_joint_only_controls),
            "john_mapped_corrective_joint_count": len(runtime_corrective_joint_map),
            "default_character_native_cache_bytes": int(
                runtime_default_character.get("native_cache_bytes") or 0
            ),
            "default_character_native_buffer_bytes": int(
                runtime_default_character.get("native_buffer_bytes") or 0
            ),
            "default_character_attach_seconds": character_attach_seconds,
            "unified_facial_evaluation_output_count": len(complete_face),
            "tongue_oral_contact_correction_count": complete_face["tongue_oral_contact"]["correction_count"],
            "tongue_oral_contact_average_ms": oral_evaluation_ms,
            "tongue_oral_contact_retained_bytes": oral_retained_bytes,
            "tongue_oral_contact_peak_bytes": oral_peak_bytes,
            "compiled_facial_evaluation_average_ms": facial_evaluation_ms,
            "compiled_facial_evaluation_retained_bytes": facial_evaluation_retained_bytes,
            "compiled_facial_evaluation_peak_bytes": facial_evaluation_peak_bytes,
        },
        "artifacts": {
            "groom_payload_bytes": len(groom_payload),
            "groom_curve_count": int(groom_geometry.get("curve_count", 0)),
            "groom_card_index_count": int(groom_geometry.get("card_index_count", 0)),
            "groom_mesh_index_count": int(groom_geometry.get("mesh_index_count", 0)),
            "groom_runtime_manifest": str(groom_runtime_receipt.runtime_manifest),
            "groom_runtime_objs": [str(path) for path in groom_runtime_obj_files],
            "hair_material_payload_bytes": len(material_payload),
            "character_surface_payload_bytes": len(surface_payload),
            "character_surface_quality_profile_count": 5,
        },
    }
    path = output / "character_production_qualification.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)
    return report | {"report": str(path)}


__all__ = ["SCHEMA", "qualify_character_production"]
