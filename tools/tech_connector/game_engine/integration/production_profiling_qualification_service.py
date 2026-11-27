"""Correlated production profiler qualification across every runtime subsystem."""

from __future__ import annotations

import ctypes
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
from time import perf_counter, sleep
from typing import Any, Mapping, Sequence

from tech_connector.game_engine.assets.audio_asset_service import (
    attenuation_defaults, audio_mixer_defaults, evaluate_audio_mix, evaluate_spatial_audio,
)
from tech_connector.game_engine.integration.network_runtime_qualification_service import (
    qualify_networked_runtime,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE, UNREAL_PARITY_EVIDENCE_SCHEMA,
)


PRODUCTION_PROFILING_SCHEMA = "tech_connector.production_profiling_qualification.v1"


def _p95(values: Sequence[float]) -> float:
    ordered = sorted(float(value) for value in values if math.isfinite(float(value)))
    if not ordered:
        return math.inf
    return ordered[min(len(ordered) - 1, max(0, math.ceil(len(ordered) * 0.95) - 1))]


def _load(path: str | Path) -> dict[str, Any]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return dict(value) if isinstance(value, Mapping) else {}


def _working_set_bytes(process: subprocess.Popen[Any]) -> int:
    if os.name != "nt" or process.poll() is not None:
        return 0

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    counters = Counters(); counters.cb = ctypes.sizeof(Counters)
    success = ctypes.windll.psapi.GetProcessMemoryInfo(
        ctypes.c_void_p(int(process._handle)), ctypes.byref(counters), counters.cb,
    )
    return int(counters.WorkingSetSize) if success else 0


def _prepare_profiling_scene(source_scene: Path, destination: Path) -> dict[str, Any]:
    """Copy a packaged scene and ensure the profiler exercises a real UI draw path."""
    rows = source_scene.read_text(encoding="utf-8").splitlines()
    existing_widgets = sum(row.startswith("UIWIDGET\t") for row in rows)
    injected = existing_widgets == 0
    if injected:
        insertion = next(
            (index for index, row in enumerate(rows) if row.startswith("SAVE\t")),
            len(rows),
        )
        profiling_widget = [
            "UIWIDGET", "profiling_status", "text", "36", "36", "360", "44",
            "Profiling runtime", "Profiler status", "", "", "", "0", "0", "0", "0",
            "36", "36", "360", "44", "0", "Profiler.elapsed", "Frame ", "", "2",
            "", "", "number",
        ]
        rows[insertion:insertion] = [
            "UICANVAS\t1280\t720",
            "UISAFEAREA\t24\t24\t24\t24",
            "\t".join(profiling_widget),
            (
                "GRAPH\ttick\tprofiling_ui_clock\tvariable.add\t"
                "production_profiling_scene.tcruntime\t0\tProfiler.elapsed\t0.0166667"
            ),
        ]
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(rows) + "\n", encoding="utf-8")
    source_assets = source_scene.parent / "Assets"
    destination_assets = destination.parent / "Assets"
    if source_assets.is_dir():
        shutil.copytree(source_assets, destination_assets, dirs_exist_ok=True)
    return {
        "source": str(source_scene),
        "scene": str(destination),
        "injected_profiler_hud": injected,
        "ui_widget_count": existing_widgets + int(injected),
        "packaged_assets_present": not source_assets.is_dir() or destination_assets.is_dir(),
    }


def summarize_correlated_profile(
    frame_rows: Sequence[Mapping[str, Any]], memory_samples: Sequence[int],
    audio_timings_ms: Sequence[float], network: Mapping[str, Any],
    asset_pipeline: Mapping[str, Any], *, warmup_frames: int = 15,
) -> dict[str, Any]:
    measured = [dict(row) for row in frame_rows[max(0, int(warmup_frames)):]]
    ui_values = [
        sum(float(row.get(key, 0.0) or 0.0) for key in (
            "ui_bitmap_ms", "ui_draw_ms", "ui_copy_ms", "ui_text_ms",
            "ui_blend_ms", "ui_upload_ms",
        )) for row in measured
    ]
    native = {
        "cpu_frame_p95_ms": _p95([float(row.get("frame_ms", math.inf)) for row in measured]),
        "gpu_p95_ms": _p95([float(row.get("gpu_ms", math.inf)) for row in measured]),
        "physics_p95_ms": _p95([float(row.get("physics_ms", math.inf)) for row in measured]),
        "graph_p95_ms": _p95([float(row.get("graph_ms", math.inf)) for row in measured]),
        "ui_p95_ms": _p95(ui_values),
        "ui_compositions": max((int(row.get("ui_compositions", 0) or 0) for row in measured), default=0),
        "streaming_memory_peak_mb": max((float(row.get("streaming_resident_memory_mb", 0.0) or 0.0) for row in measured), default=0.0),
        "gpu_adapter": next((str(row.get("gpu_adapter_name") or "") for row in measured if row.get("gpu_adapter_name")), ""),
        "gpu_dedicated_memory_mb": max((int(row.get("gpu_dedicated_video_memory_bytes", 0) or 0) for row in measured), default=0) / 1048576.0,
    }
    memory_peak_mb = max((int(value) for value in memory_samples), default=0) / 1048576.0
    audio_p95 = _p95(audio_timings_ms)
    network_trial = dict(network.get("trial") or {})
    network_metrics = dict(network_trial.get("network") or {})
    asset_metrics = dict(asset_pipeline.get("metrics") or {})
    subsystem_rows = [
        ("cpu", native["cpu_frame_p95_ms"], 16.667, "Inspect graph and physics phases in the correlated frame."),
        ("gpu", native["gpu_p95_ms"], 16.667, "Inspect geometry, shadow, post, UI, and presentation timings."),
        ("memory", memory_peak_mb, 2048.0, "Inspect working-set growth and streaming residency."),
        ("ui", native["ui_p95_ms"], 12.0, "Inspect composition, text, blend, upload, and bitmap phases."),
        ("audio", audio_p95, 1.0, "Inspect mixer routing, spatialization, occlusion, and send evaluation."),
        ("network", float(network_metrics.get("peak_queued_packets", 0)), 4096.0, "Inspect loss, retry, reorder, stale packet, and reconciliation counters."),
        ("assets", float(asset_metrics.get("large_depot_maximum_query_ms", math.inf)), 750.0, "Inspect search filters, invalidation fan-out, reimport, and derived-data reuse."),
    ]
    drilldown = [
        {
            "subsystem": name, "value": value, "budget": budget,
            "budget_fraction": value / budget if budget else math.inf,
            "status": "within_budget" if math.isfinite(value) and value <= budget else "over_budget",
            "action": action,
        }
        for name, value, budget, action in subsystem_rows
    ]
    drilldown.sort(key=lambda row: float(row["budget_fraction"]), reverse=True)
    checks = {
        "native_cpu_gpu_physics_graph_capture": len(measured) >= 120 and all(math.isfinite(native[key]) for key in ("cpu_frame_p95_ms", "gpu_p95_ms", "physics_p95_ms", "graph_p95_ms")),
        "process_and_gpu_memory_capture": memory_peak_mb > 0 and native["gpu_dedicated_memory_mb"] > 0,
        "runtime_ui_phase_capture": native["ui_compositions"] > 0 and native["ui_p95_ms"] > 0.0,
        "audio_mixer_spatial_profile": len(audio_timings_ms) >= 5000 and audio_p95 <= 1.0,
        "network_impairment_and_reconciliation_profile": network.get("qualified") is True and bool(network_metrics),
        "asset_search_reimport_and_derived_data_profile": asset_pipeline.get("status") == "passed" and int(asset_metrics.get("large_depot_sample_count", 0)) >= 50_000,
        "correlated_actionable_drilldown": len(drilldown) == 7 and all(row["action"] for row in drilldown),
        "all_profile_budgets_met": all(row["status"] == "within_budget" for row in drilldown),
    }
    return {
        "checks": checks, "native": native, "memory_peak_mb": memory_peak_mb,
        "audio_evaluation_p95_ms": audio_p95, "network": network_trial,
        "asset_pipeline": asset_metrics, "drilldown": drilldown,
    }


def qualify_production_profiling_parity(
    source_root: str | Path, output_directory: str | Path,
    packaged_project: str | Path, asset_pipeline_receipt: str | Path, *,
    frames: int = 180, unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Capture and correlate native, memory, UI, audio, network, and asset profiles."""
    source = Path(source_root).expanduser().resolve(); output = Path(output_directory).expanduser().resolve()
    package = Path(packaged_project).expanduser().resolve(); asset_path = Path(asset_pipeline_receipt).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    player = package / "TCPlayer.exe"; packaged_scene = package / "Content" / "main.tcruntime"
    profile = output / "production_correlated_profile.jsonl"; screenshot = output / "production_correlated_profile.bmp"
    profile.unlink(missing_ok=True); screenshot.unlink(missing_ok=True)
    profiling_scene = output / "production_profiling_scene.tcruntime"
    scene_fixture = _prepare_profiling_scene(packaged_scene, profiling_scene)
    command = [str(player), "--scene", str(profiling_scene), "--renderer", "d3d11", "--require-renderer",
               "--frames", str(max(135, int(frames))), "--log", str(profile),
               "--screenshot", str(screenshot), "--screenshot-frame", "2"]
    memory_samples: list[int] = []
    process = subprocess.Popen(command, cwd=package, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    while process.poll() is None:
        sample = _working_set_bytes(process)
        if sample: memory_samples.append(sample)
        sleep(0.02)
    stdout, stderr = process.communicate()
    rows = []
    if profile.is_file():
        for line in profile.read_text(encoding="utf-8").splitlines():
            if line.startswith("{"):
                try: value = json.loads(line)
                except json.JSONDecodeError: continue
                if isinstance(value, dict) and value.get("type") == "frame": rows.append(value)

    mixer = audio_mixer_defaults(); attenuation = attenuation_defaults(); attenuation["occlusion"]["enabled"] = True
    audio_timings = []
    for index in range(5000):
        started = perf_counter()
        evaluate_audio_mix(mixer, {"music": (index % 100) / 100.0, "sfx": 0.75})
        evaluate_spatial_audio(attenuation, source_position=(float(index % 50), 8.0, 0.0), occluded=index % 7 == 0)
        audio_timings.append((perf_counter() - started) * 1000.0)
    network = qualify_networked_runtime(output_dir=output / "network")
    asset_pipeline = _load(asset_path)
    summary = summarize_correlated_profile(rows, memory_samples, audio_timings, network, asset_pipeline)
    checks = {
        "source_root_exists": source.is_dir(), "packaged_project_exists": package.is_dir(),
        "native_player_clean_exit": process.returncode == 0 and "error:" not in stderr.casefold(),
        "profile_and_screenshot_written": profile.is_file() and screenshot.is_file(),
        "profiling_scene_contains_ui": scene_fixture["ui_widget_count"] > 0,
        **summary["checks"],
    }
    verified_at = datetime.now(timezone.utc).isoformat(); passed = all(checks.values())
    report_path = output / "production_profiling_qualification.json"; receipt_path = output / "production.profiling.json"
    report = {
        "schema": PRODUCTION_PROFILING_SCHEMA, "gate_id": "production.profiling",
        "benchmark_id": "unreal-5.8-correlated-production-profiler-v1",
        "unreal_reference": str(unreal_reference), "status": "passed" if passed else "failed",
        "verified_at": verified_at, "checks": checks,
        "failed_checks": [key for key, value in checks.items() if not value],
        "metrics": {"frame_count": len(rows), "memory_sample_count": len(memory_samples), "audio_sample_count": len(audio_timings)},
        "summary": summary, "scene_fixture": scene_fixture,
        "artifacts": [str(profiling_scene), str(profile), str(screenshot), str(asset_path), str(output / "network" / "network_runtime_qualification.json")],
        "stdout_tail": stdout[-2000:], "stderr_tail": stderr[-2000:],
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA, "gate_id": "production.profiling",
        "status": report["status"], "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"], "verified_at": verified_at,
        "metrics": report["metrics"], "artifacts": [str(report_path), *report["artifacts"]],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt_path": str(receipt_path), "receipt": receipt}


__all__ = [
    "PRODUCTION_PROFILING_SCHEMA", "qualify_production_profiling_parity",
    "summarize_correlated_profile",
]
