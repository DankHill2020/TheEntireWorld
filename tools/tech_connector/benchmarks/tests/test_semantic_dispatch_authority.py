"""Public routing through preview, restore, review and actual handler selection.

These run offline. A handler receipt only proves dispatch, never a host result.
"""
import copy
from types import SimpleNamespace

import pytest

from reasoning_runtime.engine.progress_events import EngineResult
from reasoning_runtime.engine.request_context import RequestContext
from tech_connector.services.code_prompt_profile_service import apply_code_prompt_profile_to_decision
from tech_connector.services.prompt.prompt_dispatch_service import PromptDispatchService
from tech_connector.services.prompt.prompt_execution_context_service import (
    build_prompt_execution_context, execution_context_from_dict,
)
from tech_connector.services.prompt.prompt_plan_verification_service import invocation_digest
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
from tech_connector.services.prompt.request_language_contract_service import compile_request_language_contract


def preview(text, active="unrelated.py"):
    ctx = build_prompt_execution_context(
        text, fast_preview=True,
        decision_facts={"active_path": active, "settings": {"ai_work_memory_enabled": False}},
    )
    restored = execution_context_from_dict(ctx.to_dict())
    decision = classify_prompt_route(text, active_path=active, execution_context=restored)
    restored.attach_execution_decision(decision)
    payload = decision.to_dict()
    payload["execution_context"] = restored.to_dict()
    return payload


@pytest.mark.parametrize("text,route,write", [
    ("Write a Maya script that creates cubes", "chat", False),
    ("Create three cubes in Maya", "dcc_execute", True),
    ("Explain how to create cubes", "chat", False),
    ("Find the function that creates cubes", "project_search", False),
    ("Fix the function that creates cubes", "target_discovery", True),
    ("Test the function in Maya", "dcc_execute", True),
    ("In Blender, create cubes without modifying existing objects", "dcc_execute", True),
    ("In Maya, edit the helper so it adds a shelf button.", "target_discovery", True),
    ("In Blender, execute the active Python script.", "dcc_execute", True),
    ("In Maya, create a cylinder in the current file.", "dcc_execute", True),
    ("In Blender, tell me which objects are currently visible.", "dcc_query", False),
    ("In Maya, check for missing textures without changing anything.", "dcc_query", False),
    ("Give me Python code to create a collection in Blender.", "chat", False),
    ("Change our Blender extension.py to draw a ring.", "target_discovery", True),
    ("Patch our Unreal Python plugin to add a new map.", "target_discovery", True),
    ("In Houdini, suggest a strategy for creating some control curves.", "chat", False),
])
@pytest.mark.parametrize("active", ["", "unrelated.py"])
def test_action_and_subject_do_not_change_with_unrelated_buffer(text, route, write, active):
    decision = preview(text, active)
    assert decision["route"] == route
    assert (decision["mutation_scope"] != "read_only") == write
    if write:
        assert not decision["can_execute_directly"]
    intent = decision["execution_context"]["semantic_execution_contract"]["request_intent"]
    assert intent["objective"] == text
    if "without" in text:
        assert text in intent["constraints"]
    if not write:
        assert not intent["permissions"]["write"]


def test_missing_destination_and_plan_only_do_not_authorize_writes():
    decision = preview("Create objects without modifying existing objects", "")
    assert decision["operation_mode"] == "clarify"
    assert not decision["can_execute_directly"]
    plan = preview("Plan an inventory system without implementing it")
    assert plan["mutation_scope"] == "read_only"
    assert not plan["requires_execution"]


def dispatch(text, payload, **extras):
    delivered = []

    def handle(decision, context, emit, activity):
        delivered.append(decision)
        return EngineResult(action="answer", label="Preview", text="Proposed change")

    handler = SimpleNamespace(handler_id="capture", requires=set(), execute=handle)
    dispatcher = PromptDispatchService(handlers={payload["execution_route"]: handler})
    result = dispatcher.dispatch(payload, RequestContext(text=text, extras=extras), lambda event: None)
    return result, delivered


@pytest.mark.parametrize("text,count", [
    ("Implement an inventory system and test it in Unreal", 2),
    ("Fix bake.py and test it in Maya", 2),
    ("Inspect my Unreal project, identify why the inventory system isn't updating, "
     "fix the relevant code, and verify the result in the editor.", 4),
])
def test_compound_edit_retains_scope_and_pending_verification(text, count):
    payload = preview(text)
    assert payload["route"] == "target_discovery"
    assert payload["task_graph"]["valid"]
    result, called = dispatch(text, payload)
    assert len(called) == 1
    report = result.metadata["routing_inspector"]
    assert report["objective"] == text
    assert len(report["stages"]) == count
    assert report["stages"][-1]["action"] == "verify_in_host"
    assert report["stages"][-2]["id"] in report["stages"][-1]["depends_on"]
    assert result.metadata["pending_host_verification"] == report["stages"][-1:]
    assert result.metadata["execution_verified"] is False


def reviewed_plan(host, operation, status):
    calls = [{"action_type": "execute_dcc", "arguments": {"host": host, "operation": operation,
              "params": {"name": "Sunset"}}, "reason": "Create the requested material"}]
    return {"model_role": "plan", "planning_candidate_status": status, "host": host,
            "mutation_requested": True, "function_calls": calls, "primary_route": "action_graph",
            "request_plan_verification": {"matches_request": True,
                                          "reviewed_invocations_sha256": invocation_digest(calls)}}


@pytest.mark.parametrize("status", ["accepted", "repaired"])
@pytest.mark.parametrize("host,label,operation", [
    ("tech_connector", "Garden", "editor.create_material"),
    ("unreal", "Unreal", "material.create"),
    ("blender", "Blender", "material.create"),
])
def test_ordered_graph_beats_raw_shortcuts_or_unrelated_program(status, host, label, operation):
    text = f"In {label}, create a material named Sunset."
    ctx = {"prompt": text, "planning_result": reviewed_plan(host, operation, status)}
    decision = classify_prompt_route(text, execution_context=ctx)
    assert decision.route == "action_graph" and decision.requires_confirmation
    assert not decision.can_execute_directly
    result, called = dispatch(text, decision.to_dict(), capability_program={"name": "other"})
    assert len(called) == 1
    assert called[0]["execution_context"]["planning_result"] == ctx["planning_result"]
    assert result.metadata["routing_inspector"]["conflicts"]
    assert result.metadata["routing_inspector"]["dispatch"] == "engine.action_graph"


@pytest.mark.parametrize("fault", ["lost_calls", "arguments", "swapped_route", "different_text", "negative_review"])
def test_stale_graph_cannot_be_replanned_by_an_unrelated_handler(fault):
    text = "In Garden, create a material named Sunset."
    ctx = {"prompt": text, "planning_result": reviewed_plan("tech_connector", "editor.create_material", "accepted")}
    payload = copy.deepcopy(classify_prompt_route(text, execution_context=ctx).to_dict())
    plan = payload["execution_context"]["planning_result"]
    if fault == "lost_calls":
        plan["function_calls"].clear()
    elif fault == "arguments":
        plan["function_calls"][0]["arguments"]["params"]["name"] = "Other"
    elif fault == "swapped_route":
        payload.update(route="chat", execution_route="llm.chat")
    elif fault == "different_text":
        text = "Inspect the level."
    else:
        plan["request_plan_verification"]["matches_request"] = False
    result, called = dispatch(text, payload)
    assert not called
    assert result.metadata["routing_inspector"]["dispatch"] == "blocked"


def test_response_only_survives_ui_mode_and_history():
    text = "Give me Blender code to create a light. Do not run it."
    payload = preview(text)
    decision = classify_prompt_route(text, execution_context=payload["execution_context"])
    apply_code_prompt_profile_to_decision(decision, {"mode": "edit", "scope": "project"})
    assert decision.mutation_scope == "read_only"
    result, called = dispatch(text, decision.to_dict(), operation_memory={"selected_host": "unreal"})
    assert len(called) == 1 and called[0]["execution_route"] == "llm.chat"
    assert result.metadata["routing_inspector"]["target"]["host"] == "blender"


def test_semantic_object_owns_route_without_authorizing_writes():
    prompt = "In Blender, build the backdrop."
    def meaning(*args, **kwargs):
        return {"action": "generate", "object_kind": "scene_object", "host": "maya",
                "mutation_requested": True, "confidence": 0.9}
    contract = compile_request_language_contract(prompt, semantic_resolver=meaning)
    assert contract.host == "blender" and contract.route_hint == "dcc_execute"


def test_current_selection_overrides_saved_context_without_losing_explicit_clears(monkeypatch):
    from tech_connector.engine.request_engine import RequestEngine
    from tech_connector.services.prompt import prompt_execution_context_service as service

    context = RequestContext(text="Compare the selected files")
    extras = {"conversation_workspace": {}, "selected_files": [], "primary_file": "",
              "operation_memory": {"conversation_workspace": {"primary_file": "old.py"}}}
    monkeypatch.setattr(service, "build_prompt_execution_context", lambda *a, **k: k["decision_facts"])
    facts = RequestEngine()._build_execution_context(context, extras)
    assert not facts["conversation_workspace"] and facts["conversation_workspace_cleared"]
    assert facts["selected_files"] == [] and facts["primary_file"] == ""
    extras.update(selected_files=["one.py", "two.py"], primary_file="one.py")
    facts = RequestEngine()._build_execution_context(context, extras)
    assert facts["selected_files"] == ["one.py", "two.py"] and facts["primary_file"] == "one.py"


def test_bound_host_query_cannot_be_redirected_to_a_capability_program():
    prompt = "In Blender, inspect the active scene without changing anything."
    payload = preview(prompt)
    assert payload["execution_route"] == "dcc.scene_query"
    result, calls = dispatch(prompt, payload, capability_program={"name": "unrelated"})
    assert len(calls) == 1 and calls[0]["execution_route"] == "dcc.scene_query"
    assert result.metadata["routing_inspector"]["conflicts"]


@pytest.mark.parametrize("fault", ["stale_request", "changed_host", "mutating_route", "another_operation"])
def test_bound_query_keeps_its_request_identity_and_permissions(fault):
    text = "In Blender, inspect the active scene without changing anything."
    payload = preview(text)
    if fault == "stale_request":
        text = "Which lights are selected?"
    elif fault == "changed_host":
        payload.update(host="unreal", execution_environment="unreal")
    elif fault == "another_operation":
        payload["target_identifier"] = "material.create"
    else:
        payload.update(route="dcc_execute", execution_route="dcc.execution_pipeline",
                       operation_mode="execute", approved=True, mutation_scope="dcc_scene_mutation")
    result, called = dispatch(text, payload)
    assert not called and result.metadata["routing_inspector"]["dispatch"] == "blocked"


def test_equivalent_paths_do_not_lose_source_ownership():
    text = "In the current editor file, add a function that reports vertex counts."
    payload = preview(text, "C:/work/geometry/analysis.py")
    payload["target_identifier"] = "c:\\work\\geometry\\analysis.py"
    _, calls = dispatch(text, payload)
    assert len(calls) == 1
    payload["target_identifier"] = "c:/work/archive/analysis.py"
    assert not dispatch(text, payload)[1]


def test_ready_read_does_not_authorize_a_conditionally_gated_write():
    text = "Inspect the cache and rebuild it only after the check succeeds."
    goals = [{"task_id": "inspect", "action": "inspect", "read_only": True},
             {"task_id": "rebuild", "action": "execute", "read_only": False,
              "depends_on": ["inspect"], "conditional_on": "inspect"}]
    payload = {"route": "dcc_execute", "provider": "dcc", "execution_route": "dcc.execution_pipeline",
               "operation_mode": "execute", "approved": True, "mutation_scope": "dcc_scene_mutation",
               "task_graph": {"valid": True, "goals": goals}}
    result, calls = dispatch(text, payload)
    assert not calls and result.metadata["result_type"] == "condition_not_satisfied"
    assert result.metadata["ready_goals"] == [goals[0]]
    assert not dispatch(text, payload, completed_goal_ids=["inspect"], condition_outcomes={"inspect": False})[1]
    result, calls = dispatch(text, payload, completed_goal_ids=["inspect"], condition_outcomes={"inspect": True})
    assert not calls and result.metadata["result_type"] == "condition_not_satisfied"
    assert result.metadata["ready_goals"] == [goals[1]]  # Scheduling hints remain visible.
    assert result.metadata["blocked_goal_ids"] == ["rebuild"]
    assert not dispatch(text, payload, completed_goal_ids=["inspect", "rebuild"], condition_outcomes={"inspect": True})[1]


@pytest.mark.parametrize("source", [
    {"goal_graph": {"goals": [{"task_id": "save", "metadata": {"conditional_on": "probe"}}]}},
    {"task_graph": {"goals": [{"task_id": "probe"}], "tasks": [{"condition_kind": "else"}]}},
    {"operations": [{"operation": "save", "conditional_on": "probe"}]},
    {"execution_context": {"planning_result": {"function_calls": [{"condition_kind": "if"}]}}},
    {"workflow_steps": [{"metadata": {"condition_kind": "unless"}}]},
])
def test_branch_guards_survive_dispatch_projection_and_context_refresh(source):
    payload = {"route": "dcc_execute", "execution_route": "dcc.operation_sequence",
               "operation_mode": "execute", "approved": True, **source}
    result, delivered = dispatch(
        "Publish the validated documents", payload,
        completed_goal_ids=["probe"], condition_outcomes={"probe": True},
        prompt_execution_context={"task_graph": {"goals": [{"task_id": "probe"}]}},
    )
    assert not delivered
    assert result.metadata["result_type"] == "condition_not_satisfied"


@pytest.mark.parametrize("view", [
    {"task_graph": [{"task_id": "save", "conditional_on": "review"}]},
    {"goal_graph": {"goals": {"save": {"metadata": {"conditional_on": "review"}}}}},
    {"execution_context": {"goal_graph": [{"goal_id": "save", "condition_kind": "otherwise"}]}},
])
def test_saved_scheduler_views_keep_the_guarded_goal_id(view):
    payload = {"route": "dcc_execute", "execution_route": "dcc.operation_sequence",
               "operation_mode": "execute", "approved": True, **view}
    result, delivered = dispatch("Publish the validated documents", payload)
    assert not delivered and result.metadata["blocked_goal_ids"] == ["save"]


@pytest.mark.parametrize("route", ["engine.native_capability", "native.operation_sequence", "capability.program"])
def test_direct_native_handlers_require_a_review_before_opening_the_project(route):
    from tech_connector.services.prompt.prompt_dispatch_service import default_route_handlers

    guarded = {"id": "publish", "metadata": {"conditional_on": "inspect"}}
    decision = {"execution_route": route, "operation_mode": "execute", "approved": True}
    if route == "capability.program":
        decision["capability_program"] = {"steps": [guarded]}
    elif route == "native.operation_sequence":
        decision["operations"] = [guarded]
    else:
        decision.update(guarded)
    result = default_route_handlers()[route].execute(decision, RequestContext(text="Publish"), lambda _: None)
    assert result.metadata["result_type"] == "condition_not_satisfied"


def test_direct_dcc_sequence_cannot_strip_a_condition_before_engine_validation(monkeypatch):
    from tech_connector.services.action_execution_engine import ActionExecutionEngine
    from tech_connector.services.prompt.prompt_dispatch_service import DccOperationSequenceRouteHandler

    monkeypatch.setattr(ActionExecutionEngine, "execute_plan", lambda *a: pytest.fail("unreviewed dispatch"))
    decision = {"host": "blender", "approved": True, "operations": [
        {"operation": "material.create", "keyword_args": {"name": "Slate"}, "conditional_on": "eligible"},
    ]}
    result = DccOperationSequenceRouteHandler().execute(decision, RequestContext(text="Create"), lambda _: None)
    assert result.metadata["execution_report"]["status"] == "rejected"
    assert "conditional" in result.text


@pytest.mark.parametrize("source", ["call", "workflow", "context", "literal"])
def test_action_compiler_keeps_data_distinct_from_control_flow(source):
    from tech_connector.engine.providers import ActionGraphProvider

    plan = reviewed_plan("unreal", "material.create", "accepted")
    call = plan["function_calls"][0]
    guard = {"condition_kind": "unless", "conditional_on": "inspect"}
    context = {"planning_result": plan}
    if source == "call":
        call["metadata"] = guard
    elif source == "workflow":
        plan["steps"] = [guard]
    elif source == "context":
        context["task_graph"] = {"nodes": {"publish": guard}}
    else:
        call["arguments"]["params"]["description"] = guard
    plan["request_plan_verification"]["reviewed_invocations_sha256"] = invocation_digest([call])
    result = ActionGraphProvider()._plan_from_route_decision(
        RequestContext(text="Publish"), {"execution_context": context})
    if source == "literal":
        assert result["actions"][0]["args"] == call["arguments"]
    else:
        assert result["actions"] == [] and "conditional" in result["planning_failure"]


@pytest.mark.parametrize("kind", ["capability", "graph"])
@pytest.mark.parametrize("change", ["none", "request", "selection", "host", "root", "payload"])
def test_worker_only_resumes_the_reviewed_request(monkeypatch, kind, change):
    from dataclasses import replace
    from tech_connector.engine.request_engine import RequestEngine
    from tech_connector.services.action_execution_engine import ActionExecutionEngine

    context = RequestContext(text="Create the reviewed item", project_roots=("C:/work",),
                             extras={"application_selection": {"host": "maya", "session_port": 8111}})
    engine = RequestEngine()
    if kind == "graph":
        preview_result = EngineResult(action="action_plan", label="Review",
                                      metadata={"plan": {"goal": "make asset", "actions": [{"id": "first"}]}})
        name, key = "plan", "reviewed_action_graph"
    else:
        preview_result = EngineResult(action="answer", label="Review", metadata={
            "result_type": "capability_program_preview",
            "capability_program": {"actions": [{"id": "first"}]},
            "capability_experience": {"target_lock": "selected object"}})
        name = key = "capability_program"
    with monkeypatch.context() as stub:
        stub.setattr(engine, "_process_with_progress", lambda _: preview_result)
        metadata = engine.process(context).metadata
    seen = []

    def run_graph(self, graph, execution):
        seen.append(graph)
        return {"status": "completed", "results": {}}

    def run_program(self, decision, ctx, *args):
        assert decision["execution_route"] == "capability.program"
        seen.append(ctx.extras["capability_program"])
        return EngineResult(action="answer", label="Test")

    monkeypatch.setattr(ActionExecutionEngine, "execute_plan", run_graph)
    monkeypatch.setattr(PromptDispatchService, "dispatch", run_program)
    extras = {**context.extras, key: copy.deepcopy(metadata[name]), "review_signature": metadata["review_signature"],
              "action_graph_approval_granted": True, "capability_approval_granted": True}
    if change == "root":
        context = replace(context, project_roots=("C:/elsewhere",))
    if change == "selection":
        context = replace(context, selection_text="a different selection")
    if change == "request":
        context = replace(context, text="Change another asset")
    if change == "host":
        extras["application_selection"] = {"host": "maya", "session_port": 8112}
    if change == "payload":
        extras[key]["actions"][0]["id"] = "second"
    result = engine.process(replace(context, extras=extras))
    if change == "none":
        assert seen == [metadata[name]]
        assert seen[0] is not extras[key]
    else:
        assert not seen and result.metadata["result_type"] == "reviewed_plan_changed"


@pytest.mark.parametrize("command,identifier,handler", [
    ("action_graph_apply", "_pending_submission_id", "_apply_pending_action_graph"),
    ("action_graph_cancel", "_pending_submission_id", "_cancel_pending_action_graph"),
    ("capability_apply", "_pending_capability_id", "_apply_pending_capability_preview"),
    ("capability_cancel", "_pending_capability_id", "_cancel_pending_capability_preview"),
    ("development_next_part", "_pending_part_id", "_plan_next_development_part"),
])
def test_prior_messages_cannot_run_or_cancel_new_reviews(command, identifier, handler):
    from PySide6.QtCore import QUrl
    from tech_connector.app.main_window_chat_runtime import MainWindowChatRuntimeMixin

    calls = []
    window = SimpleNamespace(append=lambda text: None, **{identifier: "current", handler: lambda: calls.append(1)})
    for query in ("", "?review=old", "?review=current&review=other", "?review=current"):
        MainWindowChatRuntimeMixin.handle_log_anchor_clicked(window, QUrl("action://" + command + query))
        assert calls == ([1] if query == "?review=current" else [])


@pytest.mark.parametrize("host,subject", [("blender", "scene"), ("maya", "selection"), ("unreal", "scene")])
def test_scene_inspection_runs_the_registered_read_without_approval(monkeypatch, host, subject):
    from tech_connector.services.prompt.dcc_capability_checks import resolve_host_read
    from tech_connector.services.prompt.prompt_dispatch_service import DccExecutionRouteHandler, DccSceneQueryRouteHandler

    def capture(actions, decision, context):
        assert len(actions) == 1 and actions[0]["type"] == "query_dcc"
        assert not decision["approved"] and not decision["confirmation_accepted"]
        seen.append(actions[0]["args"])
        return {"status": "completed", "results": {actions[0]["id"]: {"ok": True, "status": "completed"}}}

    monkeypatch.setattr(DccExecutionRouteHandler, "_dispatch_graph", staticmethod(capture))
    operation, params = resolve_host_read(host, subject)
    seen = []
    args = {"host": host, "operation": operation, "params": params}
    decision = {"host": host, "target_identifier": subject, "operation_mode": "query",
                "task_graph": {"goals": [{"task_id": "edit", "conditional_on": "inspect"}]},
                "mutation_scope": "read_only", "approved": True, "confirmation_accepted": True,
                "execution_context": {"planning_result": {"function_calls": [
                    {"action_type": "query_dcc", "arguments": args}]}}}
    result = DccSceneQueryRouteHandler().execute(decision, RequestContext(text="Inspect"), lambda *_: None)
    assert result.action == "answer" and seen == [{**args, "callable": ""}]


def test_rendered_review_links_survive_the_chat_renderer(monkeypatch):
    from tech_connector.app.main_window_chat_capability_mixin import MainWindowChatCapabilityMixin
    from tech_connector.services.action_execution_engine import ActionExecutionEngine
    from tech_connector.services.interaction_quality_service import render_structured_interaction_summary
    from tech_connector.ui.chat_renderer import render_thread

    messages = []
    window = SimpleNamespace(append=messages.append, set_live_process=lambda *_: None,
                             _stop_prompt_progress_observer=lambda *_: None,
                             _update_active_operation_memory_from_result=lambda *_: None)
    monkeypatch.setattr(ActionExecutionEngine, "analyze_approval_requirements", lambda *_: {"approval_required": True})
    result = EngineResult(action="action_plan", label="Review", metadata={"plan": {"goal": "inspect", "actions": []}})
    MainWindowChatCapabilityMixin.on_intelligence_engine_result(window, result)
    text = render_thread(window, "".join(messages))
    for action in ("apply", "cancel"):
        assert f"href='action://action_graph_{action}?review={window._pending_submission_id}'" in text
    metadata = {"result_type": "capability_program_preview", "review_id": "current",
                "capability_experience": {"headline": "Inspect"}}
    text = render_thread(window, "ASSISTANT [Review]:\n" + render_structured_interaction_summary(metadata))
    assert "href='action://capability_apply?review=current'" in text
    assert "href='action://capability_cancel?review=current'" in text


def test_diff_keeps_its_original_request_and_remaining_host_check(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from tech_connector.app import main_window_chat_runtime as runtime
    from tech_connector.app.review_chat_changes import show_reviewed_diff

    target = str(tmp_path / "export.py")
    changes = [{"path": target, "action": "modify"}]
    window = SimpleNamespace(editor_diff_widget=Mock(), normal_editor_widget=Mock(), append=Mock(),
                             last_user_prompt="A later unrelated question",
                             active_project_root_path=lambda: tmp_path, set_live_process=Mock(),
                             refresh_project_tree_fast=Mock(), build_index=Mock(), refresh_open_editors_after_diff=Mock(),
                             _finish_reviewed_diff_apply=Mock())
    checks = [{"host": "blender", "text": "Inspect the result in Blender"}]
    show_reviewed_diff(window, changes, prompt="Improve export", host_checks=checks)
    checks.clear()
    worker = Mock()
    factory = Mock(return_value=worker)
    monkeypatch.setattr(runtime, "ReviewedDiffApplyWorker", factory)
    accept = runtime.MainWindowChatRuntimeMixin.handle_diff_accepted
    accept(window, {str(tmp_path / "different.py"): {}})
    window.active_project_root_path = lambda: tmp_path.parent
    accept(window, {target: {}})
    factory.assert_not_called()
    window.active_project_root_path = lambda: tmp_path
    accept(window, {target: {}})
    assert factory.call_args.args[2] == "Improve export"
    result = SimpleNamespace(ok=True, validation=[], change_session_path="", changes=[
        {"path": target, "action": "modify", "before": "a", "after": "b"}])
    runtime.MainWindowChatRuntimeMixin._finish_reviewed_diff_apply(window, result)
    assert window._pending_source_verification["remaining"][0]["host"] == "blender"
    assert target in window._pending_source_verification["revisions"]
    assert "Inspect the result in Blender" in window.append.call_args.args[0]


def test_pending_verification_is_scoped_and_never_an_observation(tmp_path):
    from dataclasses import replace
    from tech_connector.engine.request_context import development_context
    pending = {"project_root": str(tmp_path), "revisions": {str(tmp_path / "mesh.py"): "abc"},
               "remaining": [{"host": "blender", "text": "Check geometry"}]}
    ctx = RequestContext(text="Verify the result in Blender", project_roots=(str(tmp_path),),
                         extras={"pending_source_verification": pending})
    field = "unverified_source_changes"
    assert development_context(ctx, "blender", workspace_bound=True)[field] == {
        "checks_to_reconcile": ["Check geometry"], "files_to_reinspect": ["mesh.py"]}
    assert field not in development_context(ctx, "maya", workspace_bound=True)
    assert field not in development_context(ctx, "blender", workspace_bound=False)
    for other in (replace(ctx, project_roots=(str(tmp_path.parent),)), replace(ctx, text="Show selected objects")):
        assert field not in development_context(other, "blender", workspace_bound=True)


@pytest.mark.parametrize("defect", ["operation", "params", "extra", "type", "host"])
def test_conflicting_scene_reader_cannot_fall_back_to_unrelated_live_data(monkeypatch, defect):
    from tech_connector.services.prompt.dcc_capability_checks import resolve_host_read
    from tech_connector.services.prompt.prompt_dispatch_service import DccExecutionRouteHandler, DccSceneQueryRouteHandler

    def forbidden(*args):
        pytest.fail("Conflicting scope must be resolved before consulting a host")

    monkeypatch.setattr(DccExecutionRouteHandler, "_dispatch_graph", staticmethod(forbidden))
    monkeypatch.setattr(DccExecutionRouteHandler, "execute", forbidden)
    operation, params = resolve_host_read("blender", "scene")
    args = {"host": "blender", "operation": operation, "params": params}
    calls = [{"action_type": "query_dcc", "arguments": args}]
    if defect == "extra":
        calls.append(calls[0])
    elif defect == "type":
        calls[0]["action_type"] = "execute_dcc"
    else:
        args[defect] = {"other": True} if defect == "params" else "unrelated"
    decision = {"host": "blender", "target_identifier": "scene", "operation_mode": "query",
                "mutation_scope": "read_only", "execution_context": {"planning_result": {"function_calls": calls}}}
    result = DccSceneQueryRouteHandler().execute(decision, RequestContext(text="Inspect"), lambda *_: None)
    assert result.metadata["result_type"] == "scene_query_mismatch"


@pytest.mark.parametrize("changed", ["host", "port", "project", "editor", "buffer", "selection", "arguments", "none"])
def test_confirmation_binds_the_original_submission_before_ui_display(monkeypatch, changed):
    from dataclasses import replace
    from tech_connector.engine.request_engine import RequestEngine
    from tech_connector.services.chat_continuation_service import create_pending_continuation, validate_continuation_context

    request = RequestContext(text="Apply the proposed adjustment", project_roots=("C:/project",),
                             current_file_path="C:/project/main.py", extras={
        "host_hint": "blender", "dcc_session_ports": {"blender": 4123},
        "active_editor": {"path": "C:/project/main.py", "buffer_text": "def approved(): pass"},
        "application_selection": {"selected_objects": ["a", "b"]}})
    engine = RequestEngine()
    initial = {"kind": "confirmation", "route_decision": {"keyword_args": {"value": 10}}}
    monkeypatch.setattr(engine, "_process_with_progress", lambda _: EngineResult(
        action="clarify", label="Confirm", metadata={"pending_clarification": initial}))
    metadata = engine.process(request).metadata
    display = replace(request, index_state="refreshing", extras=copy.deepcopy(request.extras))
    if changed == "host":
        display.extras["host_hint"] = "unreal"
    if changed == "port":
        display.extras["dcc_session_ports"]["blender"] += 1
    if changed == "editor":
        display.extras["active_editor"]["path"] = "C:/project/another.py"
    if changed == "buffer":
        display.extras["active_editor"]["buffer_text"] = "def different(): pass"
    if changed == "selection":
        display.extras["application_selection"]["selected_objects"] = ["b", "a"]
    if changed == "project":
        display = replace(display, project_roots=("C:/other",))
    pending = create_pending_continuation(metadata, display)
    if changed == "arguments":
        pending.pending_clarification["route_decision"]["keyword_args"]["value"] = 20
    assert (validate_continuation_context(pending, display)["status"] == "safe_to_continue") == (changed == "none")


def test_queued_confirmation_signal_cannot_authorize_replacement():
    from tech_connector.app.chat_questions import ChatQuestions, _current_control

    window = SimpleNamespace(_pending_chat_continuation={"continuation_id": "one"})
    calls = []
    ChatQuestions._clear_chat_clarification_controls(window)
    callback = _current_control(window, lambda: calls.append("one"))
    window._pending_chat_continuation = {"continuation_id": "two"}
    callback(False)
    refresh = _current_control(window, lambda: calls.append("old choices"))
    ChatQuestions._clear_chat_clarification_controls(window)
    refresh()
    _current_control(window, lambda: calls.append("two"))(True)
    assert calls == ["two"]


@pytest.mark.parametrize("changed", [True, False])
def test_clarified_request_checks_real_context_before_target_rebinding(monkeypatch, changed):
    from dataclasses import replace
    from unittest.mock import Mock
    import tech_connector.engine as engine
    from tech_connector.app.chat_questions import ChatQuestions
    from tech_connector.services.chat_continuation_service import create_pending_continuation

    before = RequestContext(text="Review this source", project_roots=("C:/project",),
                            current_file_path="C:/project/a.py")
    state = {"kind": "confirmation", "route_decision": {"operation_mode": "plan"},
             "execution_request": {"original_prompt": before.text, "operation_mode": "plan",
                                   "file": before.current_file_path}}
    pending = create_pending_continuation({"pending_clarification": state}, before).to_dict()
    pending["operation_id"] = "123"
    now = replace(before, current_file_path="C:/project/b.py") if changed else before
    monkeypatch.setattr(engine, "snapshot_from_window", lambda *_: now)
    make_worker = Mock()
    monkeypatch.setattr(engine, "RequestPreparationWorker", make_worker)
    window = Mock(_pending_chat_continuation=pending, _active_operation_memory={})
    assert ChatQuestions._handle_pending_chat_continuation(window, "approve", from_control=True)
    if changed:
        window._interaction_lifecycle.claim_action.assert_not_called()
        make_worker.assert_not_called()
        window.input.clear.assert_not_called()
    else:
        window._interaction_lifecycle.claim_action.assert_called_once()
        make_worker.return_value.start.assert_called_once()
        assert make_worker.call_args.args[0].text == before.text


def test_structured_clarification_keeps_bound_request_identity(monkeypatch):
    from dataclasses import replace
    from unittest.mock import Mock
    import tech_connector.engine as engine
    from tech_connector.app.chat_questions import ChatQuestions
    from tech_connector.services.chat_continuation_service import create_pending_continuation
    from tech_connector.services.reasoning import clarification_service

    before = RequestContext(text="Inspect the selected graph", project_roots=("C:/project",))
    decision = {"execution_context": {"prompt": before.text}, "keyword_args": {"graph": "State"}}
    state = {"kind": "clarification", "route_decision": decision,
             "execution_request": {"original_prompt": before.text}}
    pending = create_pending_continuation({"pending_clarification": state}, before).to_dict()
    binding = {"accepted": True, "action": "resume", "values": {"graph": "State"}, "route_decision": decision}
    monkeypatch.setattr(clarification_service, "bind_clarification_response", lambda *_: binding)
    monkeypatch.setattr(engine, "snapshot_from_window", lambda _, text: replace(before, text=text))
    worker = Mock()
    monkeypatch.setattr(engine, "RequestPreparationWorker", worker)
    window = Mock(_pending_chat_continuation=pending, _active_operation_memory={})
    assert ChatQuestions._handle_pending_chat_continuation(window, "State", from_control=True)
    resumed = worker.call_args.args[0]
    assert resumed.text == before.text
    assert resumed.extras["clarification_binding"]["values"] == {"graph": "State"}
    assert resumed.extras["prompt_route_decision"]["keyword_args"] == {"graph": "State"}
