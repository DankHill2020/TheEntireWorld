"""No live model or bridge is needed to exercise the development protocol."""
from __future__ import annotations

from pathlib import Path
import json
from threading import Event
from types import SimpleNamespace

import pytest

from tech_connector.services import generation_evidence_request_service as evidence
from tech_connector.services.development_session import DevelopmentBlocked, DevelopmentSession
from tech_connector.services.development_workspace import DevelopmentWorkspace


def tool(key, **args):
    return json.dumps({"tc_tool": key, "arguments": args})


def files(root):
    (root / "driver.py").write_bytes(b"x = 1\n")
    return DevelopmentWorkspace.from_files(root, writable=["driver.py"])


@pytest.mark.parametrize("model", ["ollama:local", "llamacpp:local", "openai:cloud", "other:cloud"])
def test_same_context_route_and_schema_for_each_turn(tmp_path, model):
    calls = []
    replies = iter([tool("project.read", path="driver.py"),
                    tool("host.describe", host="blender", operation="scene.inspect_dependencies"),
                    '{"status":"review"}'])
    session = DevelopmentSession("Keep the pivot", workspace=files(tmp_path), host="blender")

    def ask(**opts):
        calls.append(opts)
        return next(replies)

    grammar = {"type": "object", "properties": {"status": {"type": "string"}}}
    reply = session.exchange(ask, model=model, prompt="Keep the pivot", system="bound",
                             response_format=grammar, options={"temperature": 0}, timeout=33)
    assert json.loads(reply) == {"status": "review"}
    assert len(calls) == 3
    for call in calls:
        assert call["model"] == model and call["options"]["temperature"] == 0
        assert call["prompt"].startswith("Keep the pivot") and call["system"].startswith("bound")
        assert call["response_format"]["anyOf"][0] == grammar
        assert 0 < call["timeout"] <= 33
    assert "x = 1" in calls[-1]["prompt"] and "input_schema" in calls[-1]["prompt"]
    assert [r["ok"] for r in session.trace] == [True, True]
    assert "x = 1" not in json.dumps(session.trace) and "Keep the pivot" not in json.dumps(session.trace)


@pytest.mark.parametrize("payload", [
    '{"tc_tool":"project.list","tc_tool":"run","arguments":{}}',
    '{"tc_tool":"project.list","arguments":{},"status":"verified"}',
    '{"tc_tool":"project.list","arguments":[]}',
])
def test_invalid_envelopes_do_not_dispatch(payload):
    session = DevelopmentSession("Review")
    with pytest.raises(DevelopmentBlocked):
        session.exchange(lambda **kw: payload, prompt="Review")
    assert session.trace == []


def test_explicit_policy_cannot_be_overridden_by_model(tmp_path):
    session = DevelopmentSession("check", host="maya", workspace=files(tmp_path),
                                 rules=[{"tool": "project.read", "effect": "deny", "host": "maya"}])
    with pytest.raises(DevelopmentBlocked, match="denied"):
        session.respond("project.read", {"path": "driver.py"})
    assert not session.respond("host.describe", {"host": "unreal", "operation": "scene.snapshot"})["ok"]
    assert not session.respond("project.replace", {"path": "driver.py", "before": "1", "after": "2"})["ok"]
    assert not session.respond("system.run", {"command": "never"})["ok"]
    assert not session.workspace.changes()


def test_cancellation_between_provider_and_action():
    cancel = Event()
    seen = []
    session = DevelopmentSession("Inspect", inspect_reads={"state": lambda: seen.append(True)})

    def ask(**kwargs):
        cancel.set()
        return tool("host.inspect", name="state")

    with pytest.raises(DevelopmentBlocked, match="cancelled"):
        session.exchange(ask, prompt="inspect", queue_cancel_event=cancel)
    assert not seen


def test_checks_follow_actual_bytes_and_edit_undo_does_not_allow_cycles(tmp_path):
    seen = []

    def check(snapshot):
        seen.append(snapshot[Path("driver.py")])
        return {"ok": seen[-1] == b"x = 2\n"}

    session = DevelopmentSession("Edit", workspace=files(tmp_path), allow_draft=True, checks={"check": check})
    change = {"path": "driver.py", "before": "1", "after": "2"}
    assert session.respond("project.replace", change)["ok"]
    assert session.check_draft()["check"]["ok"]
    assert session.check_draft()["check"]["ok"]
    assert session.respond("project.replace", dict(change, before="2", after="1"))["ok"]
    assert not session.check_draft()["check"]["ok"]
    assert len(seen) == 2
    with pytest.raises(DevelopmentBlocked, match="Repeated"):
        session.respond("project.replace", change)
    assert not session.workspace.changes()
    assert session.trace[-1]["status"] == "no_progress"


@pytest.mark.parametrize("approved", [True, False])
def test_real_generation_path_adds_only_matching_approved_files(tmp_path, approved):
    files(tmp_path)
    stage = SimpleNamespace(key="function_repair", metadata={"path": "driver.py", "symbol": "apply"})
    workflow = SimpleNamespace(root=tmp_path, user_prompt="Preserve the pivot", manifest=[{"path": "driver.py"}],
                               implementation_plan={"files": [{"path": "driver.py"}]},
                               approved_plan_id="a", approval_id="a" if approved else "b")
    answers = iter([tool("project.read", path="driver.py"), "def apply(): return 2"])
    seen = []

    def fake(**opts):
        seen.append(opts)
        return next(answers)

    timings = []
    with evidence.generation_evidence_scope(tmp_path, timings, controller=workflow):
        result = evidence.generate_owner_response(stage, fake, prompt="Preserve the pivot")
    assert result == "def apply(): return 2"
    assert ("x = 1" in seen[-1]["prompt"]) is approved
    assert "project.replace" not in seen[0]["system"]
    assert timings[0]["ok"] is approved


def test_existing_generation_aborts_after_concurrent_source_edit(tmp_path):
    files(tmp_path)
    controller = SimpleNamespace(root=tmp_path, user_prompt="Change", manifest=[{"path": "driver.py"}],
                                 approved_plan_id="a", approval_id="a")
    stage = SimpleNamespace(key="function_repair", metadata={"symbol": "apply"})
    with evidence.generation_evidence_scope(tmp_path, [], controller=controller):
        def ask(**kw):
            (tmp_path / "driver.py").write_text("other = True")
            return "def apply(): return 2"

        with pytest.raises(evidence.GenerationEvidenceResolutionRequired):
            evidence.generate_owner_response(stage, ask, prompt="Change")
    assert (tmp_path / "driver.py").read_text() == "other = True"


def test_direct_preview_uses_bound_editor_target_only(tmp_path):
    files(tmp_path)
    (tmp_path / "other.py").write_bytes(b"private_data = 3")
    controller = SimpleNamespace(root=tmp_path, active_path=str(tmp_path / "driver.py"),
                                 manifest=[{"path": "driver.py"}, {"path": "other.py"}],
                                 user_prompt="Change the selected file", approval_id="a",
                                 require_plan_approval=False)
    calls = []
    replies = iter([tool("project.list"), tool("project.read", path="driver.py"), "def apply(): return 2"])

    def request(**opts):
        calls.append(opts)
        return next(replies)

    stage = SimpleNamespace(key="function_repair", metadata={"symbol": "apply"})
    with evidence.generation_evidence_scope(tmp_path, [], controller=controller):
        evidence.generate_owner_response(stage, request, prompt=controller.user_prompt)
    assert "x = 1" in calls[-1]["prompt"] and "other.py" not in calls[-1]["prompt"]


@pytest.mark.parametrize("transport", ["account", "api"])
def test_actual_cloud_adapter_accepts_tool_and_final_reply_offline(monkeypatch, transport):
    from tech_connector.services import authenticated_provider_service as account
    from tech_connector.services import llm_router_service as router

    route = router.LLMProviderRoute("openai", "test", cloud_active=True, transport=transport)
    replies = iter([tool("host.search", host="blender", query="modifiers"), '{"status":"review"}'])
    calls = []

    def send_account(provider, model, prompt, system, schema, timeout, **kwargs):
        combined = account._combined_prompt(prompt, system, schema)
        assert "tc_tool" in combined and "Do not edit files or run tools." not in combined
        calls.append(combined)
        return next(replies)

    def send_api(model, key, prompt, system, schema, options, timeout):
        assert schema["type"] == "object" and schema["required"] == ["response"]
        assert "anyOf" in schema["properties"]["response"]
        calls.append(prompt)
        return json.dumps({"response": json.loads(next(replies))})

    monkeypatch.setattr(router, "_query_openai", send_api)
    monkeypatch.setattr(account, "query_account_provider", send_account)

    def invoke(**opts):
        return router._generate_cloud_response(
            route, opts["prompt"], opts["system"], opts["response_format"], {}, 45, effective_options={})

    schema = {"type": "object", "properties": {"status": {"enum": ["review"]}}, "required": ["status"]}
    session = DevelopmentSession("Inspect", host="blender")
    reply = session.exchange(invoke, prompt="Inspect", response_format=schema)
    assert json.loads(reply) == {"status": "review"}
    assert len(calls) == 2 and "live_availability" in calls[-1]
    assert "Do not edit files or run tools." in account._combined_prompt("plain chat", None, None)
