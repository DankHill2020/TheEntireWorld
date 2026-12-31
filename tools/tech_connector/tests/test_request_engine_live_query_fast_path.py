from reasoning_runtime.engine.progress_events import EngineResult

from tech_connector.engine.request_context import RequestContext
from tech_connector.engine.request_engine import RequestEngine


def test_deterministic_live_query_skips_general_runtime_preparation(monkeypatch):
    engine = RequestEngine()

    def fail_prepare(_context):
        raise AssertionError("general runtime preparation must not run for a deterministic live query")

    captured = {}

    def dispatch(route, _context):
        captured.update(route)
        return EngineResult(action="answer", label="test", text="ok", metadata={})

    monkeypatch.setattr(engine.runtime_preparation, "prepare", fail_prepare)
    monkeypatch.setattr(engine, "_dispatch_preclassified", dispatch)

    result = engine.process(
        RequestContext(text="What is selected in Maya?", project_roots=[r"C:\depot\tools"])
    )

    assert result.text == "ok"
    assert captured["route"] == "dcc_query"
    assert captured["target_identifier"] == "scene.ls"
    assert captured["model_tier"] == "none_deterministic"


def test_ordinary_chat_skips_discarded_semantic_preparation(monkeypatch):
    engine = RequestEngine()

    def fail_prepare(_context):
        raise AssertionError("ordinary chat must go directly to the selected model route")

    monkeypatch.setattr(engine.runtime_preparation, "prepare", fail_prepare)

    result = engine.process(
        RequestContext(
            text="Explain what a normal map is in two sentences.",
            project_roots=[r"C:\depot\tools"],
        )
    )

    assert result.action == "passthrough"
    assert result.metadata["route_decision"]["route"] == "chat"
    assert result.metadata["route_decision"]["execution_route"] == "llm.chat"


def test_general_chat_fast_path_does_not_capture_project_context(monkeypatch):
    engine = RequestEngine()
    monkeypatch.setattr(
        engine,
        "_dispatch_preclassified",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("project questions must not use general chat passthrough")
        ),
    )

    result = engine._fast_general_chat_passthrough(
        RequestContext(
            text="Explain how this function works in the current project.",
            project_roots=[r"C:\depot\tools"],
        )
    )

    assert result is None


def test_general_chat_fast_path_rejects_contextual_and_action_prompts():
    engine = RequestEngine()
    prompts = (
        "Summarize the previous answer.",
        "Compare our current implementation with the existing architecture.",
        "Explain how this function works.",
        "How do I create a normal map in Maya?",
        "What is selected in Unreal?",
        "Explain the attached image.",
        "Write a Python function that clamps a value.",
        "Fix parser.py without changing its public API.",
    )

    for prompt in prompts:
        assert engine._fast_general_chat_passthrough(
            RequestContext(text=prompt, project_roots=[r"C:\depot\tools"])
        ) is None, prompt


def test_plan_instruction_is_separate_from_constraints():
    from tech_connector.engine.request_engine import _plan_review_request

    assert _plan_review_request("Show me the plan for adding LODs in Unreal. Don't run it yet.") == "adding LODs in Unreal"
    assert _plan_review_request("Plan only: Fix parser.py. Do not change its public API.") == "Fix parser.py. Do not change its public API."
    assert _plan_review_request("Fix parser.py. Do not change its public API.") is None
    assert _plan_review_request("Create a sphere, show me the plan first.") == "Create a sphere"
    assert _plan_review_request("What steps would you take to build a ragdoll in Unreal?") == "build a ragdoll in Unreal?"
    assert _plan_review_request("Add two LODs. Confirm what you understood and show me the plan first.") == "Add two LODs"
    assert _plan_review_request("Fix the controller offset without reparenting it. Show the plan first.") == (
        "Fix the controller offset without reparenting it"
    )
    assert _plan_review_request("Diagnose the Animation Blueprint. Show me the plan and the checks before any edits.") == (
        "Diagnose the Animation Blueprint"
    )
    assert _plan_review_request('Add a button labeled "Show the plan first."') is None


def test_explicit_review_preempts_an_existing_route_and_approved_graph(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    from tech_connector.services.action_execution_engine import ActionExecutionEngine

    engine = RequestEngine()
    captured = {}

    def forbidden(*args, **kwargs):
        raise AssertionError("Review must never reach execution or dispatch")

    def prepare(task, *, host_hint, decision_facts):
        captured.update(task=task, host=host_hint, facts=decision_facts)
        return planner.PromptExecutionContext(
            prompt=task, normalized_prompt=task,
            planning_result={
                "goal_type": "execute", "primary_route": "action_graph", "scope": "host",
                "host": "unreal", "target": "/Game/Characters/Player", "confidence": 1.0,
                "deliverable": "action_result", "interpreted_request": "Add two LODs to Player.",
                "request_plan_verification": {"matches_request": True},
                "steps": [
                    {"step_id": "baseline", "objective": "Read the current LODs"},
                    {"step_id": "build", "objective": "Generate LOD 1 and 2", "depends_on": ["baseline"],
                     "success_condition": "Read back both levels and their screen sizes"},
                ],
                "function_calls": [{"action_type": "mcp_call_tool", "arguments": {
                    "server": "example", "tool": "create_lods", "arguments": {"count": 2},
                }}],
                "mcp_review_tools": [{"server": "example", "tool": "create_lods", "read_only": False,
                    "input_schema": {"type": "object", "required": ["count"],
                                     "properties": {"count": {"type": "integer"}}}}],
                "assumptions": ["Reuse the original material slots."],
            },
        )

    monkeypatch.setattr(engine, "_dispatch_preclassified", forbidden)
    monkeypatch.setattr(engine.runtime_preparation, "prepare", forbidden)
    monkeypatch.setattr(ActionExecutionEngine, "execute_plan", forbidden)
    monkeypatch.setattr(planner, "build_prompt_execution_context", prepare)
    result = engine.process(RequestContext(
        text="Plan only: Add two LODs in Unreal.",
        extras={"host_hint": "unreal", "application_selection": {"port": 12345},
                "prompt_route_decision": {"route": "dcc_execute"},
                "reviewed_action_graph": {"actions": ["unused"]},
                "action_graph_approval_granted": True},
    ))
    assert captured["task"] == "Add two LODs in Unreal."
    assert captured["facts"]["application_selection"]["port"] == 12345
    assert captured["facts"]["explicit_plan_review"] is True
    assert result.metadata["understanding_confirmed"] is True
    assert result.metadata["plan_verified"] is True
    assert result.metadata["execution_performed"] is False
    assert "/Game/Characters/Player" in result.text
    assert "After step 1" in result.text
    assert "Read back both levels and their screen sizes" in result.text
    assert "1. example — create_lods" in result.text
    assert "Reuse the original material slots" in result.text
    assert "results have not been tested" in result.text


def test_unverified_review_does_not_fall_through_to_dispatch(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner

    engine = RequestEngine()
    def prepare(task, **kwargs):
        return planner.PromptExecutionContext(
            prompt=task, normalized_prompt=task,
            planning_result={
                "goal_type": "execute", "primary_route": "action_graph", "scope": "host",
                "deliverable": "action_result", "confidence": 1.0,
                "steps": [{"step_id": "draft", "objective": "Inspect the target"}],
                "request_plan_verification": {"matches_request": False, "missing": [
                    {"request_fragment": "Capsules follow the mesh", "reason": "No mesh-fit step was found."},
                ]},
            },
        )
    monkeypatch.setattr(planner, "build_prompt_execution_context", prepare)
    monkeypatch.setattr(engine, "_dispatch_preclassified", lambda *_: None)
    result = engine.process(RequestContext(text="Set up the ragdoll in Unreal", extras={"plan_only": True}))
    assert result.metadata["result_type"] == "draft_plan"
    assert not result.metadata["plan_verified"]
    assert not result.metadata["understanding_confirmed"]
    assert "Capsules follow the mesh" in result.text
    assert "No mesh-fit step was found" in result.text
    assert "No changes were applied." in result.text


def test_step_only_review_requires_every_outcome_to_cite_a_real_step():
    import json
    from tech_connector.services.prompt.prompt_plan_verification_service import verify_prompt_plan_alignment
    from tech_connector.engine.request_engine import _render_plan_review

    request = "Cap the top speed. Coast farther from a faster release. Stop without a delayed drift."
    steps = ["Clamp target speed and measure the held-input speed plateau.",
             "Decelerate at a fixed rate and compare coast distance from two starting speeds.",
             "Snap to zero at the end of braking and measure position over subsequent ticks."]
    candidate = {"operation_plan": {"steps": steps}}

    def run(invalid=None, omit=False, missing=False):
        def reviewer(_system, user):
            packet = json.loads(user)
            assert packet["candidate_plan"]["review_steps"] == dict(zip(("step_1", "step_2", "step_3"), steps))
            assert list(packet["request_clauses"].values()) == [
                "Cap the top speed.", "Coast farther from a faster release.", "Stop without a delayed drift."
            ]
            rows = {f"c{i}": {"status": "covered", "evidence": step, "step_ids": [f"step_{i}"]}
                    for i, step in enumerate(steps, 1)}
            if invalid is not None:
                rows["c3"]["step_ids"] = invalid
            if omit:
                rows.pop("c3")
            if missing:
                rows["c3"] = {"status": "missing", "evidence": "No post-stop position check.", "step_ids": []}
            return json.dumps({"clause_coverage": rows})

        return verify_prompt_plan_alignment(request, candidate, model_query=reviewer,
                                            fallback_model_query=reviewer, require_clause_evidence=True)

    review = run()
    assert review["matches_request"]
    assert review["clause_coverage"]["c3"]["step_ids"] == ["step_3"]
    rendered = _render_plan_review({"interpreted_request": request, "request_plan_verification": review,
        "steps": [{"step_id": str(i), "objective": step} for i, step in enumerate(steps, 1)]}, {}, verified=True)
    assert "Stop without a delayed drift. → " + steps[2] + " (Step 3)" in rendered
    assert "No tool calls were verified." in rendered
    for rejected in (run(invalid=["step_4"]), run(invalid=[]), run(omit=True), run(missing=True)):
        assert not rejected["matches_request"]
    assert run(missing=True)["missing"][0]["request_fragment"] == "Stop without a delayed drift."


def test_plan_review_live_reads_stay_bound_to_the_selected_host_and_port(monkeypatch):
    from tech_connector.services.prompt.prompt_execution_context_service import expand_prompt_context_candidates
    from tech_connector.services.unreal import unreal_development_context_service as unreal_context

    reads = []
    monkeypatch.setattr(unreal_context, "read_blueprint_development_context",
                        lambda **kwargs: reads.append(kwargs) or {"ok": True})
    prompt = "Review how to improve the Unreal player Blueprint."
    requests = [
        {"kind": "unreal_blueprint_context", "host": "unreal", "target": "BP_Player"},
        {"kind": "unreal_blueprint_context", "host": "unreal", "target": "BP_Other", "session_port": 9876},
        {"kind": "dcc_development_context", "host": "maya", "target": "OtherScene", "session_port": 4567},
    ]
    facts = {"explicit_plan_review": True, "host_hint": "unreal"}
    assert expand_prompt_context_candidates([], requests, prompt=prompt, facts=facts) == []
    assert reads == []
    selected = {"application": "unreal", "port": 1234}
    result = expand_prompt_context_candidates([], requests, prompt=prompt,
        facts={**facts, "application_selection": selected})
    assert len(result) == 1
    assert [(row["target"], row["session_port"]) for row in reads] == [("BP_Player", 1234)]


def test_plan_review_checks_order_and_operations_even_with_positive_semantic_verdict():
    from tech_connector.services.prompt.prompt_plan_verification_service import plan_review_structure_blocker

    write = {"action_type": "execute_dcc", "arguments": {
        "host": "blender", "operation": "modeling.create_procedural_wall", "params": {"height": "very tall"},
    }}
    plan = {"primary_route": "action_graph", "request_plan_verification": {"matches_request": True},
            "steps": [{"step_id": "edit", "depends_on": ["inspect"]}, {"step_id": "inspect"}],
            "function_calls": [write]}
    assert "later step" in plan_review_structure_blocker(plan)
    plan["steps"].reverse()
    assert "invalid parameters" in plan_review_structure_blocker(plan)
    write["action_type"] = "query_dcc"
    assert "marked as a read" in plan_review_structure_blocker(plan)
    write["arguments"]["operation"] = "modeling.invented_operation"
    assert "registered host operation" in plan_review_structure_blocker(plan)
    plan["function_calls"] = []
    assert "no concrete tool calls" in plan_review_structure_blocker(plan)


def test_plan_review_checks_executed_order_and_rejects_read_only_substitutes():
    from tech_connector.services.prompt.prompt_plan_verification_service import plan_review_structure_blocker

    write = {"action_type": "execute_dcc", "arguments": {
        "host": "blender", "operation": "modeling.create_digit_instance_pool", "params": {"name": "Counter"},
    }}
    inspection = {"action_type": "query_dcc", "arguments": {
        "host": "blender", "operation": "modeling.inspect_digit_instance_pool",
        "params": {"name": {"from_action": "planned_1", "result_path": "result.name"}},
    }}
    plan = {"primary_route": "action_graph", "mutation_requested": True,
            "function_calls": [write, inspection], "request_plan_verification": {"matches_request": True}}
    assert not plan_review_structure_blocker(plan)
    plan["function_calls"].reverse()
    assert "invalid result dependency" in plan_review_structure_blocker(plan)
    inspection["arguments"]["params"]["name"] = "Counter"
    plan["function_calls"] = [inspection]
    assert "do not include the requested edit" in plan_review_structure_blocker(plan)
    plan["function_calls"] = [{"action_type": "made_up_builder", "arguments": {}}]
    assert "registered action" in plan_review_structure_blocker(plan)


def test_plan_review_uses_discovered_mcp_schema_not_a_model_supplied_one():
    from tech_connector.services.prompt.prompt_execution_context_service import _validate_planning_result
    from tech_connector.services.prompt.prompt_plan_verification_service import plan_review_structure_blocker

    args = {"server": "blender-local", "tool": "set_grid", "arguments": {"columns": "wide"}}
    fake_contract = {"server": args["server"], "tool": args["tool"], "read_only": False, "input_schema": {}}
    proposed = {"function_calls": [{"action_type": "mcp_call_tool", "arguments": args}],
                "mcp_review_tools": [fake_contract], "primary_route": "action_graph",
                "request_plan_verification": {"matches_request": True}}
    discovered = {"configured": True, "selected_server": args["server"], "tools": [{
        "name": args["tool"], "read_only": False,
        "input_schema": {"type": "object", "properties": {"columns": {"type": "integer", "minimum": 2}},
                         "required": ["columns"], "additionalProperties": False},
    }]}
    def validate(evidence):
        return _validate_planning_result(proposed, [{"action_type": "mcp_call_tool"}], {},
                                         original_prompt="Use MCP to set_grid", mcp_context=evidence)

    assert "no matching discovered MCP tool" in plan_review_structure_blocker(validate({}))
    assert "argument schema" in plan_review_structure_blocker(validate(discovered))
    args["arguments"]["columns"] = 8
    reviewed = validate(discovered)
    assert not plan_review_structure_blocker(reviewed)
    reviewed["function_calls"][0]["action_type"] = "mcp_read_tool"
    assert "read/write classification" in plan_review_structure_blocker(reviewed)


def test_chat_plan_review_bypasses_immediate_editor_actions_with_attachments(monkeypatch):
    from types import SimpleNamespace
    from tech_connector.app.main_window_chat_capability_mixin import MainWindowChatCapabilityMixin
    from tech_connector.services import source_policy

    def forbidden(*args, **kwargs):
        raise AssertionError("The prompt should not reach a chat shortcut")
    captured = []
    prompt = "Format this file. Show me the plan first."
    window = SimpleNamespace(
        input=SimpleNamespace(text=lambda: prompt, clear=lambda: None),
        attached_images=[], attached_files=["actor.py"],
        _attachment_context_for_prompt=lambda: "Attached file: actor.py",
        _log_ui_diagnostic=lambda *a, **kw: None,
        _active_response_roles=lambda: [],
        _start_prompt_progress_observer=lambda *a, **kw: None,
        _visible_prompt_text=lambda value: value,
        append=lambda text: None,
        _try_existing_editor_code_action=forbidden,
        start_intelligence_engine_request=lambda text: captured.append(text),
    )
    monkeypatch.setattr(source_policy, "check_moderation", lambda text: (False, ""))
    MainWindowChatCapabilityMixin.send_message(window)
    assert captured == [prompt]
    assert window.attached_files == ["actor.py"]


def test_confirmation_of_missing_context_resumes_as_plan_only(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner

    def prepare(task, **kwargs):
        return planner.PromptExecutionContext(
            prompt=task, normalized_prompt=task,
            planning_result={"goal_type": "execute", "primary_route": "action_graph",
                             "scope": "host", "confidence": 1.0, "deliverable": "action_result"},
        )
    monkeypatch.setattr(planner, "build_prompt_execution_context", prepare)
    result = RequestEngine().process(RequestContext(text="Outline how to fix the highlighted code."))
    assert result.action == "clarify"
    assert result.metadata["pending_clarification"]["execution_request"] == {
        "original_prompt": "fix the highlighted code.", "plan_only": True,
    }
    assert "Highlight it" in result.text
