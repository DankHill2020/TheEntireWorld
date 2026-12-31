"""Shared comprehension boundaries. No live service or generated solution required."""
from types import SimpleNamespace

import pytest

from tech_connector.services.prompt import prompt_intent_service as intent
from tech_connector.services.prompt import request_language_contract_service as language
from tech_connector.services.prompt.request_evidence import (
    check_input_effects, normalize_editor_context, request_evidence,
)
from tech_connector.services.project_edit.source.single_declaration import direct_owner


@pytest.mark.parametrize("host", [
    "Unreal", "Garden", "Blender", "Maya", "Houdini", "MotionBuilder", "Unity",
    "Photoshop", "3ds Max", "Godot", "GIMP", "Substance Painter",
])
@pytest.mark.parametrize("ending", [
    "Return the labels in export order.", "Return only spawn and launch settings.",
    "Output the names in the sequence in which they launch.",
])
def test_result_is_not_permission(host, ending):
    text = f"In {host}, inspect the selection. {ending}"
    parsed = intent.understand_prompt_request_deterministic(text)
    assert not parsed.target_symbol
    assert not any(task.action == "execute" for task in parsed.tasks)
    contract = language.compile_request_language_contract(text)
    assert not contract.live_execution_requested and not contract.mutation_requested


def test_keep_real_command_and_ignore_result_nouns():
    parsed = intent.understand_prompt_request_deterministic(
        "Fix pack in the current module. Return the keys in launch order. Then run check_archive.")
    assert parsed.target_symbol == "check_archive"
    assert sum(task.action == "execute" for task in parsed.tasks) == 1


def test_source_grounding_and_retry(monkeypatch):
    text = "Fix rank in the current module. Preserve inputs. Return the rows in launch sequence."
    source = "def rank(rows): pass\ndef sequence(): pass"
    calls = []
    def interpret(prompt, evidence):
        calls.append(prompt)
        if len(calls) == 1:
            raise TimeoutError
        return {"action": "modify", "confidence": .95, "target_references": ["unverified"]}
    monkeypatch.setattr(language, "resolve_request_language_semantics", interpret)
    monkeypatch.setattr(intent, "_CACHE", {})
    monkeypatch.setattr(intent, "_model_understanding", lambda *args, **kwargs: None)
    route = SimpleNamespace(provider="local", model="one")
    monkeypatch.setattr("tech_connector.services.llm_router_service.current_llm_provider_route", lambda: route)
    context = {"active_editor": {"path": "tool.py", "buffer_text": source}}
    first = intent.understand_prompt_request(text, context=context)
    assert any("uncached" in reason for reason in first.reasons)
    assert not intent._CACHE
    second = intent.understand_prompt_request(text, context=context)
    assert second.target_symbol == direct_owner(source, text).name == "rank"
    assert second.target_file == "tool.py" and second.source == "semantic"
    tasks = {task.task_id: task for task in second.tasks}
    assert tasks["apply_code_change"].objective == text
    for key in ("apply_code_change", "validate_code_change"):
        assert tasks[key].metadata["preserve_inputs"]
        assert tasks[key].metadata["requirement_ids"] == ["c1", "c2", "c3"]
    assert "Return the rows in launch sequence." in second.expected_outputs
    intent.understand_prompt_request(text, context=context)
    assert len(calls) == 2
    route.model = "two"
    intent.understand_prompt_request(text, context=context)
    assert len(calls) == 3
    context["active_editor"]["buffer_text"] = "def unrelated(): pass"
    assert not intent.understand_prompt_request(text, context=context).target_symbol
    assert len(calls) == 4


def test_context_shapes():
    assert normalize_editor_context({"active_path": "a.py"}) == normalize_editor_context(
        {"active_editor": {"path": "a.py"}})
    assert not request_evidence("Return only these numbers.").active_editor


@pytest.mark.parametrize("effect", ["Update rows with new values", "rows.clear()", "rows[0].value = 2"])
def test_conflicting_plan_cannot_authorize_writes(effect):
    with pytest.raises(ValueError, match="protected argument"):
        check_input_effects("Leave all inputs untouched.", ["rows"], [effect])
    check_input_effects("Update the inputs in place.", ["rows"], [effect])
    check_input_effects("Preserve inputs.", ["rows"], ["snapshot = rows.copy()", "snapshot.sort()"])


def test_read_only_request_cannot_be_changed_by_registered_mutating_call():
    from tech_connector.services.prompt.prompt_plan_verification_service import (
        plan_review_structure_blocker, planning_block_reason,
    )
    plan = {"primary_route": "dcc_execute", "function_calls": [
        {"action_type": "execute_dcc", "arguments": {
            "host": "unreal", "operation": "material.create_parameterized_pbr",
            "params": {"asset_path": "/Game/X", "roughness": 0.6},
        }}
    ]}
    assert not plan_review_structure_blocker(plan)
    plan["request_understanding"] = {"read_only_requested": True}
    for gate in (plan_review_structure_blocker, planning_block_reason):
        assert "read-only" in gate(plan)


def test_classification_survives_copy_and_cannot_drop_conditions(monkeypatch):
    import json
    text = ("Fix pack in this module. Unless the tag is missing, preserve it. "
            "Return only the labels in import order.")
    def response(**kwargs):
        assert text in kwargs["prompt"]
        return json.dumps({"action": "modify", "read_only_requested": False,
                           "roles": {"c1": "requested_action", "c2": "ordering", "c3": "state_change"}})
    monkeypatch.setattr("tech_connector.services.llm_router_service.generate_llm_response", response)
    monkeypatch.setattr("tech_connector.services.ollama_service.semantic_intent_model", lambda: "unit")
    monkeypatch.setattr("tech_connector.services.llm_router_service.current_llm_provider_route",
                        lambda: SimpleNamespace(model="unit", provider="ollama"))
    monkeypatch.setattr(intent, "_CACHE", {})
    result = intent.understand_prompt_request(text, context={"active_path": "pack.py"})
    assert result.requirement_roles == {"c1": "requested_action", "c2": "exception", "c3": "result"}
    result.requirement_roles.clear()
    assert len(intent.understand_prompt_request(text, context={"active_path": "pack.py"}).requirement_roles) == 3
