"""Build the Kingdom level editing workspace and its controls."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)


class KingdomWorkspaceMixin:
    """Build the Kingdom level editing workspace and its controls."""

    def _build_the_kingdom_workspace_tab(self):
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(7)

        header_row = QHBoxLayout()
        header = QLabel("Play & Build  ·  The Garden")
        header.setStyleSheet("font-weight: 700; color: #e9f5ff; font-size: 15px;")
        header_row.addWidget(header)
        self.kingdom_mode_badge = QLabel("EDIT READY")
        self.kingdom_mode_badge.setStyleSheet(
            "background:#123029; color:#63f2ad; border:1px solid #246b53; "
            "border-radius:9px; padding:2px 8px; font-size:10px; font-weight:700;"
        )
        header_row.addWidget(self.kingdom_mode_badge)
        header_row.addStretch(1)
        layout.addLayout(header_row)

        subtitle = QLabel("Garden edits one level document. Play launches its saved .tcscene as an isolated runtime copy.")
        subtitle.setStyleSheet("color:#91a8ba; font-size:11px;")
        layout.addWidget(subtitle)

        action_row = QHBoxLayout()
        garden_btn = QPushButton("Edit Level in Garden")
        garden_btn.setToolTip("Open the authoritative asset and level editing viewport.")
        garden_btn.clicked.connect(self.open_garden_workspace_tab)

        sync_btn = QPushButton("Sync Changes")
        sync_btn.setToolTip("Save the Garden level and publish changed chunks to a connected playtest.")
        sync_btn.clicked.connect(self._save_and_sync_garden_level)

        play_btn = QPushButton("▶  Play Current Level")
        play_btn.setObjectName("primaryAction")
        play_btn.setToolTip("Save the Garden level and launch that exact .tcscene in Play In Editor.")
        play_btn.clicked.connect(self._play_current_garden_level)

        stop_btn = QPushButton("Stop")
        stop_btn.setToolTip("Stop an active runtime session.")
        stop_btn.clicked.connect(self.stop_tc_play_in_editor)
        stop_btn.setEnabled(False)
        self.kingdom_play_btn = play_btn
        self.kingdom_stop_btn = stop_btn

        build_player_btn = QPushButton("Package…")
        build_player_btn.setToolTip("Build a standalone runtime player from this scene.")
        build_player_btn.clicked.connect(self.build_tc_windows_player)

        engine_btn = QPushButton("Console")
        engine_btn.setToolTip("Open advanced runtime diagnostics and command controls.")
        engine_btn.clicked.connect(lambda: self._ensure_visible_workspace_tab("Editor"))

        action_row.addWidget(garden_btn)
        action_row.addWidget(sync_btn)
        action_row.addWidget(play_btn)
        action_row.addWidget(stop_btn)
        action_row.addWidget(build_player_btn)
        action_row.addWidget(engine_btn)
        action_row.addStretch(1)
        layout.addLayout(action_row)

        self.kingdom_level_label = QLabel("Level: No Garden level connected")
        self.kingdom_level_label.setStyleSheet(
            "background:#0b141d; color:#b9d6e8; border:1px solid #1d3242; border-radius:4px; padding:6px 9px;"
        )
        layout.addWidget(self.kingdom_level_label)

        workspace = QSplitter(Qt.Horizontal, container)
        workspace.setChildrenCollapsible(False)

        hierarchy_panel = QFrame(workspace)
        hierarchy_layout = QVBoxLayout(hierarchy_panel)
        hierarchy_layout.setContentsMargins(7, 7, 7, 7)
        hierarchy_layout.addWidget(QLabel("WORLD OUTLINER"))
        self.kingdom_world_outliner = QTreeWidget(hierarchy_panel)
        self.kingdom_world_outliner.setHeaderLabels(["Actor", "Type", "State"])
        self.kingdom_world_outliner.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.kingdom_world_outliner.setContextMenuPolicy(Qt.CustomContextMenu)
        self.kingdom_world_outliner.customContextMenuRequested.connect(self._show_kingdom_outliner_context_menu)
        self.kingdom_world_outliner.setAccessibleName("Garden level world outliner")
        self.kingdom_world_outliner.setAccessibleDescription(
            "Actors in the level document shared with Garden. Select an actor to inspect and edit it."
        )
        self.kingdom_world_outliner.setMinimumWidth(210)
        hierarchy_layout.addWidget(self.kingdom_world_outliner, 1)
        workspace.addWidget(hierarchy_panel)

        viewport_panel = QFrame(workspace)
        viewport_panel.setObjectName("kingdomViewportPanel")
        viewport_layout = QVBoxLayout(viewport_panel)
        viewport_layout.setContentsMargins(0, 0, 0, 0)
        viewport_toolbar_widget = QWidget(viewport_panel)
        viewport_toolbar = QHBoxLayout(viewport_toolbar_widget)
        viewport_toolbar.setContentsMargins(8, 5, 8, 5)
        viewport_toolbar.addWidget(QLabel("LEVEL VIEWPORT"))

        for label, action, tooltip in (
            ("Undo", "undo", "Undo the last shared level edit (Ctrl+Z)."),
            ("Redo", "redo", "Redo the last shared level edit (Ctrl+Y)."),
        ):
            button = QPushButton(label, viewport_panel)
            button.setToolTip(tooltip)
            button.clicked.connect(lambda _checked=False, value=action: self._run_kingdom_editor_action(value))
            viewport_toolbar.addWidget(button)

        self.kingdom_editor_mode_buttons = {}
        for label, mode, shortcut in (
            ("Select", "select", "Q"), ("Move", "translate", "W"),
            ("Rotate", "rotate", "E"), ("Scale", "scale", "R"),
        ):
            button = QPushButton(label, viewport_panel)
            button.setCheckable(True)
            button.setToolTip(f"{label} actors directly in this viewport ({shortcut}).")
            button.clicked.connect(lambda _checked=False, value=mode: self._set_kingdom_editor_mode(value))
            self.kingdom_editor_mode_buttons[mode] = button
            viewport_toolbar.addWidget(button)
        self.kingdom_editor_mode_buttons["select"].setChecked(True)

        self.kingdom_editor_axis_buttons = {}
        for axis in ("X", "Y", "Z"):
            button = QPushButton(axis, viewport_panel)
            button.setCheckable(True)
            button.setFixedWidth(28)
            button.setToolTip(f"Constrain the active transform to world {axis} ({axis}).")
            button.clicked.connect(
                lambda checked=False, value=axis.lower(): self._set_kingdom_editor_axis(value if checked else "")
            )
            self.kingdom_editor_axis_buttons[axis.lower()] = button
            viewport_toolbar.addWidget(button)

        self.kingdom_orientation_combo = QComboBox(viewport_panel)
        self.kingdom_orientation_combo.setToolTip("Transform in world or selected-actor local coordinates.")
        self.kingdom_orientation_combo.addItem("World", "world")
        self.kingdom_orientation_combo.addItem("Local", "local")
        self.kingdom_orientation_combo.addItem("Parent", "parent")
        self.kingdom_orientation_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_editor_orientation(
                str(self.kingdom_orientation_combo.currentData() or "world")
            )
        )
        viewport_toolbar.addWidget(self.kingdom_orientation_combo)

        self.kingdom_pivot_combo = QComboBox(viewport_panel)
        self.kingdom_pivot_combo.setToolTip("Choose the pivot used by the Garden transform gizmo.")
        for label, value in (("Pivot: Object", "object"), ("Pivot: Selection", "selection"), ("Pivot: World", "world"), ("Pivot: Custom", "custom")):
            self.kingdom_pivot_combo.addItem(label, value)
        self.kingdom_pivot_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_editor_pivot(str(self.kingdom_pivot_combo.currentData() or "object"))
        )
        viewport_toolbar.addWidget(self.kingdom_pivot_combo)
        center_pivot_btn = QPushButton("Center Pivot", viewport_panel)
        center_pivot_btn.setToolTip("Move the custom pivot to the selected actor or selection center.")
        center_pivot_btn.clicked.connect(self._center_kingdom_editor_pivot)
        viewport_toolbar.addWidget(center_pivot_btn)

        self.kingdom_snap_target_combo = QComboBox(viewport_panel)
        self.kingdom_snap_target_combo.setToolTip("Snap transforms by increment, grid position, scene vertex, or rendered surface.")
        for label, value in (("Increment", "increment"), ("Grid", "grid"), ("Vertex", "vertex"), ("Surface", "surface")):
            self.kingdom_snap_target_combo.addItem(label, value)
        self.kingdom_snap_target_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_editor_snap_target(
                str(self.kingdom_snap_target_combo.currentData() or "increment")
            )
        )
        viewport_toolbar.addWidget(self.kingdom_snap_target_combo)

        self.kingdom_snap_combo = QComboBox(viewport_panel)
        self.kingdom_snap_combo.setToolTip("Snap move/rotation units and scale percentages.")
        for label, increment in (("Snap Off", 0.0), ("Snap 1", 1.0), ("Snap 5", 5.0), ("Snap 10", 10.0), ("Snap 50", 50.0)):
            self.kingdom_snap_combo.addItem(label, increment)
        self.kingdom_snap_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_editor_snap(
                float(self.kingdom_snap_combo.currentData() or 0.0)
            )
        )
        viewport_toolbar.addWidget(self.kingdom_snap_combo)

        duplicate_btn = QPushButton("Duplicate", viewport_panel)
        duplicate_btn.setToolTip("Duplicate the selected actor (Ctrl+D).")
        duplicate_btn.clicked.connect(lambda: self._run_kingdom_editor_action("duplicate"))
        viewport_toolbar.addWidget(duplicate_btn)
        delete_btn = QPushButton("Delete", viewport_panel)
        delete_btn.setToolTip("Delete the selected actor; Undo restores it (Delete).")
        delete_btn.clicked.connect(lambda: self._run_kingdom_editor_action("delete"))
        viewport_toolbar.addWidget(delete_btn)

        from tech_connector.game_engine.rendering.lighting_profile_service import lighting_profile_groups

        viewport_toolbar.addWidget(QLabel("Lighting:"))
        self.kingdom_lighting_combo = QComboBox(viewport_panel)
        self.kingdom_lighting_combo.setAccessibleName("Garden lighting profile")
        for category, profiles in lighting_profile_groups():
            for profile in profiles:
                self.kingdom_lighting_combo.addItem(
                    f"{category} — {profile.display_name}", profile.profile_id
                )
                self.kingdom_lighting_combo.setItemData(
                    self.kingdom_lighting_combo.count() - 1, profile.description, Qt.ToolTipRole
                )
        self._kingdom_lighting_profile = str(
            self.settings.get("kingdom_lighting_profile") or "daylight"
        )
        selected_profile = self.kingdom_lighting_combo.findData(self._kingdom_lighting_profile)
        self.kingdom_lighting_combo.setCurrentIndex(max(0, selected_profile))
        self._kingdom_lighting_display_name = self.kingdom_lighting_combo.currentText().split(" — ", 1)[-1]
        self.kingdom_lighting_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_lighting_profile(
                str(self.kingdom_lighting_combo.currentData() or "daylight")
            )
        )
        viewport_toolbar.addWidget(self.kingdom_lighting_combo)

        self.kingdom_view_mode_combo = QComboBox(viewport_panel)
        self.kingdom_view_mode_combo.setAccessibleName("Garden viewport shading mode")
        for label, mode in (("Lit", "lit"), ("Unlit", "unlit"), ("Lighting Only", "lighting_only")):
            self.kingdom_view_mode_combo.addItem(label, mode)
        saved_view_mode = str(self.settings.get("kingdom_view_mode") or "lit")
        if saved_view_mode not in {"lit", "unlit", "lighting_only"}:
            saved_view_mode = "lit"
        self.kingdom_view_mode_combo.setCurrentIndex(
            max(0, self.kingdom_view_mode_combo.findData(saved_view_mode))
        )
        self.kingdom_view_mode_combo.setToolTip("Change the editor visualization without modifying the level.")
        self.kingdom_view_mode_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_view_mode(
                str(self.kingdom_view_mode_combo.currentData() or "lit")
            )
        )
        viewport_toolbar.addWidget(self.kingdom_view_mode_combo)

        self.kingdom_exposure_combo = QComboBox(viewport_panel)
        self.kingdom_exposure_combo.setAccessibleName("Garden viewport exposure")
        for label, multiplier in (("½×", 0.5), ("1×", 1.0), ("1½×", 1.5), ("2×", 2.0)):
            self.kingdom_exposure_combo.addItem(f"Exposure {label}", multiplier)
        saved_exposure = float(self.settings.get("kingdom_viewport_exposure", 1.0) or 1.0)
        exposure_index = self.kingdom_exposure_combo.findData(saved_exposure)
        self.kingdom_exposure_combo.setCurrentIndex(exposure_index if exposure_index >= 0 else 1)
        self.kingdom_exposure_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_viewport_exposure(
                float(self.kingdom_exposure_combo.currentData() or 1.0)
            )
        )
        viewport_toolbar.addWidget(self.kingdom_exposure_combo)

        self.kingdom_grid_toggle = QCheckBox("Grid", viewport_panel)
        self.kingdom_grid_toggle.setChecked(bool(self.settings.get("kingdom_show_grid", True)))
        self.kingdom_grid_toggle.toggled.connect(self._set_kingdom_grid_visible)
        viewport_toolbar.addWidget(self.kingdom_grid_toggle)

        frame_level_btn = QPushButton("Frame", viewport_panel)
        frame_level_btn.setToolTip("Frame the complete level in the runtime camera.")
        frame_level_btn.clicked.connect(self._frame_kingdom_level)
        viewport_toolbar.addWidget(frame_level_btn)
        viewport_toolbar.addStretch(1)
        self.kingdom_viewport_status = QLabel("Waiting for a Garden level")
        self.kingdom_viewport_status.setStyleSheet("color:#7fd7ff; font-size:10px;")
        viewport_toolbar.addWidget(self.kingdom_viewport_status)
        viewport_toolbar_widget.setMinimumWidth(viewport_toolbar.sizeHint().width())
        viewport_toolbar_widget.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
        viewport_toolbar_scroll = QScrollArea(viewport_panel)
        viewport_toolbar_scroll.setWidgetResizable(True)
        viewport_toolbar_scroll.setFrameShape(QFrame.NoFrame)
        viewport_toolbar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        viewport_toolbar_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        viewport_toolbar_scroll.setFixedHeight(42)
        viewport_toolbar_scroll.setWidget(viewport_toolbar_widget)
        viewport_layout.addWidget(viewport_toolbar_scroll)
        try:
            from tech_connector.ui.three_d_gpu_viewport import ThreeDGpuViewport

            self.kingdom_runtime_viewport = ThreeDGpuViewport(viewport_panel)
            self.kingdom_runtime_viewport.setAccessibleName("Garden editable level viewport")
            self.kingdom_runtime_viewport.setAccessibleDescription(
                "Editable rendered view of the authoritative level shared with Garden. Alt-left or right drag orbits, middle drag pans, and the wheel zooms."
            )
            self.kingdom_runtime_viewport.setMinimumSize(440, 300)
            self.kingdom_runtime_viewport.set_lighting_profile(
                self._kingdom_lighting_profile
            )
            self.kingdom_runtime_viewport.set_viewport_mode(saved_view_mode)
            self.kingdom_runtime_viewport.set_viewport_exposure(saved_exposure)
            self.kingdom_runtime_viewport.set_grid_visible(self.kingdom_grid_toggle.isChecked())
            self.kingdom_runtime_viewport.set_editor_mode("select")
            self.kingdom_runtime_viewport.editor_selection_requested.connect(self._select_kingdom_actor)
            self.kingdom_runtime_viewport.editor_multi_selection_requested.connect(self._select_kingdom_actors)
            self.kingdom_runtime_viewport.editor_transform_requested.connect(self._apply_kingdom_viewport_transform)
            self.kingdom_runtime_viewport.editor_action_requested.connect(self._run_kingdom_editor_action)
            backend_failed = getattr(self.kingdom_runtime_viewport, "backend_failed", None)
            if backend_failed is not None and hasattr(backend_failed, "connect"):
                backend_failed.connect(self._show_kingdom_preview_failure)
            last_error = str(getattr(self.kingdom_runtime_viewport, "last_error", "") or "")
            if last_error:
                self._show_kingdom_preview_failure(last_error)
            viewport_layout.addWidget(self.kingdom_runtime_viewport, 1)
        except Exception as exc:
            self.kingdom_runtime_viewport = None
            unavailable = QLabel(
                "Runtime preview is unavailable on this graphics backend.\n"
                "Level editing remains available in Garden.\n\n" + str(exc)
            )
            unavailable.setAlignment(Qt.AlignCenter)
            unavailable.setStyleSheet("background:#05090d; color:#8fa5b5; padding:24px;")
            viewport_layout.addWidget(unavailable, 1)
        workspace.addWidget(viewport_panel)

        details_panel = QFrame(workspace)
        details_layout = QVBoxLayout(details_panel)
        details_layout.setContentsMargins(8, 7, 8, 7)
        details_layout.addWidget(QLabel("DETAILS · SHARED WITH GARDEN"))
        self.kingdom_details_title = QLabel("Nothing selected")
        self.kingdom_details_title.setStyleSheet("color:#e7f6ff; font-weight:700; font-size:13px;")
        details_layout.addWidget(self.kingdom_details_title)
        self.kingdom_details_body = QLabel(
            "Select an actor in the Outliner or viewport. Transform and component edits update the same level document used by Garden."
        )
        self.kingdom_details_body.setWordWrap(True)
        self.kingdom_details_body.setStyleSheet("color:#91a8ba;")
        details_layout.addWidget(self.kingdom_details_body)
        try:
            from tech_connector.ui.game_engine.engine_workspace import ActorDetailsPanel
            self.kingdom_actor_details = ActorDetailsPanel(self._garden_viewer_widget(), details_panel)
            self.kingdom_actor_details.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            details_scroll = QScrollArea(details_panel)
            details_scroll.setWidgetResizable(True)
            details_scroll.setFrameShape(QFrame.NoFrame)
            details_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            details_scroll.setWidget(self.kingdom_actor_details)
            details_layout.addWidget(details_scroll, 1)
            self.kingdom_actor_details.apply_button.clicked.connect(
                lambda: QTimer.singleShot(0, self._sync_kingdom_preview_from_garden)
            )
        except Exception:
            self.kingdom_actor_details = None
            details_layout.addStretch(1)
        details_panel.setMinimumWidth(220)
        workspace.addWidget(details_panel)
        workspace.setStretchFactor(0, 0)
        workspace.setStretchFactor(1, 1)
        workspace.setStretchFactor(2, 0)
        workspace.setSizes([230, 900, 260])
        layout.addWidget(workspace, 1)

        def _inspect_runtime_actor():
            item = self.kingdom_world_outliner.currentItem()
            if item is None:
                return
            actor_ids = [
                str(selected.data(0, Qt.UserRole) or "")
                for selected in self.kingdom_world_outliner.selectedItems()
                if str(selected.data(0, Qt.UserRole) or "")
            ]
            viewer = self._garden_viewer_widget()
            setter = getattr(viewer, "set_selected_level_actor_ids", None)
            if actor_ids and callable(setter):
                primary_id = str(item.data(0, Qt.UserRole) or actor_ids[-1])
                setter(actor_ids, primary_id=primary_id)
                preview_selection = getattr(getattr(self, "kingdom_runtime_viewport", None), "set_editor_selection", None)
                if callable(preview_selection):
                    preview_selection(primary_id, actor_ids)
            self.kingdom_details_title.setText(item.text(0))
            self.kingdom_details_body.setText(
                f"Type: {item.text(1) or 'Scene object'}\n\n"
                "Authoring source: Garden level document\n"
                "Play source: isolated saved runtime snapshot"
            )
            inspector = getattr(self, "kingdom_actor_details", None)
            if inspector is not None:
                inspector.request_refresh()
            self._update_kingdom_editor_spatial_context()

        self.kingdom_world_outliner.itemSelectionChanged.connect(_inspect_runtime_actor)

        advanced_toggle = QPushButton("Advanced Runtime Commands  ›")
        advanced_toggle.setCheckable(True)
        advanced_toggle.setToolTip("Show the low-level command field. Most users do not need this.")
        layout.addWidget(advanced_toggle)
        advanced_panel = QWidget(container)
        advanced_layout = QVBoxLayout(advanced_panel)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        command_row = QHBoxLayout()
        command_label = QLabel("Runtime Command:")
        command_row.addWidget(command_label)
        command = QLineEdit()
        command.setPlaceholderText("engine.create_game_experience('my_world', ['realistic_simulation'])")
        command_row.addWidget(command, 1)
        run_btn = QPushButton("Run")
        run_btn.setToolTip("Execute a runtime command in the shared editor engine console context.")

        def _run_command():
            text = command.text().strip()
            if not text:
                return
            editor_input = getattr(self, "engine_console_input", None)
            if editor_input is not None:
                editor_input.setPlainText(text)
            self.execute_engine_console()

        run_btn.clicked.connect(_run_command)
        command_row.addWidget(run_btn)
        advanced_layout.addLayout(command_row)

        hint = QLabel("Output is shown in the shared Engine Console panel on the Editor tab.")
        hint.setStyleSheet("color: #84b5ff; font-size: 11px;")
        advanced_layout.addWidget(hint)
        advanced_panel.setVisible(False)
        advanced_toggle.toggled.connect(advanced_panel.setVisible)
        advanced_toggle.toggled.connect(
            lambda checked: advanced_toggle.setText("Advanced Runtime Commands  ⌄" if checked else "Advanced Runtime Commands  ›")
        )
        layout.addWidget(advanced_panel)
        self._update_kingdom_level_context()
        self._kingdom_last_editor_revision = -1
        self.kingdom_editor_sync_timer = QTimer(container)
        self.kingdom_editor_sync_timer.setInterval(160)
        self.kingdom_editor_sync_timer.timeout.connect(self._sync_kingdom_editor_if_changed)
        self.kingdom_editor_sync_timer.start()
        QTimer.singleShot(0, self._sync_kingdom_preview_from_garden)
        return container
