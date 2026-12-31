"""The Garden landing page. Keep template previews independent of the live viewport."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QBoxLayout, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)

from tech_connector.ui.game_engine.template_layout_preview import TemplateLayoutPreview


class GardenGameHome(QWidget):
    """Plain-language entry screen for creating, viewing, and playing a game."""

    makeTemplateRequested = Signal()
    viewLevelRequested = Signal()
    playRequested = Signal()
    openLevelRequested = Signal()
    openReadinessRequested = Signal()
    searchRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("GardenGameHome")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            "QWidget#GardenGameHome { background:#0b1117; border:0; }"
            "QWidget#GardenGameHome QLabel { background:transparent; border:0; }"
            "QWidget#GardenGameHome QPushButton { background:#18242d; color:#eaf5fb; border:1px solid #304653; "
            "border-radius:6px; padding:9px 16px; font-weight:600; }"
            "QWidget#GardenGameHome QPushButton:hover { background:#223441; border-color:#4c7185; }"
            "QWidget#GardenGameHome QPushButton:disabled { background:#111a20; color:#60727c; border-color:#26343c; }"
        )
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # The Garden shares vertical space with the expandable Chat panel.  Do
        # not let Qt satisfy a short window by crushing the home cards down to
        # a few pixels: preserve their usable height and scroll the home
        # surface instead.  The viewport remains warm behind this overlay.
        shell = QVBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        self.home_scroll = QScrollArea(self)
        self.home_scroll.setObjectName("GardenHomeScroll")
        self.home_scroll.setWidgetResizable(True)
        self.home_scroll.setFrameShape(QFrame.NoFrame)
        self.home_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.home_scroll.setStyleSheet(
            "QScrollArea#GardenHomeScroll { background:#0b1117; border:0; }"
            "QScrollArea#GardenHomeScroll > QWidget > QWidget { background:#0b1117; }"
        )
        self.home_content = QWidget(self.home_scroll)
        self.home_content.setObjectName("GardenHomeContent")
        self.home_content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.home_scroll.setWidget(self.home_content)
        shell.addWidget(self.home_scroll)

        self._preview_kind = ""
        self._narrow = self._stack_buttons = None
        root = QVBoxLayout(self.home_content)
        root.setContentsMargins(32, 24, 32, 24)
        root.setSpacing(12)
        root.addStretch(1)

        self._add_home_heading(root)
        self._add_current_level_card(root)
        self._add_first_edit(root)
        self._add_production_readiness(root)
        self.set_level()

        root.addStretch(2)

        self.make_template_button.clicked.connect(self.makeTemplateRequested)
        self.view_level_button.clicked.connect(self.viewLevelRequested)
        self.play_button.clicked.connect(self.playRequested)
        self.open_level_button.clicked.connect(self.openLevelRequested)
        self.readiness_button.clicked.connect(self.openReadinessRequested)

    def _add_home_heading(self, root) -> None:
        eyebrow = QLabel("THE GARDEN", self)
        eyebrow.setStyleSheet("color:#75d8ff; font-size:12px; font-weight:700; letter-spacing:2px;")
        root.addWidget(eyebrow)
        title = self.heading = QLabel("Start a game", self)
        title.setWordWrap(True)
        title.setStyleSheet("font-size:30px; font-weight:750; color:#eef8ff;")
        root.addWidget(title)
        subtitle = self.intro = QLabel("", self)
        subtitle.setWordWrap(True)
        subtitle.setMaximumWidth(760)
        subtitle.setStyleSheet("font-size:14px; color:#a9bdca;")
        root.addWidget(subtitle)

    def _add_current_level_card(self, root) -> None:
        self.level_card = QFrame(self)
        self.level_card.setObjectName("GardenCurrentLevelCard")
        self.level_card.setStyleSheet(
            "QFrame#GardenCurrentLevelCard { background:#14212a; border:1px solid #2a4353; border-radius:8px; }"
        )
        self.level_card.setMinimumHeight(76)
        self.level_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.card_layout = QHBoxLayout(self.level_card)
        self.card_layout.setContentsMargins(20, 18, 20, 18)
        self.card_layout.setSpacing(20)
        card = QVBoxLayout()
        card.setSpacing(9)
        self.card_layout.addLayout(card, 6)
        self.level_heading = self._label("", "#eef8ff", "font-size:19px; font-weight:700;")
        self.level_detail = self._label("", "#bbd1dd")
        self.first_play = self._label("", "#95e1cd")
        for label in (self.level_heading, self.level_detail, self.first_play):
            card.addWidget(label)
        card.addSpacing(5)
        self._add_level_actions(card)
        self.preview = TemplateLayoutPreview(self.level_card)
        self.preview.setMinimumWidth(320)
        self.card_layout.addWidget(self.preview, 5)
        root.addWidget(self.level_card)

    def _label(self, text, color, style=""):
        label = QLabel(text, self)
        label.setWordWrap(True)
        label.setTextFormat(Qt.PlainText)
        label.setStyleSheet(f"color:{color}; {style}")
        label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        return label

    def _add_first_edit(self, root):
        title = self._label("Your first edit", "#eef8ff", "font-size:16px; font-weight:700;")
        root.addWidget(title)
        self.steps = QHBoxLayout()
        self.steps.setSpacing(14)
        root.addLayout(self.steps)
        for number, heading, body in (
            ("01", "Choose an object", "Open the level. Pick an object in the World Outliner and press F to frame it."),
            ("02", "Move it", "Press W and drag an arrow. Ctrl+Z undoes the move. For exact values, use Details and Apply Actor Changes."),
            ("03", "Try it in game", "Press Alt+P to play a copy. Back in Garden, press F8 to stop. Ctrl+S saves your edits."),
        ):
            step = QFrame(self)
            step.setObjectName("FirstEditStep")
            step.setStyleSheet("QFrame#FirstEditStep {background:#101a21; border:1px solid #233844; border-radius:7px;}")
            layout = QVBoxLayout(step)
            layout.setContentsMargins(15, 13, 15, 14)
            layout.setSpacing(6)
            layout.addWidget(self._label(number + "    " + heading, "#83dcf7", "font-weight:700;"))
            layout.addWidget(self._label(body, "#c4d4dd"))
            layout.addStretch(1)
            self.steps.addWidget(step, 1)
        row = self.footer = QHBoxLayout()
        self.search_button = QPushButton("Find a tool…", self)
        self.search_button.setToolTip("Search Garden commands by name or shortcut (Ctrl+Shift+P).")
        self.search_button.clicked.connect(self.searchRequested)
        row.addWidget(self.search_button)
        row.addWidget(self._label("Ctrl+Shift+P finds commands. Ctrl+P finds project assets.", "#a5baca"), 1)
        root.addLayout(row)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < max(800, self.fontMetrics().horizontalAdvance("M") * 72)
        stack_buttons = self.width() < max(490, self.make_template_button.sizeHint().width()
                                         + self.open_level_button.sizeHint().width() + 108)
        if stack_buttons != self._stack_buttons:
            self._stack_buttons = stack_buttons
            for row in (self.primary, self.secondary, self.footer, self.production):
                row.setDirection(QBoxLayout.TopToBottom if stack_buttons else QBoxLayout.LeftToRight)
        if self._narrow == compact:
            return
        self._narrow = compact
        direction = QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight
        self.steps.setDirection(direction)
        self.readiness_row.setDirection(direction)
        margins = (14, 14, 14, 14) if compact else (32, 24, 32, 24)
        self.home_content.layout().setContentsMargins(*margins)
        self.preview.setVisible(bool(self._preview_kind) and not compact)

    def _add_production_readiness(self, root) -> None:
        readiness_heading = self.production = QHBoxLayout()
        self.production_toggle = QPushButton("Show production checks", self)
        self.production_toggle.setCheckable(True)
        self.production_toggle.setToolTip("Show project status for prototyping, content creation and shipping.")
        readiness_heading.addWidget(self.production_toggle)
        readiness_heading.addStretch(1)
        self.readiness_button = QPushButton("Review Readiness…", self)
        self.readiness_button.setAccessibleName("Review production readiness")
        self.readiness_button.setToolTip("Inspect packaging, runtime, DCC, recovery, and release evidence.")
        self.readiness_button.hide()
        self.production_toggle.toggled.connect(self.readiness_button.setVisible)
        readiness_heading.addWidget(self.readiness_button)
        root.addLayout(readiness_heading)

        self.readiness_frame = QFrame(self)
        self.readiness_frame.setObjectName("GardenReadinessFrame")
        self.readiness_frame.setStyleSheet(
            "QFrame#GardenReadinessFrame { background:#101a21; border:1px solid #233844; border-radius:8px; }"
            "QFrame#GardenReadinessFrame QFrame { background:transparent; border:0; }"
        )
        self.readiness_frame.setMinimumHeight(96)
        self.readiness_frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.readiness_frame.hide()
        self.production_toggle.toggled.connect(self.readiness_frame.setVisible)
        self.production_toggle.toggled.connect(lambda shown: self.production_toggle.setText(
            "Hide production checks" if shown else "Show production checks"
        ))
        readiness_row = self.readiness_row = QHBoxLayout(self.readiness_frame)
        readiness_row.setContentsMargins(12, 10, 12, 10)
        readiness_row.setSpacing(8)
        self.readiness_lanes: dict[str, tuple[QLabel, QLabel]] = {}
        for key, title_text in (
            ("create_and_prototype", "CREATE & PROTOTYPE"),
            ("produce_dcc_content", "PRODUCE CONTENT"),
            ("ship_and_support", "SHIP & SUPPORT"),
        ):
            lane = QFrame(self.readiness_frame)
            lane_layout = QVBoxLayout(lane)
            lane_layout.setContentsMargins(9, 5, 9, 5)
            lane_layout.setSpacing(3)
            lane_title = QLabel(title_text, lane)
            lane_title.setStyleSheet("color:#7f9aa9; font-size:10px; font-weight:700;")
            lane_status = QLabel("Checking…", lane)
            lane_status.setStyleSheet("color:#dbeaf2; font-weight:700;")
            lane_status.setWordWrap(True)
            lane_detail = QLabel("", lane)
            lane_detail.setWordWrap(True)
            lane_detail.setStyleSheet("color:#8299a7; font-size:11px;")
            lane_layout.addWidget(lane_title)
            lane_layout.addWidget(lane_status)
            lane_layout.addWidget(lane_detail)
            readiness_row.addWidget(lane, 1)
            self.readiness_lanes[key] = (lane_status, lane_detail)
        root.addWidget(self.readiness_frame)

    def _add_level_actions(self, root) -> None:
        primary = self.primary = QHBoxLayout()
        self.make_template_button = QPushButton("Make Game Template…", self)
        self.make_template_button.setAccessibleName("Make Game Template")
        self.make_template_button.setToolTip("Choose a game type and create a playable, editable starter project.")
        self.make_template_button.setMinimumHeight(44)
        self.make_template_button.setStyleSheet(
            "QPushButton { background:#1679a7; color:white; border:0; border-radius:5px; padding:9px 18px; font-weight:700; }"
            "QPushButton:hover { background:#1c8cbd; }"
        )
        self.view_level_button = QPushButton("View Level", self)
        self.view_level_button.setAccessibleName("View Level in editor")
        self.view_level_button.setToolTip("Open the current game level in the Garden editor viewport.")
        self.view_level_button.setMinimumHeight(44)
        self.play_button = QPushButton("Play in Editor", self)
        self.play_button.setAccessibleName("Play in Editor")
        self.play_button.setToolTip("Play a separate copy, including unsaved level changes (Alt+P).")
        self.play_button.setMinimumHeight(44)
        self.play_button.setStyleSheet(
            "QPushButton { background:#23824d; color:white; border:0; border-radius:5px; padding:9px 18px; font-weight:700; }"
            "QPushButton:hover { background:#2a995b; } QPushButton:disabled { background:#35434a; color:#788a93; }"
        )
        primary.addWidget(self.view_level_button)
        primary.addWidget(self.play_button)
        primary.addStretch(1)
        root.addLayout(primary)
        self.secondary = secondary = QHBoxLayout()
        self.open_level_button = QPushButton("Open Level…", self)
        self.open_level_button.setToolTip("Choose an existing .tcscene level from this project.")
        secondary.addWidget(self.make_template_button)
        secondary.addWidget(self.open_level_button)
        secondary.addStretch(1)
        root.addLayout(secondary)

    def set_competitive_readiness(self, report: dict[str, Any] | None) -> None:
        """Render the shared API readiness contract without hiding limitations."""
        workflows = {
            str(item.get("id") or ""): dict(item)
            for item in (report or {}).get("workflows", ())
            if isinstance(item, dict)
        }
        status_labels = {
            "usable": ("Ready to explore", "#65c98b"),
            "partial": ("Needs qualification", "#e6a23c"),
            "external_host_required": ("DCC host required", "#75d8ff"),
            "not_qualified": ("Not shipping-ready", "#ef7777"),
            "qualified": ("Qualified", "#65c98b"),
        }
        for key, widgets in self.readiness_lanes.items():
            status_label, detail_label = widgets
            workflow = workflows.get(key, {})
            status = str(workflow.get("status") or "not_qualified")
            label, color = status_labels.get(status, (status.replace("_", " ").title(), "#dbeaf2"))
            status_label.setText(label)
            status_label.setStyleSheet(f"color:{color}; font-weight:700;")
            detail_label.setText(str(workflow.get("next_action") or workflow.get("summary") or "Readiness evidence is unavailable."))

    def _show_preview(self, kind: str, world: dict | None = None) -> None:
        if kind == "example" and self._preview_kind != kind:
            from tech_connector.game_engine.authoring.game_template_service import preview_template_world
            world = preview_template_world("third_person", "none")
        if world is not None:
            self.preview.set_world(world)
            if not self.preview.markers and not self.preview.blocks:
                kind = ""
        self._preview_kind = kind
        self.preview.setAccessibleName("Third Person example layout" if kind == "example" else "Starting level layout")
        self.preview.setToolTip(
            "Example layout for Third Person. Choose Make Game Template to see other starters."
            if kind == "example" else "Starting layout from the level. Open it to see the current scene."
        )
        self.preview.setVisible(bool(kind) and not self._narrow)

    def set_level(self, path: str = "", *, loaded: bool = False, world: dict | None = None) -> None:
        level_path = Path(path) if path else None
        available = bool(level_path and level_path.is_file())
        self.heading.setText("Continue your game" if available else "Start a game")
        self.intro.setText(
            "View Level opens the editor. Play in Editor runs a separate copy with your level edits."
            if available else "Choose a starter to edit and play, or open a level you already have."
        )
        for button in (self.view_level_button, self.play_button):
            button.setEnabled(available)
            button.setVisible(available)
        missing = "Create a game or open a level first."
        self.view_level_button.setToolTip("Edit this level in the Garden viewport." if available else missing)
        self.play_button.setToolTip("Play a separate copy (Alt+P)." if available else missing)
        self.first_play.hide()
        self.first_play.clear()
        self.level_heading.setToolTip("")
        self.level_detail.setToolTip(str(level_path or ""))
        self.open_level_button.setText("Open Another Level…" if available else "Open Level…")
        if not available:
            self.level_heading.setText("Try Third Person")
            self.level_detail.setText(
                "Start with a character, a camera and a level you can change. Preview the layout and controls before creating any files."
            )
            self._show_preview("example")
            return
        self.level_heading.setText(level_path.stem)
        self.level_heading.setToolTip(str(level_path))
        self.level_detail.setText(("Open in editor" if loaded else "Ready to open") + "   /   " + level_path.name)
        world = world or {}
        guide = world.get("player_experience")
        if loaded and isinstance(guide, dict):
            tip = guide.get("objective") or guide.get("hud_hint")
            if tip:
                self.first_play.setText(str(tip))
                self.first_play.show()
            entities = world.get("entities")
            if isinstance(entities, (list, tuple)) and 0 < len(entities) <= 512:
                self._show_preview("loaded", world)
                return
        self._show_preview("")

    def show_loading(self, path: str, play: bool) -> None:
        for button in (self.open_level_button, self.make_template_button):
            button.setEnabled(not path)
        if path:
            self._show_preview("")
            self.level_heading.setToolTip(str(path))
            self.level_heading.setText(f"Opening {Path(path).name}")
            self.level_detail.setText("Play will start once the level opens. Press F8 to cancel Play."
                                      if play else "Preparing the scene and loading assets.")
            self.first_play.hide()
            for button in (self.play_button, self.view_level_button):
                button.setEnabled(False)
                button.setToolTip("Wait for the current level to open.")
