"""Choose the active camera and synchronize its view with connected applications."""

from __future__ import annotations

import json
import time
from typing import Any
from PySide6.QtCore import QThread, Slot
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox
from tech_connector.ui.dcc_viewer.camera_adapter_code_service import camera_drive_needs_update
from tech_connector.game_engine.scene.coordinate_space_service import (
    convert_camera_payload_between_providers,
    provider_bbox_to_shared,
)
from tech_connector.ui.dcc_viewer.mesh_painter.workers import DccCameraPossessionWorker
from tech_connector.ui.dcc_viewer.mesh_painter.geometry import (
    MayaViewportCamera,
    _vec_add,
    _vec_normalize,
    _vec_sub,
    dcc_provider_base_key,
    provider_view_to_world,
    provider_world_to_view,
)


class LinkedCameras:
    """Choose the active camera and synchronize its view with connected applications."""

    def _refresh_camera_authority_choices(self) -> None:
        combo = getattr(self, "camera_authority_combo", None)
        if combo is None:
            return
        desired_items: list[tuple[str, dict[str, Any]]] = [("TC Camera", {"mode": "tech_connector"})]
        for provider, snapshot in getattr(self, "_dcc_scene_snapshots", {}).items():
            active_camera = str(snapshot.get("active_camera") or "")
            for camera in snapshot.get("cameras") or []:
                if not isinstance(camera, dict):
                    continue
                native_id = str(camera.get("native_id") or camera.get("name") or "")
                if not native_id:
                    continue
                camera_name = str(camera.get("name") or native_id)
                if camera_name.startswith("TechConnector_Camera"):
                    continue
                camera_role = str(camera.get("camera_role") or "").strip().lower()
                role_suffix = f" [{camera_role}]" if dcc_provider_base_key(provider) == "unreal" and camera_role else ""
                label = f"{provider}: {camera_name}{role_suffix}"
                if active_camera and native_id.endswith(active_camera):
                    label += " (active)"
                desired_items.append(
                    (
                        label,
                        {
                            "mode": "dcc_camera",
                            "provider": provider,
                            "native_id": native_id,
                            "camera_role": camera_role,
                        },
                    )
                )

        def item_key(label: str, data: Any) -> str:
            return json.dumps({"label": label, "data": data}, sort_keys=True, default=str)

        desired_keys = [item_key(label, data) for label, data in desired_items]
        current_keys = [item_key(combo.itemText(index), combo.itemData(index)) for index in range(combo.count())]
        if desired_keys == current_keys:
            return

        current_data = combo.currentData()
        current_key = json.dumps(current_data, sort_keys=True, default=str) if current_data else ""
        self._suppress_camera_combo_update = True
        try:
            combo.clear()
            for label, data in desired_items:
                combo.addItem(label, data)
            for index in range(combo.count()):
                data = combo.itemData(index)
                key = json.dumps(data, sort_keys=True, default=str) if data else ""
                if key == current_key:
                    combo.setCurrentIndex(index)
                    break
        finally:
            self._suppress_camera_combo_update = False

    def sync_selected_camera_authority(self) -> None:
        choice = {"mode": "tech_connector"}
        if getattr(self, "camera_authority_combo", None) is not None:
            choice = self.camera_authority_combo.currentData() or choice
        mode = str(choice.get("mode") or "tech_connector")
        if mode == "dcc_camera":
            ok, message = self._use_dcc_camera_authority(str(choice.get("provider") or ""), str(choice.get("native_id") or ""))
        else:
            ok, message = self.drive_selected_dcc_camera_from_view()
            if not ok:
                ok, message = self.possess_loaded_dcc_cameras(include_unreal=True)
        if self.isVisible():
            if ok:
                QMessageBox.information(self, "Camera Sync Complete", message)
            else:
                QMessageBox.warning(self, "Camera Sync Failed", message)

    def set_drive_dcc_camera_enabled(self, enabled: bool) -> None:
        self.drive_dcc_camera_enabled = bool(enabled)
        if enabled:
            self._camera_drive_provider_cache = (0.0, [], [])
            self._last_dcc_camera_payload_keys.clear()
            self._last_dcc_camera_sent_at.clear()
            if self.isVisible():
                self.camera_drive_lock_timer.start()
            self.schedule_dcc_camera_drive("drive enabled")
        else:
            self._suspend_async_dcc_camera_drive()
        self.update_viewport_status()

    def schedule_dcc_camera_drive(self, reason: str = "") -> None:
        if not getattr(self, "drive_dcc_camera_enabled", False):
            return
        if not self._allow_dcc_outbound("camera", reason=reason):
            return
        timer = getattr(self, "camera_drive_timer", None)
        if timer is None:
            return
        if not timer.isActive():
            timer.start()

    def _suspend_async_dcc_camera_drive(self) -> None:
        timer = getattr(self, "camera_drive_timer", None)
        if timer is not None:
            timer.stop()
        lock_timer = getattr(self, "camera_drive_lock_timer", None)
        if lock_timer is not None:
            lock_timer.stop()
        self._dcc_camera_possession_pending = False
        thread = getattr(self, "_dcc_camera_possession_thread", None)
        worker = getattr(self, "_dcc_camera_possession_worker", None)
        if worker is not None:
            try:
                worker.cancel()
            except Exception:
                pass
        if thread is None:
            self._dcc_camera_possession_thread = None
            self._dcc_camera_possession_worker = None
            self._dcc_camera_possession_payload_keys = {}
            self._dcc_camera_possession_results = {}
            return
        if not thread.isRunning():
            self._dcc_camera_possession_thread = None
            self._dcc_camera_possession_worker = None
            self._dcc_camera_possession_payload_keys = {}
            self._dcc_camera_possession_results = {}
            return
        try:
            worker.finished.disconnect(self._capture_async_dcc_camera_possession_result)
        except Exception:
            pass
        try:
            thread.finished.disconnect(self._finish_async_dcc_camera_possession)
        except Exception:
            pass
        try:
            thread.requestInterruption()
        except Exception:
            pass
        self._release_background_thread(thread)
        self._dcc_camera_possession_thread = None
        self._dcc_camera_possession_worker = None
        self._dcc_camera_possession_payload_keys = {}
        self._dcc_camera_possession_results = {}

    def _allow_dcc_outbound(self, kind: str, *, reason: str = "") -> bool:
        """Central outbound bridge policy.

        TODO: Keep DCC writes narrow. During live playback/follow, TC should only
        send timeline, selected-camera drive, or explicit selected-object edits.
        Never add broad scene/object write-back here without a user action.
        """
        outbound_kind = str(kind or "").strip().lower()
        if outbound_kind in {"timeline", "camera", "selected_object"}:
            return True
        self._resolved_shaded_status = f"Skipped outbound DCC {outbound_kind or 'write'} during {reason or 'viewer update'}"
        self.update_viewport_status()
        return False

    def drive_loaded_dcc_cameras_from_view(self) -> None:
        if not getattr(self, "drive_dcc_camera_enabled", False):
            return
        if not self.isVisible():
            return
        source = str(getattr(self, "viewport_display_source", "") or "").lower()
        reason = "stream navigation" if source == "dcc" else "camera navigation"
        self.request_dcc_camera_possession_async(include_unreal=True, reason=reason)

    def request_dcc_camera_possession_async(self, *, include_unreal: bool, reason: str = "") -> None:
        if getattr(self, "_dcc_camera_possession_thread", None) is not None:
            self._dcc_camera_possession_pending = True
            return
        providers, skipped = self._camera_drive_provider_keys(include_unreal=include_unreal)
        requests = []
        payload_keys: dict[str, str] = {}
        failures = []
        now = time.monotonic()
        keepalive_seconds = max(0.1, float(getattr(self, "camera_drive_keepalive_ms", 1500)) / 1000.0)
        for provider in providers:
            try:
                payload = self._federated_camera_in_provider_space(provider)
                payload_key = self._camera_payload_key(payload)
                last_sent_at = float(getattr(self, "_last_dcc_camera_sent_at", {}).get(provider, 0.0))
                if not camera_drive_needs_update(
                    getattr(self, "_last_dcc_camera_payload_keys", {}).get(provider),
                    payload_key, last_sent_at, now, keepalive_seconds,
                ):
                    continue
                code, execution, timeout = self._camera_possession_request_for_payload(provider, payload)
                requests.append(
                    {
                        "provider": provider,
                        "code": code,
                        "execution": execution,
                        "timeout": timeout,
                    }
                )
                payload_keys[provider] = payload_key
            except Exception as exc:
                failures.append(f"{provider}: {exc}")
        if not requests:
            if failures:
                self._resolved_shaded_status = f"Camera possession failed: {'; '.join(failures)[:140]}"
            elif skipped:
                self._resolved_shaded_status = f"Camera possession unavailable for: {', '.join(skipped)}"
            self.update_viewport_status()
            return
        thread = QThread(self)
        worker = DccCameraPossessionWorker(requests)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._capture_async_dcc_camera_possession_result)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._finish_async_dcc_camera_possession)
        thread.finished.connect(thread.deleteLater)
        self._dcc_camera_possession_thread = thread
        self._dcc_camera_possession_worker = worker
        self._dcc_camera_possession_payload_keys = payload_keys
        self._dcc_camera_possession_results = {}
        self._dcc_camera_possession_started_s = time.perf_counter()
        self._resolved_shaded_status = f"Matching DCC cameras: {reason or 'camera update'}"
        self.update_viewport_status()
        thread.start()

    @Slot(dict)
    def _capture_async_dcc_camera_possession_result(self, results: dict[str, dict[str, Any]]) -> None:
        self._dcc_camera_possession_results = dict(results or {})

    @Slot()
    def _finish_async_dcc_camera_possession(self) -> None:
        sender = self.sender()
        current_thread = getattr(self, "_dcc_camera_possession_thread", None)
        if current_thread is None or (sender is not None and sender is not current_thread):
            return
        results = dict(getattr(self, "_dcc_camera_possession_results", {}) or {})
        payload_keys = dict(getattr(self, "_dcc_camera_possession_payload_keys", {}) or {})
        started_s = float(getattr(self, "_dcc_camera_possession_started_s", 0.0) or 0.0)
        self._dcc_camera_possession_thread = None
        self._dcc_camera_possession_worker = None
        self._dcc_camera_possession_payload_keys = {}
        self._dcc_camera_possession_results = {}
        self._dcc_camera_possession_started_s = 0.0
        if started_s > 0.0:
            elapsed_ms = max(1.0, (time.perf_counter() - started_s) * 1000.0)
            previous_ms = float(getattr(self, "_camera_drive_latency_ema_ms", elapsed_ms) or elapsed_ms)
            self._camera_drive_latency_ema_ms = previous_ms * 0.75 + elapsed_ms * 0.25
            next_interval = max(16, min(100, int(round(self._camera_drive_latency_ema_ms * 1.10))))
            timer = getattr(self, "camera_drive_timer", None)
            if timer is not None:
                timer.setInterval(next_interval)
        failures = []
        succeeded = []
        for provider, result in (results or {}).items():
            if bool((result or {}).get("ok")):
                succeeded.append(provider)
                if provider in payload_keys:
                    self._last_dcc_camera_payload_keys[provider] = payload_keys[provider]
                    self._last_dcc_camera_sent_at[provider] = time.monotonic()
            else:
                failures.append(f"{provider}: {str((result or {}).get('message') or '')[:90]}")
        if failures:
            self._resolved_shaded_status = f"Camera match partial: {'; '.join(failures)[:150]}"
        elif succeeded:
            self._resolved_shaded_status = f"Camera matched: {', '.join(succeeded)}"
        self.update_viewport_status()
        pending = bool(getattr(self, "_dcc_camera_possession_pending", False))
        self._dcc_camera_possession_pending = False
        if pending and self.isVisible() and getattr(self, "drive_dcc_camera_enabled", False):
            QTimer.singleShot(0, lambda: self.request_dcc_camera_possession_async(include_unreal=True, reason="queued navigation"))

    def drive_selected_dcc_camera_from_view(self) -> tuple[bool, str]:
        choice = {"mode": "tech_connector"}
        if getattr(self, "camera_authority_combo", None) is not None:
            choice = self.camera_authority_combo.currentData() or choice
        mode = str(choice.get("mode") or "tech_connector")
        if mode != "dcc_camera":
            return False, "Choose a DCC camera in the dropdown before enabling Drive Selected."
        provider = str(choice.get("provider") or "").lower()
        native_id = str(choice.get("native_id") or "")
        if not provider or not native_id:
            return False, "Selected camera target is missing provider or native id."
        payload = self._federated_camera_in_provider_space(provider)
        self._possess_provider_camera_from_payload(provider, payload)
        try:
            self._switch_provider_to_camera(provider, native_id)
        except Exception as exc:
            detail = self.record_nonfatal_diagnostic("Could not switch the source DCC viewport to its camera", exc, surface=True)
            return True, f"Driving selected camera {provider}:{native_id} from TC view; source viewport switch failed: {detail}"
        return True, f"Driving selected camera {provider}:{native_id} from TC view."

    def possess_loaded_dcc_cameras(self, *, include_unreal: bool = False) -> tuple[bool, str]:
        providers, skipped = self._camera_drive_provider_keys(include_unreal=include_unreal)
        if not providers:
            if skipped:
                if skipped == ["unreal"]:
                    return False, "Realtime camera drive is paused for Unreal to avoid blocking the editor."
                return False, "Connected DCC apps were found, but camera drive is not implemented yet for: " + ", ".join(skipped)
            return False, "No connected camera-drive providers were detected."
        failures = []
        for provider in providers:
            try:
                self._possess_provider_camera_from_tc(provider)
            except Exception as exc:
                failures.append(f"{provider}: {exc}")
        if failures:
            return False, "\n".join(failures)
        message = f"Tech Connector camera is now driving {', '.join(providers)}."
        if skipped:
            realtime_paused = [provider for provider in skipped if dcc_provider_base_key(provider) == "unreal"]
            other_skipped = [provider for provider in skipped if dcc_provider_base_key(provider) != "unreal"]
            if realtime_paused:
                message += f" Realtime drive is paused for: {', '.join(realtime_paused)}."
            if other_skipped:
                message += f" Camera drive not implemented yet for connected: {', '.join(other_skipped)}."
        return True, message

    def _camera_drive_provider_keys(self, *, include_unreal: bool = False) -> tuple[list[str], list[str]]:
        supported_bases = {"maya", "blender", "motionbuilder", "houdini", "unity"}
        if include_unreal:
            supported_bases.add("unreal")
        loaded = list(dict.fromkeys(str(key or "").lower() for key in (getattr(self, "_loaded_scene_providers", []) or []) if str(key or "")))
        connected = loaded or self._connected_dcc_provider_keys(
            ("maya", "blender", "motionbuilder", "houdini", "unreal", "unity")
        )
        supported = [provider for provider in connected if dcc_provider_base_key(provider) in supported_bases]
        skipped = [provider for provider in connected if dcc_provider_base_key(provider) not in supported_bases]
        self._camera_drive_provider_cache = (time.monotonic(), supported, skipped)
        return list(supported), list(skipped)

    def _connected_dcc_provider_keys(self, candidates: tuple[str, ...] | None = None) -> list[str]:
        keys = []
        for key in (candidates or ("maya", "blender", "motionbuilder", "houdini", "unreal", "unity")):
            try:
                bridge = self._scene_snapshot_bridge(key)
                find_port = getattr(bridge, "find_port", None)
                if callable(find_port) and find_port():
                    keys.append(key)
                    continue
                health_check = getattr(bridge, "health_check", None)
                if callable(health_check):
                    health = health_check(timeout=0.5)
                    if isinstance(health, dict) and (health.get("connected") or health.get("bridge_reachable")):
                        keys.append(key)
            except Exception:
                continue
        return keys

    def _federated_camera_in_provider_space(self, provider: str) -> dict[str, Any]:
        provider_key = str(provider or "").lower()
        scale = max(1.0e-6, float(getattr(self.mesh, "scene_scale", 1.0) or 1.0))
        center = getattr(self.mesh, "scene_center", (0.0, 0.0, 0.0))
        camera = getattr(self, "viewport_camera", MayaViewportCamera())
        if float(getattr(camera, "aspect_ratio", 0.0) or 0.0) > 0.0:
            aspect_ratio = float(camera.aspect_ratio)
        elif hasattr(self, "canvas") and self.canvas:
            aspect_ratio = float(max(1, self.canvas.width())) / float(max(1, self.canvas.height()))
        else:
            aspect_ratio = 16.0 / 9.0

        def denormalize(point: tuple[float, float, float]) -> tuple[float, float, float]:
            return (
                float(point[0]) / scale + float(center[0]),
                float(point[1]) / scale + float(center[1]),
                float(point[2]) / scale + float(center[2]),
            )

        eye_view = denormalize(self.display_local_to_shared_local(camera.eye))
        target_view = denormalize(self.display_local_to_shared_local(camera.target))
        up_target_view = denormalize(self.display_local_to_shared_local(_vec_add(camera.target, camera.view_axes()[2])))
        if not self._provider_has_rendered_proxy(provider_key):
            scene_bounds = self._scene_bounds_shared()
            provider_bounds = self._provider_scene_bounds_shared(provider_key)
            if scene_bounds and provider_bounds:
                scene_center, scene_extent = scene_bounds
                provider_center, provider_extent = provider_bounds
                ratio = provider_extent / max(1.0e-6, scene_extent)

                def remap(point: tuple[float, float, float]) -> tuple[float, float, float]:
                    return tuple(provider_center[i] + (float(point[i]) - scene_center[i]) * ratio for i in range(3))

                source_target = target_view
                eye_view = remap(eye_view)
                target_view = remap(target_view)
                up_vec = tuple(float(up_target_view[i]) - float(source_target[i]) for i in range(3))
                up_target_view = tuple(target_view[i] + up_vec[i] * ratio for i in range(3))
        target_snapshot = (
            (getattr(self, "_dcc_scene_snapshots", {}) or {}).get(provider_key)
            or (getattr(self, "_dcc_camera_reference_snapshots", {}) or {}).get(provider_key)
            or {}
        )
        target_unit = str(target_snapshot.get("unit_linear") or "")
        target_up_axis = str(target_snapshot.get("up_axis") or "")
        return {
            "eye": provider_view_to_world(provider_key, *eye_view, target_unit, target_up_axis),
            "target": provider_view_to_world(provider_key, *target_view, target_unit, target_up_axis),
            "up_target": provider_view_to_world(provider_key, *up_target_view, target_unit, target_up_axis),
            "fov_degrees": float(camera.fov_degrees),
            "aspect_ratio": aspect_ratio,
            "near_clip": float(camera.near_clip),
            "far_clip": float(camera.far_clip),
        }

    def _possess_provider_camera_from_tc(self, provider: str) -> None:
        payload = self._federated_camera_in_provider_space(provider)
        payload_key = self._camera_payload_key(payload)
        now = time.monotonic()
        keepalive_seconds = max(0.1, float(getattr(self, "camera_drive_keepalive_ms", 1500)) / 1000.0)
        if not camera_drive_needs_update(
            getattr(self, "_last_dcc_camera_payload_keys", {}).get(provider),
            payload_key,
            float(getattr(self, "_last_dcc_camera_sent_at", {}).get(provider, 0.0)),
            now,
            keepalive_seconds,
        ):
            return
        self._possess_provider_camera_from_payload(provider, payload)
        self._last_dcc_camera_payload_keys[provider] = payload_key
        self._last_dcc_camera_sent_at[provider] = time.monotonic()

    def _camera_payload_key(self, payload: dict[str, Any]) -> str:
        def rounded(value: Any) -> Any:
            if isinstance(value, float):
                return round(value, 5)
            if isinstance(value, (list, tuple)):
                return [rounded(item) for item in value]
            if isinstance(value, dict):
                return {str(key): rounded(item) for key, item in sorted(value.items())}
            return value
        return json.dumps(rounded(payload), sort_keys=True, default=str)

    def _camera_possession_request_for_payload(
        self,
        provider: str,
        payload: dict[str, Any],
    ) -> tuple[str, str, float]:
        provider_base = dcc_provider_base_key(provider)
        if provider_base == "maya":
            return self._maya_possess_camera_code(payload), "execute", 3.0
        if provider_base == "blender":
            return self._blender_possess_camera_code(payload), "execute", 3.0
        if provider_base == "motionbuilder":
            return self._motionbuilder_possess_camera_code(payload), "execute", 3.0
        if provider_base == "houdini":
            return self._houdini_possess_camera_code(payload), "execute", 3.0
        if provider_base == "unity":
            return self._unity_possess_camera_code(payload), "execute", 3.0
        if provider_base == "unreal":
            return self._unreal_possess_camera_code(payload), "execute_python", 6.0
        raise ValueError(f"Camera possession is not implemented for {provider}.")

    def _possess_provider_camera_from_payload(self, provider: str, payload: dict[str, Any]) -> None:
        bridge = self._scene_snapshot_bridge(provider)
        code, execution, timeout = self._camera_possession_request_for_payload(provider, payload)
        if execution == "execute_python":
            response = bridge.execute_python(code, timeout=timeout, reset_globals=True)
            ok = bool(response.get("ok"))
            raw = response.get("error") or response.get("stdout") or response.get("output") or response.get("result") or response.get("raw") or str(response)
        else:
            ok, raw = bridge.execute(code, timeout=timeout)
        if not ok:
            raise RuntimeError(raw)

    def _use_dcc_camera_authority(self, provider: str, native_id: str) -> tuple[bool, str]:
        if not provider or not native_id:
            return False, "No DCC camera was selected."
        try:
            authority = self._read_dcc_camera_authority(provider, native_id)
            self._apply_authority_payload_to_local_camera(provider, authority)
            failures = []
            loaded_providers = list(getattr(self, "_loaded_scene_providers", []) or [])
            for target_provider in loaded_providers:
                try:
                    if target_provider == provider:
                        self._switch_provider_to_camera(provider, native_id)
                    else:
                        payload = self._convert_camera_payload_between_providers(provider, target_provider, authority)
                        self._possess_provider_camera_from_payload(target_provider, payload)
                except Exception as exc:
                    failures.append(f"{target_provider}: {exc}")
            if failures:
                return False, "\n".join(failures)
            return True, f"{provider} camera {native_id} is now driving {', '.join(loaded_providers)}."
        except Exception as exc:
            return False, str(exc)

    def _read_dcc_camera_authority(self, provider: str, native_id: str) -> dict[str, Any]:
        provider_key = str(provider or "").lower()
        provider_base = dcc_provider_base_key(provider_key)
        bridge = self._scene_snapshot_bridge(provider_key)
        if provider_base == "maya":
            code = self._maya_read_camera_authority_code(native_id)
            ok, raw = bridge.execute(code, timeout=5.0)
        elif provider_base == "blender":
            code = self._blender_read_camera_authority_code(native_id)
            ok, raw = bridge.execute(code, timeout=5.0)
        elif provider_base == "motionbuilder":
            code = self._motionbuilder_read_camera_authority_code(native_id)
            ok, raw = bridge.execute(code, timeout=5.0)
        elif provider_base == "unreal":
            response = bridge.execute_python(self._unreal_read_camera_authority_code(native_id), timeout=10.0, reset_globals=True)
            ok = bool(response.get("ok"))
            raw = response.get("error") or response.get("stdout") or response.get("output") or response.get("result") or response.get("raw") or ""
        else:
            raise ValueError(f"Camera authority is not implemented for {provider_key} yet.")
        if not ok:
            raise RuntimeError(raw)
        try:
            return json.loads(str(raw or "{}"))
        except Exception as exc:
            raise RuntimeError(f"Could not parse {provider_key} camera payload: {exc}\n{raw}") from exc

    def _convert_camera_payload_between_providers(
        self,
        source_provider: str,
        target_provider: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        snapshots = getattr(self, "_dcc_scene_snapshots", {}) or {}
        ref_snapshots = getattr(self, "_dcc_camera_reference_snapshots", {}) or {}
        source_snapshot = snapshots.get(source_provider) or ref_snapshots.get(source_provider) or {}
        target_snapshot = snapshots.get(target_provider) or ref_snapshots.get(target_provider) or {}
        source_unit = str(source_snapshot.get("unit_linear") or "")
        target_unit = str(target_snapshot.get("unit_linear") or "")
        converted = convert_camera_payload_between_providers(
            source_provider,
            target_provider,
            payload,
            source_unit=source_unit,
            target_unit=target_unit,
            source_up_axis=str(source_snapshot.get("up_axis") or ""),
            target_up_axis=str(target_snapshot.get("up_axis") or ""),
            source_bounds_shared=self._provider_scene_bounds_shared(source_provider),
            target_bounds_shared=self._provider_scene_bounds_shared(target_provider),
        )
        converted["fov_degrees"] = float(payload.get("fov_degrees", self.camera_fov_degrees))
        return converted

    def _provider_scene_bounds_shared(self, provider: str) -> tuple[tuple[float, float, float], float] | None:
        provider_key = str(provider or "").lower()
        boxes = [
            proxy.get("source_bbox")
            for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []
            if str(proxy.get("provider_id") or "").lower() == provider_key
        ]
        if not boxes:
            snapshot = (
                (getattr(self, "_dcc_scene_snapshots", {}) or {}).get(provider_key)
                or (getattr(self, "_dcc_camera_reference_snapshots", {}) or {}).get(provider_key)
                or {}
            )
            unit_linear = str(snapshot.get("unit_linear") or "")
            up_axis = str(snapshot.get("up_axis") or "")
            boxes = []
            for obj in snapshot.get("objects") or []:
                if not isinstance(obj, dict) or not obj.get("bbox"):
                    continue
                try:
                    boxes.append(provider_bbox_to_shared(provider_key, obj["bbox"], unit_linear, up_axis))
                except Exception:
                    continue
        boxes = [box for box in boxes if isinstance(box, (list, tuple)) and len(box) >= 6]
        if not boxes:
            return None
        min_x = min(float(box[0]) for box in boxes)
        min_y = min(float(box[1]) for box in boxes)
        min_z = min(float(box[2]) for box in boxes)
        max_x = max(float(box[3]) for box in boxes)
        max_y = max(float(box[4]) for box in boxes)
        max_z = max(float(box[5]) for box in boxes)
        center = ((min_x + max_x) * 0.5, (min_y + max_y) * 0.5, (min_z + max_z) * 0.5)
        extent = max(max_x - min_x, max_y - min_y, max_z - min_z, 1.0e-6)
        return center, extent

    def _scene_bounds_shared(self) -> tuple[tuple[float, float, float], float] | None:
        boxes = [
            proxy.get("source_bbox")
            for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []
            if isinstance(proxy.get("source_bbox"), (list, tuple))
        ]
        boxes = [box for box in boxes if len(box) >= 6]
        if not boxes:
            return None
        min_x = min(float(box[0]) for box in boxes)
        min_y = min(float(box[1]) for box in boxes)
        min_z = min(float(box[2]) for box in boxes)
        max_x = max(float(box[3]) for box in boxes)
        max_y = max(float(box[4]) for box in boxes)
        max_z = max(float(box[5]) for box in boxes)
        center = ((min_x + max_x) * 0.5, (min_y + max_y) * 0.5, (min_z + max_z) * 0.5)
        extent = max(max_x - min_x, max_y - min_y, max_z - min_z, 1.0e-6)
        return center, extent

    def _provider_has_rendered_proxy(self, provider: str) -> bool:
        provider_key = str(provider or "").lower()
        return any(
            str(proxy.get("provider_id") or "").lower() == provider_key
            for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []
        )

    def _ensure_provider_camera_reference_snapshot(self, provider: str) -> None:
        provider_key = str(provider or "").lower()
        if not provider_key or provider_key in (getattr(self, "_dcc_scene_snapshots", {}) or {}):
            return
        cache = getattr(self, "_camera_reference_snapshot_cache", {})
        cached_at = float(cache.get(provider_key, {}).get("cached_at", 0.0)) if isinstance(cache.get(provider_key), dict) else 0.0
        if time.monotonic() - cached_at < 5.0:
            return
        try:
            bridge = self._scene_snapshot_bridge(provider_key)
            ok, snapshot_or_error = bridge.get_scene_snapshot(
                selected_only=False,
                include_geometry=False,
                limit=200,
                timeout=3.0,
            )
        except TypeError:
            try:
                ok, snapshot_or_error = bridge.get_scene_snapshot(selected_only=False, limit=200, timeout=3.0)
            except Exception:
                ok, snapshot_or_error = False, None
        except Exception:
            ok, snapshot_or_error = False, None
        cache[provider_key] = {"cached_at": time.monotonic()}
        self._camera_reference_snapshot_cache = cache
        if ok and isinstance(snapshot_or_error, dict):
            snapshot_or_error.setdefault("provider_id", provider_key)
            self._dcc_camera_reference_snapshots[provider_key] = self._snapshot_for_viewer_scale_policy(provider_key, snapshot_or_error)

    def _apply_authority_payload_to_local_camera(self, provider: str, payload: dict[str, Any]) -> None:
        scale = max(1.0e-6, float(getattr(self.mesh, "scene_scale", 1.0) or 1.0))
        center = getattr(self.mesh, "scene_center", (0.0, 0.0, 0.0))
        snapshot = (
            (getattr(self, "_dcc_scene_snapshots", {}) or {}).get(str(provider or "").lower())
            or (getattr(self, "_dcc_camera_reference_snapshots", {}) or {}).get(str(provider or "").lower())
            or {}
        )
        unit_linear = str(snapshot.get("unit_linear") or "")
        up_axis = str(snapshot.get("up_axis") or "")
        eye_view = provider_world_to_view(provider, *payload["eye"], unit_linear, up_axis)
        target_view = provider_world_to_view(provider, *payload["target"], unit_linear, up_axis)
        eye_shared_local = tuple((float(eye_view[i]) - float(center[i])) * scale for i in range(3))
        target_shared_local = tuple((float(target_view[i]) - float(center[i])) * scale for i in range(3))
        eye_local = self.shared_local_to_display_local(eye_shared_local)
        target_local = self.shared_local_to_display_local(target_shared_local)
        up_target = payload.get("up_target")
        if isinstance(up_target, (list, tuple)) and len(up_target) >= 3:
            up_view = provider_world_to_view(provider, *up_target, unit_linear, up_axis)
            up_shared_target = tuple((float(up_view[i]) - float(center[i])) * scale for i in range(3))
            up_local_target = self.shared_local_to_display_local(up_shared_target)
            up = _vec_normalize(_vec_sub(up_local_target, target_local), (0.0, 1.0, 0.0))
        else:
            up = (0.0, 1.0, 0.0)
        self.viewport_camera = MayaViewportCamera(
            eye=eye_local,
            target=target_local,
            up=up,
            fov_degrees=float(payload.get("fov_degrees", self.camera_fov_degrees)),
            aspect_ratio=max(0.0, float(payload.get("aspect_ratio", 0.0) or 0.0)),
            near_clip=float(payload.get("near_clip", 0.1)),
            far_clip=float(payload.get("far_clip", 100000.0)),
        )
        if hasattr(self, "canvas") and self.canvas:
            self.canvas.update()

    def _switch_provider_to_camera(self, provider: str, native_id: str) -> None:
        provider_key = str(provider or "").lower()
        provider_base = dcc_provider_base_key(provider_key)
        bridge = self._scene_snapshot_bridge(provider_key)
        if provider_base == "maya":
            code = (
                "import maya.cmds as cmds\n"
                f"camera = {native_id!r}\n"
                "for panel in cmds.getPanel(type='modelPanel') or []:\n"
                "    try: cmds.modelPanel(panel, edit=True, camera=camera)\n"
                "    except Exception: pass\n"
                "print('OK')"
            )
            ok, raw = bridge.execute(code, timeout=5.0)
        elif provider_base == "blender":
            code = (
                "import bpy\n"
                f"name = {native_id!r}\n"
                "obj = bpy.data.objects.get(name)\n"
                "if obj is None or obj.type != 'CAMERA':\n"
                "    raise RuntimeError('Camera does not exist: ' + name)\n"
                "bpy.context.scene.camera = obj\n"
                "for area in bpy.context.screen.areas:\n"
                "    if area.type == 'VIEW_3D':\n"
                "        area.spaces.active.region_3d.view_perspective = 'CAMERA'\n"
                "print('OK')"
            )
            ok, raw = bridge.execute(code, timeout=5.0)
        elif provider_base == "motionbuilder":
            code = (
                "import pyfbsdk\n"
                f"camera_name = {native_id!r}\n"
                "scene = pyfbsdk.FBSystem().Scene\n"
                "camera = None\n"
                "for cam in scene.Cameras:\n"
                "    if (cam.LongName or cam.Name) == camera_name or cam.Name == camera_name:\n"
                "        camera = cam\n"
                "        break\n"
                "if camera is None:\n"
                "    raise RuntimeError('Camera does not exist: ' + camera_name)\n"
                "pyfbsdk.FBSystem().Renderer.CurrentCamera = camera\n"
                "print('OK')\n"
            )
            ok, raw = bridge.execute(code, timeout=5.0)
        elif provider_base == "unreal":
            response = bridge.execute_python(self._unreal_switch_camera_code(native_id), timeout=10.0, reset_globals=True)
            ok = bool(response.get("ok"))
            raw = response.get("error") or response.get("stdout") or response.get("output") or response.get("result") or response.get("raw") or str(response)
        else:
            raise ValueError(f"Camera switching is not implemented for {provider_key} yet.")
        if not ok:
            raise RuntimeError(raw)

    def _maya_read_camera_authority_code(self, native_id: str) -> str:
        from tech_connector.ui.dcc_viewer.camera_adapter_code_service import (
            build_maya_camera_authority_code,
        )

        return build_maya_camera_authority_code(native_id)
