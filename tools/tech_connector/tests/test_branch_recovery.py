"""Restart a reviewed conditional graph against a disposable MCP state store."""
from copy import deepcopy
import hashlib
from types import SimpleNamespace

import pytest

from tech_connector import api
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.branch_recovery import BranchRecovery
from tech_connector.services.execution_conditions import review_conditions
from tech_connector.services.execution_journal import ExecutionJournal
from tech_connector.services.submission_recovery import reconcile


def _plan(root, config, submission, *, alternate, extra=False, name="base"):
    snapshot = dict(server="fixture", host="mcp", session_id="stage", config=str(config),
                    config_sha256=hashlib.sha256(config.read_bytes()).hexdigest())
    graph = {"goal": "Prepare the scene and choose the available finish",
             "host_session_snapshot": snapshot, "actions": []}
    contracts, states, fields = {}, {}, {}
    steps = graph["actions"]

    def writer(key, obj, value, dependencies):
        write = dict(server="fixture", tool="edit", arguments={"object": obj, "count": value})
        read = dict(server="fixture", tool="inspect", arguments={"id": obj})
        checks = [{"path": "structured_content.state.count", "equals": value}]
        row = {"id": key, "type": "mcp_call_tool", "args": write, "depends_on": dependencies}
        if dependencies:
            row.update(conditional_on="probe", condition_kind="unless" if alternate else "if")
            fields[key] = "structured_content.allowed"
        steps.extend([row, {"id": key + "_check", "type": "mcp_read_tool", "args": read,
                            "depends_on": [key], "expected_outcomes": checks}])
        contracts[key] = {"write_args": write, "read_args": read, "reader": key + "_check",
                          "expected_outcomes": checks, "target_fields": {"object": "id"}}
        states[key] = {"reader": "mcp.structured.v1", "write_args": write, "target": obj,
                       "before_revision": "r0", "before": {"count": 0}, "after": {"count": value}}

    writer("prep", name, 3, [])
    steps.append({"id": "probe", "type": "mcp_read_tool", "depends_on": ["prep_check"],
                  "args": {"server": "fixture", "tool": "available", "arguments": {"id": "palette"}}})
    writer("other" if alternate else "first", "finish", 5 if alternate else 4, ["probe"])
    if extra:
        writer("second", "accent", 7, ["probe", "other_check"])
    review = review_conditions(graph, fields, project_root=root, identities={"probe": {"target": "id"}})
    context = engine.ExecutionContext(
        project_root=root, approved=True, services={"condition_review": review},
        policy={"submission_id": submission, "original_prompt": graph["goal"], "require_recoverable_writes": True,
                "mcp_config_path": str(config), "readback_contracts": contracts, "state_contracts": states})
    return graph, context


@pytest.fixture
def interrupted(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    config = tmp_path / "server.json"
    config.write_bytes(b"{}")
    root = str(tmp_path)
    writes = []
    store = {key: {"target": key, "session_id": "stage", "revision": "r0", "state": {"count": 0}}
             for key in ("base", "finish", "accent", "different")}
    condition = {"allowed": False, "target": "palette", "session_id": "stage"}

    def call(action, context):
        args = action["args"]
        reading = action["type"] == "mcp_read_tool"
        if not reading:
            key = args["arguments"]["object"]
            writes.append(key)
            store[key]["state"]["count"] = args["arguments"]["count"]
            store[key]["revision"] = "changed"
            body = {"ok": True}
        elif args["tool"] == "available":
            body = condition
        else:
            body = store[args["arguments"]["id"]]
        return {"ok": True, "status": "completed", "server": "fixture", "tool": args["tool"],
                "read_only": reading, "arguments": args["arguments"], "structured_content": deepcopy(body)}

    for kind in ("read", "call"):
        monkeypatch.setattr(engine, "_handle_mcp_" + kind + "_tool", call)
    initial, previous = _plan(root, config, "parent", alternate=False)
    first = engine.ActionExecutionEngine().execute_plan(initial, previous)
    assert writes == ["base"], first
    assert first["results"]["first"]["raw_result"]["status"] == "condition_not_satisfied", first
    prior = BranchRecovery(initial, previous.policy, previous.services["condition_review"])

    def child(submission="child", **kwargs):
        graph, context = _plan(root, config, submission, alternate=True, **kwargs)
        context.services["branch_recovery"] = prior
        return graph, context

    return SimpleNamespace(child=child, writes=writes, condition=condition, store=store, first=first)


def run(graph, context):
    return engine.ActionExecutionEngine().execute_plan(graph, context)


def test_retain_work_in_branch_with_extra_steps_and_restart(interrupted, monkeypatch):
    graph, context = interrupted.child(extra=True)
    report = run(graph, context)
    assert report["acceptance"]["verified"], report
    assert report["branch_recovery"]["retained"] == ["prep"]
    assert report["results"]["prep"]["dispatched"] is False
    assert interrupted.writes == ["base", "finish", "accent"]
    client = object.__new__(api.TechConnectorHeadlessAPI)
    client.settings, client.project_root = {}, context.project_root
    client._require_unlocked = lambda: SimpleNamespace(tier="offline")
    monkeypatch.setattr(api, "TechConnectorHeadlessAPI", lambda **kw: client)
    audit = api.reconcile_submission(graph, submission_id="child", policy=context.policy,
                                     condition_review=context.services["condition_review"])
    assert audit["status"] == "postconditions_observed", audit
    assert audit["writes_dispatched"] == 0 and not audit["replay_authorized"]
    assert set(audit["steps"]) == {"prep", "other", "second"}
    assert run(graph, context)["status"] == "blocked"
    assert run(*interrupted.child("another"))["status"] == "blocked"
    assert interrupted.writes == ["base", "finish", "accent"]


@pytest.mark.parametrize("issue", [
    "changed_action", "revision", "state", "missing_review", "unapproved", "same_id",
    "wrong_parent", "changed_goal", "wrong_target", "wrong_type", "opposite", "lost_condition", "wrong_session",
])
def test_never_replay_or_silently_adopt_invalid_branch(interrupted, issue):
    graph, context = interrupted.child(name="different" if issue == "changed_action" else "base")
    if issue == "revision":
        interrupted.store["base"]["revision"] = "r9"
    if issue == "state":
        interrupted.store["base"]["state"]["count"] = 1
    if issue == "missing_review":
        context.services.pop("condition_review")
    if issue == "unapproved":
        context.approved = False
    if issue == "same_id":
        context.policy["submission_id"] = "parent"
    if issue == "wrong_parent":
        context.services["branch_recovery"].policy["submission_id"] = "missing"
    if issue == "changed_goal":
        context.policy["original_prompt"] = "Another task"
    if issue == "wrong_target":
        interrupted.condition["target"] = "different"
    if issue == "wrong_type":
        interrupted.condition["allowed"] = 0
    if issue == "opposite":
        interrupted.condition["allowed"] = True
    if issue == "wrong_session":
        interrupted.condition["session_id"] = "another"
    if issue == "lost_condition":
        interrupted.condition.pop("allowed")
    report = run(graph, context)
    assert not report["acceptance"]["verified"], report
    assert interrupted.writes == ["base"], report
    assert ExecutionJournal("child", "").inspect(graph, context.project_root) is None


def test_interruption_immediately_after_claim_preserves_original_evidence(interrupted, monkeypatch):
    original = ExecutionJournal.claim

    def stop(journal, *args, **kwargs):
        assert original(journal, *args, **kwargs) is None
        raise InterruptedError("interrupted after database commit")

    graph, context = interrupted.child()
    with monkeypatch.context() as scoped:
        scoped.setattr(ExecutionJournal, "claim", stop)
        assert run(graph, context)["status"] == "blocked"
    audit = reconcile(engine.ActionExecutionEngine(), graph, context, "child")
    assert audit["steps"]["prep"]["state"] == "postconditions_observed", audit
    assert audit["steps"]["other"]["state"] == "not_dispatched"
    assert run(*interrupted.child("racing"))["status"] == "blocked"
    assert interrupted.writes == ["base"]

    # A new process can continue the selected branch using the child's own
    # receipt. Neither the original approval nor a stale worker can own it.
    child_owner = ExecutionJournal("child", audit["prior_execution_id"])
    context.services["branch_recovery"] = BranchRecovery(
        graph, deepcopy(context.policy), context.services["condition_review"])
    context.policy["submission_id"] = "resumed"
    report = run(graph, context)
    assert report["acceptance"]["verified"], report
    assert interrupted.writes == ["base", "finish"]
    with pytest.raises(ValueError, match="active submitting"):
        child_owner.finish("completed")
