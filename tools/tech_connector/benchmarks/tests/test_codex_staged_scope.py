"""Staged edit size is independent of count. Scope and approval remain mandatory."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from tech_connector.services import project_edit_codex_preview_service as preview
from tech_connector.services.read_only_dependency_evidence_service import read_only_project_sources


def _workflow(root, files):
    return SimpleNamespace(
        dry_run=True, approval_id="approved", approved_plan_id="approved", settings={},
        root=str(root), manifest=[{"path": name} for name in files], timeout=5, timings=[],
        resolved_route=SimpleNamespace(
            cloud_active=True, provider="openai", transport="account", model="gpt-example"
        ),
        implementation_plan={"chunks": [{"path": name, "owner": "<module>"} for name in files]},
        user_prompt="Adjust the constants.", requirement_ledger=[],
    )


def _client(monkeypatch, root):
    client = root / "client"
    client.touch()
    monkeypatch.setattr(preview, "resolve_provider_executable", lambda *_: str(client))
    monkeypatch.setattr(preview, "_provider_environment", lambda *_: {})
    monkeypatch.setattr(preview.subprocess, "run", lambda *_a, **_kw: pytest.fail("unexpected call"))


def test_large_approved_workspace_stages_exact_files_without_inlining_source(tmp_path, monkeypatch):
    _client(monkeypatch, tmp_path)
    files = [f"unit_{i}.py" for i in range(8)]
    snapshot = {}
    for name in files:
        data = b"# visible in workspace, not request\r\n" * 500
        (tmp_path / name).write_bytes(data)
        snapshot[name] = data
    (tmp_path / "unrelated.py").write_text("SECRET = True")
    workflow = _workflow(tmp_path, files)
    workflow.implementation_plan["files"] = [{"path": str(tmp_path / name)} for name in files]
    turns = []

    def run(command, **kwargs):
        turns.append(command)
        assert "visible in workspace" not in kwargs["input"]
        assert {f.name: f.read_bytes() for f in kwargs["cwd"].iterdir()} == snapshot
        return SimpleNamespace(stdout='{"type":"turn.failed"}', returncode=0)

    monkeypatch.setattr(preview.subprocess, "run", run)
    assert preview.try_codex_cloud_preview(workflow) is None
    assert len(turns) == 1
    timing = workflow.timings[-1]
    assert timing["source_bytes"] > 120_000
    assert timing["approved_file_count"] == len(files)
    assert timing["failure_reason"] == "process_or_turn_incomplete"


@pytest.mark.parametrize("files, reason", [
    (["one.py", "other.cpp"], "python_validation_only"),
    (["a.py", "a.py"], "invalid_or_duplicate_target"),
    ([".hidden/config.py"], "unsafe_target_path"),
    (["../outside.py"], "unsafe_target_path"),
    (["_tc_validation/test_bad.py"], "unsafe_target_path"),
])
def test_declines_whole_manifest_before_launch(monkeypatch, tmp_path, files, reason):
    _client(monkeypatch, tmp_path)
    workflow = _workflow(tmp_path, files)
    assert preview.try_codex_cloud_preview(workflow) is None
    assert workflow.timings[-1]["failure_reason"] == reason
    assert workflow.timings[-1]["model_call_skipped"]


def test_cached_manifest_cannot_expand_the_plan(tmp_path, monkeypatch):
    _client(monkeypatch, tmp_path)
    workflow = _workflow(tmp_path, ["approved.py", "outside.py"])
    workflow.implementation_plan["files"] = [{"path": "approved.py"}]
    assert preview.try_codex_cloud_preview(workflow) is None
    assert workflow.timings[-1]["failure_reason"] == "manifest_plan_mismatch"


def test_distinct_source_and_request_limits(monkeypatch, tmp_path):
    _client(monkeypatch, tmp_path)
    workflow = _workflow(tmp_path, ["one.py"])
    (tmp_path / "one.py").write_bytes(b"X = 1\n")
    (tmp_path / "two.py").write_bytes(b"Y = 2\n")
    workflow.user_prompt += " Consult two.py."
    monkeypatch.setattr(preview, "_MAX_WORKSPACE_BYTES", 11)
    assert preview.try_codex_cloud_preview(workflow) is None
    assert workflow.timings[-1]["failure_reason"] == "workspace_byte_budget_exceeded"
    monkeypatch.setattr(preview, "_MAX_WORKSPACE_BYTES", 12)
    workflow.settings["cloud_max_context_tokens"] = 30
    assert preview.try_codex_cloud_preview(workflow) is None
    reason = workflow.timings[-1]
    assert reason["workspace_bytes"] == 12 and reason["model_call_skipped"]
    assert reason["failure_reason"] == "prompt_context_budget_exceeded"


def test_only_paths_in_explicit_instructions_are_staged(tmp_path):
    names = ["base.py", "rule-set.py", "helpers.py", "private.py"]
    for name in names:
        (tmp_path / name).write_bytes(b"\n")
    prompt = (
        "Fix the transformation. Please inspect the files: './base.py', rule-set.py and helpers.py. "
        "Do not read private.py. Read only files: base.py."
    )
    assert set(read_only_project_sources(tmp_path, prompt, set(), max_bytes=3)) == {
        Path(name) for name in names[:-1]
    }
    with pytest.raises(ValueError, match="overlaps"):
        read_only_project_sources(tmp_path, prompt, {Path("base.py")}, max_bytes=3)


@pytest.mark.parametrize("prompt", [
    'Do not inspect private.py.',
    'Never\ninspect private.py.',
    'The module is private.py.',
    'The literal is "Read private.py."',
    'Do not consult base.py and private.py.',
    'Read ../private.py.',
    'Inspect C:/private.py.',
    'Consult private.py.bak.',
    'The example says: "Example. Inspect private.py."',
])
def test_mentions_and_negations_do_not_grant_access(tmp_path, prompt):
    (tmp_path / "private.py").write_bytes(b"secret")
    assert read_only_project_sources(tmp_path, prompt, set(), max_bytes=100) == {}
