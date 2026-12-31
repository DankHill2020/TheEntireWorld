"""Cross-host postconditions for explicitly proposed, per-object readbacks."""
import json
import sys
from types import SimpleNamespace

import pytest

from tech_connector.services.prompt import prompt_plan_verification_service as review
from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
from tech_connector.services.prompt.row_inspection_bindings import bind_row_inspections


def place(*labels, **options):
    return {"action_type": "execute_dcc", "arguments": {
        "host": "unreal", "operation": "level.place_mesh_actors", "params": {
            "mesh": "Cone", "actors": [{"label": label, "location": [20, 30, 40 + i]}
                                       for i, label in enumerate(labels)], **options}}}


def inspect(label):
    return {"action_type": "query_dcc", "arguments": {
        "host": "unreal", "operation": "level.inspect_actor", "params": {"query": label}}}


def normalize(*calls):
    return _normalise_idempotent_dcc_calls({"function_calls": list(calls)})


def fields(call):
    return {check["path"].removeprefix("result.matches.0."): check
            for check in call.get("expected_outcomes", [])}


def test_conflicting_batch_defaults_block_before_semantic_review():
    first = place("Back", "Trim")
    second = place("trim", scale=[1, 4, 2])
    issue = review.plan_review_structure_blocker(normalize(first, inspect("Trim"), second))
    assert "Calls 1 and 3" in issue and "scale" in issue
    assert not review.plan_review_structure_blocker(normalize(first, place("Base", scale=[2, 3, 4])))
    assert "repeat" in review.plan_review_structure_blocker(normalize(place("ID", "id")))
    second["arguments"]["session_port"] = 18533
    assert not review.plan_review_structure_blocker(normalize(first, second))


def test_only_declared_batch_identities_trigger_conflicts():
    from tech_connector.services.prompt.row_inspection_bindings import batch_identity_conflict
    row = {"rows":"tracks", "params":{"key":"name"}}
    d = SimpleNamespace(mutates_project=True, invocation_contract={"row_inspection": row},
                        optional={"rate": 100})
    def args(name, **options):
        return {"host": "audio", "operation": "record", "params": {"tracks": [{"name":name}], **options}}
    state = {}
    assert not batch_identity_conflict(state, d, args("Voice"), 1)
    assert not batch_identity_conflict(state, d, args("Voice", rate=30), 2)
    row["creation_identity"] = ["name"]
    assert not batch_identity_conflict(state, d, args("Voice"), 3)
    assert not batch_identity_conflict(state, d, args("Voice", rate=100), 4)
    assert not batch_identity_conflict(state, d, args("voice", rate=50), 5)
    assert "rate" in batch_identity_conflict(state, d, args("Voice", rate=50), 6)
    assert not batch_identity_conflict(state, SimpleNamespace(mutates_project=True), {}, 7)
    assert not batch_identity_conflict(state, d, args("Voice", rate=50), 8)


def test_row_binding_reuses_reads_and_updates_values_after_argument_revision():
    writer = place("A", "B", folder="Stage", scale=[1, 3, 2])
    query = inspect("B")
    query["expected_outcomes"] = [{"path": "result.matches.0.hidden", "equals": False}]
    plan = normalize(writer, place("C"), inspect("C"), query)
    calls = plan["function_calls"]
    assert len(calls) == 4 and not review.plan_review_structure_blocker(plan)
    assert len(query["expected_outcomes"]) == 1 and not calls[3].get("inspection_source_calls")
    assert fields(calls[2])["scale"]["approx"] == [1, 1, 1]
    assert fields(calls[2])["folder_path"]["equals"] == "None"
    assert fields(calls[3])["location"]["approx"] == [20, 30, 41]
    assert fields(calls[3])["folder_path"]["equals"] == "Stage"
    assert fields(calls[3])["scale"]["approx"] == [1, 3, 2]
    assert fields(calls[3])["path"]["equals"] == {"from_action": "planned_1", "result_path": "actors.1.path"}
    assert fields(calls[2])["path"]["equals"]["from_action"] == "planned_2"
    assert normalize(*calls) == plan
    calls[0]["arguments"]["params"]["actors"][1]["location"][2] = 55
    revised = normalize(*calls)["function_calls"]
    assert fields(revised[3])["location"]["approx"] == [20, 30, 55]
    assert len(revised[3]["expected_outcomes"]) == 7 and not fields(revised[3])["hidden"]["equals"]
    assert fields(calls[3])["location"]["approx"] == [20, 30, 41]


def test_only_exact_unambiguous_same_session_post_edit_reads_are_eligible():
    other = inspect("A")
    other["arguments"]["session_port"] = 12345
    barrier = {"action_type": "execute_dcc", "arguments": {
        "host": "unreal", "operation": "level.organize_actors", "params": {
            "actor_specs": [{"query": "A", "folder": "Other"}]}}}
    plan = normalize(inspect("A"), place("A", "B"), other, inspect("A_more"), place("B"),
                     inspect("B"), barrier, inspect("A"))
    measured = [c for c in plan["function_calls"] if c.get("expected_outcomes")]
    # Only the barrier's own registered observation qualifies. No ambiguous
    # actor inspection can take credit for either placement.
    assert [c["arguments"]["operation"] for c in measured] == ["verification.inspect_effect"]
    assert [check["path"] for check in measured[0]["expected_outcomes"]] == ["result.facts.actors"]
    assert len(normalize(place(*(f"item_{i}" for i in range(512))))["function_calls"]) == 1


def test_other_host_uses_only_registered_fields_and_safe_readers(monkeypatch):
    from tech_connector.game_engine.integration import dcc_operation_service as registry
    spec = {"operation": "read_track", "rows": "clips", "params": {"track": "id"},
            "checks": {"duration": {"row": "seconds", "tolerance": 0.01},
                       "channels": {"parameter": "channels"}}}
    descriptors = {
        "edit_tracks": SimpleNamespace(mutates_project=True, optional={"channels": 2},
                                       invocation_contract={"row_inspection": spec}),
        "read_track": SimpleNamespace(mutates_project=False, context_read_safe=True)}
    monkeypatch.setattr(registry, "registered_dcc_operation", lambda host, op: descriptors[op])
    calls = [{"action_type": "execute_dcc", "arguments": {
        "host": "audio", "operation": "edit_tracks", "params": {"clips": [{"id": "vocal", "seconds": 8}]}}},
        {"action_type": "query_dcc", "arguments": {
            "host": "audio", "operation": "read_track", "params": {"track": "vocal"}},
         "invocation_contract": {"row_inspection": {"checks": {"ok": True}}}}]
    bind_row_inspections(calls)
    assert [(row["path"], row.get("approx", row.get("equals"))) for row in calls[-1]["expected_outcomes"]] == [
        ("result.duration", 8), ("result.channels", 2)]
    descriptors["read_track"].context_read_safe = False
    with pytest.raises(ValueError, match="safe read"):
        bind_row_inspections(calls)


def test_shared_reviewer_sees_the_actual_checks_without_a_live_model():
    plan = normalize(place("North"), inspect("North"))
    seen = []
    def critic(system, wire):
        packet = json.loads(wire)
        seen.append(packet["candidate_plan"]["function_calls"])
        return json.dumps({"clause_coverage": {k: {
            "status": "covered", "call_ids": ["planned_1", "planned_2"], "evidence": "read back location"
        } for k in packet["request_clauses"]}})
    result = review.verify_prompt_plan_alignment("Inspect the new object's location.", plan,
        model_query=critic, fallback_model_query=critic, require_clause_evidence=True)
    assert result["matches_request"] and not result["execution_verified"]
    writer, reader = seen[0]
    assert not writer.get("controller_tests")
    assert len(reader["controller_tests"]) == 6
    assert fields(reader) == fields(plan["function_calls"][1])


def test_native_reader_reports_measured_transform_separate_from_bounds(monkeypatch):
    from unreal_tools import level
    point = lambda x, y, z: SimpleNamespace(x=x, y=y, z=z)
    actor = SimpleNamespace(
        get_name=lambda: "North", get_actor_label=lambda: "North", get_path_name=lambda: "/Map/North",
        get_class=lambda: SimpleNamespace(get_name=lambda: "StaticMeshActor"),
        get_components_by_class=lambda *_: [], get_folder_path=lambda: "Stage",
        get_actor_bounds=lambda _: (point(4, 5, 6), point(7, 8, 9)),
        get_actor_location=lambda: point(11, 12, 13), get_actor_scale3d=lambda: point(2, 3, 4))
    api = SimpleNamespace(get_all_level_actors=lambda: [actor], get_selected_level_actors=lambda: [],
                          get_editor_world=lambda: None)
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace(
        get_editor_subsystem=lambda _: api, ActorComponent=object, EditorActorSubsystem=object,
        UnrealEditorSubsystem=object))
    row, = level.inspect_actor("North")["matches"]
    assert row["location"] == [11, 12, 13] and row["scale"] == [2, 3, 4]
    assert row["bounds"]["origin"] == [4, 5, 6] and row["folder_path"] == "Stage"


@pytest.mark.parametrize("changed", [None, "location", "scale", "folder_path", "path", "bounds"])
def test_execution_checks_independent_read_even_when_tool_reports_success(monkeypatch, tmp_path, changed):
    from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext
    from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
    calls = normalize(place("North"), inspect("North"))["function_calls"]
    graph = {"dcc_session_ports": {"unreal": 9876}, "actions": [
        {**dep, "type": call["action_type"]} for dep, call in zip(review.canonical_call_dependencies(calls), calls)]}
    invocations = []
    def send(self, code, **kwargs):
        invocations.append(code)
        if "place_mesh_actors" in code:
            return {"ok": True, "result": {"ok": True, "actors": [
                {"label": "North", "path": "/Game/Scene/N", "bounds_extent": [2, 3, 4]}]}}
        row = {"label": "North", "path": "/Game/Scene/N", "location": [20, 30, 40],
               "scale": [1, 1, 1], "folder_path": "None", "bounds": {"extent": [2, 3, 4]}}
        if changed:
            row[changed] = "unexpected"
        return {"ok": True, "result": {"ok": True, "matches": [row]}}
    monkeypatch.setattr(UnrealBridge, "execute_python", send)
    monkeypatch.setattr(UnrealBridge, "find_ports", lambda *a, **kw: pytest.fail("No host discovery"))
    report = ActionExecutionEngine().execute_plan(
        graph, ExecutionContext(approved=True, project_root=str(tmp_path)))
    assert (report["status"] == "completed") == (changed is None)
    assert sum("place_mesh_actors" in code for code in invocations) == 1
    checks = report["results"]["planned_2"]["validation_results"]
    assert len([row for row in checks if not row["passed"]]) == int(bool(changed))
