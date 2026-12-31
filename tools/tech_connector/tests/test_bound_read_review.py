"""A callable observation may verify a plan but cannot implement a mutation."""
from copy import deepcopy

import pytest

from tech_connector.services.prompt import prompt_plan_verification_service as review


def _plan():
    return {"function_calls": [{"action_type": "mcp_read_tool", "bound_mcp_read": True,
        "arguments": {"server": "studio", "tool": "sample", "arguments": {"id": 8}},
        "expected_outcomes": [{"path": "structured_content.count", "equals": 3}]}],
        "mcp_review_tools": [{"server": "studio", "tool": "sample", "read_only": True,
            "description": "Read the material count", "input_schema": {"type": "object",
            "required": ["id"], "properties": {"id": {"type": "integer"}}},
            "output_schema": {"type": "object", "properties": {"count": {"type": "integer"}}}}]}


def test_discovered_read_can_support_verification_and_never_authorizes_a_write():
    plan = _plan()
    assert not review.plan_review_structure_blocker(plan)
    rows = review._compact_candidate(plan)["function_calls"]
    assert rows[0]["invocation_effect"] == "Read the material count"
    assert rows[0]["output_schema"] == plan["mcp_review_tools"][0]["output_schema"]
    assert not review._citation_conflict("Inspect the material count", rows)
    assert review._citation_conflict("Create a new material", rows, mutation=True)


@pytest.mark.parametrize("invalid", ["wrong_tool", "wrong_server", "input", "access", "duplicate", "absent"])
def test_same_unbound_read_fails_review_and_preflight(invalid):
    plan = _plan()
    tools = plan["mcp_review_tools"]
    if invalid == "wrong_tool":
        tools[0]["tool"] = "help"
    elif invalid == "wrong_server":
        tools[0]["server"] = "other"
    elif invalid == "input":
        plan["function_calls"][0]["arguments"]["arguments"]["id"] = "wrong"
    elif invalid == "access":
        tools[0]["read_only"] = False
    elif invalid == "duplicate":
        tools.append(deepcopy(tools[0]))
    else:
        tools.clear()
    assert review.plan_review_structure_blocker(plan)
    rows = review._compact_candidate(plan)["function_calls"]
    assert rows[0].get("preview_binding_error") and not rows[0].get("bound_mcp_read")
    assert review._citation_conflict("Inspect the material count", rows)


@pytest.mark.parametrize("path,impossible", [
    ("layers.0.name", False), ("layers.0.weight", True), ("layers.0.name.length", True),
    ("layers.2.name", True), ("layers.name", True), ("missing", True), ("root.id", False),
])
def test_check_the_return_path_before_requesting_semantic_review(path, impossible):
    plan = _plan()
    plan["mcp_review_tools"][0]["output_schema"] = {
        "type": "object", "additionalProperties": False,
        "properties": {"root.id": {"type": "number"}, "layers": {
            "type": "array", "maxItems": 2,
            "items": {"type": "object", "additionalProperties": False,
                      "properties": {"name": {"type": "string"}}}}}}
    call = plan["function_calls"][0]
    call["expected_outcomes"] = [{"path": "structured_content." + path, "exists": True}]
    blocker = review.plan_review_structure_blocker(plan)
    assert bool(blocker) == impossible
    row = review._compact_candidate(plan)["function_calls"][0]
    assert bool(row.get("preview_binding_error")) == impossible
    if impossible:
        assert path in blocker and "output schema" in blocker
        requests = []
        result = review.verify_prompt_plan_alignment("Inspect the requested layer data.", plan,
            model_query=lambda *args: requests.append(args))
        assert result["model_role"] == "deterministic_action_contract"
        assert not result["matches_request"] and not requests
        call["expected_outcomes"][0]["exists"] = False
        assert not review.plan_review_structure_blocker(plan)


@pytest.mark.parametrize("schema", [None, {}, {"type": "object"}, {"$ref": "#/somewhere"},
    {"type": "object", "additionalProperties": False, "patternProperties": {"^x": {}}},
    {"type": "object", "properties": {"x": {"type": "integer"}}}])
def test_undecidable_output_still_needs_live_verification(schema):
    assert not review._excludes_result_path(schema, "x.value")
