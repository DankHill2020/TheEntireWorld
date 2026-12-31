from __future__ import annotations

"""Repeatable qualification for native parallel visibility preparation."""

import json
import math
import os
from pathlib import Path
import statistics
import subprocess
from typing import Any

from .player_renderer import checked_adapter, player_renderer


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
    required_backend: str | None = None, require_hardware: bool = False,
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
    normalized_backend = str(required_backend or "").strip().casefold()
    if normalized_backend:
        checks["requested_backend_executed"] = bool(rows) and all(
            str(row.get("renderer_backend") or "").strip().casefold() == normalized_backend
            for row in rows
        )
    if require_hardware:
        try:
            adapters = {checked_adapter(row, normalized_backend) for row in rows}
            checks["hardware_adapter"] = len(adapters) == 1
        except ValueError as exc:
            diagnostics.append(str(exc))
            checks["hardware_adapter"] = False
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
        "renderer_backend": str(final.get("renderer_backend") or ""),
        "gpu_adapter_name": str(final.get("gpu_adapter_name") or ""),
        "profile": str(profile),
        "screenshot": str(screenshot) if screenshot else "",
        "diagnostics": diagnostics,
    }


def qualify_renderer_visibility_runtime(
    package_directory: str | Path, *, output_directory: str | Path | None = None,
    executable: str | Path | None = None, frames: int = 60,
    visible_count: int = 256, culled_count: int = 256,
    maximum_p95_preparation_ms: float = 5.0, timeout: float = 120.0,
    renderer_backend: str = "d3d11",
) -> dict[str, Any]:
    """Launch a real Windows renderer stress scene and persist its evidence-backed receipt."""

    if os.name != "nt":
        raise RuntimeError("Renderer visibility qualification requires a Windows host.")
    backend = player_renderer(renderer_backend)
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
        [str(player), "--scene", str(scene), "--renderer", backend, "--require-renderer",
         "--frames", str(max(3, int(frames))), "--log", str(profile),
         "--screenshot", str(screenshot), "--screenshot-frame", "2"],
        cwd=package, capture_output=True, text=True, timeout=max(1.0, float(timeout)), check=False,
    )
    receipt = summarize_renderer_visibility_profile(
        profile, screenshot_path=screenshot, minimum_frames=max(3, int(frames)),
        minimum_renderables=max(2, int(visible_count) + int(culled_count)),
        maximum_p95_preparation_ms=maximum_p95_preparation_ms,
        required_backend=backend, require_hardware=True,
    )
    receipt.update({
        "player": str(player), "scene": str(scene), "exit_code": completed.returncode,
        "requested_backend": backend,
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


def summarize_gpu_morph_profile(
    profile_path: str | Path, *, minimum_frames: int = 30, warmup_frames: int = 5,
    minimum_active_fraction: float = 0.25, minimum_channels: int = 1,
    minimum_influences: int = 1, maximum_p95_render_ms: float = 5.0,
    maximum_p95_gpu_ms: float = 10.0, maximum_private_growth_bytes: int = 8 * 1024 * 1024,
) -> dict[str, Any]:
    """Require sparse GPU morph execution without CPU deformation or unbounded retention."""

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
    active = [row for row in measured if int(row.get("gpu_morphed_draws", 0) or 0) > 0]
    render_timings = sorted(float(row.get("render_wall_ms", math.inf)) for row in measured)
    gpu_timings = sorted(float(row.get("gpu_ms", math.inf)) for row in measured)

    def percentile_95(values: list[float]) -> float:
        if not values:
            return math.inf
        return values[min(len(values) - 1, max(0, math.ceil(len(values) * 0.95) - 1))]

    p95_render = percentile_95(render_timings)
    p95_gpu = percentile_95(gpu_timings)
    memory_rows = [
        row for row in measured
        if row.get("private_bytes") is not None and row.get("working_set_bytes") is not None
    ]
    private_growth = (
        int(memory_rows[-1]["private_bytes"]) - int(memory_rows[0]["private_bytes"])
        if len(memory_rows) >= 2 else 0
    )
    private_peak_growth = (
        max(int(row["private_bytes"]) for row in memory_rows)
        - int(memory_rows[0]["private_bytes"])
        if len(memory_rows) >= 2 else 0
    )
    active_fraction = len(active) / len(measured) if measured else 0.0
    finite_timings = bool(measured) and all(
        math.isfinite(value) and value >= 0.0 for value in render_timings + gpu_timings
    )
    stream_set_counts = [int(row.get("gpu_skin_stream_sets", 0) or 0) for row in measured]
    palette_set_counts = [int(row.get("gpu_skin_palette_sets", 0) or 0) for row in measured]
    stable_skin_resource_sets = (
        bool(measured)
        and stream_set_counts[0] > 0
        and stream_set_counts[0] <= 256
        and palette_set_counts[0] == stream_set_counts[0]
        and all(value == stream_set_counts[0] for value in stream_set_counts)
        and all(value == palette_set_counts[0] for value in palette_set_counts)
    )
    checks = {
        "clean_profile": profile.is_file() and not diagnostics,
        "frame_count": len(rows) >= max(1, int(minimum_frames)),
        "gpu_skinning_only": bool(measured) and all(
            int(row.get("gpu_skinned_draws", 0) or 0) > 0
            and int(row.get("cpu_skinned_draws", 0) or 0) == 0
            and float(row.get("cpu_skin_wall_ms", 0.0) or 0.0) == 0.0
            for row in measured
        ),
        "morph_animation_exercised": active_fraction >= max(0.0, min(1.0, float(minimum_active_fraction))),
        "sparse_channels_bound": bool(active) and min(
            int(row.get("gpu_morph_channels", 0) or 0) for row in active
        ) >= max(1, int(minimum_channels)),
        "sparse_influences_bound": bool(active) and min(
            int(row.get("gpu_morph_influences", 0) or 0) for row in active
        ) >= max(1, int(minimum_influences)),
        "morph_buffer_is_present_and_bounded": bool(active) and all(
            0 < int(row.get("gpu_morph_buffer_bytes", 0) or 0) <= 64 * 1024 * 1024
            for row in active
        ),
        # This probe has one morphing surface. Require an upload for every
        # active draw frame. Earlier players also uploaded a neutral vector.
        "small_weight_buffer_updated": bool(active) and all(
            row.get("gpu_morph_weight_updates") == 1
            or (row.get("gpu_morphed_draws") == 0 and row.get("gpu_morph_weight_updates") == 0)
            for row in measured
        ),
        # A production character legitimately owns one stream and palette per
        # rendered skinned surface (body, eyes, mouth, hair, clothing, ...).
        # Stability means those bounded sets do not grow frame over frame; it
        # does not mean the character must be collapsed into one draw surface.
        "renderer_resources_stable": stable_skin_resource_sets and all(
            int(row.get("history_allocations", 0) or 0) <= 1
            and int(row.get("inverse_bind_reads", 0) or 0) == 0
            for row in measured
        ),
        "bounded_render_time": finite_timings and p95_render <= float(maximum_p95_render_ms),
        "bounded_peak_render_time": (
            finite_timings
            and max(render_timings, default=math.inf)
                <= max(1.0, float(maximum_p95_render_ms) * 3.0)
        ),
        "bounded_gpu_time": finite_timings and p95_gpu <= float(maximum_p95_gpu_ms),
        "bounded_private_memory_growth": (
            len(memory_rows) < 2 or private_growth <= max(0, int(maximum_private_growth_bytes))
        ),
        "bounded_private_memory_peak": (
            len(memory_rows) < 2
            or private_peak_growth <= max(0, int(maximum_private_growth_bytes))
        ),
    }
    return {
        "schema": "tech_connector.gpu_morph_qualification.v1",
        "status": "passed" if all(checks.values()) else "failed",
        "qualified": all(checks.values()), "checks": checks,
        "frames": len(rows), "warmup_frames": min(len(rows), max(0, int(warmup_frames))),
        "active_morph_frames": len(active), "active_morph_fraction": active_fraction,
        "morph_channels": max((int(row.get("gpu_morph_channels", 0) or 0) for row in active), default=0),
        "morph_influences": max((int(row.get("gpu_morph_influences", 0) or 0) for row in active), default=0),
        "morph_buffer_bytes": max((int(row.get("gpu_morph_buffer_bytes", 0) or 0) for row in active), default=0),
        "gpu_skin_stream_sets": stream_set_counts[0] if stable_skin_resource_sets else 0,
        "gpu_skin_palette_sets": palette_set_counts[0] if stable_skin_resource_sets else 0,
        "render_average_ms": statistics.fmean(render_timings) if render_timings else math.inf,
        "render_p95_ms": p95_render,
        "render_maximum_ms": max(render_timings, default=math.inf),
        "gpu_average_ms": statistics.fmean(gpu_timings) if gpu_timings else math.inf,
        "gpu_p95_ms": p95_gpu,
        "private_memory_growth_bytes": private_growth,
        "private_memory_peak_growth_bytes": private_peak_growth,
        "memory_sample_count": len(memory_rows),
        "profile": str(profile), "diagnostics": diagnostics,
    }


def qualify_gpu_morph_runtime(
    package_directory: str | Path, *, scene: str | Path | None = None,
    output_directory: str | Path | None = None, executable: str | Path | None = None,
    frames: int = 120, warmup_frames: int = 15,
    minimum_active_fraction: float = 0.25, maximum_p95_render_ms: float = 5.0,
    maximum_p95_gpu_ms: float = 10.0,
    maximum_private_growth_bytes: int = 8 * 1024 * 1024, timeout: float = 120.0,
) -> dict[str, Any]:
    """Run a topology-matched facial character and qualify sparse GPU morph execution."""

    if os.name != "nt":
        raise RuntimeError("GPU morph qualification requires a Windows D3D11 host.")
    package = Path(package_directory).expanduser().resolve()
    player = Path(executable).expanduser().resolve() if executable else package / "TCPlayer.exe"
    manifest = Path(scene).expanduser().resolve() if scene else package / "Content" / "main.tcruntime"
    if not player.is_file() or not manifest.is_file():
        raise FileNotFoundError("GPU morph qualification requires TCPlayer.exe and a runtime scene.")
    output = Path(output_directory).expanduser().resolve() if output_directory else package / "Content" / "Qualification"
    output.mkdir(parents=True, exist_ok=True)
    profile = output / "gpu_morph_profile.jsonl"
    screenshot = output / "gpu_morph.bmp"
    profile.unlink(missing_ok=True)
    screenshot.unlink(missing_ok=True)
    completed = subprocess.run(
        [str(player), "--scene", str(manifest), "--renderer", "d3d11", "--require-renderer",
         "--benchmark-unsynced", "--frames", str(max(3, int(frames))),
         "--log", str(profile), "--screenshot", str(screenshot), "--screenshot-frame", "2"],
        cwd=package, capture_output=True, text=True, timeout=max(1.0, float(timeout)), check=False,
    )
    receipt = summarize_gpu_morph_profile(
        profile, minimum_frames=max(3, int(frames)), warmup_frames=warmup_frames,
        minimum_active_fraction=minimum_active_fraction,
        maximum_p95_render_ms=maximum_p95_render_ms,
        maximum_p95_gpu_ms=maximum_p95_gpu_ms,
        maximum_private_growth_bytes=maximum_private_growth_bytes,
    )
    receipt.update({
        "player": str(player), "scene": str(manifest), "exit_code": completed.returncode,
        "screenshot": str(screenshot),
        "stdout": completed.stdout[-2000:], "stderr": completed.stderr[-2000:],
    })
    receipt["checks"]["clean_exit"] = completed.returncode == 0
    receipt["checks"]["captured_frame"] = (
        screenshot.is_file() and screenshot.stat().st_size > 54
        and screenshot.read_bytes()[:2] == b"BM"
    )
    receipt["qualified"] = all(receipt["checks"].values())
    receipt["status"] = "passed" if receipt["qualified"] else "failed"
    report = output / "gpu_morph_qualification.json"
    receipt["report"] = str(report)
    temporary = report.with_suffix(".tmp")
    temporary.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(report)
    return receipt


__all__ = [
    "qualify_cpu_skinning_runtime", "qualify_gpu_morph_runtime",
    "qualify_renderer_visibility_runtime",
    "summarize_cpu_skinning_profile", "summarize_gpu_morph_profile",
    "summarize_renderer_visibility_profile",
    "write_renderer_visibility_stress_manifest",
]
