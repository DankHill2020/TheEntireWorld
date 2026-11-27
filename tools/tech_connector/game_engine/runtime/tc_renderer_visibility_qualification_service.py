from __future__ import annotations

"""Repeatable qualification for native parallel visibility preparation."""

import json
import math
import os
from pathlib import Path
import statistics
import subprocess
from typing import Any


def write_renderer_visibility_stress_manifest(
    path: str | Path, *, visible_count: int = 32, culled_count: int = 32,
) -> Path:
    """Write a self-contained built-in-cube scene that crosses the job grain."""

    visible_count = max(1, min(100_000, int(visible_count)))
    culled_count = max(1, min(100_000, int(culled_count)))
    records = [
        "TCRUNTIME\t1",
        "ASSET\tbuiltin_cube\tmesh\tbuiltin:cube\tad7a745dbc9fdd166fee8dba556375e2f1ffe0dbd436f3eaf9fe5618d975eee4",
        "ASSET\tbuiltin_material\tmaterial\tbuiltin:default_pbr\t1f5abfb7789c5c29e09e21fa0d92b9bbe7dcc2a10741c1f3536c27fccc88b197",
        "ENTITY\tRuntimeCamera",
        "TRANSFORM\tRuntimeCamera\t0\t4.2\t-9.5\t0\t0\t0\t1\t1\t1",
        "CAMERA\tRuntimeCamera\t58\t0.05\t5000\t1\t0\t1\t2",
        "ENTITY\tSun",
        "TRANSFORM\tSun\t0\t0\t0\t0\t0\t0\t1\t1\t1",
        "LIGHT\tSun\t-0.45\t-1\t-0.3\t1\t0.93\t0.78\t4.5\t1\t0.266",
    ]
    for index in range(visible_count + culled_count):
        name = f"VisibilityStress::{index:06d}"
        visible = index < visible_count
        local_index = index if visible else index - visible_count
        x = (local_index % 8 - 3.5) * 2.0 if visible else float(local_index)
        z = 2.0 + (local_index // 8) * 3.0 if visible else -1000.0 - local_index
        records.extend((
            f"ENTITY\t{name}",
            f"TRANSFORM\t{name}\t{x}\t0.5\t{z}\t0\t0\t0\t1\t1\t1",
            f"RENDER\t{name}\tbuiltin_cube\tbuiltin_material\t0.25\t0.55\t0.85\t0\t0.5\t1\t\t\t\t\t\t",
        ))
    records.extend((
        "RENDERSETTINGS\ttc_temporal\tquality\t0.666666667\t1.05\t0.18\t\t1\t0\t0.5\t1\t16.6667\tphysically_based\tprobe\t0.12\t0.28\t0.58\t0.035\t0.05\t0.075\t1\t4\t0.15\t1\t0.35\t12\t8\t1\t1\t0.75\t4",
        "SIMULATION\teveryday\t1\t1\t0\t-9.80665\t0\t0.008333333333333333\t8\t10000\t1\t1\t293.15\t0.001\t1\t1\t0.6\t12\t0.05\t0.05\t0.5\t6\t0.35",
    ))
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(records) + "\n", encoding="utf-8")
    return target


def summarize_renderer_visibility_profile(
    profile_path: str | Path, *, screenshot_path: str | Path | None = None,
    minimum_frames: int = 30, minimum_renderables: int = 33,
    maximum_p95_preparation_ms: float = 5.0,
) -> dict[str, Any]:
    """Validate recorded renderer telemetry without trusting process exit alone."""

    profile = Path(profile_path).expanduser().resolve()
    rows: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    for line in profile.read_text(encoding="utf-8").splitlines() if profile.is_file() else ():
        if not line.startswith("{"):
            if line.strip():
                diagnostics.append(line.strip())
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            diagnostics.append(f"Malformed profile row: {line[:160]}")
            continue
        if isinstance(value, dict) and value.get("type") == "frame":
            rows.append(value)
    preparation = sorted(float(row.get("visibility_preparation_ms", math.inf)) for row in rows)
    finite_preparation = bool(preparation) and all(math.isfinite(value) and value >= 0.0 for value in preparation)
    p95_index = min(len(preparation) - 1, max(0, math.ceil(len(preparation) * 0.95) - 1)) if preparation else 0
    p95 = preparation[p95_index] if preparation else math.inf
    screenshot = Path(screenshot_path).expanduser().resolve() if screenshot_path else None
    screenshot_valid = screenshot is None or (
        screenshot.is_file() and screenshot.stat().st_size > 54 and screenshot.read_bytes()[:2] == b"BM"
    )
    checks = {
        "clean_profile": profile.is_file() and not diagnostics,
        "frame_count": len(rows) >= max(1, int(minimum_frames)),
        "renderable_count": bool(rows) and max(int(row.get("draw_calls", 0) or 0) for row in rows) >= minimum_renderables,
        "worker_pool_active": bool(rows) and max(int(row.get("render_job_worker_count", 0) or 0) for row in rows) > 0,
        "parallel_jobs_used": bool(rows) and max(int(row.get("render_jobs_submitted", 0) or 0) for row in rows) > 0,
        "all_jobs_completed": bool(rows) and all(
            int(row.get("render_jobs_submitted", -1)) == int(row.get("render_jobs_completed", -2)) for row in rows
        ),
        "off_camera_culling_exercised": bool(rows) and max(int(row.get("culled_draws", 0) or 0) for row in rows) > 0,
        "geometry_matches_visibility": bool(rows) and all(
            int(row.get("submitted_geometry_draws", -1)) == int(row.get("visible_draws", -2)) for row in rows
        ),
        "bounded_preparation_time": finite_preparation and p95 <= float(maximum_p95_preparation_ms),
        "captured_frame": screenshot_valid,
    }
    final = rows[-1] if rows else {}
    return {
        "schema": "tech_connector.renderer_visibility_qualification.v1",
        "status": "passed" if all(checks.values()) else "failed",
        "qualified": all(checks.values()),
        "checks": checks,
        "frames": len(rows),
        "renderables": max((int(row.get("draw_calls", 0) or 0) for row in rows), default=0),
        "worker_count": max((int(row.get("render_job_worker_count", 0) or 0) for row in rows), default=0),
        "jobs_submitted": int(final.get("render_jobs_submitted", 0) or 0),
        "jobs_completed": int(final.get("render_jobs_completed", 0) or 0),
        "visible_draws": int(final.get("visible_draws", 0) or 0),
        "culled_draws": int(final.get("culled_draws", 0) or 0),
        "preparation_average_ms": statistics.fmean(preparation) if preparation else math.inf,
        "preparation_p95_ms": p95,
        "preparation_maximum_ms": max(preparation, default=math.inf),
        "preparation_limit_ms": float(maximum_p95_preparation_ms),
        "profile": str(profile),
        "screenshot": str(screenshot) if screenshot else "",
        "diagnostics": diagnostics,
    }


def qualify_renderer_visibility_runtime(
    package_directory: str | Path, *, output_directory: str | Path | None = None,
    executable: str | Path | None = None, frames: int = 60,
    visible_count: int = 32, culled_count: int = 32,
    maximum_p95_preparation_ms: float = 5.0, timeout: float = 120.0,
) -> dict[str, Any]:
    """Launch a real D3D11 stress scene and persist its evidence-backed receipt."""

    if os.name != "nt":
        raise RuntimeError("Renderer visibility qualification requires a Windows D3D11 host.")
    package = Path(package_directory).expanduser().resolve()
    player = Path(executable).expanduser().resolve() if executable else package / "TCPlayer.exe"
    if not player.is_file():
        raise FileNotFoundError("Renderer visibility qualification requires TCPlayer.exe.")
    output = Path(output_directory).expanduser().resolve() if output_directory else package / "Content" / "Qualification"
    output.mkdir(parents=True, exist_ok=True)
    scene = write_renderer_visibility_stress_manifest(
        output / "renderer_visibility_stress.tcruntime",
        visible_count=visible_count, culled_count=culled_count,
    )
    profile = output / "renderer_visibility_profile.jsonl"
    screenshot = output / "renderer_visibility.bmp"
    profile.unlink(missing_ok=True)
    screenshot.unlink(missing_ok=True)
    completed = subprocess.run(
        [str(player), "--scene", str(scene), "--renderer", "d3d11", "--require-renderer",
         "--frames", str(max(3, int(frames))), "--log", str(profile),
         "--screenshot", str(screenshot), "--screenshot-frame", "2"],
        cwd=package, capture_output=True, text=True, timeout=max(1.0, float(timeout)), check=False,
    )
    receipt = summarize_renderer_visibility_profile(
        profile, screenshot_path=screenshot, minimum_frames=max(3, int(frames)),
        minimum_renderables=max(2, int(visible_count) + int(culled_count)),
        maximum_p95_preparation_ms=maximum_p95_preparation_ms,
    )
    receipt.update({
        "player": str(player), "scene": str(scene), "exit_code": completed.returncode,
        "stdout": completed.stdout[-2000:], "stderr": completed.stderr[-2000:],
    })
    receipt["checks"]["clean_exit"] = completed.returncode == 0
    receipt["qualified"] = all(receipt["checks"].values())
    receipt["status"] = "passed" if receipt["qualified"] else "failed"
    report = output / "renderer_visibility_qualification.json"
    receipt["report"] = str(report)
    temporary = report.with_suffix(".tmp")
    temporary.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(report)
    return receipt


def summarize_cpu_skinning_profile(
    profile_path: str | Path, *, screenshot_path: str | Path | None = None,
    minimum_frames: int = 30, warmup_frames: int = 5,
    minimum_source_vertices: int = 257, minimum_render_vertices: int = 513,
    maximum_p95_skinning_ms: float = 5.0,
) -> dict[str, Any]:
    """Require real parallel CPU deformation rather than GPU or serial fallback."""

    profile = Path(profile_path).expanduser().resolve()
    rows: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    for line in profile.read_text(encoding="utf-8").splitlines() if profile.is_file() else ():
        if not line.startswith("{"):
            if line.strip():
                diagnostics.append(line.strip())
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            diagnostics.append(f"Malformed profile row: {line[:160]}")
            continue
        if isinstance(value, dict) and value.get("type") == "frame":
            rows.append(value)
    measured = rows[min(len(rows), max(0, int(warmup_frames))):]
    timings = sorted(float(row.get("cpu_skin_wall_ms", math.inf)) for row in measured)
    finite_timings = bool(timings) and all(math.isfinite(value) and value >= 0.0 for value in timings)
    p95_index = min(len(timings) - 1, max(0, math.ceil(len(timings) * 0.95) - 1)) if timings else 0
    p95 = timings[p95_index] if timings else math.inf
    screenshot = Path(screenshot_path).expanduser().resolve() if screenshot_path else None
    screenshot_valid = screenshot is None or (
        screenshot.is_file() and screenshot.stat().st_size > 54 and screenshot.read_bytes()[:2] == b"BM"
    )
    checks = {
        "clean_profile": profile.is_file() and not diagnostics,
        "frame_count": len(rows) >= max(1, int(minimum_frames)),
        "cpu_skinning_forced": bool(rows) and all(
            int(row.get("cpu_skinned_draws", 0) or 0) > 0 and
            int(row.get("gpu_skinned_draws", 0) or 0) == 0 for row in rows
        ),
        "parallel_jobs_used": bool(rows) and all(
            int(row.get("cpu_skin_jobs_submitted", 0) or 0) > 0 for row in rows
        ),
        "all_skin_jobs_completed": bool(rows) and all(
            int(row.get("cpu_skin_jobs_submitted", -1)) == int(row.get("cpu_skin_jobs_completed", -2))
            for row in rows
        ),
        "source_vertex_grain_crossed": bool(rows) and min(
            int(row.get("cpu_skin_source_vertices", 0) or 0) for row in rows
        ) >= max(1, int(minimum_source_vertices)),
        "render_vertex_grain_crossed": bool(rows) and min(
            int(row.get("cpu_skin_render_vertices", 0) or 0) for row in rows
        ) >= max(1, int(minimum_render_vertices)),
        "shared_scheduler_complete": bool(rows) and all(
            int(row.get("render_jobs_submitted", -1)) == int(row.get("render_jobs_completed", -2))
            for row in rows
        ),
        "bounded_skinning_time": finite_timings and p95 <= float(maximum_p95_skinning_ms),
        "captured_frame": screenshot_valid,
    }
    final = rows[-1] if rows else {}
    return {
        "schema": "tech_connector.cpu_skinning_job_qualification.v1",
        "status": "passed" if all(checks.values()) else "failed",
        "qualified": all(checks.values()), "checks": checks,
        "frames": len(rows), "warmup_frames": min(len(rows), max(0, int(warmup_frames))),
        "cpu_skinned_draws": int(final.get("cpu_skinned_draws", 0) or 0),
        "skin_jobs_submitted": int(final.get("cpu_skin_jobs_submitted", 0) or 0),
        "skin_jobs_completed": int(final.get("cpu_skin_jobs_completed", 0) or 0),
        "source_vertices": int(final.get("cpu_skin_source_vertices", 0) or 0),
        "render_vertices": int(final.get("cpu_skin_render_vertices", 0) or 0),
        "skinning_average_ms": statistics.fmean(timings) if timings else math.inf,
        "skinning_p95_ms": p95, "skinning_maximum_ms": max(timings, default=math.inf),
        "skinning_limit_ms": float(maximum_p95_skinning_ms),
        "profile": str(profile), "screenshot": str(screenshot) if screenshot else "",
        "diagnostics": diagnostics,
    }


def qualify_cpu_skinning_runtime(
    package_directory: str | Path, *, scene: str | Path | None = None,
    output_directory: str | Path | None = None, executable: str | Path | None = None,
    frames: int = 60, warmup_frames: int = 5,
    maximum_p95_skinning_ms: float = 5.0, timeout: float = 120.0,
) -> dict[str, Any]:
    """Run an imported skinned character through the parallel CPU fallback path."""

    if os.name != "nt":
        raise RuntimeError("CPU skinning qualification requires a Windows D3D11 host.")
    package = Path(package_directory).expanduser().resolve()
    player = Path(executable).expanduser().resolve() if executable else package / "TCPlayer.exe"
    manifest = Path(scene).expanduser().resolve() if scene else package / "Content" / "main.tcruntime"
    if not player.is_file() or not manifest.is_file():
        raise FileNotFoundError("CPU skinning qualification requires TCPlayer.exe and a runtime scene.")
    output = Path(output_directory).expanduser().resolve() if output_directory else package / "Content" / "Qualification"
    output.mkdir(parents=True, exist_ok=True)
    profile = output / "cpu_skinning_profile.jsonl"
    screenshot = output / "cpu_skinning.bmp"
    profile.unlink(missing_ok=True)
    screenshot.unlink(missing_ok=True)
    completed = subprocess.run(
        [str(player), "--scene", str(manifest), "--renderer", "d3d11", "--require-renderer",
         "--cpu-skinning-diagnostic", "--frames", str(max(3, int(frames))),
         "--log", str(profile), "--screenshot", str(screenshot), "--screenshot-frame", "2"],
        cwd=package, capture_output=True, text=True, timeout=max(1.0, float(timeout)), check=False,
    )
    receipt = summarize_cpu_skinning_profile(
        profile, screenshot_path=screenshot, minimum_frames=max(3, int(frames)),
        warmup_frames=warmup_frames, maximum_p95_skinning_ms=maximum_p95_skinning_ms,
    )
    receipt.update({
        "player": str(player), "scene": str(manifest), "exit_code": completed.returncode,
        "stdout": completed.stdout[-2000:], "stderr": completed.stderr[-2000:],
    })
    receipt["checks"]["clean_exit"] = completed.returncode == 0
    receipt["qualified"] = all(receipt["checks"].values())
    receipt["status"] = "passed" if receipt["qualified"] else "failed"
    report = output / "cpu_skinning_qualification.json"
    receipt["report"] = str(report)
    temporary = report.with_suffix(".tmp")
    temporary.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(report)
    return receipt


__all__ = [
    "qualify_cpu_skinning_runtime", "qualify_renderer_visibility_runtime",
    "summarize_cpu_skinning_profile", "summarize_renderer_visibility_profile",
    "write_renderer_visibility_stress_manifest",
]
