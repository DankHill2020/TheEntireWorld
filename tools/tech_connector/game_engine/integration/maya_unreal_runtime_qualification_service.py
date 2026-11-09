"""Receipt-backed Maya round-trip and Unreal import/cook/runtime qualification."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import time
from typing import Any, Sequence

from tech_connector.game_engine.scene.offline_scene_conversion_service import (
    convert_scene_file_to_tc,
    find_mayapy_executable,
    find_unreal_command_executable,
)


MAYA_UNREAL_RUNTIME_QUALIFICATION_SCHEMA = "tech_connector.maya_unreal_runtime_qualification.v1"


def _not_run(reason: str) -> dict[str, Any]:
    return {"status": "not_run", "reason": reason}


def _run_process(
    command: Sequence[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    timeout: float,
    log_path: Path,
) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        completed = subprocess.run(
            list(command),
            cwd=str(cwd),
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=max(1.0, float(timeout)),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = completed.stdout or ""
        log_path.write_text(output, encoding="utf-8", errors="replace")
        return {
            "status": "passed" if completed.returncode == 0 else "failed",
            "exit_code": int(completed.returncode),
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "log": str(log_path),
            "log_tail": output[-4000:],
        }
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        log_path.write_text(output, encoding="utf-8", errors="replace")
        return {
            "status": "failed",
            "error": f"Process exceeded {float(timeout):g} seconds.",
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "log": str(log_path),
            "log_tail": output[-4000:],
        }


def _read_report(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"status": "failed", "error": f"Expected report was not written: {path}"}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"status": "failed", "error": f"Invalid report {path}: {exc}"}
    return payload if isinstance(payload, dict) else {"status": "failed", "error": "Report root is not an object."}


def _merge_process_report(process: dict[str, Any], report_path: Path) -> dict[str, Any]:
    report = _read_report(report_path)
    status = "passed" if process.get("status") == report.get("status") == "passed" else "failed"
    return {"status": status, "process": process, "receipt": report}


def _write_unreal_project(project: Path) -> None:
    project.parent.mkdir(parents=True, exist_ok=True)
    project.write_text(json.dumps({
        "FileVersion": 3,
        "EngineAssociation": "5.8",
        "Category": "Tech Connector Qualification",
        "Description": "Disposable Maya to Unreal qualification project.",
        "Plugins": [
            {"Name": "PythonScriptPlugin", "Enabled": True},
            {"Name": "EditorScriptingUtilities", "Enabled": True},
        ],
    }, indent=2) + "\n", encoding="utf-8")
    config = project.parent / "Config" / "DefaultEngine.ini"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        "[/Script/EngineSettings.GameMapsSettings]\n"
        "GameDefaultMap=/Game/TCQualification/QualificationMap\n"
        "EditorStartupMap=/Game/TCQualification/QualificationMap\n",
        encoding="utf-8",
    )


def qualify_maya_unreal_runtime(
    output_dir: str | Path,
    *,
    maximum_stage_seconds: float = 300.0,
    include_cook: bool = True,
    include_runtime: bool = True,
) -> dict[str, Any]:
    """Run isolated host processes and record each promotion gate independently."""

    target = Path(output_dir).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    tools_root = Path(__file__).resolve().parents[3]
    mayapy = find_mayapy_executable()
    unreal = find_unreal_command_executable()
    stages: dict[str, dict[str, Any]] = {}
    started = time.perf_counter()

    if mayapy is None:
        stages["maya_roundtrip"] = _not_run("Autodesk Maya mayapy is not installed.")
    else:
        maya_environment = dict(os.environ)
        maya_environment.update({
            "MAYA_APP_DIR": str(target / "maya_app"),
            "MAYA_COMMAND_PORT_FILE": str(target / "maya_port.txt"),
            "MAYA_COMMAND_SESSION_FILE": str(target / "maya_sessions.json"),
            "TEMP": str(target / "temp"),
            "TMP": str(target / "temp"),
        })
        (target / "temp").mkdir(exist_ok=True)
        maya_report = target / "maya_roundtrip_report.json"
        process = _run_process(
            [
                str(mayapy),
                str(Path(__file__).with_name("maya_unreal_maya_roundtrip_worker.py")),
                "--output", str(target),
            ],
            cwd=tools_root,
            environment=maya_environment,
            timeout=maximum_stage_seconds,
            log_path=target / "maya_roundtrip.log",
        )
        stages["maya_roundtrip"] = _merge_process_report(process, maya_report)

    source_scene = target / "maya_roundtrip_source.ma"
    tc_scene = target / "maya_roundtrip.tcscene"
    if stages.get("maya_roundtrip", {}).get("status") != "passed":
        stages["tc_scene_conversion"] = _not_run("Maya round trip did not pass.")
    else:
        conversion_started = time.perf_counter()
        try:
            converted = convert_scene_file_to_tc(
                source_scene,
                tc_scene,
                timeout=maximum_stage_seconds,
            )
            payload = json.loads(converted.read_text(encoding="utf-8"))
            stages["tc_scene_conversion"] = {
                "status": "passed",
                "elapsed_ms": round((time.perf_counter() - conversion_started) * 1000.0, 3),
                "scene": str(converted),
                "schema": payload.get("schema"),
                "node_count": len(payload.get("nodes") or []),
            }
        except Exception as exc:
            stages["tc_scene_conversion"] = {
                "status": "failed",
                "elapsed_ms": round((time.perf_counter() - conversion_started) * 1000.0, 3),
                "error": f"{type(exc).__name__}: {exc}",
            }

    unreal_project = target / "UnrealQualification" / "TCQualification.uproject"
    _write_unreal_project(unreal_project)
    unreal_base_flags = [
        "-unattended", "-nop4", "-nosplash", "-nullrhi", "-nosound",
        "-ddc=InstalledNoZenLocalFallback",
        f"-LocalDataCachePath={target / 'unreal_cache' / 'DDC'}",
        f"-ZenDataPath={target / 'unreal_cache' / 'Zen'}",
    ]
    unreal_environment = dict(os.environ)
    unreal_environment.update({
        "TC_TOOLS_ROOT": str(tools_root),
        "TC_QUALIFICATION_FBX": str(target / "maya_roundtrip.fbx"),
        "TEMP": str(target / "temp"),
        "TMP": str(target / "temp"),
    })

    if unreal is None:
        stages["unreal_import"] = _not_run("UnrealEditor-Cmd is not installed.")
    elif stages.get("maya_roundtrip", {}).get("status") != "passed":
        stages["unreal_import"] = _not_run("Maya FBX round trip did not pass.")
    else:
        import_report = target / "unreal_import_report.json"
        unreal_environment["TC_QUALIFICATION_REPORT"] = str(import_report)
        process = _run_process(
            [
                str(unreal), str(unreal_project),
                f"-ExecutePythonScript={Path(__file__).with_name('maya_unreal_import_worker.py')}",
                *unreal_base_flags,
            ],
            cwd=unreal_project.parent,
            environment=unreal_environment,
            timeout=maximum_stage_seconds,
            log_path=target / "unreal_import.log",
        )
        stages["unreal_import"] = _merge_process_report(process, import_report)

    import_receipt = stages.get("unreal_import", {}).get("receipt") or {}
    asset_path = str(import_receipt.get("asset_path") or "")
    level_path = str(import_receipt.get("level_path") or "")
    if stages.get("unreal_import", {}).get("status") != "passed":
        stages["unreal_fresh_reopen"] = _not_run("Unreal import did not pass.")
    else:
        reopen_report = target / "unreal_reopen_report.json"
        unreal_environment.update({
            "TC_QUALIFICATION_REPORT": str(reopen_report),
            "TC_QUALIFICATION_ASSET": asset_path,
            "TC_QUALIFICATION_LEVEL": level_path,
        })
        process = _run_process(
            [
                str(unreal), str(unreal_project),
                f"-ExecutePythonScript={Path(__file__).with_name('maya_unreal_reopen_worker.py')}",
                *unreal_base_flags,
            ],
            cwd=unreal_project.parent,
            environment=unreal_environment,
            timeout=maximum_stage_seconds,
            log_path=target / "unreal_reopen.log",
        )
        stages["unreal_fresh_reopen"] = _merge_process_report(process, reopen_report)

    if not include_cook:
        stages["unreal_cook"] = _not_run("Cook was disabled by the caller.")
    elif stages.get("unreal_fresh_reopen", {}).get("status") != "passed":
        stages["unreal_cook"] = _not_run("Fresh Unreal reopen did not pass.")
    else:
        process = _run_process(
            [
                str(unreal), str(unreal_project), "-run=Cook",
                "-TargetPlatform=Windows", "-CookAll", "-Unversioned",
                *unreal_base_flags,
            ],
            cwd=unreal_project.parent,
            environment=unreal_environment,
            timeout=maximum_stage_seconds,
            log_path=target / "unreal_cook.log",
        )
        cooked_assets = sorted(str(path) for path in (unreal_project.parent / "Saved" / "Cooked").rglob("*.uasset"))
        process["cooked_asset_count"] = len(cooked_assets)
        process["cooked_assets"] = cooked_assets
        if process["status"] == "passed" and not cooked_assets:
            process["status"] = "failed"
            process["error"] = "Cook exited successfully but produced no cooked assets."
        stages["unreal_cook"] = process

    if not include_runtime:
        stages["unreal_runtime_map"] = _not_run("Runtime launch was disabled by the caller.")
    elif stages.get("unreal_cook", {}).get("status") != "passed":
        stages["unreal_runtime_map"] = _not_run("Unreal cook did not pass.")
    else:
        stages["unreal_runtime_map"] = _run_process(
            [
                str(unreal), str(unreal_project), level_path,
                "-game", "-unattended", "-nosplash", "-nullrhi", "-nosound",
                "-ExecCmds=quit",
            ],
            cwd=unreal_project.parent,
            environment=unreal_environment,
            timeout=maximum_stage_seconds,
            log_path=target / "unreal_runtime.log",
        )

    required = ["maya_roundtrip", "tc_scene_conversion", "unreal_import", "unreal_fresh_reopen"]
    if include_cook:
        required.append("unreal_cook")
    if include_runtime:
        required.append("unreal_runtime_map")
    statuses = [stages[name]["status"] for name in required]
    status = "passed" if all(value == "passed" for value in statuses) else (
        "not_run" if all(value == "not_run" for value in statuses) else "failed"
    )
    receipt = {
        "schema": MAYA_UNREAL_RUNTIME_QUALIFICATION_SCHEMA,
        "status": status,
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
        "maya_executable": str(mayapy or ""),
        "unreal_executable": str(unreal or ""),
        "stages": stages,
        "qualification_boundary": (
            "A pass covers this isolated static-mesh fixture and these exact host versions; "
            "it does not establish skeletal, animation, material, Niagara, Blueprint or arbitrary-project parity."
        ),
    }
    report_path = target / "maya_unreal_runtime_qualification.json"
    report_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt["report"] = str(report_path)
    return receipt


__all__ = ["MAYA_UNREAL_RUNTIME_QUALIFICATION_SCHEMA", "qualify_maya_unreal_runtime"]
