"""Scope, evidence and source identity across semantic and answer stages."""
from unittest.mock import Mock

import pytest

from reasoning_runtime.engine.progress_events import EngineResult
from tech_connector.services.conversation_workspace_service import merge_workspace_update
from tech_connector.services.prompt import context_candidates as evidence
from tech_connector.services.prompt import prompt_execution_context_service as context
from tech_connector.services.prompt.planning_defaults import _missing_context_reference_keys
from tech_connector.services.prompt.prompt_intent_service import _bounded_semantic_conversation_context


def gather(prompt, **facts):
    return evidence.gather_prompt_context_candidates(prompt, {"primary_route": "project_search"},
        {**facts, "settings": {"ai_work_memory_enabled": False}})


@pytest.mark.parametrize("case", ["workspace", "selection", "receipt", "review"])
def test_cleared_or_unverified_context_cannot_resurrect_old_files(case):
    workspace = merge_workspace_update(None, {"selected_files": ["old.py"]})
    facts = {"active_path": "editor.py", "operation_memory": {
        "selected_file": "old.py", "conversation_workspace": workspace},
        "prior_result_metadata": {"selected_file": "old.py"}}
    if case == "workspace":
        facts["conversation_workspace"] = {}
    elif case == "selection":
        facts["conversation_workspace"] = merge_workspace_update(workspace, {"selected_files": []})
    elif case == "receipt":
        facts["prior_result_metadata"]["outcome"] = {"state": "reconciliation_required"}
    else:
        facts["prior_result_metadata"]["answer_review_incomplete"] = True
    semantic = _bounded_semantic_conversation_context(facts)
    assert not semantic["operation"]["selected_file"]
    assert not semantic["workspace"]["entities"]
    for prompt in ["Inspect that file", "Review those files"]:
        _, refs = gather(prompt, **facts)
        assert _missing_context_reference_keys(prompt, refs)
    assert gather("Review the active file", **facts)[1]["that_file"]["value"] == "editor.py"


def test_complete_ordered_selection_and_no_stale_ordinal():
    ordered = [f"file_{n}.py" for n in range(39, -1, -1)]
    facts = {"selected_files": ordered, "primary_file": ordered[23], "active_path": "editor.py"}
    rows, refs = gather("Review those files", **facts)
    assert refs["those_files"]["value"] == ordered
    assert [r["value"] for r in rows if r["source"] == "selected_files"] == ordered
    assert gather("Inspect that file", **facts)[1]["that_file"]["value"] == ordered[23]
    assert gather("Inspect the second file", **facts)[1]["that_file"]["value"] == ordered[1]
    assert gather("Inspect this file", **facts)[1]["that_file"]["value"] == "editor.py"
    missing = "Review the 41st file"
    assert _missing_context_reference_keys(missing, gather(missing, **facts)[1])
    assert _missing_context_reference_keys("Compare the selected files", {"that_file": {"value": "editor.py"}})


def test_index_discovery_and_followup_both_stay_in_project(monkeypatch, tmp_path):
    from tech_connector.services import project_search_service as search

    root = tmp_path / "project"
    root.mkdir()
    path = root / "main.py"
    path.write_text("pass")
    other = tmp_path / "main.py"
    other.write_text("pass")
    rows = Mock(return_value=[{"path": str(other), "rel_path": "main.py"}, {"path": str(path)}])
    monkeypatch.setattr(search, "_function_location_rows", rows)
    monkeypatch.setattr(search, "_function_location_terms", Mock(return_value=["main"]))
    facts = {"project_roots": [str(root)], "active_path": str(other)}
    initial, _ = gather("Find relevant implementations", **facts)
    follow = evidence.expand_prompt_context_candidates([], [{"kind": "project_file_candidates"}],
                                                      prompt="Find relevant implementations", facts=facts)
    for result in (initial, follow):
        assert [r["value"] for r in result if r["kind"] == "file_guess"] == [str(path)]
    assert rows.call_count == 2
    assert all(c.kwargs["project_roots"] == [str(root)] and not c.kwargs["active_path"]
               for c in rows.call_args_list)
    assert not evidence._resolve_candidate_file(str(other), facts)
    assert not evidence._resolve_candidate_file(str(path), {})
    assert evidence._resolve_candidate_file("main.py", facts) == str(path)


def test_long_buffer_uses_current_cursor_and_marks_partial_selection():
    body = "# line\n" * 5100 + "def final_entry(): return 1\n" + "# other\n" * 3100
    rows, refs = gather("Review the selected code", active_editor={
        "path": "long.py", "cursor_line": 5101, "buffer_text": body, "selection_text": body})
    editor = next(row["value"] for row in rows if row["kind"] == "active_editor_state")
    assert editor["buffer_truncated"] and "final_entry" in editor["buffer_text"]
    assert len(editor["buffer_text"]) <= 24000
    assert refs["editor_selection"]["truncated"]
    assert refs["editor_selection"]["total_chars"] == len(body)


def test_absence_claims_must_conflict_with_source_in_the_same_file():
    ctx = context.PromptExecutionContext(prompt="Find noise", planning_result={
        "target": "right.py", "scope": "exact_file", "behavior": "noise", "deliverable": "function"})
    meta = {"selected_file": "right.py", "evidence_tier": 2}
    ctx.context_candidates = [
        {"kind": "explicit_request_constraints", "value": ["noise"]},
        {"kind": "file_symbols", "value": {"file": "wrong.py", "symbols": ["noise"]}}]
    check = context._deterministic_answer_review
    assert check(ctx, "No noise functions exist.", meta)["adequate"]
    ctx.context_candidates.append({"kind": "file_symbols", "value": {"file": "right.py", "symbols": ["noise"]}})
    assert not check(ctx, "No noise functions exist.", meta)["adequate"]
    assert check(ctx, "Use noise(None) with no side effects.", meta)["adequate"]


def test_unconfirmed_callable_cannot_pass_repair_with_only_a_positive_review(monkeypatch, tmp_path):
    source = tmp_path / "sample.py"
    source.write_text("def present(): pass")
    ctx = context.PromptExecutionContext(prompt="Find the function.", planning_result={
        "target": str(source), "scope": "exact_file", "primary_route": "project_search", "deliverable": "function"})
    result = EngineResult("answer", "Search", "Original", metadata={"selected_file": str(source)})
    review = {"adequate": False, "reviewer": "planning_model", "context_requests": [{"kind": "file_source"}]}
    monkeypatch.setattr(context, "_answer_model_response", Mock(return_value={
        "answer": "Use \x60invented()\x60.", "confidence": 0.99}))
    monkeypatch.setattr(context, "review_prompt_answer", Mock(return_value={"adequate": True, "score": 0.99}))
    answer, verdict = context.continue_answer_search(ctx, {"route": "project_search"}, result, review,
                                                     facts={"project_roots": [str(tmp_path)]})
    assert answer == "Original" and not verdict["adequate"] and verdict["repair_status"] == "rejected"


def test_active_tab_does_not_resolve_historical_reference():
    assert not gather("Inspect the previous file", active_path="editor.py")[1]
    assert gather("Inspect the current file", active_path="editor.py")[1]["that_file"]["value"] == "editor.py"


def test_answer_recovery_cannot_broaden_a_selected_file_set(tmp_path):
    files = [tmp_path / name for name in ("one.py", "two.py", "other.py")]
    for path in files:
        path.write_text("pass")
    ctx = context.PromptExecutionContext(prompt="Check those files", planning_result={"scope": "selected_files"},
        resolved_references={"those_files": {"value": [str(p) for p in files[:2]]}})
    review = {"adequate": False, "reviewer": "planning_model", "context_requests": [
        {"kind": "project_search"}, {"kind": "file_source", "target": "two.py"},
        {"kind": "file_symbols", "target": "other.py"}]}
    requests = context._answer_search_requests(ctx, {"route": "project_search"},
        EngineResult("answer", "Search", "Original"), review, {"project_roots": [str(tmp_path)]})
    assert [row["target"] for row in requests] == [str(files[1])]
