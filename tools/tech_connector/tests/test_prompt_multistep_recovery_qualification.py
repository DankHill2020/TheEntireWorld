from tech_connector.game_engine.integration.prompt_multistep_recovery_qualification_service import (
    qualify_prompt_multistep_recovery,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    build_unreal_parity_scorecard,
)


def test_prompt_multistep_recovery_qualifies_real_project_edit_workflow(tmp_path):
    result = qualify_prompt_multistep_recovery(tmp_path / "qualification")

    assert result["status"] == "passed"
    assert result["success_rate"] == 1.0
    assert all(result["tasks"].values())
    assert result["runtime_tests"] >= 4
    assert result["workflow_checks"] == 46
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=[result["receipt"]])
    prompt = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "prompt_driven")
    gate = next(gate for gate in prompt["gates"] if gate["gate_id"] == "prompt.multistep_recovery")
    assert gate["status"] == "passed"
    assert prompt["score"] == 45  # automatic registered-surface + safety + this 15-point gate


def test_prompt_multistep_recovery_qualification_is_exposed_by_public_api(tmp_path):
    from tech_connector.api import qualify_prompt_multistep_recovery as qualify

    result = qualify(tmp_path / "public")

    assert result["status"] == "passed"
    assert result["receipt"]["gate_id"] == "prompt.multistep_recovery"
