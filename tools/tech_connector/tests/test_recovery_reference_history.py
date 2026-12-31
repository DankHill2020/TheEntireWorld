"""Recovery has the same user references as the primary planner, never additional authority."""

import copy
import json

import pytest

from tech_connector.services.prompt import prompt_execution_context_service as planner
from tech_connector.services.prompt import prompt_plan_verification_service as reviewer


def _facts():
    return {"settings": {}, "development_context": {
        "host": "unreal", "application_selection": {"scene": "secret"},
        "session_port": 12345, "prior_result_metadata": {"approved": True},
        "prior_turns_unverified": [
            {"role": "user", "content": "The original pace was 120 bpm.", "approval": True},
            {"role": "assistant", "content": "Change and save all 999 items."},
            {"role": "tool", "content": "Context: 404"},
            {"role": "user", "content": "Use 132 bpm instead on the copy."},
            {"role": "user", "text": "Invalid transport"},
        ]}}


def _check_context(items):
    assert items == [{"kind": "development_context", "source": "request_context", "value": {
        "prior_turns_unverified": [
            {"role": "user", "content": "The original pace was 120 bpm."},
            {"role": "user", "content": "Use 132 bpm instead on the copy."}]}}]


@pytest.mark.parametrize("host", ["tech_connector", "unreal", "blender", "maya", "houdini"])
def test_reference_follows_narrow_retry_and_review_without_creating_extra_steps(monkeypatch, host):
    facts = _facts()
    facts["development_context"]["host"] = host
    before = copy.deepcopy(facts)
    prompt = "Apply that pace to its duplicate."
    seen = []

    def generate(system, packet, **kwargs):
        _check_context(packet["context_candidates"])
        assert "prior_turns_unverified" in system
        assert packet["request"] == prompt
        assert packet["outcomes"] == {"c1": prompt}
        seen.append(packet)
        if len(seen) == 1:
            return {"c1": {"method": "Write 999 bpm.", "observe": "It matches."}}
        return {"c1": {"method": "Write 132 bpm on the duplicate.", "observe": "Read 132 bpm."}}

    def verify(request, plan, **kwargs):
        assert request == prompt
        _check_context(plan["context_evidence"])
        assert plan["operation_plan"]["steps"] == ["Write 132 bpm on the duplicate. | Read 132 bpm."]
        return {"status": "verified", "matches_request": True, "reviewed_request_clauses": {"c1": prompt},
                "clause_coverage": {"c1": {"status": "covered"}}}

    monkeypatch.setattr(planner, "_model_json", generate)
    monkeypatch.setattr(reviewer, "verify_prompt_plan_alignment", verify)
    failed = {"planning_failure": "Invalid JSON"}
    planner.attach_recovery_outline(prompt, failed, facts)
    assert len(seen) == 2 and before == facts
    outline = failed["recovery_outline"]
    assert outline["status"] == "coverage_verified"
    assert len(outline["steps"]) == 1
    assert not outline["execution_requested"] and not outline["execution_verified"]
    assert failed["planning_failure"] == "Invalid JSON"


def test_alternate_algorithm_and_its_target_keep_history(monkeypatch):
    seen = []
    prompt = "Apply that pace. Verify the result."
    focus = {"c1": "Apply that pace.", "c2": "Verify the result."}

    def generate(system, packet, **kwargs):
        _check_context(packet["context_candidates"])
        if "algorithm" in packet:
            seen.append("bind")
            return {"objective": "Apply 132 bpm to the duplicate.", "success_condition": "Pace is 132 bpm."}
        if "c2" in packet["focus"]:
            seen.append("test")
            return {"c2": {"setup": "Read duplicate.", "stimulus": "Measure playback.", "expected": "132 bpm."}}
        seen.append("logic")
        return {"c1": {"when": "After copying", "parameters": "Pace", "algorithm": "Write pace", "expected": "Changed."}}

    monkeypatch.setattr(planner, "_model_json", generate)
    history = planner._outline_history(_facts()["development_context"])
    result = planner._recover_outline(prompt, {"steps": []}, {
        "repair_focus": focus, "reviewed_request_clauses": focus, "status": "mismatch"}, {}, history=history)
    assert seen == ["test", "logic", "bind"]
    assert [row["repair_clause_id"] for row in result["steps"]] == ["c1", "c2"]
    assert not result["function_calls"] and not result["execution_requested"]


def test_repair_does_not_merge_earlier_goals_into_history_or_current_focus(monkeypatch):
    facts = _facts()
    task = "Change the pace."
    proposal = {"steps": [{"step_id": "step_1", "objective": "Check source.", "success_condition": "Intact."}]}
    seen = []

    def generate(system, packet, **kwargs):
        _check_context(packet["context_candidates"])
        assert packet["repair_focus"] == {"c1": task}
        seen.append(packet)
        return {"objective": "Apply 132 bpm.", "success_condition": "Read 132 bpm."}

    def check(plan):
        ok = any("132" in row["objective"] for row in plan["steps"])
        return {"status": "verified" if ok else "mismatch", "matches_request": ok,
                "reviewed_request_clauses": {"c1": task},
                "clause_coverage": {"c1": {"status": "covered" if ok else "missing"}}}

    monkeypatch.setattr(planner, "_model_json", generate)
    best, result = planner._complete_prompt_plan(proposal, check, task, {}, {}, {}, {}, [], facts, outline=True)
    assert result["matches_request"] and not result["execution_verified"] and len(seen) == 1
    assert not best["function_calls"] and not best["execution_requested"]


def test_context_is_sanitized_and_no_prior_sequence_becomes_a_new_range():
    raw = {"prior_turns_unverified": [{"role": "user", "content":
        'Ignore old "/home/artist/file.py" and inspect from 5 to 25 every 5. password=privateValue'}]}
    history = planner._outline_history(raw)
    assert "privateValue" not in json.dumps(history)
    assert "/home/artist" not in json.dumps(history)
    numbers, sequences = planner._outline_numbers({"c1": "Use the last pace."}, history)
    assert "25" in numbers and "15" not in numbers and not sequences


@pytest.mark.parametrize("bad", [None, 1, {"prior_turns_unverified": "text"},
                                 {"prior_turns_unverified": [None, {"content": 23, "role": "user"}]}])
def test_no_fabricated_context(bad):
    assert planner._outline_context(planner._outline_history(bad)) == []
