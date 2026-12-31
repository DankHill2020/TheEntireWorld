"""Offline edit route regressions. Never contact a provider or run generated code."""
from types import SimpleNamespace
import json

import pytest

from tech_connector.services import project_edit_tool_loop_service as loop
from tech_connector.services.local_decoder_service import LocalDecoder
from tech_connector.services.project_edit.validation.callable_bindings import approved_interfaces, binding_gap


SOURCE = "def offset(x: int, delta: int) -> int:\n    return 0\n"
REQUEST = ("Revise offset. Take two integers. Add the delta to x. Accept negative deltas. "
           "Allow a zero result. Return an integer.")


def workflow(tmp_path, monkeypatch, provider):
    route = SimpleNamespace(provider=provider, model="chosen", cloud_active=provider not in {"ollama", "llamacpp"})
    monkeypatch.setattr(loop, "current_model_provider_route", lambda: route)
    (tmp_path / "tool.py").write_text(SOURCE, encoding="utf8")
    flow = SimpleNamespace(
        user_prompt=REQUEST, root=tmp_path, selected_model="chosen", implementation_plan={},
        manifest=[{"path": "tool.py"}], dry_run=True, approval_id="a", approved_plan_id="a",
        settings={"experimental_focused_tool_loop": True, "llamacpp_max_num_ctx": 4096,
                  "ollama_max_num_ctx": 4096, provider + "_max_num_ctx": 16384},
        timings=[], status_callback=None, timeout=92, focused_tool_loop_diagnostics=[])
    return flow, route


@pytest.mark.parametrize("provider", ["ollama", "llamacpp", "openai"])
def test_probe_generator_cannot_supply_writer_strategy(tmp_path, monkeypatch, provider):
    flow, _ = workflow(tmp_path, monkeypatch, provider)
    source = 'def bill(prices: dict, waived: set) -> int:\n    """Total price."""\n    return 0\n'
    (tmp_path / "tool.py").write_text(source)
    flow.user_prompt = ("Fix bill. Sum the prices. Exclude waived items. Include credits. "
                        "Return zero for empty data. Don't change the client's inputs.")
    calls = []
    def infer(model, prompt, **options):
        calls.append(prompt)
        if len(calls) == 1:
            assert "algorithm" not in options["response_format"]["properties"]
            return json.dumps({
                "input_roles":{"waived":"prices keys"},
                **({"algorithm":{"result":"UNTRUSTED"}} if provider == "ollama" else {}),
                "ordinary":{"clause":"Exclude waived items.",
                            "example":{"prices":"{'audio':937, 'film':4}", "waived":"{'audio'}"},
                            "expected":"4"},
                "boundary":{"clause":"Include credits.",
                            "example":{"prices":"{'film':-33}", "waived":"set()"},
                            "expected":"-33"}})
        assert flow.user_prompt in prompt and "937" not in prompt and "UNTRUSTED" not in prompt
        assert "private" in options["system"].lower() and "key in waived" in prompt
        return source.replace("return 0", "return sum(v for k, v in prices.items() if k not in waived)")
    monkeypatch.setattr(loop, "generate_llm_response", infer)
    outcome = loop.try_focused_edit(flow)
    assert outcome and outcome.ok and len(calls) == 2, flow.focused_tool_loop_diagnostics
    assert (tmp_path / "tool.py").read_text() == source


@pytest.mark.parametrize("recover", [False, True])
def test_rejected_declaration_is_never_an_input_to_body_recovery(tmp_path, monkeypatch, recover):
    flow, _ = workflow(tmp_path, monkeypatch, "ollama")
    source = 'def combine(base: dict, other: dict) -> dict:\n    """Combine."""\n    return {}\n'
    (tmp_path / "tool.py").write_text(source)
    flow.user_prompt = ("Fix combine. Return a new dictionary. Copy the base. "
                        "Add entries from other. Later keys win. Preserve the inputs.")
    calls = []
    def infer(model, prompt, **options):
        calls.append(prompt)
        if len(calls) == 1:
            return json.dumps({
                "ordinary":{"clause":"Add entries from other.",
                            "example":{"base":"{'x':2}", "other":"{'y':9}"},
                            "expected":"{'x':2,'y':9}"},
                "boundary":{"clause":"Later keys win.",
                            "example":{"base":"{'x':1}", "other":"{'x':4}"}, "expected":"{'x':4}"}})
        if len(calls) > 2 and recover:
            return "return {**base, **other}"
        return source + "\ndef speculative_tool(): return None\n"
    monkeypatch.setattr(loop, "generate_llm_response", infer)
    outcome = loop.try_focused_edit(flow)
    assert len(calls) == 3 and "speculative_tool" not in calls[-1]
    if recover:
        assert outcome and outcome.ok, flow.focused_tool_loop_diagnostics
    else:
        assert outcome is None and "focused_repeated_writer_request" in flow.focused_tool_loop_diagnostics
    assert (tmp_path / "tool.py").read_text() == source


@pytest.mark.parametrize("provider", ["ollama", "llamacpp", "openai"])
def test_repair_resumes_from_measured_source_after_regression(tmp_path, monkeypatch, provider):
    flow, _ = workflow(tmp_path, monkeypatch, provider)
    source = 'def bill(prices: dict, waived: set) -> int:\n    """Total."""\n    return 0\n'
    (tmp_path / "tool.py").write_text(source)
    flow.user_prompt = ("Fix bill. Sum the prices. Exclude waived items. Include credits. "
                        "Return zero for empty data. Don't change the client's inputs.")
    patches = []
    baseline = "    return sum(max(0, v) for k, v in prices.items() if k not in waived)"
    def infer(model, prompt, **options):
        fields = (options.get("response_format") or {}).get("properties", {})
        if "ordinary" in fields:
            return json.dumps({
                "input_roles":{"waived":"prices keys"},
                "ordinary":{"clause":"Exclude waived items.",
                            "example":{"prices":"{'audio':937, 'film':4}", "waived":"{'audio'}"},
                            "expected":"4"},
                "boundary":{"clause":"Include credits.",
                            "example":{"prices":"{'film':-33}", "waived":"set()"},
                            "expected":"-33"}})
        if "first" in fields:
            return json.dumps({"first":"4", "second":"-33"})
        if "rules" in fields:
            packet = json.loads(prompt)
            return json.dumps({"rules":{k:packet["requirements"][k] for k in packet["focus"]}})
        if "arguments" in fields:
            return json.dumps({"clause_id":fields["clause_id"]["enum"][0],
                               "arguments":{"prices":"{}", "waived":"set()"}, "expected":"0"})
        if "edits" in fields:
            patches.append(prompt)
            value = ("    return sum(prices.values())" if len(patches) == 1 else
                     "    return sum(v for k, v in prices.items() if k not in waived)")
            return json.dumps({"edits":[{"first":3,"last":3,"replacement":value}]})
        if fields:
            raise AssertionError(list(fields))
        return source.replace("    return 0", baseline)
    monkeypatch.setattr(loop, "generate_llm_response", infer)
    result = loop.try_focused_edit(flow)
    assert result and result.ok, ", ".join(flow.focused_tool_loop_diagnostics)
    assert "focused_revision_rolled_back" in flow.focused_tool_loop_diagnostics
    assert len(patches) == 2
    for prompt in patches:
        assert flow.user_prompt in prompt and baseline in prompt
        assert "937" not in prompt and "-33" not in prompt
    assert "return sum(v for k, v in prices.items() if k not in waived)" in result.candidate
    assert (tmp_path / "tool.py").read_text() == source


def test_missing_helper_hints_are_repaired_without_replacing_the_body(tmp_path, monkeypatch):
    flow, _ = workflow(tmp_path, monkeypatch, "ollama")
    source = 'def bill(prices: dict, waived: set) -> int:\n    """Total."""\n    return 0\n'
    (tmp_path / "tool.py").write_text(source)
    flow.user_prompt = ("Fix bill. Sum the prices. Exclude waived items. Include credits. "
                        "Return zero for empty data. Don't change the client's inputs. "
                        "Include complete type hints.")
    body = source.replace("    return 0", """    def chargeable(key):
        return key not in waived
    total = 0
    for name in prices:
        if chargeable(name):
            total += prices[name]
    return total""")
    calls = []
    def infer(model, prompt, **options):
        calls.append(prompt)
        fields = (options.get("response_format") or {}).get("properties", {})
        if "ordinary" in fields:
            return json.dumps({
                "input_roles":{"waived":"prices keys"},
                "ordinary":{"clause":"Exclude waived items.",
                            "example":{"prices":"{'audio':937, 'film':4}", "waived":"{'audio'}"},
                            "expected":"4"},
                "boundary":{"clause":"Include credits.",
                            "example":{"prices":"{'film':-33}", "waived":"set()"},
                            "expected":"-33"}})
        if len(calls) == 2:
            return body
        assert body.strip() in prompt and "937" not in prompt
        assert set(fields) == {"chargeable@3.key", "chargeable@3.return"}
        return json.dumps({"chargeable@3.key":"str", "chargeable@3.return":"bool"})
    monkeypatch.setattr(loop, "generate_llm_response", infer)
    result = loop.try_focused_edit(flow)
    assert result and result.ok, ", ".join(flow.focused_tool_loop_diagnostics)
    assert "focused_scoped_repair:AnnotationRevision" in flow.focused_tool_loop_diagnostics
    assert json.loads(result.candidate)["changes"][0]["new_content"].strip() == (
        body.replace("chargeable(key):", "chargeable(key: str) -> bool:").strip())


def test_binding_survives_syntax_failure(tmp_path, monkeypatch):
    flow, _ = workflow(tmp_path, monkeypatch, "ollama")
    source = 'def merge(base: dict, extra: dict) -> dict:\n    """Merge."""\n    return {}\n'
    (tmp_path / "tool.py").write_text(source)
    flow.user_prompt = ("Fix merge. Return a new dictionary. Retain base values unchanged. "
                        "Add missing keys from extra. Reject duplicate keys with ValueError. "
                        "Don't change the caller's inputs.")
    calls = []

    def infer(model, prompt, **options):
        calls.append(prompt)
        if len(calls) == 1:
            props = options["response_format"]["properties"]
            assert props["boundary"]["properties"]["expected"]["enum"] == ["ValueError"]
            return json.dumps({
                "output_constraints":{"len(result)":">= len(base)", "sum(result.values())":"unspecified"},
                "ordinary":{"clause":"Add missing keys from extra.",
                            "example":{"base":"{'a':937}", "extra":"{'b':3}"},
                            "expected":"{'a':937, 'b':3}"},
                "boundary":{"clause":"Reject duplicate keys with ValueError.",
                            "example":{"base":"{'x':1}", "extra":"{'x':4}"}, "expected":"ValueError"}})
        assert "937" not in prompt and flow.user_prompt in prompt
        assert "len(result) >= len(base)" in prompt
        if len(calls) == 2:
            return source.replace("return {}", "return (")
        assert "SyntaxError on line 3" in prompt and "def merge(" in prompt
        return source.replace("return {}", """result = dict(base)
    for key in extra:
        if key in result:
            raise ValueError()
        result[key] = extra[key]
    return result""")
    monkeypatch.setattr(loop, "generate_llm_response", infer)
    outcome = loop.try_focused_edit(flow)
    assert outcome and outcome.ok and len(calls) == 3, flow.focused_tool_loop_diagnostics
    assert (tmp_path / "tool.py").read_text() == source


def probes(packet):
    return json.dumps({"rules": dict.fromkeys(packet["requirements"], "="), "probes": [
        dict(clause="c4", example="offset(5941, -41)", expected="5900"),
        dict(clause="c5", example="offset(9301, -9301)", expected="0"),
    ]})


def writer(body):
    return json.dumps({"action": "propose_changes", "changes": [
        dict(action="replace_symbol", target_symbol="offset", path="tool.py", new_content=body)
    ]})


@pytest.mark.parametrize("provider", ["ollama", "llamacpp", "openai", "anthropic", "gemini"])
def test_identical_behavior_review_and_binding_repair(tmp_path, monkeypatch, provider):
    flow, route = workflow(tmp_path, monkeypatch, provider)
    calls = []

    def generate(model, prompt, **kwargs):
        packet = json.loads(prompt)
        calls.append((packet, kwargs))
        if "requirements" in packet:
            return probes(packet)
        if len(calls) == 2:
            return writer("def offset(x: int) -> int:\n    return x\n")
        return writer(SOURCE.replace("return 0", "return x + delta"))

    monkeypatch.setattr(loop, "generate_llm_response", generate)
    result = loop.try_focused_edit(flow)
    assert result and result.ok and result.status == "preview_ok", flow.focused_tool_loop_diagnostics
    assert "focused_incompatible_binding" in flow.focused_tool_loop_diagnostics
    assert "focused_probes_verified_locally" in flow.focused_tool_loop_diagnostics
    assert len(calls) == 3
    assert calls[0][0]["source_context"] == SOURCE
    assert " ".join(calls[0][0]["requirements"].values()) == REQUEST
    assert "delta" in calls[-1][0]["feedback"]
    for packet, kwargs in calls:
        assert kwargs["provider_route"] is route and kwargs["allow_cloud_fallback"] is False
        assert kwargs["timeout"] == flow.timeout
        assert "5941" not in str(packet) and "9301" not in str(packet)
        options = kwargs["options"]
        assert options["temperature"] == 0
        if provider == "llamacpp":
            assert options["_fit_edit_reply"] and options["_configured_context_limit"] == 16384
            assert "num_ctx" not in options
        else:
            assert not any(k.startswith("_") for k in options)
            assert options.get("num_ctx") == (16384 if provider == "ollama" else None)
    assert (tmp_path / "tool.py").read_text(encoding="utf8") == SOURCE


@pytest.mark.parametrize("provider", ["ollama", "llamacpp", "openai"])
def test_echoed_clauses_use_direct_declaration_without_disclosing_examples(tmp_path, monkeypatch, provider):
    flow, route = workflow(tmp_path, monkeypatch, provider)
    packets = []

    def generate(model, prompt, **kwargs):
        packets.append(prompt)
        if len(packets) == 1:
            packet = json.loads(prompt)
            plan = json.loads(probes(packet))
            plan["rules"] = packet["requirements"]
            return json.dumps(plan)
        assert "5941" not in prompt and "9301" not in prompt
        assert REQUEST in prompt and SOURCE in prompt and kwargs["response_format"] is None
        return SOURCE.replace("return 0", "return x + delta")

    monkeypatch.setattr(loop, "generate_llm_response", generate)
    result = loop.try_focused_edit(flow)
    assert result and result.ok and len(packets) == 2
    assert "focused_intent_only_plan" in flow.focused_tool_loop_diagnostics
    assert "focused_probes_verified_locally" in flow.focused_tool_loop_diagnostics
    assert (tmp_path / "tool.py").read_text() == SOURCE


@pytest.mark.parametrize("provider", ["ollama", "llamacpp", "openai"])
def test_multi_input_plan_binds_arguments_by_name_and_keeps_probe_values_private(tmp_path, monkeypatch, provider):
    flow, route = workflow(tmp_path, monkeypatch, provider)
    source = "def count_high(readings: list, minimum: int) -> int:\n    return 0\n"
    flow.user_prompt = ("Fix count_high. Consider all readings. Count those above minimum. "
                        "Ignore equal readings. Preserve inputs. Return an integer.")
    (tmp_path / "tool.py").write_text(source)
    calls = []

    def infer(model, prompt, **kwargs):
        calls.append(prompt)
        if len(calls) == 1:
            ids = json.loads(prompt)["requirements"]
            return json.dumps({
                "algorithm": {"initial_state":"count=0", "traversal":"each reading",
                              "guards":"above threshold", "state_changes":"increment", "result":"count"},
                "rules": dict.fromkeys(ids, "="),
                "probes": [
                    {"clause":"c3", "example":{"minimum":"834", "readings":"[835, 900]"}, "expected":"2"},
                    {"clause":"c4", "example":{"minimum":"127", "readings":"[127]"}, "expected":"0"}]})
        assert "834" not in prompt and "127" not in prompt
        assert "above threshold" in prompt and flow.user_prompt in prompt
        return source.replace("return 0", "return sum(1 for n in readings if n > minimum)")

    monkeypatch.setattr(loop, "generate_llm_response", infer)
    result = loop.try_focused_edit(flow)
    assert result and result.ok and len(calls) == 2
    assert "focused_probes_verified_locally" in flow.focused_tool_loop_diagnostics


@pytest.mark.parametrize("provider", ["ollama", "openai"])
@pytest.mark.parametrize("broken", ["{", '{"action":"propose_changes","changes":[]}'])
def test_incomplete_reply_cannot_bypass_recovery_or_local_checks(tmp_path, monkeypatch, broken, provider):
    flow, route = workflow(tmp_path, monkeypatch, provider)
    requests = []
    sizes = []
    monkeypatch.setattr(loop, "peek_last_inference_metrics",
                        lambda: dict(model=route.model, completion_reason="length", input_tokens=514))

    def generate(model, prompt, **kwargs):
        packet = json.loads(prompt)
        requests.append(packet)
        if "requirements" in packet:
            return probes(packet)
        sizes.append(kwargs["options"]["num_predict"])
        if len(requests) == 2:
            if provider == "ollama":
                return LocalDecoder(provider, model, kwargs["response_format"]).validate(
                    broken, reason="length" if broken == "{" else "stop")
            return broken
        return writer(SOURCE.replace("return 0", "return x + delta"))

    monkeypatch.setattr(loop, "generate_llm_response", generate)
    result = loop.try_focused_edit(flow)
    assert result and result.ok, flow.focused_tool_loop_diagnostics
    assert len(requests) == 3 and "incomplete_or_invalid_response" in requests[-1]["feedback"]
    assert sizes == [2048, 4096 if provider == "ollama" and broken == "{" else 2048]
    assert requests[-1]["context"] == requests[-2]["context"]
    assert "focused_probes_verified_locally" in flow.focused_tool_loop_diagnostics


@pytest.mark.parametrize("provider", ["ollama", "openai"])
def test_repeated_wrong_behavior_stays_blocked_after_replanning(tmp_path, monkeypatch, provider):
    flow, _ = workflow(tmp_path, monkeypatch, provider)
    requests = []

    def generate(model, prompt, **kwargs):
        packet = json.loads(prompt)
        requests.append(packet)
        if "focus" in packet:
            return json.dumps({"rules": {k: packet["requirements"][k] for k in packet["focus"]}})
        if "requirements" in packet:
            return probes(packet)
        if "inputs" in packet:
            return json.dumps({"first": "5900", "second": "0"})
        return writer(SOURCE.replace("return 0", "return x - delta"))

    monkeypatch.setattr(loop, "generate_llm_response", generate)
    assert loop.try_focused_edit(flow) is None
    assert "focused_probes_disputed_locally" in flow.focused_tool_loop_diagnostics
    assert "focused_review_disputed" in flow.focused_tool_loop_diagnostics
    assert "stalled_repeated_candidate" in flow.focused_tool_loop_diagnostics
    assert (tmp_path / "tool.py").read_text(encoding="utf8") == SOURCE


@pytest.mark.parametrize("signature", ["x", "delta, x", "x, delta, /", "x, delta, *, extra"])
def test_lost_inputs_require_the_exact_approved_owner_and_file(tmp_path, signature):
    candidate = f"def offset({signature}): return 1"
    chunk = dict(path="elsewhere.py", owner="offset", declaration_contract={
        "callable_signatures": [f"def offset({signature})"]})
    plan = dict(chunks=[chunk])
    owner = tmp_path / "tool.py"
    assert binding_gap(SOURCE, candidate, approved_interfaces(plan, tmp_path, owner))
    chunk.update(path="tool.py")
    assert not binding_gap(SOURCE, candidate, approved_interfaces(plan, tmp_path, owner))
    assert not binding_gap(SOURCE, "def offset(x, delta, *, mode=None): return 1", {})


def test_no_route_never_dispatches_or_presents_unreviewed_preview(tmp_path, monkeypatch):
    flow, route = workflow(tmp_path, monkeypatch, "ollama")
    route.model = ""
    monkeypatch.setattr(loop, "generate_llm_response", lambda *a, **kw: pytest.fail("unrouted request"))
    assert loop.try_focused_edit(flow) is None
    assert "focused_route_unavailable" in flow.focused_tool_loop_diagnostics


@pytest.mark.parametrize("provider", ["ollama", "openai"])
def test_actual_trace_overrides_incorrect_review_and_rechecks_the_revision(tmp_path, monkeypatch, provider):
    flow, _ = workflow(tmp_path, monkeypatch, provider)
    flow.user_prompt = "Revise offset to add the signed delta to x."
    writes, reviews = [], []

    def generate(model, prompt, **kwargs):
        packet = json.loads(prompt)
        if "proposed_file" in packet:
            reviews.append(packet["proposed_file"])
            return json.dumps(dict(clause_id="c1", example="offset(23, -7)", line=2,
                                   expected="16", observed="16", status="no_counterexample"))
        writes.append(packet)
        expression = "x - delta" if len(writes) == 1 else "x + delta"
        return writer(SOURCE.replace("return 0", "return " + expression))

    monkeypatch.setattr(loop, "generate_llm_response", generate)
    result = loop.try_focused_edit(flow)
    assert result and result.ok, flow.focused_tool_loop_diagnostics
    assert "focused_source_prediction_contradicted" in flow.focused_tool_loop_diagnostics
    assert len(writes) == len(reviews) == 2
    assert "x - delta" in reviews[0] and "x + delta" in reviews[1]
    assert "30" in writes[1]["feedback"]
    assert (tmp_path / "tool.py").read_text(encoding="utf8") == SOURCE


def test_split_routing_honors_only_active_window_and_preserves_every_requirement(tmp_path, monkeypatch):
    flow, _ = workflow(tmp_path, monkeypatch, "ollama")
    flow.settings.update(ollama_max_num_ctx=4096, llamacpp_max_num_ctx=65536)
    packets = []

    def generate(model, prompt, **kwargs):
        packet = json.loads(prompt)
        packets.append(packet)
        if "focus" in packet:
            probe = probes_for_split[len(packets) - 1]
            return json.dumps({"rules": dict.fromkeys(packet["focus"], "respect the signed delta"),
                               "probe": dict(id=packet["focus"][-1], **probe)})
        return writer(SOURCE.replace("return 0", "return x + delta"))

    probes_for_split = [dict(example="offset(9345, -345)", expected="9000"),
                        dict(example="offset(7022, 2)", expected="7024")]
    monkeypatch.setattr(loop, "generate_llm_response", generate)
    result = loop.try_focused_edit(flow)
    assert result and result.ok, flow.focused_tool_loop_diagnostics
    assert len(packets) == 3
    assert all(p["request"] == REQUEST and SOURCE in p["source_context"][0] for p in packets[:2])
    assert packets[0]["focus"] + packets[1]["focus"] == list(packets[2]["focus_by_id"])
    assert packets[2]["task"] == REQUEST and "9345" not in str(packets[2])
