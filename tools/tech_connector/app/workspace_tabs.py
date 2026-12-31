"""Open, detach and restore workspaces and track the active tab."""

from __future__ import annotations

import time
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox
from tech_connector.ui.detachable_tabs import DetachableTabWidget


class WorkspaceTabsMixin:
    """Open, detach and restore workspaces and track the active tab."""

    def workspace_tab_titles(self):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "workspace_tab_titles"):
            return self.workspace_tabs.workspace_tab_titles()
        if not hasattr(self, "workspace_tabs"):
            return []
        return [self.workspace_tabs.tabText(i) for i in range(self.workspace_tabs.count())]

    def _find_workspace_tab(self, tab_name: str):
        tabs = getattr(self, "workspace_tabs", None)
        if tabs is None:
            return None
        target = tab_name.strip().lower()
        for index in range(tabs.count()):
            if tabs.tabText(index).strip().lower() == target:
                return tabs.widget(index)
        return None

    def _activate_workspace_tab(self, tab_name: str) -> bool:
        tabs = getattr(self, "workspace_tabs", None)
        if tabs is None:
            return False
        target = tab_name.strip().lower()
        for index in range(tabs.count()):
            if tabs.tabText(index).strip().lower() == target:
                tabs.setCurrentIndex(index)
                self.update_unified_prompt_context_label()
                return True
        return False

    def _ensure_visible_workspace_tab(self, tab_name: str) -> bool:
        if self._activate_workspace_tab(tab_name):
            return True
        self.set_workspace_tab_visible(tab_name, True)
        return self._activate_workspace_tab(tab_name)

    def _show_workspace_tab(self, tab_name: str, cache_name: str, builder) -> None:
        interaction_started = time.perf_counter()
        tabs = getattr(self, "workspace_tabs", None)
        if tabs is None:
            return

        existing = self._find_workspace_tab(tab_name)
        if existing is not None:
            # A restored/reattached tab can outlive its Python cache attribute.
            # Rebind it so cross-workspace features do not
            # incorrectly treat the visible editor as disconnected.
            if getattr(self, cache_name, None) is None:
                setattr(self, cache_name, existing)
            self._ensure_visible_workspace_tab(tab_name)
            try:
                from tech_connector.services.ui_performance_service import observe_ui_latency

                observe_ui_latency(
                    "workspace.tab_switch",
                    (time.perf_counter() - interaction_started) * 1000.0,
                )
            except Exception:
                pass
            return

        if self._ensure_visible_workspace_tab(tab_name):
            return

        widget = getattr(self, cache_name, None)
        if widget is None:
            widget = builder()
            setattr(self, cache_name, widget)
            if widget is None:
                return

        index = self.workspace_tabs.addTab(widget, tab_name)
        self.workspace_tabs.setCurrentIndex(index)
        self.schedule_window_state_save()
        try:
            from tech_connector.services.ui_performance_service import observe_ui_latency

            metric = "garden.interaction" if tab_name == "The Garden" else "workspace.tab_switch"
            budget = 750.0 if metric == "garden.interaction" else None
            observe_ui_latency(
                metric,
                (time.perf_counter() - interaction_started) * 1000.0,
                budget_ms=budget,
            )
        except Exception:
            pass

    def _user_tool_local_context(self):
        context = {}
        try:
            from tech_connector.services.editor_action_context_service import (
                capture_editor_action_context,
                capture_editor_context_label,
            )

            editor_context = capture_editor_action_context(self)
            if editor_context:
                context.update(editor_context)
                if editor_context.get("path"):
                    context["current_file_path"] = str(editor_context["path"])
        except Exception:
            pass
        current_file = str(getattr(self, "current_file_path", "") or "")
        if not current_file:
            active_editor = getattr(self, "code_editor", None)
            current_file = str(getattr(active_editor, "file_path", "") or "")
        if current_file and not context.get("current_file_path"):
            context["current_file_path"] = current_file
        browser = getattr(self, "asset_browser", None)
        selected_ids = []
        if browser is not None and hasattr(browser, "_selected_asset_ids"):
            selected_ids = list(browser._selected_asset_ids())
        if selected_ids:
            context["native_asset_ids"] = selected_ids
        return context

    def _user_tool_remote_context(self):
        selected = self.command_router.unreal_scanner.build_selected_context(
            "user tools current selection"
        )
        context = {
            "unreal_asset_paths": list(selected.get("selected_assets") or []),
            "selected_actor_ids": list(selected.get("selected_actors") or []),
        }
        selection_context = selected.get("selection_context")
        if isinstance(selection_context, dict):
            for name in (
                "active_graph_name", "graph_name", "ordered_selected_nodes",
                "selected_node_ids", "ordered_selected_pins", "selected_pin_ids",
            ):
                if selection_context.get(name) not in (None, "", []):
                    context[name] = selection_context[name]
        return context

    def _execute_unreal_user_tool(self, operation_key, arguments):
        return self.command_router.execute_unreal_operation(operation_key, dict(arguments))

    def _execute_native_user_tool(self, operation_key, arguments):
        from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
        from tech_connector.game_engine.integration.native_editor_operation_service import (
            execute_native_editor_operation,
        )

        project_root = str(self.settings.get("active_project") or "").strip()
        if not project_root:
            roots = list(self.project_roots())
            project_root = str(roots[0]) if roots else ""
        if not project_root:
            raise ValueError("Set an active project before running a native editor tool.")
        database = AssetDatabase(Path(project_root) / ".tech_connector" / "assets.sqlite3")
        return execute_native_editor_operation(
            project_root,
            database,
            operation_key,
            dict(arguments),
        )

    def open_user_tools_workspace_tab(self):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "set_tab_visible"):
            self.workspace_tabs.set_tab_visible("User Tools", True)
        for container in (
            getattr(self, "workspace_tabs", None),
            getattr(self, "workspace_anchor_tabs", None),
        ):
            if container is None:
                continue
            for index in range(container.count()):
                if container.tabText(index) == "User Tools":
                    container.setCurrentIndex(index)
                    return

    def open_project_intelligence_workspace_tab(self):
        self._show_workspace_tab(
            "Project Intelligence",
            "_project_intelligence_workspace_tab",
            self._build_project_intelligence_workspace_tab,
        )

    def _build_project_intelligence_workspace_tab(self):
        from tech_connector.ui.project_intelligence_panel import ProjectIntelligencePanel

        return ProjectIntelligencePanel(self._project_intelligence_dashboard, self)

    def _project_intelligence_dashboard(self, request: str = ""):
        """Capture cached UI context only; live host checks remain user-controlled."""

        from dataclasses import asdict

        from tech_connector import api as public_api
        from tech_connector.services.app_context_service import (
            window_app_context,
            window_application_selection,
        )
        from tech_connector.services.editor_action_context_service import capture_editor_action_context

        root = Path(str(self.active_project_root_path())).expanduser().resolve()
        editor = capture_editor_action_context(
            self,
            max_buffer_chars=12_000,
            include_runtime_output=False,
        )
        app = window_app_context(self, request)
        application = asdict(app) if app is not None else {}
        selection = window_application_selection(self, app)
        context = public_api.build_project_context_snapshot(
            root,
            editor=editor,
            application=application,
            selection=selection,
        )
        operations = []
        if request:
            try:
                operations = [
                    str(row.get("id") or row.get("name") or row.get("operation") or "")
                    for row in public_api.search_capabilities(
                        request,
                        limit=16,
                        project_root=root,
                    )
                ]
            except Exception:
                operations = []
        health_findings = []
        try:
            maintenance = public_api.maintenance_status()
            for incident in maintenance.get("recent_incidents") or []:
                if str(incident.get("status") or "open") != "open":
                    continue
                incident_context = dict(incident.get("context") or {})
                health_findings.append(
                    {
                        "root_cause": str(
                            incident.get("fingerprint")
                            or incident.get("error_type")
                            or incident.get("message")
                        ),
                        "message": str(incident.get("message") or ""),
                        "impact": str(incident_context.get("impact") or incident.get("message") or ""),
                        "repair": "Open Self Repair diagnostics to inspect a verified repair path.",
                        "severity": str(incident_context.get("severity") or "warning"),
                        "approval_required": True,
                        "rollback": "Use the repair checkpoint and validation receipt.",
                        "incident_id": str(incident.get("incident_id") or ""),
                    }
                )
        except Exception:
            health_findings = []
        connected_hosts = [str(app.id)] if app is not None and selection else []
        return public_api.project_intelligence_dashboard(
            root,
            request=request,
            context=context,
            health_findings=health_findings,
            registered_operations=[item for item in operations if item],
            connected_hosts=connected_hosts,
        )

    def _build_ophanim_workspace_tab(self):
        try:
            from tech_connector.ui.image_editor_widget import ImageEditorWidget
        except Exception as exc:
            QMessageBox.warning(self, "Ophanim unavailable", str(exc))
            return None
        return ImageEditorWidget(parent=self, session_scope="workspace")

    def _build_the_garden_workspace_tab(self):
        try:
            from tech_connector.services.project_directory_service import resolve_project_directories
            from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow
        except Exception as exc:
            QMessageBox.warning(self, "The Garden unavailable", str(exc))
            return None
        directories = resolve_project_directories(getattr(self, "settings", {}) or {})
        workspace = EngineWorkspaceWindow(directories.game_project, parent=self, embedded=True)
        workspace.garden_viewer = workspace.viewport
        workspace.viewport.invert_orbit_x = bool(self.settings.get("garden_invert_orbit_x", False))
        workspace.viewport.invert_orbit_y = bool(self.settings.get("garden_invert_orbit_y", False))
        workspace.levelChanged.connect(self._garden_level_changed)
        workspace.playRequested.connect(self.play_tc_scene_path)
        workspace.stopRequested.connect(self.stop_tc_play_in_editor)
        workspace.resetRequested.connect(self.restart_tc_play_in_editor)
        workspace.ejectRequested.connect(self.open_the_garden_workspace_tab)
        workspace.statusMessage.connect(self._show_asset_browser_status)
        self.garden_edit_mode_btn = workspace.edit_action
        self.garden_simulate_mode_btn = workspace.simulate_action
        self.garden_play_mode_btn = workspace.play_action
        self.garden_sync_status = workspace.status_label
        self.engine_workspace = workspace
        # Do not let a large saved level block the Garden tab's first visible frame.
        QTimer.singleShot(150, self._restore_last_garden_level)
        return workspace

    def _prewarm_the_garden_workspace_tab(self) -> bool:
        """Construct Garden while the startup splash still owns the screen."""
        if getattr(self, "_garden_workspace_tab", None) is not None:
            return True
        if self._find_workspace_tab("The Garden") is not None:
            return True
        workspace = self._build_the_garden_workspace_tab()
        if workspace is None:
            return False
        workspace.hide()
        self._garden_workspace_tab = workspace
        return True

    def _build_garden_workspace_tab(self):
        """Compatibility alias for extensions written before the unified Garden editor."""
        return self._build_the_garden_workspace_tab()

    def _set_garden_workspace_mode(self, mode: str) -> bool:
        selected = str(mode or "edit").casefold()
        if selected not in {"edit", "simulate", "play"}:
            raise ValueError(f"Unknown Garden workspace mode: {mode}")
        viewer = self._garden_viewer_widget()
        if viewer is None:
            return False
        if hasattr(viewer, "set_simulation_playing"):
            viewer.set_simulation_playing(selected == "simulate")
        buttons = {
            "edit": getattr(self, "garden_edit_mode_btn", None),
            "simulate": getattr(self, "garden_simulate_mode_btn", None),
            "play": getattr(self, "garden_play_mode_btn", None),
        }
        for key, button in buttons.items():
            if button is not None:
                button.setChecked(key == selected)
        badge = getattr(self, "garden_sync_status", None)
        if badge is not None:
            badge.setText({"edit": "EDITING", "simulate": "SIMULATING", "play": "LAUNCHING"}[selected])
        if selected == "play":
            if self._play_current_garden_level():
                return True
            self._set_garden_workspace_mode("edit")
            return False
        return True

    def open_editor_workspace_tab(self):
        self._ensure_visible_workspace_tab("Editor")

    def open_search_symbols_workspace_tab(self):
        self._ensure_visible_workspace_tab("Search / Symbols")

    def open_pipelines_workspace_tab(self):
        self._ensure_visible_workspace_tab("Pipelines")

    def open_the_garden_workspace_tab(self):
        """Open the sole DCC, level-authoring, asset, Play, and build workspace."""
        # Garden is a local authoring workspace and does not depend on the MCP
        # host.  Waiting for model/bridge startup here added up to 1.5 seconds
        # to every cold open and made a healthy editor look hung.  MCP-backed
        # tools become available independently after the workspace is visible.
        self._show_workspace_tab(
            "The Garden",
            "_garden_workspace_tab",
            self._build_the_garden_workspace_tab,
        )
        workspace = getattr(self, "_garden_workspace_tab", None)
        set_context = getattr(workspace, "set_authoring_context", None)
        if callable(set_context):
            set_context(getattr(workspace, "current_authoring_context", "all"))
        last_level = str(self.settings.get("last_tc_player_scene") or "")
        if self._garden_viewer_widget() is None and last_level and Path(last_level).is_file():
            self._restore_last_garden_level()

    def open_the_kingdom_workspace_tab(self):
        """Compatibility alias; Kingdom was folded into The Garden."""
        self.open_the_garden_workspace_tab()
        self._the_kingdom_workspace_tab = getattr(self, "_garden_workspace_tab", None)

    def open_ophanim_workspace_tab(self):
        self._show_workspace_tab(
            "Ophanim (Image & Texture Review Suite)",
            "_ophanim_workspace_tab",
            self._build_ophanim_workspace_tab,
        )

    def open_garden_workspace_tab(self):
        """Compatibility alias for the former DCC-only Garden entry point."""
        self.open_the_garden_workspace_tab()

    def close_workspace_tab(self, _container: DetachableTabWidget, index: int) -> None:
        tabs = getattr(self, "workspace_tabs", None)
        if tabs is None:
            return
        try:
            title = _container.tabText(index)
        except Exception:
            title = ""
        if title:
            if hasattr(self, "set_workspace_tab_visible"):
                self.set_workspace_tab_visible(title, False)
            else:
                if 0 <= index < _container.count():
                    _container.removeTab(index)
            return
        if 0 <= index < _container.count():
            _container.removeTab(index)

    def set_workspace_tab_visible(self, title, visible):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "set_tab_visible"):
            self.workspace_tabs.set_tab_visible(title, visible)
            self.update_unified_prompt_context_label()
            self.schedule_window_state_save()

    def is_workspace_tab_visible(self, title):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "is_tab_visible"):
            return self.workspace_tabs.is_tab_visible(title)
        return True

    def detach_current_workspace_tab(self):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "detach_current_tab"):
            self.workspace_tabs.detach_current_tab()
            self.update_unified_prompt_context_label()

    def anchor_current_workspace_tab_right(self):
        if not hasattr(self, "workspace_tabs") or not hasattr(self, "workspace_anchor_tabs"):
            return
        source = self.workspace_tabs
        index = source.currentIndex()
        if index < 0 or source.count() <= 1:
            return
        self.workspace_anchor_tabs.setVisible(True)
        self.workspace_anchor_tabs.move_tab_from_container(source, index)
        self._update_workspace_anchor_visibility()
        self.schedule_window_state_save()

    def close_workspace_anchor(self):
        if not hasattr(self, "workspace_tabs") or not hasattr(self, "workspace_anchor_tabs"):
            return
        while self.workspace_anchor_tabs.count():
            self.workspace_tabs.move_tab_from_container(self.workspace_anchor_tabs, 0)
        self._update_workspace_anchor_visibility()
        self.schedule_window_state_save()

    def _update_workspace_anchor_visibility(self):
        if not hasattr(self, "workspace_anchor_tabs"):
            return
        visible = self.workspace_anchor_tabs.count() > 0
        self.workspace_anchor_tabs.setVisible(visible)
        if hasattr(self, "workspace_area_splitter"):
            if visible:
                total = sum(self.workspace_area_splitter.sizes()) or 1400
                self.workspace_area_splitter.setSizes([max(650, int(total * 0.62)), max(420, int(total * 0.38))])
            else:
                self.workspace_area_splitter.setSizes([1, 0])
        self.update_unified_prompt_context_label()

    def reattach_all_workspace_tabs(self):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "reattach_all_tabs"):
            self.workspace_tabs.reattach_all_tabs()
            if hasattr(self, "workspace_anchor_tabs"):
                self.close_workspace_anchor()
            self.update_unified_prompt_context_label()
            self.schedule_window_state_save()

    def show_all_workspace_tabs(self):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "show_all_tabs"):
            self.workspace_tabs.show_all_tabs()
            self.update_unified_prompt_context_label()
            self.schedule_window_state_save()

    def on_workspace_tab_changed(self, index):
        title = self.workspace_tabs.tabText(index)
        self._active_workspace_title = title or "Chat"
        if str(title or "").strip().casefold() == "assets":
            # Allow the placeholder to paint before constructing engine-backed
            # widgets and starting the first asynchronous inventory query.
            QTimer.singleShot(0, self._ensure_assets_workspace_loaded)
        if str(title or "").strip().casefold() == "pipelines":
            QTimer.singleShot(0, self.ensure_pipeline_library_loaded)
        self.schedule_unified_prompt_context_label_update()
        self.schedule_window_state_save()

    def on_workspace_tab_activated(self, title, widget, container):
        self._active_workspace_title = title or "Chat"
        if str(title or "").strip().casefold() == "assets":
            QTimer.singleShot(0, self._ensure_assets_workspace_loaded)
        if str(title or "").strip().casefold() == "pipelines":
            QTimer.singleShot(0, self.ensure_pipeline_library_loaded)
        self.schedule_unified_prompt_context_label_update()
        self.schedule_window_state_save()

    def active_workspace_title(self):
        active = getattr(self, "_active_workspace_title", "")
        if active:
            return active
        if not hasattr(self, "workspace_tabs"):
            return "Chat"
        try:
            return self.workspace_tabs.tabText(self.workspace_tabs.currentIndex()) or "Chat"
        except Exception:
            return "Chat"
