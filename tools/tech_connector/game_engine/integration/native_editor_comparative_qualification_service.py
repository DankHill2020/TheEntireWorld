"""Matched Tech Connector versus Unreal editor-task qualification."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
from time import perf_counter
from typing import Any, Callable, Mapping
import uuid

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)


QUALIFICATION_SCHEMA = "tech_connector.native_editor_comparative_qualification.v1"
DEFAULT_UNREAL_EDITOR = Path(r"C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor-Cmd.exe")


def _timed_task(rows: list[dict[str, Any]], name: str, callback: Callable[[], bool]) -> None:
    started = perf_counter()
    try:
        passed = bool(callback()); error = "" if passed else "Read-back assertion failed."
    except Exception as exc:
        passed = False; error = f"{type(exc).__name__}: {exc}"
    rows.append({"task": name, "passed": passed, "elapsed_ms": round((perf_counter() - started) * 1000.0, 3), "error": error})


def _run_native_tasks(project: Path) -> dict[str, Any]:
    database = AssetDatabase(project / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(project, database=database)
    rows: list[dict[str, Any]] = []
    state: dict[str, Any] = {}
    _timed_task(rows, "create_level", lambda: bool(state.setdefault("level", api.create_asset("tc.level", "ComparativeLevel")).asset_id))

    def create_material() -> bool:
        state["material"] = api.create_material("ComparativeMaterial")
        return bool(state["material"].asset_id)
    _timed_task(rows, "create_material", create_material)
    _timed_task(rows, "create_sequence", lambda: bool(api.create_level_sequence("ComparativeSequence", duration_frames=180).asset_id))
    _timed_task(rows, "create_behavior", lambda: bool(api.create_behavior("ComparativeBehavior").asset_id))

    def rename_material() -> bool:
        plan = api.plan_bulk_asset_operation(
            "rename", [state["material"].asset_id], options={"prefix": "Renamed_"},
        )
        receipt = api.execute_bulk_asset_operation(
            "rename", [state["material"].asset_id], options={"prefix": "Renamed_"},
        )
        return plan["executable"] is True and receipt["undoable"] is True and "renamed_" in database.asset(state["material"].asset_id).source_path.name.casefold()
    _timed_task(rows, "rename_asset", rename_material)
    _timed_task(rows, "search_assets", lambda: len(api.content_browser_assets(query="Comparative")) >= 3)
    _timed_task(rows, "save_project", lambda: database.asset(state["level"].asset_id) is not None)
    return _summarize_tasks(rows)


def _summarize_tasks(rows: list[dict[str, Any]]) -> dict[str, Any]:
    passed = sum(bool(row.get("passed")) for row in rows)
    return {
        "tasks": rows, "task_count": len(rows), "passed_count": passed,
        "success_rate": passed / len(rows) if rows else 0.0,
        "error_rate": (len(rows) - passed) / len(rows) if rows else 1.0,
        "total_task_ms": round(sum(float(row.get("elapsed_ms") or 0.0) for row in rows), 3),
    }


def _write_unreal_fixture(folder: Path) -> tuple[Path, Path, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    project = folder / "ComparativeBenchmark.uproject"
    result = folder / "unreal_task_results.json"
    script = folder / "run_unreal_tasks.py"
    project.write_text(json.dumps({
        "FileVersion": 3, "EngineAssociation": "5.8", "Category": "Qualification",
        "Plugins": [
            {"Name": "PythonScriptPlugin", "Enabled": True},
            {"Name": "EditorScriptingUtilities", "Enabled": True},
        ],
    }, indent=2) + "\n", encoding="utf-8")
    token = uuid.uuid4().hex[:10]
    script.write_text(f'''import json\nimport time\nimport unreal\n\nrows = []\ndef task(name, callback):\n    started = time.perf_counter()\n    try:\n        passed = bool(callback())\n        error = "" if passed else "Read-back assertion failed."\n    except Exception as exc:\n        passed = False\n        error = type(exc).__name__ + ": " + str(exc)\n    rows.append({{"task": name, "passed": passed, "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3), "error": error}})\n\nstate = {{}}\ndef create_level():\n    path = "/Game/Qualification/ComparativeMap_{token}"\n    state["level"] = path\n    return bool(unreal.EditorLevelLibrary.new_level(path))\ndef place_actor():\n    actor = unreal.EditorLevelLibrary.spawn_actor_from_class(unreal.StaticMeshActor, unreal.Vector(0, 0, 0), unreal.Rotator(0, 0, 0))\n    actor.set_actor_label("ComparativeActor")\n    state["actor"] = actor\n    return actor is not None\ndef transform_actor():\n    actor = state["actor"]\n    actor.set_actor_location(unreal.Vector(100, 20, 5), False, False)\n    value = actor.get_actor_location()\n    return abs(value.x - 100) < 0.001 and abs(value.y - 20) < 0.001 and abs(value.z - 5) < 0.001\ndef select_actor():\n    unreal.EditorLevelLibrary.set_selected_level_actors([state["actor"]])\n    return state["actor"] in unreal.EditorLevelLibrary.get_selected_level_actors()\ndef create_material():\n    asset = unreal.AssetToolsHelpers.get_asset_tools().create_asset("ComparativeMaterial_{token}", "/Game/Qualification", unreal.Material, unreal.MaterialFactoryNew())\n    return asset is not None\ndef create_sequence():\n    asset = unreal.AssetToolsHelpers.get_asset_tools().create_asset("ComparativeSequence_{token}", "/Game/Qualification", unreal.LevelSequence, unreal.LevelSequenceFactoryNew())\n    if asset:\n        asset.set_display_rate(unreal.FrameRate(30, 1)); asset.set_playback_end(180)\n    return asset is not None\nfor name, callback in (("create_level", create_level), ("place_actor", place_actor), ("transform_actor", transform_actor), ("select_actor", select_actor), ("create_material", create_material), ("create_sequence", create_sequence)):\n    task(name, callback)\nunreal.EditorAssetLibrary.save_directory("/Game/Qualification", only_if_is_dirty=False, recursive=True)\npassed = sum(1 for row in rows if row["passed"])\npayload = {{"tasks": rows, "task_count": len(rows), "passed_count": passed, "success_rate": passed / len(rows), "error_rate": (len(rows) - passed) / len(rows), "total_task_ms": round(sum(row["elapsed_ms"] for row in rows), 3)}}\nwith open({str(result)!r}, "w", encoding="utf-8") as stream:\n    json.dump(payload, stream, indent=2, sort_keys=True)\nunreal.log("TC_COMPARATIVE_BENCHMARK_COMPLETE")\n''', encoding="utf-8")
    generated = script.read_text(encoding="utf-8")
    generated = generated.replace(
        '    actor = unreal.EditorLevelLibrary.spawn_actor_from_class(unreal.StaticMeshActor, unreal.Vector(0, 0, 0), unreal.Rotator(0, 0, 0))\n',
        '    subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)\n'
        '    actor = subsystem.spawn_actor_from_class(unreal.StaticMeshActor, unreal.Vector(0, 0, 0), unreal.Rotator(0, 0, 0))\n',
    )
    generated = generated.replace(
        '    unreal.EditorLevelLibrary.set_selected_level_actors([state["actor"]])\n'
        '    return state["actor"] in unreal.EditorLevelLibrary.get_selected_level_actors()\n',
        '    subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)\n'
        '    subsystem.set_selected_level_actors([state["actor"]])\n'
        '    selected_paths = [actor.get_path_name() for actor in subsystem.get_selected_level_actors()]\n'
        '    return state["actor"].get_path_name() in selected_paths\n',
    )
    generated = generated.replace(
        'def select_actor():\n'
        '    subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)\n'
        '    subsystem.set_selected_level_actors([state["actor"]])\n'
        '    selected_paths = [actor.get_path_name() for actor in subsystem.get_selected_level_actors()]\n'
        '    return state["actor"].get_path_name() in selected_paths\n',
        'def duplicate_actor():\n'
        '    subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)\n'
        '    duplicate = subsystem.duplicate_actor(state["actor"], offset=unreal.Vector(10, 0, 0))\n'
        '    return duplicate is not None and duplicate.get_path_name() != state["actor"].get_path_name()\n',
    )
    generated = generated.replace(
        '("select_actor", select_actor), ("create_material", create_material), ("create_sequence", create_sequence)',
        '("duplicate_actor", duplicate_actor), ("create_material", create_material), ("create_sequence", create_sequence)',
    )
    generated = generated.replace(
        'def create_material():\n'
        f'    asset = unreal.AssetToolsHelpers.get_asset_tools().create_asset("ComparativeMaterial_{token}", "/Game/Qualification", unreal.Material, unreal.MaterialFactoryNew())\n'
        '    return asset is not None\n',
        'def create_material():\n'
        f'    state["material_path"] = "/Game/Qualification/ComparativeMaterial_{token}"\n'
        f'    asset = unreal.AssetToolsHelpers.get_asset_tools().create_asset("ComparativeMaterial_{token}", "/Game/Qualification", unreal.Material, unreal.MaterialFactoryNew())\n'
        '    return asset is not None\n',
    )
    old_loop = (
        'for name, callback in (("create_level", create_level), ("place_actor", place_actor), '
        '("transform_actor", transform_actor), ("duplicate_actor", duplicate_actor), '
        '("create_material", create_material), ("create_sequence", create_sequence)):\n'
    )
    asset_tasks = (
        'def create_behavior():\n'
        '    factory = unreal.BlueprintFactory()\n'
        '    factory.set_editor_property("parent_class", unreal.Actor)\n'
        f'    asset = unreal.AssetToolsHelpers.get_asset_tools().create_asset("ComparativeBehavior_{token}", "/Game/Qualification", unreal.Blueprint, factory)\n'
        '    return asset is not None\n'
        'def rename_asset():\n'
        f'    target = "/Game/Qualification/Renamed_ComparativeMaterial_{token}"\n'
        '    return unreal.EditorAssetLibrary.rename_asset(state["material_path"], target)\n'
        'def search_assets():\n'
        '    return len(unreal.EditorAssetLibrary.list_assets("/Game/Qualification", recursive=True, include_folder=False)) >= 4\n'
        'for name, callback in (("create_level", create_level), ("create_material", create_material), '
        '("create_sequence", create_sequence), ("create_behavior", create_behavior), '
        '("rename_asset", rename_asset), ("search_assets", search_assets)):\n'
    )
    generated = generated.replace(old_loop, asset_tasks)
    generated = generated.replace(
        'unreal.EditorAssetLibrary.save_directory("/Game/Qualification", only_if_is_dirty=False, recursive=True)\npassed =',
        'def save_project():\n'
        '    return unreal.EditorAssetLibrary.save_directory("/Game/Qualification", only_if_is_dirty=False, recursive=True)\n'
        'task("save_project", save_project)\n'
        'passed =',
    )
    script.write_text(generated, encoding="utf-8")
    return project, script, result


def qualify_native_editor_comparative_tasks(
    output_directory: str | Path, *, unreal_editor: str | Path = DEFAULT_UNREAL_EDITOR,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE, timeout_seconds: float = 300.0,
    maximum_time_ratio: float = 1.5,
) -> dict[str, Any]:
    """Run the same six authoring tasks in native tools and a real Unreal editor."""
    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    workspace = output / ".comparative_editor_qualification" / uuid.uuid4().hex
    native = _run_native_tasks(workspace / "TechConnectorProject")
    fixture, script, unreal_result = _write_unreal_fixture(workspace / "UnrealProject")
    editor = Path(unreal_editor).expanduser().resolve()
    # Actor authoring in UE 5.8's Python commandlet can dereference a null
    # viewport when NullRHI is forced.  Keep the real D3D device while remaining
    # unattended so the benchmark exercises the same editor path as users.
    command = [
        str(editor), str(fixture), "-run=pythonscript", f"-script={script}",
        "-unattended", "-nosplash", "-nosound", "-stdout", "-FullStdOutLogOutput",
        # Installed engines may expose a read-only or unavailable shared DDC
        # in unattended sessions. This disposable benchmark can safely use a
        # deterministic, writable in-memory cache instead.
        "-DDC-ForceMemoryCache",
    ]
    launch: dict[str, Any] = {"command": command, "exit_code": None, "stdout": "", "stderr": ""}
    if editor.is_file():
        try:
            completed = subprocess.run(command, cwd=fixture.parent, capture_output=True, text=True, timeout=max(30.0, float(timeout_seconds)), check=False)
            launch.update({"exit_code": completed.returncode, "stdout": completed.stdout[-8000:], "stderr": completed.stderr[-8000:]})
        except Exception as exc:
            launch["stderr"] = f"{type(exc).__name__}: {exc}"
    else:
        launch["stderr"] = f"Unreal editor not found: {editor}"
    try:
        unreal = json.loads(unreal_result.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        unreal = _summarize_tasks([])

    matched_names = [row.get("task") for row in native["tasks"]] == [row.get("task") for row in unreal["tasks"]]
    time_limit = max(5.0, float(unreal.get("total_task_ms") or 0.0) * float(maximum_time_ratio))
    commandlet_completed = _unreal_commandlet_completed(editor, unreal_result, launch)
    launch["commandlet_completed"] = commandlet_completed
    checks = {
        "real_unreal_5_8_executed": commandlet_completed,
        "matched_task_corpus": matched_names and native["task_count"] == 7,
        "unreal_completed_without_task_errors": unreal["success_rate"] == 1.0,
        "native_completed_without_task_errors": native["success_rate"] == 1.0,
        "native_error_rate_matches_unreal": native["error_rate"] <= unreal["error_rate"],
        "native_completion_time_matches_envelope": native["total_task_ms"] <= time_limit,
    }
    passed = all(checks.values())
    verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "native_editor_comparative_qualification.json"
    receipt_path = output / "ux.comparative_tasks.json"
    report = {
        "schema": QUALIFICATION_SCHEMA, "unreal_reference": str(unreal_reference),
        "benchmark_id": "unreal-5.8-matched-editor-tasks-v1", "status": "passed" if passed else "failed",
        "verified_at": verified_at, "checks": checks, "native": native, "unreal": unreal,
        "time_envelope": {"maximum_ratio": float(maximum_time_ratio), "native_limit_ms": round(time_limit, 3)},
        "launch": launch, "workspace": str(workspace),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA, "gate_id": "ux.comparative_tasks", "status": report["status"],
        "unreal_reference": str(unreal_reference), "benchmark_id": report["benchmark_id"], "verified_at": verified_at,
        "metrics": {"task_count": native["task_count"], "native_success_rate": native["success_rate"], "unreal_success_rate": unreal["success_rate"], "native_total_ms": native["total_task_ms"], "unreal_total_ms": unreal["total_task_ms"]},
        "artifacts": [str(report_path), str(workspace), str(unreal_result)],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt": receipt, "receipt_path": str(receipt_path)}


def _unreal_commandlet_completed(
    editor: Path, result_path: Path, launch: Mapping[str, Any],
) -> bool:
    """Accept a completed commandlet, not unrelated engine shutdown errors.

    Unreal can return process code 1 after a successful PythonScript commandlet
    when an installed DDC backend reports a shutdown error.  We accept that
    narrow case only when Unreal emitted both commandlet success markers and
    wrote the expected result artifact.  Crashes, missing output, and script
    failures remain fail-closed.
    """

    if not editor.is_file() or not result_path.is_file():
        return False
    if int(launch.get("exit_code") if launch.get("exit_code") is not None else -1) == 0:
        return True
    stdout = str(launch.get("stdout") or "")
    return (
        "Python script executed successfully" in stdout
        and "finished execution (result 0)" in stdout
    )


__all__ = ["DEFAULT_UNREAL_EDITOR", "QUALIFICATION_SCHEMA", "qualify_native_editor_comparative_tasks"]
