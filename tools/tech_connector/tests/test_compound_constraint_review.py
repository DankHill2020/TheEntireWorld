"""Preservation and exception scopes must survive decomposition, without sharing answers."""
import json
from types import SimpleNamespace

import pytest

from tech_connector.services import project_edit_tool_loop_service as edits
from tech_connector.services.prompt.prompt_plan_verification_service import _request_review_clauses


def test_two_distinct_constraints_have_separate_review_ids_but_one_source():
    request = "Normalize the scene, keep original curves intact and never replace the active view."
    units, targets = edits._review_targets(request)
    assert units == [request]
    assert list(targets.values()) == [
        "Normalize the scene", "keep original curves intact", "never replace the active view."]
    review = _request_review_clauses(request)
    assert len(review) == 3 and " ".join(review.values()) == request
    assert edits._preservation_targets(targets) == {"c1_2": "keep original curves intact"}


@pytest.mark.parametrize("request_text", [
    "If rate is zero, keep the offset and skip the import.",
    "Never replace the parent or its clips.",
    "Preserve grouped curves and textures.",
    "Keep 'main and never replace' intact.",
])
def test_coordinated_objects_and_guarded_instructions_are_one_host_obligation(request_text):
    assert list(_request_review_clauses(request_text).values()) == [request_text]


def test_exception_alternatives_keep_their_original_scope():
    request = "Raise LookupError for unknown entries or broken references."
    units, targets = edits._review_targets(request)
    assert units == [request]
    assert targets == {"c1_1": "Raise LookupError for unknown entries", "c1_2": "broken references."}


def test_late_preservation_condition_gets_a_discriminating_probe(monkeypatch):
    task = " ".join(f"Update item {i}." for i in range(12)) + " Keep frozen inputs unchanged."
    flow = SimpleNamespace(user_prompt=task, selected_model="local", timeout=90, settings={},
                           status_callback=None)
    _, targets = edits._review_targets(task)
    cited = []

    def answer(model, payload, **kwargs):
        packet = json.loads(payload)
        assert packet["request"] == task and packet["requirements"] == targets
        assert "11998" not in payload
        result = {"rules": {k: targets[k] for k in packet["focus"]}}
        schema = kwargs["response_format"]["properties"]
        if "probe" in schema:
            ids = schema["probe"]["properties"]["id"]["enum"]
            cited.append(ids)
            i = len(cited)
            result["probe"] = {"id": ids[0], "example": f"convert(11998, {i})", "expected": str(i)}
        return json.dumps(result)

    monkeypatch.setattr(edits, "generate_llm_response", answer)
    rules, probes = edits._focused_behavior_parts(flow, "local", [], targets, [])
    assert rules == targets
    assert len(cited) == 2 and cited[1] == ["c13"]
    assert probes[-1]["clause"] == "Keep frozen inputs unchanged."
