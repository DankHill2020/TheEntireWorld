"""Offline branch tests exercise the controller and the actual execution loop."""
from __future__ import annotations

from copy import deepcopy

import pytest

from tech_connector.services.action_execution_engine import (
    ActionExecutionEngine, ActionHandler, ActionHandlerRegistry, ExecutionContext,
)
from tech_connector.services.execution_conditions import has_conditions, review_conditions
from tech_connector.services.task_graph import TaskGraph


@pytest.fixture
def conditional(monkeypatch):
    calls, answers = [], []
    query = {"server": "fixtures", "tool": "inspect", "arguments": {"name": "target"}}
    graph = {"goal": "Edit only when eligible", "actions": [
        {"id": "probe", "type": "mcp_read_tool", "args": query},
        {"id": "edit", "type": "edit_asset", "args": {"name": "target"}, "depends_on": ["probe"],
         "conditional_on": "probe", "condition_kind": "if"},
    ]}

    def read(action, context):
        calls.append(action["id"])
        answer = answers.pop(0)
        return {**deepcopy(query), "ok": True, "status": "completed", "read_only": True,
                **(answer if isinstance(answer, dict) else {"structured_content": {"eligible": answer}})}

    def write(action, context):
        calls.append(action["id"])
        return {"ok": True, "status": "completed"}

    registry = ActionHandlerRegistry()
    registry.register(ActionHandler("mcp_read_tool", "fixture", execute_fn=read))
    registry.register(ActionHandler("edit_asset", "fixture", mutability="dcc_mutation", execute_fn=write))
    engine = ActionExecutionEngine(registry)
    monkeypatch.setattr(engine, "_pipeline_preflight", lambda *a, **kw: {"ready": True})
    return graph, engine, calls, answers


def context_for(graph, *, project_root="", path="structured_content.eligible"):
    review = review_conditions(graph, {"edit": path}, project_root=project_root)
    return ExecutionContext(approved=True, project_root=project_root, services={"condition_review": review})


@pytest.mark.parametrize("kind,observed", [
    ("if", True), ("unless", False), ("when", True), ("otherwise", False),
])
def test_reviewed_branch_requires_current_observation(conditional, kind, observed):
    graph, engine, calls, answers = conditional
    graph["actions"][1]["condition_kind"] = kind
    answers.extend([observed, observed])
    context = context_for(graph)
    saved = deepcopy(graph)
    report = engine.execute_plan(graph, context)
    assert calls == ["probe", "probe", "edit"], report
    assert report["status"] == "completed"
    assert graph == saved and "_branch_check" not in context.services
    # A later request must read the condition again even with identical plan and approval.
    answers.append(not observed)
    report = engine.execute_plan(graph, context)
    assert report["status"] != "completed"
    assert calls == ["probe", "probe", "edit", "probe"]


@pytest.mark.parametrize("changed", [
    False, None, 1, "true", {}, {"preview_only": True}, {"read_only": False},
    {"arguments": {"name": "other"}, "structured_content": {"eligible": True}},
    {"server": "other", "structured_content": {"eligible": True}},
    {"structured_content": {"ok": True}}, {"requires_reconciliation": True},
])
def test_invalid_or_changed_second_observation_stops_before_edit(conditional, changed):
    graph, engine, calls, answers = conditional
    answers.extend([True, changed])
    report = engine.execute_plan(graph, context_for(graph))
    assert calls == ["probe", "probe"]
    assert report["status"] != "completed"
    assert report["results"]["edit"]["retryable"] is False


@pytest.mark.parametrize("change", ["root", "source", "target", "polarity", "goal", "view", "missing"])
def test_approval_scope_cannot_migrate(conditional, tmp_path, change):
    graph, engine, calls, _ = conditional
    context = context_for(graph)
    if change == "root":
        context.project_root = str(tmp_path)
    if change == "source":
        graph["actions"][0]["args"]["arguments"]["name"] = "other"
    if change == "target":
        graph["actions"][1]["args"]["name"] = "other"
    if change == "polarity":
        graph["actions"][1]["condition_kind"] = "unless"
    if change == "goal":
        graph["goal"] = "other"
    if change == "view":
        graph["task_graph"] = {"goals": [{}], "ordered_goals": [{"conditional_on": "hidden"}]}
    if change == "missing":
        graph["actions"][1].pop("conditional_on")
        graph["actions"][1].pop("condition_kind")
    assert engine.execute_plan(graph, context)["status"] == "rejected"
    assert not calls


@pytest.mark.parametrize("field", ["ok", "verified", "status", "private", "token", "execution.success"])
def test_control_or_private_field_cannot_authorize(conditional, field):
    with pytest.raises(ValueError):
        context_for(conditional[0], path="structured_content." + field)


def test_condition_review_is_neither_approval_nor_a_previous_receipt(conditional):
    graph, engine, calls, _ = conditional
    context = context_for(graph)
    context.approved = False
    assert engine.execute_plan(graph, context)["status"] == "approval_required"
    context.approved = True
    result = engine.execute_action(graph["actions"][1], context, previous_results={"probe": {"ok": True}})
    assert not result["ok"] and not calls


def test_nested_conditions_must_not_be_projected_away(conditional):
    graph, engine, calls, _ = conditional
    graph["execution_context"] = {"planning_result": {"function_calls": [
        {"metadata": {"conditional_on": "unrelated"}}]}}
    assert has_conditions(graph["execution_context"])
    with pytest.raises(ValueError):
        context_for(graph)
    assert not has_conditions({"args": {"metadata": {"condition_kind": "if"}}})
    assert not calls


def test_guarded_rows_are_not_ready_or_reusable_by_dependency_alone(conditional):
    graph, _, _, _ = conditional
    graph["actions"][1]["depends_on"] = []
    graph["actions"].append({"id": "save", "depends_on": ["edit"]})
    tasks = TaskGraph(graph["actions"])
    assert tasks.parents["edit"] == {"probe"}
    assert tasks.next_ready({"probe"}) is None
    assert tasks.retained(tasks, set(tasks.nodes), {k: {"validated": True} for k in tasks.nodes}) == {"probe"}
    steps = tasks.recovery({"probe": {"completed": True, "checked": True}})["steps"]
    assert steps["edit"]["next_action"] == "verify_condition"
    assert steps["save"]["state"] == "waiting"


def test_capability_projections_refuse_to_discard_action_guards():
    from tech_connector.services.capability_platform.compiler import CapabilityCompileError
    from tech_connector.services.capability_platform.configuration_composer import CapabilityConfigurationComposer
    from tech_connector.services.capability_platform.semantic_ir import CapabilityProgram

    row = {"id": "step", "capability_id": "fixture", "metadata": {"conditional_on": "read"}}
    with pytest.raises(ValueError, match="Conditional"):
        CapabilityProgram.from_dict({"steps": [row]})
    with pytest.raises(CapabilityCompileError, match="Conditional"):
        CapabilityConfigurationComposer(None).compose("test", [row])
    del row["metadata"]
    assert CapabilityProgram.from_dict({"steps": [dict(row, when="flag")]}).steps[0].when == "flag"


def test_reviewed_execution_reaches_controller_through_request_engine(conditional, monkeypatch):
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.request_engine import RequestEngine
    from tech_connector.services import action_execution_engine as implementation

    graph, engine, calls, answers = conditional
    monkeypatch.setattr(implementation, "default_action_handler_registry", lambda: engine.registry)
    monkeypatch.setattr(ActionExecutionEngine, "_pipeline_preflight", lambda *a, **kw: {"ready": True})
    answers.extend([True, True])
    result = RequestEngine().process(RequestContext(text=graph["goal"], extras={
        "reviewed_action_graph": graph, "action_graph_approval_granted": True,
        "services": context_for(graph).services,
    }))
    report = result.metadata["report"]
    assert report["status"] == "completed", report
    assert calls == ["probe", "probe", "edit"]
    assert report["results"]["edit"]["condition_observation"]["checked_before_dispatch"] is True


def test_reviewed_fields_are_bound_to_recovery_scope(conditional):
    from tech_connector.services.execution_journal import ExecutionJournal

    graph, engine, _, _ = conditional
    scopes = set()
    for field in ["eligible", "ready"]:
        review = review_conditions(graph, {"edit": "structured_content." + field})
        validation = engine.validate_plan(graph, condition_review=review)
        assert validation["valid"]
        scopes.add(ExecutionJournal._scope(validation["graph"], "", {}))
    assert len(scopes) == 2


@pytest.mark.parametrize("host,operation,param,field,target", [
    ("unreal", "assets.inspect", "asset_path", "asset_path", "/Game/Props/Lamp"),
    ("blender", "modeling.inspect_mesh", "name", "name", "Lamp"),
    ("maya", "rigging.inspect_skin", "mesh_name", "mesh", "Lamp"),
    ("tech_connector", "editor.inspect_asset_reflection", "asset_id", "asset_id", "Lamp"),
])
@pytest.mark.parametrize("problem", ["", "wrong_target", "missing_identity"])
def test_dcc_condition_matches_the_actual_subject(conditional, host, operation, param, field, target, problem):
    graph, engine, calls, _ = conditional
    graph["actions"][0].update(type="query_dcc", args={
        "host": host, "operation": operation, "params": {param: target},
    })
    if host != "tech_connector":
        graph["dcc_session_ports"] = {host: 6051}

    def read(action, context):
        calls.append(action["id"])
        result = {"eligible": True, field: target}
        if len(calls) == 2:
            if problem == "wrong_target":
                result[field] = "Other"
            if problem == "missing_identity":
                result.pop(field)
        return {"ok": True, "status": "completed", "result": result, "host": host,
                "operation": operation, "session_port": 6051}

    engine.registry.register(ActionHandler("query_dcc", "fixture", execute_fn=read))
    review = review_conditions(graph, {"edit": "result.eligible"}, identities={"probe": {field: param}})
    context = ExecutionContext(approved=True, services={"condition_review": review})
    assert engine.preflight_plan(graph, context)["valid"]
    assert not context.dry_run and not calls
    report = engine.execute_plan(graph, context)
    assert calls == (["probe", "probe"] if problem else ["probe", "probe", "edit"]), report
    assert (report["status"] == "completed") is (not problem)
