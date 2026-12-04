import hashlib

import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.authoring.animation_production_ai_service import (
    audit_motion_training_library, build_animation_mesh_collider, evaluate_animation_quality,
    sample_sdf_volume, solve_pose_against_geometry, solve_prop_interactions,
)


def test_mesh_bvh_and_sdf_geometry_contacts_project_controls_to_real_surfaces():
    mesh = build_animation_mesh_collider(
        [[-2, 0, -2], [-2, 0, 2], [2, 0, -2], [2, 0, 2]],
        [[0, 1, 2], [2, 1, 3]], collider_id="floor",
    )
    solved = solve_pose_against_geometry(
        {"foot": [0, 0.02, 0]}, [mesh], control_radii={"foot": 0.1},
    )
    assert solved["pose"]["foot"][1] == pytest.approx(0.1)
    assert solved["maximum_penetration"] == pytest.approx(0.08)

    sdf = {"type": "sdf", "resolution": [2, 2, 2], "bounds_min": [-1, -1, -1], "bounds_max": [1, 1, 1],
           "values": [-1, -1, 1, 1, -1, -1, 1, 1]}
    distance, gradient = sample_sdf_volume(sdf, [0, 0, 0])
    assert distance == pytest.approx(0.0)
    assert gradient[1] == pytest.approx(1.0)


def test_two_hand_prop_grip_and_look_at_constraints_are_solved():
    result = solve_prop_interactions(
        {
            "hero": {"pose": {"hand_l": [-1, 1, 0], "hand_r": [1, 1, 0], "head": [0, 2, 0]}},
            "sword": {"pose": {"grip_l": [-0.2, 1, 1], "grip_r": [0.2, 1, 1], "tip": [0, 2, 3]}},
        },
        [
            {"type": "two_hand_grip", "actor_a": "hero", "control_a": "hand_l", "secondary_control": "hand_r",
             "actor_b": "sword", "control_b": "grip_l", "secondary_socket": "grip_r"},
            {"type": "look_at", "actor_a": "hero", "control_a": "head", "actor_b": "sword", "control_b": "tip"},
        ],
    )
    assert result["actors"]["hero"]["pose"]["hand_l"] == pytest.approx(result["actors"]["sword"]["pose"]["grip_l"])
    assert result["actors"]["hero"]["pose"]["hand_r"] == pytest.approx(result["actors"]["sword"]["pose"]["grip_r"])
    assert len(result["actors"]["hero"]["rotations"]["head"]) == 4


def test_animation_quality_report_blocks_slide_penetration_and_quaternion_flips():
    frames = [
        {"pose": {"hips": [0, 1, 0], "foot": [0, 0, 0]}, "rotations": {"hips": [0, 0, 0, 1]}},
        {"pose": {"hips": [1, 1, 0], "foot": [0.2, -0.03, 0]}, "rotations": {"hips": [0, 0, 0, -1]}},
        {"pose": {"hips": [2, 1, 0], "foot": [0.4, 0, 0]}, "rotations": {"hips": [0, 0, 0, 1]}},
        {"pose": {"hips": [3, 1, 0], "foot": [0.6, 0, 0]}, "rotations": {"hips": [0, 0, 0, 1]}},
    ]
    report = evaluate_animation_quality(frames, contacts={"foot": [0, 1, 2, 3]})
    assert report["passed"] is False
    assert {"foot_slide_per_contact", "maximum_ground_penetration", "quaternion_sign_flips"} <= set(report["failures"])


def test_training_library_audit_requires_license_hash_and_files(tmp_path):
    clip = tmp_path / "walk.bin"; clip.write_bytes(b"approved motion")
    digest = hashlib.sha256(clip.read_bytes()).hexdigest()
    qualified = audit_motion_training_library({"license": "CC0-1.0", "clips": [{"id": "walk", "file": "walk.bin", "sha256": digest}]}, root=tmp_path)
    assert qualified["qualified"] is True
    rejected = audit_motion_training_library({"clips": [{"id": "walk", "file": "walk.bin", "sha256": "bad"}]}, root=tmp_path)
    assert rejected["qualified"] is False
    assert len(rejected["issues"]) == 2


def test_public_api_exposes_production_animation_qualification():
    mesh = TCEditorAPI.build_animation_environment_mesh([[0, 0, 0], [0, 0, 1], [1, 0, 0]], [[0, 1, 2]])
    solved = TCEditorAPI.solve_animation_geometry_contacts({"foot": [0.1, 0.01, 0.1]}, [mesh], control_radii={"foot": 0.1})
    assert solved["status"] == "solved"
