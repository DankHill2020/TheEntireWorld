"""Convert a live scene or file into editable assets and report progress."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any
from PySide6.QtCore import QThread, Slot
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
from tech_connector.ui.dcc_viewer.mesh_painter.workers import TCSceneConversionWorker
from tech_connector.ui.dcc_viewer.mesh_painter.geometry import FBXMeshModel, dcc_provider_base_key
from .workers import THE_GARDEN_DCC_VIEWER_NAME


class SceneConversion:
    """Convert a live scene or file into editable assets and report progress."""

    def _execute_tc_scene_conversion_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Promote one captured bridge scene into a standalone TC-native scene."""
        from tech_connector.game_engine.scene.tc_scene_conversion_service import convert_scene_packets_to_tc

        source_provider = str(payload.get("source_provider") or "maya").strip().lower()
        provider_base = dcc_provider_base_key(source_provider)
        snapshot_key = next(
            (
                key for key in (getattr(self, "_dcc_scene_snapshots", {}) or {})
                if str(key).lower() == source_provider or dcc_provider_base_key(key) == provider_base
            ),
            "",
        )
        snapshot = (getattr(self, "_dcc_scene_snapshots", {}) or {}).get(snapshot_key)
        if not isinstance(snapshot, dict):
            raise ValueError(f"Load a {provider_base.title()} scene into {THE_GARDEN_DCC_VIEWER_NAME} before converting it.")
        if ":" in snapshot_key and not bool(payload.get("use_cached_packets", False)):
            try:
                port = int(snapshot_key.rsplit(":", 1)[-1])
            except ValueError:
                port = 0
            if port:
                return self._start_live_tc_scene_conversion(provider_base, port, {
                    **payload,
                    "scope": "selection" if command.endswith("selection_to_tc") else "scene",
                })
        binding = (getattr(self, "_dcc_deformation_bindings", {}) or {}).get(snapshot_key)
        topology = binding.get("rig_topology") if isinstance(binding, dict) else None
        if provider_base == "maya" and not isinstance(topology, dict):
            self._start_maya_deformation_binding(snapshot_key)
            raise ValueError(
                "Preparing the Maya rig cache in the background. Convert again when 'Skeletal cache ready' appears."
            )

        self.push_viewer_undo_state("Convert scene to TC")
        result = convert_scene_packets_to_tc(
            snapshot,
            rig_topology=topology,
            deformation_binding=binding,
            source_provider=provider_base,
            source_native_id=str(payload.get("source_native_id") or ""),
            scope="selection" if command.endswith("selection_to_tc") else "scene",
            include_animation=bool(payload.get("include_animation", True)),
            include_materials=bool(payload.get("include_materials", True)),
            embed_original_source=bool(payload.get("embed_original_source", False)),
            max_embedded_source_bytes=int(
                payload.get("max_embedded_source_bytes", 256 * 1024 * 1024)
            ),
        )
        output_path = str(payload.get("output_path") or "")
        if output_path:
            result.save(output_path)
            self._federated_scene_path = str(Path(output_path).resolve())
        return self._install_tc_scene_conversion_result(result, output_path=output_path)

    def _start_live_tc_scene_conversion(self, provider: str, port: int, payload: dict[str, Any]) -> dict[str, Any]:
        thread = getattr(self, "_tc_scene_conversion_thread", None)
        if thread is not None and thread.isRunning():
            return {"started": False, "message": "A scene conversion is already running."}
        self.push_viewer_undo_state("Convert scene to TC")
        thread = QThread(self)
        worker = TCSceneConversionWorker(provider, int(port), payload)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_live_tc_scene_conversion_finished)
        worker.progress.connect(self._on_live_tc_scene_conversion_progress)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._finish_live_tc_scene_conversion_thread)
        thread.finished.connect(thread.deleteLater)
        self._tc_scene_conversion_thread = thread
        self._tc_scene_conversion_worker = worker
        self._resolved_shaded_status = "Converting DCC assets to TC in independent geometry, skeleton, skin, and rig chunks"
        progress = getattr(self, "scene_load_progress", None)
        if progress is not None:
            progress.setValue(0)
            progress.setFormat("Starting TC conversion… %p%")
            progress.show()
        cancel_button = getattr(self, "scene_task_cancel_btn", None)
        if cancel_button is not None:
            cancel_button.setEnabled(True)
            cancel_button.show()
        self.update_viewport_status()
        thread.start()
        return {"started": True, "message": self._resolved_shaded_status}

    @Slot(int, str)
    def _on_live_tc_scene_conversion_progress(self, percent: int, description: str) -> None:
        progress = getattr(self, "scene_load_progress", None)
        if progress is not None:
            progress.setValue(max(0, min(100, int(percent))))
            progress.setFormat(f"{str(description or 'Converting scene')} · %p%")
            progress.show()
        self._resolved_shaded_status = f"TC conversion {int(percent)}%: {description}"
        self.update_viewport_status()

    def cancel_tc_scene_conversion(self) -> None:
        worker = getattr(self, "_tc_scene_conversion_worker", None)
        if worker is None:
            return
        worker.cancel()
        cancel_button = getattr(self, "scene_task_cancel_btn", None)
        if cancel_button is not None:
            cancel_button.setEnabled(False)
        self._resolved_shaded_status = "Canceling TC scene conversion…"
        self.update_viewport_status()

    @Slot(bool, object, str)
    def _on_live_tc_scene_conversion_finished(self, ok: bool, result: object, message: str) -> None:
        cancel_button = getattr(self, "scene_task_cancel_btn", None)
        if cancel_button is not None:
            cancel_button.hide()
        details = getattr(self.window(), "actor_details", None)
        promote_button = getattr(details, "promote_source", None)
        if promote_button is not None:
            promote_button.setEnabled(True)
        if not ok or result is None:
            canceled = "cancel" in str(message).lower()
            self._resolved_shaded_status = (
                "TC scene conversion canceled." if canceled else f"TC scene conversion failed: {message}"
            )
            self.update_viewport_status()
            progress = getattr(self, "scene_load_progress", None)
            if progress is not None:
                QTimer.singleShot(900, progress.hide)
            return
        try:
            self._install_tc_scene_conversion_result(result)
            if details is not None:
                details.refresh()
        except Exception as exc:
            self._resolved_shaded_status = f"TC scene conversion install failed: {exc}"
            self.update_viewport_status()

    @Slot()
    def _finish_live_tc_scene_conversion_thread(self) -> None:
        self._tc_scene_conversion_thread = None
        self._tc_scene_conversion_worker = None
        progress = getattr(self, "scene_load_progress", None)
        if progress is not None:
            QTimer.singleShot(900, progress.hide)

    def _detach_tc_scene_conversion_worker(self) -> None:
        thread = getattr(self, "_tc_scene_conversion_thread", None)
        worker = getattr(self, "_tc_scene_conversion_worker", None)
        self._tc_scene_conversion_thread = None
        self._tc_scene_conversion_worker = None
        if worker is not None:
            worker.cancel()
            try:
                worker.finished.disconnect(self._on_live_tc_scene_conversion_finished)
            except Exception:
                pass
        if thread is not None and thread.isRunning():
            self._release_background_thread(thread)
        offline_thread = getattr(self, "_offline_scene_conversion_thread", None)
        offline_worker = getattr(self, "_offline_scene_conversion_worker", None)
        self._offline_scene_conversion_thread = None
        self._offline_scene_conversion_worker = None
        if offline_worker is not None:
            offline_worker.cancel()
            try:
                offline_worker.finished.disconnect(self._on_offline_scene_conversion_finished)
            except (RuntimeError, TypeError):
                pass
        if offline_thread is not None and offline_thread.isRunning():
            self._release_background_thread(offline_thread)

    def _install_tc_scene_conversion_result(self, result: object, *, output_path: str = "") -> dict[str, Any]:
        """Atomically replace bridge state only after every conversion chunk validates."""
        document = getattr(result, "document")
        scene_snapshot = getattr(result, "scene_snapshot")
        report = getattr(result, "report")
        blobs = getattr(result, "blobs")
        output_path = str(output_path or report.get("output_path") or "")
        if output_path:
            self._federated_scene_path = str(Path(output_path).resolve())
        self.editable_rig_graph = document.rig_graph
        self._federated_scene_blobs = dict(blobs)
        self._tc_native_scene_snapshot = scene_snapshot
        self._tc_scene_conversion_report = report
        self._dcc_scene_snapshots = {"tc_native_converted": scene_snapshot}
        self._dcc_snapshot_signatures = {}
        self._loaded_scene_providers = []
        self._dcc_deformation_bindings = {}
        self._dcc_deformation_binding_fingerprints = {}
        self._native_scene_model = None
        self._native_fbx_asset = None
        from tech_connector.game_engine.scene.tc_scene_conversion_service import promote_curve_parent_controls

        promote_curve_parent_controls(self.editable_rig_graph)
        prepared_mesh = getattr(result, "prepared_mesh", None)
        self.mesh = prepared_mesh or FBXMeshModel.from_scene_snapshot(
            scene_snapshot,
            use_texture_coordinates=False,
        )
        self._install_tc_native_deformation_runtime(
            getattr(result, "prepared_deformation_binding", None)
        )
        self.sync_gpu_viewport(full=True)
        self.refresh_scene_outliner()
        counts = report.get("counts") or {}
        warning_count = len(report.get("issues") or [])
        message = (
            f"Converted to TC: {counts.get('meshes', 0)} mesh(es), {counts.get('joints', 0)} joints, "
            f"{counts.get('skins', 0)} skin(s), {counts.get('animation_takes', 0)} take(s)"
        )
        timings = report.get("timings_ms") or {}
        total_ms = float(timings.get("total", 0.0) or 0.0)
        capture_ms = float(timings.get("capture_total", 0.0) or 0.0)
        compile_ms = float(timings.get("tc_compile", 0.0) or 0.0)
        if total_ms > 0.0:
            message += f" in {total_ms / 1000.0:.1f}s"
            if capture_ms > 0.0:
                provider_label = str(report.get("source_provider") or "DCC").replace("3dsmax", "3ds Max").title()
                message += f" ({provider_label} {capture_ms / 1000.0:.1f}s, TC {compile_ms / 1000.0:.1f}s)"
        guarantee = report.get("runtime_guarantee") or {}
        if guarantee.get("standalone_runtime_ready"):
            message += "; standalone runtime ready"
        else:
            message += "; needs bake/interchange before standalone play"
        if warning_count:
            message += f"; {warning_count} item(s) retained with conversion warnings"
        self._resolved_shaded_status = message
        self.update_viewport_status()
        workspace = self.window()
        asset_browser = getattr(workspace, "asset_browser", None)
        refresh_assets = getattr(asset_browser, "refresh_async", None)
        if output_path and callable(refresh_assets):
            QTimer.singleShot(0, refresh_assets)
        return {"message": message, "report": report, "output_path": output_path}

    def promote_selected_dcc_object_to_tc_asset(self, project_root: str | Path | None = None) -> dict[str, Any]:
        """Convert and validate the selected live DCC object as a TC level asset."""
        selected = getattr(self, "_selected_scene_proxy", None)
        if selected is None:
            raise ValueError("Select a live DCC object before creating a TC asset.")
        getter = selected.get if hasattr(selected, "get") else lambda key, default=None: getattr(selected, key, default)
        provider = str(getter("provider_id", getter("provider", "")) or "").strip()
        native_id = str(getter("native_id", "") or "").strip()
        if not provider or not native_id or dcc_provider_base_key(provider) in {"tech_connector", "tc_native_converted"}:
            raise ValueError("The selected object is already TC content or is not linked to a live DCC source.")
        root = Path(project_root or getattr(self.window(), "project_root", Path.cwd())).expanduser().resolve()
        display_name = str(getter("name", "") or native_id.rsplit("|", 1)[-1] or "DCC_Asset")
        safe_name = "".join(character if character.isalnum() or character in "_.-" else "_" for character in display_name).strip("._") or "DCC_Asset"
        output_dir = root / "Assets" / "Converted" / dcc_provider_base_key(provider).title()
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{safe_name}.tcscene"
        suffix = 2
        while output_path.exists():
            output_path = output_dir / f"{safe_name}_{suffix}.tcscene"
            suffix += 1
        result = self.execute_adaptive_scene_command(
            "scene.convert_selection_to_tc",
            {
                "source_provider": provider,
                "source_native_id": native_id,
                "include_animation": True,
                "include_materials": True,
                "output_path": str(output_path),
            },
        )
        if bool(result.get("started")):
            result["output_path"] = str(output_path)
            result["message"] = f"Converting and validating TC asset: {output_path.name}"
        return result

    def convert_loaded_dcc_scene_to_tc(self, *, selection: bool = False) -> None:
        """Run the migration command from the Scene menu without adding toolbar clutter."""
        selected = getattr(self, "_selected_scene_proxy", None)
        selected_provider = ""
        selected_native_id = ""
        if selected is not None:
            getter = selected.get if hasattr(selected, "get") else lambda key, default=None: getattr(selected, key, default)
            selected_provider = str(getter("provider_id", getter("provider", "")) or "")
            selected_native_id = str(getter("native_id", "") or "")
        if selection and not selected_provider:
            QMessageBox.information(self, "Convert To TC", "Select a bridged DCC object before converting the selection.")
            return
        provider = selected_provider if selection else next(
            (
                str(key) for key, snapshot in (getattr(self, "_dcc_scene_snapshots", {}) or {}).items()
                if isinstance(snapshot, dict) and str(snapshot.get("conversion_state") or "") != "tc_native"
            ),
            "",
        )
        if not provider:
            QMessageBox.information(self, "Convert To TC", "Load a DCC scene before converting it.")
            return
        try:
            result = self.execute_adaptive_scene_command(
                "scene.convert_selection_to_tc" if selection else "scene.convert_to_tc",
                {
                    "source_provider": provider,
                    "source_native_id": selected_native_id if selection else "",
                    "include_animation": True,
                    "include_materials": True,
                },
            )
            self._resolved_shaded_status = str(result.get("message") or "Scene converted to TC.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Convert To TC Failed", str(exc))

    def convert_scene_file_to_tc_dialog(self) -> None:
        """Choose and convert a saved DCC scene without a live DCC session."""
        from tech_connector.game_engine.scene.offline_scene_conversion_service import (
            OFFLINE_SCENE_EXTENSIONS,
        )

        filters = " ".join(f"*{extension}" for extension in sorted(OFFLINE_SCENE_EXTENSIONS))
        source_path, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "Convert Scene File To Tech Connector",
            "",
            f"Supported Scene Files ({filters});;All Files (*)",
        )
        if not source_path:
            return
        project_root = Path(getattr(self.window(), "project_root", Path.cwd())).expanduser().resolve()
        output_dir = project_root / "Assets" / "Converted"
        output_dir.mkdir(parents=True, exist_ok=True)
        default_output = output_dir / f"{Path(source_path).stem}_native.tcscene"
        output_path, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Save Converted TC Scene",
            str(default_output),
            "Tech Connector Scene (*.tcscene)",
        )
        if output_path:
            embed_source = QMessageBox.question(
                self,
                "Embed Original Source?",
                "Embed the original source file in the TC scene for stronger recovery?\n\n"
                "This is optional. You can set a per-conversion size ceiling next.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            ) == QMessageBox.StandardButton.Yes
            max_embedded_source_bytes = 256 * 1024 * 1024
            if embed_source:
                source_mib = max(1, math.ceil(Path(source_path).stat().st_size / (1024 * 1024)))
                limit_mib, accepted = QInputDialog.getInt(
                    self,
                    "Embedded Source Limit",
                    "Maximum embedded source size (MiB):",
                    max(256, source_mib),
                    source_mib,
                    65536,
                )
                if not accepted:
                    return
                max_embedded_source_bytes = int(limit_mib) * 1024 * 1024
            self._start_offline_scene_conversion(
                source_path,
                output_path,
                embed_original_source=embed_source,
                max_embedded_source_bytes=max_embedded_source_bytes,
            )

    def _start_offline_scene_conversion(
        self,
        source_path: str,
        output_path: str,
        *,
        embed_original_source: bool = False,
        max_embedded_source_bytes: int = 256 * 1024 * 1024,
    ) -> bool:
        thread = getattr(self, "_offline_scene_conversion_thread", None)
        if thread is not None and thread.isRunning():
            QMessageBox.information(self, "Scene Conversion", "A saved scene conversion is already running.")
            return False
        from tech_connector.ui.dcc_viewer.mesh_painter.workers import OfflineSceneConversionWorker

        thread = QThread(self)
        worker = OfflineSceneConversionWorker(
            source_path,
            output_path,
            embed_original_source=embed_original_source,
            max_embedded_source_bytes=max_embedded_source_bytes,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_offline_scene_conversion_progress)
        worker.finished.connect(self._on_offline_scene_conversion_finished)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._finish_offline_scene_conversion_thread)
        thread.finished.connect(thread.deleteLater)
        self._offline_scene_conversion_thread = thread
        self._offline_scene_conversion_worker = worker
        progress = getattr(self, "scene_load_progress", None)
        if progress is not None:
            progress.setValue(0)
            progress.setFormat(f"Converting {Path(source_path).name} · %p%")
            progress.show()
        cancel_button = getattr(self, "scene_task_cancel_btn", None)
        if cancel_button is not None:
            try:
                cancel_button.clicked.disconnect()
            except (RuntimeError, TypeError):
                pass
            cancel_button.clicked.connect(worker.cancel)
            cancel_button.setEnabled(True)
            cancel_button.show()
        self._resolved_shaded_status = f"Converting {Path(source_path).name} without opening its DCC UI…"
        self.update_viewport_status()
        thread.start()
        return True

    @Slot(int, str)
    def _on_offline_scene_conversion_progress(self, percent: int, description: str) -> None:
        progress = getattr(self, "scene_load_progress", None)
        if progress is not None:
            progress.setValue(max(0, min(100, int(percent))))
            progress.setFormat(f"{description} · %p%")
            progress.show()
        self._resolved_shaded_status = f"Offline conversion {int(percent)}%: {description}"
        self.update_viewport_status()

    @Slot(bool, str, str)
    def _on_offline_scene_conversion_finished(self, ok: bool, output_path: str, message: str) -> None:
        cancel_button = getattr(self, "scene_task_cancel_btn", None)
        if cancel_button is not None:
            cancel_button.hide()
            try:
                cancel_button.clicked.disconnect()
            except (RuntimeError, TypeError):
                pass
            cancel_button.clicked.connect(self.cancel_tc_scene_conversion)
        if not ok:
            self._resolved_shaded_status = (
                "Offline scene conversion canceled."
                if "cancel" in str(message).lower()
                else f"Offline scene conversion failed: {message}"
            )
            self.update_viewport_status()
            return
        self._resolved_shaded_status = f"Converted {Path(output_path).name}; opening in Garden…"
        self.update_viewport_status()
        self.load_federated_scene_file_async(output_path)

    @Slot()
    def _finish_offline_scene_conversion_thread(self) -> None:
        self._offline_scene_conversion_thread = None
        self._offline_scene_conversion_worker = None
        progress = getattr(self, "scene_load_progress", None)
        if progress is not None and getattr(self, "_federated_scene_load_thread", None) is None:
            QTimer.singleShot(900, progress.hide)
