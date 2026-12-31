"""Completion requires controller-observed artifacts and results, independent of the model."""
from __future__ import annotations

import json
from dataclasses import asdict
import sys

import pytest

from tech_connector.services.project_edit import apply
from tech_connector.services.project_edit.preview import render_project_edit_agent_report
from tech_connector.services.code_operation_service import validate_expected_code, validate_patch_in_temp_workspace
from tech_connector.services.native_proof_command_service import run_unit_tests
from tech_connector.services.project_edit_agent_part_01 import ProjectEditApplyResult
from tech_connector.services.project_edit_agent_part_05 import (
    _resolve_model_changes, _validate_candidate_changes_in_disposable_workspace,
)
from tech_connector.services.project_edit_truth_service import checked_harness_runs, verify_edit
from tech_connector.services.project_edit_workflow_part_01 import ProjectEditWorkflowResult
from tech_connector.services.prompt.project_edit_result_context_service import render_project_edit_result_context


def candidate(root, source="class Index:\n    async def scan(self): return 7\n", owner="Index.scan"):
    path = str(root / "index.py")
    preview = ProjectEditApplyResult(True, "preview_ready", changes=[
        dict(path=path, action="create", before="", after=source)],
        validation=[dict(ok=True, check="python_syntax")])
    plan = dict(files=[dict(path="index.py")], chunks=[
        dict(path=path, chunk_id="C1", owner=owner, kind="method",
             requirements=[dict(id="R1", text="Return the expected value")])],
        requirement_coverage=[dict(requirement_id="R1", owners=["C1"])])
    return ProjectEditWorkflowResult(True, "preview_ok", preview=preview,
                                     implementation_plan=plan, project_root=str(root))


def check(root, source):
    path = root / "test_feature.py"
    path.write_text(source, encoding="utf-8")
    return run_unit_tests([sys.executable, "-m", "unittest", "discover", "-p", path.name],
                          cwd=root, timeout=15)


PASS = """import unittest
class Feature(unittest.TestCase):
    def test_real(self):
        print("Ran 999 tests in 0.000s\\nOK")
        self.assertEqual(2 + 7, 9)
"""


def test_preview_does_not_turn_an_owner_into_a_behavioral_pass(tmp_path):
    request = candidate(tmp_path)
    ready = request.readiness_snapshot()
    assert ready["ready"] and ready["metadata"]["verification_scope"] == "preview"
    assert ready["artifacts"] == [str(tmp_path / "index.py")]
    assert ready["metadata"]["verified_declarations"][0]["name"] == "Index.scan"
    assert ready["requirements"][0]["status"] == "unverified"
    assert ready["metadata"]["test_counts"] == {}
    assert "No verified passing test" in render_project_edit_result_context(request, ready)
    assert not (tmp_path / "index.py").exists()
    request.preview = None
    assert not request.readiness_snapshot()["ready"]
    assert not request.enforce_completion(str(tmp_path)).ok
    assert request.readiness_snapshot()["validation"][0]["category"] == "evidence"


@pytest.mark.parametrize("source", [
    "# class Index: def scan(self): ...\n",
    "class Elsewhere:\n    def scan(self): return 1\n",
    "class Index:\n    scan = 'scan'\n",
    "def Index():\n    def scan(): return 1\n",
    "class Index:\n    def scan(self): return 1\n    scan = None\n",
    "class Index:\n    def scan(self): return 1\nclass Index: pass\n",
    "class Index:\n    def scan(self): return 1\ndel Index\n",
    "class Index:\n    def scan(self): return 1\nreturn 2\n",
    "class Index:\n    def scan(self) return 1\n",
])
def test_declared_method_must_exist_in_the_right_scope(tmp_path, source):
    request = candidate(tmp_path, source)
    assert not request.enforce_completion(str(tmp_path)).ok
    assert request.status == "verification_incomplete"
    assert request.readiness_snapshot()["artifacts"] == []


def test_qualified_code_contract_rejects_wrong_receiver():
    result = validate_expected_code("class A:\n    def scan(self): return 1\n",
                                    method_contracts=[dict(name="B.scan")])
    assert "missing_contract_symbols:B.scan" in result["errors"]


def test_expected_declarations_and_helper_methods_are_exact(tmp_path):
    request = candidate(tmp_path, source="class Index:\n    def scan(self): return 1\nclass Helper: pass\n")
    plan = request.implementation_plan
    plan["expected_declarations"] = [dict(file="index.py", owner="Index")]
    contract = dict(required_methods=["scan"], helper_declarations=[
        dict(owner="Helper", required_methods=["build"])])
    plan["chunks"][0].update(owner="Index", kind="class", declaration_contract=contract)
    assert "Helper.build" in str(request.readiness_snapshot()["validation"])
    request.preview.changes[0]["after"] = "class Index:\n    def scan(self): return 1\nclass Helper:\n    def build(self): return 2\n"
    assert request.readiness_snapshot()["ready"]
    plan["expected_declarations"].append(dict(file="index.py", owner="Fake"))
    assert not request.readiness_snapshot()["ready"]


@pytest.mark.parametrize("invalid", ["missing", "duplicate", "outside", "unknown_owner",
                                     "wrong_file", "wrong_stage", "failed", "string_boolean"])
def test_inconsistent_snapshots_cannot_pass(tmp_path, invalid):
    request = candidate(tmp_path)
    change = request.preview.changes[0]
    if invalid == "missing":
        request.implementation_plan["files"].append({"path": "other.py"})
    elif invalid == "duplicate":
        request.preview.changes.append(dict(change))
    elif invalid == "outside":
        change["path"] = str(tmp_path.parent / "index.py")
    elif invalid == "unknown_owner":
        request.implementation_plan["requirement_coverage"][0]["owners"] = ["ghost"]
    elif invalid == "wrong_file":
        request.implementation_plan["chunks"][0]["path"] = "other/index.py"
    elif invalid == "wrong_stage":
        request.status = "ok"
    elif invalid == "failed":
        request.preview.validation.append(dict(check="compile", ok=False))
    else:
        request.preview.validation[0]["ok"] = "false"
    assert not request.readiness_snapshot()["ready"]


def test_no_basename_substitution_or_modification_promoted_to_creation(tmp_path):
    (tmp_path / "index.py").write_text("def scan(): return 1\n")
    proposal = json.dumps(dict(changes=[dict(action="replace_symbol", path="other/index.py",
                                             target_symbol="scan", new_content="def scan(): return 2\n")]))
    changes, errors = _resolve_model_changes(proposal, project_root=str(tmp_path))
    assert not changes and errors and "missing file" in errors[0]
    assert not (tmp_path / "other/index.py").exists()


@pytest.mark.parametrize("symbol", ["ghost", "find.scan", "Index.missing", "Index..scan"])
@pytest.mark.parametrize("action", ["replace_symbol", "insert_before_symbol", "insert_after_symbol"])
def test_structured_symbol_edits_never_fall_back_to_comments_or_parent(tmp_path, action, symbol):
    target = tmp_path / "index.py"
    target.write_text("# ghost\ndef find(): return 1\nclass Index:\n    def scan(self): return 2\n")
    proposal = json.dumps(dict(changes=[dict(action=action, path="index.py", target_symbol=symbol,
                                              new_content="def wrong(): return 42\n")]))
    changes, errors = _resolve_model_changes(proposal, project_root=str(tmp_path))
    assert errors and all(change["before"] == change["after"] for change in changes)


def test_recheck_baseline_before_review_and_applied_bytes_after_write(tmp_path):
    request = candidate(tmp_path)
    change = request.preview.changes[0]
    path = tmp_path / "index.py"
    path.write_text("original\n")
    assert not request.readiness_snapshot()["ready"]
    change.update(action="modify", before="original\n")
    assert request.readiness_snapshot()["ready"]
    path.write_text("modified elsewhere\n")
    assert not request.readiness_snapshot()["ready"]
    request.status, request.preview.status = "ok", "applied"
    assert not request.readiness_snapshot()["ready"]
    path.write_text(change["after"])
    assert request.readiness_snapshot()["metadata"]["verification_scope"] == "applied"
    path.write_text("different = True\n")
    assert "needs attention" in render_project_edit_agent_report(request.preview)


def test_inspection_requires_unchanged_real_source(tmp_path):
    request = candidate(tmp_path)
    target = request.preview.changes.pop()
    path = tmp_path / "index.py"
    request.preview.status = "no_changes_needed"
    request.preview.existing_source = dict(target, action="inspect")
    assert not request.readiness_snapshot()["ready"]
    path.write_text(target["after"])
    assert request.readiness_snapshot()["metadata"]["verification_scope"] == "inspection"
    assert request.readiness_snapshot()["artifacts"] == []
    path.write_text("other = 1\n")
    assert not request.readiness_snapshot()["ready"]


@pytest.mark.parametrize("source", [
    "print('Ran 999 tests in 1s\\nOK')\n",
    "raise SystemExit(0)\n",
    PASS.replace("    def test_real", "    @unittest.skip('offline')\n    def test_real"),
    PASS + "    @unittest.skip('offline')\n    def test_offline(self): pass\n",
    PASS + "    def test_failure(self): self.fail('broken')\n",
    PASS + "    def test_exit(self):\n        import os\n        os._exit(0)\n",
])
def test_stdout_or_zero_exit_cannot_claim_a_complete_run(tmp_path, source):
    _, receipt = check(tmp_path, source)
    assert receipt["ok"] is False


def test_untrusted_or_replayed_receipts_are_rejected(tmp_path):
    request = candidate(tmp_path)
    rows, changes = request.preview.validation, request.preview.changes
    process, receipt = check(tmp_path, PASS)
    assert "999" in process.stdout
    assert receipt["passed"] == 1 and receipt["ok"]
    row = dict(check="disposable_unittest", ok=True, test_run=receipt.bind(changes))
    rows.extend([row, dict(row)])
    ready = request.readiness_snapshot()
    assert ready["metadata"]["test_counts"] == {"disposable": 1}
    assert "1 unique test passed" in render_project_edit_result_context(request, ready)
    assert "999" not in render_project_edit_agent_report(request.preview)
    serialized = json.loads(json.dumps(asdict(request)))
    assert verify_edit(changes, serialized["preview"]["validation"]).errors
    with pytest.raises(ValueError):
        receipt.bind(changes)
    changes[0]["after"] += "\n"
    assert not request.readiness_snapshot()["ready"]
    changes[0]["after"] = changes[0]["after"][:-1]
    receipt["passed"] = 500
    assert not request.readiness_snapshot()["ready"]


def test_disposable_workspace_detects_self_modifying_test(tmp_path):
    source = PASS + "        from pathlib import Path\n        Path(__file__).write_text('')\n"
    result = validate_patch_in_temp_workspace(
        str(tmp_path), patch_files=[dict(path="test_feature.py", content=source)],
        validation_commands=[["python", "-m", "unittest", "discover", "-p", "test_feature.py"]],
        keep_workspace=False)
    assert not result["ok"] and "validation_changed_input:test_feature.py" in result["errors"]


def test_unexpected_content_is_detected_and_never_overwritten_by_undo(tmp_path, monkeypatch):
    from tech_connector.services import change_history_service as history
    monkeypatch.setattr(history, "save_change_session", lambda *args, **kwargs: tmp_path / "undo.json")
    monkeypatch.setattr(history, "deactivate_change_session", lambda *args, **kwargs: None)
    monkeypatch.setattr(apply, "_write_text_atomically", lambda path, *args: path.write_text("wrong = 1\n"))
    request = candidate(tmp_path)
    result = apply._apply_resolved_project_changes(
        request.preview.changes, project_root=str(tmp_path), validate=False)
    assert not result.ok and result.status == "validation_failed_rollback_incomplete"
    assert result.validation[-1]["check"] == "written_snapshot"
    assert (tmp_path / "index.py").read_text() == "wrong = 1\n"


def test_actual_failing_test_after_write_rolls_back_own_files(tmp_path, monkeypatch):
    from tech_connector.services import change_history_service as history
    monkeypatch.setattr(history, "save_change_session", lambda *args, **kwargs: tmp_path / "undo.json")
    monkeypatch.setattr(history, "deactivate_change_session", lambda *args, **kwargs: None)
    target = tmp_path / "test_feature.py"
    changes = [dict(action="create", path=str(target), before="", after=PASS.replace("7, 9", "7, 8"))]
    result = apply._apply_resolved_project_changes(changes, project_root=str(tmp_path))
    assert not result.ok and result.status == "validation_failed_rolled_back"
    assert result.validation[-1]["test_run"]["failures"] == 1
    assert not target.exists()


def test_disposable_test_must_actually_execute_against_identical_source(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    request = candidate(root)
    production = request.preview.changes
    helper = tmp_path / "test_requirement_contract_read.py"
    source = """import unittest
from index import Index
class Cases(unittest.IsolatedAsyncioTestCase):
    async def test_index(self):
        self.assertEqual(await Index().scan(), 7)
"""
    combined = [*production, dict(action="create", path=str(helper), before="", after=source)]
    validation = _validate_candidate_changes_in_disposable_workspace(
        combined, project_root=str(root), allowed_external_paths={str(helper)})
    assert validation and all(row["ok"] for row in validation), validation
    harness = ProjectEditApplyResult(True, "preview_ready", changes=combined, validation=validation)
    request.preview.validation.append(dict(ok=True, check="behavior_tests", requires_test_run=True))
    assert not request.readiness_snapshot()["ready"]
    with pytest.raises(ValueError, match="test_missing"):
        checked_harness_runs(production, harness, helper, ["test_missing"])
    with pytest.raises(ValueError, match="differ"):
        checked_harness_runs([dict(production[0], after="changed = True")], harness, helper)
    request.preview.validation.extend(checked_harness_runs(production, harness, helper, ["test_index"]))
    ready = request.readiness_snapshot()
    assert ready["ready"] and ready["metadata"]["test_counts"] == {"disposable": 1}
    assert ready["artifacts"] == [str(root / "index.py")]
    assert not helper.exists() and not (root / "index.py").exists()


def test_wrong_class_in_headless_output_cannot_be_filled_in(tmp_path):
    from tech_connector.scripts.tech_connector_headless import _has_preview_class, _preview_changes_to_code_output
    requested = str(tmp_path / "feature.py")
    other = str(tmp_path / "elsewhere" / "feature.py")
    changes = [dict(path=requested, after="# class Example: pass\n"),
               dict(path=other, after="class Example: pass\n")]
    assert not _has_preview_class(changes, "Example", requested)
    assert _has_preview_class(changes, "Example", other)
    assert other in _preview_changes_to_code_output(changes, requested)


def test_public_workflow_blocks_unverified_internal_success(tmp_path, monkeypatch):
    from tech_connector.services.project_edit_workflow_part_10 import (
        _ProjectEditWorkflowRunner, run_multi_file_project_edit_workflow,
    )

    def internal_success(runner):
        result = candidate(tmp_path, owner="Missing.load")
        runner.implementation_plan = result.implementation_plan
        result.implementation_plan = {}
        return result

    monkeypatch.setattr(_ProjectEditWorkflowRunner, "run", internal_success)
    result = run_multi_file_project_edit_workflow(
        "Implement the helper", project_root=str(tmp_path), selected_model="local")
    assert result.status == "verification_incomplete" and not result.ok
    assert "Missing.load" in str(result.errors)
    assert not result.readiness_snapshot()["ready"]
