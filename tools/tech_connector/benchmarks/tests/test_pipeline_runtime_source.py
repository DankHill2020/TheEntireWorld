from __future__ import annotations

import json
from pathlib import Path

from tech_connector.app.main_window_workflows import MainWindowWorkflowsMixin
from tech_connector.bridges.maya.maya_bridge import _captured_maya_output_has_error


def test_pipeline_runtime_source_is_valid_python_for_windows_paths(tmp_path: Path):
    source = MainWindowWorkflowsMixin._pipeline_runtime_source(
        object(),
        "def build(value=0):\n    return {'value': value + 1}\n",
        "build",
        {"value": 3},
        tmp_path,
    )

    compile(source, "<pipeline-runtime-test>", "exec")


def test_pipeline_runtime_source_executes_and_returns_envelope(tmp_path: Path, capsys):
    source = MainWindowWorkflowsMixin._pipeline_runtime_source(
        object(),
        "def build(value=0):\n    print('running in host')\n    return {'value': value + 1}\n",
        "build",
        {"value": 3},
        tmp_path,
    )

    namespace: dict[str, object] = {}
    exec(compile(source, "<pipeline-runtime-test>", "exec"), namespace, namespace)

    output = capsys.readouterr().out
    payload = output.split("__AI_STUDIO_PIPELINE_JSON_START__", 1)[1]
    payload = payload.split("__AI_STUDIO_PIPELINE_JSON_END__", 1)[0].strip()
    envelope = json.loads(payload)
    assert envelope["ok"] is True
    assert envelope["result"] == {"value": 4}
    assert envelope["stdout"] == "running in host\n"


def test_maya_bridge_accepts_successful_pipeline_envelope_with_error_field():
    output = """__AI_STUDIO_PIPELINE_JSON_START__
{"ok": true, "result": {"joint_count": 12}, "error": null, "traceback": null}
__AI_STUDIO_PIPELINE_JSON_END__"""

    assert _captured_maya_output_has_error(output) is False


def test_maya_bridge_rejects_failed_pipeline_envelope():
    output = """__AI_STUDIO_PIPELINE_JSON_START__
{"ok": false, "result": null, "error": "rig failed", "traceback": "Traceback"}
__AI_STUDIO_PIPELINE_JSON_END__"""

    assert _captured_maya_output_has_error(output) is True
