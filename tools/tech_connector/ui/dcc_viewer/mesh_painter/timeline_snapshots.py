"""Load and reuse scene snapshots when moving along the timeline."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import Any
from PySide6.QtCore import QThread, Slot
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from tech_connector.ui.dcc_viewer.mesh_painter.workers import (
    DccTimelineCacheWorker,
    SceneProxyInstance,
    TimelineFrameArchive,
)
from tech_connector.ui.dcc_viewer.mesh_painter.geometry import dcc_provider_base_key

LOGGER = logging.getLogger("tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_03")


class TimelineSnapshots:
    """Load and reuse scene snapshots when moving along the timeline."""

    def _dcc_timeline_cache_fingerprint(self, provider: str) -> str:
        snapshot = (getattr(self, "_dcc_scene_snapshots", {}) or {}).get(provider, {})
        if not isinstance(snapshot, dict):
            return ""
        scene_path = str(snapshot.get("scene") or snapshot.get("file") or snapshot.get("project") or "")
        scene_mtime = ""
        if scene_path and os.path.exists(scene_path):
            try:
                scene_mtime = f"{os.path.getmtime(scene_path):.6f}"
            except Exception:
                scene_mtime = ""
        object_keys = []
        for obj in snapshot.get("objects") or []:
            if not isinstance(obj, dict):
                continue
            object_keys.append(
                (
                    str(obj.get("native_id") or obj.get("name") or ""),
                    str(obj.get("type") or obj.get("kind") or ""),
                    str(obj.get("mesh_topology_state") or obj.get("topology_state") or ""),
                )
            )
        payload = {
            "provider": provider,
            "scene": scene_path,
            "mtime": scene_mtime,
            "scene_revision": snapshot.get("scene_revision"),
            "objects": sorted(object_keys),
        }
        try:
            return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()
        except Exception:
            return str(payload)

    def _clear_dcc_timeline_snapshot_cache(self) -> None:
        archives = dict(getattr(self, "_dcc_timeline_archives", {}) or {})
        if archives:
            archive_paths = set(archives)
            for snapshot in list(self._dcc_timeline_snapshot_cache.values()):
                self._strip_timeline_archive_buffers(snapshot, archive_paths)
            for snapshot in list((getattr(self, "_dcc_scene_snapshots", {}) or {}).values()):
                self._strip_timeline_archive_buffers(snapshot, archive_paths)
        self._dcc_timeline_snapshot_cache.clear()
        self._dcc_timeline_snapshot_cache_order.clear()
        self._dcc_timeline_archives.clear()
        for archive in archives.values():
            archive.close(delete=True)

    def _strip_timeline_archive_buffers(self, snapshot: dict[str, Any], archive_paths: set[str]) -> None:
        if not isinstance(snapshot, dict):
            return
        archive = snapshot.get("timeline_archive")
        archive_path = str(getattr(archive, "path", "") or "")
        if archive_path in archive_paths:
            snapshot.pop("timeline_archive", None)
            snapshot.pop("timeline_archive_slot", None)
            snapshot.pop("timeline_archive_frame", None)
        for obj in snapshot.get("objects") or []:
            geometry = obj.get("geometry") if isinstance(obj, dict) else None
            if not isinstance(geometry, dict):
                continue
            if str(geometry.get("timeline_archive_path") or "") not in archive_paths:
                continue
            geometry.pop("vertices_f32", None)
            geometry.pop("vertex_float_offset", None)
            geometry.pop("vertex_encoding", None)
            geometry.pop("timeline_archive_path", None)

    def _cached_timeline_snapshots(self, providers: list[str], frame: int) -> dict[str, dict[str, Any]] | None:
        cached: dict[str, dict[str, Any]] = {}
        for provider in providers:
            key = (provider, int(frame), self._dcc_timeline_cache_fingerprint(provider))
            snapshot = self._dcc_timeline_snapshot_cache.get(key)
            if not isinstance(snapshot, dict):
                return None
            cached[provider] = snapshot
        return cached

    def _store_timeline_snapshots(self, frame: int, snapshots: dict[str, dict[str, Any]]) -> None:
        for provider, snapshot in (snapshots or {}).items():
            if not isinstance(snapshot, dict):
                continue
            archive = snapshot.get("timeline_archive")
            if isinstance(archive, TimelineFrameArchive):
                self._dcc_timeline_archives[archive.path] = archive
            key = (provider, int(frame), self._dcc_timeline_cache_fingerprint(provider))
            self._dcc_timeline_snapshot_cache[key] = snapshot
            if key in self._dcc_timeline_snapshot_cache_order:
                self._dcc_timeline_snapshot_cache_order.remove(key)
            self._dcc_timeline_snapshot_cache_order.append(key)
        while len(self._dcc_timeline_snapshot_cache_order) > int(getattr(self, "_dcc_timeline_snapshot_cache_limit", 480) or 480):
            old_key = self._dcc_timeline_snapshot_cache_order.pop(0)
            self._dcc_timeline_snapshot_cache.pop(old_key, None)

    def _timeline_frame_range(self) -> tuple[int, int]:
        start = int(getattr(self, "_dcc_timeline_frame_start", 1) or 1)
        end = int(getattr(self, "_dcc_timeline_frame_end", start) or start)
        if end >= start:
            return start, end
        for snapshot in (getattr(self, "_dcc_scene_snapshots", {}) or {}).values():
            if not isinstance(snapshot, dict):
                continue
            start = snapshot.get("frame_start") or snapshot.get("start_frame")
            end = snapshot.get("frame_end") or snapshot.get("end_frame")
            try:
                if start is not None and end is not None:
                    return int(float(start)), int(float(end))
            except (TypeError, ValueError):
                LOGGER.debug("A linked DCC timeline range was invalid and was ignored.", exc_info=True)
        return 1, 120

    def _sync_timeline_range_from_snapshots(self) -> None:
        start = None
        end = None
        fps = None
        for snapshot in (getattr(self, "_dcc_scene_snapshots", {}) or {}).values():
            if not isinstance(snapshot, dict):
                continue
            try:
                raw_start = snapshot.get("frame_start") or snapshot.get("start_frame")
                raw_end = snapshot.get("frame_end") or snapshot.get("end_frame")
                if raw_start is None or raw_end is None:
                    continue
                s = int(round(float(raw_start)))
                e = int(round(float(raw_end)))
                start = s if start is None else min(start, s)
                end = e if end is None else max(end, e)
                if snapshot.get("fps") is not None:
                    fps = int(round(float(snapshot.get("fps") or 24)))
            except Exception:
                continue
        if start is None or end is None or end < start:
            return
        self._dcc_timeline_frame_start = int(start)
        self._dcc_timeline_frame_end = int(end)
        timeline = getattr(self, "anim_timeline", None)
        sequence = getattr(timeline, "sequence", None)
        if sequence is not None:
            timeline.scrub_slider.frame_start = int(start)
            frame_count = max(1, int(end) - int(start) + 1)
            current_count = len(getattr(sequence, "frames", []) or [])
            if current_count != frame_count:
                try:
                    from tech_connector.ui.game_engine.animation_timeline import LayerStack

                    sequence.frames = [LayerStack(sequence.width, sequence.height) for _ in range(frame_count)]
                    sequence.current_frame_index = max(0, min(frame_count - 1, int(getattr(sequence, "current_frame_index", 0) or 0)))
                    if timeline is not None:
                        timeline.update_timeline_ui()
                except Exception as exc:
                    self.record_nonfatal_diagnostic("Could not resize the animation timeline", exc, surface=True)
            else:
                timeline.update_timeline_ui()
            if fps:
                sequence.fps = max(1, int(fps))
                if getattr(timeline, "fps_spin", None) is not None and timeline.fps_spin.value() != sequence.fps:
                    timeline.fps_spin.setValue(sequence.fps)

    def _cacheable_provider_target_ids(self, provider: str) -> list[str]:
        target_native_ids = []
        seen = set()
        for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []:
            if not isinstance(proxy, (dict, SceneProxyInstance)):
                continue
            if str(proxy.get("provider_id") or "").lower() != str(provider).lower():
                continue
            if not bool(proxy.get("visible", True)):
                continue
            native_id = str(proxy.get("native_id") or "")
            if native_id and native_id not in seen:
                seen.add(native_id)
                target_native_ids.append(native_id)
        return target_native_ids[:500]

    def set_timeline_cache_enabled(self, enabled: bool) -> None:
        if bool(enabled):
            self.start_timeline_cache()
        else:
            self.stop_timeline_cache()

    def _maybe_auto_start_timeline_cache(self, snapshots: dict[str, dict[str, Any]]) -> None:
        if not bool(getattr(self, "auto_start_timeline_cache", False)):
            return
        if getattr(self, "_dcc_timeline_cache_thread", None) is not None:
            return
        for provider, snapshot in (snapshots or {}).items():
            if dcc_provider_base_key(provider) != "maya" or not isinstance(snapshot, dict):
                continue
            start = snapshot.get("frame_start") or snapshot.get("start_frame")
            end = snapshot.get("frame_end") or snapshot.get("end_frame")
            try:
                if start is None or end is None or int(round(float(end))) <= int(round(float(start))):
                    continue
            except Exception:
                continue
            QTimer.singleShot(250, lambda provider_key=str(provider): self.start_timeline_cache(provider=provider_key))
            break

    def start_timeline_cache(self, *, provider: str | None = None, frame_start: int | None = None, frame_end: int | None = None) -> bool:
        if getattr(self, "_dcc_timeline_cache_thread", None) is not None:
            return False
        providers = list(getattr(self, "_loaded_scene_providers", []) or [])
        provider_key = str(provider or (providers[0] if providers else "")).lower()
        if not provider_key:
            self._resolved_shaded_status = "Timeline cache needs an imported DCC scene."
            self.update_viewport_status()
            if getattr(self, "cache_timeline_btn", None) is not None:
                self.cache_timeline_btn.setChecked(False)
            return False
        provider_key = self.resolve_dcc_session_key(provider_key, purpose="cache timeline", interactive=False)
        if dcc_provider_base_key(provider_key) != "maya":
            self._resolved_shaded_status = "Timeline cache currently supports Maya scene sources first."
            self.update_viewport_status()
            if getattr(self, "cache_timeline_btn", None) is not None:
                self.cache_timeline_btn.setChecked(False)
            return False
        if provider_key in (getattr(self, "_dcc_deformation_binding_threads", {}) or {}):
            self._pending_timeline_cache_request = {
                "provider": provider_key,
                "frame_start": frame_start,
                "frame_end": frame_end,
            }
            self._dcc_timeline_cache_status = (
                f"Timeline cache for {provider_key} is waiting for skeletal setup to finish"
            )
            self._resolved_shaded_status = self._dcc_timeline_cache_status
            self.update_viewport_status()
            if getattr(self, "cache_timeline_btn", None) is not None and not self.cache_timeline_btn.isChecked():
                self.cache_timeline_btn.blockSignals(True)
                self.cache_timeline_btn.setChecked(True)
                self.cache_timeline_btn.blockSignals(False)
            return True
        start, end = self._timeline_frame_range()
        if frame_start is not None:
            start = int(frame_start)
        if frame_end is not None:
            end = int(frame_end)
        target_ids = self._cacheable_provider_target_ids(provider_key)
        if not target_ids:
            self._resolved_shaded_status = "Timeline cache found no loaded Maya objects to cache."
            self.update_viewport_status()
            if getattr(self, "cache_timeline_btn", None) is not None:
                self.cache_timeline_btn.setChecked(False)
            return False
        self._dcc_timeline_cache_status = f"Geometry cache starting: {provider_key} frames {start}-{end}"
        self._resolved_shaded_status = self._dcc_timeline_cache_status
        self.update_viewport_status()
        thread = QThread(self)
        worker = DccTimelineCacheWorker(
            provider=provider_key,
            frame_start=start,
            frame_end=end,
            target_native_ids=target_ids,
            priority_frame=int(getattr(self, "_current_dcc_frame", start) or start),
            cached_frames=[
                int(frame)
                for cached_provider, frame, fingerprint in self._dcc_timeline_snapshot_cache.keys()
                if cached_provider == provider_key and fingerprint == self._dcc_timeline_cache_fingerprint(provider_key)
            ],
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.frame_cached.connect(self.on_timeline_cache_frame_cached)
        worker.progress.connect(self.on_timeline_cache_progress)
        worker.finished.connect(self._capture_timeline_cache_finished)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._finish_timeline_cache_thread)
        thread.finished.connect(thread.deleteLater)
        self._dcc_timeline_cache_thread = thread
        self._dcc_timeline_cache_worker = worker
        self._dcc_timeline_cache_provider = provider_key
        self._dcc_timeline_cache_finished_result = None
        thread.start()
        if getattr(self, "cache_timeline_btn", None) is not None and not self.cache_timeline_btn.isChecked():
            self.cache_timeline_btn.setChecked(True)
        return True

    def stop_timeline_cache(self) -> None:
        self._pending_timeline_cache_request = None
        worker = getattr(self, "_dcc_timeline_cache_worker", None)
        if worker is not None:
            worker.cancel()
        self._dcc_timeline_cache_status = "Timeline cache canceling..."
        self._resolved_shaded_status = self._dcc_timeline_cache_status
        self.update_viewport_status()

    def _detach_timeline_cache_for_close(self) -> None:
        thread = getattr(self, "_dcc_timeline_cache_thread", None)
        worker = getattr(self, "_dcc_timeline_cache_worker", None)
        if thread is None:
            self._clear_dcc_timeline_snapshot_cache()
            return
        if worker is not None:
            worker.cancel()
            for signal_name, slot in (
                ("frame_cached", self.on_timeline_cache_frame_cached),
                ("progress", self.on_timeline_cache_progress),
                ("finished", self._capture_timeline_cache_finished),
            ):
                try:
                    getattr(worker, signal_name).disconnect(slot)
                except Exception:
                    pass
        try:
            thread.finished.disconnect(self._finish_timeline_cache_thread)
        except Exception:
            pass
        try:
            thread.requestInterruption()
        except Exception:
            pass
        active_archive = getattr(worker, "_archive", None) if worker is not None else None
        archives = dict(getattr(self, "_dcc_timeline_archives", {}) or {})
        archive_paths = set(archives)
        for snapshot in list(self._dcc_timeline_snapshot_cache.values()):
            self._strip_timeline_archive_buffers(snapshot, archive_paths)
        for snapshot in list((getattr(self, "_dcc_scene_snapshots", {}) or {}).values()):
            self._strip_timeline_archive_buffers(snapshot, archive_paths)
        self._dcc_timeline_archives.clear()
        for archive in archives.values():
            if archive is not active_archive:
                archive.close(delete=True)
        self._dcc_timeline_snapshot_cache.clear()
        self._dcc_timeline_snapshot_cache_order.clear()
        self._dcc_timeline_cache_thread = None
        self._dcc_timeline_cache_worker = None
        self._dcc_timeline_cache_provider = ""
        self._dcc_timeline_cache_finished_result = None
        self._pending_timeline_cache_request = None
        self._pending_deformation_binding_providers.clear()
        thread.setParent(QApplication.instance())

    @Slot(str, int, dict)
    def on_timeline_cache_frame_cached(self, provider: str, frame: int, snapshot: dict[str, Any]) -> None:
        if not isinstance(snapshot, dict):
            return
        snapshot = self._snapshot_for_viewer_scale_policy(provider, snapshot)
        self._store_timeline_snapshots(int(frame), {provider: snapshot})

    @Slot(str, int, int, int, float)
    def on_timeline_cache_progress(self, provider: str, frame: int, cached: int, total: int, fps: float) -> None:
        self._dcc_timeline_cache_status = f"Caching {provider}: {cached}/{total} frames | frame {frame} | {fps:.1f} fps"
        self._resolved_shaded_status = self._dcc_timeline_cache_status
        self.update_viewport_status()

    @Slot(str, bool, str)
    def _capture_timeline_cache_finished(self, provider: str, ok: bool, message: str) -> None:
        self._dcc_timeline_cache_finished_result = (str(provider), bool(ok), str(message))

    @Slot()
    def _finish_timeline_cache_thread(self) -> None:
        sender = self.sender()
        current_thread = getattr(self, "_dcc_timeline_cache_thread", None)
        if current_thread is None or (sender is not None and sender is not current_thread):
            return
        result = getattr(self, "_dcc_timeline_cache_finished_result", None)
        self._dcc_timeline_cache_thread = None
        self._dcc_timeline_cache_worker = None
        self._dcc_timeline_cache_provider = ""
        self._dcc_timeline_cache_finished_result = None
        pending_bindings = list(getattr(self, "_pending_deformation_binding_providers", set()) or set())
        self._pending_deformation_binding_providers.clear()
        if result is None:
            message = "Timeline cache stopped."
        else:
            _provider, _ok, message = result
        self._dcc_timeline_cache_status = message
        self._resolved_shaded_status = message
        if getattr(self, "cache_timeline_btn", None) is not None:
            self.cache_timeline_btn.blockSignals(True)
            self.cache_timeline_btn.setChecked(False)
            self.cache_timeline_btn.blockSignals(False)
        self.update_viewport_status()
        for provider in pending_bindings:
            QTimer.singleShot(0, lambda key=provider: self._start_maya_deformation_binding(key))

    def _apply_cached_timeline_snapshots(self, snapshots: dict[str, dict[str, Any]], frame: int) -> bool:
        if not snapshots:
            return False
        gpu_changed = bool(self.gpu_surface_active() and self.gpu_viewport.update_fast_snapshots(snapshots))
        if self._apply_fast_transform_snapshot_updates(snapshots, apply_mesh_geometry=not gpu_changed) or gpu_changed:
            self._dcc_scene_snapshots.update({
                provider: self._merged_fast_transform_snapshot(provider, snapshot)
                for provider, snapshot in snapshots.items()
            })
            self._last_scene_refresh_changed = True
            self._resolved_shaded_status = f"Timeline cache: frame {int(frame)}"
            self._refresh_coordinate_scale_status()
            self._refresh_camera_authority_choices()
            self.update_viewport_status()
            if hasattr(self, "canvas") and self.canvas:
                self.canvas.update()
            return True
        previous_proxy_state = self._capture_proxy_refresh_state()
        had_existing_snapshots = bool(getattr(self, "_dcc_scene_snapshots", {}))
        self._dcc_scene_snapshots.update({
            provider: self._merged_fast_transform_snapshot(provider, snapshot)
            for provider, snapshot in snapshots.items()
        })
        self._loaded_scene_providers = list(self._dcc_scene_snapshots.keys())
        preserved_center = getattr(self.mesh, "scene_center", None) if had_existing_snapshots else None
        preserved_scale = getattr(self.mesh, "scene_scale", None) if had_existing_snapshots else None
        self.mesh = self._compose_loaded_scene_model(
            scene_center=preserved_center,
            scene_scale=preserved_scale,
        )
        self.sync_gpu_viewport(full=True)
        self._apply_proxy_refresh_state(previous_proxy_state)
        self._last_scene_refresh_changed = True
        self._resolved_shaded_status = f"Timeline cache: frame {int(frame)}"
        self._refresh_coordinate_scale_status()
        self._sync_timeline_range_from_snapshots()
        self._refresh_camera_authority_choices()
        self.refresh_scene_outliner()
        self.update_viewport_status()
        if hasattr(self, "canvas") and self.canvas:
            self.canvas.update()
        return True
