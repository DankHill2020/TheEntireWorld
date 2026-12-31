"""Edit collision shapes, constraints, solver profiles and physical animation."""

from __future__ import annotations
from typing import Any
from tech_connector.game_engine.assets import (
    RAGDOLL_PRESETS,
    constraint_from_preset,
    validate_constraint_properties,
    validate_physics_asset_properties,
)
from tech_connector.game_engine.authoring.tc_physics_joint_service import (
    PHYSICS_JOINT_PRESETS,
    PHYSICS_JOINT_TYPES,
)
from PySide6.QtCore import QPointF, QRectF, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .table_values import (
    _number_or_default,
    _table_text,
    _safe_float,
)


class PhysicsAssetEditorWidget(QWidget):
    """Direct body/constraint authoring surface for a character Physics Asset."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addWidget(QLabel("Ragdoll Preset"))
        self.preset = QComboBox(self)
        self.preset.addItems(list(RAGDOLL_PRESETS))
        header.addWidget(self.preset)
        add_body = QPushButton("Add Body", self)
        add_body.clicked.connect(self._add_body)
        header.addWidget(add_body)
        add_constraint = QPushButton("Add Constraint", self)
        add_constraint.clicked.connect(self._add_constraint)
        header.addWidget(add_constraint)
        header.addStretch(1)
        root.addLayout(header)
        root.addWidget(QLabel("Bodies • bind one collider to each skeleton bone; double-click a value to edit it."))
        self.bodies = QTableWidget(0, 6, self)
        self.bodies.setHorizontalHeaderLabels(["Body ID", "Bone", "Shape", "Mass", "Linear Damping", "Angular Damping"])
        root.addWidget(self.bodies, 1)
        root.addWidget(QLabel("Constraints • tune limits and damping, then preview with the actual runtime solver."))
        self.constraints = QTableWidget(0, 7, self)
        self.constraints.setHorizontalHeaderLabels(["Constraint ID", "Type", "Body A", "Body B", "Min", "Max", "Damping"])
        root.addWidget(self.constraints, 1)
        self.status = QLabel("Auto generation is also available from Python using the Skeleton joint data.", self)
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self._settings: dict[str, Any] = {}
        self._refreshing = False
        self.preset.currentTextChanged.connect(self._edited)
        self.bodies.itemChanged.connect(self._edited)
        self.constraints.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._settings = dict(values or {})
        self._refreshing = True
        self.preset.setCurrentText(str(self._settings.get("preset") or "balanced"))
        self.bodies.setRowCount(0)
        for body in self._settings.get("bodies") or ():
            rigid = dict(body.get("rigid_body") or {})
            collider = dict(body.get("collider") or {})
            self._append_row(self.bodies, (
                body.get("id", ""), body.get("bone", ""), collider.get("shape", "capsule"),
                rigid.get("mass", 1.0), rigid.get("linear_damping", 0.08), rigid.get("angular_damping", 0.18),
            ))
        self.constraints.setRowCount(0)
        for joint in self._settings.get("constraints") or ():
            self._append_row(self.constraints, (
                joint.get("id", ""), joint.get("type", "cone_twist"), joint.get("first", ""), joint.get("second", ""),
                joint.get("minimum_limit", -35.0), joint.get("maximum_limit", 35.0), joint.get("damping", 0.4),
            ))
        self._refreshing = False

    def settings(self) -> dict[str, Any]:
        result = dict(self._settings)
        result["preset"] = self.preset.currentText()
        bodies = []
        original_bodies = {str(value.get("id") or ""): dict(value) for value in self._settings.get("bodies") or ()}
        for row in range(self.bodies.rowCount()):
            cells = [self.bodies.item(row, column).text() for column in range(6)]
            body = original_bodies.get(cells[0], {})
            rigid_body = dict(body.get("rigid_body") or {})
            collider = dict(body.get("collider") or {})
            rigid_body.update({"dynamic": True, "mass": _number_or_default(cells[3], 1.0),
                               "linear_damping": _number_or_default(cells[4], 0.08), "angular_damping": _number_or_default(cells[5], 0.18)})
            collider["shape"] = cells[2]
            body.update({"id": cells[0], "bone": cells[1], "collider": collider, "rigid_body": rigid_body})
            bodies.append(body)
        constraints = []
        original_constraints = {str(value.get("id") or ""): dict(value) for value in self._settings.get("constraints") or ()}
        for row in range(self.constraints.rowCount()):
            cells = [self.constraints.item(row, column).text() for column in range(7)]
            joint = dict(PHYSICS_JOINT_PRESETS["ragdoll"])
            joint.update(original_constraints.get(cells[0], {}))
            joint.update({
                "id": cells[0], "type": cells[1], "first": cells[2], "second": cells[3],
                "minimum_limit": _number_or_default(cells[4], -35.0), "maximum_limit": _number_or_default(cells[5], 35.0),
                "damping": _number_or_default(cells[6], 0.4),
            })
            constraints.append(joint)
        result.update({"bodies": bodies, "constraints": constraints})
        return result

    def validation_issues(self) -> list[str]:
        return [issue.message for issue in validate_physics_asset_properties(self.settings()) if issue.severity == "error"]

    def _add_body(self) -> None:
        index = self.bodies.rowCount() + 1
        self._append_row(self.bodies, (f"Body {index}", f"bone_{index}", "capsule", 1.0, 0.08, 0.18))
        self.changed.emit()

    def _add_constraint(self) -> None:
        row = self.constraints.rowCount() + 1
        first = self.bodies.item(max(0, row - 2), 0).text() if self.bodies.rowCount() else "Body A"
        second = self.bodies.item(min(self.bodies.rowCount() - 1, row - 1), 0).text() if self.bodies.rowCount() else "Body B"
        self._append_row(self.constraints, (f"Constraint {row}", "cone_twist", first, second, -35.0, 35.0, 0.4))
        self.changed.emit()

    def _edited(self, *_args) -> None:
        if not self._refreshing:
            self.changed.emit()

    @staticmethod
    def _append_row(table: QTableWidget, values) -> None:
        row = table.rowCount()
        table.insertRow(row)
        for column, value in enumerate(values):
            table.setItem(row, column, QTableWidgetItem(str(value)))


class PhysicsConstraintAssetEditorWidget(QWidget):
    """Reusable constraint editor using the same vocabulary as the runtime joint API."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        form = QFormLayout(self)
        self.identifier = QLineEdit(self)
        self.first = QLineEdit(self)
        self.second = QLineEdit(self)
        self.preset = QComboBox(self); self.preset.addItems(sorted(PHYSICS_JOINT_PRESETS))
        self.kind = QComboBox(self); self.kind.addItems(PHYSICS_JOINT_TYPES)
        self.minimum = QDoubleSpinBox(self); self.minimum.setRange(-1.0e6, 1.0e6)
        self.maximum = QDoubleSpinBox(self); self.maximum.setRange(-1.0e6, 1.0e6)
        self.stiffness = QDoubleSpinBox(self); self.stiffness.setRange(0.0, 1.0); self.stiffness.setSingleStep(0.05)
        self.damping = QDoubleSpinBox(self); self.damping.setRange(0.0, 1.0e6); self.damping.setSingleStep(0.05)
        self.limits = QCheckBox("Enable limits", self)
        self.collision = QCheckBox("Connected bodies collide", self)
        for label, widget in (("Name", self.identifier), ("Body A", self.first), ("Body B", self.second),
                              ("Preset", self.preset), ("Type", self.kind), ("Minimum Limit", self.minimum),
                              ("Maximum Limit", self.maximum), ("Stiffness", self.stiffness), ("Damping", self.damping),
                              ("Limits", self.limits), ("Collision", self.collision)):
            form.addRow(label, widget)
        self._settings: dict[str, Any] = {}
        self._refreshing = False
        self.preset.currentTextChanged.connect(self._preset_changed)
        for widget in (self.identifier, self.first, self.second): widget.textChanged.connect(self._edited)
        self.kind.currentTextChanged.connect(self._edited)
        for widget in (self.minimum, self.maximum, self.stiffness, self.damping): widget.valueChanged.connect(self._edited)
        for widget in (self.limits, self.collision): widget.toggled.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._settings = dict(values or {})
        joint = dict(self._settings.get("joint") or {})
        self._refreshing = True
        self.identifier.setText(str(self._settings.get("constraint_id") or joint.get("id") or "Constraint"))
        self.first.setText(str(self._settings.get("first_body") or joint.get("first") or ""))
        self.second.setText(str(self._settings.get("second_body") or joint.get("second") or ""))
        self.preset.setCurrentText(str(self._settings.get("preset") or "weld"))
        self.kind.setCurrentText(str(joint.get("type") or "fixed"))
        self.minimum.setValue(float(joint.get("minimum_limit", 0.0)))
        self.maximum.setValue(float(joint.get("maximum_limit", 0.0)))
        self.stiffness.setValue(float(joint.get("stiffness", 1.0)))
        self.damping.setValue(float(joint.get("damping", 0.1)))
        self.limits.setChecked(bool(joint.get("limits_enabled", False)))
        self.collision.setChecked(bool(joint.get("collision_enabled", False)))
        self._refreshing = False

    def settings(self) -> dict[str, Any]:
        joint = constraint_from_preset(
            self.preset.currentText(), constraint_id=self.identifier.text() or "Constraint",
            first_body=self.first.text(), second_body=self.second.text(), settings={
                "type": self.kind.currentText(), "minimum_limit": self.minimum.value(),
                "maximum_limit": self.maximum.value(), "stiffness": self.stiffness.value(),
                "damping": self.damping.value(), "limits_enabled": self.limits.isChecked(),
                "collision_enabled": self.collision.isChecked(),
            },
        )
        return {"constraint_id": joint["id"], "first_body": joint["first"], "second_body": joint["second"],
                "preset": self.preset.currentText(), "joint": joint}

    def validation_issues(self) -> list[str]:
        try:
            values = self.settings()
        except (TypeError, ValueError) as exc:
            return [str(exc)]
        return [issue.message for issue in validate_constraint_properties(values) if issue.severity == "error"]

    def _preset_changed(self, name: str) -> None:
        if self._refreshing:
            return
        values = PHYSICS_JOINT_PRESETS[str(name)]
        self._refreshing = True
        self.kind.setCurrentText(str(values.get("type") or "fixed"))
        self.minimum.setValue(float(values.get("minimum_limit", 0.0)))
        self.maximum.setValue(float(values.get("maximum_limit", 0.0)))
        self.stiffness.setValue(float(values.get("stiffness", 1.0)))
        self.damping.setValue(float(values.get("damping", 0.1)))
        self.limits.setChecked(bool(values.get("limits_enabled", False)))
        self._refreshing = False
        self.changed.emit()

    def _edited(self, *_args) -> None:
        if not self._refreshing:
            self.changed.emit()


class CollisionPreviewCanvas(QWidget):
    scaleChanged = Signal(float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.shape = "box"
        self.preview_scale = 1.0
        self._drag_y: float | None = None
        self.setMinimumHeight(190)
        self.setToolTip("Drag vertically or use the wheel to inspect collision-proxy scale.")

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#071018"))
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(QPen(QColor("#65e399"), 2.0))
        size = min(self.width(), self.height()) * 0.48 * self.preview_scale
        center = QPointF(self.width() * 0.5, self.height() * 0.5)
        bounds = QRectF(center.x() - size * 0.5, center.y() - size * 0.5, size, size)
        if self.shape == "sphere":
            painter.drawEllipse(bounds)
        elif self.shape == "capsule":
            painter.drawRoundedRect(bounds.adjusted(size * 0.2, 0, -size * 0.2, 0), size * 0.3, size * 0.3)
        elif self.shape in {"convex_hull", "decomposition"}:
            path = QPainterPath(QPointF(center.x(), bounds.top()))
            for point in (
                QPointF(bounds.right(), center.y() - size * 0.12),
                QPointF(center.x() + size * 0.27, bounds.bottom()),
                QPointF(bounds.left(), center.y() + size * 0.18),
            ):
                path.lineTo(point)
            path.closeSubpath()
            painter.drawPath(path)
            if self.shape == "decomposition":
                painter.drawLine(bounds.topLeft(), bounds.bottomRight())
                painter.drawLine(bounds.topRight(), bounds.bottomLeft())
        elif self.shape == "triangle_mesh":
            painter.drawRect(bounds)
            for division in range(1, 4):
                ratio = division / 4.0
                painter.drawLine(
                    QPointF(bounds.left(), bounds.top() + bounds.height() * ratio),
                    QPointF(bounds.right(), bounds.bottom() - bounds.height() * ratio),
                )
        else:
            painter.drawRect(bounds)
        painter.setPen(QColor("#8ba2b3"))
        painter.drawText(8, 18, f"{self.shape.replace('_', ' ').title()} • gizmo scale {self.preview_scale:.2f}×")

    def set_shape(self, shape: str) -> None:
        self.shape = str(shape or "box")
        self.update()

    def wheelEvent(self, event) -> None:
        self.preview_scale = min(1.8, max(0.35, self.preview_scale + event.angleDelta().y() / 1200.0))
        self.scaleChanged.emit(self.preview_scale)
        self.update()
        event.accept()

    def mousePressEvent(self, event) -> None:
        self._drag_y = float(event.position().y())
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_y is None:
            return
        delta = self._drag_y - float(event.position().y())
        self._drag_y = float(event.position().y())
        self.preview_scale = min(1.8, max(0.35, self.preview_scale + delta / 240.0))
        self.scaleChanged.emit(self.preview_scale)
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_y = None
        event.accept()


class CollisionGenerationEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        self.preview = CollisionPreviewCanvas(self)
        root.addWidget(self.preview)
        form = QFormLayout()
        self.shape = QComboBox(self)
        self.shape.addItems(["box", "sphere", "capsule", "convex_hull", "decomposition", "triangle_mesh"])
        self.complexity = QComboBox(self)
        self.complexity.addItems(["simple", "simple_and_complex", "complex_as_simple"])
        self.margin = QDoubleSpinBox(self)
        self.margin.setRange(0.0, 100.0)
        self.margin.setValue(0.02)
        self.max_hulls = QSpinBox(self)
        self.max_hulls.setRange(1, 128)
        self.max_hulls.setValue(8)
        form.addRow("Generated Shape", self.shape)
        form.addRow("Collision Complexity", self.complexity)
        form.addRow("Margin", self.margin)
        form.addRow("Maximum Hulls", self.max_hulls)
        root.addLayout(form)
        self.status = QLabel("Collision has not been generated for this editor session.")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        generate = QPushButton("Generate Collision Preview")
        generate.setObjectName("primaryAction")
        root.addWidget(generate)
        root.addStretch(1)
        generate.clicked.connect(self.generate)
        self.shape.currentTextChanged.connect(self.changed)
        self.shape.currentTextChanged.connect(self.preview.set_shape)
        self.complexity.currentTextChanged.connect(self.changed)
        self.margin.valueChanged.connect(self.changed)
        self.max_hulls.valueChanged.connect(self.changed)
        self.preview.scaleChanged.connect(self.changed)

    def load_settings(self, values: dict[str, Any] | None) -> None:
        settings = dict(values or {})
        self.shape.setCurrentText(str(settings.get("shape") or "box"))
        self.preview.set_shape(self.shape.currentText())
        self.complexity.setCurrentText(str(settings.get("complexity") or "simple"))
        self.margin.setValue(float(settings.get("margin", 0.02)))
        self.max_hulls.setValue(int(settings.get("max_hulls", 8)))

    def generate(self) -> None:
        label = self.shape.currentText().replace("_", " ").title()
        self.status.setText(
            f"{label} preview ready • margin {self.margin.value():g} • maximum {self.max_hulls.value()} hull(s). Save to invalidate the mesh cook."
        )
        self.changed.emit()

    def settings(self) -> dict[str, Any]:
        return {
            "shape": self.shape.currentText(), "complexity": self.complexity.currentText(),
            "margin": float(self.margin.value()), "max_hulls": int(self.max_hulls.value()),
        }

    def validation_issues(self) -> list[str]:
        if self.shape.currentText() == "decomposition" and self.max_hulls.value() < 2:
            return ["Convex decomposition requires at least two hulls."]
        return []


class PhysicsPhysicalAnimationEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); form = QFormLayout(self); self._loading = False
        self.enabled = QCheckBox("Drive simulated bodies toward animation", self)
        self.blend = QDoubleSpinBox(self); self.blend.setRange(0.0, 1.0); self.blend.setDecimals(3)
        self.strength = QDoubleSpinBox(self); self.strength.setRange(0.0, 100000.0)
        self.damping = QDoubleSpinBox(self); self.damping.setRange(0.0, 10000.0)
        self.max_force = QDoubleSpinBox(self); self.max_force.setRange(0.0, 1.0e9)
        self.recovery = QDoubleSpinBox(self); self.recovery.setRange(0.0, 60.0); self.recovery.setDecimals(3)
        for label, widget in (("Enabled", self.enabled), ("Simulation Blend", self.blend), ("Drive Strength", self.strength), ("Drive Damping", self.damping), ("Maximum Force", self.max_force), ("Recovery Seconds", self.recovery)): form.addRow(label, widget)
        self.enabled.toggled.connect(self._edited)
        for widget in (self.blend, self.strength, self.damping, self.max_force, self.recovery): widget.valueChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        data = dict(values.get("physical_animation") or {}); self._loading = True
        self.enabled.setChecked(bool(data.get("enabled", True))); self.blend.setValue(float(data.get("blend", 0.0))); self.strength.setValue(float(data.get("strength", 1000.0))); self.damping.setValue(float(data.get("damping", 100.0))); self.max_force.setValue(float(data.get("max_force", 0.0))); self.recovery.setValue(float(data.get("recovery_seconds", 0.35))); self._loading = False

    def settings(self) -> dict[str, Any]:
        return {"physical_animation": {"enabled": self.enabled.isChecked(), "blend": self.blend.value(), "strength": self.strength.value(), "damping": self.damping.value(), "max_force": self.max_force.value(), "recovery_seconds": self.recovery.value()}}

    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class PhysicsSolverProfilesEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); form = QFormLayout(); self._loading = False
        self.iterations = QSpinBox(self); self.iterations.setRange(1, 128); self.substeps = QSpinBox(self); self.substeps.setRange(1, 32)
        self.projection = QCheckBox("Enable constraint projection", self); self.sleep = QDoubleSpinBox(self); self.sleep.setRange(0.0, 1000.0); self.sleep.setDecimals(4)
        form.addRow("Solver Iterations", self.iterations); form.addRow("Substeps", self.substeps); form.addRow("Stability", self.projection); form.addRow("Sleep Threshold", self.sleep); root.addLayout(form)
        root.addWidget(QLabel("Named profiles override body drive and blend values at runtime."))
        self.table = QTableWidget(0, 4, self); self.table.setHorizontalHeaderLabels(["Profile", "Blend", "Strength Scale", "Damping Scale"]); root.addWidget(self.table, 1)
        controls = QHBoxLayout(); add = QPushButton("+ Profile"); remove = QPushButton("Delete"); controls.addWidget(add); controls.addWidget(remove); controls.addStretch(1); root.addLayout(controls)
        for widget in (self.iterations, self.substeps, self.sleep): widget.valueChanged.connect(self._edited)
        self.projection.toggled.connect(self._edited); self.table.itemChanged.connect(self._edited); add.clicked.connect(self._add); remove.clicked.connect(self._remove)

    def load_settings(self, values: dict[str, Any]) -> None:
        solver = dict(values.get("solver") or {}); self._loading = True; self.iterations.setValue(int(solver.get("iterations", 8))); self.substeps.setValue(int(solver.get("substeps", 2))); self.projection.setChecked(bool(solver.get("projection", True))); self.sleep.setValue(float(solver.get("sleep_threshold", 0.01))); self.table.setRowCount(0)
        for name, raw in dict(values.get("profiles") or {}).items():
            data = dict(raw); self._append(str(name), float(data.get("blend", 1.0)), float(data.get("strength_scale", 1.0)), float(data.get("damping_scale", 1.0)))
        self._loading = False

    def settings(self) -> dict[str, Any]:
        profiles = {_table_text(self.table, row, 0): {"blend": _safe_float(_table_text(self.table, row, 1), 1.0), "strength_scale": _safe_float(_table_text(self.table, row, 2), 1.0), "damping_scale": _safe_float(_table_text(self.table, row, 3), 1.0)} for row in range(self.table.rowCount()) if _table_text(self.table, row, 0)}
        return {"solver": {"iterations": self.iterations.value(), "substeps": self.substeps.value(), "projection": self.projection.isChecked(), "sleep_threshold": self.sleep.value()}, "profiles": profiles}

    def validation_issues(self) -> list[str]:
        names = [_table_text(self.table, row, 0).casefold() for row in range(self.table.rowCount())]
        return ["Physics profile names must be unique."] if len(names) != len(set(names)) else []

    def _append(self, name: str, blend: float, strength: float, damping: float) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((name, blend, strength, damping)): self.table.setItem(row, column, QTableWidgetItem(str(value)))
    def _add(self) -> None: self._append(f"Profile{self.table.rowCount() + 1}", 1.0, 1.0, 1.0); self.changed.emit()
    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self.changed.emit()
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()
