from __future__ import annotations

import json
import sys

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.integration import maya_unreal_runtime_qualification_service as service


def test_missing_hosts_remain_not_run(monkeypatch, tmp_path):
    monkeypatch.setattr(service, "find_mayapy_executable", lambda: None)
    monkeypatch.setattr(service, "find_unreal_command_executable", lambda: None)

    receipt = service.qualify_maya_unreal_runtime(tmp_path, include_cook=False, include_runtime=False)

    assert receipt["status"] == "not_run"
    assert receipt["stages"]["maya_roundtrip"]["status"] == "not_run"
    assert receipt["stages"]["unreal_import"]["status"] == "not_run"
    assert receipt["stages"]["unreal_cook"]["status"] == "not_run"
    assert receipt["stages"]["unreal_runtime_map"]["status"] == "not_run"
    assert json.loads((tmp_path / "maya_unreal_runtime_qualification.json").read_text())["schema"] == service.MAYA_UNREAL_RUNTIME_QUALIFICATION_SCHEMA


def test_process_runner_records_success_and_failure(tmp_path):
    passed = service._run_process(
        [sys.executable, "-c", "print('qualified')"],
        cwd=tmp_path,
        environment=dict(__import__("os").environ),
        timeout=10,
        log_path=tmp_path / "passed.log",
    )
    failed = service._run_process(
        [sys.executable, "-c", "raise SystemExit(7)"],
        cwd=tmp_path,
        environment=dict(__import__("os").environ),
        timeout=10,
        log_path=tmp_path / "failed.log",
    )

    assert passed["status"] == "passed"
    assert passed["exit_code"] == 0
    assert "qualified" in (tmp_path / "passed.log").read_text()
    assert failed["status"] == "failed"
    assert failed["exit_code"] == 7


def test_disposable_unreal_project_has_python_and_map_configuration(tmp_path):
    project = tmp_path / "UnrealQualification" / "TCQualification.uproject"
    service._write_unreal_project(project)

    payload = json.loads(project.read_text())
    assert payload["EngineAssociation"] == "5.8"
    assert {plugin["Name"] for plugin in payload["Plugins"]} == {
        "PythonScriptPlugin", "EditorScriptingUtilities",
    }
    assert "GameDefaultMap=/Game/TCQualification/QualificationMap" in (
        project.parent / "Config" / "DefaultEngine.ini"
    ).read_text()


def test_editor_api_exposes_maya_unreal_qualification(tmp_path):
    editor = open_editor_api(tmp_path / "project")
    assert "qualify_maya_unreal_runtime" in editor.capability_contract()["launch_operations"]
