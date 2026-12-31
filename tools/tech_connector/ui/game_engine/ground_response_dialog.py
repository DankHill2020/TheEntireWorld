"""Edit the native collider on the live level without changing its render material."""
from __future__ import annotations

from copy import deepcopy

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox, QColorDialog, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout,
)

from tech_connector.game_engine.runtime.ground_response import (
    LIMITS, assign_ground_response, ground_response_presets, normalize_ground_response, require_ground_collider,
)


def surface_label(kind):
    return "Dry · No tracks" if kind == "dry" else kind.replace("_", " ").title()


def _srgb(value):
    return 12.92 * value if value <= .0031308 else 1.055 * value ** (1. / 2.4) - .055


def _linear(value):
    return value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4


class GroundResponseDialog(QDialog):
    """All values are staged until Apply. Changing the preset restores its defaults."""

    def __init__(self, profiles, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Footprints and Tire Tracks")
        self.setMinimumWidth(390)
        layout = QVBoxLayout(self)
        summary = QLabel("Choose a ground surface to control grip and the marks left by feet and wheels.")
        summary.setWordWrap(True)
        layout.addWidget(summary)
        self.defaults = ground_response_presets()
        mixed = any(row != profiles[0] for row in profiles)
        self.surface = QComboBox()
        self.surface.setAccessibleName("Ground surface")
        if mixed:
            self.surface.addItem("Mixed surfaces · Choose one to apply to all", None)
        for kind in self.defaults:
            self.surface.addItem(surface_label(kind), kind)
        top = QHBoxLayout()
        top.addWidget(self.surface, 1)
        self.reset_button = QPushButton("Reset preset")
        self.reset_button.clicked.connect(self._reset)
        top.addWidget(self.reset_button)
        layout.addLayout(top)
        self.inputs = {}
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        for key, label, unit, step, scale, tip in (
            ("grip", "Grip", " ×", .05, 1., "1 preserves normal grip. Lower values make the surface slippery."),
            ("depth_m", "Imprint depth", " mm", 1., 1000., "Depth in millimetres, independent of level scale."),
            ("opacity", "Mark opacity", " %", 5., 100., "Lower to make fainter tracks."),
            ("lifetime", "Fade time", " s", 5., 1., "Time until a mark disappears."),
            ("transfer_m", "Carry distance", " m", .25, 1., "How far a tire or sole can carry residue onto dry ground."),
        ):
            control = QDoubleSpinBox()
            control.setAccessibleName(label)
            control.setToolTip(tip)
            control.setDecimals(2 if key in {"grip", "transfer_m"} else 1)
            low, high = LIMITS[key]
            control.setRange(low * scale, high * scale)
            control.setSingleStep(step)
            control.setSuffix(unit)
            form.addRow(label, control)
            self.inputs[key] = (control, scale)
        self.swatch = QPushButton()
        self.swatch.setAccessibleName("Track color")
        self.swatch.clicked.connect(self._pick_color)
        form.addRow("Track color", self.swatch)
        layout.addLayout(form)
        hint = QLabel("Apply updates the selected colliders. Save the level, then use Play in Editor to see tracks. "
                      "The existing floor material stays in place.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.apply_button = buttons.addButton(
            f"Apply to {len(profiles)} actors" if len(profiles) > 1 else "Apply", QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        if not mixed:
            self.surface.setCurrentIndex(self.surface.findData(profiles[0]["kind"]))
        self.surface.currentIndexChanged.connect(self._reset)
        self._load(self.defaults["dry"] if mixed else profiles[0])

    def _reset(self):
        self._load(self.defaults[self.surface.currentData() or "dry"])

    def _load(self, profile):
        self._source = profile
        self._initial = {}
        active = profile["kind"] != "dry"
        self.apply_button.setEnabled(self.surface.currentData() is not None)
        for key, (widget, scale) in self.inputs.items():
            widget.setEnabled(active)
            widget.setValue(profile[key] * scale)
            self._initial[key] = widget.value()
        self.reset_button.setEnabled(active)
        self.swatch.setEnabled(active)
        self.color = profile["color"]
        self._show_color()

    def _show_color(self):
        self._display_color = QColor.fromRgbF(*[_srgb(c) for c in self.color])
        name = self._display_color.name()
        text = "#101214" if sum(c * w for c, w in zip(self.color, (.213, .715, .072))) > .18 else "#ffffff"
        self.swatch.setStyleSheet(f"background-color:{name};color:{text};")
        self.swatch.setText(f"{name.upper()}   ·   Choose…")

    def _pick_color(self):
        value = QColorDialog.getColor(self._display_color, self, "Track color")
        if value.isValid():
            self.color = [_linear(c) for c in value.getRgbF()[:3]]
            self._show_color()

    def response(self):
        if self.surface.currentData() == "dry":
            return {"kind": "dry"}
        result = dict(self._source, color=list(self.color))
        for key, (widget, scale) in self.inputs.items():
            if widget.value() != self._initial[key]:
                result[key] = widget.value() / scale
        return result


def _selected(viewport):
    proxies = viewport.selected_level_actor_proxies()
    return [viewport._runtime_entity_for_proxy(p) for p in proxies or [viewport._selected_scene_proxy]]


def edit_ground_response(viewport, parent):
    """Reject stale selections and create one undo record for the entire change."""
    actors = _selected(viewport)
    if not actors or any(not actor or actor.get("editor_locked") for actor in actors):
        return False
    try:
        previous = [deepcopy(require_ground_collider(actor)) for actor in actors]
        profiles = [normalize_ground_response(c.get("ground_response")) for c in previous]
    except ValueError as exc:
        QMessageBox.warning(parent, "Check the ground surface", str(exc))
        return False
    dialog = GroundResponseDialog(profiles, parent)
    try:
        if not dialog.exec():
            return False
        response = dialog.response()
    finally:
        dialog.deleteLater()
    if all(normalize_ground_response(response) == profile for profile in profiles):
        return False
    current = _selected(viewport)
    if len(current) != len(actors) or any(
        saved is not actual or actual.get("editor_locked") or actual.get("collider") != old
        for saved, actual, old in zip(actors, current, previous)
    ):
        QMessageBox.warning(parent, "Selection changed", "Reopen the surface settings to review the current colliders.")
        return False
    viewport._push_level_actor_undo("Edit footprints and tire tracks")
    assign_ground_response(actors, response)
    viewport._finish_level_actor_edit(f"Updated ground response on {len(actors)} actor(s)")
    return True
