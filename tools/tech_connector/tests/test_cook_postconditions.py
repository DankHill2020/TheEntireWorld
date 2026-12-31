"""Offline product integrity and restart tests using isolated project storage."""
import pytest

from tech_connector.game_engine.assets.cooked_readback import COOK_KEYS
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.execution_journal import ExecutionJournal
from tech_connector.services.prompt.prompt_dispatch_service import _direct_observations
from tech_connector.services.submission_recovery import reconcile, require_recoverable


def plan(root, family, **params):
    action = {"type":"execute_dcc","id":"cook","requires_approval":True,
              "args":{"host":"tech_connector","operation":"editor.cook_"+family,"params":params}}
    return {"host_session_snapshot":{"host":"tech_connector","project_dir":root},
            "actions":_direct_observations([action], "Cook requested variant")}


@pytest.mark.parametrize("family", sorted(COOK_KEYS))
def test_variant_contract(family, tmp_path):
    graph = plan(str(tmp_path), family, asset_id="source")
    require_recoverable(graph, "check", str(tmp_path))
    write, read = graph["actions"]
    assert read["args"]["params"]["family"] == family
    read["args"]["params"]["quality"] = "unrequested"
    with pytest.raises(ValueError, match="reader"):
        require_recoverable(graph, "check", str(tmp_path))


@pytest.mark.parametrize("family", ["character_asset", "animation_asset", "audio_production_asset", "material"])
def test_real_cook(tmp_path, monkeypatch, family):
    from tech_connector.models import constants
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    root = str(tmp_path)
    api = open_editor_api(root)
    asset = {"character_asset":lambda:api.create_skeleton("Body",bones=[{"name":"root"}]),
             "animation_asset":lambda:api.create_animation_clip("Idle",duration_seconds=1.0),
             "audio_production_asset":lambda:api.create_audio_production_asset("tc.audio_submix","Hall",properties={"sends":[{"target":"room","level":0.4}]}),
             "material":lambda:api.create_asset("tc.material","Surface")}[family]()
    dependency = api.create_asset("tc.data","Lookup")
    api.database.set_dependencies(asset.asset_id, [(dependency.asset_id,"source")])
    graph = plan(root, family, asset_id=asset.asset_id)
    context = engine.ExecutionContext(project_root=root,approved=True,
        policy={"submission_id":"product","require_recoverable_writes":True})
    original = ExecutionJournal.checkpoint
    def interrupt(self, position, action, state, **kwargs):
        if state == "acknowledged":
            raise KeyboardInterrupt()
        original(self,position,action,state,**kwargs)
    monkeypatch.setattr(ExecutionJournal,"checkpoint",interrupt)
    with pytest.raises(KeyboardInterrupt):
        engine.ActionExecutionEngine().execute_plan(graph,context)
    def inspect():
        report = reconcile(engine.ActionExecutionEngine(), graph, context, "product")
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        return report["status"]
    assert inspect() == "postconditions_observed"
    artifact, = api.database.derived_artifacts(asset.asset_id)
    with pytest.raises(ValueError):
        api.inspect_cooked_product(asset.asset_id, family, "mobile", "high")
    data = artifact.path.read_bytes()
    artifact.path.write_bytes(b"X"+data[1:] if data[:1] != b"X" else b"Y"+data[1:])
    assert inspect() == "reconciliation_required"
    artifact.path.write_bytes(data)
    upstream = api.database.asset(dependency.asset_id).source_path
    previous = upstream.read_bytes()
    upstream.write_bytes(previous+b" ")
    assert inspect() == "reconciliation_required"
    upstream.write_bytes(previous)
    assert inspect() == "postconditions_observed"
    source = api.database.asset(asset.asset_id).source_path
    source.write_bytes(source.read_bytes()+b" ")
    assert inspect() == "reconciliation_required"

