"""Timed packaged-project soak and golden-frame production qualification."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import subprocess
from time import perf_counter, time_ns
from typing import Any, Mapping

from tech_connector.game_engine.integration.playable_project_qualification_service import (
    load_playable_project_qualification,
    validate_playable_project_qualification,
)
from tech_connector.game_engine.integration.template_visual_performance_qualification_service import (
    _image_metrics,
    _meaningful_image,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.game_engine.integration.qualification_artifact_retention_service import (
    prune_stale_qualification_runs,
)


SCHEMA = "tech_connector.production_soak_golden_qualification.v1"
CORE_VERTICAL_SLICE_TEMPLATES = (
    "third_person/combat",
    "fighting/versus",
    "first_person/arena_shooter",
)
REPRESENTATIVE_TEMPLATES = (
    *CORE_VERTICAL_SLICE_TEMPLATES,
    "first_person/survival_horror",
    "top_down/strategy",
    "side_scroller/platformer",
    "vehicle/offroad",
)


def _percentile(values: list[float], percentile: float) -> float:
    rows = sorted(float(value) for value in values if math.isfinite(float(value)))
    if not rows: return 0.0
    index = min(len(rows) - 1, max(0, math.ceil(percentile / 100.0 * len(rows)) - 1))
    return rows[index]


def _memory_stability(profile: Path) -> dict[str, Any]:
    samples: list[tuple[int, int, int]] = []
    if profile.is_file():
        with profile.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if not line.startswith("{"):
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(row, Mapping) or row.get("type") != "frame":
                    continue
                private, working = row.get("private_bytes"), row.get("working_set_bytes")
                frame = row.get("frame")
                if all(type(v) is int and v > 0 for v in (private, working)) and type(frame) is int:
                    samples.append((frame, private, working))
    third = max(1, len(samples) // 3)
    early = [float(row[1]) for row in samples[:third]]
    late = [float(row[1]) for row in samples[-third:]]
    early_p95 = _percentile(early, 95.0); late_p95 = _percentile(late, 95.0)
    growth = max(0.0, late_p95 - early_p95)
    ratio = late_p95 / early_p95 if early_p95 > 0.0 else float("inf")
    ordered = all(a[0] < b[0] for a, b in zip(samples, samples[1:]))
    peak = max((row[1] for row in samples), default=0)
    # Gate temporary spikes separately from retained heap growth. Neither
    # measurement alone proves a leak.
    spike = peak > max(early_p95 * 1.25, early_p95 + 128 * 1024 * 1024)
    return {
        "ordered_samples": ordered, "private_peak_over_budget": spike,
        "sample_count": len(samples), "private_bytes_p95_early": early_p95,
        "private_bytes_p95_late": late_p95, "private_growth_bytes": growth,
        "private_growth_ratio": ratio,
        "peak_private_bytes": peak,
        "peak_working_set_bytes": max((row[2] for row in samples), default=0),
        "stable": ordered and not spike and len(samples) >= 6 and ratio <= 1.25 and growth <= 128 * 1024 * 1024,
    }


def _finite_state(value: Any) -> bool:
    if isinstance(value, bool) or value is None or isinstance(value, str): return True
    if isinstance(value, (int, float)): return math.isfinite(float(value))
    if isinstance(value, Mapping): return all(_finite_state(key) and _finite_state(item) for key, item in value.items())
    if isinstance(value, (list, tuple)): return all(_finite_state(item) for item in value)
    return False


def _passed_evidence(path: Path, gate_id: str, unreal_reference: str) -> bool:
    try: row = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError): return False
    return bool(
        isinstance(row, Mapping) and row.get("schema") == UNREAL_PARITY_EVIDENCE_SCHEMA
        and row.get("gate_id") == gate_id and row.get("status") == "passed"
        and str(row.get("unreal_reference") or "") == str(unreal_reference)
        and row.get("benchmark_id") and row.get("artifacts")
    )


def _run_soak(package: Path, output: Path, *, seconds: float, timeout_margin: float) -> dict[str, Any]:
    output.mkdir(parents=True, exist_ok=True)
    executable = package / "TCPlayer.exe"; scene = package / "Content" / "main.tcruntime"
    profile = output / "soak-profile.jsonl"; snapshot = output / "soak-snapshot.json"
    screenshot = output / "golden-frame.bmp"
    command = [
        str(executable), "--scene", str(scene), "--renderer", "d3d11", "--require-renderer",
        "--soak-seconds", str(float(seconds)), "--scripted-template-tasks", "--trace-graph",
        # TCPlayer's dimensions describe the Win32 outer window.  Request enough
        # room for a >= 640x360 render client after borders/title chrome.
        "--window-width", "1280", "--window-height", "720", "--log", str(profile),
        "--debug-snapshot", str(snapshot), "--screenshot", str(screenshot), "--screenshot-frame", "60",
    ]
    started = perf_counter()
    try:
        completed = subprocess.run(
            command, cwd=package, capture_output=True, text=True,
            timeout=max(30.0, float(seconds) + float(timeout_margin)), check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        elapsed = perf_counter() - started; timeout_error = ""
    except subprocess.TimeoutExpired as exc:
        completed = subprocess.CompletedProcess(command, 124, exc.stdout or "", exc.stderr or "")
        elapsed = perf_counter() - started; timeout_error = f"TimeoutExpired: {exc}"
    try: state = json.loads(snapshot.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError): state = {}
    memory = _memory_stability(profile)
    image = _image_metrics(screenshot) if screenshot.is_file() else {}
    stdout = str(completed.stdout or ""); stderr = str(completed.stderr or "")
    checks = {
        "clean_exit": completed.returncode == 0,
        "real_duration_completed": elapsed >= float(seconds) * 0.95 and "TC_SOAK_COMPLETE" in stdout,
        "continuous_controls_exercised": stdout.count("TC_TEMPLATE_TASK_INPUT action=") >= 30,
        "snapshot_written": bool(state), "finite_golden_state": bool(state) and _finite_state(state),
        "runtime_operations_executed": bool(dict(state.get("operation_counts") or {})),
        "memory_stable": bool(memory.get("stable")),
        "golden_frame_meaningful": _meaningful_image(image),
        "clean_diagnostics": not stderr.strip() and not timeout_error,
    }
    return {
        "status": "passed" if all(checks.values()) else "failed", "checks": checks,
        "elapsed_seconds": elapsed, "returncode": completed.returncode, "memory": memory,
        "image_metrics": image, "operation_counts": dict(state.get("operation_counts") or {}),
        "frame": state.get("frame"), "profile": str(profile), "snapshot": str(snapshot),
        "screenshot": str(screenshot), "stdout_tail": stdout[-6000:],
        "stderr_tail": stderr[-6000:], "timeout_error": timeout_error,
    }


def qualify_production_soak_golden(
    source_root: str | Path, output_directory: str | Path,
    playable_project_qualification: str | Path, template_task_parity_receipt: str | Path,
    template_visual_performance_receipt: str | Path, *, seconds_per_template: float = 60.0,
    minimum_total_seconds: float = 300.0, timeout_margin: float = 90.0,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Soak representative packaged projects under continuous user input."""
    source = Path(source_root).expanduser().resolve()
    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    playable_path = Path(playable_project_qualification).expanduser().resolve()
    task_path = Path(template_task_parity_receipt).expanduser().resolve()
    visual_path = Path(template_visual_performance_receipt).expanduser().resolve()
    playable = load_playable_project_qualification(playable_path)
    validation = validate_playable_project_qualification(source, playable)
    configured_total = float(seconds_per_template) * len(REPRESENTATIVE_TEMPLATES)
    if configured_total + 1.0e-6 < float(minimum_total_seconds):
        raise ValueError("The configured representative soak duration is shorter than the required total.")
    packages = playable_path.parent / "runs" / str(playable.get("run_id") or "") / "packages"
    run_name = f"run-{time_ns()}"; runs_root = output / "runs"
    prune_stale_qualification_runs(runs_root, keep_run_names=(run_name,))
    run_root = runs_root / run_name; run_root.mkdir(parents=True)
    rows = []
    for qualified_id in REPRESENTATIVE_TEMPLATES:
        package = packages / qualified_id.replace("/", "_")
        result = _run_soak(
            package, run_root / qualified_id.replace("/", "_"),
            seconds=seconds_per_template, timeout_margin=timeout_margin,
        )
        rows.append({"qualified_id": qualified_id, **result})
    actual_total = sum(float(row["elapsed_seconds"]) for row in rows)
    checks = {
        "source_matched_template_matrix": bool(validation.get("valid")),
        "interaction_gate_passed": _passed_evidence(task_path, "templates.task_parity", str(unreal_reference)),
        "visual_performance_gate_passed": _passed_evidence(visual_path, "templates.visual_performance", str(unreal_reference)),
        "representative_project_coverage": {row["qualified_id"] for row in rows} == set(REPRESENTATIVE_TEMPLATES),
        "core_vertical_slice_coverage": set(CORE_VERTICAL_SLICE_TEMPLATES).issubset(
            {row["qualified_id"] for row in rows}
        ),
        "minimum_real_soak_duration": actual_total >= float(minimum_total_seconds) * 0.95,
        "all_representative_soaks_passed": all(row["status"] == "passed" for row in rows),
    }
    passed = all(checks.values()); verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "production_soak_golden_qualification.json"
    receipt_path = output / "production.soak_golden.json"
    metrics = {
        "representative_project_count": len(rows), "configured_total_seconds": configured_total,
        "representative_family_count": len({value.split("/", 1)[0] for value in REPRESENTATIVE_TEMPLATES}),
        "core_vertical_slice_count": len(CORE_VERTICAL_SLICE_TEMPLATES),
        "qualified_template_ids": list(REPRESENTATIVE_TEMPLATES),
        "actual_total_seconds": actual_total,
        "maximum_memory_growth_ratio": max((float(row["memory"]["private_growth_ratio"]) for row in rows), default=0.0),
        "maximum_peak_private_bytes": max((int(row["memory"]["peak_private_bytes"]) for row in rows), default=0),
    }
    report = {
        "schema": SCHEMA, "gate_id": "production.soak_golden", "status": "passed" if passed else "failed",
        "unreal_reference": str(unreal_reference), "benchmark_id": "unreal-5.8-seven-project-core-slice-soak-v2",
        "verified_at": verified_at, "checks": checks, "metrics": metrics,
        "playable_validation": validation, "projects": rows,
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA, "gate_id": "production.soak_golden",
        "status": report["status"], "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"], "verified_at": verified_at, "metrics": metrics,
        "artifacts": [str(report_path), str(run_root), str(playable_path), str(task_path), str(visual_path)],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt_path": str(receipt_path), "receipt": receipt}


__all__ = [
    "CORE_VERTICAL_SLICE_TEMPLATES",
    "REPRESENTATIVE_TEMPLATES",
    "SCHEMA",
    "qualify_production_soak_golden",
]
