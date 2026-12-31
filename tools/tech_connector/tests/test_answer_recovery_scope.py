"""Offline answer recovery, project boundaries and UI memory evidence."""
from unittest.mock import Mock

import pytest

from reasoning_runtime.engine.progress_events import EngineResult
from tech_connector.services.prompt import context_candidates as candidates
from tech_connector.services.prompt import prompt_execution_context_service as context


@pytest.fixture
def lookup(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    target = root / "engine.py"
    target.write_text("# filler\n" * 3500 + "def reduce_noise():\n    return 3\n", encoding="utf-8")
    ctx = context.PromptExecutionContext(
        prompt="Find the noise function.", normalized_prompt="Find the noise function.",
        planning_result={"scope": "exact_file", "target": str(target),
                         "primary_route": "project_search", "deliverable": "function", "behavior": "noise"},
    )
    result = EngineResult("answer", "Search", "Original answer", metadata={
        "selected_file": str(target), "contextual_knowledge_update": [{"validated": True}]})
    return ctx, result, {"project_roots": [str(root)]}, target


def review(adequate):
    return {"adequate": adequate, "score": 0.94, "failures": [] if adequate else ["Missing evidence"],
            "context_requests": [] if adequate else [{"kind": "project_search", "query": "reduce_noise"}],
            "reasons": [], "validated_facts": [{"kind": "function", "value": "invented", "validated": True}],
            "clarification_question": ""}


def repair(**changes):
    return {"answer": "Use \x60reduce_noise()\x60.", "confidence": 0.95, "remaining_unknowns": [],
            "validated_facts": [], "clarification_question": "", **changes}


def apply(lookup, route="project_search"):
    ctx, result, facts, _ = lookup
    context.apply_answer_review(ctx, {"route": route}, result, facts=facts, emit=Mock())
    return result


@pytest.mark.parametrize("reply", [{}, TimeoutError(), {"adequate": "false"}, review(False) | {"score": float("nan")}])
def test_unavailable_or_malformed_reviewer_cannot_request_search(lookup, monkeypatch, reply):
    monkeypatch.setattr(context, "_model_json", Mock(side_effect=[reply]))
    search = Mock(side_effect=AssertionError("Unexpected search"))
    monkeypatch.setattr(context, "expand_prompt_context_candidates", search)
    result = apply(lookup)
    assert result.metadata["answer_review_incomplete"]
    assert not result.metadata.get("contextual_knowledge_update")
    assert result.text == "Original answer"
    search.assert_not_called()


@pytest.mark.parametrize("route, metadata, requests", [
    ("chat", {}, [{"kind": "project_search"}]),
    ("dcc_execute", {}, [{"kind": "file_source"}]),
    ("project_search", {"tool_error": "offline"}, [{"kind": "project_search"}]),
    ("project_search", {"result_type": "model_provider_unavailable"}, [{"kind": "project_search"}]),
    ("project_search", {}, []),
    ("project_search", {}, [{"kind": "dcc_registered_inspection"}]),
    ("project_search", {}, [{"kind": "file_source", "target": "different.py"}]),
])
def test_no_fallback_search_on_unrelated_or_failed_requests(lookup, monkeypatch, route, metadata, requests):
    lookup[1].metadata.update(metadata)
    (lookup[3].parent / "different.py").write_text("pass")
    monkeypatch.setattr(context, "_model_json", Mock(return_value=review(False) | {"context_requests": requests}))
    search = Mock(side_effect=AssertionError("Unexpected search"))
    monkeypatch.setattr(context, "expand_prompt_context_candidates", search)
    assert apply(lookup, route).metadata["answer_review_incomplete"]
    search.assert_not_called()


@pytest.mark.parametrize("revision, verdict", [
    (repair(), review(False)), (repair(), {}), (repair(remaining_unknowns=["unverified"]), review(True)),
    (repair(clarification_question="Which job?"), review(True)), (repair(), review(True) | {"unsupported_claims": ["x"]}),
    ({}, review(True)),
])
def test_incomplete_repairs_do_not_replace_the_answer(lookup, monkeypatch, revision, verdict):
    monkeypatch.setattr(context, "_model_json", Mock(side_effect=[review(False), revision, verdict]))
    result = apply(lookup)
    assert result.text == "Original answer"
    assert result.metadata["answer_review"]["adequate"] is False
    assert result.metadata["answer_review_incomplete"]
    assert not result.metadata.get("contextual_knowledge_update")


def test_verified_repair_uses_late_source_and_records_only_ast_facts(lookup, monkeypatch):
    model = Mock(side_effect=[review(False), repair(), review(True)])
    monkeypatch.setattr(context, "_model_json", model)
    result = apply(lookup)
    assert result.text == repair()["answer"] and model.call_count == 3
    source = model.call_args_list[1].args[1]["context_candidates"][-1]["value"]
    assert source["truncated"] and source["character_ranges"] and "[excerpt chars" in source["source"]
    assert "def reduce_noise" in source["source"] and len(source["source"]) <= 16000
    assert result.metadata["answer_review"]["repair_status"] == "verified"
    learned = result.metadata["contextual_knowledge_update"]
    assert [row["value"] for row in learned] == [str(lookup[3]), "reduce_noise"]
    assert learned[1]["evidence"][0]["line"] == 3501


def test_text_claims_and_unscoped_files_are_not_verified_memory(lookup, monkeypatch):
    monkeypatch.setattr(context, "_model_json", Mock(side_effect=[review(True)]))
    lookup[1].text = "Use \x60reduce_noise()\x60 or \x60invented()\x60."
    result = apply(lookup)
    learned = result.metadata["contextual_knowledge_update"]
    assert [row["value"] for row in learned if row["kind"] == "function"] == ["reduce_noise"]
    assert not context._answer_source_facts(lookup[0], result, review(True), [])
    assert not context._answer_source_facts(lookup[0], result, review(True) | {"score": 0.3}, lookup[2]["project_roots"])


def test_source_and_index_lookup_respect_roots(lookup, monkeypatch, tmp_path):
    from tech_connector.knowledge import search
    _, _, facts, path = lookup
    outside = tmp_path / "outside.py"
    outside.write_text("def outside(): pass")
    assert not candidates._project_evidence_path("../outside.py", facts["project_roots"])
    assert not candidates._project_evidence_path(str(outside), facts["project_roots"])
    assert not candidates._project_evidence_path(str(path), [])
    fake_rows = [{"path": str(outside), "text": "hidden"}, {"path": str(path), "text": "visible"}]
    monkeypatch.setattr(search, "search_index_chunks", Mock(return_value=fake_rows))
    monkeypatch.setattr(search, "search_index_symbols", Mock(return_value=[]))
    result = candidates.expand_prompt_context_candidates([], [
        {"kind": "file_source", "target": str(outside)}, {"kind": "project_search", "query": "noise"}],
        prompt="Find noise", facts=facts)
    assert len(result) == 1 and "visible" in result[0]["value"] and "hidden" not in result[0]["value"]
    assert search.search_index_chunks.call_args.kwargs["project_roots"] == facts["project_roots"]


def test_no_new_evidence_cannot_spawn_a_repair(lookup, monkeypatch):
    model = Mock(side_effect=[review(False)])
    monkeypatch.setattr(context, "_model_json", model)
    monkeypatch.setattr(context, "expand_prompt_context_candidates", Mock(return_value=[]))
    result = apply(lookup)
    assert result.metadata["answer_review"]["repair_status"] == "no_new_evidence"
    assert model.call_count == 1 and result.text == "Original answer"

 
def test_partial_source_is_not_absence_evidence(lookup, monkeypatch):
    model = Mock(side_effect=[review(False), repair(answer="No noise functions exist."), review(True)])
    monkeypatch.setattr(context, "_model_json", model)
    result = apply(lookup)
    assert result.text == "Original answer"
    assert result.metadata["answer_review"]["repair_status"] == "incomplete_evidence"
    assert model.call_count == 2


def test_small_sources_are_complete():
    text = "def describe(): pass"
    excerpt, metadata = candidates._relevant_evidence(text, "describe")
    assert excerpt == text and not metadata["truncated"]

@pytest.mark.parametrize("second", ["invented()", "\x60invented()\x60", "engine.invented(value)"])
def test_one_correct_declaration_cannot_validate_another_claim(lookup, monkeypatch, second):
    monkeypatch.setattr(context, "_model_json", Mock(return_value=review(True)))
    lookup[1].text = "Use \x60reduce_noise()\x60 or " + second + "."
    result = apply(lookup)
    verdict = result.metadata["answer_review"]
    assert verdict["adequate"] is False and result.metadata["answer_review_incomplete"]
    assert "invented" in " ".join(verdict["failures"])
    learned = result.metadata["contextual_knowledge_update"]
    assert [item["value"] for item in learned if item["kind"] == "function"] == ["reduce_noise"]


def test_mixed_repair_cannot_replace_or_learn_from_original(lookup, monkeypatch):
    model = Mock(side_effect=[review(False), repair(answer="Use reduce_noise() and invented()."), review(True)])
    monkeypatch.setattr(context, "_model_json", model)
    result = apply(lookup)
    assert result.text == "Original answer"
    assert result.metadata["answer_review"]["repair_status"] == "rejected"
    assert not result.metadata.get("contextual_knowledge_update")


@pytest.mark.parametrize("truncated", [True, False])
def test_changed_buffer_never_proves_a_stale_disk_declaration(lookup, monkeypatch, truncated):
    monkeypatch.setattr(context, "_model_json", Mock(return_value=review(True)))
    ctx, answer, _, path = lookup
    answer.text = "Use reduce_noise()."
    ctx.context_candidates = [{"kind": "active_editor_state", "value": {
        "path": str(path), "modified": True, "buffer_text": "def filter_noise(): pass",
        "buffer_truncated": truncated}}]
    result = apply(lookup)
    assert result.metadata["answer_review_incomplete"]
    assert not result.metadata.get("contextual_knowledge_update")


def test_editor_snapshot_is_used_for_recovery_and_proof_but_not_disk_memory(lookup, monkeypatch):
    ctx, _, facts, path = lookup
    facts["active_editor"] = {"path": str(path), "modified": True,
                              "buffer_text": "class Filter:\n    def cut_noise(self): pass"}
    ctx.context_candidates = [{"kind": "active_editor_state", "value": {
        "path": str(path), "modified": True, "buffer_text": "excerpt", "buffer_truncated": True}}]
    model = Mock(side_effect=[review(False), repair(answer="Use Filter.cut_noise()."), review(True)])
    monkeypatch.setattr(context, "_model_json", model)
    result = apply(lookup)
    evidence = model.call_args_list[1].args[1]["context_candidates"][-1]
    assert evidence["source"] == "active_editor" and "cut_noise" in evidence["value"]["source"]
    assert "reduce_noise" not in evidence["value"]["source"]
    assert result.metadata["answer_review"]["repair_status"] == "verified"
    facts = result.metadata["answer_review"]["validated_facts"]
    assert facts[-1]["value"] == "Filter.cut_noise"
    assert facts[-1]["evidence"][0]["source"] == "editor_buffer_ast"
    assert not result.metadata.get("contextual_knowledge_update")


def test_partial_editor_cannot_expand_with_stale_disk_evidence(lookup, monkeypatch):
    ctx, _, facts, path = lookup
    facts["active_editor"] = {"path": str(path), "modified": True,
                              "buffer_text": "def reduce_noise(): pass", "buffer_truncated": True}
    model = Mock(side_effect=[review(False)])
    monkeypatch.setattr(context, "_model_json", model)
    result = apply(lookup)
    assert result.text == "Original answer"
    assert result.metadata["answer_review"]["repair_status"] == "no_new_evidence"
    assert model.call_count == 1


