from pathlib import Path

from tech_connector.game_engine.integration.native_editor_comparative_qualification_service import (
    _unreal_commandlet_completed,
    _run_native_tasks,
    qualify_native_editor_comparative_tasks,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import build_unreal_parity_scorecard


def test_native_side_completes_matched_editor_task_corpus(tmp_path):
    result = _run_native_tasks(tmp_path / "project")

    assert result["task_count"] == 7
    assert result["success_rate"] == 1.0, result["tasks"]
    assert result["error_rate"] == 0.0


def test_comparative_gate_fails_closed_without_real_unreal_execution(tmp_path):
    result = qualify_native_editor_comparative_tasks(
        tmp_path / "qualification", unreal_editor=tmp_path / "missing-editor.exe", timeout_seconds=30,
    )

    assert result["status"] == "failed"
    assert result["checks"]["real_unreal_5_8_executed"] is False
    assert result["receipt"]["status"] == "failed"
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=[result["receipt"]])
    editor = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "traditional_editor_ux")
    gate = next(row for row in editor["gates"] if row["gate_id"] == "ux.comparative_tasks")
    assert gate["status"] == "blocked"


def test_comparative_unreal_launch_uses_writable_memory_ddc(tmp_path, monkeypatch):
    import tech_connector.game_engine.integration.native_editor_comparative_qualification_service as service

    captured = {}

    class Completed:
        returncode = 1
        stdout = ""
        stderr = "stopped after command capture"

    def run(command, **_kwargs):
        captured["command"] = list(command)
        return Completed()

    fake_editor = tmp_path / "UnrealEditor-Cmd.exe"
    fake_editor.write_bytes(b"fixture")
    monkeypatch.setattr(service.subprocess, "run", run)

    result = service.qualify_native_editor_comparative_tasks(
        tmp_path / "out", unreal_editor=fake_editor, timeout_seconds=30.0,
    )

    assert result["status"] == "failed"
    assert "-DDC-ForceMemoryCache" in captured["command"]


def test_commandlet_success_markers_allow_unrelated_shutdown_error_only_with_result(tmp_path):
    editor = tmp_path / "UnrealEditor-Cmd.exe"
    result = tmp_path / "unreal_task_results.json"
    editor.write_bytes(b"fixture")
    result.write_text('{"task_count":7}', encoding="utf-8")
    launch = {
        "exit_code": 1,
        "stdout": (
            "LogPythonScriptCommandlet: Display: Python script executed successfully\n"
            "Commandlet PythonScriptCommandlet_0 finished execution (result 0)\n"
            "LogDerivedDataCache: Error: read-only installed cache"
        ),
    }

    assert _unreal_commandlet_completed(editor, result, launch) is True
    result.unlink()
    assert _unreal_commandlet_completed(editor, result, launch) is False
    result.write_text("{}", encoding="utf-8")
    launch["stdout"] = "Fatal error"
    assert _unreal_commandlet_completed(editor, result, launch) is False


def test_comparative_qualification_is_exposed_by_public_api(tmp_path):
    from tech_connector.api import qualify_native_editor_comparative_tasks as qualify

    result = qualify(tmp_path / "public", unreal_editor=Path(tmp_path / "missing.exe"), timeout_seconds=30)

    assert result["status"] == "failed"
    assert result["receipt"]["gate_id"] == "ux.comparative_tasks"
