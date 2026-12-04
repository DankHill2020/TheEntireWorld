"""Real Unreal 5.8 visual/performance comparison for packaged templates."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import subprocess
from time import time_ns
from typing import Any, Mapping

from PIL import Image, ImageFilter, ImageStat

from tech_connector.game_engine.integration.playable_project_qualification_service import (
    load_playable_project_qualification,
    validate_playable_project_qualification,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.game_engine.integration.qualification_artifact_retention_service import (
    prune_stale_qualification_runs,
)


SCHEMA = "tech_connector.template_visual_performance_qualification.v1"
DEFAULT_UNREAL_EDITOR = Path(r"C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor-Cmd.exe")


def _image_metrics(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    with Image.open(source) as image:
        original_size = image.size
        rgb = image.convert("RGB").resize((320, 180))
    luminance = rgb.convert("L")
    statistics = ImageStat.Stat(luminance)
    histogram = luminance.histogram(); total = max(1, sum(histogram))
    entropy = -sum((count / total) * math.log2(count / total) for count in histogram if count)
    edges = luminance.filter(ImageFilter.FIND_EDGES)
    edge_fraction = sum(value >= 24 for value in edges.getdata()) / float(320 * 180)
    return {
        "width": int(original_size[0]), "height": int(original_size[1]),
        "luminance_mean": float(statistics.mean[0]),
        "luminance_stddev": float(statistics.stddev[0]),
        "luminance_entropy": float(entropy), "edge_fraction": float(edge_fraction),
        "populated_luminance_bins": sum(count > 0 for count in histogram),
    }


def _meaningful_image(metrics: Mapping[str, Any]) -> bool:
    return (
        int(metrics.get("width") or 0) >= 640 and int(metrics.get("height") or 0) >= 360
        and float(metrics.get("luminance_stddev") or 0.0) >= 8.0
        and float(metrics.get("luminance_entropy") or 0.0) >= 0.5
        and float(metrics.get("edge_fraction") or 0.0) >= 0.01
        and int(metrics.get("populated_luminance_bins") or 0) >= 8
    )


def _write_unreal_fixture(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    project = folder / "VisualPerformance.uproject"
    project.write_text(json.dumps({
        "FileVersion": 3, "EngineAssociation": "5.8", "Category": "Qualification",
        "Plugins": [
            {"Name": "PythonScriptPlugin", "Enabled": True},
            {"Name": "EditorScriptingUtilities", "Enabled": True},
            {"Name": "PythonAutomationTest", "Enabled": True},
        ],
    }, indent=2) + "\n", encoding="utf-8")
    return project


def _run_unreal_reference(
    source: Path, run_root: Path, editor: Path, *, timeout_seconds: float,
) -> dict[str, Any]:
    fixture = _write_unreal_fixture(run_root / "UnrealReference")
    result = run_root / "unreal-reference.json"
    screenshot = run_root / "unreal-reference.png"
    worker = source / "tech_connector" / "game_engine" / "integration" / "unreal_visual_performance_fixture_worker.py"
    command = [
        str(editor), str(fixture), f"-ExecutePythonScript={worker}", "-unattended", "-nosplash",
        "-nosound", "-stdout", "-FullStdOutLogOutput", "-DDC-ForceMemoryCache",
    ]
    environment = dict(os.environ)
    environment["TC_UNREAL_VISUAL_RESULT"] = str(result)
    environment["TC_UNREAL_VISUAL_SCREENSHOT"] = str(screenshot)
    launch: dict[str, Any] = {"command": command, "exit_code": None, "stdout_tail": "", "stderr_tail": ""}
    if editor.is_file() and worker.is_file():
        try:
            completed = subprocess.run(
                command, cwd=fixture.parent, env=environment, capture_output=True, text=True,
                timeout=max(30.0, float(timeout_seconds)), check=False,
            )
            launch.update({"exit_code": completed.returncode,
                           "stdout_tail": completed.stdout[-8000:], "stderr_tail": completed.stderr[-8000:]})
        except Exception as exc:
            launch["stderr_tail"] = f"{type(exc).__name__}: {exc}"
    try:
        payload = json.loads(result.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        payload = {"status": "failed", "error": "Unreal reference result was not written."}
    metrics = _image_metrics(screenshot) if screenshot.is_file() else {}
    return {"launch": launch, "result": payload, "image_metrics": metrics,
            "screenshot": str(screenshot), "result_path": str(result), "fixture": str(fixture)}


def _task_receipt_valid(path: Path, unreal_reference: str) -> bool:
    try: row = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError): return False
    return bool(
        isinstance(row, Mapping) and row.get("schema") == UNREAL_PARITY_EVIDENCE_SCHEMA
        and row.get("gate_id") == "templates.task_parity" and row.get("status") == "passed"
        and str(row.get("unreal_reference") or "") == str(unreal_reference)
        and row.get("benchmark_id") and row.get("artifacts")
    )


def qualify_template_visual_performance(
    source_root: str | Path, output_directory: str | Path,
    playable_project_qualification: str | Path, template_task_parity_receipt: str | Path, *,
    unreal_editor: str | Path = DEFAULT_UNREAL_EDITOR, timeout_seconds: float = 300.0,
    maximum_unreal_frame_ratio: float = 1.75,
    maximum_native_gpu_p95_ms: float = 16.667,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Compare every template's rendered frame and timing with real Unreal 5.8."""
    source = Path(source_root).expanduser().resolve()
    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    playable_path = Path(playable_project_qualification).expanduser().resolve()
    task_path = Path(template_task_parity_receipt).expanduser().resolve()
    playable = load_playable_project_qualification(playable_path)
    playable_validation = validate_playable_project_qualification(source, playable)
    run_name = f"run-{time_ns()}"; runs_root = output / "runs"
    prune_stale_qualification_runs(runs_root, keep_run_names=(run_name,))
    run_root = runs_root / run_name; run_root.mkdir(parents=True)
    unreal = _run_unreal_reference(
        source, run_root, Path(unreal_editor).expanduser().resolve(), timeout_seconds=timeout_seconds,
    )
    packages = playable_path.parent / "runs" / str(playable.get("run_id") or "") / "packages"
    rows: list[dict[str, Any]] = []
    for variant in playable.get("variants") or ():
        if not isinstance(variant, Mapping): continue
        qualified_id = str(variant.get("qualified_id") or "")
        screenshot = packages / qualified_id.replace("/", "_") / str(variant.get("graphical_screenshot") or "")
        image = _image_metrics(screenshot) if screenshot.is_file() else {}
        profile = dict(variant.get("graphical_profile_summary") or {})
        rows.append({
            "qualified_id": qualified_id, "screenshot": str(screenshot), "image_metrics": image,
            "meaningful_image": _meaningful_image(image),
            "frame_p95_ms": float(dict(profile.get("frame") or {}).get("p95_ms") or 0.0),
            "gpu_p95_ms": float(dict(profile.get("gpu") or {}).get("p95_ms") or 0.0),
        })
    unreal_frame_p95 = float(dict(unreal.get("result") or {}).get("frame_p95_ms") or 0.0)
    performance_limit = min(
        float(maximum_native_gpu_p95_ms),
        unreal_frame_p95 * max(0.0, float(maximum_unreal_frame_ratio)),
    ) if unreal_frame_p95 > 0.0 else 0.0
    maximum_observed_gpu = max((row["gpu_p95_ms"] for row in rows), default=float("inf"))
    checks = {
        "source_matched_template_matrix": bool(playable_validation.get("valid")),
        "matched_interaction_tasks_passed": _task_receipt_valid(task_path, str(unreal_reference)),
        "real_unreal_5_8_rendered": (
            unreal["launch"].get("exit_code") == 0
            and dict(unreal.get("result") or {}).get("status") == "passed"
            and _meaningful_image(dict(unreal.get("image_metrics") or {}))
        ),
        "complete_template_visual_matrix": len(rows) == int(playable.get("total_variants") or 0) == 20,
        "all_template_frames_meaningful": bool(rows) and all(row["meaningful_image"] for row in rows),
        "native_gpu_performance_matches_envelope": (
            performance_limit > 0.0 and maximum_observed_gpu <= performance_limit
        ),
    }
    passed = all(checks.values()); verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "template_visual_performance_qualification.json"
    receipt_path = output / "templates.visual_performance.json"
    report = {
        "schema": SCHEMA, "gate_id": "templates.visual_performance",
        "status": "passed" if passed else "failed", "unreal_reference": str(unreal_reference),
        "benchmark_id": "unreal-5.8-real-rendered-template-visual-performance-v1",
        "verified_at": verified_at, "checks": checks, "playable_validation": playable_validation,
        "unreal": unreal, "templates": rows,
        "performance_envelope": {
            "unreal_frame_p95_ms": unreal_frame_p95,
            "maximum_unreal_frame_ratio": float(maximum_unreal_frame_ratio),
            "absolute_native_gpu_p95_ms": float(maximum_native_gpu_p95_ms),
            "effective_native_gpu_p95_limit_ms": performance_limit,
            "maximum_observed_native_gpu_p95_ms": maximum_observed_gpu,
        },
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA, "gate_id": "templates.visual_performance",
        "status": report["status"], "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"], "verified_at": verified_at,
        "metrics": {
            "template_count": len(rows), "meaningful_template_count": sum(row["meaningful_image"] for row in rows),
            "unreal_frame_p95_ms": unreal_frame_p95, "native_gpu_p95_maximum_ms": maximum_observed_gpu,
            "native_gpu_p95_limit_ms": performance_limit,
        },
        "artifacts": [str(report_path), str(playable_path), str(task_path), unreal["screenshot"], unreal["result_path"]],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt_path": str(receipt_path), "receipt": receipt}


__all__ = ["DEFAULT_UNREAL_EDITOR", "SCHEMA", "qualify_template_visual_performance"]
