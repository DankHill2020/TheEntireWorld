"""Keep project edit entry points compatible and independent of unused phases."""
from __future__ import annotations

import ast
import importlib
from pathlib import Path
import subprocess
import sys

import pytest

from tech_connector.services import project_edit_agent_service, project_edit_workflow_service
from tech_connector.services.project_edit import models, schemas
from tech_connector.services.project_edit.repair.prompts import build_project_edit_class_repair_stage
from tech_connector.services.project_edit.repair.quality import _repair_inferred_collection_type_hints
from tech_connector.services.project_edit.workflow.entry import run_multi_file_project_edit_workflow
from tech_connector.services.project_edit_truth_service import verify_edit


def test_legacy_entry_points_share_implementations():
    from tech_connector.services import project_edit_agent_part_01, project_edit_workflow_part_10

    assert project_edit_agent_service.ProjectEditPlan is project_edit_agent_part_01.ProjectEditPlan
    assert project_edit_workflow_service.ProjectEditPlan is models.ProjectEditPlan
    assert project_edit_agent_service.PROJECT_EDIT_CHANGE_SCHEMA is schemas.PROJECT_EDIT_CHANGE_SCHEMA
    assert project_edit_agent_service.build_project_edit_class_repair_stage is build_project_edit_class_repair_stage
    assert project_edit_workflow_service.run_multi_file_project_edit_workflow is run_multi_file_project_edit_workflow
    assert project_edit_workflow_part_10.run_multi_file_project_edit_workflow is run_multi_file_project_edit_workflow
    assert "build_project_edit_class_repair_stage" in dir(project_edit_agent_service)
    with pytest.raises(AttributeError):
        getattr(project_edit_agent_service, "nonexistent_project_edit_operation")


def test_numbered_files_are_only_compatibility_imports():
    services = Path(models.__file__).resolve().parents[1]
    for path in services.glob("project_edit_*_part_*.py"):
        module = importlib.import_module(f"tech_connector.services.{path.stem}")
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                continue
            assert isinstance(node, (ast.ImportFrom, ast.Import)), path
            if isinstance(node, ast.ImportFrom) and node.module.startswith("tech_connector.services.project_edit."):
                target = importlib.import_module(node.module)
                for alias in node.names:
                    assert getattr(module, alias.asname or alias.name) is getattr(target, alias.name), path


def test_entry_points_do_not_load_execution_phases_on_import():
    script = """
import sys
from tech_connector.services.project_edit_agent_service import ProjectEditPlan, preview_project_edit_agent_response
from tech_connector.services.project_edit_workflow_service import run_multi_file_project_edit_workflow
unused = {'workflow.runner', 'validation.candidate', 'repair.quality', '_agent_exports', '_workflow_exports'}
loaded = [name for name in unused if 'tech_connector.services.project_edit.' + name in sys.modules]
if loaded:
    raise RuntimeError(loaded)
from tech_connector.services.project_edit.workflow.runner import _ProjectEditWorkflowRunner
if 'tech_connector.services.project_edit.workflow.execution_dependencies' in sys.modules:
    raise RuntimeError("Execution helpers loaded before planning")
from tech_connector.services import project_edit_workflow_runner_dependencies as deps
from tech_connector.services.project_edit.apply import apply_project_edit_agent_response
if deps.apply_project_edit_agent_response is not apply_project_edit_agent_response:
    raise RuntimeError("Execution helper resolved to the wrong implementation")
"""
    subprocess.run([sys.executable, "-B", "-c", script], check=True, timeout=30,
                   cwd=Path(models.__file__).resolve().parents[3])


@pytest.mark.parametrize("contract", [None, "Display.render must return plain text."])
def test_single_class_repair_keeps_source_and_approved_contract_separate(contract):
    options = {} if contract is None else {"approved_contract": contract}
    stage = build_project_edit_class_repair_stage(
        [("widget.py", "", "class Display:\n    pass\n")],
        path="widget.py", class_name="Display", objective="Add render()",
        validation_errors=["missing render"], **options,
    )
    assert stage.metadata["approved_contract"] == (contract or "")
    assert "class Display:" in stage.metadata["owner_source"]
    assert "missing render" in stage.user_prompt
    if contract:
        assert contract in stage.user_prompt
        assert contract not in stage.metadata["owner_source"]


def test_collection_repair_follows_the_connected_result_handler():
    source = '''class Source:
    def collect(self):
        rows = []
        rows.append({"name": "example"})
        return rows
class Worker(QThread):
    pass
class Panel:
    def start(self):
        self.job = Worker(operation=Source().collect)
        self.job.result.connect(self.finished)
    def finished(self, result):
        self.display([result])
    def display(self, rows):
        for row in rows:
            print(row)
'''
    files, notes = _repair_inferred_collection_type_hints([("panel.py", "", source)])
    repaired = files[0][2]
    compile(repaired, "panel.py", "exec")
    assert notes
    assert "def finished(self, result: list[dict[str, str]])" in repaired
    assert "self.display(result)" in repaired
    assert "def display(self, rows: list[dict[str, str]])" in repaired


def test_repeated_claims_share_paths_only_within_one_verification(tmp_path, monkeypatch):
    path = tmp_path / "item.py"
    before = "initial = True\n"
    after = "class Item:\n    def read(self): return 1\n"
    path.write_text(before, encoding="utf-8")
    changes = [dict(action="modify", path=str(path), before=before, after=after)]
    plan = dict(files=[dict(path=path.name)], chunks=[
        dict(path=path.name, owner="Item", kind="class"),
        dict(path=path.name, owner="Item.read", kind="method"),
    ])
    resolved = []
    original = Path.resolve

    def trace(self, *args, **kwargs):
        if self == path:
            resolved.append(self)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", trace)
    result = verify_edit(changes, [], project_root=tmp_path, plan=plan)
    assert not result.errors
    assert [item["name"] for item in result.declarations] == ["Item", "Item.read"]
    assert resolved == [path]
    path.write_text("user_edit = True\n", encoding="utf-8")
    stale = verify_edit(changes, [], project_root=tmp_path, plan=plan)
    assert any("differs from the checked revision" in error for error in stale.errors)
    assert resolved == [path, path]
