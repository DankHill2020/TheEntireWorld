"""Install DCC bridges and refresh Unreal context when the editor connects."""

from __future__ import annotations

import re
import threading

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QMessageBox

from tech_connector.game_engine.integration.installer_launchers import (
    pending_first_time_dcc_installers,
    run_first_time_dcc_installers,
)


class BridgeSetupMixin:
    def dcc_bridge_setup_ids(self):
        return {
            "blender": "Blender",
            "3dsmax": "3ds Max",
            "substance_painter": "Substance Painter",
        }

    def mark_dcc_bridge_setup_seen(self, bridge_id):
        seen = set(self.settings.get("dcc_bridge_setup_seen", []))
        if bridge_id in seen:
            return
        seen.add(bridge_id)
        self.settings["dcc_bridge_setup_seen"] = sorted(seen)
        self.service.settings["dcc_bridge_setup_seen"] = self.settings[
            "dcc_bridge_setup_seen"
        ]
        self.service.save_settings()

    def ensure_dcc_bridge_setup_on_startup(self):
        if not self.settings.get("first_run_complete"):
            self.start_dcc_status_polling()
            return

        self.start_first_time_dcc_installer_check_async()
        self.start_dcc_status_polling()

    def start_first_time_dcc_installer_check_async(self):
        if getattr(self, "_first_time_dcc_installer_check_running", False):
            return
        self._first_time_dcc_installer_check_running = True
        settings_snapshot = dict(getattr(self, "settings", {}) or {})

        def run():
            try:
                pending = pending_first_time_dcc_installers(settings_snapshot)
            except Exception as exc:
                pending = []
                try:
                    self.thread_log_message.emit(f"\n[DCC Setup] First-time installer scan failed: {exc}\n")
                except Exception:
                    pass
            self._first_time_dcc_installer_check_running = False
            if pending:
                try:
                    self.thread_log_message.emit(
                        "\n[DCC Setup] First-time installer setup is available from Tools > Connected Applications.\n"
                    )
                except Exception:
                    pass

        threading.Thread(target=run, daemon=True, name="dcc-installer-discovery").start()

    def start_dcc_status_polling(self):
        if getattr(self, "_dcc_status_polling_started", False):
            self.update_dcc_statuses()
            return
        self._dcc_status_polling_started = True
        self._last_dcc_statuses = {}
        self._dcc_setup_status_cache = {}
        self.update_dcc_statuses()
        self.status_poll_timer = QTimer(self)
        self.status_poll_timer.timeout.connect(self.update_dcc_statuses)
        self.status_poll_timer.start(int(self.settings.get("dcc_idle_poll_interval_ms", 30000) or 30000))

    def confirm_and_run_first_time_dcc_installers(self):
        pending = pending_first_time_dcc_installers(self.settings)
        if not pending:
            return []

        reply = QMessageBox.question(
            self,
            "Install DCC Tools?",
            "Tech Connector found installed DCC applications that need one-time tool setup:\n\n"
            + "\n".join(f"- {launcher.display_name}" for launcher in pending)
            + "\n\nThis may launch installer .bat files or start the DCC application briefly to configure startup hooks."
            + "\nIf any listed application is already open, close and reopen it after setup so the new hooks load.\n\n"
            + "Install these tools now?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if reply != QMessageBox.Yes:
            self.append(
                "\n[DCC Setup] User skipped first-time tool installation for: "
                + ", ".join(launcher.display_name for launcher in pending)
                + ".\n"
            )
            return []

        launched = run_first_time_dcc_installers(
            self.settings, self.service.save_settings, pending
        )
        if launched:
            names = ", ".join(launcher.display_name for launcher in launched)
            self.append(
                "\n[DCC Setup] Ran first-time installer launchers for: "
                f"{names}.\n"
                "[DCC Setup] If any of those applications were already open, "
                "close and reopen them so startup hooks are loaded.\n"
            )
            QMessageBox.information(
                self,
                "DCC Setup Started",
                "Tech Connector ran first-time setup for:\n\n"
                + "\n".join(f"- {launcher.display_name}" for launcher in launched)
                + "\n\nIf any of those applications were already open, close and reopen them.",
            )
        return launched

    def maybe_auto_snapshot_unreal(self, state, detail):
        if not bool(self.settings.get("unreal_auto_snapshot_on_connect", False)):
            return
        if state != "ok":
            self._last_unreal_snapshot_port = None
            return
        match = re.search(r":(\d+)", detail or "")
        port = match.group(1) if match else "default"
        if getattr(self, "_unreal_snapshot_running", False):
            return
        if getattr(self, "_last_unreal_snapshot_port", None) == port:
            return
        self._last_unreal_snapshot_port = port
        self._unreal_snapshot_running = True
        self.set_card("unreal", "busy", "Snapshotting")
        if hasattr(self, "live_process_label"):
            self.live_process_label.setText(f"Working: Unreal snapshot cache on port {port}")

        import threading

        def run_snapshot():
            label, ok, result = self.command_router.execute_unreal_operation(
                "project.snapshot", {"directory": "/Game/"}
            )
            QTimer.singleShot(
                0, lambda: self.on_unreal_auto_snapshot_finished(label, ok, result)
            )

        threading.Thread(target=run_snapshot, daemon=True).start()

    def on_unreal_auto_snapshot_finished(self, label, ok, result):
        self._unreal_snapshot_running = False
        self.unreal_project_snapshot = result
        self.last_tool_output = result
        self.last_assistant_output = result
        if ok:
            self.set_card("unreal", "ok", "Snapshot ready")
        else:
            self.set_card("unreal", "warn", "Snapshot partial")
            self.append(
                f"[{label}] Snapshot completed with warnings/errors. Cached partial data:\n{result}\n"
            )

    def maybe_auto_reflect_unreal(self, state, detail):
        if not bool(self.settings.get("unreal_auto_reflect_on_connect", False)):
            return
        if state != "ok":
            self._last_unreal_reflection_port = None
            return
        match = re.search(r":(\d+)", detail or "")
        port = match.group(1) if match else "default"
        if getattr(self, "_unreal_reflection_running", False):
            return
        if getattr(self, "_last_unreal_reflection_port", None) == port:
            return
        self._last_unreal_reflection_port = port
        self._unreal_reflection_running = True
        self.set_card("unreal", "busy", "Reflecting API")
        if hasattr(self, "live_process_label"):
            self.live_process_label.setText(f"Working: Unreal API metadata cache on port {port}")

        import threading

        def run_reflection():
            result = {"success": False, "error": "Reflection did not run."}
            try:
                roots = self.project_roots() if hasattr(self, "project_roots") else []
                root = roots[0] if roots else None
                if not hasattr(self, "intel_service") or not self.intel_service:
                    from tech_connector.services.project_service import ProjectIntelligenceService

                    self.intel_service = ProjectIntelligenceService(project_root=root)
                ok, message = self.intel_service.ensure_running(root)
                if ok:
                    result = self.intel_service.refresh_unreal_reflection(timeout=60.0) or {
                        "success": False,
                        "error": self.intel_service.last_error or "Reflection daemon request failed.",
                    }
                else:
                    result = {"success": False, "error": message}
            except Exception as exc:
                result = {"success": False, "error": str(exc)}
            QTimer.singleShot(0, lambda: self.on_unreal_auto_reflection_finished(result))

        threading.Thread(target=run_reflection, daemon=True).start()

    def on_unreal_auto_reflection_finished(self, result):
        self._unreal_reflection_running = False
        self.update_dcc_statuses()
        if result and result.get("success"):
            counts = ((result.get("persisted") or {}).get("counts") or {})
            api_count = counts.get("python_api", 0)
            function_count = counts.get("functions", 0)
            self.set_card("unreal", "ok", f"API {api_count}/{function_count}")
        else:
            error = (result or {}).get("error") or "Unknown reflection indexing error."
            from tech_connector.services.unreal.unreal_api_index_service import (
                unreal_api_index_status,
            )

            cached = unreal_api_index_status()
            if cached.get("available"):
                self.set_card(
                    "unreal",
                    "warn",
                    f"API cache {cached.get('record_count', 0)}; live reflection unavailable",
                )
                self.append(
                    "[Unreal Reflection] Live enrichment skipped or failed, but the "
                    f"canonical Unreal {cached.get('version')} API cache remains available "
                    f"with {cached.get('record_count', 0)} records. Error: {error}\n"
                )
            else:
                self.append(f"[Unreal Reflection] Indexing skipped or failed: {error}\n")

    def install_blender_bridge_from_menu(self):
        from tech_connector.game_engine.integration.dcc_bridge_setup import install_blender_startup_bridge

        result = install_blender_startup_bridge(all_versions=True)
        self.mark_dcc_bridge_setup_seen("blender")
        if result.ok and result.installed_versions:
            versions = ", ".join(result.installed_versions)
            self.set_card("blender", "warn", "Restart Blender")
            self.append(
                f"\n[Blender Setup] Installed startup bridge for Blender {versions}. Restart Blender to load it.\n"
            )
            QMessageBox.information(
                self,
                "Blender Bridge Installed",
                f"Installed the Blender startup bridge for: {versions}\n\nRestart Blender to load it.",
            )
            return

        if result.ok:
            QMessageBox.information(self, "Blender Bridge", result.message)
            self.append(f"\n[Blender Setup] {result.message}\n")
            return

        QMessageBox.warning(
            self,
            "Blender Bridge Setup",
            result.message
            + "\n\nYou can also copy the Script Editor setup snippet from Tools > Blender.",
        )
        self.append(f"\n[Blender Setup] {result.message}\n")

    def install_3dsmax_bridge_from_menu(self):
        from tech_connector.game_engine.integration.dcc_bridge_setup import install_3dsmax_startup_bridge

        result = install_3dsmax_startup_bridge()
        self.mark_dcc_bridge_setup_seen("3dsmax")
        if result.ok:
            self.append(f"\n[3ds Max Setup] {result.message}\n")
            QMessageBox.information(
                self,
                "3ds Max Bridge",
                result.message + ("\n\nRestart 3ds Max to load it." if result.restart_required else ""),
            )
            return
        self.append(f"\n[3ds Max Setup] {result.message}\n")
        QMessageBox.warning(self, "3ds Max Bridge Setup", result.message)

    def copy_blender_script_editor_setup(self):
        from tech_connector.game_engine.integration.dcc_bridge_setup import blender_script_editor_snippet

        snippet = blender_script_editor_snippet()
        QGuiApplication.clipboard().setText(snippet)
        self.append(
            "\n[Blender Setup] Copied Blender Script Editor setup snippet to clipboard.\n"
        )
        QMessageBox.information(
            self,
            "Blender Setup Snippet Copied",
            "Paste the snippet into Blender's Scripting workspace and press Run Script.\n\n"
            "It installs the startup bridge and starts the bridge for the current Blender session.",
        )

    def install_substance_painter_bridge_from_menu(self):
        from tech_connector.game_engine.integration.dcc_bridge_setup import install_substance_painter_bridge

        result = install_substance_painter_bridge()
        self.mark_dcc_bridge_setup_seen("substance_painter")
        if result.ok and result.installed_versions:
            self.set_card("substance_painter", "warn", "Restart Painter")
            self.append(
                "\n[Substance Painter Setup] Installed bridge plugin. Restart Painter to load it.\n"
            )
            QMessageBox.information(
                self,
                "Substance Painter Bridge Installed",
                "Installed the Substance Painter bridge plugin.\n\n"
                "Restart Substance Painter. If needed, enable the plugin from its Python/plugins menu.",
            )
            return

        if result.ok:
            QMessageBox.information(self, "Substance Painter Bridge", result.message)
            self.append(f"\n[Substance Painter Setup] {result.message}\n")
            return

        QMessageBox.warning(
            self,
            "Substance Painter Bridge Setup",
            result.message
            + "\n\nYou can also copy the setup snippet from Tools > Substance Painter.",
        )
        self.append(f"\n[Substance Painter Setup] {result.message}\n")

    def copy_substance_painter_script_editor_setup(self):
        from tech_connector.game_engine.integration.dcc_bridge_setup import substance_painter_script_editor_snippet

        snippet = substance_painter_script_editor_snippet()
        QGuiApplication.clipboard().setText(snippet)
        self.append("\n[Substance Painter Setup] Copied setup snippet to clipboard.\n")
        QMessageBox.information(
            self,
            "Substance Painter Setup Snippet Copied",
            "Paste the snippet into Substance Painter's Python console/script editor and run it.\n\n"
            "It installs the plugin and starts the bridge for the current Painter session.",
        )
