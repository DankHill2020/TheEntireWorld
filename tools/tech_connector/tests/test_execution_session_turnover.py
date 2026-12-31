"""Offline session turnover between the reviewed dispatch and its final evidence."""
from types import SimpleNamespace

import pytest

from tech_connector.services import action_execution_engine as engine


@pytest.mark.parametrize("change", [None, "pid", "session_id", "project_dir", "scene", "disconnected"])
@pytest.mark.parametrize("write", [False, True])
def test_same_port_reuse_does_not_verify_a_different_session(monkeypatch, change, write):
    session = {"ok": True, "port": 7611, "pid": 31, "session_id": "original",
               "project_dir": "Project", "scene": "Draft.blend"}
    actions = []
    if write:
        actions.append({"id": "build", "type": "execute_dcc",
                        "args": {"host": "blender", "operation": "modeling.create_procedural_wall",
                                 "params": {"name": "Panel", "height": 3}}})
    actions.append({"id": "inspect", "type": "query_dcc",
                    "depends_on": ["build"] if write else [],
                    "args": {"host": "blender", "operation": "modeling.inspect_procedural_wall",
                             "params": {"name": "Panel"}},
                    "expected_outcomes": [
                        {"path": "result.controls.height", "approx": 3},
                        {"path": "result.material_style_matches", "equals": True}]})
    graph = {"actions": actions, "host_session_snapshot": {**session, "host": "blender"},
             "dcc_session_ports": {"blender": 7611}}
    calls = []

    def sessions():
        if change == "disconnected" and "inspect" in calls:
            raise ConnectionError("Session unavailable")
        return {"sessions": [session]}

    def dispatch(action, context, **kwargs):
        calls.append(action["id"])
        args = action["args"]
        writing = action["type"] == "execute_dcc"
        if change and not writing:
            session[change] = 32 if change == "pid" else "other"
        return engine._synchronous_dcc_receipt("blender", args["operation"],
            {"object": "Panel", "controls": {"height": 3}, "material_style_matches": True},
            mutating=writing, session_port=7611)

    monkeypatch.setattr(engine, "_handle_execute_dcc", dispatch)
    monkeypatch.setattr(engine.ActionExecutionEngine, "_pipeline_preflight", lambda *a, **kw: {"ready": True})
    context = engine.ExecutionContext(approved=write,
        services={"host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=sessions)})
    report = engine.ActionExecutionEngine().execute_plan(graph, context)
    assert calls == (["build", "inspect"] if write else ["inspect"])
    assert report["acceptance"]["verified"] is (change is None)
    if change:
        assert report["acceptance"]["requires_inspection"]
        assert report["outcome"]["state"] == "reconciliation_required"
        assert not report["observations"]
        assert "inspect" in report["results"]


@pytest.mark.parametrize("scene, pid, accepted", [("NewMap", 42, True), ("Other", 42, False), ("NewMap", 43, False)])
def test_intentional_level_transition_only_changes_the_approved_scene(monkeypatch, scene, pid, accepted):
    session = {"ok": True, "port": 7101, "pid": 42, "scene": "Original"}
    graph = {"host_session_snapshot": {**session, "host": "unreal"}, "dcc_session_ports": {"unreal": 7101},
             "actions": [{"id": "create", "type": "execute_dcc", "args": {
                 "host": "unreal", "operation": "level.create_validation_map",
                 "params": {"map_path": "/Game/Developers/AI_Validation/NewMap", "create_only": True}}}]}
    def dispatch(action, context, **kwargs):
        session.update(scene=scene, pid=pid)
        return engine._synchronous_dcc_receipt("unreal", action["args"]["operation"], {"ok": True}, session_port=7101)

    monkeypatch.setattr(engine, "_handle_execute_dcc", dispatch)
    monkeypatch.setattr(engine.ActionExecutionEngine, "_pipeline_preflight", lambda *a, **kw: {"ready": True})
    context = engine.ExecutionContext(approved=True,
        services={"host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})
    report = engine.ActionExecutionEngine().execute_plan(graph, context)
    assert "create" in report["results"], report["validation"]
    assert (report["status"] == "completed") is accepted
    # A session match alone never proves the actual edit.
    assert not report["acceptance"]["verified"]


@pytest.mark.parametrize("host", ["blender", "maya", "unreal"])
@pytest.mark.parametrize("answer", ["exact", "other_port", "other_pid", "disconnected"])
def test_pinned_preflight_never_probes_a_sibling_session(host, answer):
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade

    calls = []

    def inspect(*, port):
        calls.append(port)
        if answer == "disconnected":
            raise ConnectionError("offline")
        return {"port": port + int(answer == "other_port"), "pid": 41 if answer == "other_pid" else 42,
                "ok": True, "scene": "working copy"}

    facade = HostMcpFacade(host, bridge=SimpleNamespace(session_info=inspect))
    facade._find_ports = lambda: pytest.fail("An explicit pin must not rediscover other sessions")
    context = engine.ExecutionContext(services={"host_mcp_facade_factory": lambda _: facade})
    graph = {"host_session_snapshot": {"host": host, "pid": 42, "scene": "working copy"},
             "dcc_session_ports": {host: 45721}}
    result = engine.ActionExecutionEngine._session_preflight(graph, context)
    assert result["ok"] is (answer == "exact")
    assert calls == [45721] and facade.selected_port is None
