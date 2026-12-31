"""Preview simulations, manage colliders and bake effects."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any
from PySide6.QtCore import QThread, Slot
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox
from tech_connector.ui.dcc_viewer.mesh_painter.workers import EffectBakeWorker


class SimulationPlayback:
    """Preview simulations, manage colliders and bake effects."""

    def create_simulation_preset(self, simulation_type: str, material: str) -> dict[str, Any]:
        result = self._execute_tc_simulation_command(
            "simulation.create_" + ("volume" if simulation_type == "volume" else simulation_type),
            {"material": material, "preset": material},
        )
        self._resolved_shaded_status = str(result.get("message") or "Simulation created.")
        self.update_viewport_status()
        return result

    def create_current_mesh_cloth(self, material: str = "cotton") -> dict[str, Any]:
        return self.create_simulation_preset_from_payload(
            "simulation.create_cloth",
            {"material": material, "use_current_mesh": True, "tear_threshold": 1.8},
        )

    def create_simulation_preset_from_payload(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        result = self._execute_tc_simulation_command(command, payload)
        self._resolved_shaded_status = str(result.get("message") or "Simulation created.")
        self.update_viewport_status()
        return result

    def _install_simulation_world(self, world, label: str, *, record_undo: bool = True) -> None:
        from tech_connector.game_engine.runtime.tc_simulation_runtime_service import SimulationRuntimeInstance
        from tech_connector.ui.design_system import set_ui_role

        if record_undo:
            self.push_viewer_undo_state(f"Create {label} simulation")
        self.simulation_world = world
        quality = str(getattr(getattr(world, "effect_system", None), "quality", "realtime") or "realtime").lower()
        profile = {"low": "mobile", "medium": "realtime", "high": "realtime"}.get(quality, quality)
        if profile not in {"cinematic", "photoreal", "realtime", "mobile", "toony", "stylized", "retro"}:
            profile = "realtime"
        self.simulation_runtime = SimulationRuntimeInstance(
            world, profile=profile, tick_rate=max(1.0, float(self.simulation_frame_rate))
        )
        self.simulation_initial_world = self.simulation_runtime.authored_world_snapshot()
        self.compiled_simulation_ir = self.simulation_runtime.compiled
        self.simulation_frame = 1
        self.simulation_cache = None
        self.simulation_cache_recording = False
        if getattr(world, "effect_system", None) is not None:
            if getattr(self, "fx_btn", None) is not None:
                set_ui_role(self.fx_btn, "primary")
                self.fx_btn.setToolTip(
                    f"Active FX: {world.effect_system.name} · {world.effect_system.quality} quality. "
                    "Open for presets and live properties."
                )
            self.viewport_display_source = "compiled"
            self.viewport_shading_mode = "Shader"
            self.show_texture = True
            QTimer.singleShot(0, lambda: self.sync_gpu_viewport(full=False))
        elif getattr(self, "fx_btn", None) is not None:
            set_ui_role(self.fx_btn, "secondary")
            self.fx_btn.setToolTip("Create particle, energy, weather, and world effects, then preview or bake them.")
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    def start_simulation_cache_capture(self, frame_rate: float | None = None) -> dict[str, Any]:
        """Begin explicit frame capture for the active preview simulation."""
        if self.simulation_world is None:
            raise ValueError("Create or preview a simulation before recording its cache.")
        from tech_connector.game_engine.runtime.tc_simulation_service import SimulationCache

        capture_rate = max(1.0, float(frame_rate or self.simulation_frame_rate))
        self.simulation_cache = SimulationCache(
            frame_rate=capture_rate,
            metadata={
                "label": "Garden simulation capture",
                "unit_linear": "centimeters",
                "up_axis": self.viewer_coord_up_axis,
            },
        )
        self.simulation_cache.store(self.simulation_world.capture_frame(self.simulation_frame))
        self.simulation_cache_recording = True
        self._resolved_shaded_status = f"Recording simulation cache at {capture_rate:g} FPS."
        self.update_viewport_status()
        return {"recording": True, "frame_rate": capture_rate, "frame_count": 1}

    def stop_simulation_cache_capture(self) -> dict[str, Any]:
        """Stop cache capture while preserving the recorded frames for bake/export."""
        self.simulation_cache_recording = False
        frame_count = len(getattr(self.simulation_cache, "frames", ()) or ())
        self._resolved_shaded_status = f"Simulation cache capture stopped · {frame_count} frame(s)."
        self.update_viewport_status()
        return {"recording": False, "frame_count": frame_count}

    def preview_effect_asset(self, path: str, asset_id: str = "") -> dict[str, Any]:
        """Load an authored Effect System into the existing Garden viewport."""
        source = Path(path).expanduser().resolve()
        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Effect asset is unreadable: {source}") from exc
        properties = dict(payload.get("properties") or {})
        from tech_connector.game_engine.assets.effect_asset_service import effect_world_from_properties

        world = effect_world_from_properties(
            properties,
            system_id=str(asset_id or payload.get("asset_id") or f"tcfx.{source.stem}"),
            name=str(payload.get("name") or source.stem),
        )
        self._install_simulation_world(world, source.stem, record_undo=False)
        self._active_effect_asset = {
            "asset_id": str(asset_id or payload.get("asset_id") or ""),
            "path": str(source),
            "revision": payload.get("revision"),
        }
        self.set_simulation_playing(True)
        self._resolved_shaded_status = (
            f"Previewing {world.effect_system.name} in Garden · "
            f"{len(world.effect_system.emitters)} emitter(s) · {world.effect_system.quality} quality"
        )
        self.update_viewport_status()
        return {
            "previewing": True,
            "asset_id": self._active_effect_asset["asset_id"],
            "path": str(source),
            "emitter_count": len(world.effect_system.emitters),
            "message": self._resolved_shaded_status,
        }

    def set_simulation_playing(self, playing: bool) -> None:
        self.simulation_playing = bool(playing)
        if self.simulation_playing and self.simulation_world is not None:
            self.simulation_timer.start()
        else:
            self.simulation_timer.stop()
        action = getattr(self, "simulation_play_action", None)
        if action is not None:
            action.setText("Pause Simulation" if self.simulation_playing else "Play Simulation")
            if action.isChecked() != self.simulation_playing:
                action.blockSignals(True)
                action.setChecked(self.simulation_playing)
                action.blockSignals(False)

    def configure_simulation_playback(
        self,
        *,
        frame_rate: float | None = None,
        time_scale: float | None = None,
        fixed_step: bool | None = None,
    ) -> dict[str, Any]:
        """Configure the live Garden simulation transport without rebuilding its world."""
        if frame_rate is not None:
            self.simulation_frame_rate = min(240.0, max(1.0, float(frame_rate)))
            self.simulation_timer.setInterval(max(1, int(round(1000.0 / self.simulation_frame_rate))))
        if time_scale is not None:
            self.simulation_time_scale = min(4.0, max(0.01, float(time_scale)))
        if fixed_step is not None:
            self.simulation_fixed_step = bool(fixed_step)
        runtime = getattr(self, "simulation_runtime", None)
        if runtime is not None:
            runtime.fixed_dt = 1.0 / max(1.0, float(self.simulation_frame_rate))
            runtime.accumulator = min(float(runtime.accumulator), float(runtime.fixed_dt))
        return {
            "frame_rate": float(self.simulation_frame_rate),
            "time_scale": float(self.simulation_time_scale),
            "fixed_step": bool(self.simulation_fixed_step),
        }

    def step_simulation(self) -> dict[str, Any]:
        """Engine-workspace alias for one Garden simulation step."""
        return self.step_active_simulation()

    def advance_simulation(self, _dt: float | None = None) -> dict[str, Any]:
        """Compatibility alias used by host playback controls."""
        return self.step_active_simulation()

    def reset_simulation(self) -> None:
        """Engine-workspace alias for resetting the active Garden simulation."""
        self.reset_active_simulation()

    def start_effect_bake(self, *, start_frame: int, end_frame: int, frame_rate: float) -> dict[str, Any]:
        if self.simulation_world is None or self.simulation_world.effect_system is None:
            raise ValueError("Create an FX system before baking it.")
        if self._effect_bake_thread is not None and self._effect_bake_thread.isRunning():
            return {"started": False, "message": "An effect bake is already running."}
        worker = EffectBakeWorker(
            self.simulation_world,
            start_frame=int(start_frame),
            end_frame=int(end_frame),
            frame_rate=float(frame_rate),
        )
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self.on_effect_bake_progress)
        worker.finished.connect(self.on_effect_bake_finished)
        worker.finished.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self.on_effect_bake_thread_finished)
        thread.finished.connect(thread.deleteLater)
        self._effect_bake_worker = worker
        self._effect_bake_thread = thread
        self._effect_bake_progress = (0, max(0, int(end_frame) - int(start_frame) + 1), int(start_frame), 0.0)
        self._resolved_shaded_status = f"Effect bake queued: frames {int(start_frame)}-{int(end_frame)}"
        self.update_viewport_status()
        thread.start()
        return {
            "started": True,
            "message": self._resolved_shaded_status,
            "start_frame": int(start_frame),
            "end_frame": int(end_frame),
            "frame_rate": float(frame_rate),
        }

    @Slot(int, int, int, float)
    def on_effect_bake_progress(self, completed: int, total: int, frame: int, frames_per_second: float) -> None:
        self._effect_bake_progress = (int(completed), int(total), int(frame), float(frames_per_second))
        self._resolved_shaded_status = (
            f"Baking FX frame {int(frame)}: {int(completed)}/{int(total)} "
            f"({float(frames_per_second):.1f} fps)"
        )
        self.update_viewport_status()

    @Slot(object, bool, str)
    def on_effect_bake_finished(self, cache: Any, success: bool, message: str) -> None:
        if cache is not None:
            self.simulation_cache = cache
        self._resolved_shaded_status = str(message)
        self.update_viewport_status()
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    @Slot()
    def on_effect_bake_thread_finished(self) -> None:
        self._effect_bake_worker = None
        self._effect_bake_thread = None

    def cancel_effect_bake(self) -> bool:
        worker = self._effect_bake_worker
        if worker is None:
            return False
        worker.cancel()
        self._resolved_shaded_status = "Canceling effect bake..."
        self.update_viewport_status()
        return True

    def step_active_simulation(self) -> dict[str, Any]:
        world = getattr(self, "simulation_world", None)
        if world is None:
            return {"stepped": False, "message": "Create a simulation before stepping."}
        frame_dt = (
            1.0 / max(1.0, float(self.simulation_frame_rate))
            if bool(getattr(self, "simulation_fixed_step", True))
            else max(0.001, float(self.simulation_timer.interval()) / 1000.0)
        ) * max(0.01, float(getattr(self, "simulation_time_scale", 1.0)))
        self._sync_live_simulation_colliders(frame_dt)
        runtime = getattr(self, "simulation_runtime", None)
        if runtime is None or runtime.world is not world:
            from tech_connector.game_engine.runtime.tc_simulation_runtime_service import SimulationRuntimeInstance
            runtime = SimulationRuntimeInstance(world, tick_rate=max(1.0, float(self.simulation_frame_rate)))
            self.simulation_runtime = runtime
        # Garden renders the resident world below. Avoid also materializing a
        # second per-particle transport packet and hashing the full world.
        runtime_packet = runtime.advance(
            frame_dt,
            materialize_streams=False,
            include_state_hash=False,
        )
        self.compiled_simulation_ir = runtime.compiled
        dialog = getattr(self, "_fx_properties_dialog", None)
        if dialog is not None and dialog.isVisible() and runtime_packet.diagnostics.get("steps"):
            receipt = runtime_packet.diagnostics["last_execution"]
            if receipt:
                dialog.set_execution_telemetry(receipt)
        self.simulation_world = runtime.world
        world = self.simulation_world
        exotic_view = dict(getattr(self, "_exotic_simulation_view", {}) or {})
        if exotic_view.get("trails"):
            trails = getattr(self, "_exotic_particle_trails", None)
            if not isinstance(trails, dict):
                trails = {}
                self._exotic_particle_trails = trails
            active_keys: set[int] = set()
            for index, particle in enumerate(world.particles[:4096]):
                if not particle.alive:
                    continue
                key = int(particle.particle_id) if int(particle.particle_id) >= 0 else -(index + 1)
                active_keys.add(key)
                history = trails.setdefault(key, [])
                history.append(tuple(particle.position))
                del history[:-96]
            for key in list(trails):
                if key not in active_keys:
                    trails.pop(key, None)
        self.simulation_frame += 1
        if self.simulation_cache_recording and self.simulation_cache is not None:
            self.simulation_cache.store(world.capture_frame(self.simulation_frame))
        gpu = getattr(self, "gpu_viewport", None)
        if gpu is not None and gpu.ready:
            gpu.update_effects(world)
        stats = dict(getattr(gpu, "effect_stats", {}) or {}) if gpu is not None else {}
        gpu_summary = (
            f", GPU {float(stats.get('total_upload_ms', 0.0)):.2f} ms / {int(stats.get('draw_calls', 0))} draws"
            if stats else ""
        )
        self._resolved_shaded_status = (
            f"Simulation frame {self.simulation_frame}: {len(world.particles)} particles, "
            f"{sum(len(volume.cells) for volume in world.volumes.values())} active voxels{gpu_summary}"
        )
        if exotic_view.get("conservation"):
            from tech_connector.game_engine.runtime.tc_exotic_simulation_service import simulation_diagnostics
            diagnostics = simulation_diagnostics(world)
            momentum = math.sqrt(sum(value * value for value in diagnostics["linear_momentum"]))
            self._resolved_shaded_status += (
                f" · mass {diagnostics['total_mass']:.4g} · charge {diagnostics['total_charge']:.4g}"
                f" · |p| {momentum:.3g} · KE {diagnostics['kinetic_energy']:.4g}"
            )
            if diagnostics["pic_grids"]:
                pic = diagnostics["pic_grids"][0]
                self._resolved_shaded_status += (
                    f" · |E|max {float(pic.get('maximum_field', 0.0)):.3g}"
                    f" · Gauss residual {float(pic.get('gauss_residual_l2', 0.0)):.3g}"
                )
            if diagnostics["magnetic_grids"]:
                magnetic = diagnostics["magnetic_grids"][0]
                self._resolved_shaded_status += (
                    f" · |B|max {float(magnetic.get('maximum_field', 0.0)):.3g}"
                    f" · current {float(magnetic.get('current_rms', 0.0)):.3g}"
                    f" · reconnect {float(magnetic.get('reconnection_energy', 0.0)):.3g}"
                )
        self.update_viewport_status()
        profile_interval = max(1, int(max(1.0, float(self.simulation_frame_rate)) / 4.0))
        if self.simulation_frame % profile_interval == 0:
            profile_signal = getattr(self, "fx_profile_updated", None)
            if profile_signal is not None:
                health = runtime.health_snapshot().to_dict()
                health["renderer"] = stats
                health["effect_metrics"] = dict(
                    getattr(getattr(world, "effect_system", None), "performance_metrics", {}) or {}
                )
                profile_signal.emit(health)
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()
        return {
            "stepped": True,
            "frame": self.simulation_frame,
            "runtime_tick": runtime_packet.tick,
            "runtime_packet": runtime_packet.to_dict(),
            "message": self._resolved_shaded_status,
        }

    def reset_active_simulation(self) -> None:
        if self.simulation_initial_world is None:
            return
        self.set_simulation_playing(False)
        self.simulation_world = copy.deepcopy(self.simulation_initial_world)
        self._exotic_particle_trails = {}
        from tech_connector.game_engine.runtime.tc_simulation_runtime_service import SimulationRuntimeInstance
        previous = getattr(self, "simulation_runtime", None)
        self.simulation_runtime = SimulationRuntimeInstance(
            self.simulation_world, tick_rate=max(1.0, float(self.simulation_frame_rate)),
            profile=getattr(previous, "profile", "realtime"),
            backend=getattr(previous, "backend", "auto"),
            backend_order=getattr(previous, "backend_order", None),
        )
        self.compiled_simulation_ir = self.simulation_runtime.compiled
        dialog = getattr(self, "_fx_properties_dialog", None)
        if dialog is not None:
            dialog.set_effect_system(self.simulation_world.effect_system)
        self.simulation_frame = 1
        self.simulation_cache_recording = False
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    def add_current_mesh_as_simulation_collider(self) -> dict[str, Any]:
        from tech_connector.game_engine.runtime.tc_simulation_service import SimulationWorld, TriangleMeshCollider

        topology, _colors, _proxies = self._canonical_mesh_topology()
        if self.simulation_world is None:
            self._install_simulation_world(SimulationWorld(), "collision")
        self.simulation_world.mesh_colliders.append(TriangleMeshCollider(
            list(topology.vertices), list(topology.faces),
            source_id="current_mesh", live=True,
        ))
        from tech_connector.game_engine.runtime.tc_simulation_runtime_service import copy_simulation_world
        self.simulation_initial_world = copy_simulation_world(self.simulation_world)
        message = f"Added quad-preserving mesh collider: {len(topology.faces)} polygon faces."
        self._resolved_shaded_status = message
        self.update_viewport_status()
        return {"collider_faces": len(topology.faces), "message": message}

    def _sync_live_simulation_colliders(self, dt: float) -> None:
        world = getattr(self, "simulation_world", None)
        live_colliders = [collider for collider in getattr(world, "mesh_colliders", ()) if collider.live]
        if not live_colliders:
            return
        topology, _colors, _proxies = self._canonical_mesh_topology()
        vertices = list(topology.vertices)
        if not vertices:
            return
        new_center = tuple(sum(point[axis] for point in vertices) / len(vertices) for axis in range(3))
        for collider in live_colliders:
            old_vertices = list(collider.vertices)
            old_center = tuple(sum(point[axis] for point in old_vertices) / len(old_vertices) for axis in range(3)) if old_vertices else new_center
            collider.velocity = tuple((new_center[axis] - old_center[axis]) / max(1.0e-9, dt) for axis in range(3))
            topology_changed = tuple(collider.faces) != tuple(topology.faces)
            collider.vertices = list(vertices)
            collider.faces = list(topology.faces)
            collider.mark_geometry_dirty(topology_changed=topology_changed)

    def add_current_mesh_as_simulation_emitter(self, material: str = "water") -> dict[str, Any]:
        from tech_connector.game_engine.runtime.tc_simulation_service import GeometryEmitter, SimulationWorld

        topology, _colors, _proxies = self._canonical_mesh_topology()
        if self.simulation_world is None:
            self._install_simulation_world(SimulationWorld(), "emitter")
        emitter = GeometryEmitter(
            list(topology.vertices), list(topology.faces), material=str(material), rate=120.0,
        )
        source_map = (getattr(self, "deformation_weight_maps", {}) or {}).get("emission_source")
        if source_map is not None and len(source_map.values) == len(topology.vertices):
            emitter.set_source_weights(source_map.values, name=source_map.name, revision=source_map.revision)
        self.simulation_world.emitters.append(emitter)
        from tech_connector.game_engine.runtime.tc_simulation_runtime_service import copy_simulation_world
        self.simulation_initial_world = copy_simulation_world(self.simulation_world)
        message = f"Added geometry emitter: {len(topology.faces)} polygon faces -> {material}."
        self._resolved_shaded_status = message
        self.update_viewport_status()
        return {"emitter_faces": len(topology.faces), "material": material, "message": message}

    def add_default_simulation_gravity_source(self) -> dict[str, Any]:
        from tech_connector.game_engine.runtime.tc_simulation_service import ForceField, SimulationWorld

        if self.simulation_world is None:
            self._install_simulation_world(SimulationWorld(fields=[]), "gravity")
        self.simulation_world.fields.append(ForceField(
            "gravity_source", vector=(0.05, 0.0, 0.0), center=(0.0, 0.0, 0.0), strength=9.81, radius=0.0,
        ))
        from tech_connector.game_engine.runtime.tc_simulation_runtime_service import copy_simulation_world
        self.simulation_initial_world = copy_simulation_world(self.simulation_world)
        return {"message": "Added inverse-square gravity source at the origin."}

    def show_simulation_transfer_manifest(self) -> None:
        target, ok = QInputDialog.getItem(
            self, "Simulation Transfer", "Destination:", ["Unreal", "Unity", "Houdini", "Maya", "Blender", "Generic"], 0, False
        )
        if not ok:
            return
        try:
            result = self._execute_tc_simulation_command("simulation.build_transfer_manifest", {"target": str(target).lower()})
            QMessageBox.information(self, "Simulation Transfer Manifest", json.dumps(result["manifest"], indent=2))
        except Exception as exc:
            QMessageBox.warning(self, "Simulation Transfer Failed", str(exc))

    def show_simulation_runtime_setup(self) -> None:
        if self.simulation_world is None:
            QMessageBox.information(self, "Runtime Setup", "Create an effect or simulation before configuring its game runtime.")
            return
        from tech_connector.ui.simulation_runtime_setup_dialog import SimulationRuntimeSetupDialog

        dialog = SimulationRuntimeSetupDialog(self.simulation_world, self)
        if dialog.exec() != QDialog.Accepted:
            return
        result = self._execute_tc_engine_command("engine.configure_runtime", dialog.selection())
        self._resolved_shaded_status = str(result.get("message") or "Runtime setup applied.")
        self.update_viewport_status()
