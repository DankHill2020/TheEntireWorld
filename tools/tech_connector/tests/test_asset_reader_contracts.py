"""Independent scalar and persisted asset observations, offline."""
import json
import sys
from types import SimpleNamespace

import pytest

from tech_connector.services import action_execution_engine as engine
from tech_connector.services.execution_progress import _registry_checks_match
from tech_connector.services.prompt.prompt_dispatch_service import _direct_observations
from tech_connector.services.submission_recovery import reconcile


def actions(host, operation, **params):
    return _direct_observations([{"type": "execute_dcc", "id": "edit",
        "args": {"host": host, "operation": operation, "params": params}}], "Edit asset")


def passes(query, payload):
    supervised = engine.SupervisedActionResult(query["id"], "query_dcc",
        expected_outcomes=query["expected_outcomes"])
    results = engine.ActionExecutionEngine._validate_expected_outcomes(
        query, {"ok": True, "result": payload}, supervised)
    return bool(results) and all(row["passed"] for row in results)


@pytest.mark.parametrize("kind,text,value", [
    ("bool", "False", False), ("float", "0.375000", 0.375),
    ("int32", "45", 45), ("FName", "True", "True")])
def test_reflection_reader(monkeypatch, kind, text, value):
    from unreal_tools.assets import inspect_reflected

    def inspect(path, names):
        assert names == ["Setting"]
        return json.dumps({"ok": True, "asset_path": path, "properties": [
            {"name": names[0], "type": kind, "value": text}]})

    library = SimpleNamespace(inspect_reflected_asset=inspect)
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace(AIStudioBridgeLibrary=library))
    edit, query = actions("unreal", "asset.set_reflected_property",
        asset_path="/Game/Test", property_name="Setting", value=value)
    assert engine._matches_registered_inspection(query, edit, evidence_only=True)
    assert _registry_checks_match(query, edit)
    observed = json.loads(inspect_reflected(**query["args"]["params"]))
    assert passes(query, observed)
    assert not passes(query, dict(observed, asset_path="/Game/Other"))
    row = observed["properties"][0]
    assert row["value"] == text
    assert not passes(query, dict(observed, properties=[dict(row, name="Other")]))
    assert not passes(query, dict(observed, properties=[dict(row, typed_value="wrong")]))
    query["args"]["params"]["property_names"].append("Other")
    assert not engine._matches_registered_inspection(query, edit, evidence_only=True)


def test_unsupported_scalars():
    from unreal_tools.assets import _reflection_scalar
    for pair in [("bool", "0"), ("float", "1e998"), ("FVector", "1"), ("float", "nan")]:
        assert _reflection_scalar(*pair) is None
    assert len(actions("unreal", "asset.set_reflected_property",
        asset_path="/Game/Test", property_name="Setting", value=None)) == 1


def test_asset_family_bindings():
    from tech_connector.services.engine_editor_operation_service import editor_operation_registry

    catalog = editor_operation_registry()
    families = [name for name, op in catalog.items()
                if (op.inspection or {}).get("operation") == "editor.inspect_asset_reflection"]
    assert len(families) >= 29
    for name in families:
        creation = name.startswith("editor.create_")
        fields = {"settings": {"gain": -1, "active": False}}
        params = (dict(type_id="tc.example", name="Fixture", properties=fields) if creation
                  else dict(asset_id="target", values=fields))
        if name == "editor.set_retarget_root_settings":
            params = dict(asset_id="target", values_to_set=fields)
            fields = {"root_settings":fields}
        edit, reader = actions("tech_connector", name, **params)
        assert engine._matches_registered_inspection(reader, edit, evidence_only=True), name
        assert _registry_checks_match(reader, edit), name
        observation = dict(type_id="tc.example", name="Fixture", asset_id="target", properties=fields)
        assert passes(reader, observation), name
        incomplete = {"settings":{"gain":-1}}
        if name == "editor.set_retarget_root_settings":
            incomplete = {"root_settings":incomplete}
        assert not passes(reader, dict(observation, properties=incomplete)), name
        reader["args"]["params"]["asset_id"] = "unrelated"
        assert not engine._matches_registered_inspection(reader, edit, evidence_only=True), name


def test_created_asset_recovery(tmp_path, monkeypatch):
    from tech_connector.models import constants
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    root = str(tmp_path)
    steps = actions("tech_connector", "editor.create_audio_production_asset",
                    type_id="tc.audio_submix", name="Balcony", properties={"gain_db": -6})
    graph = {"host_session_snapshot": {"host": "tech_connector", "project_dir": root},
             "actions": steps}
    context = engine.ExecutionContext(project_root=root, approved=True,
                                      policy={"submission_id": "create"})
    first = engine.ActionExecutionEngine().execute_plan(graph, context)
    assert first["acceptance"]["verified"], str(first.get("errors")) + str(first["acceptance"])[:550]
    restored = reconcile(engine.ActionExecutionEngine(), graph, context, "create")
    assert restored["status"] == "postconditions_observed", restored
    assert restored["writes_dispatched"] == 0
    assert len(list(tmp_path.rglob("*.tcasset"))) == 1
    asset_id = first["results"]["edit"]["raw_result"]["result"]["asset_id"]
    open_editor_api(root).update_audio_production_asset(asset_id, {"gain_db": -2})
    assert reconcile(engine.ActionExecutionEngine(), graph, context, "create")["status"] == "reconciliation_required"


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("after_ack", [False, True])
def test_interrupt_creation(tmp_path, monkeypatch, after_ack, strict):
    from tech_connector.models import constants
    from tech_connector.services.execution_journal import ExecutionJournal

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    root = str(tmp_path)
    steps = actions("tech_connector", "editor.create_audio_production_asset",
                    type_id="tc.audio_submix", name="Stage", properties={"gain_db": -4})
    graph = {"host_session_snapshot": {"host": "tech_connector", "project_dir": root},
             "actions": steps}
    context = engine.ExecutionContext(project_root=root, approved=True,
                                      policy={"submission_id": "interrupted", "require_recoverable_writes":strict})
    original = ExecutionJournal.checkpoint

    def checkpoint(self, position, action, state, **kwargs):
        if state == "acknowledged":
            if after_ack:
                original(self, position, action, state, **kwargs)
            raise KeyboardInterrupt()
        original(self, position, action, state, **kwargs)

    monkeypatch.setattr(ExecutionJournal, "checkpoint", checkpoint)
    with pytest.raises(KeyboardInterrupt):
        engine.ActionExecutionEngine().execute_plan(graph, context)
    restored = reconcile(engine.ActionExecutionEngine(), graph, context, "interrupted")
    assert restored["status"] == ("postconditions_observed" if after_ack or strict else "reconciliation_required")
    assert restored["writes_dispatched"] == 0 and not restored["replay_authorized"]
    assert len(list(tmp_path.rglob("*.tcasset"))) == 1


def test_reopen_audio_asset(tmp_path, monkeypatch):
    from tech_connector.models import constants
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    root = str(tmp_path)
    params = dict(type_id="tc.audio_submix", name="Hall", properties={"gain_db": -6})
    item = open_editor_api(root).create_audio_production_asset(**params)
    edit, reader = actions("tech_connector", "editor.create_audio_production_asset", **params)
    assert _registry_checks_match(reader, edit)
    observed = open_editor_api(root).inspect_asset_reflection(item.asset_id)
    assert passes(reader, observed), (reader, observed)
    assert not passes(reader, dict(observed, name="Other"))
    assert not passes(reader, dict(observed, properties={}))
    steps = actions("tech_connector", "editor.update_audio_production_asset",
                    asset_id=item.asset_id, values={"gain_db": -3})
    graph = {"host_session_snapshot": {"host": "tech_connector", "project_dir": root},
             "actions": steps}
    context = engine.ExecutionContext(project_root=root, approved=True,
        policy={"submission_id": "audio", "require_recoverable_writes": True})
    first = engine.ActionExecutionEngine().execute_plan(graph, context)
    assert first["acceptance"]["verified"], first
    assert reconcile(engine.ActionExecutionEngine(), graph, context, "audio")["status"] == "postconditions_observed"
    open_editor_api(root).update_audio_production_asset(item.asset_id, {"gain_db": -9})
    assert reconcile(engine.ActionExecutionEngine(), graph, context, "audio")["status"] == "reconciliation_required"
    assert open_editor_api(root).properties(item.asset_id)["gain_db"] == -9

