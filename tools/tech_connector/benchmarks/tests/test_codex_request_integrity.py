"""Offline checks for account transport, approved context and mixed edit requests."""
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tech_connector.services import authenticated_provider_service as account
from tech_connector.services import llm_router_service as router
from tech_connector.services import project_edit_codex_preview_service as preview
from tech_connector.services.project_edit.source.normalization import _requires_behavior_test


def _run(monkeypatch, rows):
    output = "\n".join(json.dumps(row) for row in rows)
    monkeypatch.setattr(account, "resolve_provider_executable", lambda provider: "codex")
    monkeypatch.setattr(
        account.subprocess, "run",
        lambda *args, **kwargs: subprocess.CompletedProcess([], 0, output, ""),
    )
    return account.query_account_provider("openai", "gpt-example", "Edit", None, "json", 5)


_MESSAGE = {"type": "item.completed", "item": {"type": "agent_message", "text": '{"ok":true}'}}
_DONE = {"type": "turn.completed", "usage": {"input_tokens": 17}}


@pytest.mark.parametrize("rows", [
    [_MESSAGE],
    [_MESSAGE, {"type": "turn.failed"}],
    [_MESSAGE, _DONE, {"type": "turn.failed"}],
    [_MESSAGE, {"type": "turn.started"}, _DONE],
    [_MESSAGE, _DONE, {"type": "turn.started"}],
    [{"type": "error", "message": '{"ok":true}'}, _DONE],
    [{"text": '{"ok":true}'}],
])
def test_invalid_account_turn_cannot_supply_intermediate_answer(monkeypatch, rows):
    with pytest.raises(RuntimeError, match="Codex"):
        _run(monkeypatch, rows)


def test_success_uses_last_agent_message_and_terminal_usage(monkeypatch):
    interim = {"type": "item.completed", "item": {"type": "agent_message", "text": "Working"}}
    with account.collect_cloud_usage() as usage:
        assert _run(monkeypatch, [interim, _MESSAGE, _DONE]) == '{"ok":true}'
        assert usage == {"input_tokens": 17}


def test_transient_status_failure_does_not_cache_logout(monkeypatch):
    monkeypatch.setattr(account, "_STATUS_CACHE", {})
    monkeypatch.setattr(account, "resolve_provider_executable", lambda provider: "codex")
    attempts = []

    def status(*args, **kwargs):
        attempts.append(None)
        if len(attempts) == 1:
            raise subprocess.TimeoutExpired("login", 3)
        return subprocess.CompletedProcess([], 0)

    monkeypatch.setattr(account.subprocess, "run", status)
    assert not account.provider_account_status("openai").connected
    assert account.provider_account_status("openai").connected
    assert account.provider_account_status("openai").connected
    assert len(attempts) == 2


def test_explicit_model_wins_over_depth_but_default_still_follows_depth(monkeypatch):
    monkeypatch.setattr(account, "account_provider_is_connected", lambda provider: True)
    settings = {"code_prompt_depth": "fast", "cloud_provider_model": "openai:gpt-6.1-sol"}
    assert router.resolve_llm_provider_route("openai:gpt-6.1-sol", settings).model == "gpt-6.1-sol"
    assert router.resolve_llm_provider_route("gpt-5.3-codex", settings).model == "gpt-5.3-codex"
    assert router.resolve_llm_provider_route("", settings).model == "gpt-6-luna"


def test_explicit_provider_never_sends_request_to_unrelated_cloud(monkeypatch):
    monkeypatch.setattr(account, "account_provider_is_connected", lambda provider: False)
    monkeypatch.setattr(router, "_credential", lambda settings, key, *env: settings.get(key, ""))
    settings = {"model_source_mode": "cloud_locked", "anthropic_api_key": "test"}
    with pytest.raises(router.LLMCloudProviderError):
        router.resolve_llm_provider_route("openai:gpt-6.1-sol", settings)
    settings["model_source_mode"] = "auto_with_local_fallback"
    monkeypatch.setattr("tech_connector.services.ollama_service.resolve_ollama_model_name", str)
    assert router.resolve_llm_provider_route("openai:gpt-6.1-sol", settings).provider == "ollama"
    settings["openai_api_key"] = "test"
    assert router.resolve_llm_provider_route("openai:gpt-6.1-sol", settings).provider == "openai"


@pytest.mark.parametrize("request_text, required", [
    ("Implement a conversion helper and add a docstring.", True),
    ("Add documentation and tests.", True),
    ("Build a new class with comments.", True),
    ("Update documentation for a class and its methods.", False),
    ("Improve documentation, then fix the function's handling of missing input.", True),
    ("Update the comments. Add tests for boundary inputs.", True),
    ("Add a method to the class without changing documentation.", True),
    ("Update the function's docstring and comments only.", False),
    ("Update documentation for this method. Do not change behavior.", False),
    ("Add a comment explaining the function.", False),
    ("Rename only.", False),
])
def test_behavior_proof_is_independent_of_documentation(request_text, required):
    assert _requires_behavior_test(request_text) is required


def test_approved_context_contains_interfaces_without_raw_evidence(tmp_path):
    path = tmp_path / "converter.py"
    plan = {"chunks": [{
        "path": str(path), "owner": "convert",
        "declaration_contract": {"callable_signatures": ["def convert(amount)"]},
        "required_dependency_interfaces": [{"signature": "def normalize(amount)"}],
        "callable_surface_contracts": [{
            "qualified_name": "units.scale", "signature": "scale(amount)",
            "access_kind": "method", "source_path": "private.py", "source": "SECRET",
        }],
        "data_flow_binding_obligations": [{"consumer": "units.scale", "parameter": "amount"}],
        "evidence": [{"source": "SECRET"}],
    }]}
    context = preview._approved_plan_context(plan, tmp_path, {Path("converter.py")})
    assert "convert(amount)" in context and "normalize(amount)" in context
    assert "units.scale" in context and '"parameter":"amount"' in context
    assert "private.py" not in context and "SECRET" not in context and tmp_path.name not in context
    assert not path.exists()
    with pytest.raises(ValueError):
        preview._approved_plan_context(plan, tmp_path, {Path("other.py")})


@pytest.mark.parametrize("settings", [
    {"code_prompt_mode": "ask", "code_prompt_permission": "automatic_safe"},
    {"code_prompt_mode": "review"},
    {"code_prompt_permission": "read_only"},
])
def test_read_only_request_does_not_launch_preview(monkeypatch, settings):
    workflow = SimpleNamespace(
        dry_run=True, approved_plan_id="approved", approval_id="approved", settings=settings,
        resolved_route=SimpleNamespace(cloud_active=True, provider="openai", transport="account"),
    )
    monkeypatch.setattr(preview, "_approved_python_paths", lambda *_: pytest.fail("read files"))
    monkeypatch.setattr(preview, "resolve_provider_executable", lambda *_: pytest.fail("started"))
    assert preview.try_codex_cloud_preview(workflow) is None



def test_unresolved_owner_evidence_stops_workflow_with_scope_restored(monkeypatch, tmp_path):
    from tech_connector.services import generation_evidence_request_service as evidence
    from tech_connector.services.project_edit.workflow.runner import _ProjectEditWorkflowRunner

    runner = _ProjectEditWorkflowRunner(
        "Update conversion", project_root=str(tmp_path), active_path="", selected_model="",
        settings={}, timeout=3, dry_run=True, max_attempts=1, status_callback=None,
        approved_plan_id="", plan_only=False, original_prompt="Update conversion",
    )

    def plan():
        runner.root = str(tmp_path)
        runner.timings = []
        runner.implementation_plan = {"chunks": []}
        runner.approval_id = "approval"

    def blocked():
        assert evidence._WORKFLOW.get()[0] == str(tmp_path)
        raise evidence.GenerationEvidenceResolutionRequired(
            {"owner": "convert"},
            {"status": "missing_evidence", "errors": ["Unknown signature"],
             "unresolved": ["units.scale"]},
        )

    original = evidence._WORKFLOW.get()
    monkeypatch.setattr(runner, "_run_planning_phase", plan)
    monkeypatch.setattr(runner, "_run_contract_phase", blocked)
    result = runner.run()
    assert evidence._WORKFLOW.get() is original
    assert result.status == "missing_evidence" and not result.ok
    assert "units.scale" in result.errors and "Unknown signature" in result.errors
    assert result.approval_id == "approval" and result.implementation_plan == {"chunks": []}
