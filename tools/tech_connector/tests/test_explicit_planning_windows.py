"""Offline checks for paging exact IDs. No model, host or project edits."""
from copy import deepcopy
import json

from jsonschema import ValidationError
import pytest

from tech_connector.services.dcc_compact_planning_service import build_compact_plan_codec, mcp_canonical_schema
from tech_connector.services.prompt import planning_window_service as windows


def _fixture(count=64, sep=", "):
    names = [f"channel.edit_{i}" for i in range(count)]
    context = {"selected_server": "studio", "tools": [
        {"name": name, "description": "documentation " * 69, "read_only": False,
         "input_schema": {"type": "object", "properties": {"link": {"type": "object"}}},
         "output_schema": {"type": "object", "properties": {"handle": {"type": "string"}}}}
        for name in reversed(names)]}
    prompt = "Use studio MCP to call " + sep.join(names) + "."
    packet = {"raw_prompt": prompt, "mcp_context": context,
              "semantic_hypothesis": {"host": "blender", "mutation_requested": True}}
    codec = build_compact_plan_codec(packet, mcp_canonical_schema(context, request=prompt))
    wire = deepcopy(codec.packet)
    wire["context_candidates"] = [{"kind": "explicit_request_constraints", "value": {"preserve": ["prior"]}}]
    return codec, wire, names


def _propose(codec, wire, generate, trace):
    return windows.propose_windows(codec, wire, maximum=16384, predict=2048,
                                   trace=trace, generate=generate)


@pytest.mark.parametrize("sep", [", ", "; call ", ". Then call "])
def test_pages_preserve_original_scope_bindings_order_and_prior_result_contracts(sep):
    codec, wire, names = _fixture(sep=sep)
    assert windows.can_window(codec, wire, oversized=True)
    original = deepcopy((wire, codec.schema))
    seen, trace = [], []

    def generate(system, encoded, schema, tokens):
        page = json.loads(encoded)
        assert page["raw_prompt"] == wire["raw_prompt"]
        assert page["context_candidates"] == wire["context_candidates"]
        assert page["mcp_context"]["selected_server"] == "studio"
        assert (len(system) + len(encoded)) // 3 + tokens + 256 <= 16384
        current = {t["operation"]: t["id"] for t in page["tools"]}
        assert set(current).isdisjoint(page["deferred_tools"])
        assert set(current).union(page["deferred_tools"]) == set(names)
        field = windows._calls_schema(schema)
        assert {c["properties"]["op"]["const"] for c in field["items"]["oneOf"]} == set(current.values())
        assert field["maxItems"] == 64 - len(seen)
        assert [p["operation"] for p in page["earlier_proposals"]] == seen
        for i, previous in enumerate(page["earlier_proposals"], 1):
            assert previous["call_id"] == f"planned_{i}"
            assert previous["server"] == "studio" and previous["structured_content_schema"]["type"] == "object"
        calls = []
        for name in page["focus"]["task"].split(", "):
            link = {"from_action": f"planned_{len(seen)}", "result_path": "handle"}
            calls.append({"op": current[name], "args": {"link": link} if seen else {}})
            seen.append(name)
        return {"calls": calls}

    reply = _propose(codec, wire, generate, trace)
    assert seen == names and len(reply["calls"]) == 64
    assert [b["arguments"]["tool"] for b in codec.expand(reply)["function_calls"]] == names
    assert trace[0]["status"] == "catalog_windows" and trace[0]["windows"] >= 2
    assert (wire, codec.schema) == original


@pytest.mark.parametrize("template", [
    "Call '{items}'", "Call {items} if possible", "Never execute {items}", "Use {items} as arguments",
    "Run with {items}", "When ready call {items}", "Use another MCP to call {items}",
    "Call {items}, channel.unknown", "Call {items}, channel.edit_0", "Call {items}; do not save",
    "Run test({items})", "Use these names: {items}",
])
def test_nonlists_conditional_or_ambiguous_names_do_not_open_new_windows(template):
    codec, wire, names = _fixture(26)
    wire["raw_prompt"] = template.format(items=", ".join(names))
    assert not windows._named_sequence(codec, wire)


def test_fitting_lists_and_untrusted_scopes_do_not_trigger_paging():
    codec, wire, _ = _fixture(5)
    assert not windows.can_window(codec, wire, oversized=False, output_tokens=2048)
    wire["mcp_context"]["selected_server"] = "replacement"
    assert not windows.can_window(codec, wire, oversized=True)
    codec, wire, _ = _fixture(65)
    assert windows.can_window(codec, wire, oversized=True)
    codec.total_call_limit = 64  # Explicit host ceiling still wins.
    assert not windows.can_window(codec, wire, oversized=True)
    codec, wire, _ = _fixture()
    wire["previous_plan"] = {"function_calls": [{}]}
    assert not windows.can_window(codec, wire, oversized=True)


def test_deferred_or_impossible_calls_cannot_reach_the_next_window():
    codec, wire, _ = _fixture()
    trace = []
    def deferred(system, encoded, schema, tokens):
        omitted = json.loads(encoded)["deferred_tools"]
        tool = next(t for t in wire["tools"] if t["operation"] in omitted)
        return {"calls": [{"op": tool["id"], "args": {}}]}
    with pytest.raises(ValidationError):
        _propose(codec, wire, deferred, trace)
    assert trace[-1]["status"] == "rejected"
    def future(system, encoded, schema, tokens):
        return {"calls": [{"op": json.loads(encoded)["tools"][0]["id"], "args": {
            "link": {"from_action": "planned_2", "result_path": "handle"}}}]}
    with pytest.raises(ValueError, match="earlier proposal"):
        _propose(codec, wire, future, [])


def test_later_blocker_discards_partial_work_without_forcing_operations():
    codec, wire, _ = _fixture()
    def generate(system, encoded, schema, tokens):
        page = json.loads(encoded)
        if page["earlier_proposals"]:
            return {"calls": [], "blocker": "no binding"}
        return {"calls": [{"op": page["tools"][0]["id"], "args": {}}]}
    assert _propose(codec, wire, generate, []) == {"calls": [], "blocker": "no binding"}


def test_oversized_registered_catalog_keeps_nonlist_toolkit_and_context():
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    from tech_connector.services.universal_dcc_api_service import (
        resolve_universal_api_request, typed_operation_descriptors,
    )
    names = [row["key"] for row in typed_operation_descriptors("tech_connector")
             if row["execution_mode"] == "host_native"][:64]
    prompt = "In Garden, use this exact operation list: " + ", ".join(names) + "."
    result = resolve_universal_api_request("tech_connector", prompt, limit_per_stage=4, progressive=True)
    candidates = planner._compact_dcc_candidates([dict(kind="dcc_api_resolution", value=result)], prompt)
    packet = dict(raw_prompt=prompt, context_candidates=candidates,
                  semantic_hypothesis={"host": "tech_connector", "mutation_requested": True})
    codec = build_compact_plan_codec(packet, planner._dcc_planning_response_schema(packet))
    wire = codec.packet
    assert windows.can_window(codec, wire, oversized=True)
    def stop(system, encoded, schema, tokens):
        current = json.loads(encoded)
        assert current["raw_prompt"] == prompt and current["deferred_tools"]
        assert set(current["deferred_tools"]) <= set(names)
        assert len(current["tools"]) == len(windows._calls_schema(schema)["items"]["oneOf"])
        return {"blocker": "missing arguments"}
    assert _propose(codec, wire, stop, []) == {"blocker": "missing arguments"}
