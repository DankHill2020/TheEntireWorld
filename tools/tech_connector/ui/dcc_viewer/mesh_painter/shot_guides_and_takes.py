"""Arrange shot guides, choose a take and send its camera to Unreal."""

from __future__ import annotations

import copy
import json
import logging
import math
from typing import Any
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QInputDialog, QMessageBox
from tech_connector.services.perspective_guide_solver_service import solve_perspective_guides
from tech_connector.ui.dcc_viewer.mesh_painter.workers import SceneProxyInstance, ShotTakeProfile
from tech_connector.ui.dcc_viewer.mesh_painter.geometry import (
    MayaViewportCamera,
    _rotate_vec_around_axis,
    _vec_normalize,
)

LOGGER = logging.getLogger("tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_01")


class ShotGuidesAndTakes:
    """Arrange shot guides, choose a take and send its camera to Unreal."""

    def active_shot_guide_names(self) -> list[str]:
        mode = str(getattr(self, "shot_guide_mode", "Off") or "Off")
        if mode.startswith("1-Point"):
            return ["VP1"]
        if mode.startswith("2-Point"):
            return ["VP1", "VP2"]
        if mode.startswith("3-Point"):
            return ["VP1", "VP2", "VP3"]
        if mode.startswith("4-Point"):
            return ["VP1", "VP2", "VP3", "VP4", "VP5"]
        if mode.startswith("5-Point"):
            return ["VP1", "VP2", "VP3", "VP4", "VP5"]
        if mode.startswith("6-Point"):
            return ["VP1", "VP2", "VP3", "VP4", "VP5", "VP6"]
        return []

    def default_shot_guide_points_normalized(self, mode: str) -> dict[str, tuple[float, float]]:
        if str(mode or "").startswith(("4-Point", "5-Point", "6-Point")):
            return {
                "VP1": (0.08, 0.5),
                "VP2": (0.92, 0.5),
                "VP3": (0.5, 0.08),
                "VP4": (0.5, 0.92),
                "VP5": (0.5, 0.5),
                "VP6": (0.5, 0.55),
            }
        if str(mode or "").startswith("1-Point"):
            return {"VP1": (0.5, 0.42), "VP5": (0.5, 0.5)}
        return {
            "VP1": (-0.3, 0.42),
            "VP2": (1.3, 0.42),
            "VP3": (0.5, -0.55),
            "VP5": (0.5, 0.5),
        }

    def shot_guide_points_for_view(self, width: float, height: float) -> dict[str, QPointF]:
        points = dict(getattr(self, "_shot_guide_points_normalized", {}) or {})
        if not points:
            points = self.default_shot_guide_points_normalized(str(getattr(self, "shot_guide_mode", "Off") or "Off"))
            self._shot_guide_points_normalized = dict(points)
        w = max(1.0, float(width or 1.0))
        h = max(1.0, float(height or 1.0))
        return {name: QPointF(float(value[0]) * w, float(value[1]) * h) for name, value in points.items()}

    def set_shot_guide_mode(self, mode: str) -> None:
        self.shot_guide_mode = str(mode or "Off")
        self.shot_guides_enabled = self.shot_guide_mode != "Off"
        self._shot_guide_points_normalized = self.default_shot_guide_points_normalized(self.shot_guide_mode)
        self.last_shot_guide_solution = {}
        self.mark_scene_dirty()
        if getattr(self, "shot_guides_btn", None) is not None:
            self.shot_guides_btn.setText("Shot Guides" if not self.shot_guides_enabled else self.shot_guide_mode.split(" Perspective")[0])
        self.update_viewport_status()
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    def toggle_shot_guides(self) -> None:
        if self.shot_guides_enabled:
            self.set_shot_guide_mode("Off")
        else:
            self.set_shot_guide_mode("2-Point Perspective")

    def reset_shot_guides(self) -> None:
        self._shot_guide_points_normalized = self.default_shot_guide_points_normalized(self.shot_guide_mode)
        self.last_shot_guide_solution = {}
        self.mark_scene_dirty()
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    def hit_test_shot_guide_handle(self, position: QPointF, width: float, height: float) -> str:
        points = self.shot_guide_points_for_view(width, height)
        active = self.active_shot_guide_names()
        best_name = ""
        best_dist = 13.0
        for name in active:
            point = points.get(name)
            if point is None:
                continue
            dist = math.hypot(float(position.x()) - point.x(), float(position.y()) - point.y())
            if dist <= best_dist:
                best_name = name
                best_dist = dist
        return best_name

    def move_shot_guide_handle(self, name: str, position: QPointF, width: float, height: float) -> None:
        if name not in self.active_shot_guide_names():
            return
        w = max(1.0, float(width or 1.0))
        h = max(1.0, float(height or 1.0))
        points = dict(getattr(self, "_shot_guide_points_normalized", {}) or {})
        points[name] = (float(position.x()) / w, float(position.y()) / h)
        self._shot_guide_points_normalized = points
        self.mark_scene_dirty()
        self.solve_shot_guides(apply_camera=False)

    def solve_shot_guides(self, *, apply_camera: bool = False) -> dict[str, Any]:
        if not getattr(self, "shot_guides_enabled", False):
            return {}
        width = float(getattr(getattr(self, "canvas", None), "width", lambda: 1280)())
        height = float(getattr(getattr(self, "canvas", None), "height", lambda: 720)())
        qpoints = self.shot_guide_points_for_view(width, height)
        points = {name: (point.x(), point.y()) for name, point in qpoints.items()}
        result = solve_perspective_guides(self.shot_guide_mode, points, width, height).to_dict()
        self.last_shot_guide_solution = result
        if apply_camera:
            self.apply_shot_guides_to_camera(result)
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()
        return result

    def apply_shot_guides_to_camera(self, result: dict[str, Any] | None = None) -> None:
        result = result or self.solve_shot_guides(apply_camera=False)
        if not result:
            return
        camera_settings = result.get("camera_settings") or {}
        fov = float(camera_settings.get("fov_degrees", self.viewport_camera.fov_degrees) or self.viewport_camera.fov_degrees)
        self.push_viewer_undo_state("Apply shot guides to camera")
        self.viewport_camera.fov_degrees = max(5.0, min(175.0, fov))
        rotation = camera_settings.get("rotation_degrees") or {}
        projection_model = str(result.get("projection_model") or "rectilinear")
        if projection_model == "rectilinear":
            if abs(float(rotation.get("yaw", 0.0) or 0.0)) > 0.001:
                self.camera_rot_y = float(rotation.get("yaw", 0.0) or 0.0)
            if abs(float(rotation.get("pitch", 0.0) or 0.0)) > 0.001:
                self.camera_rot_x = float(rotation.get("pitch", 0.0) or 0.0)
            roll = math.radians(float(rotation.get("roll", 0.0) or 0.0))
            if abs(roll) > 1.0e-4:
                forward = self.viewport_camera.view_axes()[0]
                self.viewport_camera.up = _vec_normalize(
                    _rotate_vec_around_axis(self.viewport_camera.up, forward, roll),
                    self.viewport_camera.up,
                )
        self.last_shot_guide_solution = result
        self.update_viewport_status()
        if getattr(self, "viewport_status_label", None) is not None:
            focal = float(camera_settings.get("focal_length_mm", 0.0) or 0.0)
            self.viewport_status_label.setText(
                f"Shot guides applied: {projection_model}, FOV {self.viewport_camera.fov_degrees:.1f}, {focal:.1f}mm equivalent."
            )
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()
        self.schedule_dcc_camera_drive("shot guides applied")
        self.schedule_resolved_shaded_refresh("shot guides applied")

    def _format_timecode(self, frame: int, fps: float | int | None = None, *, start_frame: int | None = None) -> str:
        rate = max(1, int(round(float(fps or self.current_shot_fps()))))
        origin = int(start_frame if start_frame is not None else getattr(self, "_dcc_timeline_frame_start", 1) or 1)
        local_frame = max(0, int(frame) - origin)
        seconds, ff = divmod(local_frame, rate)
        minutes, ss = divmod(seconds, 60)
        hh, mm = divmod(minutes, 60)
        return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"

    def current_shot_fps(self) -> float:
        timeline = getattr(self, "anim_timeline", None)
        sequence = getattr(timeline, "sequence", None)
        if sequence is not None:
            try:
                return max(1.0, float(sequence.fps))
            except (TypeError, ValueError):
                LOGGER.debug("Timeline FPS was invalid; using 24 FPS.", exc_info=True)
        return 24.0

    def _camera_profile_from_viewer(self) -> dict[str, Any]:
        camera = getattr(self, "viewport_camera", MayaViewportCamera())
        return {
            "eye": [float(value) for value in getattr(camera, "eye", (0.0, 0.0, -4.0))],
            "target": [float(value) for value in getattr(camera, "target", (0.0, 0.0, 0.0))],
            "up": [float(value) for value in getattr(camera, "up", (0.0, 1.0, 0.0))],
            "fov_degrees": float(getattr(camera, "fov_degrees", 45.0) or 45.0),
            "near_clip": float(getattr(camera, "near_clip", 0.1) or 0.1),
            "far_clip": float(getattr(camera, "far_clip", 100000.0) or 100000.0),
            "coord_space": str(getattr(self, "viewer_coord_space", "maya") or "maya"),
            "projection": copy.deepcopy(getattr(self, "last_shot_guide_solution", {}) or {}),
        }

    def _selected_context_for_shot(self) -> dict[str, Any]:
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, (dict, SceneProxyInstance)):
            return {}
        return {
            "provider": str(proxy.get("provider_id") or ""),
            "native_id": str(proxy.get("native_id") or ""),
            "name": str(proxy.get("name") or proxy.get("native_id") or ""),
            "type": str(proxy.get("type") or proxy.get("object_type") or ""),
            "source_key": str(proxy.get("source_key") or ""),
        }

    def _capture_shot_take_profile(self, name: str | None = None) -> ShotTakeProfile:
        frame_start = int(getattr(self, "_dcc_timeline_frame_start", 1) or 1)
        frame_end = int(getattr(self, "_dcc_timeline_frame_end", frame_start) or frame_start)
        current_frame = int(getattr(self, "_current_dcc_frame", frame_start) or frame_start)
        fps = self.current_shot_fps()
        if not name:
            name = f"Shot_{len(getattr(self, 'shot_camera_profiles', []) or []) + 1:03d}"
        guide_solution = dict(getattr(self, "last_shot_guide_solution", {}) or {})
        if getattr(self, "shot_guides_enabled", False) and not guide_solution:
            guide_solution = self.solve_shot_guides(apply_camera=False)
        retarget_status = {
            "status": "not_configured",
            "route": "",
            "target_skeleton": "",
            "target_mesh": "",
            "validation": "pending",
        }
        return ShotTakeProfile(
            name=str(name),
            frame_start=frame_start,
            frame_end=frame_end,
            current_frame=current_frame,
            fps=fps,
            timecode_start=self._format_timecode(frame_start, fps, start_frame=frame_start),
            camera=self._camera_profile_from_viewer(),
            shot_guides={
                "enabled": bool(getattr(self, "shot_guides_enabled", False)),
                "mode": str(getattr(self, "shot_guide_mode", "Off") or "Off"),
                "points_normalized": copy.deepcopy(getattr(self, "_shot_guide_points_normalized", {}) or {}),
                "solution": guide_solution,
            },
            selected_context=self._selected_context_for_shot(),
            retarget=retarget_status,
        )

    def capture_current_shot_take_profile(self) -> None:
        default_name = f"Shot_{len(getattr(self, 'shot_camera_profiles', []) or []) + 1:03d}"
        name, ok = QInputDialog.getText(self, "Capture Shot / Take", "Shot name:", text=default_name)
        if not ok:
            return
        profile = self._capture_shot_take_profile(str(name or default_name).strip() or default_name)
        self.shot_camera_profiles.append(profile.to_dict())
        self.active_shot_take_index = len(self.shot_camera_profiles) - 1
        self.refresh_shot_take_combo()
        self._resolved_shaded_status = f"Captured {profile.name}: frames {profile.frame_start}-{profile.frame_end} @ {profile.fps:g}fps"
        self.update_viewport_status()

    def refresh_shot_take_combo(self) -> None:
        combo = getattr(self, "shot_take_combo", None)
        if combo is None:
            return
        current = int(getattr(self, "active_shot_take_index", -1))
        combo.blockSignals(True)
        combo.clear()
        profiles = list(getattr(self, "shot_camera_profiles", []) or [])
        if not profiles:
            combo.addItem("No shots", -1)
        else:
            for index, profile in enumerate(profiles):
                name = str(profile.get("name") or f"Shot {index + 1}")
                start = int(profile.get("frame_start", 1) or 1)
                end = int(profile.get("frame_end", start) or start)
                fps = float(profile.get("fps", 24.0) or 24.0)
                combo.addItem(f"{name}  {start}-{end}  {fps:g}fps", index)
        combo.setCurrentIndex(max(0, min(current, combo.count() - 1)))
        combo.blockSignals(False)

    def on_shot_take_combo_changed(self, _index: int) -> None:
        combo = getattr(self, "shot_take_combo", None)
        if combo is None:
            return
        self.active_shot_take_index = int(combo.currentData() if combo.currentData() is not None else -1)

    def active_shot_take_profile(self) -> dict[str, Any] | None:
        profiles = list(getattr(self, "shot_camera_profiles", []) or [])
        index = int(getattr(self, "active_shot_take_index", -1))
        if 0 <= index < len(profiles):
            return profiles[index]
        return None

    def apply_active_shot_take_profile(self) -> None:
        profile = self.active_shot_take_profile()
        if not profile:
            self._resolved_shaded_status = "No shot/take profile is selected."
            self.update_viewport_status()
            return
        self.push_viewer_undo_state("Apply shot/take profile")
        camera = dict(profile.get("camera") or {})
        try:
            left_handed = self.viewport_camera.left_handed
            self.viewport_camera = MayaViewportCamera(
                eye=tuple(float(value) for value in camera.get("eye", self.viewport_camera.eye)),
                target=tuple(float(value) for value in camera.get("target", self.viewport_camera.target)),
                up=tuple(float(value) for value in camera.get("up", self.viewport_camera.up)),
                fov_degrees=float(camera.get("fov_degrees", self.viewport_camera.fov_degrees)),
                near_clip=float(camera.get("near_clip", self.viewport_camera.near_clip)),
                far_clip=float(camera.get("far_clip", self.viewport_camera.far_clip)),
            )
            self.viewport_camera.left_handed = left_handed
        except Exception:
            LOGGER.warning("Could not apply the saved shot camera profile.", exc_info=True)
        self._dcc_timeline_frame_start = int(profile.get("frame_start", self._dcc_timeline_frame_start) or self._dcc_timeline_frame_start)
        self._dcc_timeline_frame_end = int(profile.get("frame_end", self._dcc_timeline_frame_end) or self._dcc_timeline_frame_end)
        self._current_dcc_frame = int(profile.get("current_frame", self._current_dcc_frame) or self._current_dcc_frame)
        guides = dict(profile.get("shot_guides") or {})
        self.shot_guides_enabled = bool(guides.get("enabled", False))
        self.shot_guide_mode = str(guides.get("mode") or "Off")
        self._shot_guide_points_normalized = dict(guides.get("points_normalized") or {})
        self.last_shot_guide_solution = dict(guides.get("solution") or {})
        self._resolved_shaded_status = f"Applied shot/take: {profile.get('name')}"
        self.update_viewport_status()
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()
        self.schedule_dcc_camera_drive("shot/take applied")
        self.schedule_resolved_shaded_refresh("shot/take applied")

    def show_active_shot_retarget_status(self) -> None:
        profile = self.active_shot_take_profile()
        if not profile:
            QMessageBox.information(self, "Retarget Status", "No shot/take profile is selected.")
            return
        retarget = dict(profile.get("retarget") or {})
        selected = dict(profile.get("selected_context") or {})
        lines = [
            f"Shot: {profile.get('name')}",
            f"Frames: {profile.get('frame_start')} - {profile.get('frame_end')} @ {profile.get('fps')} fps",
            f"Timecode Start: {profile.get('timecode_start')}",
            "",
            f"Selected Source: {selected.get('provider', 'none')}:{selected.get('name') or selected.get('native_id') or 'none'}",
            f"Retarget Status: {retarget.get('status', 'not_configured')}",
            f"Route: {retarget.get('route', '') or 'unresolved'}",
            f"Target Skeleton: {retarget.get('target_skeleton', '') or 'unresolved'}",
            f"Validation: {retarget.get('validation', 'pending')}",
        ]
        QMessageBox.information(self, "Shot Retarget Status", "\n".join(lines))

    def send_active_shot_to_unreal_sequence(self) -> None:
        profile = self.active_shot_take_profile()
        if not profile:
            profile = self._capture_shot_take_profile("Shot_001").to_dict()
        default_path = str((profile.get("unreal") or {}).get("sequence_path") or f"/Game/AIStudio/Shots/{profile.get('name') or 'Shot_001'}")
        sequence_path, ok = QInputDialog.getText(self, "Send Shot To Unreal", "Level Sequence asset path:", text=default_path)
        if not ok or not str(sequence_path or "").strip():
            return
        result = self._send_shot_profile_to_unreal_sequence(profile, str(sequence_path).strip())
        if result.get("ok"):
            profile.setdefault("unreal", {})["sequence_path"] = result.get("sequence_path") or sequence_path
            self._resolved_shaded_status = f"Sent shot to Unreal: {result.get('sequence_path') or sequence_path}"
            QMessageBox.information(self, "Unreal Shot Export", self._resolved_shaded_status)
        else:
            self._resolved_shaded_status = f"Unreal shot export failed: {result.get('error') or result.get('message')}"
            QMessageBox.warning(self, "Unreal Shot Export Failed", self._resolved_shaded_status)
        self.update_viewport_status()

    def _send_shot_profile_to_unreal_sequence(self, profile: dict[str, Any], sequence_path: str) -> dict[str, Any]:
        try:
            bridge = self._scene_snapshot_bridge("unreal")
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        payload = json.dumps({"profile": profile, "sequence_path": sequence_path})
        code = self._unreal_create_or_update_sequence_code(payload)
        response = bridge.execute_python(code, timeout=30.0, reset_globals=True)
        if not response.get("ok"):
            return {"ok": False, "error": response.get("error") or response.get("stdout") or str(response)}
        raw = response.get("data") or response.get("stdout") or response.get("output") or response.get("result") or "{}"
        try:
            if isinstance(raw, str):
                return dict(json.loads(raw.strip().splitlines()[-1]))
            return dict(raw or {})
        except Exception:
            return {"ok": True, "message": str(raw), "sequence_path": sequence_path}

    def _unreal_create_or_update_sequence_code(self, payload_json: str) -> str:
        return f"""
    import json
    import math
    import unreal

    payload = json.loads({payload_json!r})
    profile = payload.get("profile") or {{}}
    sequence_path = str(payload.get("sequence_path") or "/Game/AIStudio/Shots/Shot_001")
    folder, name = sequence_path.rsplit("/", 1) if "/" in sequence_path else ("/Game/AIStudio/Shots", sequence_path)
    if not folder.startswith("/Game"):
    folder = "/Game/AIStudio/Shots"
    unreal.EditorAssetLibrary.make_directory(folder)
    sequence = unreal.EditorAssetLibrary.load_asset(folder + "/" + name)
    created = False
    if sequence is None:
    factory = unreal.LevelSequenceFactoryNew()
    sequence = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, unreal.LevelSequence, factory)
    created = True
    if sequence is None:
    raise RuntimeError("Could not create or load Level Sequence: " + folder + "/" + name)

    fps = max(1, int(round(float(profile.get("fps") or 24))))
    start = int(profile.get("frame_start") or 1)
    end = max(start, int(profile.get("frame_end") or start))
    if hasattr(sequence, "set_display_rate"):
    sequence.set_display_rate(unreal.FrameRate(fps, 1))
    if hasattr(sequence, "set_playback_start"):
    sequence.set_playback_start(start)
    if hasattr(sequence, "set_playback_end"):
    sequence.set_playback_end(end)

    camera_data = profile.get("camera") or {{}}
    eye = camera_data.get("eye") or [0.0, 0.0, -400.0]
    target = camera_data.get("target") or [0.0, 0.0, 0.0]
    dx, dy, dz = float(target[0]) - float(eye[0]), float(target[1]) - float(eye[1]), float(target[2]) - float(eye[2])
    yaw = math.degrees(math.atan2(dy, dx))
    dist_xy = max(1.0e-6, math.sqrt(dx * dx + dy * dy))
    pitch = math.degrees(math.atan2(dz, dist_xy))
    location = unreal.Vector(float(eye[0]), float(eye[1]), float(eye[2]))
    rotation = unreal.Rotator(float(pitch), float(yaw), 0.0)
    actor_label = "TC_" + str(profile.get("name") or name) + "_Camera"
    world = unreal.EditorLevelLibrary.get_editor_world()
    camera_actor = unreal.EditorLevelLibrary.spawn_actor_from_class(unreal.CineCameraActor, location, rotation)
    camera_actor.set_actor_label(actor_label)
    camera_component = camera_actor.get_cine_camera_component()
    if camera_component:
    camera_component.set_editor_property("field_of_view", float(camera_data.get("fov_degrees") or 45.0))
    try:
    binding = sequence.add_possessable(camera_actor)
    camera_cut_track = sequence.add_master_track(unreal.MovieSceneCameraCutTrack)
    section = camera_cut_track.add_section()
    section.set_range(start, end)
    section.set_camera_binding_id(binding.get_id())
    except Exception:
    binding = None
    unreal.EditorAssetLibrary.save_asset(folder + "/" + name, only_if_is_dirty=False)
    print(json.dumps({{"ok": True, "created": created, "sequence_path": folder + "/" + name, "camera_actor": actor_label, "frame_start": start, "frame_end": end, "fps": fps}}))
    """
