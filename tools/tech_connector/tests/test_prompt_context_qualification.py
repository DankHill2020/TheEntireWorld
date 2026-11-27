import json

from tech_connector.game_engine.integration.prompt_context_qualification_service import (
    qualify_prompt_context_resolution,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    build_unreal_parity_scorecard,
    load_parity_evidence,
)


def test_context_qualification_executes_editor_application_and_symbol_matrix(tmp_path):
    receipt = qualify_prompt_context_resolution(tmp_path)

    assert receipt["status"] == "passed"
    assert receipt["gate_id"] == "prompt.context_resolution"
    assert receipt["metrics"]["total_cases"] == 38
    assert receipt["metrics"]["passed_cases"] == 38
    assert receipt["metrics"]["success_rate"] == 1.0
    assert {row["case_id"].split("-")[0] for row in receipt["cases"]} == {
        "editor", "generic", "application", "unreal", "symbol",
    }
    persisted = json.loads((tmp_path / "prompt_context_parity.json").read_text(encoding="utf-8"))
    assert persisted["status"] == "passed"


def test_context_receipt_advances_only_its_scorecard_gate(tmp_path):
    qualify_prompt_context_resolution(tmp_path)
    receipts = load_parity_evidence(tmp_path)
    report = build_unreal_parity_scorecard(tmp_path, receipts=receipts)
    prompt = next(row for row in report["dimensions"] if row["dimension_id"] == "prompt_driven")

    assert prompt["score"] == 50
    passed = {row["gate_id"] for row in prompt["gates"] if row["status"] == "passed"}
    assert "prompt.context_resolution" in passed
    assert "prompt.local_models" not in passed
