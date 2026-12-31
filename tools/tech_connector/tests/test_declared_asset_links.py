"""Typed dependencies and resolved inspections, from compact schema to saved objects."""
import pytest

from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext
from tech_connector.services.dcc_compact_planning_service import build_compact_plan_codec
from tech_connector.services.engine_editor_operation_service import native_editor_argument_findings
from tech_connector.services.prompt import prompt_execution_context_service as planner


@pytest.fixture
def codec():
    names = ("editor.create_asset", "editor.create_material_instance", "editor.resolve_material",
             "editor.create_motion_matching_schema", "editor.create_motion_matching_database")
    host, prompt = "tech_connector", "Set up the new assets."
    candidates = planner.expand_prompt_context_candidates([], [
        {"kind": "dcc_api_resolution", "target": name, "host": host} for name in names
    ], prompt=prompt, facts={"host_hint": host})
    packet = {"raw_prompt": prompt, "semantic_hypothesis": {"host": host, "mutation_requested": True},
              "context_candidates": planner._compact_dcc_candidates(candidates, prompt)}
    return build_compact_plan_codec(packet, planner._dcc_planning_response_schema(packet))


def _call(codec, operation, **params):
    op = next(k for k, b in codec.bindings.items() if b["fixed_arguments"]["operation"] == "editor." + operation)
    return {"op": op, "args": params}


def test_derived_property_checks_read_each_saved_layer(codec, tmp_path, monkeypatch):
    monkeypatch.setattr("tech_connector.services.diagnostic_service.log_ui_event", lambda *a, **k: None)
    initial = codec.expand({"calls": [
        _call(codec, "create_asset", type_id="tc.material", name="Alloy",
              properties={"metalness": 0.42, "roughness": 0.47}),
        _call(codec, "create_material_instance", name="Glossy", parent_material_id="planned_1.asset_id",
              overrides={"roughness": 0.16}),
        _call(codec, "create_material_instance", name="Brushed",
              parent_material_id={"from_action": "planned_2", "result_path": "asset_id"},
              overrides={"metalness": 0.68}),
    ]})
    plan = planner._normalise_idempotent_dcc_calls(initial)
    assert not native_editor_argument_findings(plan, tmp_path)
    calls = plan["function_calls"]
    assert len(calls) == 6
    assert calls[1]["arguments"]["params"]["parent_material_id"] == {
        "from_action": "planned_1", "result_path": "asset_id"}
    graph = {"goal": "Validate the saved inheritance chain", "actions": [
        {"type": row["action_type"], "id": f"planned_{i}", "args": row["arguments"],
         "depends_on": [f"planned_{i-1}"] if i > 1 else [],
         "requires_approval": row["action_type"] == "execute_dcc",
         "expected_outcomes": row.get("expected_outcomes", [])}
        for i, row in enumerate(calls, 1)]}
    report = ActionExecutionEngine().execute_plan(graph, ExecutionContext(project_root=str(tmp_path), approved=True))
    assert report["status"] == "completed", report.get("error")
    for i, (metalness, roughness) in enumerate(((0.42, 0.16), (0.68, 0.16)), 5):
        observed = report["observations"][f"planned_{i}"]
        assert {field["path"]: field["value"] for field in observed} == {
            "result.properties.metalness": metalness, "result.properties.roughness": roughness}
    last = report["results"]["planned_6"]["raw_result"]["result"]
    assert last["inheritance_chain"] == [
        report["results"][f"planned_{i}"]["raw_result"]["result"]["asset_id"] for i in (1, 2, 3)]
    # The same type restrictions apply to persistent IDs across requests.
    persisted = last["asset_id"]
    next_layer = _call(codec, "create_material_instance", name="Matte", parent_material_id=persisted)
    assert not native_editor_argument_findings(codec.expand({"calls": [next_layer]}), tmp_path)
    incompatible = _call(codec, "create_motion_matching_schema", name="Features", skeleton_asset_id=persisted)
    errors = native_editor_argument_findings(codec.expand({"calls": [incompatible]}), tmp_path)
    assert len(errors) == 1 and "tc.skeleton" in errors[0], errors


def test_unrelated_creator_cannot_fill_secondary_id(codec, tmp_path):
    source = _call(codec, "create_motion_matching_schema", name="PoseFeatures")
    ref = {"from_action": "planned_1", "result_path": "asset_id"}
    child = _call(codec, "create_material_instance", name="Accent", parent_material_id=ref)
    db = _call(codec, "create_motion_matching_database", name="PoseIndex", skeleton_asset_id=ref,
               schema_asset_id=ref, animation_asset_ids=[])
    selectors = codec.packet["asset_id_domains"]["accepted_by_parameter"]
    assert selectors[db["op"]]["skeleton_asset_id"] == ["tc.skeleton"]
    for target, expected in [(child, "tc.material"), (db, "tc.skeleton")]:
        plan = codec.expand({"calls": [source, target]})
        errors = native_editor_argument_findings(plan, tmp_path)
        assert len(errors) == 1 and expected in errors[0], errors
        graph = {"goal": "Check incompatible secondary inputs", "actions": [
            {"type": row["action_type"], "id": f"planned_{i}", "args": row["arguments"],
             "depends_on": ["planned_1"] if i > 1 else [], "requires_approval": True}
            for i, row in enumerate(plan["function_calls"], 1)]}
        validated = ActionExecutionEngine().validate_plan(graph)
        assert not validated["valid"] and any(expected in err for err in validated["errors"])


def test_logical_names_are_not_references(codec):
    logical = "planned_1.asset_id"
    raw = _call(codec, "create_asset", type_id="tc.material", name=logical, properties={"parent_material_id": logical})
    call = codec.expand({"calls": [raw]})["function_calls"][0]
    assert call["arguments"]["params"] == raw["args"]


def test_planning_and_repair_use_same_prefix_bound_choices(codec):
    from copy import deepcopy
    from jsonschema import Draft202012Validator
    from tech_connector.services.prompt.planning_window_service import propose_windows, can_window

    wire = {**codec.packet, "raw_prompt":"Create a material. Create a derived variant."}
    assert can_window(codec, wire)
    original = deepcopy(codec.schema)
    create = _call(codec, "create_asset", type_id="tc.material", name="Metal", properties={"roughness":0.6})

    def variant(key):
        return _call(codec, "create_material_instance", name="Worn",
                     parent_material_id={"from_action":key, "result_path":"asset_id"},
                     overrides={"roughness":0.9})

    seen = []
    def generate(system, prompt, schema, tokens):
        validator = Draft202012Validator(schema)
        allowed = validator.is_valid({"calls":[variant("planned_1")]})
        assert not validator.is_valid({"calls":[variant("planned_2")]})
        seen.append(allowed)
        # Simulate a transport ignoring the grammar once. No producer replay.
        return {"calls":[create if len(seen) == 1 else variant("planned_2" if len(seen) == 2 else "planned_1")]}

    result = propose_windows(codec, wire, maximum=32768, predict=2048, trace=[],
                             generate=generate, repair_window=generate)
    assert seen == [False, True, True]
    assert result["calls"] == [create, variant("planned_1")]
    assert len(codec.expand(result)["function_calls"]) == 2
    assert original == codec.schema
