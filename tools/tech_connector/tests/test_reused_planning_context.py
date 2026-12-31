"""Shared planning regressions with fresh inputs. No running model or editor required."""
import json
from types import SimpleNamespace

import pytest

from tech_connector.services import llm_router_service as router
from tech_connector.services import project_edit_tool_loop_service as edits
from tech_connector.services.prompt import prompt_execution_context_service as planner
from tech_connector.services.prompt import prompt_plan_verification_service as reviewer


def test_recovery_keeps_siblings_and_does_not_repeat_a_clipped_request(monkeypatch):
    clauses = {f"c{i}": f"Inspect layer {i}." for i in range(1, 7)}
    calls = []
    def infer(system, packet, **kwargs):
        if "outcomes" in packet:
            ids = list(packet["outcomes"])
            calls.append(ids)
            return {key: {"method": "x" * 260 if key == "c6" else clauses[key],
                          "observe": "Layer is present."} for key in ids}
        if "focus" in packet:
            assert list(packet["focus"]) == ["c6"]
            assert packet["other_steps"] == list(clauses.values())[:-1]
            return {"c6": {"when": "partial"}}
        assert list(packet["repair_focus"]) == ["c6"]
        assert "length limit" in packet["previous_rejection"]["c6"]
        assert packet["preserved_work"] == list(clauses.values())[:-1]
        return {"objective":"Inspect the last layer.", "success_condition":"Last layer is present."}

    def verify(prompt, plan, **kwargs):
        rows = plan["operation_plan"]["steps"]
        assert [row.partition(" | ")[0] for row in rows] == [
            *list(clauses.values())[:-1], "Inspect the last layer."]
        return {"matches_request":True, "status":"verified", "reviewed_request_clauses":clauses,
                "clause_coverage":{key:{"status":"covered"} for key in clauses}}

    monkeypatch.setattr(reviewer, "_request_review_clauses", lambda *_: clauses)
    monkeypatch.setattr(planner, "_model_json", infer)
    monkeypatch.setattr(reviewer, "verify_prompt_plan_alignment", verify)
    result = planner.build_recovery_outline(" ".join(clauses.values()), {}, {})
    assert calls == [list(clauses)[:4], ["c5", "c6"], ["c6"]]
    assert result["status"] == "coverage_verified"
    assert not result["execution_requested"] and not result["execution_verified"]


@pytest.mark.parametrize("extra,retained", [("c2", ["c1"]), ("unbound", [])])
def test_transition_recovery_keeps_only_known_intact_steps(monkeypatch, extra, retained):
    response = {"c1":{"setup":"Isolated copy", "stimulus":"Change rate", "expected":"Rate changes"},
                extra:{"setup":"Incomplete"}}
    monkeypatch.setattr(planner, "_model_json", lambda *a, **kw: response)
    got = planner._state_procedure("Test rates.", {"c1":"Test rates.", "c2":"Restore rate."},
                                   {}, testing=True, preserved=[])
    assert list(got) == retained


def test_guarded_graph_shares_only_equal_fields_without_check_list(monkeypatch):
    shared = ("Create a derived clip and preserve the source name, time base and frame range. "
              "Keep original metadata and select the same frame in the duplicate.")
    calls = [{"call_id":f"planned_{i}", "arguments":{"host":"demo","operation":"derive",
              "params":{"speed":i}}, "invocation_effect":effect, "preview_binding":{"source":str(i)}}
             for i,effect in enumerate([shared, shared, shared + " Also select it."], 1)]
    packet = {"request_clauses":{"c1":"Copy the clips."}, "candidate_plan":{
        "function_calls":calls, "tool_contracts":{"demo:derive":{"preview":{}, "inspection":{"rate":"fps"}}},
        "operation":"derive", "diagnosis":"", "context_evidence":[{"source_id":"live"}]}}
    seen = []
    monkeypatch.setattr(router, "generate_llm_response",
                        lambda **kw: seen.append(json.loads(kw["prompt"])) or "{}")
    with router.locked_model_provider_route(router.LLMProviderRoute("ollama", "local")):
        reviewer._default_model_query("Check each call.", json.dumps(packet), guarded=True)
    assert list(seen[0])[-1] == "request_clauses"
    candidate = seen[0]["candidate_plan"]
    assert candidate["context_evidence"] == [{"source_id":"live"}]
    assert "operation" not in candidate
    assert candidate["tool_contracts"]["demo:derive"]["inspection"] == {"rate":"fps"}
    assert candidate["tool_contracts"]["demo:derive"]["invocation_effect"] == shared
    assert candidate["function_calls"][2] == calls[2]
    for row, before in zip(candidate["function_calls"], calls):
        assert row["arguments"] == before["arguments"]
        assert row["preview_binding"] == before["preview_binding"]


def test_ordered_and_branched_bindings_include_only_actual_prerequisites():
    from reasoning_runtime.action.action_graph_service import result_reference_findings
    def step(name, dependencies, source):
        link = {"from_action":source, "result_path":"output.id"}
        return {"id":name, "depends_on":dependencies, "args":{"items":[link]} if source else {}}

    chain = [step(str(i), [str(i-1)] if i else [], "0" if i else None) for i in range(128)]
    assert not result_reference_findings(chain)
    chain[4]["expected_outcomes"] = [{"equals":{"from_action":"4", "result_path":"id"}}]
    chain[5]["args"]["items"][0]["from_action"] = "6"
    assert [s.partition(":")[0] for s in result_reference_findings(chain)] == ["4", "5"]
    branches = [step("root", [], None), step("a", ["root"], "root"), step("b", ["root"], "a"),
                step("c", ["a", "b"], "root"), step("loop", ["loop"], "loop")]
    assert [s.partition(":")[0] for s in result_reference_findings(branches)] == ["b", "loop"]


def _request(tmp_path):
    request = ("Update price. Accept integers. Use their magnitude. Preserve zero. "
               "Keep positive values. Preserve the original input.")
    source = "def price(x: int) -> int:\n    return x\n"
    (tmp_path / "unit.py").write_text(source)
    return source, SimpleNamespace(
        user_prompt=request, selected_model="local", root=tmp_path, timeout=120,
        manifest=[{"path":"unit.py"}], approval_id="id", approved_plan_id="id",
        settings={"experimental_focused_tool_loop":True, "llamacpp_max_num_ctx":16384},
        dry_run=True, status_callback=None, timings=[], implementation_plan={},
        focused_tool_loop_diagnostics=[])


@pytest.mark.parametrize("malformed", [False, True])
def test_joint_planning_shares_exact_rules_but_never_hidden_probes(tmp_path, monkeypatch, malformed):
    source, flow = _request(tmp_path)
    route = SimpleNamespace(provider="llamacpp", model="local")
    calls = []
    def infer(model, payload, **kwargs):
        packet = json.loads(payload)
        calls.append(packet)
        assert "39127" not in payload and "68243" not in payload
        if "focus" in packet:
            assert malformed and source in packet["source_context"][0]
            probe = {"id":packet["focus"][0], "example":f"price({-39127 if len(calls)==2 else 68243})",
                     "expected":"39127" if len(calls)==2 else "68243"}
            return json.dumps({"rules":dict.fromkeys(packet["focus"], "positive magnitude"), "probe":probe})
        if "requirements" in packet:
            assert packet["source_context"] == source
            assert " ".join(packet["requirements"].values()) == flow.user_prompt
            rules = dict.fromkeys(packet["requirements"], "=")
            rules["c3"] = "absolute magnitude"
            if malformed:
                rules.pop("c6")
            return json.dumps({"rules":rules, "probes":[
                {"clause":"c3", "example":"price(-39127)", "expected":"39127"},
                {"clause":"c5", "example":"price(68243)", "expected":"68243"}]})
        assert " ".join(packet["focus_by_id"].values()) == flow.user_prompt
        if not malformed:
            assert packet["behavior_rules"] == {"c3":"absolute magnitude"}
        return json.dumps({"action":"propose_changes","changes":[
            {"action":"replace_symbol","path":"unit.py","target_symbol":"price",
             "new_content":"def price(x: int) -> int:\n    return abs(x)\n"}]})
    monkeypatch.setattr(edits, "current_model_provider_route", lambda: route)
    monkeypatch.setattr(edits, "generate_llm_response", infer)
    result = edits.try_focused_edit(flow)
    assert result and result.ok
    assert len(calls) == flow.focused_tool_loop_model_calls == (4 if malformed else 2)
    assert "focused_probes_verified_locally" in flow.focused_tool_loop_diagnostics
    assert (tmp_path / "unit.py").read_text() == source


@pytest.mark.parametrize("provider", ["llamacpp", "ollama"])
def test_split_qualifiers_stay_bound_in_joint_plan_and_writer(tmp_path, monkeypatch, provider):
    source, flow = _request(tmp_path)
    flow.settings["ollama_max_num_ctx"] = 16384
    flow.user_prompt += " Never overwrite or delete existing input."
    _, targets = edits._review_targets(flow.user_prompt)
    assert " ".join(targets.values()) != flow.user_prompt
    assert not edits._can_share_clause_plan(flow, source, dict(list(targets.items())[:-1]))
    calls = []

    def infer(model, payload, **kwargs):
        packet = json.loads(payload)
        calls.append(packet)
        if len(calls) == 1:
            assert packet["original_request"] == flow.user_prompt
            assert packet["requirements"] == targets
            assert "focus_by_id" not in packet
            assert packet["source_context"] == source
            return json.dumps({"rules":dict.fromkeys(targets, "="), "probes":[
                {"clause":"c3", "example":"price(-317)", "expected":"317"},
                {"clause":"c5", "example":"price(826)", "expected":"826"}]})
        assert "317" not in payload and "826" not in payload
        assert packet["task"] == flow.user_prompt and packet["focus_by_id"] == targets
        assert "behavior_rules" not in packet
        return json.dumps({"action":"propose_changes","changes":[
            {"action":"replace_symbol","path":"unit.py","target_symbol":"price",
             "new_content":"def price(x: int) -> int:\n    return abs(x)\n"}]})

    monkeypatch.setattr(edits, "current_model_provider_route",
                        lambda: SimpleNamespace(provider=provider, model="local"))
    monkeypatch.setattr(edits, "generate_llm_response", infer)
    result = edits.try_focused_edit(flow)
    assert result and result.ok and len(calls) == 2
    assert "focused_probes_verified_locally" in flow.focused_tool_loop_diagnostics
    assert (tmp_path / "unit.py").read_text() == source


def test_read_only_container_contract_is_distinct_from_conditional_behavior():
    from tech_connector.services.prompt.literal_function_probe import direct_argument_write

    assert edits._preserve_arguments("Compute an envelope and keep the inputs intact.")
    assert edits._preserve_arguments("Never modify arguments.")
    assert not edits._preserve_arguments("If the input is invalid, leave arguments untouched.")
    assert not edits._preserve_arguments("Keep unchanged entries in the output.")
    source = "def mix(values: list, weights: dict):\n    "
    assert "values" in direct_argument_write(source + "values.sort()", "mix")
    assert "weights" in direct_argument_write(source + "weights[0] = 1", "mix")
    assert not direct_argument_write(source + "values = list(values)\n    values.sort()", "mix")
    assert not direct_argument_write(source + "return sorted(values)", "mix")
    assert not direct_argument_write(source + "def nested(values): values.clear()", "mix")


def test_only_documentation_changes_do_not_reopen_a_disputed_behavior():
    def key(value):
        return edits._behavior_key(value, "mix")

    initial = "def mix(x): return x"
    assert key(initial) == key("def mix(x):\n    'now calibrated'\n    return x  # verified")
    assert key(initial) != key("def mix(x): return abs(x)")
    assert key(initial) != key("def mix(x): return x\ndef other(): pass")


def test_measured_rejection_rebuilds_from_original_without_replaying_failed_code():
    rejected = [{"action":"replace_symbol", "target_symbol":"render", "new_content":"bad_choice()"}]
    feedback, schema = edits._rebuild_after_contract_error(
        "unit.py", rejected, {"a":"load", "b":"keep"}, ["Caller argument overwritten"])
    assert "bad_choice" not in feedback and "Caller argument overwritten" in feedback
    assert json.loads(feedback)["declarations"] == ["render"]
    assert schema["oneOf"][0]["properties"]["outcomes"]["required"] == ["a", "b"]


def test_rebuild_binds_declared_inputs_and_cannot_repeat_same_violation():
    seen = set()
    def rejection(error):
        return edits._rebuild_after_contract_error(
            "unit.py", [{"action":"replace_symbol", "target_symbol":"mix"}], {"a":"normalize"},
            [error], source="def mix(levels, /, peaks, *, gain): pass", attempted=seen)
    feedback, schema = rejection("Line 12 calls levels.pop on a caller argument.")
    option = schema["oneOf"][0]
    assert option["required"] == ["action", "input_roles", "changes"]
    assert option["properties"]["input_roles"]["required"] == ["levels", "peaks", "gain"]
    assert "input_roles" in feedback
    assert rejection("Line 6 calls levels.pop on a caller argument.") is None
    assert rejection("Line 6 calls peaks.pop on a caller argument.") is not None


def test_unnamed_arguments_must_resolve_uniquely():
    import ast
    from tech_connector.services.prompt.literal_function_probe import bind_positional_probe

    fn = ast.parse("def total(rows: list, n: int): pass").body
    assert bind_positional_probe(fn, "[2, 3], 5") == "total([2, 3], 5)"
    other = ast.parse("def score(a, b): pass").body
    assert bind_positional_probe(fn + other, "[2, 3], 5") == "[2, 3], 5"
    for bad in ("wrong([], 4)", "run(), 4", "[], False", "([], 4)", "[], 1, 2", "[], *rest"):
        assert bind_positional_probe(fn, bad) == bad


@pytest.mark.parametrize("provider", ["ollama", "llamacpp"])
def test_literal_access_error_guides_repair_without_disclosing_probe(tmp_path, monkeypatch, provider):
    _, flow = _request(tmp_path)
    flow.settings["ollama_max_num_ctx"] = 16384
    source = "def rate(d: dict, base: int) -> int:\n    return 0\n"
    (tmp_path / "unit.py").write_text(source)
    flow.user_prompt = ("Fix rate. Use the scale field. Otherwise return base. Accept an empty dictionary. "
                        "Preserve zero. Do not modify the input.")
    _, ids = edits._review_targets(flow.user_prompt)
    calls = []

    def infer(model, payload, **kwargs):
        packet = json.loads(payload)
        calls.append(packet)
        assert "39012" not in payload and "78430" not in payload
        if len(calls) == 1:
            return json.dumps({"rules":dict.fromkeys(ids, "="), "probes":[
                {"clause":"c2", "example":"{'scale': 39012}, 8", "expected":"39012"},
                {"clause":"c3", "example":"{}, 78430", "expected":"78430"}]})
        assert "proposed_file" not in packet and len(calls) <= 3
        expression = "d.get('scale', d['fallback'])"
        if len(calls) == 3:
            assert "KeyError" in packet["feedback"]
            expression = "d.get('scale', base)"
        return json.dumps({"action":"propose_changes","changes":[
            {"action":"replace_symbol","path":"unit.py","target_symbol":"rate",
             "new_content":source.replace("return 0", "return " + expression)}]})

    monkeypatch.setattr(edits, "current_model_provider_route",
                        lambda: SimpleNamespace(provider=provider, model="local"))
    monkeypatch.setattr(edits, "generate_llm_response", infer)
    result = edits.try_focused_edit(flow)
    assert result and result.ok and len(calls) == 3
    assert "focused_literal_access_failed" in flow.focused_tool_loop_diagnostics
    assert "focused_probes_verified_locally" in flow.focused_tool_loop_diagnostics
    assert (tmp_path / "unit.py").read_text() == source


def test_clause_sharing_refuses_lossy_reconstruction_and_small_windows(tmp_path):
    source, flow = _request(tmp_path)
    _, clauses = edits._review_targets(flow.user_prompt)
    assert edits._can_share_clause_plan(flow, source, clauses)
    assert not edits._can_share_clause_plan(flow, source, {**clauses, "c6_1":"exception"})
    assert not edits._can_share_clause_plan(flow, source * 500, clauses)
    assert not edits._can_share_clause_plan(flow, source, dict(reversed(list(clauses.items()))))
    flow.settings["llamacpp_max_num_ctx"] = 4096
    assert not edits._can_share_clause_plan(flow, source, clauses)
