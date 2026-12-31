"""A model authors test inputs and predictions, never the local observations."""
import json
from types import SimpleNamespace

import pytest

from tech_connector.services import project_edit_tool_loop_service as loop


def challenge(monkeypatch, source, replies):
    workflow = SimpleNamespace(user_prompt="Double positive values. Preserve negatives.",
                               selected_model="local", timeout=15, status_callback=None,
                               focused_tool_loop_model_calls=1, focused_tool_loop_diagnostics=[])
    history = [{"clause":"Double positive values.", "example":"adjust(5)", "expected":"10"}]
    def generate(model, prompt, **options):
        data = json.loads(prompt)
        assert not options["allow_cloud_fallback"]
        assert data["request"] == workflow.user_prompt
        assert data["untested"] == {"c2":"Preserve negatives."}
        assert data["already_tried"] == ["adjust(5)"]
        assert not set(data).intersection({"proposed_file", "source", "expected", "observed"})
        assert "10" not in prompt and "return" not in prompt
        assert set(options["response_format"]["required"]) == {"arguments","expected","clause_id"}
        return json.dumps(replies.pop(0))
    monkeypatch.setattr(loop, "generate_llm_response", generate)
    finding = loop._challenge_focused_change(workflow, "local", [], source, target="adjust",
        reviewed=history, independent=True)
    assert not replies
    assert "focused_independent_probe_traced" in workflow.focused_tool_loop_diagnostics
    assert history[-1] == {"clause":"Preserve negatives.", "example":"adjust(-3)"}
    return finding


_GOOD = "def adjust(x: int):\n    return 2*x if x>0 else x"
_NEW = {"clause_id":"c2", "arguments":{"x":-3}, "expected":"-3"}
_DUPLICATE = {"clause_id":"c2", "arguments":{"x":5}, "expected":"10"}


def test_uses_actual_return_after_replacing_a_duplicate(monkeypatch):
    assert not challenge(monkeypatch, _GOOD, [_DUPLICATE, _NEW])


def test_new_example_can_still_block_wrong_implementation(monkeypatch):
    result = challenge(monkeypatch, "def adjust(x: int):\n    return 2*x", [_NEW])
    assert "-6" in result and "Preserve negatives" in result


@pytest.mark.parametrize("replies", [
    [_DUPLICATE, _DUPLICATE],
    [dict(_NEW, clause_id="c1")],
    [dict(_NEW, observed="-3")],
    [dict(_NEW, line=2)],
    [dict(_NEW, arguments={"x":"unsafe()"})] * 2,
])
def test_unbound_or_duplicate_probe_cannot_pass(monkeypatch, replies):
    with pytest.raises(ValueError):
        challenge(monkeypatch, _GOOD, list(replies))
