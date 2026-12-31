"""Offline checks for isolated Codex verification of an approved staged edit."""
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from tech_connector.services import project_edit_codex_preview_service as preview


def _exercise(tmp_path, monkeypatch, check, reference=False):
    root = tmp_path / "project"
    root.mkdir()
    owner = root / "rates.py"
    owner.write_text("def rate():\n    return 1\n", encoding="utf-8")
    dependency = root / "unit_contract_314.py"
    dependency.write_text("EXPECTED = 5\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(root))
    monkeypatch.setenv("TC_TEST_PARENT_ONLY", "fixture")
    client = tmp_path / "offline"
    client.touch()
    request = "Edit rates.py so rate returns 5."
    if reference:
        request += " Read unit_contract_314.py for context."
    workflow = SimpleNamespace(
        root=root, manifest=[{"path": owner.name}], dry_run=True, approved_plan_id="a",
        approval_id="a", user_prompt=request, timeout=10, timings=[], implementation_plan={},
        resolved_route=SimpleNamespace(
            provider="openai", model="example", cloud_active=True, transport="account"
        ),
    )
    original_run = subprocess.run

    def fake_agent(command, **kwargs):
        if command[0] == sys.executable:
            return original_run(command, **kwargs)
        assert command[0] == str(client)
        staged = Path(kwargs["cwd"])
        assert (staged / dependency.name).exists() is reference
        (staged / owner.name).write_text("def rate() -> int:\n    return 5\n", encoding="utf-8")
        target = staged / "_tc_validation"
        target.mkdir()
        source = (
            "import os, unittest\nfrom pathlib import Path\nfrom rates import rate\n"
            "class Proof(unittest.TestCase):\n"
            "    def test_rate(self):\n"
            "        self.assertEqual(rate(), 5)\n"
            f"        {check}\n"
        )
        (target / "test_rate.py").write_text(source, encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, '{"type":"turn.completed"}', "")

    monkeypatch.setattr(preview, "resolve_provider_executable", lambda _: str(client))
    monkeypatch.setattr(preview, "_provider_environment", lambda _: {})
    monkeypatch.setattr(preview.subprocess, "run", fake_agent)
    result = preview.try_codex_cloud_preview(workflow)
    assert owner.read_text(encoding="utf-8") == "def rate():\n    return 1\n"
    return result, workflow


@pytest.mark.parametrize("reference", [False, True])
def test_proof_only_imports_explicit_project_reference(tmp_path, monkeypatch, reference):
    result, workflow = _exercise(tmp_path, monkeypatch,
        "from unit_contract_314 import EXPECTED\n        self.assertEqual(rate(), EXPECTED)",
        reference=reference)
    if reference:
        assert result and result.ok
        assert result.timings[-1]["disposable_proof_passed"]
    else:
        assert result is None
        assert workflow.timings[-1]["failure_reason"] == "disposable_proof_failed"


def test_proof_does_not_inherit_parent_configuration(tmp_path, monkeypatch):
    result, _ = _exercise(tmp_path, monkeypatch, "self.assertNotIn('TC_TEST_PARENT_ONLY', os.environ)")
    assert result and result.ok


def test_proof_cannot_leave_unapproved_workspace_changes(tmp_path, monkeypatch):
    result, workflow = _exercise(tmp_path, monkeypatch, "Path('extra.py').write_text('x = 1')")
    assert result is None
    assert workflow.timings[-1]["failure_reason"] == "unexpected_staged_file"


def test_proof_cannot_change_the_verified_source(tmp_path, monkeypatch):
    result, workflow = _exercise(tmp_path, monkeypatch, "Path('rates.py').write_text('changed')")
    assert result is None
    assert workflow.timings[-1]["failure_reason"] == "proof_inputs_changed"


def test_linked_source_stops_before_repair_and_timeout_snapshot(tmp_path):
    from tech_connector.services.codex_proof_repair_service import repair_missing_cloud_proofs
    from tech_connector.services.cloud_timeout_snapshot_service import (
        StagedScopeError, timed_out_artifact_snapshot,
    )

    root = tmp_path / "staged"
    root.mkdir()
    source = tmp_path / "other.py"
    source.write_text("PRICE = 5", encoding="utf-8")
    try:
        os.link(source, root / "rates.py")
    except OSError:
        pytest.skip("Filesystem does not permit hard links")
    allowed = {Path("rates.py")}
    assert timed_out_artifact_snapshot(root, allowed, require_proof=False) == (
        {}, "linked_staged_path",
    )
    with pytest.raises(StagedScopeError, match="linked_staged_path"):
        repair_missing_cloud_proofs(
            root, allowed, [], {}, "Edit rates", 1,
            lambda *_a, **_kw: pytest.fail("unapproved repair call"), bool, dict,
        )
    assert source.read_text(encoding="utf-8") == "PRICE = 5"
