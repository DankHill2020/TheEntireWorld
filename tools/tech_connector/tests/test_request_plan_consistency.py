"""The request, reviewed plan and generation evidence stay bound to their owner."""
from types import SimpleNamespace

import pytest

from tech_connector.services import generation_evidence_request_service as evidence
from tech_connector.services.prompt import prompt_execution_context_service as context
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route


def request(owner="render_table", name="utilities.format_cell"):
    return {"owner": owner, "status": "evidence_required",
            "queries": [{"symbol_or_capability": name, "question": "Which arguments are required?"}]}


def generate(invoke, **kwargs):
    stage = SimpleNamespace(key="function_repair", metadata={"path": "report.py", "symbol": "render_table"})
    return evidence.generate_owner_response(stage, invoke, prompt="Keep the header", **kwargs)


@pytest.fixture
def lookup(monkeypatch):
    from tech_connector.services import symbol_evidence_service

    lookups = []

    def provide(query, *, project_root, allow_official_research, **_):
        assert not allow_official_research
        lookups.append((query, project_root))
        return {"evidence": [{"qualified_name": "utilities.format_cell",
                              "signature": "format_cell(data, precision)", "evidence_id": "record-17",
                              "authoritative_signature": True}]}

    monkeypatch.setattr(symbol_evidence_service, "build_symbol_evidence_packet", provide)
    return lookups


def test_resume_one_owner_keeping_the_original_output_contract(tmp_path, lookup):
    calls, timings = [], []
    schema = {"type": "object", "properties": {"source": {"type": "string"}},
              "required": ["source"], "additionalProperties": False}

    def invoke(**options):
        from jsonschema import validate
        calls.append(options)
        result = request() if len(calls) == 1 else {"source": "return format_cell(row, 2)"}
        validate(result, options["response_format"])
        return result

    with evidence.generation_evidence_scope(tmp_path, timings):
        answer = generate(invoke, model="chosen", response_format=schema)
    assert answer == {"source": "return format_cell(row, 2)"}
    assert len(calls) == 2 and len(lookup) == 1 and lookup[0][1] == str(tmp_path.resolve())
    assert calls[1]["prompt"].startswith(calls[0]["prompt"])
    assert "format_cell(data, precision)" in calls[1]["prompt"]
    assert calls[1]["model"] == "chosen" and "anyOf" not in schema
    assert timings[0]["evidence_ids"] == ["record-17"]
    assert evidence.current_generation_evidence_context() is None
    assert generate(lambda **payload: payload)["prompt"] == "Keep the header"


@pytest.mark.parametrize("response,reason,count", [
    (request("other"), "invalid_evidence_request", 0),
    ({**request(), "source": "untrusted"}, "invalid_evidence_request", 0),
    (request(name="utilities.parse_cell"), "evidence_unresolved", 1),
    (request(), "repeated_evidence_request", 1),
])
def test_never_accept_unbound_or_repeated_evidence(tmp_path, lookup, response, reason, count):
    with evidence.generation_evidence_scope(tmp_path, []):
        with pytest.raises(evidence.GenerationEvidenceResolutionRequired) as error:
            generate(lambda **_: response)
        assert error.value.resolution["status"] == reason
        assert evidence.current_generation_evidence_context() is None
    assert len(lookup) == count


def test_revision_rebinds_every_consumer_and_keeps_user_scope(monkeypatch):
    from tech_connector.services.prompt import prompt_intent_service, prompt_plan_verification_service as verifier

    monkeypatch.setattr(prompt_intent_service, "_model_understanding", lambda *a, **k: None)

    raw = 'In Blender, inspect the active UV layout and list overlapping islands.'
    old = {"primary_route": "action_graph", "model_role": "plan", "host": "blender",
           "steps": [{"step_id": "old", "action": "inspect", "objective": "Inspect selection"}],
           "function_calls": [{"action_type": "query_dcc",
                               "arguments": {"host": "blender", "operation": "scene.development_context"}}]}
    revised = {**old, "steps": [{"step_id": "fetch", "action": "inspect", "objective": "Read UVs"},
                                {"step_id": "report", "action": "report", "objective": "List overlaps",
                                 "depends_on": ["fetch"]}],
               "function_calls": [{**old["function_calls"][0], "reason": "Read UVs for overlap report"}]}

    def review(prompt, candidate, **kw):
        assert prompt == raw
        assert [row["task_id"] for row in candidate["task_graph"]["goals"]] == ["fetch", "report"]
        return {"matches_request": True, "status": "reviewed", "execution_verified": False}

    def repair(plan, verify, *args, **kw):
        return revised, verify(revised)

    monkeypatch.setattr(context, "plan_prompt_with_context", lambda *a, **k: (old, []))
    monkeypatch.setattr(context, "_complete_prompt_plan", repair)
    monkeypatch.setattr(verifier, "verify_prompt_plan_alignment", review)
    monkeypatch.setattr(context, "gather_prompt_context_candidates", lambda *a, **k: ([], {}))
    result = context.build_prompt_execution_context(raw, decision_facts={
        "explicit_plan_review": True, "settings": {"dcc_literal_planning_enabled": False}})
    assert result.planning_result["request_plan_verification"]["matches_request"]
    assert result.problem_formulation["candidate_plan"] == revised["steps"]
    for view in (result.request_understanding, result.task_graph):
        contract = view["semantic_execution_contract"]
        assert contract["plan_steps"] == revised["steps"]
        assert contract["planner_function_calls"] == revised["function_calls"]
        assert contract["request_intent"]["objective"] == raw
    assert result.task_graph["goals"][1]["depends_on"] == ["fetch"]


@pytest.mark.parametrize("text,route", [
    ("Find the material importer and explain how it works.", "project_search"),
    ("Explain how to create a collection in Blender.", "chat"),
])
def test_secondary_clause_does_not_change_destination(text, route):
    ctx = context.build_prompt_execution_context(text, fast_preview=True)
    decision = classify_prompt_route(text, execution_context=ctx)
    assert decision.route == route
    assert decision.mutation_scope == "read_only"


def test_source_literals_survive_the_full_preview():
    raw = 'In Maya, edit tools/teh.py to output "nwo  4".'
    ctx = context.build_prompt_execution_context(raw, fast_preview=True)
    assert ctx.prompt == raw and '"nwo  4"' in ctx.normalized_prompt
    assert ctx.request_understanding["target_file"] == "tools/teh.py"
    decision = classify_prompt_route(raw, execution_context=ctx)
    assert decision.target_identifier == "tools/teh.py"


def test_read_requests_keep_distinct_arguments_and_dependencies():
    from tech_connector.services.prompt.planning_result_checks import _validate_planning_result
    reads = [{"action_type": "query_dcc", "arguments": {"host": "blender",
              "operation": "scene.development_context", "params": {"targets": [target]}},
              "call_id": name, "depends_on": parents}
             for name, target, parents in [("source", "Source", []), ("dest", "Dest", ["source"])]]
    result = _validate_planning_result(
        {"host": "blender", "primary_route": "dcc_query", "function_calls": reads},
        context._action_catalog(), {},
    )
    assert result["function_calls"] == reads
    assert result["primary_route"] == "action_graph"


@pytest.mark.parametrize("port,host", [(18296, "unreal"), (18295, "maya"), (None, "unreal")])
def test_wrong_session_never_confirms_or_repeats_a_write(port, host):
    from tech_connector.services.action_dispatch import _dispatch_native_transaction
    from unittest.mock import Mock

    facade = Mock()
    facade.select_session.return_value = {"ok": True}
    facade.run_native_transaction.return_value = {
        "ok": True, "host": host, "session_port": port,
        "recovery": {"status": "restored", "coverage_complete": True},
    }
    run = SimpleNamespace(approved=True, dry_run=False, service=lambda _: lambda host: facade,
                          policy={"dcc_session_ports": {"unreal": 18295}})
    steps = [{"action": "set", "path": "unreal.scene", "member": "scale", "value": 4},
             {"action": "get", "path": "unreal.scene", "member_path": "scale",
              "expect": {"op": "equals", "value": 4}}]
    receipt = _dispatch_native_transaction(
        run, {}, "unreal", {"steps": steps}, query_only=False, settings={})
    assert not receipt["ok"] and receipt["requires_reconciliation"] and not receipt["retryable"]
    assert "session" in receipt["error"]
    mismatch = _dispatch_native_transaction(
        run, {}, "unreal", {"steps": steps, "session_port": 7777}, query_only=False, settings={})
    assert mismatch["status"] == "session_selection_required"
    facade.run_native_transaction.assert_called_once()


def test_changed_editor_target_cannot_authorize_edit():
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.services.prompt.prompt_dispatch_service import PromptDispatchService

    text = "Edit the current file to return the blend weights from Maya."
    ctx = context.build_prompt_execution_context(text, fast_preview=True, decision_facts={"active_path": "weights.py"})
    decision = classify_prompt_route(text, active_path="other.py", execution_context=ctx)
    result = PromptDispatchService().dispatch(decision.to_dict(), RequestContext(text=text), lambda _: None)
    assert result.metadata["result_type"] == "route_contract_conflict"
    assert result.metadata["routing_inspector"]["dispatch"] == "blocked"


def test_api_proof_is_field_specific_and_bound_to_one_symbol(monkeypatch, tmp_path):
    from tech_connector.services import symbol_evidence_service

    requested = request()
    requested["queries"][0]["required_fields"] = ["signature", "return_contract"]
    target = {"qualified_name": "utilities.format_cell", "signature": "format_cell(row)",
              "authoritative_signature": True, "evidence_id": "target"}
    neighbour = {**target, "qualified_name": "utilities.split_cell", "evidence_id": "other",
                 "return_type": "str"}
    monkeypatch.setattr(symbol_evidence_service, "build_symbol_evidence_packet",
                        lambda *a, **k: {"evidence": [neighbour, target]})

    def resolve():
        return evidence.resolve_generation_evidence_request(requested, project_root=tmp_path)

    assert resolve()["status"] == "evidence_unresolved"
    assert not resolve()["new_evidence"]
    target["signature"] += " -> str"
    result = resolve()
    assert result["ok"] and result["new_evidence"] == [{**target, "return_contract": "str"}]
    requested["queries"][0]["required_fields"].append("guessed_field")
    assert resolve()["status"] == "invalid_evidence_request"


def test_fenced_evidence_must_be_the_only_output(tmp_path, lookup):
    import json

    payload = "```json\n" + json.dumps(request()) + "\n```"
    assert evidence.parse_generation_evidence_request(payload)["ok"]
    with evidence.generation_evidence_scope(tmp_path, []):
        with pytest.raises(evidence.GenerationEvidenceResolutionRequired) as error:
            generate(lambda **_: payload + "\nreturn unexplained_value")
    assert error.value.resolution["status"] == "invalid_evidence_request"
    assert not lookup


def test_rejected_revision_cannot_carry_forward_steps_or_claim_a_review():
    from tech_connector.services.prompt.planning_defaults import _apply_planning_result

    contract = {"plan_steps": [{"step_id": "withdrawn"}], "planner_function_calls": [{"action": "old"}]}
    plan = {"steps": [], "model_role": "plan", "planning_failure": "No current target"}
    _apply_planning_result(SimpleNamespace(), {}, contract, plan)
    assert not contract["plan_steps"] and not contract["planner_function_calls"]
    assert contract["source"] == "planning_model"


@pytest.mark.parametrize("target,allowed", [
    ("C:/scene/src/./build.py", True),
    ("c:/SCENE/src/build.py", True),
    ("C:/scene/vendor/build.py", False),
    ("C:/other/src/build.py", False),
    ("build.py", False),
])
def test_scope_comparison_requires_the_whole_project_path(target, allowed):
    original = {"target": "src/build.py", "kind": "edit_then_verify"}
    proposed = {"target": target, "function_calls": [{"action_type": "edit"}], "execution_requested": True}
    context._respect_request_scope(proposed, original, {}, "C:/scene")
    assert proposed["target"] == original["target"]
    assert bool(proposed.get("planning_failure")) is not allowed
    assert proposed["execution_requested"] is allowed
    assert bool(proposed["function_calls"]) is allowed
