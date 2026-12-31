import copy
from types import SimpleNamespace

import pytest

from tech_connector.services import dcc_development_context_service as service


def evidence():
    return {"ok": True, "safe_to_bind": True, "host": "blender", "session_port": 24521,
        "scene_identity": {"pid": 123, "file": "scene.blend"}, "target_names": ["Wall"],
        "fingerprints": {"object:Wall": "v1"}}


def row(value=None, source="live_dcc_development_context"):
    return {"kind": "dcc_development_context", "source": source, "value": value or evidence()}


def test_context_adapter_reuses_existing_read_only_operation_registry():
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
    operation = dcc_operation_registry("blender")["scene.development_context"]
    assert not operation.mutates_project
    assert service.supports_development_context("blender")
    assert not service.supports_development_context("unregistered_test_host")


def test_snapshot_accepts_only_collector_evidence_and_rejects_inconsistent_revisions():
    assert service.context_snapshots([row(source="model")]) == []
    assert service.context_snapshots([row()])[0]["target_names"] == ["Wall"]
    changed = evidence()
    changed["fingerprints"]["object:Wall"] = "v2"
    with pytest.raises(ValueError, match="changed during planning"):
        service.context_snapshots([row(), row(changed)])


@pytest.mark.parametrize("field,value", [("scene_identity", {"pid": 456}), ("fingerprints", {}), ("ok", False)])
def test_preflight_rejects_restarted_hosts_deleted_targets_and_failed_reads(monkeypatch, field, value):
    current = evidence()
    current[field] = value
    monkeypatch.setattr(service, "read_development_context", lambda *a, **kw: current)
    assert not service.validate_context_snapshots(service.context_snapshots([row()]))["ok"]


def test_multiple_sessions_never_selects_the_first_for_context(monkeypatch):
    from tech_connector.services import host_mcp_facade_service
    monkeypatch.setattr(host_mcp_facade_service, "HostMcpFacade", lambda host: SimpleNamespace(_find_ports=lambda: [24521, 24522]))
    result = service.read_development_context("blender")
    assert not result["ok"] and "one connected" in result["error"]


def test_post_build_context_query_is_not_prefetched_before_asset_creation():
    query = {"action_type": "query_dcc", "arguments": {"host": "blender", "operation": "scene.development_context",
        "params": {"targets": ["NewWall"]}}}
    create = {"action_type": "execute_dcc", "arguments": {"host": "blender", "operation": "modeling.create_procedural_wall"}}
    assert service.planning_context_requests({"function_calls": [query, create]})[0]["targets"] == ["NewWall"]
    assert service.planning_context_requests({"function_calls": [create, query]}) == []


def test_shared_planner_attaches_collected_context_and_discards_forged_snapshot(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    monkeypatch.setattr(service, "read_development_context", lambda *a, **kw: evidence())
    monkeypatch.setattr(planner, "_mcp_prompt_context", lambda *a: {})
    monkeypatch.setattr(planner, "_action_catalog", lambda: [])
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda packet: {
        "interpreted_request": "Explain this object", "primary_route": "chat", "steps": [{"action": "report"}],
        "dcc_context_snapshots": [{"host": "forged"}]})
    plan, _ = planner.plan_prompt_with_context("Explain this selected object", {"host": "blender",
        "live_host_execution_requested": True}, {}, {}, [], {}, facts={"application_selection": {
            "port": 24521, "selected_objects": [{"name": "Wall"}]}})
    assert plan["dcc_context_snapshots"] == service.context_snapshots([row()])


def test_stale_context_blocks_shared_executor_before_host_changes(monkeypatch):
    from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext
    monkeypatch.setattr(service, "validate_context_snapshots", lambda snapshots: {
        "ok": False, "error": "Target changed"})
    graph = {"goal": "Assign the wall material", "dcc_context_snapshots": service.context_snapshots([row()]), "actions": [{
        "id": "assign", "type": "execute_dcc", "requires_approval": True, "args": {
            "host": "blender", "operation": "material.assign", "params": {"objects": ["Wall"], "material_name": "Brick"}}}]}
    result = ActionExecutionEngine().execute_plan(graph, ExecutionContext(approved=True))
    assert result["status"] == "preflight_failed" and result["results"] == {}


def test_action_graph_provider_preserves_the_collector_snapshot():
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.providers import ActionGraphProvider
    snapshots = service.context_snapshots([row()])
    graph = ActionGraphProvider()._plan_from_route_decision(RequestContext(text="Move wall"), {"execution_context": {
        "planning_result": {"dcc_context_snapshots": snapshots, "function_calls": [{"action_type": "execute_dcc",
            "arguments": {"host": "blender", "operation": "scene.move", "params": {}}}]}}})
    assert graph["dcc_context_snapshots"] == snapshots


def test_compact_typed_instructions_keep_native_fallback_for_uncovered_work():
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    packet = {"context_candidates": [{"value": {"internal_operations": [{"key": "modeling.create_procedural_wall"}],
        "stages": [{"candidate": "modeling.create_procedural_wall", "uncovered_outcomes": []}]}}]}
    assert planner._dcc_planning_system(packet) == planner._TYPED_DCC_PLANNING_SYSTEM
    packet["context_candidates"][0]["value"]["stages"][0]["uncovered_outcomes"] = ["rig controls"]
    assert planner._dcc_planning_system(packet) == planner._DCC_PLANNING_SYSTEM


def test_explicit_dimensions_are_bound_without_another_model_call_and_verified():
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    plan = {"function_calls": [{"action_type": "execute_dcc", "arguments": {"host": "blender",
        "operation": "modeling.create_procedural_wall", "params": {"name": "Wall"}}}]}
    prompt = "Create a metal procedural wall named Wall, 4 metres high and 60 cm thick."
    grounded = _normalise_idempotent_dcc_calls(plan, prompt=prompt)
    params = grounded["function_calls"][0]["arguments"]["params"]
    assert (params["height"], params["thickness"], params["style"]) == (4, .6, 1)
    checks = grounded["function_calls"][1]["expected_outcomes"]
    assert {row["path"]: row["approx"] for row in checks if "approx" in row}["result.controls.height"] == 4
    conflict = copy.deepcopy(plan)
    conflict["function_calls"][0]["arguments"]["params"]["height"] = 3
    rejected = _normalise_idempotent_dcc_calls(conflict, prompt=prompt)
    assert not rejected["function_calls"] and rejected["parameter_findings"]
    multiple = copy.deepcopy(plan)
    multiple["function_calls"] *= 2
    untouched = _normalise_idempotent_dcc_calls(multiple, prompt=prompt)
    assert "height" not in untouched["function_calls"][0]["arguments"]["params"]


def _typed_packet():
    from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors
    operations = [op for op in typed_operation_descriptors("blender") if op["key"] in {
        "modeling.create_procedural_wall", "modeling.inspect_procedural_wall"}]
    prompt = "Create a metal procedural wall named Wall, 4 metres high and 60 cm thick."
    return {"raw_prompt": prompt, "settings": {"ollama_max_num_ctx": 8192, "dcc_compact_planning_enabled": False},
        "_response_tokens": 512, "semantic_hypothesis": {"host": "blender", "mutation_requested": True,
            "live_host_execution_requested": True},
        "context_candidates": [{"kind": "dcc_api_resolution", "value": {
            "schema": "tech_connector.universal_dcc_api_resolution.v1", "host": "blender", "stages": [{
                "request": prompt, "candidate": "modeling.create_procedural_wall",
                "typed_candidates": operations, "uncovered_outcomes": []}]}}]}


@pytest.mark.parametrize("complete", [False, True], ids=["missing-required-fields", "complete"])
def test_compact_plan_preserves_exact_tool_schemas_values_and_independent_checks(monkeypatch, complete):
    import json
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    from tech_connector.services import llm_router_service, ollama_resource_service
    packet = _typed_packet()
    original = copy.deepcopy(packet)
    # A generic uncertainty budget must not allocate an oversized local window
    # after the actual typed input has already been compacted.
    monkeypatch.setattr(ollama_resource_service, "choose_ollama_generation_budget", lambda **kw:
        SimpleNamespace(num_ctx=8192, num_predict=1100, timeout_seconds=180))
    def generate(**kw):
        assert kw["system"] == planner._TYPED_DCC_PLANNING_SYSTEM
        assert kw["options"]["num_ctx"] == 4096
        variants = kw["response_format"]["properties"]["function_calls"]["items"]["oneOf"]
        wall = next(v["properties"]["arguments"]["properties"] for v in variants if v["properties"]["arguments"]["properties"].get("operation", {}).get("const") == "modeling.create_procedural_wall")
        assert "name" in wall["params"]["required"]
        assert "number" in wall["params"]["properties"]["height"]["type"]
        assert wall["params"]["properties"]["height"]["const"] == 4
        assert wall["params"]["properties"]["thickness"]["const"] == .6
        assert wall["params"]["properties"]["style"]["const"] == 1
        assert "4 metres" in kw["prompt"]
        assert set(wall["params"]["required"]) == {"name", "height", "thickness", "style"}
        params = {"name": "Wall"}
        if complete:
            params.update(height=4, thickness=0.6, style=1)
        return json.dumps({
            "function_calls": [{
                "action_type": "execute_dcc",
                "arguments": {"host": "blender", "operation": "modeling.create_procedural_wall", "params": params},
                "reason": "Create the requested wall",
            }],
            "context_requests": [],
        })
    monkeypatch.setattr(llm_router_service, "generate_llm_response", generate)
    plan = planner._model_json(planner._PLANNING_SYSTEM, packet)
    if not complete:
        assert plan == {}
        assert "function_calls.0" in packet["_model_failure"]
        return
    grounded = planner._normalise_idempotent_dcc_calls(plan, prompt=packet["raw_prompt"])
    writer, inspector = grounded["function_calls"]
    assert writer["action_type"] == "execute_dcc" and writer["arguments"]["host"] == "blender"
    assert writer["arguments"]["params"] == {"name": "Wall", "height": 4, "thickness": .6, "style": 1}
    assert inspector["action_type"] == "query_dcc" and len(inspector["expected_outcomes"]) == 4
    assert any(check.get('path') == 'result.material_style_matches' and check.get('equals') is True
               for check in inspector['expected_outcomes'])
    assert {key: value for key, value in packet.items() if not key.startswith("_")} == {
        key: value for key, value in original.items() if not key.startswith("_")}


def test_literal_path_binding_is_scoped_and_keeps_coordinate_order():
    from tech_connector.game_engine.integration.dcc_operation_service import build_dcc_operation_params
    prompt = "Create a wall following the path (-1,0,0), (3.5,0,0), (3.5,2,0). Keep it editable."
    params = build_dcc_operation_params("blender", "modeling.create_procedural_wall", prompt)
    assert params["path_points"] == [[-1, 0, 0], [3.5, 0, 0], [3.5, 2, 0]]
    for text in ["Create a wall near (0,0,0), (3,0,0)", "Create a wall along the path (0,0), (3,0)",
                 "Create walls along the path (0,0,0),(1,0,0) and along the path (3,0,0),(4,0,0)"]:
        assert "path_points" not in build_dcc_operation_params("blender", "modeling.create_procedural_wall", text)


@pytest.mark.parametrize("prompt,field", [
    ("Create a wall, not 4 metres high; make it 5 metres high", "height"),
    ("Create a wall with height 4m, instead of height 3m", "height"),
    ("Create a wall not named Previous", "name"),
    ("Create a wall named First then named Second", "name"),
    ("Create a stone wall rather than a metal wall", "style"),
    ("Create a wall, not following the path (0,0,0),(3,0,0)", "path_points"),
])
def test_ambiguous_or_negated_values_are_left_for_semantic_planning(prompt, field):
    from tech_connector.services.prompt.prompt_execution_context_service import _explicit_inspected_parameters
    assert field not in _explicit_inspected_parameters("blender", "modeling.create_procedural_wall", prompt)


def test_maya_proxy_schema_rejects_literal_wrappers_and_inspection_asserts_actual_state():
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    errors = validate_dcc_operation_arguments("maya", "pipeline.create_rigged_proxy", {
        "name_prefix": {"literal_value": "Proxy"}, "start_frame": 1, "end_frame": 24}, explicit_target=True)
    assert errors and any("name_prefix: expected string" in e for e in errors)
    plan = _normalise_idempotent_dcc_calls({"function_calls": [{"action_type": "execute_dcc", "arguments": {
        "host": "maya", "operation": "pipeline.create_rigged_proxy", "params": {
            "name_prefix": "Proxy", "start_frame": 1, "end_frame": 24, "travel_distance": 80}}}]})
    readback = plan["function_calls"][1]
    assert readback["arguments"]["params"] == {"name_prefix": "Proxy", "start_frame": 1, "end_frame": 24}
    checks = {row["path"]: row for row in readback["expected_outcomes"]}
    assert checks["result.root_motion_end"]["approx"] == 80
    assert checks["result.parity_checks.skin influence count and normalization"]["equals"] is True
    assert "inspection_source_calls" not in readback
    from tech_connector.engine.providers import ActionGraphProvider
    from tech_connector.services.action_execution_engine import ActionExecutionEngine
    from reasoning_runtime.engine.request_context import RequestContext
    graph = ActionGraphProvider()._plan_from_route_decision(RequestContext(text="Create proxy"), {
        "execution_context": {"planning_result": plan}})
    assert ActionExecutionEngine().validate_plan(graph)["valid"]


def test_proxy_duplicate_prefix_rejects_before_any_scene_mutation(monkeypatch):
    import sys
    from maya_tools.Rigging.validation_proxy import create_rigged_proxy
    cmds = SimpleNamespace(ls=lambda pattern: ["Existing_Mesh"], polyCube=lambda **kw:
        pytest.fail("Duplicate creation reached the first mutation"))
    monkeypatch.setitem(sys.modules, "maya", SimpleNamespace(cmds=cmds))
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    with pytest.raises(RuntimeError, match="already in use"):
        create_rigged_proxy(name_prefix="Existing")


@pytest.mark.parametrize("kwargs", [{"start_frame": 24, "end_frame": 1}, {"travel_distance": float("nan")}])
def test_proxy_invalid_parameters_reject_before_any_scene_mutation(monkeypatch, kwargs):
    import sys
    from maya_tools.Rigging.validation_proxy import create_rigged_proxy
    cmds = SimpleNamespace(polyCube=lambda **kw: pytest.fail("Invalid parameters reached scene mutation"))
    monkeypatch.setitem(sys.modules, "maya", SimpleNamespace(cmds=cmds))
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    with pytest.raises(ValueError, match="ordered frame range"):
        create_rigged_proxy(**kwargs)


def test_compact_planning_preserves_large_context_and_rejects_an_insufficient_window(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    from tech_connector.services import llm_router_service
    packet = _typed_packet()
    packet["raw_prompt"] += " Preserve this additional requirement." * 1500
    monkeypatch.setattr(llm_router_service, "current_model_provider_route", lambda: SimpleNamespace(cloud_active=False))
    monkeypatch.setattr(llm_router_service, "generate_llm_response", lambda **kw:
        pytest.fail("Oversized request reached generation with a truncated local window"))
    assert planner._model_json(planner._PLANNING_SYSTEM, packet) == {}
    assert "exceeding the configured local window" in packet["_model_failure"]


def test_compaction_keeps_explicit_inspection_stages_and_their_exact_targets():
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    packet = _typed_packet()
    packet["context_candidates"][0]["value"]["stages"].append({"request": "Inspect the existing wall first",
        "candidate": "modeling.inspect_procedural_wall", "uncovered_outcomes": []})
    packet["context_candidates"] = planner._compact_dcc_candidates(packet["context_candidates"])
    compact = planner._compact_typed_dcc_packet(packet)
    assert any(op["key"] == "modeling.inspect_procedural_wall" for op in compact["context_candidates"][0]["value"]["internal_operations"])


@pytest.mark.parametrize("extra", [{"previous_plan": {"function_calls": []}}, {
    "context_candidates": [{"kind": "development_part", "value": {"checks": [{"id": "C1"}]}}]}])
def test_repairs_and_development_acceptance_checks_retain_full_plan_protocol(monkeypatch, extra):
    import json
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    from tech_connector.services import llm_router_service
    packet = _typed_packet()
    packet["instruction"] = "Preserve the precise repair or acceptance instructions"
    if "context_candidates" in extra:
        packet["context_candidates"].extend(extra["context_candidates"])
    else:
        packet.update(extra)
    def generate(**kw):
        assert kw["system"] == planner._TYPED_DCC_PLANNING_SYSTEM
        assert json.loads(kw["prompt"])["instruction"] == packet["instruction"]
        variants = kw["response_format"]["properties"]["function_calls"]["items"]["oneOf"]
        assert "action_type" in variants[0]["properties"]
        if "previous_plan" not in packet:
            assert variants[0]["properties"]["check_ids"]["items"]["enum"] == ["C1"]
        return json.dumps({"function_calls": [], "context_requests": []})
    monkeypatch.setattr(llm_router_service, "generate_llm_response", generate)
    assert planner._model_json(planner._PLANNING_SYSTEM, packet)["context_requests"] == []
