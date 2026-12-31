"""Native Garden and port-bound bridge inspections share the same evidence gate."""
from contextlib import closing
import sqlite3
from types import SimpleNamespace

import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.services import host_mcp_facade_service
from tech_connector.services.prompt import prompt_context_request_service as reads


def _request(target="editor.project_snapshot", **fields):
    return {"kind": "dcc_registered_inspection", "target": target, "host": "tech_connector",
            "params": {}, **fields}


def _read(root, request=None, **kwargs):
    values = reads.read_registered_inspection_context(
        [request or _request()], facts={"project_root": root}, **kwargs)
    return next(iter(values.values()))


def _candidate(value):
    return {"kind": "dcc_registered_inspection", "source": "live_registered_inspection", "value": value}


def test_empty_native_project_read_reuses_only_controller_evidence(tmp_path, monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner

    def no_bridge(*args, **kwargs):
        pytest.fail("Native editor reads must not require an external session")

    monkeypatch.setattr(host_mcp_facade_service, "HostMcpFacade", no_bridge)
    facts = {"host_hint": "tech_connector", "project_root": str(tmp_path), "_context_read_metrics": {}}
    request = _request()
    expanded = planner.expand_prompt_context_candidates([], [request], prompt="Inspect project", facts=facts)
    assert reads.planning_inspections_completed([request], expanded)
    value = next(row["value"] for row in expanded if row["kind"] == request["kind"])
    assert value["result"]["asset_count"] == 0
    assert value["session_port"] is None and not value["execution_permission"]
    reads.read_registered_inspection_context([request], facts=facts, candidates=expanded)
    metrics = facts["_context_read_metrics"]
    assert metrics["registered_inspection_native_reads"] == metrics["registered_inspection_reused_reads"] == 1
    snapshots = reads.inspection_context_snapshots(expanded)
    assert reads.validate_inspection_snapshots(snapshots, project_root=tmp_path)["ok"]
    assert not reads.validate_inspection_snapshots(snapshots)["ok"]
    assert not list(tmp_path.iterdir())


def test_native_index_snapshot_observes_dependencies_and_detects_changed_state(tmp_path):
    path = tmp_path / ".tech_connector" / "assets.sqlite3"
    index = AssetDatabase(path)
    source = tmp_path / "sample.txt"
    source.write_text("original")
    first = index.register_asset(source, "text")
    second = tmp_path / "dependent.txt"
    second.write_text("dependent")
    index.register_asset(second, "text", dependencies=[(first.asset_id, "mesh")])
    files = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    evidence = _read(tmp_path)
    assert evidence["ok"], evidence["error"]
    assert evidence["result"]["asset_count"] == 2
    assert any(row["dependencies"] == [{"asset_id": first.asset_id, "kind": "mesh"}]
               for row in evidence["result"]["assets"])
    snapshots = reads.inspection_context_snapshots([_candidate(evidence)])
    assert reads.validate_inspection_snapshots(snapshots, project_root=tmp_path)["ok"]
    assert files == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    with closing(sqlite3.connect(path)) as writer:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("UPDATE assets SET revision=revision+1")
        writer.commit()
        assert not reads.validate_inspection_snapshots(snapshots, project_root=tmp_path)["ok"]
        assert _read(tmp_path)["result"]["assets"][0]["revision"] == evidence["result"]["assets"][0]["revision"] + 1


def test_catalog_observer_identity_is_project_specific_and_tampering_fails(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    request = _request("editor.available_game_quality_profiles")
    value = _read(tmp_path, request)
    assert value["ok"] and value["result"]
    candidates = [_candidate(value)]
    snapshots = reads.inspection_context_snapshots(candidates)
    observed = _read(other, request, candidates=candidates)
    assert observed["result"] == value["result"]
    assert observed["result_fingerprint"] != value["result_fingerprint"]
    assert not reads.validate_inspection_snapshots(snapshots, project_root=other)["ok"]
    for update in ({"session_port": 9147}, {"operation": "editor.project_snapshot"},
                   {"project_fingerprint": observed["project_fingerprint"]}, {"result": []}):
        with pytest.raises(ValueError, match="changed after capture"):
            reads.inspection_context_snapshots([_candidate({**value, **update})])


@pytest.mark.parametrize("request_data", [
    _request(session_port=1422),
    _request(params={"project_root": ".."}),
    _request("editor.create_level_actor"),
    _request("editor.fake_observer"),
    _request("editor.inspect_level_runtime_replay"),
    _request("editor.properties", params={"asset_id": {"from_action": "planned_2"}}),
])
def test_native_reads_reject_mutations_unsafe_reads_and_unbound_inputs(tmp_path, request_data):
    result = _read(tmp_path, request_data)
    assert not result["ok"] and not result["read_completed"] and result["error"]
    assert "result_fingerprint" not in result
    assert not list(tmp_path.iterdir())


def test_unindexed_or_missing_project_cannot_report_empty_inventory(tmp_path):
    (tmp_path / "unknown.asset").write_text("data")
    for root in (None, tmp_path / "missing", tmp_path):
        result = _read(root)
        assert not result["read_completed"] and "result" not in result
    assert not _read(tmp_path, budget_seconds=0)["read_completed"]
    assert not (tmp_path / ".tech_connector").exists()


def test_external_read_still_uses_read_only_bridge_and_rechecks_same_port(tmp_path, monkeypatch):
    calls = []

    def inspect(operation, params, *, approved, timeout):
        calls.append((operation, approved))
        return {"ok": True, "session_port": 24521, "result": {"dependencies": []}}

    def bridge(host, environment):
        assert host == "blender" and set(environment.values()) == {"0"}
        return SimpleNamespace(select_session=lambda port: {"ok": port == 24521}, run_operation=inspect)

    monkeypatch.setattr(host_mcp_facade_service, "HostMcpFacade", bridge)
    request = _request("scene.inspect_dependencies", host="blender", session_port=24521)
    evidence = _read(tmp_path, request)
    assert evidence["ok"], evidence["error"]
    assert evidence["session_port"] == 24521 and "project_fingerprint" not in evidence
    snapshots = reads.inspection_context_snapshots([_candidate(evidence)])
    assert reads.validate_inspection_snapshots(snapshots)["ok"]
    assert calls == [("scene.inspect_dependencies", False)] * 2


def test_preflight_binds_native_reads_to_executor_workspace(tmp_path, monkeypatch):
    from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext
    snapshots = reads.inspection_context_snapshots([_candidate(_read(tmp_path))])
    seen = []
    validate = reads.validate_inspection_snapshots

    def verify(snapshots, *, project_root=None):
        seen.append(project_root)
        return validate(snapshots, project_root=project_root)

    monkeypatch.setattr(reads, "validate_inspection_snapshots", verify)
    (tmp_path / "new.asset").touch()
    graph = {"goal": "Create material", "dcc_inspection_snapshots": snapshots, "actions": [{
        "id": "create", "type": "execute_dcc", "requires_approval": True, "args": {
            "host": "tech_connector", "operation": "editor.create_material", "params": {"name": "Surface"}}}]}
    result = ActionExecutionEngine().execute_plan(graph, ExecutionContext(project_root=str(tmp_path), approved=True))
    assert seen == [str(tmp_path)]
    assert result["status"] == "preflight_failed" and result["results"] == {}
