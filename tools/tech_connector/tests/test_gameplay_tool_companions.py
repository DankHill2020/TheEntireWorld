"""Planning should discover typed tools for the target asset and its verification."""

import pytest

from tech_connector.services import engine_editor_operation_service as editor
from tech_connector.services.universal_dcc_api_service import (
    _authoring_components,
    _linked_contracts,
    typed_operation_descriptors,
)


@pytest.fixture(scope="module")
def catalogs():
    return {host: typed_operation_descriptors(host) for host in ("unreal", "tech_connector")}


@pytest.mark.parametrize("host,subject,author,peers", [
    ("unreal", "function graph", "blueprint.add_function",
     {"blueprint.apply_graph_spec", "blueprint.set_boolean_expression", "blueprint.evaluate_boolean_gate",
      "blueprint.development_context", "blueprint.compile", "blueprint.get_compile_errors"}),
    ("unreal", "Boolean guard", "blueprint.set_boolean_expression",
     {"blueprint.evaluate_boolean_gate", "blueprint.add_function", "blueprint.inspect_variable",
      "blueprint.development_context", "blueprint.compile"}),
    ("unreal", "function body", "blueprint.apply_graph_spec",
     {"blueprint.search_node_actions", "blueprint.describe_node_action", "blueprint.validate_graph_spec_evidence",
      "blueprint.development_context", "blueprint.compile"}),
    ("tech_connector", "Boolean guard", "editor.set_gameplay_boolean_expression",
     {"editor.inspect_gameplay_development_context", "editor.evaluate_gameplay_boolean_gate",
      "editor.validate_gameplay_class", "editor.compile_gameplay_class"}),
    ("tech_connector", "event graph", "editor.apply_gameplay_graph_spec",
     {"editor.gameplay_graph_operation_catalog", "editor.probe_gameplay_graph_operation",
      "editor.inspect_gameplay_development_context", "editor.validate_gameplay_class"}),
    ("tech_connector", "standalone gameplay program", "editor.create_gameplay_graph",
     {"editor.validate_behavior_graph", "editor.execute_behavior_graph"}),
    ("tech_connector", "level runtime graph", "editor.apply_playable_world_part",
     {"editor.inspect_playable_world", "editor.inspect_level_runtime_replay"}),
])
def test_authoring_contracts_link_real_tools_in_the_same_host(catalogs, host, subject, author, peers):
    rows = catalogs[host]
    assert author in _authoring_components(f"Build a {subject}.", rows)
    entry = next(row for row in rows if row["key"] == author)
    linked = _linked_contracts(rows, [], [author], ())
    assert peers <= set(linked)
    assert set(linked) == set(entry["invocation_contract"]["related_operations"])
    assert not _linked_contracts(rows, [], [author], tuple(linked))


def test_class_graphs_and_standalone_programs_do_not_share_asset_ids():
    for consumer in ("editor.set_gameplay_boolean_expression", "editor.apply_gameplay_graph_spec",
                     "editor.evaluate_gameplay_boolean_gate"):
        assert editor.asset_reference_mismatch("editor.create_gameplay_graph", consumer)
        assert not editor.asset_reference_mismatch("editor.create_gameplay_class", consumer)
    assert editor.asset_reference_mismatch("editor.create_gameplay_class", "editor.execute_behavior_graph")


def test_gate_readback_uses_real_class_and_leaves_its_implementation_unchanged(tmp_path):
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

    api = TCEditorAPI(tmp_path)
    asset = api.create_gameplay_class("Signal")
    api.set_gameplay_boolean_expression(asset.asset_id, "Visible", node_id="CanShow",
                                        variables=[{"name": "Visible"}])
    api.set_gameplay_boolean_expression(asset.asset_id, "not Locked", node_id="CanShow",
                                        variables=[{"name": "Locked"}], preserve_existing=True)
    source = api.database.asset(asset.asset_id).source_path
    before = source.read_bytes()
    name = "editor.evaluate_gameplay_boolean_gate"
    contract = editor.editor_operation_registry(only=name)[name]
    assert contract.context_read_safe and not contract.mutates_project
    result = editor.call_evaluate_gameplay_boolean_gate(
        project_root=tmp_path, asset_id=asset.asset_id, output_path="CanShow",
        cases=[{"properties": {"Visible": visible, "Locked": locked}, "expected": visible and not locked}
               for visible in (True, False) for locked in (False, True)],
    )
    assert result["ok"] and result["source_unchanged"]
    assert [row["actual"] for row in result["cases"]] == [True, False, False, False]
    assert source.read_bytes() == before


def test_new_gate_evidence_reuses_the_planned_query_and_compares_actual_behavior(tmp_path):
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.execution_progress import _registry_checks_match
    from tech_connector.services.prompt.dcc_call_preparation import _attach_registered_inspections

    api = TCEditorAPI(tmp_path)
    asset = api.create_gameplay_class("Visibility")
    params = {"asset_id": asset.asset_id, "node_id": "Allowed", "expression": "Open and not Hidden",
              "variables": [{"name": "Open"}, {"name": "Hidden"}], "preserve_existing": False}
    api.set_gameplay_boolean_expression(**params)
    cases = [{"properties": {"Hidden": hidden, "Open": opened}, "expected": opened and not hidden}
             for hidden in (False, True) for opened in (False, True)]
    read = {"asset_id": asset.asset_id, "output_path": "Allowed", "cases": cases}
    calls = [
        {"action_type": "execute_dcc", "arguments": {"host": "tech_connector",
         "operation": "editor.set_gameplay_boolean_expression", "params": params}},
        {"action_type": "query_dcc", "arguments": {"host": "tech_connector",
         "operation": "editor.evaluate_gameplay_boolean_gate", "params": read}},
    ]
    steps, added = _attach_registered_inspections(calls, "", read_only_additions=True)
    assert added == 0
    source, query = [
        {"id": f"planned_{i}", "type": step["action_type"], "args": step["arguments"],
         "expected_outcomes": step.get("expected_outcomes", [])}
        for i, step in enumerate(steps, 1)
    ]
    assert engine._matches_registered_inspection(query, source, evidence_only=True)
    assert _registry_checks_match(query, source)
    checks = query["expected_outcomes"]
    assert not _registry_checks_match({**query, "expected_outcomes": checks[:-1]}, source)
    observed = editor.call_evaluate_gameplay_boolean_gate(project_root=tmp_path, **read)

    def passes():
        supervised = engine.SupervisedActionResult(query["id"], "query_dcc", expected_outcomes=checks)
        outcomes = engine.ActionExecutionEngine._validate_expected_outcomes(
            query, {"ok": True, "result": observed}, supervised)
        return bool(outcomes) and all(row["passed"] for row in outcomes)

    assert passes()
    observed["cases"][1]["actual"] = False
    assert not passes(), "A successful receipt cannot hide a false output"
    read["cases"].pop()
    assert not engine._matches_registered_inspection(query, source, evidence_only=True)


def test_gate_readback_binds_default_output_and_requires_a_baseline_for_extension():
    from tech_connector.services.execution_contracts import inspection_inputs
    key = "editor.set_gameplay_boolean_expression"
    inspection = editor.editor_operation_registry(only=key)[key].inspection
    values = {"asset_id": "saved", "expression": "Visible"}
    assert inspection_inputs(inspection, values) == {
        "asset_id": "saved", "output_path": "boolean_gate",
        "cases": [{"properties": {"Visible": value}, "expected": value} for value in (False, True)],
    }
    assert inspection_inputs(inspection, dict(values, preserve_existing=True)) is None
    assert inspection_inputs(inspection, dict(values, expression="Visible()")) is None


@pytest.mark.parametrize("host,required", [
    ("unreal", {"blueprint.add_function", "blueprint.set_boolean_expression",
                "blueprint.evaluate_boolean_gate", "blueprint.compile", "blueprint.development_context"}),
    ("tech_connector", {"editor.set_gameplay_boolean_expression", "editor.evaluate_gameplay_boolean_gate",
                        "editor.create_gameplay_class", "editor.inspect_gameplay_development_context"}),
])
def test_projected_game_function_contracts_survive_minimal_search(host, required, catalogs):
    from tech_connector.services.universal_dcc_api_service import (
        development_stage_resolution, resolve_universal_api_request,
    )
    from tech_connector.services.prompt.dcc_planner_evidence import _project_dcc_candidates

    prompt = "Build a game function called MayLand that requires Extended and not Obstructed."
    resolution = resolve_universal_api_request(host, prompt, limit_per_stage=1)
    coverage = resolution["coverage"]
    assert coverage["ranked_limit_per_stage"] == 1
    assert coverage["typed_operation_count"] == len(catalogs[host])
    assert coverage["suggested_operation_count"] >= len(required)
    pinned_key = "blueprint.add_component" if host == "unreal" else "editor.inspect_playable_world"
    pinned = [op for op in catalogs[host] if op["key"] == pinned_key]
    assert pinned
    for discovery in (resolution, None):
        stage = development_stage_resolution(host, prompt, pinned, discovery=discovery)
        projected = _project_dcc_candidates([dict(kind="dcc_api_resolution",
            source="offline_dcc_api_resolver", value=stage)], prompt, focus_properties=False,
            project_inventory=None, compact_unreal_context=None)
        available = {op["key"] for op in projected[0]["value"]["internal_operations"]}
        assert pinned_key in available
        if discovery:
            assert required <= available
        else:
            assert available == {pinned_key}


@pytest.mark.parametrize("host,owner", [
    ("unreal", "an Actor Blueprint at /Game/Practice/Rules"),
    ("tech_connector", "a gameplay class named FlightRules"),
])
def test_compiled_gameplay_rule_goes_through_review_without_a_model(host, owner, monkeypatch, tmp_path):
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request
    from tech_connector.services.dcc_literal_request_service import compile_registered_literal_request

    prompt = f"Build {owner} with a gameplay function named CanLand returning Extended && !Obstructed."
    intent = dict(host=host, mutation_requested=True, primary_route="dcc_execute", live_host_execution_requested=True)
    facts = dict(application_selection=dict(application=host), host_hint=host, settings={}, project_root=str(tmp_path))
    candidates = [dict(kind="dcc_api_resolution", source="offline_dcc_api_resolver",
                       value=resolve_universal_api_request(host, prompt))]
    monkeypatch.setattr(planner, "_model_json", lambda *a, **kw: pytest.fail("Unexpected model request"))
    plan, context = planner.plan_prompt_with_context(prompt, intent, {}, {}, candidates, {}, facts=facts)
    plan = planner.review_development_plan(prompt, plan, intent, context, facts)
    assert plan["request_plan_verification"]["matches_request"]
    assert plan["model_role"] == "typed_compiler"
    calls = [row["arguments"] for row in plan["function_calls"]]
    if host == "unreal":
        assert calls[0]["params"]["require_new"]
        assert [row["params"]["kind"] for row in calls if row["operation"] == "verification.inspect_effect"] == [
            "subclass", "function", "expression_gate"]
    else:
        assert calls[1]["params"]["asset_id"] == {"from_action": "planned_1", "result_path": "asset_id"}
    reads = [row["params"] for row in calls if row["operation"] in {
        "editor.evaluate_gameplay_boolean_gate", "blueprint.evaluate_boolean_gate"}]
    assert len(reads) == 1
    assert [case["expected"] for case in reads[0]["cases"]] == [False, False, True, False]
    for tail in (" and save", " and test", " and compile", " and light the runway", " or Extended()", " or extended"):
        assert not compile_registered_literal_request(prompt[:-1] + tail, intent, {}, {}, [], facts).get("plan")
    for scope in ({"attached_files": ["notes.txt"]}, {"development_context": {"requirements": ["other"]}}):
        assert not compile_registered_literal_request(prompt, intent, {}, {}, [], {**facts, **scope}).get("plan")
    assert not compile_registered_literal_request(prompt, {**intent, "read_only_requested": True}, {}, {}, [], facts).get("plan")


def test_child_names_never_reuse_the_parent_constructor():
    requirements = editor.named_creation_requirements(
        "Make a gameplay class named Racer with a function named StartLap and a gameplay class named PitCrew.")
    assert [row["params"]["name"] for row in requirements] == ["Racer", "PitCrew"]


def test_unreal_expression_readback_rejects_rebound_results_and_keeps_literals_strict():
    from copy import deepcopy
    from unreal_tools.change_inspection import (
        _check_expression_gate, _expression_gate_request, _literal_gate_request,
    )

    selectors = dict(target="/Game/Rules/BP_Ability", subject="MayFire", field="not Reloading",
                     detail=[{"name": "Reloading"}], extra=False, require_saved=True)
    args = _expression_gate_request(selectors)
    with pytest.raises(ValueError):
        _literal_gate_request(selectors)
    facts = dict(function="MayFire", saved_package=selectors["target"], graph="/Game/Rules/BP_Ability.BP_Ability:MayFire",
                 ok=True, source_unchanged=True, execution="actual_blueprint_vm_on_transient_instances",
                 class_defaults_written=False, construction_scripts_executed=False,
                 member_metadata={"Reloading": {"default_value": False, "instance_editable": True}},
                 cases=[dict(**case, actual=case["expected"], passed=True) for case in args[2]])
    _check_expression_gate(*args, facts)
    bad = deepcopy(facts)
    bad["cases"][0]["actual"] = 1
    for changed in (bad, {**facts, "cases": facts["cases"][:1]}, {**facts, "member_metadata": {}},
                    {**facts, "source_unchanged": False}, {**facts, "cases": list(reversed(facts["cases"]))}):
        with pytest.raises(ValueError):
            _check_expression_gate(*args, changed)
    with pytest.raises(ValueError):
        _expression_gate_request({**selectors, "extra": True})


def test_late_stages_retain_native_and_project_api_discovery():
    from tech_connector.services.prompt.dcc_planner_evidence import _project_dcc_candidates

    stages = [{"request": f"Inspect part {i}",
               "official_candidates": [{"name": f"unreal.Class{i}"}],
               "indexed_candidates": [{"entry_point": f"unreal_tools.module.inspect_{i}"}]}
              for i in range(15)]
    resolution = {"schema": "tech_connector.universal_dcc_api_resolution.v1",
                  "host": "unreal", "stages": stages}
    projected = _project_dcc_candidates([{"kind": "dcc_api_resolution", "value": resolution}],
        "Inspect the project", focus_properties=False, project_inventory=None, compact_unreal_context=None)
    value = projected[0]["value"]
    assert [row["name"] for row in value["native_candidates"]] == [f"unreal.Class{i}" for i in range(15)]
    assert [row["entry_point"] for row in value["indexed_wrappers"]] == [
        f"unreal_tools.module.inspect_{i}" for i in range(15)]
