"""Offline effect verification at real project storage boundaries."""
import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.engine_editor_operation_service import _DOCUMENT_FACTORIES
from tech_connector.services.execution_journal import ExecutionJournal
from tech_connector.services.prompt.prompt_dispatch_service import _direct_observations
from tech_connector.services.submission_recovery import reconcile


def plan(root, family, **kwargs):
    action = {"type": "execute_dcc", "id": "author", "args": {"host": "tech_connector",
              "operation": "editor.create_" + family, "params": {"name": "River Bank", **kwargs}}}
    return {"host_session_snapshot": {"host": "tech_connector", "project_dir": root},
            "actions": _direct_observations([action], "Author asset")}


@pytest.mark.parametrize("operation", ["render.submit", "usd.export"])
def test_side_effect_requires_approval(operation):
    assert registered_dcc_operation("houdini", operation).mutates_project


@pytest.mark.parametrize("family", sorted(_DOCUMENT_FACTORIES))
def test_default_document(tmp_path, monkeypatch, family):
    from tech_connector.models import constants
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    root = str(tmp_path)
    kwargs = {}
    if family in {"control_rig", "pose_asset", "physics_asset", "groom_binding"}:
        api = open_editor_api(root)
        skeleton = api.create_skeleton("Biped", bones=[{"name": "root"}])
        kwargs["skeleton_id"] = skeleton.asset_id
        if family == "pose_asset":
            kwargs["bones"] = {"root": {"rotation": [0, 15, 0]}}
        if family == "groom_binding":
            hair = api.create_asset("tc.groom", "Hair")
            mesh = api.create_skeletal_mesh_asset("BipedMesh", skeleton_id=skeleton.asset_id)
            kwargs = dict(groom_id=hair.asset_id, target_skeletal_mesh_id=mesh.asset_id)
    elif family == "skeleton":
        kwargs["bones"] = [{"name": "root"}]
    elif family == "enum":
        kwargs["entries"] = ["Low", "High"]
    graph = plan(root, family, **kwargs)
    context = engine.ExecutionContext(project_root=root, approved=True,
        policy={"submission_id": "create", "require_recoverable_writes": True})
    first = engine.ActionExecutionEngine().execute_plan(graph, context)
    assert first["acceptance"]["verified"], (str(first.get("errors")) + str(first["acceptance"]) +
        str(first.get("action_statuses")) + str(first.get("validation", {}).get("errors")))[:900]
    assert reconcile(engine.ActionExecutionEngine(), graph, context, "create")["status"] == "postconditions_observed"


def test_strict_create_never_adopts_existing_document(tmp_path, monkeypatch):
    from tech_connector.models import constants
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    root = str(tmp_path)
    graph = plan(root, "animation_clip", duration_seconds=2.5, loop=False)
    api = open_editor_api(root)
    original = api.create_animation_clip("River Bank", duration_seconds=2.5, loop=False)
    context = engine.ExecutionContext(project_root=root, approved=True,
        policy={"submission_id":"already","require_recoverable_writes":True})
    result = engine.ActionExecutionEngine().execute_plan(graph, context)
    assert not result["acceptance"]["verified"]
    restored = reconcile(engine.ActionExecutionEngine(), graph, context, "already")
    assert restored["steps"]["author"]["state"] == "not_dispatched"
    assert api.database.list_assets()[0].asset_id == original.asset_id


def test_lost_reply(tmp_path, monkeypatch):
    from tech_connector.models import constants
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    root = str(tmp_path)
    graph = plan(root, "animation_clip", duration_seconds=2.5, loop=False)
    context = engine.ExecutionContext(project_root=root, approved=True,
        policy={"submission_id": "lost", "require_recoverable_writes": True})
    original = ExecutionJournal.checkpoint

    def interrupt(self, position, action, state, **kwargs):
        if state == "acknowledged":
            raise KeyboardInterrupt()
        original(self, position, action, state, **kwargs)

    monkeypatch.setattr(ExecutionJournal, "checkpoint", interrupt)
    with pytest.raises(KeyboardInterrupt):
        engine.ActionExecutionEngine().execute_plan(graph, context)
    report = reconcile(engine.ActionExecutionEngine(), graph, context, "lost")
    assert report["status"] == "postconditions_observed", report
    assert not report["writes_dispatched"] and not report["replay_authorized"]
    api = open_editor_api(root)
    record, = api.database.list_assets()
    api.set_properties(record.asset_id, {"duration_seconds": 1.25})
    assert reconcile(engine.ActionExecutionEngine(), graph, context, "lost")["status"] == "reconciliation_required"
    assert api.properties(record.asset_id)["duration_seconds"] == 1.25

