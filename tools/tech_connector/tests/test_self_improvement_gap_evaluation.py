from __future__ import annotations

import json

from tech_connector.services.maintenance_service import MaintenanceService
from tech_connector.services.self_improvement_gap_evaluation_service import (
    GapEvaluationCase,
    _Outcome,
    run_self_improvement_gap_evaluation,
)


def _receipt(case_id: str, passed: bool) -> dict:
    return {
        "cases": [{
            "case_id": case_id,
            "prompt": "test prompt",
            "status": "passed" if passed else "failed",
            "failure": "missing context" if not passed else "",
        }]
    }


def test_gap_suite_persists_findings_and_resolves_them_on_later_pass(tmp_path, monkeypatch):
    import tech_connector.services.self_improvement_gap_evaluation_service as suite

    state = tmp_path / "state"
    output = tmp_path / "reports"
    service = MaintenanceService(state)
    monkeypatch.setattr(suite, "qualify_prompt_context_resolution", lambda *_: _receipt("context", False))
    monkeypatch.setattr(suite, "qualify_code_edit_prompts", lambda *_args, **_kwargs: _receipt("edit", True))
    monkeypatch.setattr(suite, "_context_outcomes", lambda: [])
    monkeypatch.setattr(suite, "_pipeline_outcomes", lambda _root: [])
    monkeypatch.setattr(suite, "_generation_outcomes", lambda: [])
    monkeypatch.setattr(suite, "_dcc_prompt_surface_outcomes", lambda: [])

    first = run_self_improvement_gap_evaluation(
        output, source_root=tmp_path, maintenance=service,
    )
    assert first["total"] == 2
    assert first["failed"] == 1
    assert first["new_gaps"] == 1
    assert service.status()["open_capability_gaps"] == 1
    assert first["cases"][0]["improvement"]["requires_approval"] is True
    assert first["cases"][0]["improvement"]["automatic_source_changes"] is False
    assert first["cases"][0]["improvement"]["local_plan_available"] is True
    assert first["cases"][0]["improvement"]["research_recommended"] is False
    assert first["cases"][0]["improvement"]["recommended_next_step"] == "request_approval_for_scoped_implementation"

    monkeypatch.setattr(suite, "qualify_prompt_context_resolution", lambda *_: _receipt("context", True))
    second = run_self_improvement_gap_evaluation(
        output, source_root=tmp_path, maintenance=service,
    )
    assert second["failed"] == 0
    assert second["resolved_gaps"] == 1
    assert service.status()["open_capability_gaps"] == 0
    saved = json.loads((output / "self-improvement-gap-evaluation.json").read_text(encoding="utf-8"))
    assert saved["schema"].endswith(".v1")


def test_gap_suite_case_ids_are_stable_and_domain_scoped():
    case = GapEvaluationCase(
        "semantic.context.001", "semantic_comprehension", "resolve this", "that_file",
    )
    outcome = _Outcome(case, False, "editor_selection", {"prompt": "explain this file"}, 1.25)
    assert outcome.case.case_id == "semantic.context.001"
    assert outcome.case.domain == "semantic_comprehension"


def test_code_generation_guard_adversarial_matrix_is_green():
    from tech_connector.services.self_improvement_gap_evaluation_service import (
        _generation_outcomes,
    )

    outcomes = _generation_outcomes()
    assert len(outcomes) >= 15
    assert all(item.passed for item in outcomes), [
        item.case.case_id for item in outcomes if not item.passed
    ]
