"""Adjust effects, position emitters and inspect rendering costs."""

from __future__ import annotations

import copy
import math
from typing import Any
from PySide6.QtCore import QPointF
from tech_connector.ui.design_system import set_status_state
from tech_connector.ui.dcc_viewer.mesh_painter.geometry import _vec_add, _vec_scale


class EffectControls:
    """Adjust effects, position emitters and inspect rendering costs."""

    def show_fx_properties(self) -> None:
        from tech_connector.ui.game_engine.fx_properties import FxPropertiesDialog

        dialog = getattr(self, "_fx_properties_dialog", None)
        if dialog is None:
            dialog = FxPropertiesDialog(parent=self)
            dialog.create_requested.connect(self._create_fx_from_properties)
            dialog.simulation_lab_create_requested.connect(self._create_exotic_simulation_from_properties)
            dialog.simulation_lab_view_changed.connect(self._set_exotic_simulation_view)
            dialog.parameter_changed.connect(self._set_fx_property_from_dialog)
            dialog.renderer_changed.connect(self._set_fx_renderer_from_dialog)
            dialog.solo_emitter_requested.connect(self._solo_fx_emitter_from_dialog)
            dialog.emitter_manipulation_requested.connect(self._set_fx_emitter_manipulation_from_dialog)
            dialog.renderer_budget_changed.connect(self._configure_fx_renderer_budget_from_dialog)
            dialog.renderer_stats_requested.connect(self._refresh_fx_renderer_stats_for_dialog)
            dialog.debug_capture_requested.connect(self._capture_fx_debug_for_dialog)
            dialog.preview_toggled.connect(self.set_simulation_playing)
            dialog.bake_requested.connect(self._bake_active_fx_from_properties)
            dialog.reset_requested.connect(self.reset_active_simulation)
            self._fx_properties_dialog = dialog
        system = getattr(getattr(self, "simulation_world", None), "effect_system", None)
        dialog.set_effect_system(system)
        dialog.set_performance_budget(dict(getattr(self, "_effect_renderer_budget", {}) or {}))
        dialog.set_previewing(bool(getattr(self, "simulation_playing", False)))
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _create_fx_from_properties(self, preset: str, quality: str, seed: int) -> None:
        self.create_simulation_preset_from_payload(
            "simulation.create_effect",
            {"preset": str(preset), "quality": str(quality), "seed": int(seed)},
        )
        self.set_simulation_playing(True)
        dialog = getattr(self, "_fx_properties_dialog", None)
        if dialog is not None:
            dialog.set_effect_system(self.simulation_world.effect_system)
            dialog.set_previewing(True)

    def _create_exotic_simulation_from_properties(
        self, preset: str, accuracy: str, seed: int, particle_count: int,
        interaction_method: str, opening_angle: float,
    ) -> None:
        from tech_connector.game_engine.runtime.tc_exotic_simulation_service import create_exotic_simulation

        self.simulation_world = create_exotic_simulation(
            str(preset), seed=int(seed), particle_count=int(particle_count)
        )
        self.simulation_world.scale.accuracy_mode = str(accuracy)
        self.simulation_world.interactions.long_range_method = str(interaction_method)
        self.simulation_world.interactions.opening_angle = float(opening_angle)
        self.simulation_initial_world = copy.deepcopy(self.simulation_world)
        self._exotic_simulation_view = {"field_lines": True, "trails": True, "conservation": True}
        self.set_simulation_playing(True)
        dialog = getattr(self, "_fx_properties_dialog", None)
        if dialog is not None:
            dialog.set_previewing(True)
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    def _set_exotic_simulation_view(self, settings: dict[str, Any]) -> None:
        self._exotic_simulation_view = dict(settings or {})
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    def _set_fx_property_from_dialog(self, path: str, value: Any) -> None:
        self.create_simulation_preset_from_payload(
            "simulation.set_effect_parameter",
            {"path": str(path), "value": value},
        )
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    def _set_fx_renderer_from_dialog(self, emitter_id: str, renderer_type: str) -> None:
        system = getattr(getattr(self, "simulation_world", None), "effect_system", None)
        if system is None:
            return
        emitter = next((item for item in system.emitters if item.emitter_id == str(emitter_id)), None)
        if emitter is None:
            return
        renderer = dict(emitter.renderer or {})
        renderer["type"] = str(renderer_type)
        self._set_fx_property_from_dialog(f"emitter.{emitter.emitter_id}.renderer", renderer)

    def _solo_fx_emitter_from_dialog(self, emitter_id: str, soloed: bool) -> None:
        system = getattr(getattr(self, "simulation_world", None), "effect_system", None)
        if system is None:
            return
        from tech_connector.game_engine.runtime.tc_effect_system_service import set_effect_parameter

        if soloed:
            self._fx_solo_restore = {emitter.emitter_id: bool(emitter.enabled) for emitter in system.emitters}
            for emitter in system.emitters:
                set_effect_parameter(system, f"emitter.{emitter.emitter_id}.enabled", emitter.emitter_id == str(emitter_id))
            self._resolved_shaded_status = f"Soloing FX emitter {emitter_id}."
        else:
            restore = dict(getattr(self, "_fx_solo_restore", {}) or {})
            for emitter in system.emitters:
                set_effect_parameter(system, f"emitter.{emitter.emitter_id}.enabled", restore.get(emitter.emitter_id, True))
            self._fx_solo_restore = {}
            self._resolved_shaded_status = "Restored all FX emitters."
        self.simulation_initial_world = copy.deepcopy(self.simulation_world)
        self.update_viewport_status()

    def _set_fx_emitter_manipulation_from_dialog(
        self, emitter_id: str, active: bool, move_live_particles: bool
    ) -> None:
        system = getattr(getattr(self, "simulation_world", None), "effect_system", None)
        if system is None:
            return
        from tech_connector.game_engine.runtime.tc_effect_system_service import set_effect_emitter_interactive

        previous = str(getattr(self, "_fx_manipulator_emitter_id", "") or "")
        if previous and (not active or previous != str(emitter_id)):
            try:
                set_effect_emitter_interactive(system, previous, False)
            except KeyError:
                pass
        if active:
            set_effect_emitter_interactive(system, str(emitter_id), True)
            self._fx_manipulator_emitter_id = str(emitter_id)
            self._fx_manipulator_move_particles = bool(move_live_particles)
            self.set_simulation_playing(True)
            self._resolved_shaded_status = (
                f"Emitter {emitter_id} active · drag the cyan viewport handle to sculpt the effect live."
            )
        else:
            self._fx_manipulator_emitter_id = ""
            self._fx_emitter_drag = None
            self._resolved_shaded_status = "FX emitter manipulation stopped."
        initial_system = getattr(getattr(self, "simulation_initial_world", None), "effect_system", None)
        if initial_system is not None:
            try:
                set_effect_emitter_interactive(initial_system, str(emitter_id), bool(active))
            except KeyError:
                pass
        self.update_viewport_status()
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    def active_fx_emitter(self) -> Any:
        system = getattr(getattr(self, "simulation_world", None), "effect_system", None)
        emitter_id = str(getattr(self, "_fx_manipulator_emitter_id", "") or "")
        if system is None or not emitter_id:
            return None
        return next((item for item in system.emitters if item.emitter_id == emitter_id), None)

    def fx_emitter_screen_handle(self) -> dict[str, Any] | None:
        emitter = self.active_fx_emitter()
        if emitter is None or getattr(self, "canvas", None) is None:
            return None
        from tech_connector.game_engine.runtime.tc_effect_system_service import effect_emitter_anchor

        anchor_shared = effect_emitter_anchor(emitter)
        anchor_display = self.shared_local_to_display_local(anchor_shared)
        rect = self.canvas.dcc_viewport_projection_rect()
        sx, sy, depth = self.viewport_camera.project_world_to_screen(
            anchor_display, max(1.0, rect.width()), max(1.0, rect.height())
        )
        return {
            "emitter_id": emitter.emitter_id,
            "anchor_shared": anchor_shared,
            "anchor_display": anchor_display,
            "screen": QPointF(float(sx + rect.x()), float(sy + rect.y())),
            "depth": float(depth),
        }

    def begin_fx_emitter_drag(self, position: QPointF, *, max_distance_px: float = 28.0) -> bool:
        handle = self.fx_emitter_screen_handle()
        if handle is None:
            return False
        screen = handle["screen"]
        if math.hypot(float(position.x() - screen.x()), float(position.y() - screen.y())) > max_distance_px:
            return False
        self._fx_emitter_drag = {
            **handle,
            "start_screen": QPointF(position),
            "last_position": handle["anchor_shared"],
        }
        self._resolved_shaded_status = f"Dragging FX emitter {handle['emitter_id']} live."
        return True

    def update_fx_emitter_drag(self, position: QPointF) -> tuple[float, float, float] | None:
        drag = getattr(self, "_fx_emitter_drag", None)
        system = getattr(getattr(self, "simulation_world", None), "effect_system", None)
        if not drag or system is None or getattr(self, "canvas", None) is None:
            return None
        rect = self.canvas.dcc_viewport_projection_rect()
        width, height = max(1.0, rect.width()), max(1.0, rect.height())
        delta = position - drag["start_screen"]
        _forward, right, up = self.viewport_camera.view_axes()
        world_per_px_y = (
            2.0 * max(0.1, float(drag["depth"]))
            * math.tan(math.radians(self.viewport_camera.fov_degrees * 0.5)) / height
        )
        world_per_px_x = world_per_px_y * width / height
        display_delta = _vec_add(
            _vec_scale(right, float(delta.x()) * world_per_px_x),
            _vec_scale(up, -float(delta.y()) * world_per_px_y),
        )
        target_display = _vec_add(drag["anchor_display"], display_delta)
        target_shared = self.display_local_to_shared_local(target_display)
        from tech_connector.game_engine.runtime.tc_effect_system_service import move_effect_emitter

        moved = move_effect_emitter(
            system, drag["emitter_id"], target_shared, world=self.simulation_world,
            move_live_particles=bool(getattr(self, "_fx_manipulator_move_particles", False)),
        )
        drag["last_position"] = moved
        self._resolved_shaded_status = (
            f"Emitter {drag['emitter_id']} · {moved[0]:.2f}, {moved[1]:.2f}, {moved[2]:.2f}"
        )
        self.update_viewport_status()
        return moved

    def end_fx_emitter_drag(self) -> tuple[float, float, float] | None:
        drag = getattr(self, "_fx_emitter_drag", None)
        if not drag:
            return None
        moved = tuple(float(value) for value in drag["last_position"])
        initial_system = getattr(getattr(self, "simulation_initial_world", None), "effect_system", None)
        if initial_system is not None:
            from tech_connector.game_engine.runtime.tc_effect_system_service import move_effect_emitter
            try:
                move_effect_emitter(initial_system, drag["emitter_id"], moved)
            except KeyError:
                pass
        self._fx_emitter_drag = None
        self._resolved_shaded_status = f"Emitter {drag['emitter_id']} moved · live preview remains active."
        self.update_viewport_status()
        return moved

    def _configure_fx_renderer_budget_from_dialog(self, budget: object) -> None:
        result = self.create_simulation_preset_from_payload(
            "simulation.configure_renderer_budget", dict(budget or {})
        )
        dialog = getattr(self, "_fx_properties_dialog", None)
        if dialog is not None:
            dialog.set_performance_budget(dict(result.get("budget") or {}))
            self._refresh_fx_renderer_stats_for_dialog()

    def _refresh_fx_renderer_stats_for_dialog(self) -> None:
        result = self.create_simulation_preset_from_payload("simulation.renderer_stats", {})
        dialog = getattr(self, "_fx_properties_dialog", None)
        if dialog is not None:
            dialog.set_renderer_stats(dict(result.get("stats") or {}))

    def _capture_fx_debug_for_dialog(self, options: object) -> None:
        dialog = getattr(self, "_fx_properties_dialog", None)
        world = getattr(self, "simulation_world", None)
        if dialog is None or getattr(world, "effect_system", None) is None:
            return
        from tech_connector.game_engine.runtime.tc_fx_debugger_service import run_fx_debug_world

        try:
            values = dict(options or {})
            result = run_fx_debug_world(
                world,
                frame_count=int(values.get("frame_count", 60)),
                frame_rate=float(getattr(self, "simulation_frame_rate", 60.0)),
                breakpoints=values.get("breakpoints") or (),
                particle_limit=int(values.get("particle_limit", 256)),
            )
        except Exception as error:
            set_status_state(dialog.debug_status, "error", f"FX trace failed · {error}")
            return
        dialog.set_debug_session(result)

    def _bake_active_fx_from_properties(self) -> None:
        self.create_simulation_preset_from_payload(
            "simulation.bake_effect",
            {
                "start_frame": int(getattr(self, "_dcc_timeline_frame_start", 1)),
                "end_frame": int(getattr(self, "_dcc_timeline_frame_end", 120)),
                "frame_rate": float(getattr(self, "simulation_frame_rate", 30.0)),
            },
        )
