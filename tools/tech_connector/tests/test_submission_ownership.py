"""Recovery must preserve ownership and the intent behind a write, even without literal checks."""
from copy import deepcopy

import pytest

from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.execution_journal import ExecutionJournal
from tech_connector.services.submission_recovery import prepare_submission, reconcile


@pytest.fixture
def prepared(tmp_path, monkeypatch, request):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    root = str(tmp_path)
    item = open_editor_api(root).create_asset("tc.material", "Test")
    graph = {"host_session_snapshot":{"host":"tech_connector","project_dir":root},
             "goal":"Cook the selected surface",
             "actions":[{"id":"cook","type":"execute_dcc",
                        "args":{"host":"tech_connector","operation":"editor.cook_material",
                                "params":{"asset_id":item.asset_id}}}]}
    prepared = prepare_submission(graph, project_root=root, submission_id="job")
    assert prepared["ready"], prepared
    context = engine.ExecutionContext(project_root=root, approved=True, policy=prepared["policy"])
    if getattr(request,"param", None):
        context.policy["original_prompt"] = request.param
    report = engine.ActionExecutionEngine().execute_plan(prepared["graph"], context)
    assert report["acceptance"]["verified"], report["outcome"]
    return prepared["graph"], context


@pytest.mark.parametrize("prepared", [None, "Cook the currently active material"], indirect=True)
def test_changed_objective_cannot_reuse_same_receipt(prepared):
    graph, context = prepared
    assert reconcile(engine.ActionExecutionEngine(),graph,context,"job")["status"] == "postconditions_observed"
    context.policy["original_prompt"] += " and publish the result"
    report = reconcile(engine.ActionExecutionEngine(),graph,context,"job")
    assert report["status"] == "scope_mismatch"
    assert not report["steps"] and not report["replay_authorized"]


def test_changed_review_cannot_reuse_same_receipt(prepared):
    graph, context = prepared
    other = deepcopy(graph)
    other["development_part"] = {"project_id":"other","stage_id":"other"}
    assert reconcile(engine.ActionExecutionEngine(),other,context,"job")["status"] == "scope_mismatch"


def test_invalid_readback_is_a_reported_failure(prepared):
    graph, context = prepared
    context.policy["readback_contracts"] = {"cook":{"reader":"unknown"}}
    report = reconcile(engine.ActionExecutionEngine(),graph,context,"job")
    assert report["status"] == "invalid_plan" and report["errors"]
    assert not report["steps"] and not report["writes_dispatched"]


def test_only_active_dispatch_can_change_receipts(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    graph = {"actions":[{"id":"m"}]}
    owner = ExecutionJournal("job", "first")
    duplicate = ExecutionJournal("job", "duplicate")
    assert owner.claim(graph, "root") is None
    owner.checkpoint(1, graph["actions"][0], "dispatch_pending")
    assert duplicate.claim(graph, "root")["prior_execution_id"] == "first"
    with pytest.raises(ValueError):
        duplicate.checkpoint(1, graph["actions"][0], "acknowledged")
    with pytest.raises(ValueError):
        duplicate.original_state({"key":"altered"})
    owner.original_state({"key":"unchanged"})
    owner.finish("reconciliation_required")
    with pytest.raises(ValueError):
        owner.checkpoint(1, graph["actions"][0], "acknowledged")
    with pytest.raises(ValueError):
        owner.finish("completed")
    record = duplicate.inspect(graph,"root")
    assert record["positions"] == {1:"dispatch_pending"}
    assert record["original_state"] == {"key":"unchanged"}
    assert record["prior_state"] == "reconciliation_required"


def test_recovery_disconnected_session_returns_evidence_failure(prepared, monkeypatch):
    graph, context = prepared
    def disconnected(*args):
        raise ConnectionError("session disconnected")
    monkeypatch.setattr(engine.ActionExecutionEngine, "_session_preflight", disconnected)
    result = reconcile(engine.ActionExecutionEngine(), graph, context, "job")
    assert result["status"] == "session_unavailable" and result["errors"]
    assert not result["writes_dispatched"] and not result["replay_authorized"]


def test_recovery_stale_session_during_readback(prepared, monkeypatch):
    graph, context = prepared
    cls = engine.ActionExecutionEngine
    original = cls.execute_plan
    changed = False
    def swap_after_reader(self, probe, local):
        nonlocal changed
        report = original(self,probe,local)
        changed = True
        return report
    monkeypatch.setattr(cls, "execute_plan", swap_after_reader)
    monkeypatch.setattr(cls, "_session_preflight", lambda *args: {"ok":not changed})
    result = reconcile(cls(), graph, context, "job")
    assert changed
    assert result["status"] == "session_changed"
    assert result["steps"]["cook"]["state"] == "needs_inspection"
    assert not result["replay_authorized"]


@pytest.mark.parametrize("prepared", ["Cook the currently active material"], indirect=True)
def test_headless_recovery_uses_callers_intent(prepared, monkeypatch):
    from types import SimpleNamespace
    from tech_connector import api
    graph, context = prepared
    client = object.__new__(api.TechConnectorHeadlessAPI)
    client.settings = {}
    client.project_root = context.project_root
    client._require_unlocked = lambda: SimpleNamespace(tier="offline")
    monkeypatch.setattr(api, "TechConnectorHeadlessAPI", lambda **kw: client)
    assert api.reconcile_submission(graph, submission_id="job")["status"] == "scope_mismatch"
    result = api.reconcile_submission(graph, submission_id="job",
                                      original_prompt=context.policy["original_prompt"])
    assert result["status"] == "postconditions_observed"
    assert not result["replay_authorized"] and not result["writes_dispatched"]


def test_a_different_submission_cannot_write_or_reconcile_an_active_project(prepared, monkeypatch):
    from tech_connector.services.execution_journal import hold_targets

    graph, context = prepared
    other = engine.ExecutionContext(
        project_root=context.project_root, approved=True,
        policy={**context.policy, "submission_id": "parallel"},
    )
    runner = engine.ActionExecutionEngine()
    with hold_targets(graph, context.project_root):
        blocked = runner.execute_plan(graph, other)
        assert blocked["status"] == "blocked" and not blocked["results"]
        assert reconcile(runner, graph, context, "job")["status"] == "target_busy"
    assert ExecutionJournal("parallel", "").inspect(graph, context.project_root) is None
    assert reconcile(runner, graph, context, "job")["status"] == "postconditions_observed"


def test_host_lock_survives_overlapping_processes_and_releases_on_interruption(tmp_path, monkeypatch):
    import os
    from pathlib import Path
    import subprocess
    import sys

    from tech_connector.services.execution_journal import hold_targets
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    root = Path(__file__).resolve().parents[2]
    child = """
import os,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from tech_connector.models import constants
from tech_connector.services.execution_journal import BusyTarget, hold_targets
constants.HISTORY_DIR=Path(sys.argv[2])
try:
    with hold_targets({"actions":[{"type":"execute_dcc","args":{"host":"maya","session_port":2222}}]}, None):
        os._exit(23)
except BusyTarget:
    sys.exit(17)
"""
    def run():
        return subprocess.run([sys.executable, "-I", "-B", "-c", child, str(root), str(tmp_path)],
                              timeout=20, env=dict(os.environ, AI_STUDIO_APP_DIR=str(tmp_path))).returncode

    graph = {"actions": [{"type": "execute_dcc", "args": {"host": "maya", "session_port": 1234}}]}
    with hold_targets(graph, None):
        assert run() == 17
    assert run() == 23
    with hold_targets(graph, None):
        with hold_targets({"actions": [{"type": "execute_dcc", "args": {"host": "blender"}}]}, None):
            pass
