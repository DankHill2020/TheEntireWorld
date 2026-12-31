"""Offline request identity, authority and plan provenance regressions."""
import json
from types import SimpleNamespace

import pytest

from reasoning_runtime.prompt.text import normalize_prompt_text
from tech_connector.services import llm_router_service as router
from tech_connector.services.prompt import prompt_intent_service as intent
from tech_connector.services.prompt import prompt_task_splitter_service as splitter
from tech_connector.services.prompt import request_language_contract_service as language


@pytest.fixture
def local_interpretation(monkeypatch):
    monkeypatch.setattr(intent, "_CACHE", {})
    monkeypatch.setattr(intent, "_model_understanding", lambda *a, **kw: None)
    monkeypatch.setattr(router, "current_llm_provider_route",
                        lambda: SimpleNamespace(provider="ollama", model="unit"))
    calls = []

    def interpret(text, evidence):
        calls.append(text)
        return {"action": "explain", "read_only_requested": True, "confidence": 0.94}

    monkeypatch.setattr(language, "resolve_request_language_semantics", interpret)
    return calls


def test_literal_identity_and_prose_correction():
    fence = "\x60\x60\x60python\n    print('teh  nwo')\n\x60\x60\x60"
    literal = 'scripts/teh.py @teh.fn "creat  nwo" `waht` ' + fence
    assert normalize_prompt_text("waht   is teh " + literal) == "what is the " + literal
    request = "Edit scripts/teh.py"
    assert language.compile_request_language_contract(request).target_references == ("scripts/teh.py",)


def test_raw_prompt_distinguishes_cache_entries(local_interpretation):
    first = "Explain what 'teh  value' means."
    second = "Explain what 'the value' means."
    for text in [first, second, first]:
        intent.understand_prompt_request(text)
    assert local_interpretation == [first, second]
    assert len(intent._CACHE) == 2


def test_clause_offsets_are_bound_to_source():
    text = "  Find   tools/teh.py, then  report the results."
    plan = splitter.split_prompt_clauses(text)
    assert len(plan.clauses) == 2
    assert all(c.text == text[slice(*c.source_span)] for c in plan.clauses)


@pytest.mark.parametrize("extra", [
    " and update client.py", " unless disabled", ". Preserve every header.", " " + "x" * 1410,
])
def test_reference_cannot_hide_complexity(extra):
    calls = []
    simple = "Inspect services/a.py"

    def resolve(text, evidence):
        calls.append(text)
        return {"action": "inspect", "target_references": ["services/a.py"]}

    assert language.compile_request_language_contract(simple, semantic_resolver=resolve).source == "deterministic"
    result = language.compile_request_language_contract(simple + extra, semantic_resolver=resolve)
    assert calls == [simple + extra]
    assert result.source == "semantic"
    if "client.py" in extra:
        assert result.target_references == ("services/a.py", "client.py")
    baseline = intent.RequestUnderstanding(simple, primary_route="project_search", confidence=0.97)
    assert not intent._needs_semantic_model(simple, baseline)
    assert intent._needs_semantic_model(simple + extra, baseline)


def test_semantic_scope_and_unresolved_ambiguity_survive_clause_projection():
    initial = intent.RequestUnderstanding(
        "Explain", primary_action="explain", source="semantic", read_only_requested=True,
        requires_clarification=True, ambiguity_reasons=["Which module?"],
    )
    plan = splitter.split_prompt_clauses("Find the module, then update the cache.").to_dict()
    result = intent._apply_clause_plan_to_understanding(initial, plan)
    assert result.requires_clarification and result.ambiguity_reasons
    assert result.read_only_requested and not result.mutation_requested
    assert result.primary_route == "chat" and not any(not task.read_only for task in result.tasks)
    allowed = intent.RequestUnderstanding("Edit", primary_route="target_discovery", mutation_requested=True)
    assert intent._apply_clause_plan_to_understanding(allowed, plan).mutation_requested


def test_semantic_units_keep_roles_without_converting_history_to_commands(monkeypatch):
    text = "Fix the formatter. The old layout used columns. Return a single line."
    roles = {"c1": "requested_action", "c2": "initial_state", "c3": "result"}
    monkeypatch.setattr(router, "current_llm_provider_route",
                        lambda: SimpleNamespace(provider="ollama", model="unit"))
    monkeypatch.setattr("tech_connector.services.ollama_service.semantic_intent_model", lambda: "unit")
    monkeypatch.setattr(router, "generate_llm_response", lambda **kw: json.dumps(
        {"action": "modify", "read_only_requested": False, "roles": roles}))
    monkeypatch.setattr(intent, "_CACHE", {})
    result = intent.understand_prompt_request(text)
    assert result.requirement_roles == roles
    assert result.requirement_units["c2"] == "The old layout used columns."
    assert result.requirement_units["c2"] not in result.constraints
    graph = splitter.build_request_task_graph(text, understanding=result)
    assert graph["requirement_roles"] == roles and graph["requirement_units"] == result.requirement_units


def test_contract_steps_preserve_metadata_and_condition_outcomes():
    rows = [
        {"id": "check", "goal_id": "eligible", "action": "inspect"},
        {"id": "write", "action": "modify", "conditional_on": "check",
         "metadata": {"requirement_ids": ["c2"]}},
        {"id": "skip", "action": "report", "conditional_on": "check", "condition_kind": "else"},
    ]
    graph = splitter.build_request_task_graph(
        "Process the eligible jobs", understanding=intent.RequestUnderstanding("Process"),
        problem_formulation={"candidate_plan": [{"id": "outline"}]},
        semantic_contract={"plan_steps": rows})
    check, write, skip = graph["goals"]
    assert graph["valid"] and check["goal_id"] == "eligible"
    assert write["metadata"]["requirement_ids"] == ["c2"]
    assert write["depends_on"] == ["eligible"]
    assert splitter.next_achievable_goals(graph) == [check]
    assert not splitter.next_achievable_goals(graph, ["eligible"])
    for value, expected in [(True, write), (False, skip)]:
        assert splitter.next_achievable_goals(
            graph, ["eligible"], condition_outcomes={"eligible": value}) == [expected]


@pytest.mark.parametrize("guard", ["absent", "change"])
def test_missing_or_cyclic_condition_is_invalid(guard):
    graph = splitter.build_request_task_graph(
        "Apply condition", understanding=intent.RequestUnderstanding("Apply"),
        semantic_contract={"plan_steps": [
            {"id": "change", "action": "modify", "conditional_on": guard}]})
    assert not graph["valid"]
    assert not splitter.next_achievable_goals(graph)
