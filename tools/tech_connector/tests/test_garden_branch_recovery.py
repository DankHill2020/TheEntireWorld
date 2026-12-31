"""Recovery must reuse verified Garden edits while rechecking the current branch."""
from __future__ import annotations

import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.branch_recovery import BranchRecovery
from tech_connector.services.execution_conditions import review_conditions
from tech_connector.services.prompt.prompt_dispatch_service import _direct_observations
from tech_connector.services.state_inspection import pin_assets
from tech_connector.services.submission_recovery import reconcile


def _plan(root, panel, trim, *, alternative):
    def pair(key, target, value):
        edit = {"id": key, "type": "execute_dcc", "args": {
            "host": "tech_connector", "operation": "editor.set_properties",
            "params": {"asset_id": target, "values": {"roughness": value}}}}
        writer, reader = _direct_observations([edit], "")
        reader["id"] = key + "_check"
        return writer, reader

    prefix, panel_check = pair("prefix", panel, 0.5)
    finish, trim_check = pair("finish", trim, 0.7 if alternative else 0.2)
    guard = {"id": "guard", "type": "query_dcc", "depends_on": ["prefix_check"], "args": {
        "host": "tech_connector", "operation": "editor.properties", "params": {"asset_id": trim}}}
    finish.update(depends_on=["guard"], conditional_on="guard",
                  condition_kind="unless" if alternative else "if")
    graph = {
        "goal": "Finish the panel and apply the suitable trim finish",
        "host_session_snapshot": {"host": "tech_connector", "project_dir": root},
        "actions": [prefix, panel_check, guard, finish, trim_check],
    }
    pin_assets(graph, root)
    review = review_conditions(graph, {"finish": "result.eligible"}, project_root=root,
                               identities={"guard": {"owner": "asset_id"}})
    context = engine.ExecutionContext(
        project_root=root, approved=True, services={"condition_review": review},
        policy={"submission_id": "alternative" if alternative else "original",
                "original_prompt": graph["goal"], "require_recoverable_writes": True,
                "reviewed_asset_versions": dict(graph["reviewed_asset_versions"])})
    return graph, context


@pytest.fixture
def interrupted(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    root = str(tmp_path)
    api = open_editor_api(root)
    panel = api.create_asset("tc.material", "Panel", properties={"roughness": 0.4}).asset_id
    trim = api.create_asset("tc.material", "Trim", properties={"roughness": 0.3}).asset_id
    api.set_properties(trim, {"owner": trim, "eligible": False})
    writes = []
    dispatch = engine._dispatch_editor_operation

    def record(context, host, operation, params, **kwargs):
        if operation == "editor.set_properties":
            writes.append((params["asset_id"], params["values"]["roughness"]))
        return dispatch(context, host, operation, params, **kwargs)

    monkeypatch.setattr(engine, "_dispatch_editor_operation", record)
    graph, context = _plan(root, panel, trim, alternative=False)
    report = engine.ActionExecutionEngine().execute_plan(graph, context)
    assert writes == [(panel, 0.5)], report["validation"]["errors"]
    assert report["results"]["finish"]["raw_result"]["status"] == "condition_not_satisfied"
    assert open_editor_api(root).properties(panel)["roughness"] == 0.5
    assert open_editor_api(root).properties(trim)["roughness"] == 0.3
    audit = reconcile(engine.ActionExecutionEngine(), graph, context, "original")
    assert audit["steps"]["prefix"]["state"] == "postconditions_observed", audit
    assert audit["steps"]["finish"]["state"] == "not_dispatched", audit
    return root, panel, trim, graph, context, writes


@pytest.mark.parametrize("drift", [False, True])
def test_reviewed_alternative_rechecks_panel_and_only_edits_trim(interrupted, drift):
    root, panel, trim, previous, old_context, writes = interrupted
    if drift:
        # A fresh pin for the child must not legitimize changes since the first edit.
        open_editor_api(root).set_properties(panel, {"roughness": 0.9})
    graph, context = _plan(root, panel, trim, alternative=True)
    context.services["branch_recovery"] = BranchRecovery(
        previous, old_context.policy, old_context.services["condition_review"])
    report = engine.ActionExecutionEngine().execute_plan(graph, context)
    fresh = open_editor_api(root)
    if drift:
        assert not report["acceptance"]["verified"]
        assert writes == [(panel, 0.5)]
        assert fresh.properties(panel)["roughness"] == 0.9
        assert fresh.properties(trim)["roughness"] == 0.3
    else:
        assert report["acceptance"]["verified"], report
        assert report["branch_recovery"]["retained"] == ["prefix"]
        assert writes == [(panel, 0.5), (trim, 0.7)]
        assert fresh.properties(panel)["roughness"] == 0.5
        assert fresh.properties(trim)["roughness"] == 0.7
