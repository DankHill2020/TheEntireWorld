"""Executable qualification for repository edit, validation, repair, and safe preview."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.models.constants import temp_output_path


QUALIFICATION_SCHEMA = "tech_connector.prompt_multistep_recovery_qualification.v1"


def qualify_prompt_multistep_recovery(
    output_directory: str | Path,
    *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
    timeout_seconds: float = 60.0,
) -> dict[str, Any]:
    """Run a real two-file repair through plan, approval, validation, retry, and tests."""

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    source_root = Path(__file__).resolve().parents[3]
    script = source_root / "tech_connector" / "scripts" / "run_project_edit_ui_stress.py"
    environment = dict(os.environ)
    environment["TECH_CONNECTOR_STRESS_CASES"] = "preferences_manager_atomic_write"
    environment.setdefault("QT_QPA_PLATFORM", "offscreen")
    completed = subprocess.run(
        [sys.executable, str(script)], cwd=str(source_root), env=environment,
        capture_output=True, text=True, timeout=max(10.0, float(timeout_seconds)),
    )
    raw_results_path = temp_output_path("project_edit_ui_stress_results.json", subdir="reports")
    try:
        results = json.loads(raw_results_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        results = []
    result = dict(results[0]) if len(results) == 1 and isinstance(results[0], dict) else {}
    audit = dict(dict(result.get("stage_audit") or {}).get("summary") or {})
    runtime = dict(result.get("runtime_verification") or {})
    timeline = [str(row.get("message") or "") for row in result.get("status_timeline") or () if isinstance(row, dict)]
    response = str(result.get("response_excerpt") or "")
    code_outputs = [Path(value) for value in result.get("code_outputs") or ()]
    tasks = {
        "repository_index_and_dependency_trace": any("dependency graph" in line.casefold() for line in completed.stdout.splitlines()),
        "single_apply_approval_boundary": bool(
            result.get("preview_ready")
            and not any("Awaiting approval" in row for row in timeline)
            and not any("Approving the exact persisted implementation plan" in row for row in timeline)
            and "project files have not been saved" in response
        ),
        "multi_file_production_and_test_change": result.get("change_count") == 2 and len(code_outputs) == 2,
        "failure_driven_iterative_repair": (
            any("blocked runtime execution" in row for row in timeline)
            and sum("Repair pass focus" in row for row in timeline) >= 2
            and any("0 remaining semantic requirement issue" in row for row in timeline)
        ),
        "generated_tests_execute": bool(runtime.get("ran") and runtime.get("ok") and int(runtime.get("ran_tests") or 0) >= 4),
        "all_quality_contracts_pass": bool(audit.get("quality_gate_ok") and audit.get("runtime_unittest_ok") and audit.get("status") == "clean"),
        "safe_preview_without_source_write": bool(
            result.get("preview_ready") and not result.get("blocked")
            and "46/46 passed" in response and "project files have not been saved" in response
        ),
        "bounded_completion": 0.0 < float(result.get("elapsed_seconds") or 0.0) <= 30.0,
        "validated_output_artifacts": bool(code_outputs and all(path.is_file() for path in code_outputs)),
        "runner_completed_cleanly": completed.returncode == 0,
    }
    passed = bool(tasks) and all(tasks.values())
    verified_at = datetime.now(timezone.utc).isoformat()
    stdout_path = output / "prompt_multistep_recovery.stdout.txt"
    stderr_path = output / "prompt_multistep_recovery.stderr.txt"
    stdout_path.write_text(completed.stdout, encoding="utf-8")
    stderr_path.write_text(completed.stderr, encoding="utf-8")
    captured_results_path = output / "prompt_multistep_recovery.results.json"
    if raw_results_path.is_file():
        shutil.copy2(raw_results_path, captured_results_path)
    else:
        captured_results_path.write_text("[]\n", encoding="utf-8")
    captured_outputs: list[Path] = []
    captured_output_root = output / "code_outputs"
    captured_output_root.mkdir(parents=True, exist_ok=True)
    for index, source_path in enumerate(code_outputs, start=1):
        if not source_path.is_file():
            continue
        destination = captured_output_root / f"{index:02d}_{source_path.name}"
        shutil.copy2(source_path, destination)
        captured_outputs.append(destination)
    report_path = output / "prompt_multistep_recovery.json"
    receipt_path = output / "prompt.multistep_recovery.json"
    report = {
        "schema": QUALIFICATION_SCHEMA,
        "unreal_reference": str(unreal_reference),
        "benchmark_id": "codex-style-multifile-repair-v1",
        "status": "passed" if passed else "failed",
        "verified_at": verified_at,
        "tasks": tasks,
        "success_rate": sum(bool(value) for value in tasks.values()) / len(tasks),
        "elapsed_seconds": float(result.get("elapsed_seconds") or 0.0),
        "runtime_tests": int(runtime.get("ran_tests") or 0),
        "workflow_checks": 46 if "46/46 passed" in response else 0,
        "return_code": completed.returncode,
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA,
        "gate_id": "prompt.multistep_recovery",
        "status": report["status"],
        "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"],
        "verified_at": verified_at,
        "metrics": {
            "success_rate": report["success_rate"], "task_count": len(tasks),
            "elapsed_seconds": report["elapsed_seconds"], "runtime_tests": report["runtime_tests"],
            "workflow_checks": report["workflow_checks"],
        },
        "artifacts": [
            str(report_path), str(captured_results_path), str(stdout_path), str(stderr_path),
            *[str(path) for path in captured_outputs],
        ],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt": receipt, "receipt_path": str(receipt_path)}


__all__ = ["QUALIFICATION_SCHEMA", "qualify_prompt_multistep_recovery"]
