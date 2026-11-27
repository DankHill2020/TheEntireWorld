from tech_connector.game_engine.integration.animation_gameplay_ai_qualification_service import (
    qualify_animation_gameplay_ai,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import build_unreal_parity_scorecard


def test_integrated_animation_gameplay_ai_qualification_passes_and_promotes_receipts(tmp_path):
    playable = {"run_id": "native-run", "player_sha256": "a" * 64, "variants": [
        {"qualified_id": qualified_id, "status": "passed", "checks": {"native_runtime": True}}
        for qualified_id in (
            "third_person/none", "fighting/versus",
            "first_person/arena_shooter", "first_person/survival_horror",
        )
    ]}
    result = qualify_animation_gameplay_ai(
        tmp_path, tmp_path / "evidence", iterations=25, maximum_p95_ms=100.0,
        playable_project_receipt=playable,
    )
    assert result["status"] == "passed"
    assert all(result["checks"].values())
    assert {row["gate_id"] for row in result["receipts"]} == {"runtime.animation", "runtime.world_ai"}
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=result["receipts"])
    runtime = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "core_runtime")
    gates = {row["gate_id"]: row["status"] for row in runtime["gates"]}
    assert gates["runtime.animation"] == "passed"
    assert gates["runtime.world_ai"] == "passed"


def test_integrated_qualification_refuses_host_only_evidence(tmp_path):
    result = qualify_animation_gameplay_ai(
        tmp_path, tmp_path / "evidence", iterations=1, maximum_p95_ms=100.0,
        playable_project_receipt={},
    )
    assert result["status"] == "failed"
    assert result["checks"]["packaged_native_animation_gameplay_ai"] is False


def test_integrated_qualification_is_prompt_accessible():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog, native_editor_operation_from_text,
    )
    assert native_editor_operation_catalog()["native.qualify_animation_gameplay_ai"].mutates_project is False
    assert native_editor_operation_from_text(
        "Run the animation gameplay and AI parity qualification"
    ) == "native.qualify_animation_gameplay_ai"
