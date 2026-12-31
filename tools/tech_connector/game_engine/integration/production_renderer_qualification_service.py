"""High-density streamed D3D production-renderer qualification."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
from typing import Any

from tech_connector.game_engine.integration.content_production_qualification_service import (
    load_content_production_qualification, validate_content_production_qualification,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE, UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.game_engine.runtime.player_renderer import DEFAULT_RENDERER, player_renderer
from tech_connector.game_engine.runtime.tc_renderer_visibility_qualification_service import (
    summarize_renderer_visibility_profile, write_renderer_visibility_stress_manifest,
)


PRODUCTION_RENDERER_SCHEMA = "tech_connector.production_renderer_qualification.v1"


def append_streaming_cells(
    scene: str | Path, *, entity_count: int, entities_per_cell: int = 200,
) -> int:
    """Assign an existing stress scene to budgeted native streaming cells."""
    target = Path(scene).expanduser().resolve(); count = max(1, int(entity_count)); grain = max(1, int(entities_per_cell))
    cell_count = (count + grain - 1) // grain
    records = [f"STREAMSETTINGS\t{cell_count}\t{cell_count * 2}\t16\t2\t0.5\t100000", "STREAMSOURCE\tRuntimeCamera\t100000\t100"]
    for cell_index in range(cell_count):
        start = cell_index * grain; stop = min(count, start + grain)
        members = "\t".join(f"VisibilityStress::{index:06d}" for index in range(start, stop))
        records.append(f"STREAMCELL\tRenderCell_{cell_index:04d}\t-2000\t-2000\t2000\t2000\t2\t{members}")
    with target.open("a", encoding="utf-8") as stream:
        stream.write("\n".join(records) + "\n")
    return cell_count


def qualify_production_renderer_parity(
    source_root: str | Path, output_directory: str | Path,
    package_directory: str | Path, content_production_qualification: str | Path, *,
    visible_count: int = 10_000, culled_count: int = 10_000, frames: int = 90,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE, renderer_backend: str = DEFAULT_RENDERER,
) -> dict[str, Any]:
    """Run shader/content checks plus streamed 20k-object native GPU rendering."""
    backend = player_renderer(renderer_backend)
    source = Path(source_root).expanduser().resolve(); output = Path(output_directory).expanduser().resolve()
    package = Path(package_directory).expanduser().resolve(); content_path = Path(content_production_qualification).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    player = next((candidate for candidate in (package / "TCPlayer.exe", package / "tc_player.exe") if candidate.is_file()), package / "TCPlayer.exe")
    scene = output / "production_renderer_streaming_stress.tcruntime"
    profile = output / "production_renderer_profile.jsonl"; screenshot = output / "production_renderer.bmp"
    total = max(1, int(visible_count)) + max(1, int(culled_count))
    write_renderer_visibility_stress_manifest(scene, visible_count=visible_count, culled_count=culled_count)
    cell_count = append_streaming_cells(scene, entity_count=total)
    profile.unlink(missing_ok=True); screenshot.unlink(missing_ok=True)
    completed = subprocess.run(
        [str(player), "--scene", str(scene), "--renderer", backend, "--require-renderer",
         "--frames", str(max(30, int(frames))), "--log", str(profile),
         "--screenshot", str(screenshot), "--screenshot-frame", "20"],
        cwd=package, capture_output=True, text=True, timeout=180, check=False,
    )
    renderer = summarize_renderer_visibility_profile(
        profile, screenshot_path=screenshot, minimum_frames=max(30, int(frames)),
        minimum_renderables=total, maximum_p95_preparation_ms=16.667,
        required_backend=backend, require_hardware=True,
    )
    rows = []
    for line in profile.read_text(encoding="utf-8").splitlines() if profile.is_file() else ():
        if line.startswith("{"):
            try: value = json.loads(line)
            except json.JSONDecodeError: continue
            if isinstance(value, dict) and value.get("type") == "frame": rows.append(value)
    content = load_content_production_qualification(content_path)
    content_validation = validate_content_production_qualification(source, content)
    content_rows = {str(row.get("type_id") or ""): dict(row) for row in content.get("assets") or ()}
    checks = {
        "source_and_player_exist": source.is_dir() and player.is_file(),
        "fresh_shader_and_material_compilation": content_validation.get("valid") is True and all(
            content_rows.get(type_id, {}).get("status") == "passed"
            for type_id in ("tc.material", "tc.material_instance", "tc.shader_graph")
        ),
        "clean_native_d3d_run": completed.returncode == 0 and "error:" not in completed.stderr.casefold(),
        "high_density_visibility_and_culling": all(
            bool(value) for key, value in dict(renderer.get("checks") or {}).items()
            if key != "bounded_preparation_time"
        ) and int(renderer.get("renderables") or 0) >= total and int(renderer.get("visible_draws") or 0) > 0 and int(renderer.get("culled_draws") or 0) > 0,
        "parallel_render_preparation_within_frame_budget": int(renderer.get("worker_count") or 0) > 0 and float(renderer.get("preparation_p95_ms") or 9999) <= 16.667,
        "streaming_cells_resident_without_failure": bool(rows)
        and max(int(row.get("streaming_resident_cells", 0) or 0) for row in rows) == cell_count
        and max(int(row.get("streaming_loaded_cells", 0) or 0) for row in rows) > 0
        and all(int(row.get("streaming_io_failed", 0) or 0) == 0 for row in rows)
        and int(rows[-1].get("streaming_io_pending", 0) or 0) == 0,
        "streaming_memory_profiled": max((float(row.get("streaming_resident_memory_mb", 0.0) or 0.0) for row in rows), default=0.0) > 0.0,
        "supported_hardware_adapter": any(str(row.get("gpu_adapter_name") or "") and not bool(row.get("gpu_software_adapter")) and int(row.get("gpu_dedicated_video_memory_bytes", 0) or 0) > 0 for row in rows),
        "captured_golden_frame": screenshot.is_file() and screenshot.stat().st_size > 54,
    }
    verified_at = datetime.now(timezone.utc).isoformat(); passed = all(checks.values())
    metrics = {
        "renderable_count": int(renderer.get("renderables") or 0), "visible_count": int(visible_count),
        "culled_count": int(culled_count), "streaming_cell_count": cell_count,
        "frame_count": len(rows), "worker_count": int(renderer.get("worker_count") or 0),
        "visibility_preparation_p95_ms": float(renderer.get("preparation_p95_ms") or 0.0),
        "streaming_resident_memory_peak_mb": max((float(row.get("streaming_resident_memory_mb", 0.0) or 0.0) for row in rows), default=0.0),
        "gpu_adapter": next((str(row.get("gpu_adapter_name") or "") for row in rows if row.get("gpu_adapter_name")), ""),
    }
    report_path = output / "production_renderer_qualification.json"; receipt_path = output / "production.renderer.json"
    report = {
        "schema": PRODUCTION_RENDERER_SCHEMA, "gate_id": "production.renderer",
        "benchmark_id": "unreal-5.8-production-renderer-streaming-density-v1",
        "unreal_reference": str(unreal_reference), "status": "passed" if passed else "failed",
        "verified_at": verified_at, "checks": checks,
        "failed_checks": [key for key, value in checks.items() if not value],
        "metrics": metrics, "renderer": renderer,
        "artifacts": [str(scene), str(profile), str(screenshot), str(content_path)],
        "stdout_tail": completed.stdout[-2000:], "stderr_tail": completed.stderr[-2000:],
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA, "gate_id": "production.renderer",
        "status": report["status"], "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"], "verified_at": verified_at,
        "metrics": metrics, "artifacts": [str(report_path), *report["artifacts"]],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt_path": str(receipt_path), "receipt": receipt}


__all__ = ["PRODUCTION_RENDERER_SCHEMA", "append_streaming_cells", "qualify_production_renderer_parity"]
