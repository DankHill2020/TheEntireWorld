"""Offline restart and transport contracts, with no external applications or models."""
from types import SimpleNamespace

import pytest

from tech_connector.services import action_execution_engine as engine
from tech_connector.services.execution_journal import ExecutionJournal
from tech_connector.services.submission_recovery import reconcile
from tech_connector.services.execution_contracts import operation_coverage


def test_garden_fresh_database_inspection_after_restart(tmp_path, monkeypatch):
    from tech_connector.models import constants
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.services.prompt.prompt_dispatch_service import _direct_observations

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    root = str(tmp_path)
    item = open_editor_api(root).create_asset("tc.material", "Inspected", properties={"roughness":0.3})
    edit = {"type":"execute_dcc", "id":"update",
            "args":{"host":"tech_connector","operation":"editor.set_properties",
                    "params":{"asset_id":item.asset_id,"values":{"roughness":0.42}}}}
    graph = {"host_session_snapshot":{"host":"tech_connector","project_dir":root},
             "actions":_direct_observations([edit], "Edit properties")}
    context = engine.ExecutionContext(project_root=root, approved=True,
        policy={"submission_id":"material", "require_recoverable_writes":True})
    rejected = engine.ActionExecutionEngine().execute_plan(dict(graph, actions=[edit]), context)
    assert rejected["status"] == "rejected"
    assert open_editor_api(root).properties(item.asset_id)["roughness"] == 0.3
    first = engine.ActionExecutionEngine().execute_plan(graph, context)
    assert first["acceptance"]["verified"], first
    result = reconcile(engine.ActionExecutionEngine(), graph, context, "material")
    assert result["status"] == "postconditions_observed", result
    open_editor_api(root).set_properties(item.asset_id, {"roughness":0.7})
    changed = reconcile(engine.ActionExecutionEngine(), graph, context, "material")
    assert changed["status"] == "reconciliation_required"
    assert open_editor_api(root).properties(item.asset_id)["roughness"] == 0.7


def test_expiry_never_reauthorizes_writes(tmp_path, monkeypatch):
    from tech_connector.models import constants
    from tech_connector.services import execution_journal
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    graph = {"actions":[{"id":"edit"}]}
    for key, state in [("done","completed"), ("pending","reconciliation_required")]:
        journal = ExecutionJournal(key, "first")
        assert journal.claim(graph, "root") is None
        journal.checkpoint(1, graph["actions"][0], "acknowledged")
        journal.finish(state)
    future = execution_journal.time.time() + 31 * 86400
    monkeypatch.setattr(execution_journal, "time", SimpleNamespace(time=lambda:future))
    assert ExecutionJournal("other", "later").claim(graph, "root") is None
    duplicate = ExecutionJournal("done", "new").claim(graph, "root")
    assert duplicate["prior_state"] == "archived" and duplicate["steps"] == []
    interrupted = ExecutionJournal("pending", "new").claim(graph, "root")
    assert interrupted["steps"] == [{"position":1, "state":"acknowledged"}]


def test_caller_readback_is_bound_to_the_original_target():
    from tech_connector.services.submission_recovery import approved_readbacks
    writer = {"host":"tech_connector","operation":"editor.set_motion_matching_database_property",
              "params":{"asset_id":"one","property_name":"sample_rate","value":24}}
    reader = {"host":"tech_connector","operation":"editor.properties","params":{"asset_id":"one"}}
    checks = [{"path":"result.sample_rate","equals":24}]
    graph = {"actions":[{"type":"execute_dcc","id":"edit","args":writer},
                        {"type":"query_dcc","id":"inspect","args":reader,"depends_on":["edit"],
                         "expected_outcomes":checks}]}
    contract = {"edit":{"reader":"inspect","write_args":writer,"read_args":reader,
                        "target_fields":{"asset_id":"asset_id"},"expected_outcomes":checks}}
    with pytest.raises(ValueError, match="cannot replace"):
        approved_readbacks(graph, contract)
    writer.update(operation="editor.set_material_instance_overrides",
                  params={"asset_id":"one","overrides":{"roughness":0.4}})
    checks[0] = {"path":"result.overrides.roughness","equals":0.4}
    assert approved_readbacks(graph, contract) == {"edit":"inspect"}
    reader["params"]["asset_id"] = "two"
    with pytest.raises(ValueError, match="target"):
        approved_readbacks(graph, contract)


def test_multiple_nested_targets_require_all_readbacks():
    from tech_connector.services.submission_recovery import approved_readbacks, require_recoverable
    from tech_connector.services.execution_progress import outcome_summary
    writer = {"host":"maya","operation":"tool.call","params":{"args":["body","jacket"]}}
    graph = {"actions":[{"type":"execute_dcc","id":"edit","args":writer,"requires_approval":True}],
             "host_session_snapshot":{"host":"maya","pid":100},"dcc_session_ports":{"maya":7500}}
    contracts = {"edit":[]}
    for i, mesh in enumerate(writer["params"]["args"]):
        reader = {"host":"maya","operation":"rigging.inspect_skin","params":{"mesh_name":mesh}}
        checks = [{"path":"result.influence_count","equals":4}]
        graph["actions"].append({"type":"query_dcc","id":mesh,"args":reader,"depends_on":["edit"],
                                 "expected_outcomes":checks})
        contracts["edit"].append({"reader":mesh,"write_args":writer,"read_args":reader,
                                  "target_fields":{f"args.{i}":"mesh_name"},"expected_outcomes":checks})
    graph["_approved_readbacks"] = approved_readbacks(graph, contracts)
    require_recoverable(graph, "job", None)
    progress = {"steps":{"edit":{"state":"completed"},"body":{"state":"checked"},"jacket":{"state":"completed"}}}
    assert outcome_summary(graph, "completed", progress)["state"] == "unverified"
    progress["steps"]["jacket"]["state"] = "checked"
    assert outcome_summary(graph, "completed", progress)["state"] == "checks_passed"
    checks[0]["path"] = "result.ok"
    with pytest.raises(ValueError):
        approved_readbacks(graph, contracts)
    checks[0]["path"] = "result.influence_count"
    reader["params"]["mesh_name"] = "body"
    with pytest.raises(ValueError, match="target"):
        approved_readbacks(graph, contracts)
    graph["actions"].pop()
    with pytest.raises(ValueError, match="reader"):
        require_recoverable(graph, "job", None)


def test_generated_maya_contracts_use_actual_parameters():
    from tech_connector.game_engine.integration.dcc_operation_service import (
        maya_operation_code, validate_dcc_operation_arguments)
    assert not validate_dcc_operation_arguments("maya", "rigging.create_rig", {"root_joint":"|character|root"})
    assert validate_dcc_operation_arguments("maya", "rigging.create_rig", {"character_name":"character"})
    compile(maya_operation_code("rigging.create_rig", {"root_joint":"root"}), "<generated>", "exec")


def test_dispatch_surfaces_are_classified():
    rows = operation_coverage()["operations"]
    assert not [row for row in rows if row["wrapper"] in ("unresolved", "mismatch")]
    for row in rows:
        if row["wrapper"] == "manual_handoff":
            assert row["recovery"] == "manual_handoff"


def test_interrupted_receipts_never_authorize_another_write(tmp_path, monkeypatch):
    from tech_connector.models import constants
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    for row in operation_coverage()["operations"]:
        if row["verification"] == "read":
            continue
        key = row["host"] + "/" + row["operation"]
        journal = ExecutionJournal(key, "first")
        graph = {"actions":[{"id":"a","args":{"host":row["host"], "operation":row["operation"]}}]}
        assert journal.claim(graph, str(tmp_path)) is None
        journal.checkpoint(1, graph["actions"][0], "dispatch_pending")
        restarted = ExecutionJournal(key, "second")
        assert restarted.inspect(graph, str(tmp_path))["positions"] == {1:"dispatch_pending"}
        assert restarted.claim(graph, str(tmp_path))["prior_execution_id"] == "first"


@pytest.mark.parametrize("change", ["none","target","session","different_value","expectation","unknown"])
def test_reconcile_only_the_original_reader(change, tmp_path, monkeypatch):
    from tech_connector.models import constants
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    writer = {"host":"unreal","operation":"material.create_parameterized_pbr",
              "params":{"asset_path":"/Game/Temporary/M_Surface","roughness":0.6}}
    reader = {"host":"unreal","operation":"material.inspect","params":{"asset_path":"/Game/Temporary/M_Surface"}}
    checks = [{"path":"result.parameter_defaults.Roughness","approx":0.6},
              {"path":"result.parameter_defaults.Metallic","approx":0.0},
              {"path":"result.parameter_defaults.BaseColor","approx":[0.18,0.35,0.8,1.0],"normalize_expected":"rgba"}]
    graph = {"dcc_session_ports":{"unreal":1234},"host_session_snapshot":{"host":"unreal","pid":42},
             "actions":[{"id":"surface","type":"execute_dcc","args":writer},
                        {"id":"read","type":"query_dcc","depends_on":["surface"],"args":reader,
                         "expected_outcomes":checks}]}
    session = {"ok":True,"port":1234,"pid":42}
    dispatched = []
    def send(action, context, **kwargs):
        dispatched.append(action["id"])
        if action["id"] == "surface":
            raise RuntimeError("Transport interrupted")
        return engine._synchronous_dcc_receipt("unreal","material.inspect",
            {"parameter_defaults":{"Roughness":0.2 if change=="different_value" else 0.6,
                                   "Metallic":0.0,"BaseColor":[0.18,0.35,0.8,1.0]}},
            mutating=False, session_port=1234)
    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    context = engine.ExecutionContext(approved=True, policy={"submission_id":"job"},
        services={"host_mcp_facade_factory":lambda _:SimpleNamespace(sessions=lambda:{"sessions":[session]})})
    report = engine.ActionExecutionEngine().execute_plan(graph, context)
    assert dispatched.count("surface") == 1, report
    dispatched.clear()
    if change=="target":
        writer["params"]["asset_path"] = "/Game/Other"
    if change=="session":
        session["pid"] += 1
    if change=="expectation":
        checks[0]["approx"] = 0.2
    recovered = reconcile(engine.ActionExecutionEngine(), graph, context, "unknown" if change=="unknown" else "job")
    assert not recovered["replay_authorized"] and not recovered["verified"]
    assert dispatched == (["read"] if change in ("none","different_value") else []), recovered
    assert (recovered["status"]=="postconditions_observed") == (change=="none"), recovered



def test_delegated_wrapper_signature_does_not_authorize_dispatch():
    from tech_connector.services.execution_contracts import describe_operation_contract

    info = describe_operation_contract("substance_painter", "material.apply")
    assert info["wrapper_contract"] == {"status": "manual_handoff", "findings": [], "executable": False}
    assert not info["reviewed_state_options"]
    row = next(entry for entry in operation_coverage("substance_painter")["operations"]
               if entry["operation"] == "material.apply")
    assert row["recovery"] == "manual_handoff"
