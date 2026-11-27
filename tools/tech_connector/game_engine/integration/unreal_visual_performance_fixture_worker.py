"""Unreal-side worker for the matched visual/performance qualification.

This file is executed by UnrealEditor-Cmd, not by the Tech Connector process.
The automation scheduler is required because screenshots complete on later
editor ticks.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import time
import uuid

import unreal


RESULT = Path(os.environ["TC_UNREAL_VISUAL_RESULT"]).resolve()
SCREENSHOT = Path(os.environ["TC_UNREAL_VISUAL_SCREENSHOT"]).resolve()
RESULT.parent.mkdir(parents=True, exist_ok=True)
SCREENSHOT.parent.mkdir(parents=True, exist_ok=True)


def _write(payload):
    temporary = RESULT.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(RESULT)


def _percentile(values, percentile):
    rows = sorted(float(value) for value in values if math.isfinite(float(value)))
    if not rows:
        return 0.0
    index = min(len(rows) - 1, max(0, int(math.ceil((percentile / 100.0) * len(rows))) - 1))
    return rows[index]


def _spawn_scene():
    map_path = "/Game/Qualification/VisualPerformanceMap_" + uuid.uuid4().hex[:10]
    if not unreal.EditorLevelLibrary.new_level(map_path):
        raise RuntimeError("Unreal could not create the visual-performance map.")
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    cube_mesh = unreal.load_asset("/Engine/BasicShapes/Cube.Cube")
    if cube_mesh is None:
        raise RuntimeError("Unreal basic cube mesh is unavailable.")

    floor = actors.spawn_actor_from_class(
        unreal.StaticMeshActor, unreal.Vector(250.0, 0.0, -25.0), unreal.Rotator(0.0, 0.0, 0.0),
    )
    floor.set_actor_label("BenchmarkFloor")
    floor.static_mesh_component.set_static_mesh(cube_mesh)
    floor.set_actor_scale3d(unreal.Vector(8.0, 8.0, 0.5))

    for index, (y, z, scale) in enumerate(((-180.0, 55.0, 1.1), (0.0, 85.0, 1.7), (180.0, 45.0, 0.9))):
        actor = actors.spawn_actor_from_class(
            unreal.StaticMeshActor, unreal.Vector(260.0, y, z), unreal.Rotator(0.0, index * 22.5, 0.0),
        )
        actor.set_actor_label("BenchmarkCube_%02d" % index)
        actor.static_mesh_component.set_static_mesh(cube_mesh)
        actor.set_actor_scale3d(unreal.Vector(scale, scale, scale))

    sun = actors.spawn_actor_from_class(
        unreal.DirectionalLight, unreal.Vector(0.0, 0.0, 400.0), unreal.Rotator(-38.0, -28.0, 0.0),
    )
    sun.set_actor_label("BenchmarkSun")
    sun_component = sun.get_component_by_class(unreal.DirectionalLightComponent)
    if sun_component is None:
        raise RuntimeError("Unreal directional-light component is unavailable.")
    sun_component.set_editor_property("intensity", 6.0)
    fill = actors.spawn_actor_from_class(
        unreal.SkyLight, unreal.Vector(0.0, 0.0, 300.0), unreal.Rotator(0.0, 0.0, 0.0),
    )
    fill.set_actor_label("BenchmarkSky")
    fill_component = fill.get_component_by_class(unreal.SkyLightComponent)
    if fill_component is None:
        raise RuntimeError("Unreal skylight component is unavailable.")
    fill_component.set_editor_property("intensity", 1.0)

    camera = actors.spawn_actor_from_class(
        unreal.CameraActor, unreal.Vector(-650.0, 0.0, 270.0), unreal.Rotator(-13.0, 0.0, 0.0),
    )
    camera.set_actor_label("BenchmarkCamera")
    camera.camera_component.set_editor_property("field_of_view", 55.0)
    return camera


try:
    unreal.EditorPythonScripting.set_keep_python_script_alive(True)
    CAMERA = _spawn_scene()
    _write({"status": "scheduled", "screenshot": str(SCREENSHOT)})

    @unreal.AutomationScheduler.add_latent_command
    def _capture_and_measure():
        unreal.AutomationLibrary.set_scalability_quality_to_epic(CAMERA)
        unreal.AutomationLibrary.finish_loading_before_screenshot()
        for _ in range(30):
            yield
        frame_ms = []
        previous = time.perf_counter()
        for _ in range(120):
            yield
            current = time.perf_counter()
            frame_ms.append((current - previous) * 1000.0)
            previous = current
        started = time.perf_counter()
        task = unreal.AutomationLibrary.take_high_res_screenshot(
            1280, 720, str(SCREENSHOT), camera=CAMERA, mask_enabled=False,
            capture_hdr=False, comparison_tolerance=unreal.ComparisonTolerance.LOW,
            comparison_notes="Tech Connector Unreal 5.8 visual-performance reference",
            delay=0.0, force_game_view=True,
        )
        if not task.is_valid_task():
            raise RuntimeError("Unreal rejected the high-resolution screenshot task.")
        while not task.is_task_done():
            yield
        _write({
            "status": "passed" if SCREENSHOT.is_file() else "failed",
            "screenshot": str(SCREENSHOT),
            "screenshot_bytes": SCREENSHOT.stat().st_size if SCREENSHOT.is_file() else 0,
            "sample_count": len(frame_ms),
            "frame_average_ms": sum(frame_ms) / len(frame_ms) if frame_ms else 0.0,
            "frame_p95_ms": _percentile(frame_ms, 95.0),
            "frame_maximum_ms": max(frame_ms) if frame_ms else 0.0,
            "screenshot_seconds": time.perf_counter() - started,
        })
        unreal.log("TC_UNREAL_VISUAL_PERFORMANCE_COMPLETE")
        unreal.EditorPythonScripting.set_keep_python_script_alive(False)
except Exception as exc:
    _write({"status": "failed", "error": type(exc).__name__ + ": " + str(exc)})
    unreal.log_error("TC_UNREAL_VISUAL_PERFORMANCE_FAILED: " + str(exc))
    unreal.EditorPythonScripting.set_keep_python_script_alive(False)
