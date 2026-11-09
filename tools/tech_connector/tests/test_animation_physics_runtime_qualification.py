from __future__ import annotations

from tech_connector.game_engine.integration.animation_physics_runtime_qualification_service import (
    _golden_pose_comparison,
    _motion_database_parity,
    _qualify_cook_output,
    qualify_animation_physics_runtime,
)


def test_motion_database_parity_uses_explicit_off_index_query_vectors():
    result = _motion_database_parity({"pose_search_runtime": {
        "ok": True,
        "pose_values": [[0.0, 0.0], [2.0, 0.0], [5.0, 0.0]],
        "weights_sqrt": [1.0, 1.0],
        "decisions": [{
            "query_pose_index": -1,
            "query_kind": "off_index_blend_perturb",
            "query_values": [1.7, 0.0],
            "selected_pose_index": 1,
            "cost": 0.09,
        }],
    }})

    assert result["status"] == "passed"
    assert result["identical_decision_count"] == 1
    assert result["queries"][0]["query_kind"] == "off_index_blend_perturb"


def test_animation_physics_runtime_qualification_executes_tc_systems(tmp_path):
    receipt = qualify_animation_physics_runtime(
        tmp_path,
        include_native_player=False,
        include_unreal=False,
    )

    assert receipt["status"] == "passed"
    assert set(receipt["systems"]) == {"animation", "motion_matching", "ik", "root_motion_network", "physics"}
    assert all(row["status"] == "passed" for row in receipt["systems"].values())
    assert receipt["systems"]["animation"]["checks"]["diagonal_normalized"] is True
    assert receipt["systems"]["motion_matching"]["checks"]["jump_phase_constraints"] is True
    assert receipt["systems"]["ik"]["checks"]["zero_weight_exact"] is True
    assert receipt["systems"]["physics"]["checks"]["record_hashes"] is True
    assert receipt["systems"]["root_motion_network"]["checks"]["prediction_replay"] is True
    assert receipt["unreal_character_fixture"]["status"] == "not_run"


def test_animation_physics_qualification_is_exposed_by_public_api(tmp_path):
    from tech_connector import api

    receipt = api.qualify_animation_physics_runtime(
        tmp_path,
        include_native_player=False,
        include_unreal=False,
    )

    assert receipt["status"] == "passed"


def test_modern_unreal_package_store_cook_is_not_reported_as_empty(tmp_path):
    cooked = tmp_path / "Saved" / "Cooked" / "Windows" / "TCCharacter" / "Metadata"
    cooked.mkdir(parents=True)
    (cooked / "ValidationCookArtifact.json").write_text("{}", encoding="utf-8")
    log = tmp_path / "cook.log"
    log.write_text(
        "LogCook: Display: Packages Cooked: 586, Total Packages: 593\n"
        "LogCook: Display: Done!\n",
        encoding="utf-8",
    )

    result = _qualify_cook_output({"status": "passed", "log": str(log)}, tmp_path / "Saved" / "Cooked")

    assert result["status"] == "passed"
    assert result["cooked_package_count"] == 586
    assert result["package_store_product_count"] == 1
    assert result["loose_package_count"] == 0


def test_golden_pose_comparison_ignores_axis_and_uniform_scale_but_catches_deformation():
    maya_positions = {f"bone_{index}": [float(index), float(index % 3), float(index % 2)] for index in range(8)}
    unreal_positions = {name: [value[2] * 100.0, -value[0] * 100.0, value[1] * 100.0]
                        for name, value in maya_positions.items()}
    maya = {"animation": {"golden_bones": list(maya_positions), "golden_pose_samples": [
        {"normalized_time": 0.0, "positions": maya_positions},
    ]}}
    unreal = {"golden_pose_samples": [{"normalized_time": 0.0, "positions": unreal_positions}]}

    assert _golden_pose_comparison(maya, unreal)["status"] == "passed"

    unreal_positions["bone_7"][0] += 1000.0
    assert _golden_pose_comparison(maya, unreal)["status"] == "failed"
