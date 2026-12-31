"""Dockable game-engine workspace built around the authoritative Garden viewport."""

from __future__ import annotations

import copy
import json
import math
import os
import time
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QByteArray, QEvent, QPoint, QUrl, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDockWidget, QDoubleSpinBox, QFileDialog, QFormLayout,
    QColorDialog, QDialog, QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLayout, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMenu, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QToolBar, QToolButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from tech_connector.game_engine.assets import AssetDatabase, AssetTypeRegistry, PrefabService, builtin_asset_type_registry
from tech_connector.game_engine.assets.sequence_asset_service import SequenceAssetService
from tech_connector.game_engine.runtime.level_sequence_runtime_service import LevelSequenceRuntimeDirector, SequenceRuntimeCommand
from tech_connector.game_engine.rendering.lighting_profile_service import (
    lighting_at_hour, lighting_profile_groups, resolve_sky_customization,
)
from tech_connector.game_engine.integration.editor_navigation_request_service import EditorNavigationRequestService
from tech_connector.ui.game_engine.asset_browser import AssetBrowserWidget, TC_ASSET_MIME_TYPE
from tech_connector.ui.game_engine.asset_picker import AssetPickerDialog
from tech_connector.ui.game_engine.animation_physics_qualification_dialog import AnimationPhysicsQualificationDialog
from tech_connector.ui.game_engine.asset_insights import AssetAuditDashboard, AssetDependencyExplorer
from tech_connector.ui.game_engine.editor_state import EngineEditorState
from tech_connector.ui.game_engine.game_camera_preview import GameCameraPreview, _revision
from tech_connector.game_engine.runtime.player_renderer import DEFAULT_RENDERER, PLAYER_RENDERERS
from tech_connector.ui.game_engine.live_game_viewport import LiveGameViewport
from tech_connector.ui.game_engine.game_home import GardenGameHome
from tech_connector.ui.game_engine.render_look_panel import RenderLookPanel
from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor
from tech_connector.ui.game_engine.sequence_editor import SequenceEditorWidget
from tech_connector.ui.game_engine.production_tools import BuildDeployPanel, EngineConsolePanel, LaunchReadinessPanel, RuntimeProfilerPanel
from tech_connector.ui.game_engine.recovery_center import EngineRecoveryCenter
from tech_connector.ui.game_engine.task_center import EngineTaskCenter
from tech_connector.ui.game_engine.world_production_panel import WorldProductionPanel


PLACEABLE_TYPES = frozenset({
    "tc.static_mesh", "tc.skeletal_mesh", "tc.prefab", "tc.effect_system",
    "tc.simulation_profile", "tc.audio_clip", "tc.sound_cue", "tc.behavior",
    "tc.gameplay_graph", "tc.light", "tc.camera",
})

ASSET_REFERENCE_TYPES = {
    "mesh_asset_id": ("tc.static_mesh", "tc.skeletal_mesh"),
    "skeleton_asset_id": ("tc.skeleton",),
    "audio_asset_id": ("tc.audio_clip", "tc.sound_cue"),
    "behavior_asset_id": ("tc.behavior", "tc.gameplay_graph"),
    "material_asset_id": ("tc.material", "tc.material_instance"),
}

GARDEN_FEATURE_CAPABILITIES = {
    "scene_sources": (
        "show_import_scene_dialog",
        "discover_importable_dcc_scene_sources",
        "convert_scene_file_to_tc_dialog",
    ),
    "outliner_and_selection": ("refresh_scene_outliner", "focus_selected_scene_element"),
    "transform_authoring": ("configure_transform_snapping", "commit_selected_proxy_transform", "commit_instance_transform_channels"),
    "viewport_display": ("set_viewport_display_preset", "toggle_texture_display"),
    "animation": ("on_timeline_frame_changed", "start_timeline_cache", "prompt_create_animation_take"),
    "camera_and_shots": ("save_camera_bookmark", "capture_current_shot_take_profile", "set_drive_dcc_camera_enabled"),
    "markup": ("toggle_syncsketch_markup_mode",),
    "materials_and_textures": ("bind_texture_to_selected_proxy", "bake_and_sync_textures"),
    "effects": (
        "preview_effect_asset", "configure_simulation_playback", "set_simulation_playing",
        "step_simulation", "reset_simulation", "start_simulation_cache_capture",
        "stop_simulation_cache_capture",
    ),
    "dcc_conversion": ("promote_selected_dcc_object_to_tc_asset", "convert_loaded_dcc_scene_to_tc"),
    "level_and_runtime": ("place_asset_from_browser", "create_level_actor", "save_federated_scene_dialog"),
}


class _AssetReferencePropertyTree(QTreeWidget):
    """Accept compatible Content Browser assets directly on reference rows."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent); self.setAcceptDrops(True); self.setDragDropMode(QAbstractItemView.DropOnly)

    @staticmethod
    def accepts_asset_payload(item: QTreeWidgetItem | None, payload: dict[str, Any]) -> bool:
        if item is None: return False
        key = str(item.data(0, Qt.UserRole) or ""); allowed = ASSET_REFERENCE_TYPES.get(key, ())
        return bool(allowed and str(payload.get("type_id") or "") in allowed and str(payload.get("asset_id") or ""))

    @classmethod
    def apply_asset_payload(cls, item: QTreeWidgetItem | None, payload: dict[str, Any]) -> bool:
        if not cls.accepts_asset_payload(item, payload): return False
        item.setText(1, str(payload["asset_id"])); return True

    @staticmethod
    def _payload(event) -> dict[str, Any]:
        if not event.mimeData().hasFormat(TC_ASSET_MIME_TYPE): return {}
        try: return dict(json.loads(bytes(event.mimeData().data(TC_ASSET_MIME_TYPE)).decode("utf-8")))
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError): return {}

    def dragEnterEvent(self, event) -> None:
        event.acceptProposedAction() if self._payload(event) else event.ignore()

    def dragMoveEvent(self, event) -> None:
        item = self.itemAt(event.position().toPoint())
        event.acceptProposedAction() if self.accepts_asset_payload(item, self._payload(event)) else event.ignore()

    def dropEvent(self, event) -> None:
        if self.apply_asset_payload(self.itemAt(event.position().toPoint()), self._payload(event)): event.acceptProposedAction()
        else: event.ignore()


class EngineCommandPalette(QDialog):
    """Search live Garden menu and toolbar commands without duplicating their handlers."""

    commandTriggered = Signal(str)

    def __init__(
        self, action_provider: Callable[[], list[tuple[str, str, QAction]]], parent=None,
        *, unavailable_reason: Callable[[QAction], str] | None = None,
    ) -> None:
        super().__init__(parent)
        self._action_provider = action_provider
        self._unavailable_reason = unavailable_reason
        self._visible_actions: list[QAction] = []
        self._suggested: tuple[QAction, ...] = ()
        self.setWindowTitle("Engine Commands")
        self.setModal(False)
        self.resize(620, 430)
        root = QVBoxLayout(self)
        title = QLabel("Find a tool", self)
        title.setStyleSheet("font-size:16px; font-weight:700;")
        root.addWidget(title)
        self.search_edit = QLineEdit(self)
        self.search_edit.setAccessibleName("Search engine commands")
        self.search_edit.setPlaceholderText("Type an action, tool, window, or shortcut…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._reload)
        self.search_edit.returnPressed.connect(self.activate_current)
        self.search_edit.installEventFilter(self)
        root.addWidget(self.search_edit)
        self.level_hint = QLabel(self)
        self.level_hint.setWordWrap(True)
        self.level_hint.setTextFormat(Qt.PlainText)
        self.level_hint.setStyleSheet("color:#a9e8ff; background:#142638; padding:9px; border-radius:5px;")
        self.level_hint.hide()
        root.addWidget(self.level_hint)
        self.command_list = QListWidget(self)
        self.command_list.setAccessibleName("Matching engine commands")
        self.command_list.setSpacing(2)
        self.command_list.setWordWrap(True)
        self.command_list.itemActivated.connect(lambda _item: self.activate_current())
        root.addWidget(self.command_list, 1)
        self.hint_label = QLabel("Enter runs the selected command  •  Esc closes", self)
        self.hint_label.setTextFormat(Qt.PlainText)
        self.hint_label.setWordWrap(True)
        self.hint_label.setAccessibleName("Selected command and availability")
        root.addWidget(self.hint_label)
        self._action_watch = None
        self.command_list.currentRowChanged.connect(self._watch_selection)

    def _watch_selection(self, row: int) -> None:
        if self._action_watch is not None:
            self.disconnect(self._action_watch)
            self._action_watch = None
        if 0 <= row < len(self._visible_actions):
            try:
                self._action_watch = self._visible_actions[row].changed.connect(self._update_hint)
            except RuntimeError:
                pass  # _update_hint also covers an action removed by a dynamic menu.
            self._update_hint()

    def hideEvent(self, event) -> None:
        self._watch_selection(-1)
        super().hideEvent(event)

    def eventFilter(self, watched, event) -> bool:
        if (watched is self.search_edit and event.type() == QEvent.KeyPress
                and event.key() in (Qt.Key_Up, Qt.Key_Down) and not event.modifiers()):
            row = self.command_list.currentRow() + (1 if event.key() == Qt.Key_Down else -1)
            if 0 <= row < self.command_list.count():
                self.command_list.setCurrentRow(row)
            return True
        return super().eventFilter(watched, event)

    def show_palette(self, *, suggested: tuple[QAction, ...] = (), guidance: str = "") -> None:
        self._suggested = suggested
        self.level_hint.setText(guidance)
        if self.search_edit.text():
            self.search_edit.clear()  # textChanged refreshes the list.
        else:
            self._reload("")
        self.show()
        self.raise_()
        self.activateWindow()
        self.search_edit.setFocus(Qt.ShortcutFocusReason)

    def _reload(self, query: str) -> None:
        query = query.strip().casefold()
        words = query.split()
        self.level_hint.setVisible(not words and bool(self.level_hint.text()))
        rank = {action: index for index, action in enumerate(self._suggested)} if not words else {}
        matches = []
        for category, label, action in self._action_provider():
            try:
                if not action.isVisible():
                    continue
                shortcuts = action.shortcuts()
                native = [key.toString(QKeySequence.NativeText) for key in shortcuts]
                portable = [key.toString(QKeySequence.PortableText) for key in shortcuts]
            except RuntimeError:
                continue  # A dynamic menu may have just replaced this action.
            keywords = str(action.property("searchTerms") or "")
            haystack = " ".join([label, category, keywords, *native, *portable]).casefold()
            if not all(word in haystack for word in words):
                continue
            folded = label.casefold()
            exact = any(query == key.casefold() for key in native + portable)
            if not words:
                # In an empty search show useful actions before context-free
                # values such as a bookmark number or snap increment.
                score = rank.get(action, len(rank) + int(folded[0].isdigit()))
            else:
                score = 0 if exact else 1 if folded.startswith(query) else 2 if folded.startswith(words[0]) else 3
            matches.append((score, folded, category, action, label, ", ".join(native)))
        matches.sort(key=lambda row: (row[0], row[1], row[2].casefold()))
        self.command_list.clear()
        self._visible_actions = []
        for _score, _folded, category, action, label, shortcut in matches:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, category)
            detail = action.statusTip() if action in rank else ""
            suffix = f"\n{detail}" if detail else f"     ·     {category}"
            item.setData(Qt.UserRole + 1, suffix)
            item.setText(label + (f"    {shortcut}" if shortcut else "") + suffix)
            if not action.isEnabled():
                item.setText(item.text() + "    (unavailable)")
            item.setToolTip(category)
            item.setData(Qt.AccessibleDescriptionRole, category)
            self.command_list.addItem(item)
            self._visible_actions.append(action)
        if matches:
            self.command_list.setCurrentRow(0)
        else:
            self.hint_label.setText("No matching commands. Try a menu name or shortcut, or use Ctrl+P for assets.")

    def _update_hint(self) -> bool:
        """Recheck the selected action before dispatch, including changes since the search."""
        row = self.command_list.currentRow()
        if not 0 <= row < len(self._visible_actions):
            return False
        item = self.command_list.item(row)
        action = self._visible_actions[row]
        category = item.data(Qt.UserRole)
        try:
            if not action.isVisible():
                reason = "This command is no longer visible. Search again."
            else:
                reason = self._unavailable_reason(action) if self._unavailable_reason else ""
                if not reason and not action.isEnabled():
                    reason = action.statusTip() or "Check the current selection and editor mode."
                parts = [action.text().replace("&", ""), ", ".join(
                    key.toString(QKeySequence.NativeText) for key in action.shortcuts()
                )]
                if reason:
                    parts.append("(unavailable)")
                item.setText("    ".join(part for part in parts if part) + item.data(Qt.UserRole + 1))
        except RuntimeError:
            reason = "The menu changed. Search again for this command."
        hint = f"Unavailable. {reason}" if reason else "Enter to run or double-click  •  ↑ ↓ to select  •  Esc to close"
        description = f"{category}  •  {hint}"
        self.hint_label.setText(description)
        item.setToolTip(description)
        item.setData(Qt.AccessibleDescriptionRole, description)
        return not reason

    def activate_current(self) -> bool:
        row = self.command_list.currentRow()
        if not self._update_hint():
            return False
        action = self._visible_actions[row]
        label = action.text().replace("&", "")
        self.accept()
        action.trigger()
        self.commandTriggered.emit(label)
        return True


class WorldSettingsPanel(QWidget):
    changed = Signal()

    def __init__(self, project_root: str | Path | None = None, database: AssetDatabase | None = None, parent=None) -> None:
        super().__init__(parent)
        self.project_root = Path(project_root).resolve() if project_root else Path.cwd()
        self.database = database
        self._loading = False
        root = QVBoxLayout(self)
        self.look = RenderLookPanel(self)
        self.preview_camera = QPushButton("Preview game camera", self)
        self.preview_camera.setToolTip(
            "See the Windows player's game camera, including unsaved edits. Lighting updates live when the "
            "play renderer is active. Otherwise, use Refresh for another still."
        )
        root.addWidget(self.preview_camera)
        root.addWidget(self.look)

        world = QGroupBox("World and gameplay", self)
        form = QFormLayout(world)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.gravity_x = self._number(-100000, 100000, 0); self.gravity_y = self._number(-100000, 100000, -980); self.gravity_z = self._number(-100000, 100000, 0)
        for axis, field in zip("XYZ", (self.gravity_x, self.gravity_y, self.gravity_z)):
            form.addRow(f"Gravity {axis}", field)
        self.game_ruleset = QLineEdit(self)
        self.navigation = QCheckBox("Enable navigation", self)
        self.navigation.setChecked(True)
        self.streaming = QComboBox(self)
        self.streaming.addItems(["world_partition", "sublevels", "disabled"])
        form.addRow("Default game ruleset", self._asset_reference_row(self.game_ruleset, ("tc.game_ruleset",), "Choose Game Ruleset"))
        form.addRow("Level streaming", self.streaming)
        form.addRow(self.navigation)

        sky_group = QGroupBox("Sky and sunlight", self)
        sky_form = QFormLayout(sky_group)
        sky_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.skybox = QLineEdit(self)
        self.skybox.setPlaceholderText("2:1 panorama or leave empty for procedural sky")
        self.skybox.setToolTip("Choose a panoramic PNG or JPEG. Tune look lets you rotate it or use it for lighting only.")
        self.time_of_day = self._number(0, 24, 12)
        self.exposure = self._number(-20, 20, 1)
        preset_row = QWidget(sky_group); preset_layout = QHBoxLayout(preset_row); preset_layout.setContentsMargins(0, 0, 0, 0)
        self.sky_preset = QComboBox(preset_row)
        self.sky_preset.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.sky_preset.setMinimumContentsLength(9)
        for category, profiles in lighting_profile_groups():
            for profile in profiles:
                self.sky_preset.addItem(f"{category} — {profile.display_name}", profile.profile_id)
                self.sky_preset.setItemData(self.sky_preset.count() - 1, profile.description, Qt.ToolTipRole)
        self.reset_sky = QPushButton("Reset", preset_row); self.reset_sky.setToolTip("Replace the custom sky values below with this preset")
        preset_layout.addWidget(self.sky_preset, 1); preset_layout.addWidget(self.reset_sky); sky_form.addRow("Sky preset", preset_row)
        sky_form.addRow("Exposure", self.exposure)
        time_row = QHBoxLayout()
        self.time_of_day.setSuffix(" h")
        self.time_of_day.setSingleStep(0.5)
        self.time_of_day.setAccessibleName("Time of day")
        time_row.addWidget(self.time_of_day, 1)
        self.apply_hour = QPushButton("Set light", self)
        self.apply_hour.setToolTip("Set the sky colors and sun from this hour. Keeps weather, exposure and cloud settings.")
        self.apply_hour.clicked.connect(self._light_from_time)
        time_row.addWidget(self.apply_hour)
        sky_form.addRow("Time of day", time_row)
        sky_form.addRow("Sky texture (optional)", self._asset_reference_row(self.skybox, ("tc.texture",), "Choose Environment Texture"))
        self.realistic_sky = QCheckBox("Sun disk and clouds", sky_group); self.realistic_sky.setChecked(True); sky_form.addRow("Realistic sky", self.realistic_sky)
        color_row = QWidget(sky_group); color_layout = QGridLayout(color_row); color_layout.setContentsMargins(0, 0, 0, 0)
        self.sky_color = self._color_button("Zenith", (0.08, 0.18, 0.42)); self.horizon_color = self._color_button("Horizon", (0.47, 0.50, 0.60)); self.ground_color = self._color_button("Ground", (0.025, 0.035, 0.045)); self.sun_color = self._color_button("Sun", (1.0, 0.95, 0.86))
        for index, button in enumerate((self.sky_color, self.horizon_color, self.ground_color, self.sun_color)):
            color_layout.addWidget(button, index // 2, index % 2)
        sky_form.addRow("Colors", color_row)
        self.atmosphere_density = self._number(0.0, 4.0, 1.0); self.atmospheric_haze = self._number(0.0, 4.0, 0.75); self.horizon_falloff = self._number(0.1, 12.0, 4.0)
        self.cloud_coverage = self._number(0.0, 1.0, 0.42); self.cloud_density = self._number(0.0, 2.0, 0.72); self.cloud_scale = self._number(0.1, 8.0, 1.35); self.cloud_speed = self._number(0.0, 1.0, 0.018)
        self.sun_elevation = self._number(-90.0, 90.0, 62.0); self.sun_azimuth = self._number(-180.0, 180.0, 34.0); self.sun_intensity = self._number(0.0, 20.0, 4.2); self.sun_size = self._number(0.01, 10.0, 0.266)
        sky_form.addRow("Atmosphere", self.atmosphere_density); sky_form.addRow("Haze", self.atmospheric_haze); sky_form.addRow("Horizon softness", self.horizon_falloff)
        sky_form.addRow("Cloud coverage", self.cloud_coverage); sky_form.addRow("Cloud thickness", self.cloud_density); sky_form.addRow("Cloud size", self.cloud_scale); sky_form.addRow("Cloud movement", self.cloud_speed)
        sky_form.addRow("Sun height", self.sun_elevation); sky_form.addRow("Sun direction", self.sun_azimuth); sky_form.addRow("Sun brightness", self.sun_intensity); sky_form.addRow("Sun disk size", self.sun_size)
        root.addWidget(sky_group)
        root.addWidget(world)
        root.addStretch(1)
        for widget in (self.gravity_x, self.gravity_y, self.gravity_z, self.time_of_day, self.exposure): widget.valueChanged.connect(self.changed)
        self.skybox.textChanged.connect(self.changed); self.game_ruleset.textChanged.connect(self.changed); self.navigation.toggled.connect(self.changed); self.streaming.currentTextChanged.connect(self.changed)
        self.reset_sky.clicked.connect(self._apply_selected_sky_preset)
        self.sky_preset.currentIndexChanged.connect(self._preset_selected)
        self.realistic_sky.toggled.connect(self.changed)
        for widget in (self.atmosphere_density, self.atmospheric_haze, self.horizon_falloff, self.cloud_coverage, self.cloud_density, self.cloud_scale, self.cloud_speed, self.sun_elevation, self.sun_azimuth, self.sun_intensity, self.sun_size): widget.valueChanged.connect(self.changed)

    @staticmethod
    def _number(minimum: float, maximum: float, value: float) -> QDoubleSpinBox:
        widget = QDoubleSpinBox(); widget.setRange(minimum, maximum); widget.setDecimals(3); widget.setValue(value); return widget

    def _color_button(self, label: str, values: tuple[float, float, float]) -> QPushButton:
        button = QPushButton(label, self); button.setMinimumWidth(76); self._set_color(button, values)
        button.clicked.connect(lambda _checked=False, target=button: self._choose_color(target))
        return button

    @staticmethod
    def _set_color(button: QPushButton, values: Any) -> None:
        parts = list(values) if isinstance(values, (list, tuple)) else [0.0, 0.0, 0.0]
        parts = (parts + [0.0, 0.0, 0.0])[:3]
        color = QColor.fromRgbF(*(max(0.0, min(1.0, float(value))) for value in parts))
        button.setProperty("skyColor", color); button.setStyleSheet(f"QPushButton {{ background:{color.name()}; color:{'#101820' if color.lightnessF() > 0.55 else '#ffffff'}; }}")

    def _choose_color(self, button: QPushButton) -> None:
        current = button.property("skyColor")
        selected = QColorDialog.getColor(current if isinstance(current, QColor) else QColor("#ffffff"), self, f"Choose {button.text()} Color", QColorDialog.ShowAlphaChannel)
        if selected.isValid(): self._set_color(button, selected.getRgbF()[:3]); self.changed.emit()

    @staticmethod
    def _color_values(button: QPushButton) -> list[float]:
        color = button.property("skyColor"); color = color if isinstance(color, QColor) else QColor("#000000")
        return [round(float(value), 6) for value in color.getRgbF()[:3]]

    def _preset_selected(self, _index: int) -> None:
        if not self._loading: self._apply_selected_sky_preset()

    def _light_from_time(self) -> None:
        colors, sun = lighting_at_hour(self.time_of_day.value())
        self._load_sky_values({**self.sky_rendering_settings(), **colors}, sun)
        self.changed.emit()

    def _apply_selected_sky_preset(self) -> None:
        profile_id = str(self.sky_preset.currentData() or "daylight")
        rendering, sun = resolve_sky_customization({"lighting_profile": profile_id})
        self._load_sky_values(rendering, sun)
        self.look.set_lighting_profile(profile_id)
        if not self._loading: self.changed.emit()

    def _asset_reference_row(self, line_edit: QLineEdit, allowed_types: tuple[str, ...], title: str) -> QWidget:
        host = QWidget(self); layout = QHBoxLayout(host); layout.setContentsMargins(0, 0, 0, 0); layout.addWidget(line_edit, 1)
        choose = QPushButton("Choose…", host); choose.setAccessibleName(title); choose.clicked.connect(lambda: self._pick_asset_reference(line_edit, allowed_types, title)); layout.addWidget(choose)
        locate = QPushButton("Clear", host); locate.clicked.connect(line_edit.clear); layout.addWidget(locate)
        return host

    def _pick_asset_reference(self, line_edit: QLineEdit, allowed_types: tuple[str, ...], title: str) -> bool:
        if self.database is None:
            return False
        workspace = self.window(); browser = getattr(workspace, "asset_browser", None); editor_state = getattr(workspace, "editor_state", None)
        picker = AssetPickerDialog(
            self.project_root, self.database, allowed_types=allowed_types,
            current_asset_id=line_edit.text().strip(),
            recent_asset_ids=editor_state.recent_assets if editor_state is not None else (),
            context_asset_id=browser._selected_asset_id() if browser is not None else "",
            title=title, parent=self,
        )
        if hasattr(workspace, "locate_asset"): picker.locateRequested.connect(workspace.locate_asset)
        if hasattr(workspace, "open_asset_id"): picker.inspectRequested.connect(workspace.open_asset_id)
        if picker.exec() != QDialog.Accepted:
            return False
        line_edit.setText(picker.selected_asset_id)
        return True

    @staticmethod
    def _runtime_sun(runtime_world: dict[str, Any]) -> dict[str, Any]:
        return next((
            dict(entity.get("light") or {}) for entity in runtime_world.get("entities") or ()
            if isinstance(entity, dict) and (
                entity.get("role") == "directional_light"
                or "directional" in str(dict(entity.get("light") or {}).get("type") or "").casefold()
            )
        ), {})

    def _load_sky_values(self, rendering: dict[str, Any], sun: dict[str, Any]) -> None:
        controls = (self.realistic_sky, self.atmosphere_density, self.atmospheric_haze, self.horizon_falloff, self.cloud_coverage, self.cloud_density, self.cloud_scale, self.cloud_speed, self.sun_elevation, self.sun_azimuth, self.sun_intensity, self.sun_size)
        previous = [control.blockSignals(True) for control in controls]
        try:
            self.realistic_sky.setChecked(bool(rendering.get("realistic_sky", rendering.get("atmosphere_enabled", True))))
            self._set_color(self.sky_color, rendering.get("sky_color") or (0.08, 0.18, 0.42)); self._set_color(self.horizon_color, rendering.get("horizon_color") or (0.47, 0.50, 0.60)); self._set_color(self.ground_color, rendering.get("ground_color") or (0.025, 0.035, 0.045)); self._set_color(self.sun_color, sun.get("color") or (1.0, 0.95, 0.86))
            self.atmosphere_density.setValue(float(rendering.get("atmosphere_density", 1.0))); self.atmospheric_haze.setValue(float(rendering.get("atmospheric_haze", 0.75))); self.horizon_falloff.setValue(float(rendering.get("horizon_falloff", 4.0)))
            self.cloud_coverage.setValue(float(rendering.get("cloud_coverage", 0.42))); self.cloud_density.setValue(float(rendering.get("cloud_density", 0.72))); self.cloud_scale.setValue(float(rendering.get("cloud_scale", 1.35))); self.cloud_speed.setValue(float(rendering.get("cloud_speed", 0.018)))
            direction = [float(value) for value in list(sun.get("direction") or (-0.45, -1.0, -0.3))[:3]]; direction += [0.0] * (3 - len(direction)); length = max(1.0e-8, math.sqrt(sum(value * value for value in direction))); direction = [value / length for value in direction]
            self.sun_elevation.setValue(math.degrees(math.asin(max(-1.0, min(1.0, -direction[1]))))); self.sun_azimuth.setValue(math.degrees(math.atan2(-direction[0], -direction[2]))); self.sun_intensity.setValue(float(sun.get("intensity", 4.2))); self.sun_size.setValue(float(sun.get("angular_radius_degrees", 0.266)))
        finally:
            for control, was_blocked in zip(controls, previous): control.blockSignals(was_blocked)

    def load_settings(self, values: dict[str, Any] | None, runtime_world: dict[str, Any] | None = None) -> None:
        data = dict(values or {})
        runtime = dict(runtime_world or {})
        runtime_rendering = dict(runtime.get("rendering") or {})
        merged_rendering = dict(data.get("sky_rendering") or {})
        if "rendering" in runtime:
            # An editor snapshot may predate an external tool edit. A removed
            # override means inherit the level's defaults, not the saved UI.
            for key in self.look.fields:
                merged_rendering.pop(key, None)
        merged_rendering.update(runtime_rendering)
        profile_id = str(merged_rendering.get("lighting_profile") or data.get("lighting_profile") or "daylight")
        merged_rendering["lighting_profile"] = profile_id
        resolved_rendering, preset_sun = resolve_sky_customization(merged_rendering)
        preset_sun.update(dict(data.get("sky_sun") or {}))
        preset_sun.update(self._runtime_sun(runtime))
        gravity = list(data.get("gravity") or [0.0, -980.0, 0.0]); widgets = (self.gravity_x, self.gravity_y, self.gravity_z)
        self._loading = True
        try:
            for widget in (*widgets, self.time_of_day, self.exposure): widget.blockSignals(True)
            self.skybox.blockSignals(True); self.game_ruleset.blockSignals(True); self.navigation.blockSignals(True); self.streaming.blockSignals(True)
            for widget, value in zip(widgets, gravity): widget.setValue(float(value))
            sky_source = str(runtime_rendering.get("environment_texture", data.get("skybox_asset_id")) or "")
            if sky_source and self.database is not None:
                texture = self.database.asset_for_path(sky_source)
                if texture is not None and texture.asset_type == "tc.texture":
                    sky_source = texture.asset_id
            self.skybox.setText(sky_source)
            self.game_ruleset.setText(str(data.get("game_ruleset_asset_id") or ""))
            self.time_of_day.setValue(float(data.get("time_of_day", 12.0)))
            self.exposure.setValue(float(runtime_rendering.get("exposure", data.get("exposure", resolved_rendering.get("exposure", 1.0)))))
            self.navigation.setChecked(bool(data.get("navigation_enabled", True)))
            self.streaming.setCurrentText(str(data.get("streaming_mode") or "world_partition"))
            index = self.sky_preset.findData(profile_id); self.sky_preset.setCurrentIndex(max(0, index)); self._load_sky_values(resolved_rendering, preset_sun)
            self.look.load_settings(merged_rendering)
        finally:
            for widget in (*widgets, self.time_of_day, self.exposure): widget.blockSignals(False)
            self.skybox.blockSignals(False); self.game_ruleset.blockSignals(False); self.navigation.blockSignals(False); self.streaming.blockSignals(False); self._loading = False

    def _sky_texture_source(self) -> str:
        # The picker stores a stable ID for project references. The player
        # packages a source file and never opens the editor's database.
        value = self.skybox.text().strip()
        if value and self.database is not None:
            record = self.database.asset(value)
            if record is not None and record.asset_type == "tc.texture":
                return str(record.source_path)
        return value

    def sky_rendering_settings(self) -> dict[str, Any]:
        return {
            **self.look.settings(),
            "lighting_profile": str(self.sky_preset.currentData() or "daylight"), "exposure": self.exposure.value(),
            "environment_texture": self._sky_texture_source(), "realistic_sky": self.realistic_sky.isChecked(), "atmosphere_enabled": self.realistic_sky.isChecked(),
            "sky_color": self._color_values(self.sky_color), "horizon_color": self._color_values(self.horizon_color), "ground_color": self._color_values(self.ground_color),
            "atmosphere_density": self.atmosphere_density.value(), "atmospheric_haze": self.atmospheric_haze.value(), "horizon_falloff": self.horizon_falloff.value(),
            "cloud_coverage": self.cloud_coverage.value(), "cloud_density": self.cloud_density.value(), "cloud_scale": self.cloud_scale.value(), "cloud_speed": self.cloud_speed.value(),
        }

    def sky_sun_settings(self) -> dict[str, Any]:
        elevation = math.radians(self.sun_elevation.value()); azimuth = math.radians(self.sun_azimuth.value()); horizontal = math.cos(elevation)
        return {"direction": [-horizontal * math.sin(azimuth), -math.sin(elevation), -horizontal * math.cos(azimuth)], "color": self._color_values(self.sun_color), "intensity": self.sun_intensity.value(), "angular_radius_degrees": self.sun_size.value(), "casts_shadow": self.sun_intensity.value() > 0.0}

    def apply_to_runtime_world(
        self, runtime_world: dict[str, Any] | None, *, look_only: bool = False,
    ) -> dict[str, Any]:
        runtime = dict(runtime_world or {})
        runtime["rendering"] = self.look.apply_to(runtime.get("rendering") or {})
        if look_only:
            # A color change must not synthesize a sun or rewrite light entities.
            return runtime
        runtime["rendering"].update(self.sky_rendering_settings())
        entities = [dict(entity) if isinstance(entity, dict) else entity for entity in runtime.get("entities") or []]; sun = self.sky_sun_settings(); found = False
        for entity in entities:
            if isinstance(entity, dict) and (entity.get("role") == "directional_light" or "directional" in str(dict(entity.get("light") or {}).get("type") or "").casefold()): entity["light"] = {**dict(entity.get("light") or {}), **sun}; found = True; break
        if not found: entities.append({"name": "Sun", "role": "directional_light", "light": sun})
        runtime["entities"] = entities; return runtime

    def settings(self) -> dict[str, Any]:
        return {"gravity": [self.gravity_x.value(), self.gravity_y.value(), self.gravity_z.value()], "skybox_asset_id": self.skybox.text().strip(), "game_ruleset_asset_id": self.game_ruleset.text().strip(), "time_of_day": self.time_of_day.value(), "exposure": self.exposure.value(), "navigation_enabled": self.navigation.isChecked(), "streaming_mode": self.streaming.currentText(), "lighting_profile": str(self.sky_preset.currentData() or "daylight"), "sky_rendering": self.sky_rendering_settings(), "sky_sun": self.sky_sun_settings()}


class ActorDetailsPanel(QWidget):
    """Engine actor inspector with numeric transforms and an editable component stack."""

    def __init__(self, viewport: QWidget, parent=None) -> None:
        super().__init__(parent); self.viewport = viewport; self._loading = False; self._mixed_fields: set[str] = set(); self._inspector_rows: dict[str, tuple[QWidget, QWidget, bool, QToolButton]] = {}; self._favorite_fields = set(getattr(viewport, "_tc_inspector_favorites", set()))
        self._refresh_timer = QTimer(self); self._refresh_timer.setSingleShot(True); self._refresh_timer.timeout.connect(self.refresh)
        root = QVBoxLayout(self); root.setSizeConstraint(QLayout.SetMinimumSize); self.title = QLabel("No actor selected", self); self.title.setStyleSheet("font-weight:600; font-size:14px"); root.addWidget(self.title)
        self.participation = QLabel("", self)
        self.participation.setWordWrap(True)
        self.participation.setStyleSheet("color:#8fb5c8; background:#0b151d; border:1px solid #1b3443; padding:5px;")
        root.addWidget(self.participation)
        self.promote_source = QPushButton("Convert & Validate TC Asset…", self)
        self.promote_source.setToolTip(
            "Capture the selected live DCC object, validate its runtime data, and report whether baking or interchange is still required."
        )
        self.promote_source.clicked.connect(self.promote_selected_source)
        self.promote_source.hide()
        root.addWidget(self.promote_source)
        filters = QHBoxLayout(); self.property_search = QLineEdit(self); self.property_search.setPlaceholderText("Search actor properties…"); self.property_search.setClearButtonEnabled(True); self.property_search.setAccessibleName("Search actor properties"); self.property_search.textChanged.connect(self._filter_actor_fields); filters.addWidget(self.property_search, 1); root.addLayout(filters)
        filter_options = QHBoxLayout(); self.show_advanced = QCheckBox("Advanced", self); self.show_advanced.toggled.connect(self._filter_actor_fields); filter_options.addWidget(self.show_advanced); self.favorites_only = QCheckBox("Favorites", self); self.favorites_only.toggled.connect(self._filter_actor_fields); filter_options.addWidget(self.favorites_only); filter_options.addStretch(1); root.addLayout(filter_options)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.name = QLineEdit(self)
        self.name.setAccessibleName("Actor name")
        self._add_actor_field(form, "name", "Name", self.name)
        self.position = self._vector_row((0.0, 0.0, 0.0)); self._add_actor_field(form, "location", "Location", self.position[0])
        self.rotation = self._vector_row((0.0, 0.0, 0.0)); self._add_actor_field(form, "rotation", "Rotation", self.rotation[0])
        self.scale = self._vector_row((1.0, 1.0, 1.0)); self._add_actor_field(form, "scale", "Scale", self.scale[0])
        for name, fields in (("Location", self.position), ("Rotation", self.rotation), ("Scale", self.scale)):
            for axis, field in zip("XYZ", fields[1]):
                field.setAccessibleName(f"{name} {axis}")
                field.setToolTip(f"{name} {axis}. Click Apply Actor Changes to update the level.")
        self.mobility = QComboBox(self); self.mobility.addItems(["Static", "Stationary", "Movable"]); self.mobility.setCurrentText("Movable"); self._add_actor_field(form, "mobility", "Mobility", self.mobility, advanced=True)
        self.visible = QCheckBox("Visible", self); self.visible.setChecked(True); self._add_actor_field(form, "rendering", "Rendering", self.visible)
        self.ground_response = QPushButton("Footprints and tire tracks…", self)
        self.ground_response.setAccessibleName("Ground, footprints and tire tracks")
        self.ground_response.clicked.connect(self._edit_ground_response)
        self._add_actor_field(form, "ground footprints tire tracks grip", "Ground", self.ground_response)
        self.tags = QLineEdit(self); self.tags.setPlaceholderText("gameplay, interactable, enemy"); self._add_actor_field(form, "tags", "Tags", self.tags, advanced=True); root.addLayout(form)
        self.mobility.currentTextChanged.connect(lambda: self._shared_field_edited("mobility")); self.visible.stateChanged.connect(lambda: self._shared_field_edited("visible")); self.tags.textEdited.connect(lambda: self._shared_field_edited("tags"))
        self.no_property_matches = QLabel("No actor properties match this filter.", self); self.no_property_matches.hide(); root.addWidget(self.no_property_matches); self._filter_actor_fields()
        self.apply_button = QPushButton("Apply Actor Changes", self); self.apply_button.clicked.connect(self.apply); root.addWidget(self.apply_button)
        root.addWidget(QLabel("Components", self)); self.components = QTreeWidget(self); self.components.setHeaderLabels(["Component", "State"]); self.components.setMinimumHeight(110); root.addWidget(self.components)
        controls = QHBoxLayout(); self.add_component = QToolButton(self); self.add_component.setText("+ Add Component"); self.add_component.setPopupMode(QToolButton.InstantPopup); self.add_component.setMenu(self._component_menu()); controls.addWidget(self.add_component)
        for arrow, direction, step in (("↑", "up", -1), ("↓", "down", 1)):
            button = QToolButton(self)
            button.setText(arrow)
            button.setToolTip(f"Move component {direction}")
            button.setAccessibleName(button.toolTip())
            button.clicked.connect(lambda _checked=False, delta=step: self.move_selected_component(delta))
            controls.addWidget(button)
        remove = QPushButton("Remove", self); remove.clicked.connect(self.remove_selected_component); controls.addWidget(remove); root.addLayout(controls)
        component_clipboard = QHBoxLayout(); copy_component = QPushButton("Copy Component", self); copy_component.setToolTip("Copy the selected component and all of its properties"); copy_component.clicked.connect(self.copy_selected_component); component_clipboard.addWidget(copy_component); paste_component = QPushButton("Paste Properties", self); paste_component.setToolTip("Paste compatible component properties onto the selected component"); paste_component.clicked.connect(self.paste_selected_component); component_clipboard.addWidget(paste_component); root.addLayout(component_clipboard)
        self.component_properties = _AssetReferencePropertyTree(self); self.component_properties.setHeaderLabels(["Component Property", "Value"]); self.component_properties.setRootIsDecorated(False); self.component_properties.setMinimumHeight(110); self.component_properties.setContextMenuPolicy(Qt.CustomContextMenu); self.component_properties.customContextMenuRequested.connect(self._show_component_property_menu); root.addWidget(self.component_properties)
        self.components.itemSelectionChanged.connect(self._load_component_properties)
        self.component_properties.itemDoubleClicked.connect(self._component_property_double_clicked)
        save_component = QPushButton("Apply Component Changes", self); save_component.clicked.connect(self.save_component_properties); root.addWidget(save_component)
        root.addWidget(QLabel("Prefab Overrides", self))
        prefab_row = QHBoxLayout(); self.apply_prefab = QPushButton("Apply", self); self.apply_prefab.setToolTip("Apply all instance overrides back to the Prefab asset"); self.revert_prefab = QPushButton("Revert", self); self.revert_prefab.setToolTip("Revert all instance overrides to inherited values"); self.compare_prefab = QPushButton("Compare", self); self.compare_prefab.setToolTip("Compare this instance with its Prefab source"); self.unpack_prefab = QPushButton("Unpack", self); self.unpack_prefab.setToolTip("Break the Prefab link and create editable level actors"); prefab_row.addWidget(self.apply_prefab); prefab_row.addWidget(self.revert_prefab); root.addLayout(prefab_row)
        prefab_tools = QHBoxLayout(); prefab_tools.addWidget(self.compare_prefab); prefab_tools.addWidget(self.unpack_prefab); root.addLayout(prefab_tools)
        self.prefab_overrides = QTreeWidget(self); self.prefab_overrides.setHeaderLabels(["Property", "Inherited", "Instance", "State"]); self.prefab_overrides.setRootIsDecorated(False); self.prefab_overrides.setAlternatingRowColors(True); self.prefab_overrides.setMinimumHeight(110); root.addWidget(self.prefab_overrides)
        override_row = QHBoxLayout(); add_override = QPushButton("+ Override", self); add_override.clicked.connect(self.add_prefab_override); remove_override = QPushButton("Revert Selected", self); remove_override.clicked.connect(self.remove_prefab_override); override_row.addWidget(add_override); override_row.addWidget(remove_override); root.addLayout(override_row); self.add_override_button = add_override; self.remove_override_button = remove_override
        self.refresh()

    def request_refresh(self, delay_ms: int = 24) -> None:
        """Coalesce rapid selection/revision events into one inspector rebuild."""
        self._refresh_timer.start(max(0, int(delay_ms)))

    def _add_actor_field(self, form: QFormLayout, key: str, label: str, field: QWidget, *, advanced: bool = False) -> None:
        label_host = QWidget(self); layout = QHBoxLayout(label_host); layout.setContentsMargins(0, 0, 0, 0); favorite = QToolButton(label_host); favorite.setCheckable(True); favorite.setChecked(key in self._favorite_fields); favorite.setText("★" if favorite.isChecked() else "☆"); favorite.setToolTip(f"Favorite {label}"); favorite.toggled.connect(lambda checked, value=key, button=favorite: self._toggle_field_favorite(value, button, checked)); layout.addWidget(favorite); layout.addWidget(QLabel(label, label_host)); form.addRow(label_host, field); self._inspector_rows[key] = (label_host, field, bool(advanced), favorite)

    def _toggle_field_favorite(self, key: str, button: QToolButton, checked: bool) -> None:
        if checked: self._favorite_fields.add(key)
        else: self._favorite_fields.discard(key)
        button.setText("★" if checked else "☆"); self.viewport._tc_inspector_favorites = set(self._favorite_fields); self._filter_actor_fields()

    def _filter_actor_fields(self, _value=None) -> int:
        query = self.property_search.text().strip().casefold() if hasattr(self, "property_search") else ""; visible = 0
        for key, (label, field, advanced, _favorite) in self._inspector_rows.items():
            show = (not query or query in key.casefold()) and (not advanced or self.show_advanced.isChecked() or bool(query)) and (not self.favorites_only.isChecked() or key in self._favorite_fields)
            label.setVisible(show); field.setVisible(show); visible += int(show)
        if hasattr(self, "no_property_matches"): self.no_property_matches.setVisible(visible == 0)
        return visible

    def _shared_field_edited(self, key: str) -> None:
        if not self._loading: self._mixed_fields.discard(str(key))

    def _vector_row(self, values: tuple[float, float, float]) -> tuple[QWidget, list[QDoubleSpinBox]]:
        host = QWidget(self); layout = QHBoxLayout(host); layout.setContentsMargins(0, 0, 0, 0); widgets = []
        for axis, value in zip("XYZ", values):
            spin = QDoubleSpinBox(host)
            spin.setPrefix(axis + " ")
            spin.setMinimumWidth(90)
            spin.setRange(-10000000.0, 10000000.0)
            spin.setDecimals(3)
            spin.setValue(value)
            layout.addWidget(spin)
            widgets.append(spin)
        return host, widgets

    def _component_menu(self) -> QMenu:
        menu = QMenu(self)
        for label, value in (("Static Mesh Renderer", "static_mesh"), ("Skeletal Mesh Renderer", "skeletal_mesh"), ("Camera", "camera"), ("Light", "light"), ("Collider", "collider"), ("Rigid Body", "rigid_body"), ("Audio Source", "audio_source"), ("Behavior / Script", "behavior")):
            menu.addAction(label, lambda _checked=False, kind=value: self.add_component_type(kind))
        return menu

    def _edit_ground_response(self) -> None:
        from .ground_response_dialog import edit_ground_response
        if edit_ground_response(self.viewport, self):
            self.refresh()

    def _show_ground_response(self, actors) -> None:
        from tech_connector.game_engine.runtime.ground_response import require_ground_collider
        from .ground_response_dialog import surface_label
        names = set()
        try:
            for actor in actors:
                if actor.get("editor_locked"):
                    raise ValueError("Unlock the selection to edit ground settings.")
                response = require_ground_collider(actor).get("ground_response") or "dry"
                kind = response.get("kind") if isinstance(response, dict) else response
                names.add(surface_label(str(kind)))
        except ValueError as exc:
            self.ground_response.setEnabled(False)
            self.ground_response.setText("Footprints and tire tracks…")
            self.ground_response.setToolTip(str(exc))
            return
        self.ground_response.setEnabled(bool(names))
        self.ground_response.setText((next(iter(names)) if len(names) == 1 else "Mixed surfaces") + "…"
                                     if names else "Footprints and tire tracks…")
        self.ground_response.setToolTip("Control grip, footprints, tire tracks and residue transfer on solid ground.")

    def _entity(self) -> dict[str, Any] | None:
        finder = getattr(self.viewport, "_runtime_entity_for_proxy", None)
        return finder(getattr(self.viewport, "_selected_scene_proxy", None)) if callable(finder) else None

    def refresh(self) -> None:
        entity = self._entity(); self._loading = True
        selection_provider = getattr(self.viewport, "selected_level_actor_proxies", None)
        proxies = list(selection_provider()) if callable(selection_provider) else []
        selection_count = len(proxies) if proxies else (1 if entity else 0)
        finder = getattr(self.viewport, "_runtime_entity_for_proxy", None)
        selected_entities = [value for value in (finder(proxy) for proxy in proxies) if isinstance(value, dict)] if callable(finder) else ([entity] if entity else [])
        self._show_ground_response(selected_entities if len(selected_entities) == selection_count else [])
        single_editable = entity is not None and selection_count <= 1 and not bool(entity.get("editor_locked", False))
        bulk_editable = entity is not None and selection_count > 1
        linked_proxy = None if entity else getattr(self.viewport, "_selected_scene_proxy", None)
        linked_provider = str((linked_proxy or {}).get("provider_id") or "").strip().lower().split(":", 1)[0]
        local_proxy = bool(linked_proxy and linked_provider in {"tech_connector", "tc_native_converted", "tc", "local", "native_fbx"})
        if entity:
            title = str(entity.get("name") or "Actor")
        elif not linked_proxy:
            title = "Select an actor to inspect or edit"
        elif local_proxy:
            title = "TC-native object — embedded"
        else:
            title = "Linked DCC object — source-owned"
        if selection_count > 1: title = f"{selection_count} actors selected · Primary: {title}"
        if entity and entity.get("editor_locked"): title += " · Locked"
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.PlainText)
        self.title.setText(title)
        if entity is not None:
            from tech_connector.game_engine.runtime.runtime_participation_service import runtime_participation
            policy = runtime_participation(entity)
            if policy["play"]:
                self.participation.setText("Runtime-ready TC content • Included in Play and packaged builds")
                self.participation.setStyleSheet("color:#74e6ad; background:#0b1b17; border:1px solid #23533f; padding:5px;")
            else:
                self.participation.setText(f"Editor only • Excluded from Play ({policy['reason'].replace('_', ' ')})")
                self.participation.setStyleSheet("color:#e8c77a; background:#1c180d; border:1px solid #5b4920; padding:5px;")
        elif local_proxy:
            self.participation.setText("TC-native converted content • Editable locally without a DCC bridge")
            self.participation.setStyleSheet("color:#74e6ad; background:#0b1b17; border:1px solid #23533f; padding:5px;")
        elif linked_proxy:
            self.participation.setText("Live source reference • Visible for authoring, excluded from Play until promoted to a TC asset")
            self.participation.setStyleSheet("color:#e8c77a; background:#1c180d; border:1px solid #5b4920; padding:5px;")
        else:
            self.participation.clear()
        self.promote_source.setVisible(bool(linked_proxy) and not local_proxy)
        self.name.setText(str(entity.get("name") or "") if entity else str((linked_proxy or {}).get("name") or ""))
        transform = (
            dict(entity.get("transform") or {})
            if entity else dict((linked_proxy or {}).get("local_transform") or (linked_proxy or {}).get("source_transform") or {})
        )
        for controls, key, linked_key, default in (
            (self.position[1], "position", "translation", (0.0, 0.0, 0.0)),
            (self.rotation[1], "rotation", "rotation", (0.0, 0.0, 0.0)),
            (self.scale[1], "scale", "scale", (1.0, 1.0, 1.0)),
        ):
            values = list(transform.get(key if entity else linked_key) or default)
            for index, control in enumerate(controls): control.setValue(float(values[index] if index < len(values) else default[index]))
        self._mixed_fields.clear()
        mobility_values = {str(value.get("mobility") or "movable").title() for value in selected_entities}; visibility_values = {bool(value.get("visible", True)) for value in selected_entities}; tag_values = {tuple(value.get("tags") or ()) for value in selected_entities}
        mixed_label = "— Multiple Values —"
        if len(mobility_values) > 1:
            if self.mobility.findText(mixed_label) < 0: self.mobility.insertItem(0, mixed_label)
            self.mobility.setCurrentText(mixed_label); self._mixed_fields.add("mobility")
        else: self.mobility.setCurrentText(next(iter(mobility_values), "Movable"))
        self.visible.setTristate(len(visibility_values) > 1)
        if len(visibility_values) > 1: self.visible.setCheckState(Qt.PartiallyChecked); self._mixed_fields.add("visible")
        else: self.visible.setChecked(next(iter(visibility_values), False))
        if len(tag_values) > 1: self.tags.clear(); self.tags.setPlaceholderText("Multiple Values"); self._mixed_fields.add("tags")
        else: self.tags.setText(", ".join(next(iter(tag_values), ()))); self.tags.setPlaceholderText("gameplay, interactable, enemy")
        component_data = tuple((entity.get("components") or []) if entity else ())
        component_signature = json.dumps(component_data, separators=(",", ":"), sort_keys=True, default=str)
        component_rows = tuple(
            (
                str(component.get("component_id") or ""),
                str(component.get("type") or "component").replace("_", " ").title(),
                "Enabled" if component.get("enabled", True) else "Disabled",
            )
            for component in component_data
        )
        if component_signature != getattr(self, "_component_data_signature", None):
            self._component_data_signature = component_signature
            self.components.blockSignals(True)
            self.components.clear()
            for component_id, component_type, state in component_rows:
                item = QTreeWidgetItem([component_type, state]); item.setData(0, Qt.UserRole, component_id); self.components.addTopLevelItem(item)
            self.components.blockSignals(False)
            self.component_properties.clear()
        instance_data = dict(entity.get("prefab_instance") or {}) if entity else {}; overrides = dict(instance_data.get("overrides") or {})
        source_id = str(instance_data.get("source_asset_id") or "")
        prefab_signature = (source_id, json.dumps(overrides, separators=(",", ":"), sort_keys=True, default=str))
        if prefab_signature != getattr(self, "_prefab_input_signature", None):
            self._prefab_input_signature = prefab_signature
            diff_rows: list[dict[str, Any]] = []
            workspace = self.window(); service = getattr(workspace, "prefab_service", None)
            if source_id and service is not None:
                try: diff_rows = list(service.override_diff(service.instantiate(source_id, overrides=overrides)))
                except (KeyError, IndexError, TypeError, ValueError, OSError): diff_rows = []
            if not diff_rows:
                diff_rows = [{"path": path, "inherited": None, "value": value, "state": "conflicted" if source_id else "modified"} for path, value in sorted(overrides.items())]
            self.prefab_overrides.setUpdatesEnabled(False)
            self.prefab_overrides.clear()
            for entry in diff_rows:
                path = str(entry.get("path") or ""); inherited = self._render_prefab_value(entry.get("inherited")); value = self._render_prefab_value(entry.get("value")); state = str(entry.get("state") or "modified").title()
                row = QTreeWidgetItem([path, inherited, value, state]); row.setData(0, Qt.UserRole, path); row.setToolTip(0, path); self.prefab_overrides.addTopLevelItem(row)
            for column in range(4): self.prefab_overrides.resizeColumnToContents(column)
            self.prefab_overrides.setUpdatesEnabled(True)
        for widget in (self.name, *self.position[1], *self.rotation[1], *self.scale[1], self.add_component): widget.setEnabled(single_editable)
        for widget in (self.mobility, self.visible, self.tags, self.apply_button): widget.setEnabled(single_editable or bulk_editable)
        self.apply_button.setText(f"Apply Shared Values to {selection_count} Actors" if bulk_editable else "Apply Actor Changes")
        self.apply_button.setToolTip("Multi-edit applies Mobility, Visibility, and Tags without collapsing actor transforms." if bulk_editable else "Apply all actor properties")
        self.components.setEnabled(single_editable); self.component_properties.setEnabled(single_editable)
        is_prefab = bool(single_editable and entity and entity.get("prefab_instance")); self.apply_prefab.setEnabled(is_prefab and bool(overrides)); self.revert_prefab.setEnabled(is_prefab and bool(overrides)); self.compare_prefab.setEnabled(is_prefab); self.unpack_prefab.setEnabled(is_prefab); self.add_override_button.setEnabled(is_prefab); self.remove_override_button.setEnabled(is_prefab and bool(overrides)); self.prefab_overrides.setEnabled(is_prefab)
        self._loading = False

    def promote_selected_source(self) -> bool:
        handler = getattr(self.viewport, "promote_selected_dcc_object_to_tc_asset", None)
        if not callable(handler):
            return False
        workspace = self.window()
        try:
            result = dict(handler(getattr(workspace, "project_root", None)) or {})
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Create TC Asset Failed", str(exc))
            return False
        message = str(result.get("message") or "Creating runtime-ready TC asset…")
        status = getattr(workspace, "status_label", None)
        if status is not None:
            status.setText(message)
        self.promote_source.setEnabled(not bool(result.get("started")))
        return True

    @staticmethod
    def _render_prefab_value(value: Any) -> str:
        if value is None: return "—"
        return value if isinstance(value, str) else json.dumps(value, separators=(",", ":"), sort_keys=True)

    def apply(self) -> bool:
        handler = getattr(self.viewport, "update_selected_level_actor", None)
        values = {"name": self.name.text(), "position": [item.value() for item in self.position[1]], "rotation": [item.value() for item in self.rotation[1]], "scale": [item.value() for item in self.scale[1]], "mobility": self.mobility.currentText().casefold(), "visible": self.visible.isChecked(), "tags": [tag.strip() for tag in self.tags.text().split(",") if tag.strip()]}
        selection_provider = getattr(self.viewport, "selected_level_actor_proxies", None)
        selection_count = len(selection_provider()) if callable(selection_provider) else 1
        if selection_count > 1:
            bulk_handler = getattr(self.viewport, "update_selected_level_actors", None)
            fields = tuple(key for key in ("mobility", "visible", "tags") if key not in self._mixed_fields)
            updated = bool(bulk_handler(values, fields=fields)) if callable(bulk_handler) and fields else False
        else:
            updated = bool(handler(values)) if callable(handler) else False
        if updated: self.refresh()
        return updated

    def add_component_type(self, component_type: str) -> bool:
        handler = getattr(self.viewport, "add_component_to_selected_level_actor", None); added = handler(component_type) if callable(handler) else None
        if added: self.refresh()
        return bool(added)

    def remove_selected_component(self) -> bool:
        item = self.components.currentItem()
        if item is None: return False
        handler = getattr(self.viewport, "remove_component_from_selected_level_actor", None); removed = bool(handler(str(item.data(0, Qt.UserRole) or ""))) if callable(handler) else False
        if removed: self.refresh()
        return removed

    def move_selected_component(self, offset: int) -> bool:
        item = self.components.currentItem()
        if item is None: return False
        component_id = str(item.data(0, Qt.UserRole) or "")
        handler = getattr(self.viewport, "move_component_on_selected_level_actor", None)
        moved = bool(handler(component_id, int(offset))) if callable(handler) else False
        if moved:
            self.refresh()
            for index in range(self.components.topLevelItemCount()):
                candidate = self.components.topLevelItem(index)
                if str(candidate.data(0, Qt.UserRole) or "") == component_id: self.components.setCurrentItem(candidate); break
        return moved

    def _selected_component(self) -> dict[str, Any] | None:
        item = self.components.currentItem(); entity = self._entity()
        if item is None or entity is None: return None
        component_id = str(item.data(0, Qt.UserRole) or "")
        return next((dict(value) for value in entity.get("components") or () if str(value.get("component_id") or "") == component_id), None)

    def copy_selected_component(self) -> bool:
        component = self._selected_component()
        if component is None: return False
        QApplication.clipboard().setText(json.dumps({"schema": "tech_connector.component_clipboard.v1", "component": component}, indent=2, sort_keys=True))
        return True

    def paste_selected_component(self) -> bool:
        target = self._selected_component(); selected = self.components.currentItem()
        if target is None or selected is None: return False
        try: payload = json.loads(QApplication.clipboard().text())
        except json.JSONDecodeError: return False
        source = dict(payload.get("component") or {}) if isinstance(payload, dict) and payload.get("schema") == "tech_connector.component_clipboard.v1" else {}
        if not source or str(source.get("type") or "") != str(target.get("type") or ""): return False
        values = {key: value for key, value in source.items() if key not in {"component_id", "type"}}
        handler = getattr(self.viewport, "update_component_on_selected_level_actor", None)
        updated = bool(handler(str(selected.data(0, Qt.UserRole) or ""), values)) if callable(handler) else False
        if updated: self.refresh()
        return updated

    def _load_component_properties(self) -> None:
        self.component_properties.clear(); item = self.components.currentItem(); entity = self._entity()
        if item is None or entity is None: return
        component_id = str(item.data(0, Qt.UserRole) or ""); component = next((row for row in entity.get("components") or () if str(row.get("component_id") or "") == component_id), None)
        if component is None: return
        for key, value in component.items():
            if key in {"component_id", "type"}: continue
            row = QTreeWidgetItem([str(key).replace("_", " ").title(), json.dumps(value) if isinstance(value, (dict, list, tuple, bool)) or value is None else str(value)]); row.setData(0, Qt.UserRole, str(key)); row.setFlags(row.flags() | Qt.ItemIsEditable); self.component_properties.addTopLevelItem(row)

    def _component_property_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 1: return
        key = str(item.data(0, Qt.UserRole) or "")
        if not key.endswith("_asset_id"): return
        workspace = self.window()
        database = getattr(workspace, "database", None); project_root = getattr(workspace, "project_root", None)
        if database is None or project_root is None: return
        editor_state = getattr(workspace, "editor_state", None)
        picker = AssetPickerDialog(
            project_root, database, registry=getattr(workspace, "registry", None),
            allowed_types=ASSET_REFERENCE_TYPES.get(key, ()), current_asset_id=item.text(1).strip(),
            recent_asset_ids=editor_state.recent_assets if editor_state is not None else (),
            context_asset_id=workspace.asset_browser._selected_asset_id() if hasattr(workspace, "asset_browser") else "",
            title=f"Choose {item.text(0)}", parent=self,
        )
        picker.locateRequested.connect(workspace.locate_asset); picker.inspectRequested.connect(workspace.open_asset_id)
        if picker.exec() == QDialog.Accepted:
            item.setText(1, picker.selected_asset_id)

    def _show_component_property_menu(self, position) -> None:
        item = self.component_properties.itemAt(position)
        if item is None: return
        self.component_properties.setCurrentItem(item)
        menu = QMenu(self)
        menu.addAction("Copy Value", lambda: QApplication.clipboard().setText(item.text(1)))
        menu.addAction("Paste Value", lambda: item.setText(1, QApplication.clipboard().text()))
        key = str(item.data(0, Qt.UserRole) or "")
        if key.endswith("_asset_id"):
            menu.addAction("Choose Compatible Asset…", lambda: self._component_property_double_clicked(item, 1))
            workspace = self.window(); current_id = item.text(1).strip(); selected_id = workspace.asset_browser._selected_asset_id() if hasattr(workspace, "asset_browser") else ""; selected = getattr(workspace, "database", None).asset(selected_id) if selected_id and getattr(workspace, "database", None) is not None else None
            use_selected = menu.addAction("Use Content Browser Selection", lambda: item.setText(1, selected_id)); use_selected.setEnabled(bool(selected and selected.asset_type in ASSET_REFERENCE_TYPES.get(key, ())))
            locate = menu.addAction("Locate Current Reference", lambda: workspace.locate_asset(current_id)); locate.setEnabled(bool(current_id and hasattr(workspace, "locate_asset")))
            inspect = menu.addAction("Open Current Reference", lambda: workspace.open_asset_id(current_id)); inspect.setEnabled(bool(current_id and hasattr(workspace, "open_asset_id")))
            menu.addAction("Clear Reference", lambda: item.setText(1, ""))
        menu.exec(self.component_properties.viewport().mapToGlobal(position))

    def save_component_properties(self) -> bool:
        selected = self.components.currentItem(); entity = self._entity()
        if selected is None or entity is None: return False
        values: dict[str, Any] = {}
        for index in range(self.component_properties.topLevelItemCount()):
            row = self.component_properties.topLevelItem(index); key = str(row.data(0, Qt.UserRole) or ""); raw = row.text(1)
            try: values[key] = json.loads(raw)
            except json.JSONDecodeError: values[key] = raw
        handler = getattr(self.viewport, "update_component_on_selected_level_actor", None); updated = bool(handler(str(selected.data(0, Qt.UserRole) or ""), values)) if callable(handler) else False
        if updated: self.refresh()
        return updated

    def add_prefab_override(self) -> bool:
        path, accepted = QInputDialog.getText(self, "Add Prefab Override", "Property path", text="0.transform.position")
        if not accepted or not path.strip(): return False
        raw, accepted = QInputDialog.getText(self, "Override Value", "JSON or text value")
        if not accepted: return False
        try: value = json.loads(raw)
        except json.JSONDecodeError: value = raw
        handler = getattr(self.viewport, "set_prefab_override_on_selected_level_actor", None); changed = bool(handler(path, value)) if callable(handler) else False
        if changed: self.refresh()
        return changed

    def remove_prefab_override(self) -> bool:
        item = self.prefab_overrides.currentItem()
        if item is None: return False
        handler = getattr(self.viewport, "remove_prefab_override_from_selected_level_actor", None); changed = bool(handler(str(item.data(0, Qt.UserRole) or ""))) if callable(handler) else False
        if changed: self.refresh()
        return changed


class GardenCentralPages:
    """Tiny page controller for an overlay that leaves the viewport warm underneath."""

    def __init__(self, viewport: QWidget, home: GardenGameHome) -> None:
        self.viewport = viewport
        self.home = home
        self._current = home
        home.setGeometry(viewport.rect())
        home.show()
        home.raise_()

    def setCurrentWidget(self, widget: QWidget) -> None:
        self._current = widget
        if widget is self.home:
            self.home.show()
            self.home.raise_()
        else:
            self.home.hide()
            self.viewport.show()

    def currentWidget(self) -> QWidget:
        return self._current


class EngineWorkspaceWindow(QMainWindow):
    """The Garden: one authoritative DCC, level, asset, Play, and build workspace."""

    modeChanged = Signal(str)
    levelChanged = Signal(str)
    statusMessage = Signal(str)
    playRequested = Signal(object)
    stopRequested = Signal()
    ejectRequested = Signal()
    resetRequested = Signal(str)
    runtimeStateChanged = Signal(str)
    authoringContextChanged = Signal(str)

    def __init__(
        self, project_root: str | Path, *, database: AssetDatabase | None = None,
        registry: AssetTypeRegistry | None = None, viewport_factory: Callable[..., QWidget] | None = None,
        parent=None, embedded: bool = False,
    ) -> None:
        super().__init__(parent)
        self.project_root = Path(project_root).expanduser().resolve()
        self.registry = registry or builtin_asset_type_registry()
        self.database = database or AssetDatabase(self.project_root / ".tech_connector" / "assets.sqlite3")
        self.editor_state = EngineEditorState(self.project_root)
        self.sequence_service = SequenceAssetService(self.project_root, self.database)
        self.prefab_service = PrefabService(self.project_root, self.database)
        self.sequence_director = LevelSequenceRuntimeDirector(self.project_root, self.database, command_sink=self._apply_sequence_command)
        self._sequence_asset_id = ""
        self._sequence_record = None
        self._sequence_dirty = False
        self._asset_editor_base_title = "Asset Editor"
        self._mode = "edit"
        self._authoring_context = "all"
        self._applied_authoring_context: str | None = None
        self._automatic_game_layout = True
        self._panels_hidden_for_editing: list[QWidget] = []
        self._paused = False
        self._pending_level_load_path = ""
        self._material_return_view = None
        self._material_preview_revision = 0
        self._pending_level_recovery = False
        self._level_to_play = ""
        self._home_hidden_docks: set[str] | None = None
        self._embedded = bool(embedded)
        self._viewport_focus_state: bytes | None = None
        self._default_docks_sized = False
        self._asset_editor_dock_sized = False
        self._responsive_auto_hidden_docks: set[str] = set()
        self._content_browser_requested = False
        self._responsive_layout_timer = QTimer(self)
        self._responsive_layout_timer.setSingleShot(True)
        self._responsive_layout_timer.timeout.connect(self._apply_responsive_layout)
        self._sequence_timer = QTimer(self); self._sequence_timer.timeout.connect(self._advance_sequence)
        self._build(viewport_factory)
        self._navigation_requests = EditorNavigationRequestService(self.project_root)
        self._navigation_request_timer = QTimer(self)
        self._navigation_request_timer.setInterval(150)
        self._navigation_request_timer.timeout.connect(self._process_editor_navigation_requests)
        self._navigation_request_timer.start()
        # An embedded Garden must never present a second top-level recovery
        # surface during its first paint.  Doing so deactivates the desktop
        # window and changes the dock layout, which looks like the entire app
        # minimized and reopened. Recovery stays available from Window.
        if not self._embedded and os.environ.get("QT_QPA_PLATFORM", "").casefold() != "offscreen":
            QTimer.singleShot(0, self._show_startup_recovery_if_needed)

    def garden_feature_migration_report(self) -> dict[str, Any]:
        """Prove that every former DCC-only Garden feature group is on the surviving viewport."""
        groups: dict[str, dict[str, Any]] = {}
        for group, capabilities in GARDEN_FEATURE_CAPABILITIES.items():
            missing = [name for name in capabilities if not callable(getattr(self.viewport, name, None))]
            groups[group] = {
                "capabilities": list(capabilities),
                "missing": missing,
                "complete": not missing,
            }
        return {
            "workspace": "The Garden",
            "single_viewport": True,
            "groups": groups,
            "complete": all(group["complete"] for group in groups.values()),
        }

    def prepare_for_tab_reparent(self) -> None:
        """Quiesce native viewport activity before the tab changes windows."""
        if getattr(self, "_tab_reparent_in_progress", False):
            return
        self._tab_reparent_in_progress = True
        self.live_view.stop()
        self._document_state_timer.stop()
        self._responsive_layout_timer.stop()
        self.setUpdatesEnabled(False)
        viewport = getattr(self, "viewport", None)
        if viewport is None:
            return
        viewport.setUpdatesEnabled(False)
        release_gpu = getattr(viewport, "prepare_gpu_viewport_for_reparent", None)
        if callable(release_gpu):
            release_gpu()
        for name in (
            "_suspend_async_dcc_camera_drive",
            "_suspend_async_dcc_scene_refresh",
            "_suspend_async_full_dcc_scene_refresh",
            "stop_dcc_viewport_stream",
        ):
            operation = getattr(viewport, name, None)
            if callable(operation):
                operation()

    def finish_tab_reparent(self) -> None:
        """Resume Garden painting after Qt has completed the reparent event."""
        viewport = getattr(self, "viewport", None)
        if viewport is not None:
            viewport.setUpdatesEnabled(True)
            viewport.updateGeometry()
            viewport.update()
        self.setUpdatesEnabled(True)
        self._document_state_timer.start()
        self._responsive_layout_timer.start(0)
        self._tab_reparent_in_progress = False
        self.live_view.update_view()
        self.update()
        # Let the detached shell and CPU overlay paint before rebuilding the
        # Quick 3D scene graph. This preserves the crash-safe teardown while
        # making the window handoff visibly immediate.
        self._tab_reparent_generation = int(getattr(self, "_tab_reparent_generation", 0)) + 1
        generation = self._tab_reparent_generation
        QTimer.singleShot(75, lambda: self._finish_gpu_reparent(generation))

    def _finish_gpu_reparent(self, generation: int) -> None:
        if generation != int(getattr(self, "_tab_reparent_generation", 0)):
            return
        viewport = getattr(self, "viewport", None)
        restore_gpu = getattr(viewport, "restore_gpu_viewport_after_reparent", None)
        if callable(restore_gpu) and self.isVisible():
            restore_gpu()

    def _build(self, viewport_factory: Callable[..., QWidget] | None) -> None:
        self.setObjectName("TechConnectorEngineWorkspace")
        self.setWindowTitle(f"The Garden — {self.project_root.name}")
        self.setDockNestingEnabled(True); self.setAnimated(not self._embedded)
        if viewport_factory is None:
            from tech_connector.ui.dcc_viewer.mesh_painter.widget import ThreeDMeshPainterViewport
            viewport_factory = ThreeDMeshPainterViewport
        try: self.viewport = viewport_factory(parent=self)
        except TypeError: self.viewport = viewport_factory()
        self.setCentralWidget(self.viewport)
        # The home surface is a sibling of the central viewport, not its child.
        # Native Quick3D/graphics children may otherwise paint through an overlay
        # or crash Qt when their stacking order changes during template dialogs.
        self.game_home = GardenGameHome(self)
        self.game_home.makeTemplateRequested.connect(self.create_game_template)
        self.game_home.viewLevelRequested.connect(self.view_current_level)
        self.game_home.playRequested.connect(self.play_current_level_in_editor)
        self.game_home.openLevelRequested.connect(self.open_level_dialog)
        self.game_home.openReadinessRequested.connect(self.show_launch_readiness)
        self.game_home.searchRequested.connect(self.show_command_palette)
        self.central_pages = GardenCentralPages(self.viewport, self.game_home)
        self.camera_preview = GameCameraPreview(self.viewport, self)
        self.viewport.installEventFilter(self)
        self._build_main_toolbar(); self._build_docks(); self._build_menus()
        timeline = getattr(self.viewport, "anim_timeline", None)
        if getattr(timeline, "play_btn", None) is not None and hasattr(timeline, "playback_toggled"):
            self._label_timeline_playback(bool(getattr(timeline, "is_playing", False)))
            timeline.playback_toggled.connect(self._label_timeline_playback)
        self.status_label = QLabel("Edit mode • Open a Level or drag an asset into the viewport")
        self.statusBar().addWidget(self.status_label, 1)
        self.activity_label = QLabel("")
        self.activity_label.setAccessibleName("Background engine activity")
        self.activity_label.setStyleSheet("color:#75d8ff; padding:0 8px;")
        self.activity_label.hide()
        self.statusBar().addPermanentWidget(self.activity_label)
        self.document_state_label = QLabel("Saved")
        self.document_state_label.setAccessibleName("Unsaved engine documents")
        self.document_state_label.setToolTip("Shows which level, asset, or sequence documents have unsaved changes")
        self.statusBar().addPermanentWidget(self.document_state_label)
        self.statusBar().addPermanentWidget(QLabel(str(self.project_root)))
        self._refresh_game_home()
        scene_load_finished = getattr(self.viewport, "scene_load_finished", None)
        if scene_load_finished is not None:
            scene_load_finished.connect(self._on_async_level_loaded)
        fx_profile_updated = getattr(self.viewport, "fx_profile_updated", None)
        if fx_profile_updated is not None:
            fx_profile_updated.connect(self.asset_editor.update_live_fx_profile)
        self._document_state_timer = QTimer(self); self._document_state_timer.setInterval(1000); self._document_state_timer.timeout.connect(self._update_document_state_indicators); self._document_state_timer.start(); self._update_document_state_indicators()
        self._enter_game_home_layout()
        self._layout_game_home()
        QTimer.singleShot(0, self._layout_game_home)

    def _layout_game_home(self) -> None:
        home = getattr(self, "game_home", None)
        viewport = getattr(self, "viewport", None)
        if home is None or viewport is None:
            return
        origin = viewport.mapTo(self, QPoint(0, 0))
        home.setGeometry(origin.x(), origin.y(), viewport.width(), viewport.height())
        if getattr(self, "central_pages", None) is not None and self.central_pages.currentWidget() is home:
            home.raise_()
        preview = getattr(self, "camera_preview", None)
        if preview is not None and not preview.isHidden():
            preview.setGeometry(home.geometry())
            preview.raise_()

    def eventFilter(self, watched, event) -> bool:
        if watched is getattr(self, "viewport", None) and event.type() in {QEvent.Resize, QEvent.Move, QEvent.Show}:
            QTimer.singleShot(0, self._layout_game_home)
        return super().eventFilter(watched, event)

    def _label_timeline_playback(self, playing: bool) -> None:
        button = self.viewport.anim_timeline.play_btn
        label = "Pause Animation" if playing else "Play Animation"
        if playing:
            self.timeline_action.setChecked(True)
        button.setText(label)
        button.setAccessibleName(label)
        button.setToolTip(f"{label} on the timeline (Space). Use Play in Editor (Alt+P) to run the game.")

    def _build_main_toolbar(self) -> None:
        toolbar = QToolBar("Level Editor", self); toolbar.setObjectName("EngineLevelToolbar"); toolbar.setMovable(False); self.addToolBar(toolbar)
        self.authoring_context = QComboBox(self)
        self.authoring_context.setAccessibleName("Unified authoring tools")
        self.authoring_context.setToolTip(
            "Engine Tools gives the level more space. Choose All Tools for animation, import and DCC tools."
        )
        self.authoring_context.addItem("All Tools", "all")
        self.authoring_context.addItem("Engine Tools", "engine")
        self.authoring_context.addItem("DCC Tools", "dcc")
        self.authoring_context.activated.connect(self._remember_tool_choice)
        self.authoring_context.currentIndexChanged.connect(
            lambda _index: self.set_authoring_context(str(self.authoring_context.currentData() or "all"))
        )
        toolbar.addWidget(self.authoring_context); toolbar.addSeparator()
        self.game_home_action = QAction("Game Home", self)
        self.game_home_action.setToolTip("Create a game template, view the current level, or Play in Editor")
        self.game_home_action.triggered.connect(self.show_game_home)
        toolbar.addAction(self.game_home_action)
        self.command_palette_action = QAction("Search Commands…", self)
        self.command_palette_action.setIconText("Find tools")
        self.command_palette_action.setShortcut(QKeySequence("Ctrl+Shift+P"))
        self.command_palette_action.setToolTip("Find tools and game controls (Ctrl+Shift+P). Find assets with Ctrl+P.")
        self.command_palette_action.triggered.connect(self.show_command_palette)
        toolbar.addAction(self.command_palette_action)
        toolbar.addSeparator()
        self.save_action = QAction("Save All", self); self.save_action.setShortcut(QKeySequence.Save); self.save_action.triggered.connect(self.save_all)
        self.undo_action = QAction("Undo", self); self.undo_action.setShortcut(QKeySequence.Undo); self.undo_action.triggered.connect(self.undo)
        self.redo_action = QAction("Redo", self); self.redo_action.setShortcut(QKeySequence.Redo); self.redo_action.triggered.connect(self.redo)
        self.focus_action = QAction("Focus Selected", self); self.focus_action.setShortcut(QKeySequence("F")); self.focus_action.triggered.connect(self.focus_selected)
        self.viewport_focus_action = QAction("Focus Viewport", self)
        self.viewport_focus_action.setShortcut(QKeySequence("Ctrl+Shift+F"))
        self.viewport_focus_action.setToolTip("Expand the level viewport; use again to restore the editor panels")
        self.viewport_focus_action.triggered.connect(self.toggle_viewport_focus)
        self.content_browser_action = QAction("Content Browser", self)
        self.content_browser_action.setCheckable(True)
        self.content_browser_action.setShortcut(QKeySequence("Ctrl+Space"))
        self.content_browser_action.setToolTip("Show or hide Content Browser (Ctrl+Space)")
        self.content_browser_action.triggered.connect(self.toggle_content_browser)
        self.duplicate_action = QAction("Duplicate Actor", self); self.duplicate_action.setShortcut(QKeySequence("Ctrl+D")); self.duplicate_action.triggered.connect(self.duplicate_selected_actor)
        self.rename_action = QAction("Rename Actor", self); self.rename_action.setShortcut(QKeySequence("F2")); self.rename_action.triggered.connect(self.rename_selected_actor)
        self.delete_action = QAction("Delete Actor", self); self.delete_action.setShortcut(QKeySequence("Delete")); self.delete_action.triggered.connect(self.delete_selected_actor)
        self.hide_action = QAction("Hide Selected", self); self.hide_action.setShortcut(QKeySequence("H")); self.hide_action.triggered.connect(self.hide_selected_actors)
        self.isolate_action = QAction("Isolate Selected", self); self.isolate_action.setShortcut(QKeySequence("Shift+H")); self.isolate_action.triggered.connect(self.isolate_selected_actors)
        self.show_all_action = QAction("Show All", self); self.show_all_action.setShortcut(QKeySequence("Ctrl+H")); self.show_all_action.triggered.connect(self.show_all_actors)
        self.lock_action = QAction("Lock / Unlock Selected", self); self.lock_action.triggered.connect(self.toggle_selected_actor_lock)
        self.pilot_camera_action = QAction("Pilot Selected Camera", self); self.pilot_camera_action.triggered.connect(self.pilot_selected_camera)
        self.stop_piloting_action = QAction("Stop Piloting Camera", self); self.stop_piloting_action.triggered.connect(self.stop_piloting_camera)
        toolbar.addAction(self.save_action); toolbar.addSeparator(); toolbar.addAction(self.undo_action); toolbar.addAction(self.redo_action)
        add_button = QToolButton(self); add_button.setText("+ Add"); add_button.setPopupMode(QToolButton.InstantPopup); add_button.setMenu(self._actor_create_menu(add_button)); toolbar.addWidget(add_button)
        toolbar.addAction(self.focus_action); toolbar.addSeparator()
        tools = QActionGroup(self); tools.setExclusive(True); self.tool_actions: dict[str, QAction] = {}
        for key, label, shortcut in (("select", "Select", "Q"), ("translate", "Move", "W"), ("rotate", "Rotate", "E"), ("scale", "Scale", "S")):
            action = QAction(label, self); action.setCheckable(True); action.setShortcut(QKeySequence(shortcut)); action.triggered.connect(lambda _checked=False, value=key: self.set_transform_tool(value)); tools.addAction(action); toolbar.addAction(action); self.tool_actions[key] = action
        self.tool_actions["select"].setChecked(True); toolbar.addSeparator()
        self.coordinate_space = QComboBox(self); self.coordinate_space.setToolTip("Transform coordinate space")
        self.coordinate_space.addItem("World", "world"); self.coordinate_space.addItem("Local", "object"); self.coordinate_space.addItem("Parent", "parent")
        self.coordinate_space.currentIndexChanged.connect(self._coordinate_space_changed); toolbar.addWidget(self.coordinate_space)
        self.pivot_mode = QComboBox(self); self.pivot_mode.setToolTip("Transform pivot (D or Insert edits a custom pivot)")
        for label, value in (("Pivot: Object", "object"), ("Pivot: Selection", "selection"), ("Pivot: World", "world"), ("Pivot: Custom", "custom")): self.pivot_mode.addItem(label, value)
        self.pivot_mode.currentIndexChanged.connect(self._pivot_mode_changed)
        self.snap_target = QComboBox(self); self.snap_target.setToolTip("Snap target; hold X for grid or V for another point/pivot")
        for label, value in (("Snap Target: Increment", "increment"), ("Snap Target: Grid", "grid"), ("Snap Target: Point", "point")): self.snap_target.addItem(label, value)
        self.snap_target.currentIndexChanged.connect(self._transform_snap_changed)
        self.center_pivot_action = QAction("Center Pivot", self); self.center_pivot_action.setToolTip("Place a custom pivot at the selected actor origin")
        self.center_pivot_action.triggered.connect(self.center_selected_pivot)
        self.move_snap = self._snap_combo("Move Snap", (("Move: Off", 0.0), ("1 cm", 1.0), ("5 cm", 5.0), ("10 cm", 10.0), ("50 cm", 50.0), ("1 m", 100.0)))
        self.rotate_snap = self._snap_combo("Rotate Snap", (("Rotate: Off", 0.0), ("5°", 5.0), ("10°", 10.0), ("15°", 15.0), ("30°", 30.0), ("45°", 45.0)))
        self.scale_snap = self._snap_combo("Scale Snap", (("Scale: Off", 0.0), ("1%", 0.01), ("5%", 0.05), ("10%", 0.1), ("25%", 0.25)))
        for combo in (self.move_snap, self.rotate_snap, self.scale_snap): combo.currentIndexChanged.connect(self._transform_snap_changed)
        self.view_mode = QComboBox(self); self.view_mode.setToolTip("Viewport shading mode")
        for label, value in (("Lit", "lit"), ("Unlit", "unlit"), ("Wireframe", "wireframe"), ("Resolved", "resolved")): self.view_mode.addItem(label, value)
        self.view_mode.currentIndexChanged.connect(self._view_mode_changed); toolbar.addSeparator()
        self.edit_action = QAction("Edit", self); self.simulate_action = QAction("Simulate", self); self.play_action = QAction("Play in Editor", self); self.pause_action = QAction("Pause", self); self.step_action = QAction("Step", self); self.stop_action = QAction("Stop", self); self.eject_action = QAction("Eject", self); self.reset_action = QAction("Reset", self)
        modes = QActionGroup(self); modes.setExclusive(True)
        for action in (self.edit_action, self.simulate_action, self.play_action): action.setCheckable(True); modes.addAction(action)
        self.pause_action.setCheckable(True)
        self.play_action.setShortcut(QKeySequence("Alt+P"))
        self.simulate_action.setShortcut(QKeySequence("Alt+S")); self.stop_action.setShortcut(QKeySequence("F8"))
        self.pause_action.setShortcut(QKeySequence("Pause")); self.step_action.setShortcut(QKeySequence("F10"))
        self.play_action.setToolTip("Play the game in a separate window with your current level edits (Alt+P). Stop with F8.")
        self.simulate_action.setToolTip("Run physics and effects inside the editor viewport (Alt+S)")
        self.stop_action.setToolTip("Stop the active play or simulation session (F8)")
        self.pause_action.setToolTip("Pause or resume the viewport simulation (Pause). Start Simulate with Alt+S.")
        self.step_action.setToolTip("Pause the viewport simulation and advance one frame (F10). Start Simulate with Alt+S.")
        self.eject_action.setToolTip("Return to the editor while the standalone play session keeps running")
        self.reset_action.setToolTip("Restart the current simulation or standalone play session")
        self.edit_action.setChecked(True)
        # Keep Play and Stop reachable before transform tools overflow into the toolbar menu.
        for action in (self.play_action, self.stop_action):
            toolbar.insertAction(self.undo_action, action)
        toolbar.insertSeparator(self.undo_action)
        self.edit_action.triggered.connect(lambda: self.set_mode("edit")); self.simulate_action.triggered.connect(lambda: self.set_mode("simulate")); self.play_action.triggered.connect(self._play_from_toolbar); self.pause_action.triggered.connect(self.pause); self.step_action.triggered.connect(self.step); self.stop_action.triggered.connect(self.stop); self.eject_action.triggered.connect(self.eject); self.reset_action.triggered.connect(self.reset_runtime)
        self.runtime_state_label = QLabel(" EDIT ", self); self.runtime_state_label.setStyleSheet("font-weight:700; color:#b8c7d1; background:#1d2730; padding:3px 8px; border-radius:3px;"); toolbar.addWidget(self.runtime_state_label)
        self._update_runtime_controls()
        self.sequence_play_action = QAction("Play Sequence", self); self.sequence_play_action.triggered.connect(self.toggle_sequence_playback)

    @property
    def current_authoring_context(self) -> str:
        return self._authoring_context

    def _remember_tool_choice(self, _index: int) -> None:
        self._automatic_game_layout = False

    def _show_game_tools(self, enabled: bool) -> None:
        # Restore only what the game layout hid. A dismissed import reminder
        # and any panels the user kept closed must stay closed.
        if enabled:
            for name in ("_mesh_toolbar_frame", "viewer_getting_started_hint", "viewport_status_label"):
                panel = getattr(self.viewport, name, None)
                if isinstance(panel, QWidget) and not panel.isHidden():
                    self._panels_hidden_for_editing.append(panel)
                    panel.hide()
        else:
            for panel in self._panels_hidden_for_editing:
                panel.show()
            self._panels_hidden_for_editing.clear()
        timeline = getattr(self.viewport, "anim_timeline", None)
        if isinstance(timeline, QWidget):
            if enabled:
                self._timeline_was_visible = not timeline.isHidden()
                if not getattr(timeline, "is_playing", False):
                    self.timeline_action.setChecked(False)
            elif getattr(self, "_timeline_was_visible", False):
                self.timeline_action.setChecked(True)
                self._timeline_was_visible = False

    def set_authoring_context(self, context: str = "all") -> str:
        """Change the surrounding tool context while preserving the viewport and document."""
        value = str(context or "all").strip().casefold()
        if value not in {"all", "engine", "dcc"}:
            value = "all"
        self._authoring_context = value
        combo = getattr(self, "authoring_context", None)
        if combo is not None:
            index = combo.findData(value)
            if index >= 0 and combo.currentIndex() != index:
                combo.blockSignals(True); combo.setCurrentIndex(index); combo.blockSignals(False)
        if self._applied_authoring_context == value:
            return value
        viewport = getattr(self, "viewport", None)
        expand_dcc = getattr(viewport, "set_dcc_toolbar_expanded", None)
        if callable(expand_dcc):
            expand_dcc(value != "engine")
        if value == "engine" or self._applied_authoring_context == "engine":
            self._show_game_tools(value == "engine")
        # Tool context must never force hidden docks back into layout. Doing so
        # triggered a full dock/viewport resize followed by responsive layout
        # hiding the same docks again on narrow windows.
        self._applied_authoring_context = value
        label = {"all": "ALL TOOLS", "engine": "ENGINE TOOLS", "dcc": "DCC TOOLS"}[value]
        if hasattr(self, "status_label"):
            self.status_label.setText(
                f"{label} authoring • One level, viewport, selection, undo history, and GPU scene cache"
            )
        self.setWindowTitle(f"The Garden — {self.project_root.name} — {label}")
        self.authoringContextChanged.emit(value)
        return value

    def _snap_combo(self, tooltip: str, entries: tuple[tuple[str, float], ...]) -> QComboBox:
        combo = QComboBox(self); combo.setToolTip(tooltip)
        for label, value in entries: combo.addItem(label, value)
        return combo

    def _open_figure_dialog(self) -> None:
        from tech_connector.ui.game_engine.figure_dialog import show_figure_dialog
        show_figure_dialog(self)

    def _actor_create_menu(self, parent: QWidget | None = None) -> QMenu:
        menu = QMenu(parent or self)
        for label, actor_type in (("Empty Actor", "empty"), ("Point Light", "point_light"), ("Directional Light", "directional_light"), ("Camera Actor", "camera"), ("Player Start", "player_start"), ("Trigger Volume", "trigger")):
            menu.addAction(label, lambda _checked=False, value=actor_type: self.create_actor(value))
        return menu

    def _dock(self, title: str, widget: QWidget, area: Qt.DockWidgetArea, name: str) -> QDockWidget:
        dock = QDockWidget(title, self); dock.setObjectName(name)
        if name in {"EngineDetails", "EngineContentBrowser", "EngineAssetEditor", "EngineWorldSettings"}:
            scroll = QScrollArea(dock)
            scroll.setWidgetResizable(True)
            scroll.setMinimumSize(0, 0)
            scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            if name in {"EngineDetails", "EngineWorldSettings"}:
                scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
                scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
                widget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
            else:
                widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            scroll.setWidget(widget)
            dock.setWidget(scroll)
        else:
            dock.setWidget(widget)
        if name in {"EngineWorldOutliner", "EngineDetails", "EngineContentBrowser", "EngineAssetEditor", "EngineWorldSettings"}:
            dock.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            dock.widget().setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        dock.setAllowedAreas(Qt.AllDockWidgetAreas); self.addDockWidget(area, dock); return dock

    def _build_docks(self) -> None:
        outliner = getattr(self.viewport, "scene_outliner", None)
        details = ActorDetailsPanel(self.viewport, self)
        self.world_outliner_dock = self._dock("World Outliner", outliner or QLabel("Viewport does not expose an outliner."), Qt.LeftDockWidgetArea, "EngineWorldOutliner")
        self.details_dock = self._dock("Details", details, Qt.RightDockWidgetArea, "EngineDetails"); self.actor_details = details
        self.actor_details.apply_prefab.clicked.connect(self.apply_selected_prefab_overrides); self.actor_details.revert_prefab.clicked.connect(self.revert_selected_prefab_overrides); self.actor_details.compare_prefab.clicked.connect(self.compare_selected_prefab_instance); self.actor_details.unpack_prefab.clicked.connect(self.unpack_selected_prefab_instance)
        if outliner is not None and hasattr(outliner, "itemSelectionChanged"):
            # The viewport resolves rig-node selections into their live source proxy first.
            # Refresh Details on the next event turn so it reads that authoritative proxy,
            # not the selection that was active before the Outliner signal was handled.
            outliner.itemSelectionChanged.connect(self.actor_details.request_refresh)
        internal_left = getattr(self.viewport, "scene_left_panel", None)
        if internal_left is not None: internal_left.hide()

        self.asset_browser = AssetBrowserWidget(
            self.project_root, database=self.database, registry=self.registry, parent=self,
            defer_initial_refresh=True, create_game=self.create_game_template,
        )
        self.asset_browser.assetActivated.connect(self.open_asset); self.asset_browser.statusMessage.connect(self._status)
        self.asset_browser.busyChanged.connect(self._asset_browser_busy_changed)
        self.asset_browser.dependencyExplorerRequested.connect(self.show_dependency_explorer)
        self.asset_browser.auditDashboardRequested.connect(self.show_asset_audit)
        self.content_dock = self._dock("Content Browser", self.asset_browser, Qt.BottomDockWidgetArea, "EngineContentBrowser")
        self.content_dock.visibilityChanged.connect(self._content_browser_visibility_changed)
        self.asset_editor = DedicatedAssetEditor(self.project_root, self.database, self.registry, parent=self)
        self.asset_editor.previewRequested.connect(self._preview_asset); self.asset_editor.locateRequested.connect(self.locate_asset)
        self.asset_editor.effectPlaybackRequested.connect(self._control_effect_preview)
        self.asset_editor.assetSaved.connect(self._refresh_active_asset_preview)
        self.asset_editor.vehicle_level_guard = self._check_vehicle_binding
        self.asset_editor.material_actor_action = self._apply_material_to_actors
        self.asset_editor.material_view_action = self._show_material_view
        self.asset_editor.vehicleRigBound.connect(self._reload_bound_level)
        self.asset_editor.worldVisualizationRequested.connect(self._show_world_visualization)
        self.asset_editor_dock = self._dock("Asset Editor", self.asset_editor, Qt.RightDockWidgetArea, "EngineAssetEditor"); self.asset_editor_dock.hide()
        self.tabifyDockWidget(self.details_dock, self.asset_editor_dock)
        self.asset_editor_dock.hide()
        self.world_settings = WorldSettingsPanel(self.project_root, self.database, self); self.world_settings.changed.connect(self._world_settings_changed)
        self.world_settings.look.changed.connect(lambda: self._world_settings_changed(look_only=True))
        self.world_settings.preview_camera.clicked.connect(self.preview_game_camera)
        self.world_settings_dock = self._dock("World Settings", self.world_settings, Qt.RightDockWidgetArea, "EngineWorldSettings")
        # A separate vertical split below Details can collapse a scrollable
        # settings panel down to just its title bar on first open.
        self.tabifyDockWidget(self.details_dock, self.world_settings_dock)
        self.world_settings_dock.hide()
        self.sequence_editor = SequenceEditorWidget(database=self.database, parent=self)
        self.sequence_editor.changed.connect(self._sequence_changed)
        self.sequence_dock = self._dock("Sequence Editor", self.sequence_editor, Qt.BottomDockWidgetArea, "EngineSequenceEditor"); self.sequence_dock.hide()
        self.output_log = QPlainTextEdit(self); self.output_log.setReadOnly(True); self.output_log.setMaximumBlockCount(4000)
        self.output_dock = self._dock("Output Log", self.output_log, Qt.BottomDockWidgetArea, "EngineOutputLog"); self.output_dock.hide()
        self.console_panel = EngineConsolePanel(self, self); self.console_dock = self._dock("Console", self.console_panel, Qt.BottomDockWidgetArea, "EngineConsole"); self.console_dock.hide()
        self.profiler_panel = RuntimeProfilerPanel(self); self.profiler_dock = self._dock("Profiler", self.profiler_panel, Qt.BottomDockWidgetArea, "EngineProfiler"); self.profiler_dock.hide()
        self.task_center = EngineTaskCenter(self.project_root, self)
        self.task_center.statusMessage.connect(self._status)
        self.asset_browser.taskEvent.connect(self.task_center.apply_event)
        self.task_center.cancelRequested.connect(self._cancel_background_task)
        self.task_center.pauseRequested.connect(self._pause_background_task)
        self.task_center.resumeRequested.connect(self._resume_background_task)
        self.task_center.retryRequested.connect(self._retry_background_task)
        self.task_center.openAssetRequested.connect(self.open_asset_id)
        self.task_center.revealRequested.connect(self._reveal_task_path)
        self.task_center_dock = self._dock("Task Center", self.task_center, Qt.BottomDockWidgetArea, "EngineTaskCenter")
        self.task_center_dock.hide()
        self.dependency_explorer = AssetDependencyExplorer(self.project_root, self.database, self.registry, self)
        self.dependency_explorer.openRequested.connect(self.open_asset_id); self.dependency_explorer.locateRequested.connect(self.locate_asset)
        self.dependency_explorer.assetsChanged.connect(self.asset_browser.refresh); self.dependency_explorer.statusMessage.connect(self._status)
        self.dependency_dock = self._dock("Dependency Explorer", self.dependency_explorer, Qt.RightDockWidgetArea, "EngineDependencyExplorer"); self.dependency_dock.hide()
        self.asset_audit = AssetAuditDashboard(self.project_root, self.database, self.registry, self)
        self.asset_audit.openRequested.connect(self.open_asset_id); self.asset_audit.locateRequested.connect(self.locate_asset); self.asset_audit.dependencyRequested.connect(self.show_dependency_explorer); self.asset_audit.assetsChanged.connect(self.asset_browser.refresh); self.asset_audit.statusMessage.connect(self._status); self.asset_audit.busyChanged.connect(self._asset_audit_busy_changed); self.asset_audit.completed.connect(self._asset_audit_completed)
        self.asset_audit_dock = self._dock("Asset Audit", self.asset_audit, Qt.BottomDockWidgetArea, "EngineAssetAudit"); self.asset_audit_dock.hide()
        self.recovery_center = EngineRecoveryCenter(
            self.project_root, self, database=self.database, defer_initial_refresh=True,
        )
        self.recovery_center.statusMessage.connect(self._status)
        self.recovery_center.openSceneRequested.connect(self.open_recovery_scene)
        self.recovery_center.openAssetRequested.connect(self.open_asset_id)
        self.recovery_dock = self._dock("Autosave & Recovery", self.recovery_center, Qt.RightDockWidgetArea, "EngineRecoveryCenter")
        self.recovery_dock.hide()
        self.build_panel = BuildDeployPanel(self.project_root, self.database, self); self.build_panel.statusMessage.connect(self._status); self.build_panel.profileReady.connect(self._profile_ready); self.build_panel.openAssetRequested.connect(self.open_asset_id)
        self.build_panel.taskEvent.connect(self.task_center.apply_event)
        self.build_dock = self._dock("Build & Deploy", self.build_panel, Qt.RightDockWidgetArea, "EngineBuildDeploy"); self.build_dock.hide()
        self.world_production = WorldProductionPanel(self.project_root, self.database, self); self.world_production.statusMessage.connect(self._status); self.world_production.openRequested.connect(self.open_asset_id)
        self.world_production_dock = self._dock("World Production", self.world_production, Qt.LeftDockWidgetArea, "EngineWorldProduction"); self.world_production_dock.hide()
        self.launch_readiness = LaunchReadinessPanel(
            self.project_root, self.database, self, auto_refresh=False,
        ); self.launch_readiness.statusMessage.connect(self._status)
        self.launch_readiness.workflowActionRequested.connect(self.open_competitive_workflow)
        self.launch_readiness_dock = self._dock("Launch Readiness", self.launch_readiness, Qt.RightDockWidgetArea, "EngineLaunchReadiness"); self.launch_readiness_dock.hide()
        self.tabifyDockWidget(self.content_dock, self.sequence_dock); self.tabifyDockWidget(self.sequence_dock, self.output_dock); self.tabifyDockWidget(self.output_dock, self.console_dock); self.tabifyDockWidget(self.console_dock, self.profiler_dock); self.tabifyDockWidget(self.profiler_dock, self.task_center_dock); self.tabifyDockWidget(self.task_center_dock, self.asset_audit_dock)
        # Garden should open directly to the level viewport.  Keep the Content
        # Browser available from Window > Content Browser, but do not make its
        # large bottom dock part of the first visible layout pass.
        self.content_dock.hide()

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("File")
        self.new_game_action = file_menu.addAction("Make Game Template…", self.create_game_template)
        self.new_game_action.setStatusTip("Pick a starter, preview the controls and create an editable level.")
        self.new_game_action.setProperty("searchTerms", "new project game create starter")
        file_menu.addAction(self.game_home_action)
        file_menu.addSeparator()
        self.quick_open_action = file_menu.addAction("Quick Open Asset…", self.quick_open_asset)
        self.quick_open_action.setShortcut(QKeySequence("Ctrl+P"))
        self.quick_open_action.setToolTip("Search all project assets, favorites, and recent work")
        self.open_level_action = file_menu.addAction("Open Level…", self.open_level_dialog)
        self.open_level_action.setStatusTip("Browse for a saved .tcscene file.")
        self.open_level_action.setProperty("searchTerms", "load scene map")
        self.view_level_action = file_menu.addAction("View Level", self.view_current_level)
        self.view_level_action.setStatusTip("Continue editing the level shown on Game Home.")
        self.recent_assets_menu = file_menu.addMenu("Recent Assets")
        self.recent_levels_menu = file_menu.addMenu("Recent Levels")
        file_menu.aboutToShow.connect(self._rebuild_recent_menus)
        file_menu.addSeparator(); file_menu.addAction(self.save_action)
        edit_menu = self.menuBar().addMenu("Edit"); edit_menu.addAction(self.undo_action); edit_menu.addAction(self.redo_action); edit_menu.addSeparator(); edit_menu.addAction(self.duplicate_action); edit_menu.addAction(self.rename_action); edit_menu.addAction(self.delete_action); edit_menu.addSeparator(); edit_menu.addAction(self.focus_action)
        create_menu = self.menuBar().addMenu("Create"); actor_menu = create_menu.addMenu("Actor");
        for label, actor_type in (("Empty Actor", "empty"), ("Point Light", "point_light"), ("Directional Light", "directional_light"), ("Camera Actor", "camera"), ("Player Start", "player_start"), ("Trigger Volume", "trigger")): actor_menu.addAction(label, lambda _checked=False, value=actor_type: self.create_actor(value))
        create_menu.addAction("Character or Creature...", self._open_figure_dialog)
        create_menu.addSeparator(); self.asset_browser._populate_create_submenu(create_menu); create_menu.addSeparator(); create_menu.addAction("Import Assets…", self.asset_browser.import_assets); create_menu.addAction("New Folder…", self.asset_browser.create_folder)
        hierarchy_menu = self.menuBar().addMenu("Hierarchy"); hierarchy_menu.addAction("New Actor Folder…", self.create_actor_folder); hierarchy_menu.addAction("Move Selection to Folder…", self.move_selection_to_folder); hierarchy_menu.addSeparator(); hierarchy_menu.addAction("Parent Selection…", self.parent_selection); hierarchy_menu.addAction("Unparent Selection", lambda: self._parent_selection_to("")); hierarchy_menu.addSeparator(); hierarchy_menu.addAction("Offset Selection…", self.offset_selection)
        view_menu = self.menuBar().addMenu("View"); view_menu.addAction(self.viewport_focus_action); view_menu.addAction(self.content_browser_action); view_menu.addAction(self.focus_action); view_menu.addAction(self.hide_action); view_menu.addAction(self.isolate_action); view_menu.addAction(self.show_all_action); view_menu.addSeparator(); view_menu.addAction(self.lock_action); view_menu.addSeparator(); view_menu.addAction(self.pilot_camera_action); view_menu.addAction(self.stop_piloting_action)
        view_menu.addAction("Lighting and Look…", self._show_lighting)
        self.preview_camera_action = view_menu.addAction("Preview Game Camera", self.preview_game_camera)
        self.preview_camera_action.setStatusTip(self.world_settings.preview_camera.toolTip())
        self.preview_camera_action.setProperty("searchTerms", "lighting look native render screenshot player preview")
        shading_menu = view_menu.addMenu("Viewport Shading")
        self._add_combo_menu(shading_menu, self.view_mode)
        shading_menu.addSeparator()
        self.live_view = LiveGameViewport(self)
        self.renderer_menu = shading_menu.addMenu("Player Renderer")
        self.renderer_menu.setEnabled(os.name == "nt")
        self.renderer_choices = QActionGroup(self.renderer_menu)
        self.renderer_choices.setExclusive(True)
        for backend, label in PLAYER_RENDERERS.items():
            action = self.renderer_menu.addAction(label)
            self.renderer_choices.addAction(action)
            action.setData(backend)
            action.setCheckable(True)
            action.setChecked(backend == self.live_view.renderer)
            action.setStatusTip(
                f"Use {label} in Lit View, Game Camera and the next Play session. Requires a compatible GPU and player."
            )
        self.renderer_choices.triggered.connect(lambda action: self.live_view.set_renderer(action.data()))
        self.live_view_action = shading_menu.addAction("Use Play Renderer in Lit View")
        self.live_view_action.setCheckable(True)
        self.live_view_action.setChecked(self.live_view.enabled)
        self.live_view_action.setEnabled(self.live_view.supported)
        self.live_view_action.setStatusTip(
            "Render levels with the Windows player as you move the camera, edit lighting or save materials. "
            "Switch off to use the editor's preview renderer."
        )
        self.live_view_action.toggled.connect(self.live_view.set_enabled)
        self.refresh_live_action = shading_menu.addAction("Reload Live Viewport", self.live_view.refresh)
        self.refresh_live_action.setStatusTip("Reload external textures and meshes or reconnect the play renderer.")
        self.refresh_live_action.setEnabled(self.live_view.enabled)
        self.live_view_action.toggled.connect(self.refresh_live_action.setEnabled)
        transform_menu = self.menuBar().addMenu("Transform")
        for title, combo in (("Coordinate Space", self.coordinate_space), ("Pivot", self.pivot_mode), ("Snap Target", self.snap_target), ("Move Snap", self.move_snap), ("Rotate Snap", self.rotate_snap), ("Scale Snap", self.scale_snap)):
            self._add_combo_menu(transform_menu.addMenu(title), combo)
        transform_menu.addAction(self.center_pivot_action)
        run_menu = self.menuBar().addMenu("Run")
        for action in (self.edit_action, self.simulate_action, self.play_action, self.pause_action, self.step_action, self.stop_action, self.eject_action, self.reset_action, self.sequence_play_action):
            run_menu.addAction(action)
        animation_menu = self.menuBar().addMenu("Animation")
        self.timeline_action = animation_menu.addAction("Animation Timeline")
        self.timeline_action.setCheckable(True)
        self.timeline_action.setProperty("searchTerms", "scrub frames keyframes animate")
        timeline = getattr(self.viewport, "anim_timeline", None)
        if isinstance(timeline, QWidget):
            self.timeline_action.setChecked(not timeline.isHidden())
            self.timeline_action.toggled.connect(timeline.setVisible)
        else:
            self.timeline_action.setEnabled(False)
        open_animation = animation_menu.addAction("Open Animation Asset…", lambda: self.open_asset_types(
            "Open Animation Asset",
            tuple(descriptor.type_id for descriptor in self.registry.all(family="Animation")),
        ))
        open_animation.setStatusTip("Find and open an animation clip, blend space, montage, layer stack, take, or controller")
        animation_new = animation_menu.addMenu("Create")
        for label, type_id in (
            ("Animation Clip…", "tc.animation_clip"), ("Animation Take…", "tc.animation_take"),
            ("Blend Space…", "tc.blend_space"), ("Animation Controller…", "tc.animation_controller"),
            ("Animation Montage…", "tc.animation_montage"), ("Additive Animation…", "tc.additive_animation"),
            ("Pose Asset…", "tc.pose_asset"), ("Motion Matching Database…", "tc.motion_matching_database"),
            ("Motion Trajectory…", "tc.motion_trajectory"), ("Root Motion Profile…", "tc.root_motion_profile"),
            ("Procedural Animation Profile…", "tc.procedural_animation_profile"),
        ):
            animation_new.addAction(label, lambda _checked=False, value=type_id: self.asset_browser.create_asset(value))
        rig_menu = animation_menu.addMenu("Rigging & Retargeting")
        feet = rig_menu.addAction("Map Feet for Gameplay…", self.map_feet_for_gameplay)
        feet.setStatusTip("Match imported leg joints to the foot locking solver in this level")
        for label, type_id in (
            ("Open IK / Control Rig…", ""), ("Create IK Rig…", "tc.ik_rig"),
            ("Create IK Retargeter…", "tc.ik_retargeter"), ("Create Control Rig…", "tc.control_rig"),
        ):
            if type_id:
                rig_menu.addAction(label, lambda _checked=False, value=type_id: self.asset_browser.create_asset(value))
            else:
                rig_menu.addAction(label, lambda: self.open_asset_types(
                    "Open IK / Control Rig", ("tc.ik_rig", "tc.ik_retargeter", "tc.control_rig", "tc.skeleton"),
                ))
        animation_menu.addSeparator()
        animation_menu.addAction("Open Motion Matching Database…", lambda: self.open_asset_types(
            "Open Motion Matching Database", ("tc.motion_matching_database", "tc.motion_trajectory"),
        ))
        animation_menu.addAction("Open Root Motion / Procedural Animation…", lambda: self.open_asset_types(
            "Open Root Motion / Procedural Animation", ("tc.root_motion_profile", "tc.procedural_animation_profile"),
        ))
        animation_menu.addAction("Open Sequence Editor", lambda: (self.sequence_dock.show(), self.sequence_dock.raise_()))
        animation_menu.addAction("Animation & Physics Qualification…", self.show_animation_physics_qualification)

        physics_menu = self.menuBar().addMenu("Physics")
        physics_menu.addAction("Physics and Simulation…", lambda: self.show_simulation_workspace())
        physics_menu.addAction("Mesh Effects…", self.show_mesh_effects)
        from .mesh_effects import show_wave_surface
        from .scientific_volume_dialogs import show_volume_layers
        physics_menu.addAction("Wave Surface…", lambda: show_wave_surface(self))
        physics_menu.addAction("Volume Layers…", lambda: show_volume_layers(self))
        physics_menu.addAction("Open Physics Asset…", lambda: self.open_asset_types(
            "Open Physics Asset", tuple(descriptor.type_id for descriptor in self.registry.all(family="Physics")),
        ))
        physics_new = physics_menu.addMenu("Create")
        for label, type_id in (
            ("Physics Asset / Ragdoll…", "tc.physics_asset"), ("Physics Constraint…", "tc.physics_constraint"),
            ("Physics Scene…", "tc.physics_scene"), ("Physics Field…", "tc.physics_field"),
            ("Collision Profile…", "tc.collision_profile"), ("Physical Material…", "tc.physical_material"),
            ("Destructible Asset…", "tc.destructible_asset"), ("Vehicle Rig…", "tc.vehicle_rig"),
            ("Vehicle Tire…", "tc.vehicle_tire"), ("Vehicle Drive Profile…", "tc.vehicle_drive_profile"),
            ("Buoyancy Profile…", "tc.buoyancy_profile"),
        ):
            physics_new.addAction(label, lambda _checked=False, value=type_id: self.asset_browser.create_asset(value))
        physics_menu.addSeparator(); physics_menu.addAction(self.simulate_action)
        physics_menu.addAction("Open Runtime Profiler", lambda: (self.profiler_dock.show(), self.profiler_dock.raise_()))
        physics_menu.addAction("Animation & Physics Qualification…", self.show_animation_physics_qualification)
        bookmarks = view_menu.addMenu("Camera Bookmarks")
        save_bookmark = bookmarks.addMenu("Save Bookmark")
        recall_bookmark = bookmarks.addMenu("Recall Bookmark")
        for slot in range(1, 10):
            save = save_bookmark.addAction(str(slot), lambda _checked=False, value=slot: self.save_camera_bookmark(value)); save.setShortcut(QKeySequence(f"Ctrl+Shift+{slot}"))
            recall = recall_bookmark.addAction(str(slot), lambda _checked=False, value=slot: self.recall_camera_bookmark(value)); recall.setShortcut(QKeySequence(f"Alt+{slot}"))
        window_menu = self.menuBar().addMenu("Window")
        for dock in (self.world_outliner_dock, self.details_dock, self.world_settings_dock, self.world_production_dock, self.content_dock, self.asset_editor_dock, self.sequence_dock, self.output_dock, self.console_dock, self.profiler_dock, self.task_center_dock, self.asset_audit_dock, self.dependency_dock, self.recovery_dock, self.build_dock, self.launch_readiness_dock): window_menu.addAction(self.content_browser_action if dock is self.content_dock else dock.toggleViewAction())
        tools_menu = self.menuBar().addMenu("Tools"); tools_menu.addAction("Project Settings", lambda: self.open_or_create_settings("tc.project_settings", "ProjectSettings")); tools_menu.addAction("World Settings", lambda: (self.world_settings_dock.show(), self.world_settings_dock.raise_())); tools_menu.addAction("World Production", lambda: (self.world_production.refresh(), self.world_production_dock.show(), self.world_production_dock.raise_())); tools_menu.addAction("Build & Deploy", lambda: (self.build_panel.refresh(), self.build_dock.show(), self.build_dock.raise_())); tools_menu.addAction("Launch Readiness", lambda: (self.launch_readiness.refresh(), self.launch_readiness_dock.show(), self.launch_readiness_dock.raise_())); tools_menu.addAction("Build Profile Asset", lambda: self.open_or_create_settings("tc.build_profile", "DesktopDevelopment")); tools_menu.addSeparator(); tools_menu.addAction("Asset Audit", self.show_asset_audit); tools_menu.addAction("Dependency Explorer", self.show_dependency_explorer); tools_menu.addSeparator(); tools_menu.addAction("Console", lambda: (self.console_dock.show(), self.console_dock.raise_())); tools_menu.addAction("Profiler", lambda: (self.profiler_dock.show(), self.profiler_dock.raise_()))
        tools_menu.addSeparator()
        tools_menu.addAction("Physics and Simulation…", lambda: self.show_simulation_workspace())
        recovery_menu = tools_menu.addMenu("Autosave & Recovery")
        recovery_menu.addAction("Save Recovery Copy Now", self.save_recovery_copy_now)
        recovery_menu.addAction("Open Recovery Center", lambda: (self.recovery_center.refresh(), self.recovery_dock.show(), self.recovery_dock.raise_()))
        interval_menu = recovery_menu.addMenu("Autosave Interval")
        interval_actions = QActionGroup(self); interval_actions.setExclusive(True)
        for label, minutes in (("Off", 0), ("1 minute", 1), ("2 minutes", 2), ("5 minutes", 5), ("10 minutes", 10)):
            action = interval_menu.addAction(label); action.setCheckable(True); action.setChecked(minutes == 2); action.triggered.connect(lambda _checked=False, value=minutes: self.set_autosave_interval(value)); interval_actions.addAction(action)
        tools_menu.addSeparator()
        tools_menu.addAction(self.command_palette_action)
        self.pick_object_action = tools_menu.addAction("Choose an object", lambda: self._guide_object_edit("select"))
        self.pick_object_action.setStatusTip("Show the World Outliner. Pick an actor and press F to frame it.")
        self.pick_object_action.setProperty("searchTerms", "pick select actor find hierarchy outliner scene objects")
        self.move_object_action = tools_menu.addAction("Move an object", lambda: self._guide_object_edit("translate"))
        self.move_object_action.setStatusTip("Drag a move arrow, or edit Location in Details and click Apply Actor Changes.")
        self.move_object_action.setProperty("searchTerms", "position translate location transform inspector details")
        self.quick_open_action.setStatusTip("Find a project asset by name, including recent work and favorites.")
        self.quick_open_action.setProperty("searchTerms", "find search project assets")
        self.play_action.setProperty("searchTerms", "run game start test preview")
        self.play_action.setStatusTip("Try your edits on a copy. Return to Garden and press F8 to stop.")
        self.stop_action.setStatusTip("End the session and return to your level.")
        self.content_browser_action.setProperty("searchTerms", "assets library folders files")
        layout_menu = self.menuBar().addMenu("Layout"); layout_menu.addAction("Reset Editor Layout", self.reset_layout)
        self.command_palette = EngineCommandPalette(
            self._command_palette_actions, self, unavailable_reason=self._command_unavailable_reason,
        )

    def _add_combo_menu(self, menu: QMenu, combo: QComboBox) -> None:
        """Expose a toolbar setting in a compact menu without a second state source."""
        actions = QActionGroup(menu)
        actions.setExclusive(True)
        for index in range(combo.count()):
            action = menu.addAction(combo.itemText(index))
            action.setCheckable(True)
            action.setChecked(index == combo.currentIndex())
            action.triggered.connect(lambda _checked=False, value=index: combo.setCurrentIndex(value))
            actions.addAction(action)
        combo.currentIndexChanged.connect(
            lambda current, group=actions: [action.setChecked(i == current) for i, action in enumerate(group.actions())]
        )

    @property
    def current_level_path(self) -> str:
        return str(getattr(self.viewport, "_federated_scene_path", "") or "")

    def _available_level_path(self) -> str:
        """Return the best real level path without inventing project state."""
        current = self.current_level_path
        if current and Path(current).is_file():
            return str(Path(current).resolve())
        for recent in self.editor_state.recent_levels:
            if recent and Path(recent).is_file():
                return str(Path(recent).resolve())
        for record in self.database.list_assets():
            if record.asset_type == "tc.level" and Path(record.source_path).is_file():
                return str(Path(record.source_path).resolve())
        return ""

    def _refresh_game_home(self) -> str:
        path = self._available_level_path()
        home = getattr(self, "game_home", None)
        if home is not None:
            current = self.current_level_path
            loaded = bool(path and current and Path(path) == Path(current))
            world = getattr(self.viewport, "_runtime_world_state", None) if loaded else None
            home.set_level(path, loaded=loaded, world=world)
            home.show_loading(self._pending_level_load_path, bool(self._level_to_play))
            self._update_runtime_controls()
            if not hasattr(self, "_competitive_readiness_cache"):
                from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

                self._competitive_readiness_cache = TCEditorAPI(
                    self.project_root, database=self.database, registry=self.registry,
                ).competitive_readiness_report()
            home.set_competitive_readiness(self._competitive_readiness_cache)
        return path

    def show_launch_readiness(self) -> bool:
        """Leave Game Home and open the evidence-first release dashboard."""
        self._show_level_viewport()
        self.launch_readiness_dock.show()
        self.launch_readiness_dock.raise_()
        self._status("Launch Readiness opened. Choose Run Audit when you want a full evidence scan.")
        return True

    def open_competitive_workflow(self, action: str) -> bool:
        """Route readiness guidance into the existing editor instead of a parallel UX."""
        requested = str(action or "").strip()
        if requested == "open_game_home":
            return self.show_game_home()
        self._show_level_viewport()
        self.launch_readiness_dock.hide()
        if requested == "open_dcc_authoring":
            self.set_authoring_context("dcc")
            self._status("DCC authoring tools are active. Connect a host or import a source scene to continue.")
            return True
        if requested == "open_engine_authoring":
            self.set_authoring_context("engine")
            if self.content_dock.isHidden():
                self.toggle_content_browser()
            self._status("Engine authoring tools and Content Browser are ready.")
            return True
        if requested == "open_build_and_deploy":
            self.build_panel.refresh()
            self.build_dock.show()
            self.build_dock.raise_()
            self._status("Build & Deploy opened. Validate the entry level before packaging.")
            return True
        self._status(f"Unknown readiness workflow action: {requested}")
        return False

    def show_game_home(self) -> bool:
        self.camera_preview.dismiss()
        self._refresh_game_home()
        pages = getattr(self, "central_pages", None)
        home = getattr(self, "game_home", None)
        if pages is None or home is None:
            return False
        self._enter_game_home_layout()
        pages.setCurrentWidget(home)
        self._status("Choose a starter or open a level. Find tools searches commands and shows game controls.")
        return True

    def _show_level_viewport(self) -> bool:
        self.camera_preview.dismiss()
        pages = getattr(self, "central_pages", None)
        if pages is None:
            return False
        pages.setCurrentWidget(self.viewport)
        self._leave_game_home_layout()
        self.viewport.setFocus(Qt.OtherFocusReason)
        return True

    def _enter_game_home_layout(self) -> None:
        suspend = getattr(self.viewport, "set_viewport_rendering_suspended", None)
        if callable(suspend):
            suspend(True)
        if self._home_hidden_docks is not None:
            return
        docks = self.findChildren(QDockWidget)
        self._home_hidden_docks = {dock.objectName() for dock in docks if not dock.isHidden()}
        for dock in docks:
            dock.hide()

    def _leave_game_home_layout(self) -> None:
        names = self._home_hidden_docks
        if names is None:
            return
        self._home_hidden_docks = None
        for dock in self.findChildren(QDockWidget):
            if dock.objectName() in names:
                dock.show()
        suspend = getattr(self.viewport, "set_viewport_rendering_suspended", None)
        if callable(suspend):
            suspend(False)

    def create_game_template(self) -> bool:
        """Open the shared template creator and prepare its validated entry level."""
        from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
        from tech_connector.ui.game_engine.game_template_dialog import GameTemplateDialog

        api = TCEditorAPI(self.project_root, database=self.database, registry=self.registry)
        dialog = GameTemplateDialog(self.project_root, self, api=api)
        try:
            if dialog.exec() != QDialog.Accepted or not dialog.receipt:
                return False
            receipt = dict(dialog.receipt)
            after = dialog.next_action.currentData()
        finally:
            dialog.deleteLater()
        record = self.database.asset(str(receipt.get("level_asset_id") or ""))
        self.asset_browser.refresh()
        if record is None or not Path(record.source_path).is_file():
            self._status("The template was created, but its entry level could not be opened.")
            self._refresh_game_home()
            return False
        if after == "home":
            self.show_game_home()
        if not self._open_level(record.source_path, show_viewport=after != "home", play=after == "play"):
            self._status(f"Created {Path(record.source_path).name}. Open it from Assets when ready. {self.status_label.text()}")
            return False
        return True

    def _play_from_toolbar(self) -> None:
        if self.central_pages.currentWidget() is self.game_home:
            self.play_current_level_in_editor()
        else:
            self.set_mode("play")
        self.play_action.setChecked(self._mode == "play")

    def view_current_level(self) -> bool:
        path = self._available_level_path()
        if not path:
            self._status("Create a game template or open a level first.")
            return False
        if self.current_level_path and Path(self.current_level_path) == Path(path):
            self._show_level_viewport()
            self._status(f"Viewing {Path(path).name} in the level editor.")
            return True
        return self.load_level(path, show_viewport=True)

    def play_current_level_in_editor(self) -> bool:
        path = self._available_level_path()
        if not path:
            self._status("Create a game template or open a level before playing.")
            return False
        if not self.current_level_path or Path(self.current_level_path) != Path(path):
            return self._open_level(path, show_viewport=True, play=True)
        self._show_level_viewport()
        return self.set_mode("play")

    def open_level_dialog(self) -> bool:
        path, _ = QFileDialog.getOpenFileName(self, "Open Level", str(self.project_root), "Tech Connector Level (*.tcscene)")
        return self.load_level(path) if path else False

    def _process_editor_navigation_requests(self) -> None:
        """Apply prompt-authored navigation handoffs on the Qt UI thread."""
        for request in self._navigation_requests.claim():
            payload = dict(request.get("payload") or {}); action = str(request.get("action") or "")
            handled = False
            try:
                if action == "open_asset":
                    handled = self.open_asset_id(str(payload.get("asset_id") or ""))
                elif action == "load_level":
                    record = self.database.asset(str(payload.get("asset_id") or ""))
                    handled = bool(record and self.load_level(record.source_path))
                elif action == "open_content_browser":
                    folder = str(payload.get("folder_path") or "Assets")
                    try: folder = str((self.project_root / folder).resolve().relative_to(self.project_root)).replace("\\", "/")
                    except ValueError: folder = "Assets"
                    self.asset_browser.set_folder_filter(folder); self.show_content_browser(); handled = True
                elif action == "open_window":
                    wanted = str(payload.get("window_name") or "").casefold().replace("_", " ")
                    docks = {
                        dock.windowTitle().casefold(): dock for dock in (
                            self.world_outliner_dock, self.details_dock, self.world_settings_dock,
                            self.world_production_dock, self.content_dock, self.asset_editor_dock,
                            self.sequence_dock, self.output_dock, self.console_dock, self.profiler_dock,
                            self.task_center_dock, self.asset_audit_dock, self.dependency_dock,
                            self.recovery_dock, self.build_dock, self.launch_readiness_dock,
                        )
                    }
                    dock = next((value for name, value in docks.items() if wanted in name or name in wanted), None)
                    if dock is not None: dock.show(); dock.raise_(); dock.setFocus(); handled = True
                elif action in {"open_graph", "open_function"}:
                    handled = self.open_asset_id(str(payload.get("asset_id") or ""))
                    if handled:
                        page_name = str(payload.get("graph_name") or ("Class Definition" if action == "open_function" else "Event Graph"))
                        index = next((i for i in range(self.asset_editor.pages.count()) if self.asset_editor.pages.tabText(i).casefold() == page_name.casefold()), -1)
                        if index >= 0: self.asset_editor.pages.setCurrentIndex(index)
                        if action == "open_function":
                            function_name = str(payload.get("function_name") or "")
                            widget = next((widget for key, widget in self.asset_editor._specialized_widgets if key == "__gameplay_class__"), None)
                            table = getattr(widget, "functions", None)
                            if table is not None:
                                row = next((r for r in range(table.rowCount()) if table.item(r, 0) and table.item(r, 0).text() == function_name), -1)
                                if row >= 0: table.selectRow(row); table.scrollToItem(table.item(row, 0)); table.setFocus()
                self._status(("Opened" if handled else "Could not open") + f" requested editor target ({action.replace('_', ' ')}).")
            except Exception as exc:
                self._status(f"Editor navigation failed: {exc}")

    def _apply_material_to_actors(self, material_id: str) -> None:
        from .asset_editors.material_actions import apply_material

        apply_material(self, material_id)

    def _show_material_view(self) -> None:
        if self._mode != "edit" or self._pending_level_load_path:
            self._status("Finish opening the level and stop Play to see saved materials in Lit view.")
            return
        if not self.current_level_path:
            self._status("Open a level, then use Apply to level to link your material to actors.")
            return
        self._show_level_viewport()
        self.view_mode.setCurrentIndex(self.view_mode.findData("lit"))
        if self.live_view.supported:
            self.live_view_action.setChecked(True)
            self.live_view.update_view()
        if self.live_view.enabled and self.live_view._can_edit():
            self._status("Lit view updates when you save a linked material. Alt+P starts Play in Editor.")
        else:
            self._status("Use the Lit perspective view with the Play renderer or Alt+P to see saved materials.")

    def show_mesh_effects(self) -> None:
        from .mesh_effects import show_mesh_effects

        show_mesh_effects(self)

    def _check_vehicle_binding(self, path: Path) -> None:
        self._check_saved_level(path, "binding a vehicle")

    def _check_saved_level(self, path: Path, action: str) -> None:
        if self._mode != "edit" or self._pending_level_load_path:
            raise ValueError(f"Finish opening the level and stop Play before {action}.")
        if self.current_level_path and Path(self.current_level_path).resolve() == path.resolve():
            lifecycle = getattr(self.viewport, "_scene_lifecycle", None)
            if lifecycle is None or lifecycle.dirty:
                raise ValueError(f"Save the open level before {action}.")

    def _reload_bound_level(
        self, path: str, *, warning: str = "Vehicle link saved. Reopen the level before testing the new rig.",
        material_actors=(),
    ) -> None:
        if self.current_level_path and Path(self.current_level_path).resolve() == Path(path).resolve():
            if material_actors:
                camera = copy.deepcopy(getattr(self.viewport, "viewport_camera", None))
                self._material_return_view = camera, tuple(material_actors)
                self.view_mode.setCurrentIndex(self.view_mode.findData("lit"))
            if not self.load_level(path, show_viewport=bool(material_actors)):
                self._material_return_view = None
                self._status(warning)

    def load_level(self, path: str | Path, *, show_viewport: bool = True) -> bool:
        return self._open_level(path, show_viewport=show_viewport, play=False)

    def _open_level(
        self, path: str | Path, *, show_viewport: bool, play: bool, recover: bool = False,
    ) -> bool:
        if self._pending_level_load_path:
            self._status(f"Still opening {Path(self._pending_level_load_path).name}.")
            return False
        if self._mode != "edit":
            self._status("Stop the current session before switching levels (F8).")
            return False
        lifecycle = getattr(self.viewport, "_scene_lifecycle", None)
        if getattr(lifecycle, "dirty", False):
            if self.current_level_path and Path(path).resolve() == Path(self.current_level_path).resolve():
                # Re-selecting the open file must not reset an unsaved level.
                if show_viewport:
                    self._show_level_viewport()
                self._status("Keeping unsaved edits in the open level.")
                return self.set_mode("play") if play else True
            from PySide6.QtWidgets import QMessageBox

            choice = QMessageBox.question(
                self, "Unsaved level changes", "Save your changes before opening another level?",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel,
            )
            if choice == QMessageBox.Cancel or (choice == QMessageBox.Save and not self.save_level()):
                self._status("Level switch cancelled. The current edits are still open.")
                return False
        path = str(Path(path).resolve())
        async_loader = getattr(self.viewport, "load_federated_scene_file_async", None)
        loader = getattr(self.viewport, "load_federated_scene_file", None)
        if not callable(async_loader) and not callable(loader):
            self._status("Level loading is unavailable in this viewport.")
            return False
        self.camera_preview.dismiss()
        self._pending_level_load_path = path
        self._pending_level_recovery = recover
        self._level_to_play = path if play else ""
        self._show_loaded_level = show_viewport
        self.game_home.show_loading(path, play)
        self._update_runtime_controls()
        self._status(f"Opening {Path(path).name} in the background...")
        try:
            if callable(async_loader):
                if async_loader(path):
                    return True
                loaded, message = False, "Another scene is loading. Try again when it finishes."
            else:
                loaded, message = loader(path, interactive=True)
        except Exception as exc:
            loaded, message = False, str(exc)
        self._on_async_level_loaded(bool(loaded), path, message, 0.0)
        return bool(loaded)

    def _on_async_level_loaded(self, loaded: bool, path: str, message: str, elapsed_ms: float) -> None:
        pending = self._pending_level_load_path
        if pending and Path(path).resolve() != Path(pending):
            return
        open_view = pending and self._show_loaded_level
        play = bool(pending and pending == self._level_to_play)
        recover = bool(pending and self._pending_level_recovery)
        self._pending_level_recovery = False
        self._pending_level_load_path = self._level_to_play = ""
        material_view, self._material_return_view = self._material_return_view, None
        if loaded and material_view:
            camera, targets = material_view
            if camera is not None:
                self.viewport.viewport_camera = camera
            select = getattr(self.viewport, "set_selected_level_actor_ids", None)
            if callable(select):
                select(targets, primary_id=targets[0])
        self.live_view.finish_prepare(loaded)
        self._update_runtime_controls()
        if not loaded:
            self._refresh_game_home()
            self._status(f"Could not open {Path(path).name}. {message or 'Check the level file and try again.'}")
            return
        world = dict(getattr(self.viewport, "_runtime_world_state", {}) or {})
        self.world_settings.load_settings(
            dict(getattr(self.viewport, "_engine_world_settings", {}) or {}), world,
        )
        self._update_level_guide(world)
        if recover:
            # A background load still owns the previous scene until it succeeds.
            # Give the recovered copy its own unsaved identity only at handoff.
            self.viewport._federated_scene_path = ""
            lifecycle = getattr(self.viewport, "_scene_lifecycle", None)
            if lifecycle is not None and hasattr(lifecycle, "mark_dirty"):
                lifecycle.mark_dirty()
            self._update_document_state_indicators()
            message = "Recovered an autosaved level. Use Save All to choose a new file."
        else:
            self.editor_state.touch_level(path)
        self._refresh_game_home()
        if open_view:
            self._show_level_viewport()
            if not play:
                self.live_view.update_view()
        if material_view:
            self._show_material_view()
        elif self._authoring_context == "engine" and not play and world.get("player_experience"):
            self._status("Pick an object in the World Outliner. Find tools shows controls. All Tools restores the animation workspace.")
        else:
            self._status(message or f"Opened {Path(path).name}")
        self.levelChanged.emit("" if recover else str(path))
        if play:
            if not self.current_level_path or Path(self.current_level_path).resolve() != Path(pending):
                self._status("Play cancelled. The active level differs from the selected file.")
                return
            self.set_mode("play")

    def _update_level_guide(self, world: dict[str, Any]) -> None:
        guide = world.get("player_experience")
        if self._automatic_game_layout and self._authoring_context != "dcc" and isinstance(guide, dict) and guide:
            self.set_authoring_context("engine")
        # Reuse the dismissible source guide instead of stacking a second banner.
        banner = getattr(self.viewport, "viewer_getting_started_hint", None)
        label = banner.findChild(QLabel) if banner is not None else None
        if label is None:
            return
        if not hasattr(self, "_source_guide_text"):
            self._source_guide_text = label.text()
        instructions = guide.get("objective") if isinstance(guide, dict) else None
        label.setTextFormat(Qt.PlainText)
        label.setText(f"{instructions}  Alt+P to play. F8 to stop." if instructions else self._source_guide_text)
        label.setToolTip(str(world.get("hud_text") or ""))

    def save_level(self) -> bool:
        path = self.current_level_path
        lifecycle = getattr(self.viewport, "_scene_lifecycle", None)
        # Play is allowed to reuse the authoritative saved level. Rebuilding
        # and rewriting a clean scene archive (plus publishing live sync) on
        # every click made the button feel frozen before the async player
        # launch had even started.
        if path and Path(path).is_file() and lifecycle is not None and not bool(getattr(lifecycle, "dirty", True)):
            self._status("Level is already saved.")
            return True
        saver = getattr(self.viewport, "_save_federated_scene_to_path", None)
        saved = bool(saver(path)) if path and callable(saver) else bool(getattr(self.viewport, "save_federated_scene_dialog", lambda: False)())
        self._status("Level saved." if saved else "Level was not saved.")
        return saved

    def _save_sequence(self) -> bool:
        record = self._sequence_record
        if record is None or self.database.asset(self._sequence_asset_id) != record:
            raise ValueError("The sequence changed since opening. Compare the saved version before saving.")
        errors = self.sequence_editor.validation_issues()
        if errors:
            raise ValueError(errors[0])
        settings = self.sequence_editor.settings()
        updated = self.sequence_service.update(record.asset_id, settings)
        if (not updated or updated.asset_id != record.asset_id
                or self.sequence_service.properties(record.asset_id) != settings):
            raise RuntimeError("The saved timeline could not be confirmed. Keep this sequence open.")
        self._sequence_record = updated
        self._sequence_dirty = False
        return True

    def _save_documents(self, *, asset: bool, sequence: bool, level: bool) -> bool:
        # Separate documents have separate transactions. Keep successful writes,
        # report partial completion and stop before writing dependent documents.
        steps = []
        if asset and self.asset_editor.has_unsaved_changes():
            steps.append(("Asset", self.asset_editor.save))
        if sequence and self._sequence_dirty:
            steps.append(("Sequence", self._save_sequence))
        if level:
            steps.append(("Level", self.save_level))
        saved = []
        for index, (name, save) in enumerate(steps):
            try:
                if not save():
                    if name == "Asset":
                        detail = self.asset_editor.diagnostics.text()
                        if self.asset_editor.compile_failed and not self.asset_editor.has_unsaved_changes():
                            raise RuntimeError("Source saved but compilation failed. " + detail)
                        raise RuntimeError(detail or "Review the Asset Editor diagnostics.")
                    raise RuntimeError("Cancelled or unavailable. Check the document and try again.")
            except Exception as exc:
                parts = [f"{name} save incomplete. {exc}"]
                if saved:
                    parts.append("Already saved • " + ", ".join(saved))
                if steps[index + 1:]:
                    parts.append("Skipped • " + ", ".join(label for label, _ in steps[index + 1:]))
                self._update_document_state_indicators()
                self._status("  ".join(parts))
                return False
            saved.append(name)
        self._update_document_state_indicators()
        self._status("Saved • " + ", ".join(saved) if saved else "No unsaved changes.")
        return True

    def save_all(self) -> bool:
        if self._pending_level_load_path:
            self._status("Save paused. Wait for the level to finish opening, then save again.")
            return False
        simulation = getattr(self, "_simulation_workspace", None)
        if simulation and simulation.has_unsaved_changes() and not simulation.save():
            self._status("Save paused. Resolve the changes in Physics and Simulation.")
            return False
        self.viewport._engine_world_settings = self.world_settings.settings()
        lifecycle = getattr(self.viewport, "_scene_lifecycle", None)
        level = bool(getattr(lifecycle, "dirty", False) or (self.current_level_path and lifecycle is None))
        return self._save_documents(asset=True, sequence=True, level=level)

    def _confirm_pending_edits(
        self, *, include_asset: bool = True, include_sequence: bool = True, for_play: bool = False,
    ) -> bool:
        """Resolve only the drafts this action would replace or leave out of Play."""
        from PySide6.QtWidgets import QMessageBox

        asset = include_asset and self.asset_editor.has_unsaved_changes()
        sequence = include_sequence and self._sequence_dirty
        if for_play and not asset and self.asset_editor.compile_failed:
            self._status("Play paused. Resolve the compilation error in the Asset Editor first.")
            return False
        if not asset and not sequence:
            return True
        names = []
        if asset:
            names.append(self.asset_editor._asset_display_name or "the open asset")
        if sequence:
            names.append(self._sequence_record.source_path.name if self._sequence_record else "the open sequence")
        buttons = QMessageBox.Save | QMessageBox.Cancel
        if not for_play:
            buttons |= QMessageBox.Discard
        purpose = "playing" if for_play else "switching documents"
        detail = " Play needs saved asset and sequence changes." if for_play else ""
        answer = QMessageBox.question(
            self, "Unsaved changes", f"Save {' and '.join(names)} before {purpose}?{detail}",
            buttons, QMessageBox.Cancel,
        )
        if answer == QMessageBox.Save:
            return self._save_documents(asset=asset, sequence=sequence, level=False)
        if not for_play and answer == QMessageBox.Discard:
            if asset:
                self.asset_editor.discard_changes()
            return True
        self._status("Cancelled. Your edits are still open.")
        return False

    def open_or_create_settings(self, type_id: str, name: str) -> bool:
        record = next((item for item in self.database.list_assets() if item.asset_type == type_id), None)
        if record is None:
            receipt = self.asset_browser.operations.create_asset(type_id, name, folder="Assets/Settings")
            record = self.database.asset(receipt.asset_id); self.asset_browser.refresh()
        if record is None: return False
        return self.open_asset(str(record.source_path), record.asset_type, record.asset_id)

    def open_asset(self, path: str, type_id: str, asset_id: str = "") -> bool:
        if type_id == "tc.procedural_simulation_graph" and asset_id:
            from tech_connector.game_engine.assets.simulation_asset_service import SimulationAssetService
            from tech_connector.game_engine.runtime.scientific_simulation import SCHEMA

            try:
                service = SimulationAssetService(self.project_root, self.database)
                graph = service.properties(asset_id).get("graph")
            except (KeyError, OSError, TypeError, ValueError) as exc:
                self._status(f"Cannot read the simulation graph. {exc}")
                return False
            if isinstance(graph, dict) and graph.get("schema") == SCHEMA:
                return self.show_simulation_workspace(asset_id)
        self._show_level_viewport()
        if type_id == "tc.level":
            opened = self.load_level(path)
            if opened and asset_id: self.editor_state.touch_asset(asset_id)
            return opened
        if type_id == "tc.level_sequence":
            if asset_id != self._sequence_asset_id or not self._sequence_dirty:
                record = self.database.asset(asset_id)
                values = self.sequence_service.properties(asset_id)
                if not self._confirm_pending_edits(include_asset=False):
                    return False
                self.sequence_editor.load_settings(values)
                self._sequence_asset_id = str(asset_id)
                self._sequence_record = record
                self._sequence_dirty = False
            self.sequence_dock.show()
            self.sequence_dock.raise_()
            self._status(f"Opened sequence {Path(path).name}")
            self.editor_state.touch_asset(asset_id)
            return True
        if self.asset_editor.asset_id != asset_id and self.asset_editor.has_unsaved_changes():
            target = self.database.asset(asset_id)
            if not target or not target.source_path.is_file() or not self.registry.descriptor(target.asset_type):
                self._status("The requested asset is unavailable. Your current edits are still open.")
                return False
            if not self._confirm_pending_edits(include_sequence=False):
                return False
        opened = self.asset_editor.open_asset(asset_id)
        if opened:
            prefab_mode = type_id == "tc.prefab"
            self._asset_editor_base_title = f"Prefab Mode — {Path(path).stem}" if prefab_mode else f"Asset Editor — {Path(path).stem}"
            self.asset_editor_dock.setWindowTitle(self._asset_editor_base_title)
            self.asset_editor_dock.show(); self.asset_editor_dock.raise_()
            if not self._asset_editor_dock_sized:
                self._asset_editor_dock_sized = True
                self.asset_editor.properties_toggle.setChecked(False)
                self.resizeDocks([self.asset_editor_dock],
                                 [min(520, max(340, int(self.width() * .38)))], Qt.Horizontal)
            if asset_id: self.editor_state.touch_asset(asset_id)
            if prefab_mode: self._status("Prefab opened in an isolated authoring stage. Inherited and overridden values remain explicit.")
        return bool(opened)

    def open_asset_id(self, asset_id: str) -> bool:
        record = self.database.asset(asset_id)
        return self.open_asset(str(record.source_path), record.asset_type, record.asset_id) if record is not None else False

    def open_asset_types(self, title: str, type_ids: tuple[str, ...]) -> bool:
        """Open a focused picker so tool menus remain useful on large projects."""
        picker = AssetPickerDialog(
            self.project_root, self.database, registry=self.registry, allowed_types=type_ids,
            recent_asset_ids=self.editor_state.recent_assets,
            context_asset_id=self.asset_browser._selected_asset_id(), title=title, parent=self,
        )
        picker.locateRequested.connect(self.locate_asset); picker.inspectRequested.connect(self.open_asset_id)
        if picker.exec() != QDialog.Accepted or not picker.selected_asset_id:
            return False
        return self.open_asset_id(picker.selected_asset_id)

    def map_feet_for_gameplay(self) -> None:
        rig = getattr(self.viewport, "editable_rig_graph", None)
        if not getattr(rig, "joints", None):
            self._status("Open a level with a skinned character or import a skeleton first.")
            return
        if not callable(getattr(self.viewport, "push_rig_undo_state", None)):
            self._status("Open the editable Garden viewport to map this skeleton.")
            return
        from .asset_editors.rigs import FootLockMappingDialog

        dialog = FootLockMappingDialog(rig, self)
        try:
            if dialog.exec() == QDialog.Accepted and dialog.apply_to(self.viewport):
                self._status("Updated foot mapping. Save the level and use Play in Editor to check contacts.")
        except ValueError as exc:
            self._status(str(exc))
        finally:
            dialog.deleteLater()

    def closeEvent(self, event) -> None:
        simulation = getattr(self, "_simulation_workspace", None)
        if simulation and simulation.isVisible() and not simulation.close():
            event.ignore()
            return
        super().closeEvent(event)

    def show_simulation_workspace(self, asset_id: str = "") -> bool:
        from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
        from .scientific_workspace import SimulationWorkspace

        dialog = getattr(self, "_simulation_workspace", None)
        if dialog is None:
            api = TCEditorAPI(self.project_root, database=self.database, registry=self.registry)
            dialog = self._simulation_workspace = SimulationWorkspace(api, self)
            dialog.saved.connect(lambda _key: self.asset_browser.refresh())
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        if asset_id:
            if not dialog.open_asset(asset_id):
                return False
            self.editor_state.touch_asset(asset_id)
        return True

    def show_animation_physics_qualification(self) -> None:
        dialog = getattr(self, "_animation_physics_qualification_dialog", None)
        if dialog is None:
            dialog = AnimationPhysicsQualificationDialog(self.project_root, self)
            self._animation_physics_qualification_dialog = dialog
        dialog.show(); dialog.raise_(); dialog.activateWindow()

    def quick_open_asset(self) -> bool:
        picker = AssetPickerDialog(
            self.project_root, self.database, registry=self.registry,
            recent_asset_ids=self.editor_state.recent_assets,
            context_asset_id=self.asset_browser._selected_asset_id(), title="Quick Open Asset", parent=self,
        )
        picker.locateRequested.connect(self.locate_asset); picker.inspectRequested.connect(self.open_asset_id)
        if picker.exec() != QDialog.Accepted or not picker.selected_asset_id:
            return False
        return self.open_asset_id(picker.selected_asset_id)

    def _rebuild_recent_menus(self) -> None:
        self.recent_assets_menu.clear(); self.recent_levels_menu.clear()
        asset_count = 0
        for asset_id in self.editor_state.recent_assets:
            record = self.database.asset(asset_id)
            if record is None: continue
            descriptor = self.registry.descriptor(record.asset_type)
            label = f"{record.source_path.stem} — {descriptor.display_name if descriptor else record.asset_type}"
            self.recent_assets_menu.addAction(label, lambda _checked=False, value=asset_id: self.open_asset_id(value)); asset_count += 1
        if not asset_count: self.recent_assets_menu.addAction("No recent assets").setEnabled(False)
        level_count = 0
        for path in self.editor_state.recent_levels:
            level_path = Path(path)
            if not level_path.is_file(): continue
            self.recent_levels_menu.addAction(level_path.stem, lambda _checked=False, value=path: self.load_level(value)); level_count += 1
        if not level_count: self.recent_levels_menu.addAction("No recent levels").setEnabled(False)
        self.recent_levels_menu.addSeparator(); self.recent_levels_menu.addAction("Clear Recent History", self._clear_recent_history)

    def _clear_recent_history(self) -> None:
        self.editor_state.clear_recent(); self._rebuild_recent_menus(); self._status("Cleared recent asset and level history.")

    def save_recovery_copy_now(self) -> bool:
        saver = getattr(self.viewport, "autosave_federated_scene", None)
        path = str(saver() or "") if callable(saver) else ""
        if path:
            self._status(f"Saved recovery copy: {Path(path).name}")
            self.recovery_center.refresh()
            return True
        self._status("No unsaved level changes require a recovery copy.")
        return False

    def _show_startup_recovery_if_needed(self) -> bool:
        self.recovery_center.refresh()
        if not self.recovery_center.has_actionable_recoveries(project_only=True): return False
        self.recovery_dock.show(); self.recovery_dock.raise_()
        self._status("Newer recovery data is available. Compare it with the saved source before restoring.")
        return True

    def set_autosave_interval(self, minutes: int) -> bool:
        timer = getattr(self.viewport, "scene_autosave_timer", None)
        if timer is None:
            self._status("This viewport does not expose scene autosave controls.")
            return False
        value = max(0, int(minutes))
        if value:
            timer.setInterval(value * 60_000); timer.start(); self._status(f"Level autosave set to every {value} minute(s).")
        else:
            timer.stop(); self._status("Level autosave disabled; manual recovery copies remain available.")
        return True

    def open_recovery_scene(self, path: str) -> bool:
        return self._open_level(path, show_viewport=True, play=False, recover=True)

    def _preview_asset(self, path: str, type_id: str, asset_id: str) -> None:
        if type_id == "tc.effect_system":
            previewer = getattr(self.viewport, "preview_effect_asset", None)
            if callable(previewer):
                try:
                    result = dict(previewer(path, asset_id) or {})
                except (OSError, TypeError, ValueError) as exc:
                    self._status(f"Could not preview Effect System: {exc}")
                    return
                self._status(str(result.get("message") or f"Previewing {Path(path).name} in Garden."))
                return
        if type_id in PLACEABLE_TYPES: self.place_asset(path, type_id, asset_id)
        else: self.open_asset(path, type_id, asset_id)

    def _control_effect_preview(self, action: str, payload: dict[str, Any]) -> None:
        """Route Effect Timeline transport into the authoritative Garden viewport."""
        record = self.database.asset(self.asset_editor.asset_id) if self.asset_editor.asset_id else None
        if record is None or record.asset_type != "tc.effect_system":
            self._status("Open an Effect System before using FX preview controls.")
            return
        active = dict(getattr(self.viewport, "_active_effect_asset", {}) or {})
        needs_preview = str(active.get("asset_id") or "") != str(record.asset_id)
        if needs_preview and action in {"play", "step", "reset", "start_cache"}:
            self._preview_asset(str(record.source_path), record.asset_type, record.asset_id)
        configure = getattr(self.viewport, "configure_simulation_playback", None)
        if callable(configure):
            configure(
                frame_rate=payload.get("frame_rate"),
                time_scale=payload.get("time_scale"),
                fixed_step=payload.get("fixed_step"),
            )
        if action == "configure":
            self._status(
                f"FX preview set to {float(payload.get('frame_rate', 30.0)):g} FPS at "
                f"{float(payload.get('time_scale', 1.0)):g}× in Garden."
            )
            return
        if action == "play":
            handler = getattr(self.viewport, "set_simulation_playing", None)
            if callable(handler): handler(True)
            self._status("Playing the Effect System in the existing Garden viewport.")
        elif action == "pause":
            handler = getattr(self.viewport, "set_simulation_playing", None)
            if callable(handler): handler(False)
            self._status("Effect preview paused.")
        elif action == "step":
            pause = getattr(self.viewport, "set_simulation_playing", None)
            if callable(pause): pause(False)
            handler = getattr(self.viewport, "step_simulation", None) or getattr(self.viewport, "step_active_simulation", None)
            if callable(handler): handler()
            self._status("Advanced the Effect System by one preview frame.")
        elif action == "reset":
            handler = getattr(self.viewport, "reset_simulation", None) or getattr(self.viewport, "reset_active_simulation", None)
            if callable(handler): handler()
            self._status("Reset the Effect System preview to its initial state.")
        elif action == "start_cache":
            handler = getattr(self.viewport, "start_simulation_cache_capture", None)
            if callable(handler):
                result = dict(handler(payload.get("frame_rate")) or {})
                self._status(
                    f"Recording the FX cache at {float(result.get('frame_rate', payload.get('frame_rate', 30.0))):g} FPS."
                )
        elif action == "stop_cache":
            handler = getattr(self.viewport, "stop_simulation_cache_capture", None)
            if callable(handler):
                result = dict(handler() or {})
                self._status(f"FX cache recording stopped with {int(result.get('frame_count', 0))} frame(s).")

    def _refresh_active_asset_preview(self, path: str, type_id: str, asset_id: str) -> None:
        if type_id in {"tc.material", "tc.material_instance"}:
            world = getattr(self.viewport, "_runtime_world_state", None) or {}
            linked = {
                source["asset_id"] for actor in world.get("entities", ())
                if isinstance(actor, dict) and isinstance(source := actor.get("surface_source"), dict)
                and source.get("asset_id")
            }
            # Unsaved actor copies are authoritative too. Include the parents of linked instances.
            if not self._pending_level_load_path and (
                not linked or (asset_id not in linked and asset_id not in self.database.dependency_closure(linked))
            ):
                return
            self._material_preview_revision += 1
            if self._mode == "play":
                self._status("Material saved. Stop and start Play again to use it in the running level.")
            self.camera_preview.invalidate_still()
        self.live_view.refresh()
        if type_id != "tc.effect_system":
            return
        active = dict(getattr(self.viewport, "_active_effect_asset", {}) or {})
        if str(active.get("asset_id") or "") != str(asset_id):
            return
        previewer = getattr(self.viewport, "preview_effect_asset", None)
        if not callable(previewer):
            return
        try:
            result = dict(previewer(path, asset_id) or {})
        except (OSError, TypeError, ValueError) as exc:
            self._status(f"Saved Effect System, but live refresh failed: {exc}")
            return
        self._status(str(result.get("message") or "Refreshed the active Effect System preview."))

    def _show_world_visualization(self, visualization: dict[str, Any]) -> None:
        handler = getattr(self.viewport, "set_world_production_visualization", None)
        if callable(handler):
            handler(dict(visualization))
        else:
            self.viewport._tc_world_visualization = dict(visualization)
            self.viewport._tc_world_brush_callback = self.asset_editor.apply_world_viewport_stroke
            canvas = getattr(self.viewport, "canvas", None)
            if canvas is not None and hasattr(canvas, "update"):
                canvas.update()
        kind = str(visualization.get("kind") or "world").replace("_", " ").title()
        self._status(f"{kind} visualization shown in the level viewport.")

    def place_asset(self, path: str, type_id: str, asset_id: str = "") -> bool:
        placer = getattr(self.viewport, "place_asset_from_browser", None)
        if not callable(placer): return False
        result = bool(placer({"path": str(path), "type_id": str(type_id), "asset_id": str(asset_id), "name": Path(path).name}))
        self._status(f"Placed {Path(path).name} in the active level." if result else f"Could not place {Path(path).name}.")
        return result

    def locate_asset(self, asset_id: str) -> bool:
        if not self.asset_browser.reveal_asset(asset_id):
            return False
        self.show_content_browser(focus_search=False)
        return True

    def show_content_browser(self, *, focus_search: bool = True) -> None:
        self._show_level_viewport()
        if self._viewport_focus_state is not None:
            self.toggle_viewport_focus()
        self._content_browser_requested = True
        self._responsive_auto_hidden_docks.discard(self.content_dock.objectName())
        self.content_dock.show()
        self.content_dock.raise_()
        self.resizeDocks([self.content_dock], [max(140, min(220, int(self.height() * .28)))], Qt.Vertical)
        target = self.asset_browser.search_edit if focus_search else (
            self.asset_browser.asset_grid if self.asset_browser.view_combo.currentData() == "thumbnails" else self.asset_browser.asset_tree
        )
        target.setFocus()

    def toggle_content_browser(self) -> None:
        if self.content_dock.isVisible():
            self._content_browser_requested = False
            self._responsive_auto_hidden_docks.discard(self.content_dock.objectName())
            self.content_dock.hide()
            self.viewport.setFocus()
        else:
            self.show_content_browser()

    def _content_browser_visibility_changed(self, visible: bool) -> None:
        self.content_browser_action.setChecked(visible)
        if visible:
            self._content_browser_requested = True
        elif self._viewport_focus_state is None and self.content_dock.objectName() not in self._responsive_auto_hidden_docks:
            self._content_browser_requested = False

    def show_dependency_explorer(self, asset_id: str = "") -> bool:
        selected_id = str(asset_id or self.asset_browser._selected_asset_id() or "")
        if not selected_id:
            self._status("Select an asset before opening the Dependency Explorer.")
            return False
        if not self.dependency_explorer.set_asset(selected_id):
            self._status("The selected asset is no longer available.")
            return False
        self.dependency_dock.show(); self.dependency_dock.raise_()
        self._status("Dependency Explorer updated from the asset database.")
        return True

    def show_asset_audit(self) -> bool:
        self.asset_audit_dock.show(); self.asset_audit_dock.raise_()
        started = self.asset_audit.refresh_async()
        if not started:
            self._status("The asset audit is already running.")
        return started

    def set_transform_tool(self, tool: str) -> None:
        value = str(tool).strip().lower()
        setter = getattr(self.viewport, "set_transform_tool", None)
        if callable(setter):
            setter(value)
        viewport_mode = getattr(self.viewport, "set_viewport_interaction_mode", None)
        if callable(viewport_mode):
            viewport_mode({
                "select": "Selection", "translate": "Translate",
                "rotate": "Rotate", "scale": "Scale",
            }.get(value, "Selection"))
        elif hasattr(self.viewport, "transform_mode"):
            self.viewport.transform_mode = value
        self._status(f"{value.title()} tool")

    def undo(self) -> None:
        focused = QApplication.focusWidget()
        if focused is not None and (focused is self.asset_editor or self.asset_editor.isAncestorOf(focused)):
            if self.asset_editor.undo(): self._status("Undid the last asset-editor change.")
            else: self._status("Nothing in the active asset editor can be undone.")
            return
        if focused is not None and (focused is self.asset_browser or self.asset_browser.isAncestorOf(focused)):
            if self.asset_browser.operations.can_undo: self.asset_browser.undo_last_operation()
            else: self._status("Nothing in the Content Browser can be undone.")
            return
        handler = getattr(self.viewport, "undo_viewer_action", None)
        if callable(handler): handler(); self._status("Undo")
        else: self._status("Nothing in the active viewport can be undone.")

    def redo(self) -> None:
        focused = QApplication.focusWidget()
        if focused is not None and (focused is self.asset_editor or self.asset_editor.isAncestorOf(focused)):
            if self.asset_editor.redo(): self._status("Redid the asset-editor change.")
            else: self._status("Nothing in the active asset editor can be redone.")
            return
        if focused is not None and (focused is self.asset_browser or self.asset_browser.isAncestorOf(focused)):
            self._status("Content Browser operations are recoverable with Undo; redo is not available after an asset rollback.")
            return
        handler = getattr(self.viewport, "redo_viewer_action", None)
        if callable(handler): handler(); self._status("Redo")
        else: self._status("Nothing in the active viewport can be redone.")

    def focus_selected(self) -> bool:
        handler = getattr(self.viewport, "focus_selected_scene_element", None)
        focused = bool(handler()) if callable(handler) else False
        self._status("Focused the selected level element." if focused else "Select a level element to focus it.")
        return focused

    def create_actor(self, actor_type: str) -> bool:
        handler = getattr(self.viewport, "create_level_actor", None)
        if not callable(handler): self._status("This viewport cannot create level actors."); return False
        actor = handler(actor_type); self._status(f"Created {actor.get('name') or 'actor'}"); return True

    def duplicate_selected_actor(self) -> bool:
        handler = getattr(self.viewport, "duplicate_selected_level_actors", None)
        if callable(handler): count = int(handler() or 0); duplicated = count > 0
        else:
            fallback = getattr(self.viewport, "duplicate_selected_level_actor", None); duplicated = bool(fallback()) if callable(fallback) else False; count = 1 if duplicated else 0
        self._status(f"Duplicated {count} selected actor(s)." if duplicated else "Select an unlocked native level actor to duplicate."); return duplicated

    def rename_selected_actor(self) -> bool:
        proxy = getattr(self.viewport, "_selected_scene_proxy", None)
        current = str(proxy.get("name") or "Actor") if proxy is not None and hasattr(proxy, "get") else "Actor"
        name, accepted = QInputDialog.getText(self, "Rename Actor", "Name", text=current)
        if not accepted: return False
        handler = getattr(self.viewport, "rename_selected_level_actor", None); renamed = bool(handler(name)) if callable(handler) else False
        self._status(f"Renamed actor to {name}." if renamed else "Select a native level actor to rename."); return renamed

    def delete_selected_actor(self) -> bool:
        handler = getattr(self.viewport, "delete_selected_level_actors", None)
        if callable(handler): count = int(handler() or 0); deleted = count > 0
        else:
            fallback = getattr(self.viewport, "delete_selected_level_actor", None); deleted = bool(fallback()) if callable(fallback) else False; count = 1 if deleted else 0
        self._status(f"Deleted {count} actor(s). Use Undo to restore them." if deleted else "Select an unlocked native level actor to delete."); return deleted

    def hide_selected_actors(self) -> bool:
        handler = getattr(self.viewport, "hide_selected_level_actors", None); count = int(handler() or 0) if callable(handler) else 0
        self._status(f"Hid {count} actor(s). Use Show All or Undo to restore them." if count else "Select one or more level actors to hide.")
        return count > 0

    def isolate_selected_actors(self) -> bool:
        handler = getattr(self.viewport, "isolate_selected_level_actors", None); count = int(handler() or 0) if callable(handler) else 0
        self._status(f"Isolated {count} actor(s)." if count else "Select one or more level actors to isolate.")
        return count > 0

    def show_all_actors(self) -> bool:
        handler = getattr(self.viewport, "show_all_level_actors", None); count = int(handler() or 0) if callable(handler) else 0
        self._status(f"Showing all {count} level actor(s)." if count else "There are no native level actors to show.")
        return count > 0

    def toggle_selected_actor_lock(self) -> bool:
        handler = getattr(self.viewport, "set_selected_level_actors_locked", None); count = int(handler(None) or 0) if callable(handler) else 0
        self.actor_details.refresh()
        self._status(f"Updated lock state for {count} actor(s)." if count else "Select one or more level actors to lock or unlock.")
        return count > 0

    def pilot_selected_camera(self) -> bool:
        handler = getattr(self.viewport, "pilot_selected_camera_actor", None); piloting = bool(handler()) if callable(handler) else False
        self._status("Piloting selected camera. Stop Piloting commits the view to the actor." if piloting else "Select a native Camera Actor to pilot.")
        return piloting

    def stop_piloting_camera(self) -> bool:
        handler = getattr(self.viewport, "stop_piloting_camera_actor", None); stopped = bool(handler(commit=True)) if callable(handler) else False
        self._status("Stopped piloting and committed the camera transform." if stopped else "No native camera is currently being piloted.")
        return stopped

    def save_camera_bookmark(self, slot: int) -> bool:
        handler = getattr(self.viewport, "save_camera_bookmark", None); saved = bool(handler(slot)) if callable(handler) else False
        self._status(f"Saved camera bookmark {slot}." if saved else "This viewport cannot save camera bookmarks.")
        return saved

    def recall_camera_bookmark(self, slot: int) -> bool:
        handler = getattr(self.viewport, "recall_camera_bookmark", None); recalled = bool(handler(slot)) if callable(handler) else False
        self._status(f"Recalled camera bookmark {slot}." if recalled else f"Camera bookmark {slot} has not been saved.")
        return recalled

    def create_actor_folder(self) -> bool:
        name, accepted = QInputDialog.getText(self, "New Actor Folder", "Folder name")
        handler = getattr(self.viewport, "create_actor_folder", None); created = bool(handler(name)) if accepted and callable(handler) else False
        if created: self._status(f"Created actor folder {name}.")
        return created

    def move_selection_to_folder(self) -> bool:
        folders = list(getattr(self.viewport, "_runtime_world_state", {}).get("editor_folders") or []); folder, accepted = QInputDialog.getItem(self, "Move Actors", "Folder", ["/ (Root)", *folders], 0, True)
        handler = getattr(self.viewport, "move_selected_level_actors_to_folder", None); count = int(handler("" if folder == "/ (Root)" else folder) or 0) if accepted and callable(handler) else 0
        return count > 0

    def parent_selection(self) -> bool:
        entities = [entity for entity in getattr(self.viewport, "_runtime_world_state", {}).get("entities") or () if isinstance(entity, dict)]; choices = [f"{entity.get('name') or 'Actor'} [{entity.get('entity_id')}]" for entity in entities]
        value, accepted = QInputDialog.getItem(self, "Parent Actors", "New parent", choices, 0, False)
        return self._parent_selection_to(value.rsplit("[", 1)[-1].rstrip("]")) if accepted and value else False

    def _parent_selection_to(self, parent_entity_id: str) -> bool:
        handler = getattr(self.viewport, "parent_selected_level_actors", None); return bool(handler(parent_entity_id)) if callable(handler) else False

    def offset_selection(self) -> bool:
        value, accepted = QInputDialog.getText(self, "Offset Selected Actors", "Translation X, Y, Z", text="0, 0, 0")
        if not accepted: return False
        try: values = tuple(float(part.strip()) for part in value.split(",")); assert len(values) == 3
        except (ValueError, AssertionError): self._status("Enter exactly three numeric values."); return False
        handler = getattr(self.viewport, "transform_selected_level_actors", None); return bool(handler(translation=values)) if callable(handler) else False

    def apply_selected_prefab_overrides(self) -> bool:
        entity = self.actor_details._entity(); instance = dict(entity.get("prefab_instance") or {}) if entity else {}; asset_id = str(instance.get("source_asset_id") or "")
        if not asset_id or bool(entity.get("editor_locked", False)): return False
        try: updated = self.prefab_service.apply_overrides(self.prefab_service.instantiate(asset_id, overrides=dict(instance.get("overrides") or {})))
        except (KeyError, ValueError, OSError) as exc: self._status(f"Could not apply Prefab overrides: {exc}"); return False
        entity["prefab_instance"].update(updated.to_dict()); getattr(self.viewport, "_scene_lifecycle").mark_dirty(); self.actor_details.refresh(); self._status("Applied instance overrides to the Prefab source."); return True

    def revert_selected_prefab_overrides(self) -> bool:
        entity = self.actor_details._entity(); instance = dict(entity.get("prefab_instance") or {}) if entity else {}; asset_id = str(instance.get("source_asset_id") or "")
        if not asset_id or bool(entity.get("editor_locked", False)): return False
        try: updated = self.prefab_service.revert_overrides(self.prefab_service.instantiate(asset_id, overrides=dict(instance.get("overrides") or {})))
        except (KeyError, ValueError, OSError) as exc: self._status(f"Could not revert Prefab overrides: {exc}"); return False
        entity["prefab_instance"].update(updated.to_dict()); getattr(self.viewport, "_scene_lifecycle").mark_dirty(); self.actor_details.refresh(); self._status("Reverted instance overrides to the Prefab source."); return True

    def compare_selected_prefab_instance(self) -> bool:
        entity = self.actor_details._entity(); instance = dict(entity.get("prefab_instance") or {}) if entity else {}
        if not instance: return False
        self.actor_details.refresh(); self.details_dock.show(); self.details_dock.raise_(); self.actor_details.prefab_overrides.setFocus()
        count = self.actor_details.prefab_overrides.topLevelItemCount()
        conflicts = sum(1 for index in range(count) if self.actor_details.prefab_overrides.topLevelItem(index).text(3).casefold() == "conflicted")
        self._status(f"Prefab comparison: {count} override{'s' if count != 1 else ''}, {conflicts} conflict{'s' if conflicts != 1 else ''}.")
        return True

    def unpack_selected_prefab_instance(self) -> bool:
        entity = self.actor_details._entity(); instance = dict(entity.get("prefab_instance") or {}) if entity else {}; source_id = str(instance.get("source_asset_id") or "")
        if entity is not None and source_id:
            try:
                resolved = self.prefab_service.instantiate(source_id, overrides=dict(instance.get("overrides") or {}), expand_nested=True)
                entity["prefab_instance"].update(resolved.to_dict())
            except (KeyError, IndexError, TypeError, ValueError, OSError) as exc:
                self._status(f"Could not resolve Prefab for unpacking: {exc}"); return False
        handler = getattr(self.viewport, "unpack_selected_prefab_instance", None)
        unpacked = int(handler() or 0) if callable(handler) else 0
        if unpacked:
            self.actor_details.refresh(); self._status(f"Unpacked Prefab into {unpacked} editable actor{'s' if unpacked != 1 else ''}.")
        else: self._status("Select an unlocked Prefab instance to unpack.")
        return unpacked > 0

    def _coordinate_space_changed(self) -> None:
        value = str(self.coordinate_space.currentData() or "world")
        handler = getattr(self.viewport, "change_transform_orientation_mode", None)
        if callable(handler): handler("Object" if value == "object" else value.title())
        else: self.viewport.transform_orientation_mode = value
        self._status(f"Transform space: {'Local' if value == 'object' else value.title()}")

    def _pivot_mode_changed(self) -> None:
        mode = str(self.pivot_mode.currentData() or "object")
        handler = getattr(self.viewport, "configure_transform_pivot", None)
        if callable(handler): handler(mode)
        self._status(f"Transform pivot: {mode.replace('_', ' ')}")

    def center_selected_pivot(self) -> bool:
        handler = getattr(self.viewport, "center_selected_transform_pivot", None)
        centered = bool(handler()) if callable(handler) else False
        if centered: self.pivot_mode.setCurrentIndex(self.pivot_mode.findData("custom"))
        self._status("Centered the custom pivot on the selected actor." if centered else "Select an actor to center its pivot.")
        return centered

    def _transform_snap_changed(self) -> None:
        move = float(self.move_snap.currentData() or 0.0); rotate = float(self.rotate_snap.currentData() or 0.0); scale = float(self.scale_snap.currentData() or 0.0)
        handler = getattr(self.viewport, "configure_transform_snapping", None)
        target = str(self.snap_target.currentData() or "increment")
        if callable(handler):
            handler(translation=move, rotation=rotate, scale=scale)
            if hasattr(self.viewport, "_transform_snap_settings"): handler(enabled=any(value > 0.0 for value in (move, rotate, scale)), target=target)
        placement = getattr(self.viewport, "configure_asset_placement", None)
        if callable(placement): placement(grid_snap=move > 0.0, grid_size=move if move > 0.0 else None)
        enabled = [name for name, value in (("move", move), ("rotate", rotate), ("scale", scale)) if value > 0.0]
        self._status("Snapping: " + (", ".join(enabled) if enabled else "off"))

    def _view_mode_changed(self) -> None:
        mode = str(self.view_mode.currentData() or "lit")
        wire = mode == "wireframe"; shader = mode == "lit"; resolved = mode == "resolved"
        for name, checked in (("wire_btn", wire), ("shader_mode_btn", shader), ("resolved_shaded_btn", resolved)):
            button = getattr(self.viewport, name, None)
            if button is not None and hasattr(button, "setChecked"): button.setChecked(checked)
        if not hasattr(self.viewport, "wire_btn"):
            handler = getattr(self.viewport, "toggle_wireframe_display", None)
            if callable(handler): handler(wire)
        self.viewport._engine_view_mode = mode
        self._status(f"Viewport: {self.view_mode.currentText()}")

    def set_mode(self, mode: str) -> bool:
        request_started = time.perf_counter()
        value = str(mode).casefold()
        if value not in {"edit", "simulate", "play"}: raise ValueError(f"Unknown engine mode: {mode}")
        if value == "play" and self._mode == "play":
            self._status("Play is already active. Press F8 to stop.")
            return False
        if self._pending_level_load_path and value != "edit":
            self._status("Wait for the selected level to open before starting a session.")
            return False
        if value != "edit":
            self.camera_preview.dismiss()
        play_request: object = self.current_level_path
        if value == "play":
            if not self._confirm_pending_edits(for_play=True):
                return False
            path = str(self.current_level_path or "")
            if not path or not Path(path).is_file():
                if not self.save_level(): return False
                path = str(self.current_level_path or "")
            lifecycle = getattr(self.viewport, "_scene_lifecycle", None)
            builder = (
                getattr(self.viewport, "build_play_in_editor_document", None)
                or getattr(self.viewport, "build_federated_scene_document", None)
            )
            if lifecycle is not None and bool(getattr(lifecycle, "dirty", False)) and callable(builder):
                # Unreal-style PIE uses an isolated in-memory copy. Do not
                # synchronously rewrite the authoritative archive or publish
                # live DCC state just to press Play.
                snapshot_started = time.perf_counter()
                document = builder()
                from tech_connector.services.ui_performance_service import observe_ui_latency
                observe_ui_latency("pie.snapshot", (time.perf_counter() - snapshot_started) * 1000.0)
                play_request = {
                    "scene_path": path,
                    "document": document,
                    "blobs": dict(getattr(self.viewport, "_federated_scene_blobs", {}) or {}),
                    "snapshot_key": f"{Path(path).resolve()}:{int(getattr(lifecycle, 'revision', 0) or 0)}",
                }
                if self._material_preview_revision:
                    play_request["snapshot_key"] += f":surfaces-{self._material_preview_revision}"
            elif self.live_view.renderer != DEFAULT_RENDERER:
                play_request = {"scene_path": path}
            else:
                # Keep the historical plain-path signal for saved levels on the default backend.
                play_request = path
            if isinstance(play_request, dict):
                play_request["renderer"] = self.live_view.renderer
        simulator = getattr(self.viewport, "set_simulation_playing", None)
        if callable(simulator): simulator(value == "simulate")
        self._mode = value; self._paused = False; self.modeChanged.emit(value); self.runtimeStateChanged.emit(value)
        self.edit_action.setChecked(value == "edit"); self.simulate_action.setChecked(value == "simulate"); self.play_action.setChecked(value == "play")
        self._update_runtime_controls()
        self._status({"edit": "Editing the authoritative level.", "simulate": "Simulating physics and effects in the editor viewport.", "play": "Requesting Play in Editor for an isolated copy..."}[value])
        if value == "play":
            self.playRequested.emit(play_request)
            from tech_connector.services.ui_performance_service import observe_ui_latency
            observe_ui_latency("pie.request", (time.perf_counter() - request_started) * 1000.0)
        return True

    def pause(self) -> None:
        if self._mode != "simulate":
            self._status("Pause and frame-step are available for in-editor simulation; standalone Play is controlled in its player window.")
            self.pause_action.setChecked(False)
            return
        self._paused = not self._paused
        simulator = getattr(self.viewport, "set_simulation_playing", None)
        if callable(simulator): simulator(not self._paused)
        self.runtimeStateChanged.emit("paused" if self._paused else "simulate")
        self._update_runtime_controls()
        self._status("Simulation paused. Step advances one frame." if self._paused else "Simulation resumed.")

    def step(self) -> None:
        if self._mode != "simulate":
            self._status("Frame Step is available while using Simulate.")
            return
        if not self._paused:
            self._paused = True
            simulator = getattr(self.viewport, "set_simulation_playing", None)
            if callable(simulator): simulator(False)
        stepper = getattr(self.viewport, "step_simulation", None) or getattr(self.viewport, "advance_simulation", None)
        if callable(stepper):
            try: stepper()
            except TypeError: stepper(1.0 / 60.0)
        self.runtimeStateChanged.emit("paused")
        self._update_runtime_controls()
        self._status("Advanced one simulation frame.")

    def stop(self) -> None:
        if self._level_to_play:
            self._level_to_play = ""
            self.game_home.show_loading(self._pending_level_load_path, False)
            self._update_runtime_controls()
            self._status("Play cancelled. The level will still open for editing.")
            return
        if self._mode == "play": self.stopRequested.emit()
        simulator = getattr(self.viewport, "set_simulation_playing", None)
        if callable(simulator): simulator(False)
        self.set_mode("edit")

    def eject(self) -> None:
        if self._mode != "play":
            self._status("Eject is available while a standalone Play session is running.")
            return
        self.ejectRequested.emit()
        self.set_mode("edit")
        self._status("Ejected to the editor. The standalone play session is still running.")

    def reset_runtime(self) -> None:
        path = self.current_level_path
        if self._mode == "play":
            self._status("Restarting the standalone play session from the saved level.")
            self.resetRequested.emit(path)
            return
        resetter = getattr(self.viewport, "reset_simulation", None)
        if callable(resetter):
            resetter()
        elif path:
            self.load_level(path)
        if self._mode == "simulate":
            self._paused = False
            simulator = getattr(self.viewport, "set_simulation_playing", None)
            if callable(simulator): simulator(True)
        self.runtimeStateChanged.emit(self._mode)
        self._update_runtime_controls()
        self._status("Simulation reset to the saved level." if path else "There is no saved level to reset.")

    def _sync_player_status(self, state: str, message: str) -> None:
        # A launch request is asynchronous. Follow the player's exit and
        # failure events even when the user closes its window directly.
        if state in {"error", "ready"} and self._mode == "play":
            self.set_mode("edit")
        if state == "launching":
            self.runtime_state_label.setText(" STARTING ")
            self.reset_action.setEnabled(False)
        elif state == "playing" and self._mode == "play":
            self._update_runtime_controls()
        self._status(str(message))

    def _update_runtime_controls(self) -> None:
        active = self._mode in {"simulate", "play"}
        simulating = self._mode == "simulate"
        self.pause_action.setEnabled(simulating)
        self.pause_action.setChecked(simulating and self._paused)
        self.pause_action.setText("Resume" if simulating and self._paused else "Pause")
        self.step_action.setEnabled(simulating)
        self.stop_action.setEnabled(active or bool(self._level_to_play))
        home = getattr(self, "game_home", None)
        if home is not None:
            home.play_button.setEnabled(not active and not self._pending_level_load_path and home.view_level_button.isEnabled())
            home.make_template_button.setEnabled(not active and not self._pending_level_load_path)
            home.open_level_button.setEnabled(not active and not self._pending_level_load_path)
        ready = not self._pending_level_load_path and not active
        if hasattr(self, "preview_camera_action"):
            self.preview_camera_action.setEnabled(ready)
            self.world_settings.preview_camera.setEnabled(ready)
        if hasattr(self, "new_game_action"):
            self.new_game_action.setEnabled(ready)
            self.open_level_action.setEnabled(ready)
            self.view_level_action.setEnabled(ready and home.view_level_button.isEnabled())
        self.play_action.setEnabled(ready)
        self.simulate_action.setEnabled(not self._pending_level_load_path and self._mode != "play")
        self.eject_action.setEnabled(self._mode == "play")
        self.reset_action.setEnabled(active or bool(self.current_level_path))
        state = "PAUSED" if self._paused else {"edit": "EDIT", "simulate": "SIMULATE", "play": "PLAY"}[self._mode]
        colors = {"EDIT": ("#b8c7d1", "#1d2730"), "SIMULATE": ("#ffd37a", "#3b2c0d"), "PLAY": ("#8ff0ae", "#10351d"), "PAUSED": ("#91c9ff", "#102c46")}
        foreground, background = colors[state]
        self.runtime_state_label.setText(f" {state} ")
        self.runtime_state_label.setStyleSheet(f"font-weight:700; color:{foreground}; background:{background}; padding:3px 8px; border-radius:3px;")

    def toggle_sequence_playback(self) -> None:
        if not self._sequence_asset_id: self._status("Open a Level Sequence first."); return
        if self._sequence_timer.isActive(): self._sequence_timer.stop(); self.sequence_play_action.setText("Play Sequence")
        else:
            fps = max(1, self.sequence_editor.fps.value()); self._sequence_timer.start(round(1000 / fps)); self.sequence_play_action.setText("Pause Sequence")

    def _advance_sequence(self) -> None:
        self.sequence_editor._advance(); frame = self.sequence_editor.frame.value()
        try:
            result = self.sequence_director.tick(self._sequence_asset_id, frame)
            camera = result.active_camera or {}; self._status(f"Sequence frame {frame}" + (f" • Camera: {camera.get('name', 'cut')}" if camera else ""))
        except (KeyError, ValueError) as exc: self._status(f"Sequence preview: {exc}")

    def _apply_sequence_command(self, command: SequenceRuntimeCommand) -> None:
        handler = getattr(self.viewport, "apply_level_sequence_command", None)
        if callable(handler): handler(command.to_dict())
        self.output_log.appendPlainText(f"[{command.operation}] {Path(command.level_source).name} weight={command.weight:.3f}")

    def _sequence_changed(self) -> None:
        if self._sequence_asset_id: self._sequence_dirty = True; self.status_label.setText("Sequence has unsaved changes • Save All to keep them")

    def _update_document_state_indicators(self) -> tuple[str, ...]:
        lifecycle = getattr(self.viewport, "_scene_lifecycle", None)
        level_dirty = bool(lifecycle is not None and getattr(lifecycle, "dirty", False))
        asset_dirty = self.asset_editor.has_unsaved_changes()
        dirty = tuple(name for name, changed in (("Level", level_dirty), ("Asset", asset_dirty), ("Sequence", self._sequence_dirty)) if changed)
        if dirty == getattr(self, "_last_document_state", None):
            return dirty
        self._last_document_state = dirty
        self.document_state_label.setText("Unsaved: " + ", ".join(dirty) if dirty else "Saved")
        self.document_state_label.setStyleSheet("color:#ffd37a; font-weight:700; padding:0 6px;" if dirty else "color:#8fa2ae; padding:0 6px;")
        self.setWindowTitle(f"The Garden — {self.project_root.name}{' *' if dirty else ''}")
        self.asset_editor_dock.setWindowTitle(self._asset_editor_base_title + (" *" if asset_dirty else ""))
        self.sequence_dock.setWindowTitle("Sequence Editor *" if self._sequence_dirty else "Sequence Editor")
        return dirty

    def preview_game_camera(self) -> None:
        """Show a single native render without entering Play or saving edits."""
        if self._mode != "edit" or self._pending_level_load_path:
            self._status("Open a level in Edit mode to preview the game camera.")
            return
        if not self.current_level_path or not Path(self.current_level_path).is_file():
            self._status("Open or save a level first. A preview needs the level's asset location.")
            return
        if self.central_pages.currentWidget() is self.game_home:
            self._show_level_viewport()
        self.camera_preview.request()

    def _show_lighting(self) -> None:
        self.world_settings_dock.show()
        self.world_settings_dock.raise_()
        if self.world_settings_dock.width() < 280 and not self.world_settings_dock.isFloating():
            self.resizeDocks([self.world_settings_dock], [min(400, self.width() // 3)], Qt.Horizontal)
        self.world_settings_dock.widget().verticalScrollBar().setValue(0)
        self.world_settings.look.preset.setFocus()

    def _world_settings_changed(self, *, look_only: bool = False) -> None:
        previous_world = getattr(self.viewport, "_runtime_world_state", None)
        previous_revision = _revision(self.viewport)
        self.viewport._engine_world_settings = self.world_settings.settings()
        self.viewport._runtime_world_state = self.world_settings.apply_to_runtime_world(
            previous_world, look_only=look_only,
        )
        sync = getattr(self.viewport, "sync_gpu_viewport", None)
        if callable(sync): sync(full=False)
        lifecycle = getattr(self.viewport, "_scene_lifecycle", None)
        if lifecycle is not None and hasattr(lifecycle, "mark_dirty"): lifecycle.mark_dirty()
        self.live_view.lighting_edited(previous_world, previous_revision)
        self.status_label.setText("Level settings updated • Save All to keep changes")

    def _status(self, message: str) -> None:
        text = str(message or ""); self.status_label.setText(text); self.output_log.appendPlainText(text); self.statusMessage.emit(text)

    def _command_unavailable_reason(self, action: QAction) -> str:
        """Explain Garden prerequisites without running the action or loading project assets."""
        if action in (self.pick_object_action, self.move_object_action, self.view_level_action,
                      self.open_level_action, self.new_game_action):
            if self._pending_level_load_path:
                return "Wait for the selected level to finish opening."
            if self._mode != "edit":
                return "Stop the current session with F8 first."
            if action is self.view_level_action and not self.game_home.view_level_button.isEnabled():
                return "Open a level or create a template first."
            if action in (self.pick_object_action, self.move_object_action) and (
                self.central_pages.currentWidget() is self.game_home and not self.current_level_path
            ):
                return "Choose View Level or create a template first."
        if action is self.sequence_play_action and not self._sequence_asset_id:
            return "Open a Level Sequence first using Quick Open Asset (Ctrl+P)."
        if action in (self.play_action, self.simulate_action) and self._pending_level_load_path:
            return "Wait for the selected level to finish opening."
        if action is self.play_action and self._mode == "edit":
            if self.central_pages.currentWidget() is self.game_home and not self.game_home.view_level_button.isEnabled():
                return "Create a game template or use File > Open Level first."
        if action in (self.duplicate_action, self.rename_action, self.delete_action, self.lock_action,
                      self.hide_action, self.isolate_action):
            selection = getattr(self.viewport, "selected_level_actor_proxies", None)
            if callable(selection) and not selection():
                return "Select a level actor in the World Outliner first."
        if action.isEnabled():
            return ""
        if action in (self.pause_action, self.step_action):
            if self._mode == "play":
                return "Stop the game with F8, then start Simulate with Alt+S."
            return "Start Simulate with Alt+S to control the viewport simulation."
        if action in (self.play_action, self.simulate_action):
            return "Stop the active session with F8 first."
        if action is self.stop_action:
            return "Start Play in Editor (Alt+P) or Simulate (Alt+S) first."
        if action is self.eject_action:
            return "Start Play in Editor with Alt+P before ejecting."
        if action is self.reset_action:
            return "Wait for the player to start." if self._mode == "play" else "Open a level or start Simulate first."
        return ""

    def _command_palette_actions(self) -> list[tuple[str, str, QAction]]:
        commands: list[tuple[str, str, QAction]] = []
        seen: set[int] = set()
        # PySide ties a submenu's Python children to its menu action. Letting
        # that wrapper die during traversal invalidates the commands we just
        # collected. Retain the current tree only, including nested menus.
        menu_refs = []

        def collect(menu: QMenu | QToolBar, category: str) -> None:
            for action in menu.actions():
                submenu = action.menu()
                label = action.text().replace("&", "").strip()
                if submenu is not None:
                    menu_refs.append((action, submenu))
                    collect(submenu, f"{category} / {label}")
                elif label and not action.isSeparator() and id(action) not in seen:
                    seen.add(id(action))
                    commands.append((category, label, action))

        for top_action in self.menuBar().actions():
            menu = top_action.menu()
            if menu is not None:
                menu_refs.append((top_action, menu))
                collect(menu, top_action.text().replace("&", "").strip())
        for toolbar in self.findChildren(QToolBar, options=Qt.FindDirectChildrenOnly):
            collect(toolbar, toolbar.windowTitle() or "Toolbar")
        self._command_menu_refs = menu_refs
        return commands

    def _guide_object_edit(self, tool: str) -> None:
        """Restore the needed panels even when the viewport had focus or the tab was narrow."""
        if self._pending_level_load_path or self._mode != "edit":
            self._status("Wait for the level to open or stop the current session before editing.")
            return
        if self.central_pages.currentWidget() is self.game_home and not self.current_level_path:
            self._status("Choose View Level or create a template before selecting an object.")
            return
        self._show_level_viewport()
        if self._viewport_focus_state is not None:
            self.toggle_viewport_focus()
        self.tool_actions[tool].trigger()
        selection = getattr(self.viewport, "selected_level_actor_proxies", None)
        selected = callable(selection) and bool(selection())
        choose = tool == "select" or not selected
        dock = self.world_outliner_dock if choose else self.details_dock
        self._responsive_auto_hidden_docks.discard(dock.objectName())
        dock.show()
        dock.raise_()
        if choose:
            dock.widget().setFocus(Qt.ShortcutFocusReason)
            hint = "Pick an object in the World Outliner. Press F to frame it, then W to move."
        else:
            self.actor_details.request_refresh()
            hint = "Drag a move arrow, or edit Location in Details and click Apply Actor Changes. Ctrl+Z undoes."
        self._status(hint)

    def show_command_palette(self) -> None:
        home = self.central_pages.currentWidget() is self.game_home
        if self._pending_level_load_path:
            hint = "Opening the selected level. The editing tools will be ready when it finishes."
            actions = (self.stop_action,) if self._level_to_play else (self.game_home_action,)
        elif self._mode != "edit":
            hint = "Return to Garden and press F8 to stop. Your edits stay in the editor."
            actions = (self.stop_action, self.game_home_action)
        elif home and not self.current_level_path:
            hint = "Start with a game template or open a saved level. Type to search all commands."
            first = self.view_level_action if self.game_home.view_level_button.isEnabled() else self.new_game_action
            actions = (first, self.open_level_action, self.quick_open_action)
        else:
            hint = "Pick an object, move it, then try the change in Play. Ctrl+S saves your edits."
            actions = (self.pick_object_action, self.move_object_action, self.play_action, self.quick_open_action)
        world = getattr(self.viewport, "_runtime_world_state", None) or {}
        guide = world.get("player_experience")
        if isinstance(guide, dict) and guide.get("hud_hint") and not self._pending_level_load_path:
            hint = str(guide["hud_hint"])
        self.command_palette.show_palette(suggested=actions, guidance=hint)


    def _asset_browser_busy_changed(self, busy: bool, message: str) -> None:
        if not hasattr(self, "activity_label"):
            return
        self.activity_label.setText(f"● {message}" if busy else "")
        self.activity_label.setVisible(bool(busy))
        if not hasattr(self, "task_center"):
            return
        if busy:
            self.task_center.begin("asset_scan", "Scan project assets", category="assets")
        else:
            self.task_center.finish("asset_scan", message="Asset scan complete.")

    def _asset_audit_busy_changed(self, busy: bool, message: str) -> None:
        if hasattr(self, "activity_label"):
            self.activity_label.setText(f"● {message}" if busy else "")
            self.activity_label.setVisible(bool(busy))
        if busy and hasattr(self, "task_center"):
            self.task_center.begin("asset_audit", "Audit project assets", category="assets")

    def _asset_audit_completed(self, succeeded: bool, message: str) -> None:
        if hasattr(self, "task_center"):
            self.task_center.finish("asset_audit", state="complete" if succeeded else "failed", message=message)

    def _cancel_background_task(self, task_id: str) -> None:
        if str(task_id).startswith("build:"):
            self.build_panel.cancel()
        elif str(task_id).startswith("import:"):
            self.asset_browser.cancel_background_task(task_id)

    def _pause_background_task(self, task_id: str) -> None:
        if str(task_id).startswith("build:"):
            self.build_panel.pause()

    def _resume_background_task(self, task_id: str) -> None:
        if str(task_id).startswith("build:"):
            self.build_panel.resume_last()

    def _retry_background_task(self, task_id: str) -> None:
        if str(task_id).startswith("build:"):
            self.build_panel.resume_last()
        else:
            self.asset_browser.retry_background_task(task_id)

    def _reveal_task_path(self, path: str) -> bool:
        target = Path(str(path)).expanduser().resolve()
        if not target.is_dir(): target = target.parent
        while not target.exists() and target != target.parent: target = target.parent
        opened = bool(target.exists() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))))
        self._status(f"Opened {target}." if opened else f"Could not reveal task location: {path}")
        return opened

    def _profile_ready(self, path: str) -> None:
        self.profiler_panel.watch(path); self.profiler_dock.show(); self.profiler_dock.raise_()

    def reset_layout(self) -> None:
        self._viewport_focus_state = None
        self.viewport_focus_action.setText("Focus Viewport")
        self._content_browser_requested = False
        self._responsive_auto_hidden_docks.clear()
        for dock in (self.world_outliner_dock, self.details_dock): dock.show()
        self.content_dock.hide()
        self.addDockWidget(Qt.LeftDockWidgetArea, self.world_outliner_dock); self.addDockWidget(Qt.RightDockWidgetArea, self.details_dock); self.addDockWidget(Qt.BottomDockWidgetArea, self.content_dock)
        self._size_default_docks()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.live_view.update_view()
        if not self._default_docks_sized:
            self._default_docks_sized = True
            QTimer.singleShot(0, self._size_default_docks)
        self._responsive_layout_timer.start(0)

    def hideEvent(self, event) -> None:
        self.live_view.stop()
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # A dock transition can emit several resize events in one event turn.
        # Coalesce them so the viewport is laid out once instead of repeatedly.
        self._responsive_layout_timer.start(0)

    def _apply_responsive_layout(self) -> None:
        """Keep the level viewport usable when Garden is embedded in a short tab."""
        if self._viewport_focus_state is not None or not hasattr(self, "content_dock"):
            return
        rules = (
            (self.content_dock, self.height() < 480 or (self.height() < 700 and not self._content_browser_requested)),
            (self.details_dock, self.width() < 1180),
            (self.world_outliner_dock, self.width() < 860),
        )
        for dock, constrained in rules:
            name = dock.objectName()
            if constrained:
                if dock.isVisible():
                    self._responsive_auto_hidden_docks.add(name)
                    dock.hide()
            elif name in self._responsive_auto_hidden_docks:
                self._responsive_auto_hidden_docks.discard(name)
                dock.show()
        if self.content_dock.isVisible():
            self.resizeDocks(
                [self.content_dock],
                [max(140, min(220, int(self.height() * .23)))],
                Qt.Vertical,
            )

    def _size_default_docks(self) -> None:
        if self._viewport_focus_state is not None:
            return
        side_budget = max(560, int(self.width() * .43))
        self.resizeDocks([self.world_outliner_dock, self.details_dock],
                         [min(220, int(side_budget * .36)), min(420, int(side_budget * .64))], Qt.Horizontal)
        self.resizeDocks([self.content_dock], [max(140, min(220, int(self.height() * .23)))], Qt.Vertical)
        self._apply_responsive_layout()

    def toggle_viewport_focus(self) -> None:
        if self._viewport_focus_state is None:
            self._viewport_focus_state = bytes(self.saveState())
            for dock in self.findChildren(QDockWidget):
                dock.hide()
            self.viewport_focus_action.setText("Restore Panels")
            self._status("Level viewport expanded. Use Restore Panels or Ctrl+Shift+F to return.")
        else:
            state = self._viewport_focus_state
            self._viewport_focus_state = None
            self.restoreState(QByteArray(state))
            self.viewport_focus_action.setText("Focus Viewport")
            self._status("Editor panels restored.")
        self.viewport.setFocus()

    def save_layout_state(self) -> bytes:
        return bytes(self.saveState())

    def restore_layout_state(self, state: bytes | QByteArray) -> bool:
        return self.restoreState(QByteArray(state))
