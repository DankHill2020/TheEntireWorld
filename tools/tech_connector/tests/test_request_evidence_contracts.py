"""Offline evidence checks for native calls, compiled plans and project previews."""
import contextlib
import copy
import io
import sys
from types import ModuleType

import pytest

from tech_connector.services.dcc.native_api_catalog_service import (
    has_native_readback, native_transaction_source, parse_native_transaction_output,
    validate_native_transaction,
)
from tech_connector.services.development_project_service import action_has_assertions
from tech_connector.services.execution_progress import checked_result
from tech_connector.services.prompt.prompt_plan_verification_service import review_compiled_invocations


def _transaction(steps, host="unreal"):
    return {"id": "edit", "type": "execute_dcc", "args": {
        "host": host, "operation": "native_api.transaction", "params": {"steps": steps}}}


def _receipt(action):
    args = action["args"]
    steps = validate_native_transaction(args["host"], args["params"]["steps"])
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        exec(native_transaction_source({"steps": steps}), {})
    row = parse_native_transaction_output(buffer.getvalue())
    return {"edit": {"ok": True, "action_id": "edit", "action_type": "execute_dcc",
                     "raw_result": {"ok": row["ok"], "status": row["status"], "result": row}}}


def test_all_edited_fields_require_a_fresh_matching_readback():
    change = {"action": "set", "path": "unreal.scene", "member": "scale", "value": 4}
    read = {"action": "get", "path": "unreal.scene", "member_path": "scale",
            "expect": {"op": "equals", "value": 4}}
    other_write = {**change, "member": "duration"}
    other_read = {**read, "member_path": "duration"}
    for steps, valid in (
        ([change, read], True),
        ([change, other_write, read, other_read], True),
        ([change, other_write, read], False),
        ([change, read, other_write, other_read], False),
        ([change, {**read, "path": "unreal.backup"}], False),
        ([change, {**read, "expect": {"op": "equals", "value": 5}}], False),
        ([change, other_read], False),
    ):
        assert has_native_readback(validate_native_transaction("unreal", steps)) is valid
        assert action_has_assertions(_transaction(steps)) is valid


def test_indirect_native_check_replays_on_the_bound_receipt(monkeypatch):
    host = ModuleType("unreal")
    host.scale = 1
    monkeypatch.setitem(sys.modules, "unreal", host)
    action = _transaction([
        {"action": "set", "path": "unreal", "member": "scale", "value": 3},
        {"action": "get", "path": "unreal", "member": "scale", "id": "measured"},
        {"action": "check", "value": {"$ref": "measured"}, "expect": {"op": "equals", "value": 3}},
    ])
    receipt = _receipt(action)
    assert action_has_assertions(action)
    assert checked_result(action, receipt)
    changed = copy.deepcopy(action)
    for step in changed["args"]["params"]["steps"][:2]:
        step["member"] = "duration"
    assert not checked_result(changed, receipt)
    rows = receipt["edit"]["raw_result"]["result"]["steps"]
    rows[1]["readback"] = 7
    assert not checked_result(action, receipt)
    rows[-1]["readback"] = 7
    assert not checked_result(action, receipt)


def test_trusted_query_call_requires_the_edited_attribute(monkeypatch):
    host = ModuleType("maya.cmds")
    values = {}
    host.setAttr = values.__setitem__
    host.getAttr = values.__getitem__
    monkeypatch.setitem(sys.modules, "maya.cmds", host)
    write = {"action": "call", "path": "maya.cmds.setAttr", "args": ["frame.weight", 0.5]}
    query = {"action": "call", "path": "maya.cmds.getAttr", "args": ["frame.weight"],
             "read_only": True, "expect": {"op": "approx", "value": 0.5}}
    action = _transaction([write, query], "maya")
    assert action_has_assertions(action)
    assert checked_result(action, _receipt(action))
    query["args"] = ["other.weight"]
    assert not action_has_assertions(action)


def test_compiled_review_binds_each_target_to_its_actual_writer():
    from tech_connector.engine.providers import ActionGraphProvider
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.services.execution_acceptance import requirement_findings

    prompt = "Set weight=3 on North. Set weight=5 on South."
    plan = {"mutation_requested": True, "function_calls": [
        {"action_type": "execute_dcc", "arguments": {"operation": "edit.weight", "host": "blender",
            "params": {"object_name": "North", "weight": 3}}},
        {"action_type": "query_dcc", "arguments": {"operation": "inspect.weight", "host": "blender",
            "params": {"object_name": "North"}}},
        {"action_type": "execute_dcc", "arguments": {"operation": "edit.weight", "host": "blender",
            "params": {"object_name": "South", "weight": 5}}},
    ]}
    review = plan["request_plan_verification"] = review_compiled_invocations(prompt, plan)
    assert review["matches_request"] and not review["execution_verified"]
    assert [row["call_ids"] for row in review["clause_coverage"].values()] == [["planned_1"], ["planned_3"]]
    graph = ActionGraphProvider()._plan_from_route_decision(RequestContext(text=prompt),
          {"execution_context": {"planning_result": plan}})
    assert not list(requirement_findings(graph))
    graph["actions"].pop()
    assert list(requirement_findings(graph))
    assert not review_compiled_invocations("Set weight=5 on North. Set weight=3 on South.", plan)["matches_request"]


def test_preview_readiness_requires_bound_cases_and_all_approved_owners(tmp_path):
    from tech_connector.services.native_proof_command_service import MeasuredRun, native_proof_command, run_unit_tests
    from tech_connector.services.project_edit.models import ProjectEditApplyResult
    from tech_connector.services.project_edit.readiness import ProjectEditWorkflowResult
    from tech_connector.services.project_edit_truth_service import _checked_requirement_runs
    changes = [{"action": "create", "path": str(tmp_path / "grid.py"),
                "after": "def rows(): return 9\n"}]
    proof = tmp_path / "test_grid.py"
    source = """import unittest
from grid import rows
__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {'test_rows': ['rows_1']}
class GridTests(unittest.TestCase):
    def test_rows(self):
        self.assertEqual(rows(), 9)
"""
    tests = {"path": str(proof), "after": source}
    stage = tmp_path / "stage"
    (stage / "_tc_validation").mkdir(parents=True)
    (stage / "_tc_validation" / proof.name).write_text(source, encoding="utf-8")
    (stage / "grid.py").write_text(changes[0]["after"], encoding="utf-8")
    case = "test_grid.GridTests.test_rows"
    _, run = run_unit_tests(native_proof_command(sys.executable), cwd=stage, timeout=10)
    assert run["ok"] and run.cases == {case}
    run.bind([*changes, tests])
    harness = ProjectEditApplyResult(True, "preview_ready", changes=[*changes, tests],
                 validation=[{"ok": True, "check": "disposable_unittest", "test_run": run}])
    preview = ProjectEditApplyResult(True, "preview_ready", changes=changes)
    owner = {"path": str(tmp_path / "grid.py"), "symbol": "rows"}
    contract = {"requirement_id": "R1", "behavior_id": "rows_1", "production_owners": [owner],
                "operation": "count rows", "expected_observations": ["Nine rows"]}
    plan = {"behavior_contracts": [contract], "requirements": [
        {"id": "R1", "text": "Count rows."}, {"id": "R2", "text": "Count columns."}]}
    result = ProjectEditWorkflowResult(True, "preview_ok", preview=preview, implementation_plan=plan,
                                       project_root=str(tmp_path))
    preview.validation = [{"ok": True, "check": "disposable_unittest",
                           "test_run": MeasuredRun(run, run.cases).bind(changes),
                           "requirement_id": "R1"}]
    before = result.readiness_snapshot()
    assert before["ready"] and before["metadata"]["artifact_ready"]
    assert not before["metadata"]["behavior_verified"]
    assert all(row["status"] == "unverified" for row in before["requirements"])
    preview.validation = _checked_requirement_runs(changes, harness, proof, ["test_rows"], plan,
                           [{"behavior_id": "rows_1", "test_name": "test_rows"}])
    actual = result.readiness_snapshot()
    assert actual["metadata"]["verification_scope"] == "preview"
    assert actual["metadata"]["behavior_verified"] and not actual["metadata"]["requirements_verified"]
    assert [r["status"] for r in actual["requirements"]] == ["verified", "unverified"]
    assert actual["requirements"][0]["evidence"] == (case,)
    contract["expected_observations"] = ["Ten rows"]
    assert not result.readiness_snapshot()["metadata"]["behavior_verified"]
    contract["production_owners"].append({**owner, "symbol": "width"})
    preview.validation = _checked_requirement_runs(changes, harness, proof, ["test_rows"], plan,
                           [{"behavior_id": "rows_1", "test_name": "test_rows"}])
    assert not result.readiness_snapshot()["metadata"]["behavior_verified"]
    changes[0]["after"] += "# changed\n"
    assert not result.readiness_snapshot()["ready"]


def test_repeated_native_assignment_needs_the_intermediate_observation():
    first = {"action": "set", "path": "unreal", "member": "gain", "value": 1}
    second = {**first, "value": 2}
    confirm = {"action": "get", "path": "unreal", "member": "gain",
               "expect": {"op": "equals", "value": 1}}
    final = {**confirm, "expect": {"op": "equals", "value": 2}}
    assert not action_has_assertions(_transaction([first, second, final]))
    assert action_has_assertions(_transaction([first, confirm, second, final]))
    assert not action_has_assertions(_transaction([first, confirm, second]))
    assert not action_has_assertions(_transaction([
        {"action": "call", "path": "maya.cmds.setAttr", "args": ["axis.offset", 4],
         "kwargs": {"lock": True}},
        {"action": "call", "path": "maya.cmds.getAttr", "args": ["axis.offset"],
         "read_only": True, "expect": {"op": "equals", "value": 4}},
    ], "maya"))


def test_native_factory_needs_a_new_registered_identity(monkeypatch):
    from types import SimpleNamespace

    class Mesh:
        bl_rna = SimpleNamespace(properties={})

        def __init__(self, name):
            self.name = name

        def as_pointer(self):
            return id(self)

    class Meshes(dict):
        def new(self, name):
            self[name] = Mesh(name)
            return self[name]

    host = ModuleType("bpy")
    host.types = SimpleNamespace(bpy_struct=Mesh, bpy_prop_collection=Meshes, ID=Mesh)
    host.data = SimpleNamespace(meshes=Meshes())
    monkeypatch.setitem(sys.modules, "bpy", host)
    factory = {"id": "new_mesh", "action": "call", "path": "bpy.data.meshes.new", "args": ["Reed"]}
    read = {"action": "get", "target_ref": "new_mesh", "member": "name",
            "expect": {"op": "equals", "value": "Reed"}}
    action = _transaction([factory, read], "blender")
    assert not action_has_assertions(_transaction([{**factory, "path": "bpy.fetch"}, read], "blender"))
    assert not action_has_assertions(_transaction([factory, {**read, "member": "label"}], "blender"))
    assert not action_has_assertions(_transaction([factory, {**read, "expect": {"op": "not_none"}}], "blender"))
    assert action_has_assertions(action)
    result = _receipt(action)
    assert checked_result(action, result), result["edit"]["raw_result"]["result"]["failed_step"]
    result["edit"]["raw_result"]["result"]["steps"][0]["created"] = False
    assert not checked_result(action, result)
    original = host.data.meshes["Reed"]
    assert not checked_result(action, _receipt(action))
    assert host.data.meshes["Reed"] is original


def test_native_receipt_checks_pinned_session_and_full_data(monkeypatch):
    from tech_connector.services.execution_progress import execution_progress

    host = ModuleType("unreal")
    monkeypatch.setitem(sys.modules, "unreal", host)
    host.metadata = {"type": "field", "repr": "visible", "truncated": True}
    read = {"action": "get", "path": "unreal", "member": "metadata",
            "expect": {"op": "equals", "value": host.metadata}}
    action = _transaction([read])
    data = _receipt(action)
    assert checked_result(action, data)
    raw = data["edit"]["raw_result"]
    raw.update(host="unreal", session_port=8100)
    action["args"]["params"]["session_port"] = 8101
    assert not checked_result(action, data)
    action["args"]["params"].pop("session_port")
    graph = {"actions": [action], "dcc_session_ports": {"unreal": 8101}}
    progress = execution_progress(graph, data, {"edit": {"status": "completed"}})
    assert progress["steps"]["edit"]["state"] != "checked"
    raw["result"]["steps"][0]["readback"]["repr"] = "wrong"
    assert not checked_result(action, data)
    host.metadata = "m" * 3200
    read["expect"]["value"] = host.metadata
    data = _receipt(action)
    assert checked_result(action, data)
    data["edit"]["raw_result"]["result"]["steps"][0]["text_sha256"] = ""
    assert not checked_result(action, data)


def test_compiled_sequence_preserves_requested_queries_after_insertions(monkeypatch):
    from types import SimpleNamespace
    from tech_connector.services import dcc_literal_request_service as compiler
    from tech_connector.game_engine.integration import dcc_operation_service as ops

    def recognize(stage, host, **kwargs):
        edit = stage.startswith("Create")
        operation = SimpleNamespace(mutates_project=edit, label=stage,
                                    key="scene.create_item" if edit else "scene.inspect_item")
        return {"host": host, "operation": operation, "allocated_target": edit,
                "parsed": {"params": {"name": stage.split()[-1]}}}

    prompt = "Create Cypress. Inspect Walnut."
    monkeypatch.setattr(compiler, "recognize_registered_literal_request", recognize)
    monkeypatch.setattr(ops, "dcc_request_stages", lambda *a, **kw: ["Create Cypress", "Inspect Walnut"])
    plan = compiler._compile_registered_sequence(prompt, {"host": "blender", "mutation_requested": True},
             {}, [], {"project_root": "."}, {})["plan"]
    generated = copy.deepcopy(plan["function_calls"][1])
    generated["arguments"]["params"]["name"] = "Cypress"
    plan["function_calls"].insert(1, generated)
    result = review_compiled_invocations(prompt, plan)
    assert result["matches_request"], result
    assert [row["call_ids"] for row in result["clause_coverage"].values()] == [["planned_1"], ["planned_3"]]
    assert not review_compiled_invocations("Create Cypress. Inspect Elm.", plan)["matches_request"]
    plan["function_calls"].pop()
    assert not review_compiled_invocations(prompt, plan)["matches_request"]


@pytest.mark.parametrize("review_status", ["verified_literal_contract", "accepted", "verified", None])
def test_all_assigned_query_observations_are_required(review_status):
    from tech_connector.services.execution_progress import execution_progress, outcome_summary

    actions = [{"id": name, "type": "query_dcc",
                "args": {"host": "blender", "operation": "scene.inspect", "params": {"name": name}}}
               for name in ("first", "second")]
    actions[0]["expected_outcomes"] = [{"path": "result.count", "equals": 3}]
    graph = {"actions": actions, "planning_review": {"status": review_status,
             "reviewed_request_clauses": {"c1": "Inspect both counts."},
             "coverage": [{"clause_id": "c1", "call_ids": ["first", "second"]}]}}
    results = {key: {"action_id": key, "action_type": "query_dcc", "ok": True,
               "raw_result": {"host": "blender", "operation": "scene.inspect", "ok": True,
                              "status": "completed", "result": {"count": 3}}} for key in ("first", "second")}
    results["first"]["validation_results"] = [{"type": "outcome", "validation_origin": "controller",
                                              "expected": actions[0]["expected_outcomes"][0],
                                              "observed": 3, "passed": True}]
    progress = execution_progress(graph, results, {k: {"status": "completed"} for k in results})
    assert progress["steps"]["first"]["state"] == "checked"
    assert progress["requirements"]["c1"]["unresolved"] == ["second"]
    assert outcome_summary(graph, "completed", progress)["unobserved_requirements"] == ["c1"]
