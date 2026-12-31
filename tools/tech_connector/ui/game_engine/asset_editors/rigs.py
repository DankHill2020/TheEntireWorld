"""Inspect rig relationships and edit IK, retargeting and vehicle controls."""

from __future__ import annotations
from collections import Counter
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict
from decimal import Decimal
import json
import math
from typing import Any
from PySide6.QtCore import QSignalBlocker
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QDoubleSpinBox,
    QFormLayout,
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import (
    VehicleRigSettings, WheelRigSettings, normalize_vehicle_rig, tire_footprint, vehicle_rig_preset, wheel_properties,
)
from tech_connector.game_engine.runtime.vehicle_drivetrain import (
    normalize_abs, normalize_drivetrain, normalize_torque_split, normalize_traction_control,
)
from tech_connector.game_engine.runtime.vehicle_linkage import DEFAULT_GEOMETRY, fit_steering_linkage, link_roles
from tech_connector.game_engine.runtime.vehicle_reference import REFERENCE_VEHICLES, vehicle_reference_rig
from .node_graph import (
    GraphView,
)
from .table_values import (
    _number_or_default,
    _table_float,
    _table_text,
    _parse_vector,
)


class FootLockMappingDialog(QDialog):
    """Review an imported biped's playback joints before committing to the level."""

    def __init__(self, rig, parent=None) -> None:
        super().__init__(parent)
        from tech_connector.game_engine.authoring.rigging_workspace_service import (
            FOOT_LOCK_SLOTS, suggest_foot_lock_slots,
        )

        self.setWindowTitle("Map Feet for Gameplay")
        self.resize(600, 360)
        self.rig = rig
        self._topology = self._joint_layout()
        self._saved = deepcopy(rig.metadata.get("foot_lock_slots"))
        self._choices = {}
        graph = {"joints": rig.joints, "metadata": rig.metadata}
        suggested = suggest_foot_lock_slots(graph) if self._saved is None or isinstance(self._saved, dict) else {}
        layout = QVBoxLayout(self)
        instructions = QLabel(
            "Choose the ankle on each side, then fill the missing joints. "
            "Use the character’s left and right. Each leg must have a direct thigh, knee and ankle chain.",
            self,
        )
        instructions.setWordWrap(True)
        layout.addWidget(instructions)
        grid = QGridLayout()
        layout.addLayout(grid)
        rows = sorted(((name, key) for key, name, _ in self._topology), key=lambda row: row[0].casefold())
        counts = Counter(name for name, _ in rows)
        labels = {key: name if counts[name] == 1 else f"{name}  [{key}]" for name, key in rows}
        # One read-only source model avoids duplicating every joint six times.
        model = QStandardItemModel(self)
        self._ids = {}
        for key, text in [("", ""), *labels.items()]:
            while text in self._ids:
                text += f" [{key}]"
            self._ids[text] = key
            item = QStandardItem(text)
            item.setData(key, Qt.UserRole)
            model.appendRow(item)
        for col, side in enumerate(("Left", "Right"), 1):
            grid.addWidget(QLabel(side, self), 0, col)
            grid.setColumnStretch(col, 1)
            for row, role in enumerate(("Thigh", "Knee", "Ankle"), 1):
                slot = FOOT_LOCK_SLOTS[(col - 1) * 3 + row - 1]
                field = QComboBox(self)
                field.setEditable(True)
                field.setInsertPolicy(QComboBox.NoInsert)
                field.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                field.setMinimumContentsLength(12)
                field.setAccessibleName(f"{side} {role.lower()}")
                field.setModel(model)
                field.lineEdit().setPlaceholderText("Search joints…")
                field.completer().setFilterMode(Qt.MatchContains)
                field.completer().setCompletionMode(QCompleter.PopupCompletion)
                self._choices[slot] = field
                grid.addWidget(field, row, col)
                if col == 1:
                    grid.addWidget(QLabel(role, self), row, 0)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        fill = QPushButton("Fill Missing Joints", self)
        fill.setToolTip("Keep current assignments. Infer only unambiguous missing joints.")
        fill.clicked.connect(self.fill_missing)
        actions.addWidget(fill)
        clear = QPushButton("Clear Choices", self)
        clear.clicked.connect(lambda: self._set_fields({}))
        actions.addWidget(clear)
        actions.addStretch()
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        self.apply_button = buttons.button(QDialogButtonBox.Ok)
        self.apply_button.setText("Use Mapping")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.remove_override = False
        if "foot_lock_slots" in rig.metadata:
            reset = buttons.addButton("Remove Saved Mapping", QDialogButtonBox.ResetRole)
            reset.setToolTip("Restore runtime name detection. This can be undone.")
            reset.clicked.connect(self._remove_saved)
        for field in self._choices.values():
            field.currentTextChanged.connect(self._validate)
        self._set_fields(suggested)

    def _joint_layout(self):
        return tuple((key, str(joint.get("name") or key), joint.get("parent_id"))
                     for key, joint in self.rig.joints.items())

    def assignments(self) -> dict[str, str]:
        return {slot: self._ids.get(field.currentText(), "") for slot, field in self._choices.items()}

    def _set_fields(self, slots: dict[str, str]) -> None:
        for slot, field in self._choices.items():
            with QSignalBlocker(field):
                joint = slots.get(slot, "")
                index = field.findData(joint)
                field.setCurrentIndex(index)
                if index < 0:
                    field.setEditText(f"Missing joint · {joint}")
        self._validate()

    def _validate(self) -> None:
        from tech_connector.game_engine.authoring.rigging_workspace_service import foot_lock_joint_ids

        try:
            for field in self._choices.values():
                if field.currentText() and field.currentText() not in self._ids:
                    raise ValueError(f"Select an existing joint for {field.accessibleName()}.")
            foot_lock_joint_ids({"joints": self.rig.joints}, self.assignments())
        except ValueError as exc:
            self.status.setText(str(exc))
            self.apply_button.setEnabled(False)
        else:
            self.status.setText("Both legs are connected. Save the level to keep this mapping. "
                                "Check weighted shoes and ground contact in Play in Editor.")
            self.apply_button.setEnabled(True)

    def fill_missing(self) -> None:
        from tech_connector.game_engine.authoring.rigging_workspace_service import suggest_foot_lock_slots

        # Preserve partially typed or stale picks until the artist clears them.
        if any(f.currentText() and f.currentText() not in self._ids for f in self._choices.values()):
            self._validate()
            return
        self._set_fields(suggest_foot_lock_slots({"joints": self.rig.joints}, self.assignments()))

    def _remove_saved(self) -> None:
        self.remove_override = True
        self.accept()

    def apply_to(self, viewport) -> bool:
        """Commit one undoable metadata change, never touching skin or transforms."""
        from tech_connector.game_engine.authoring.rigging_workspace_service import foot_lock_joint_ids

        if self.result() != QDialog.Accepted:
            return False
        graph = viewport.editable_rig_graph
        if (graph is not self.rig or self._joint_layout() != self._topology
                or graph.metadata.get("foot_lock_slots") != self._saved):
            raise ValueError("The skeleton or mapping changed. Reopen Map Feet to review the current rig.")
        slots = None if self.remove_override else self.assignments()
        if slots is not None:
            foot_lock_joint_ids({"joints": graph.joints}, slots)
        if slots == self._saved and not (self.remove_override and "foot_lock_slots" in graph.metadata):
            return False
        viewport.push_rig_undo_state("Map feet for gameplay")
        if self.remove_override:
            graph.metadata.pop("foot_lock_slots", None)
        else:
            graph.metadata["foot_lock_slots"] = slots
        return True


class IKRigEditorWidget(QWidget):
    changed = Signal()

    HEADERS = ("Chain", "Start Bone", "End Bone", "Solver", "Goal", "Pole", "Iterations", "Precision", "Stretch")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        form = QHBoxLayout()
        self.retarget_root = QLineEdit(self)
        self.retarget_root.setPlaceholderText("pelvis / hips")
        add = QPushButton("+ Chain", self); add.clicked.connect(self.add_chain)
        remove = QPushButton("Delete Chain", self); remove.clicked.connect(self.delete_selected)
        form.addWidget(QLabel("Retarget Root")); form.addWidget(self.retarget_root); form.addWidget(add); form.addWidget(remove); form.addStretch(1)
        root.addLayout(form)
        self.table = QTableWidget(0, len(self.HEADERS), self)
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.table, 1)
        self.summary = QLabel("Define named chains once; Control Rig and IK Retargeter reuse them.", self)
        root.addWidget(self.summary)
        self._settings: dict[str, Any] = {}
        self._refreshing = False
        self.retarget_root.textChanged.connect(self._edited)
        self.table.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._settings = dict(values or {})
        self._refreshing = True
        self.retarget_root.setText(str(self._settings.get("retarget_root") or ""))
        self.table.setRowCount(0)
        for chain in self._settings.get("chains") or ():
            settings = dict(chain.get("settings") or {})
            self._append((chain.get("name", ""), chain.get("start_bone", ""), chain.get("end_bone", ""),
                          chain.get("solver", "two_bone"), chain.get("goal", ""), chain.get("pole", ""),
                          settings.get("iterations", 12), settings.get("precision", 0.001), settings.get("stretch", 0.0)))
        self._refreshing = False
        self._update_summary()

    def settings(self) -> dict[str, Any]:
        result = dict(self._settings)
        chains = []
        for row in range(self.table.rowCount()):
            cells = [_table_text(self.table, row, column) for column in range(len(self.HEADERS))]
            chains.append({"name": cells[0], "start_bone": cells[1], "end_bone": cells[2], "solver": cells[3],
                           "goal": cells[4], "pole": cells[5], "settings": {"iterations": int(_number_or_default(cells[6], 12)),
                           "precision": _number_or_default(cells[7], 0.001), "stretch": _number_or_default(cells[8], 0.0)}})
        result.update({"retarget_root": self.retarget_root.text().strip(), "chains": chains})
        return result

    def add_chain(self) -> None:
        index = self.table.rowCount() + 1
        self._append((f"Chain {index}", "start_bone", "end_bone", "two_bone", f"Goal_{index}", f"Pole_{index}", 12, 0.001, 0.0))
        self._edited()

    def delete_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self._edited()

    def _append(self, values) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate(values): self.table.setItem(row, column, QTableWidgetItem(str(value)))

    def _edited(self, *_args) -> None:
        if not self._refreshing:
            self._update_summary(); self.changed.emit()

    def _update_summary(self) -> None:
        solvers = sorted({_table_text(self.table, row, 3) for row in range(self.table.rowCount())})
        self.summary.setText(f"{self.table.rowCount()} chains • " + (", ".join(solvers) if solvers else "no solvers"))


class IKRetargeterEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.source = QLineEdit(self); self.target = QLineEdit(self)
        self.root_scale = QDoubleSpinBox(self); self.root_scale.setRange(0.001, 1000.0); self.root_scale.setValue(1.0)
        form.addRow("Source IK Rig", self.source); form.addRow("Target IK Rig", self.target); form.addRow("Root Scale", self.root_scale)
        root.addLayout(form)
        buttons = QHBoxLayout()
        add = QPushButton("+ Chain Mapping", self); add.clicked.connect(self.add_mapping)
        remove = QPushButton("Delete Mapping", self); remove.clicked.connect(self.delete_selected)
        buttons.addWidget(add); buttons.addWidget(remove); buttons.addStretch(1); root.addLayout(buttons)
        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(["Source Chain", "Target Chain", "Translation", "Rotation", "Weight"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.table, 1)
        self._settings: dict[str, Any] = {}; self._refreshing = False
        for widget in (self.source, self.target): widget.textChanged.connect(self._edited)
        self.root_scale.valueChanged.connect(self._edited); self.table.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._settings = dict(values or {}); root = dict(self._settings.get("root_settings") or {})
        self._refreshing = True
        self.source.setText(str(self._settings.get("source_ik_rig_id") or "")); self.target.setText(str(self._settings.get("target_ik_rig_id") or ""))
        self.root_scale.setValue(float(root.get("scale", 1.0))); self.table.setRowCount(0)
        for item in self._settings.get("chain_mapping") or ():
            self._append((item.get("source", ""), item.get("target", ""), item.get("translation_mode", "scaled"),
                          item.get("rotation_mode", "interpolated"), item.get("weight", 1.0)))
        self._refreshing = False

    def settings(self) -> dict[str, Any]:
        result = dict(self._settings)
        mapping = []
        for row in range(self.table.rowCount()):
            mapping.append({"source": _table_text(self.table, row, 0), "target": _table_text(self.table, row, 1),
                            "translation_mode": _table_text(self.table, row, 2), "rotation_mode": _table_text(self.table, row, 3),
                            "weight": _table_float(self.table, row, 4)})
        root = dict(result.get("root_settings") or {}); root["scale"] = self.root_scale.value()
        result.update({"source_ik_rig_id": self.source.text().strip(), "target_ik_rig_id": self.target.text().strip(),
                       "chain_mapping": mapping, "root_settings": root})
        return result

    def add_mapping(self) -> None:
        self._append(("Source Chain", "Target Chain", "scaled", "interpolated", 1.0)); self._edited()

    def delete_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self._edited()

    def _append(self, values) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate(values): self.table.setItem(row, column, QTableWidgetItem(str(value)))

    def _edited(self, *_args) -> None:
        if not self._refreshing: self.changed.emit()


class ProceduralIKEditorWidget(QWidget):
    changed = Signal()

    HEADERS = ("Limb", "Root Bone", "Joint Bone", "End Bone", "Pole X/Y/Z", "Probe Up", "Probe Down", "Foot Offset")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        note = QLabel("Ground probes run after authored animation. Each row solves one two-bone limb and contributes to pelvis compensation.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#9cb4c5;")
        root.addWidget(note)
        self.table = QTableWidget(0, len(self.HEADERS), self)
        self.table.setHorizontalHeaderLabels(list(self.HEADERS))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.table, 1)
        controls = QHBoxLayout()
        humanoid = QPushButton("Create Humanoid Legs")
        add = QPushButton("+ Limb")
        remove = QPushButton("Delete Limb")
        controls.addWidget(humanoid)
        controls.addWidget(add)
        controls.addWidget(remove)
        controls.addStretch(1)
        self.summary = QLabel("No grounded limbs")
        controls.addWidget(self.summary)
        root.addLayout(controls)
        humanoid.clicked.connect(self.create_humanoid_legs)
        add.clicked.connect(self.add_limb)
        remove.clicked.connect(self.delete_selected)
        self.table.itemChanged.connect(self._changed)

    def load_limbs(self, limbs: list[dict[str, Any]] | None) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for limb in limbs or ():
            self._append_limb(dict(limb))
        self.table.blockSignals(False)
        self._update_summary()

    def limbs(self) -> list[dict[str, Any]]:
        values = []
        for row in range(self.table.rowCount()):
            values.append({
                "id": _table_text(self.table, row, 0),
                "root_bone": _table_text(self.table, row, 1),
                "joint_bone": _table_text(self.table, row, 2),
                "end_bone": _table_text(self.table, row, 3),
                "pole_vector": _parse_vector(_table_text(self.table, row, 4), (0.0, 0.0, 1.0)),
                "probe_height": _table_float(self.table, row, 5),
                "probe_depth": _table_float(self.table, row, 6),
                "foot_offset": _table_float(self.table, row, 7),
            })
        return values

    def create_humanoid_legs(self) -> None:
        self.load_limbs([
            {"id": "left_leg", "root_bone": "thigh_l", "joint_bone": "calf_l", "end_bone": "foot_l", "pole_vector": [0, 0, 1], "probe_height": 0.5, "probe_depth": 1.0, "foot_offset": 0.04},
            {"id": "right_leg", "root_bone": "thigh_r", "joint_bone": "calf_r", "end_bone": "foot_r", "pole_vector": [0, 0, 1], "probe_height": 0.5, "probe_depth": 1.0, "foot_offset": 0.04},
        ])
        self.changed.emit()

    def add_limb(self) -> None:
        self.table.blockSignals(True)
        index = self.table.rowCount() + 1
        self._append_limb({"id": f"limb_{index}", "pole_vector": [0, 0, 1], "probe_height": 0.5, "probe_depth": 1.0, "foot_offset": 0.04})
        self.table.blockSignals(False)
        self._changed()

    def delete_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        if rows:
            self._changed()

    def validation_issues(self) -> list[str]:
        limbs = self.limbs()
        identifiers = [item["id"] for item in limbs]
        issues = []
        if "" in identifiers or len(identifiers) != len(set(identifiers)):
            issues.append("Procedural limb IDs must be present and unique.")
        for limb in limbs:
            if not all(limb[key] for key in ("root_bone", "joint_bone", "end_bone")):
                issues.append(f"{limb['id'] or 'Limb'} requires root, joint, and end bones.")
            if limb["probe_height"] < 0.0 or limb["probe_depth"] <= 0.0:
                issues.append(f"{limb['id'] or 'Limb'} requires non-negative probe height and positive probe depth.")
        return issues

    def _append_limb(self, limb: dict[str, Any]) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        pole = limb.get("pole_vector") or [0, 0, 1]
        values = (
            limb.get("id", ""), limb.get("root_bone", ""), limb.get("joint_bone", ""), limb.get("end_bone", ""),
            ", ".join(str(value) for value in pole), limb.get("probe_height", 0.5),
            limb.get("probe_depth", 1.0), limb.get("foot_offset", 0.04),
        )
        for column, value in enumerate(values):
            self.table.setItem(row, column, QTableWidgetItem(str(value)))

    def _changed(self, *_args) -> None:
        self._update_summary()
        self.changed.emit()

    def _update_summary(self) -> None:
        count = self.table.rowCount()
        self.summary.setText(f"{count} grounded limb{'s' if count != 1 else ''}" if count else "No grounded limbs")


class VehicleRigBindingDialog(QDialog):
    """Preview one saved level edit. The caller validates both records again before publishing."""

    def __init__(self, api, rig, levels, parent=None):
        super().__init__(parent)
        self.api = api
        self.rig = rig
        self.levels = levels
        self.setWindowTitle("Bind Vehicle Rig to Level")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        wheel_count = len(api.get_vehicle_rig(rig.asset_id)["wheels"])
        name = QLabel(f"{rig.source_path.name}  •  {wheel_count} wheels")
        name.setTextFormat(Qt.PlainText)
        layout.addWidget(name)
        form = QFormLayout()
        self.level = QComboBox()
        self.chassis = QComboBox()
        for item in levels:
            self.level.addItem(item.source_path.relative_to(api.project_root).as_posix())
        form.addRow("Saved level", self.level)
        form.addRow("Chassis actor", self.chassis)
        layout.addLayout(form)
        self.create_meshes = QCheckBox("Create visible wheels and links for unassigned mounts")
        self.create_meshes.setChecked(True)
        layout.addWidget(self.create_meshes)
        self.cargo_body = QCheckBox("Fit six-wheel cargo body to the modern Vehicle starter")
        self.cargo_body.setToolTip("For the MTVR layout. Replaces starter meshes, box dimensions, mass and "
                                   "inertia, and adjusts the standard chase camera. Keeps surface settings.")
        self.cargo_body.setVisible(wheel_count == 6)
        layout.addWidget(self.cargo_body)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.PlainText)
        layout.addWidget(self.notice)
        self.replace = QCheckBox("Replace the existing rig on this actor")
        layout.addWidget(self.replace)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.apply_button = buttons.addButton("Bind to Level", QDialogButtonBox.AcceptRole)
        buttons.button(QDialogButtonBox.Cancel).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.level.currentIndexChanged.connect(self._load_actors)
        self.chassis.currentIndexChanged.connect(self._update_preview)
        self.replace.toggled.connect(self._update_button)
        self._load_actors()

    @property
    def selected_level(self):
        return self.levels[self.level.currentIndex()]

    def _load_actors(self):
        with QSignalBlocker(self.chassis):
            self.chassis.clear()
            try:
                rows = self.api.level_actors(self.selected_level.asset_id)
            except (OSError, ValueError, KeyError, RuntimeError) as exc:
                self._update_preview()
                self.notice.setText(f"Cannot read this level. {exc}")
                return
            for row in sorted(rows, key=lambda actor: actor.get("role") != "player_vehicle"):
                body = row.get("rigid_body") or {}
                if (not body or body.get("kinematic") or not body.get("dynamic", True)
                        or not body.get("enabled", True) or not row.get("enabled", True)
                        or row.get("editor_locked") or row.get("attachment") or row.get("character_controller")
                        or not row.get("name")):
                    continue
                linked = row.get("vehicle_rig_source") or {}
                current = linked.get("path") or ("an inline rig" if "vehicle_rig" in row else "")
                self.chassis.addItem(row["name"], current)
        self._update_preview()

    def _update_preview(self):
        self.cargo_body.setChecked(False)
        self.replace.setChecked(False)
        existing = self.chassis.currentData()
        self.replace.setVisible(bool(existing))
        if not self.chassis.currentText():
            self.notice.setText("Choose a saved level with an unlocked dynamic rigid body. The Vehicle template includes one.")
        else:
            warning = f" This replaces {existing}." if existing else ""
            self.notice.setText(
                f"Save a link to this rig on {self.chassis.currentText()} in {self.level.currentText()}. "
                f"Add driving controls if needed and keep existing wheel overrides.{warning}"
            )
        self._update_button()

    def _update_button(self):
        self.apply_button.setEnabled(
            bool(self.chassis.currentText()) and (not self.chassis.currentData() or self.replace.isChecked())
        )


class VehicleLinkageDialog(QDialog):
    """Edit real joint dimensions and optional existing actor names before binding."""

    def __init__(self, rig, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mechanical IK • Double wishbones")
        self.resize(710, 510)
        self.rig = rig
        self.original = deepcopy(rig.get("linkage", {}))
        self.fields = {}
        layout = QVBoxLayout(self)
        help_text = QLabel(
            "Shorten the upper arm for camber gain. Positive camber tips the wheel top outward. Positive caster leans the upper pivot rearward. "
            "A sliding rack steers the wheels and the driven shafts telescope with travel."
        )
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        dimensions = QGridLayout()
        for index, (key, label) in enumerate((
            ("arm_length", "Lower arm"), ("upper_arm_length", "Upper arm"),
            ("upright_height", "Upright height"), ("caster", "Caster"),
            ("static_camber", "Camber at zero travel"),
            ("steering_arm", "Steering arm setback"), ("steering_inset", "Steering arm inset"),
            ("shaft_length", "CV shaft at rest"), ("max_plunge", "Plunge either way"),
            ("max_inboard_angle", "Inner joint limit"), ("max_outboard_angle", "Outer joint limit"),
            ("rack_travel", "Rack travel either way"),
        )):
            field = QDoubleSpinBox()
            self.fields[key] = field
            field.setDecimals(3)
            signed = key in ("static_camber", "caster")
            is_angle = signed or key.endswith("angle")
            field.setAccessibleName(label)
            if signed:
                field.setRange(-45., 45.)
            else:
                field.setRange(0., 89.999 if is_angle else 100000.)
            field.setSuffix("°" if is_angle else " mm")
            default = DEFAULT_GEOMETRY.get(key, 0.)
            if key == "upper_arm_length":
                default = self.original.get("arm_length", DEFAULT_GEOMETRY["arm_length"])
            field.setValue(self.original.get(key, default) * (1. if is_angle else 1000.))
            field.setProperty("initial", field.value())
            if key == "rack_travel":
                field.setSpecialValueText("From steering stop")
                field.setToolTip("Set zero to calculate the safe rack travel for the current steering stop.")
            row, column = divmod(index, 2)
            dimensions.addWidget(QLabel(label), row, column * 2)
            dimensions.addWidget(field, row, column * 2 + 1)
        fit = QPushButton("Fit low-speed steering")
        fit.setToolTip("Use wheelbase and track to align turning circles at two-thirds of the steering limit.")
        fit.clicked.connect(self._fit_steering)
        dimensions.addWidget(fit, 6, 2, 1, 2)
        layout.addLayout(dimensions)
        note = QLabel("Optional Garden actors • Leave blank to generate parts. Each actor needs a unit-length mesh along local X.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.targets = QTableWidget(len(rig["wheels"]), 4)
        self.targets.setHorizontalHeaderLabels(["Upper arm", "Lower arm", "Tie rod", "CV shaft"])
        self.targets.setVerticalHeaderLabels([w["wheel_id"] for w in rig["wheels"]])
        self.roles = ("upper_arm", "lower_arm", "tie_rod", "halfshaft")
        for row, wheel in enumerate(rig["wheels"]):
            bindings = self.original.get("bindings", {}).get(wheel["wheel_id"], {})
            for col, role in enumerate(self.roles):
                cell = QTableWidgetItem(bindings.get(role, ""))
                if role not in link_roles(wheel):
                    cell.setText("—")
                    cell.setFlags(Qt.NoItemFlags)
                self.targets.setItem(row, col, cell)
        self.targets.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.targets)
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        self.problem.setTextFormat(Qt.PlainText)
        self.problem.setStyleSheet("color:#ffae80")
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _fit_steering(self):
        try:
            geometry = self._dimensions()
            geometry.pop("bindings", None)
            values = fit_steering_linkage({**self.rig, "linkage": geometry})["linkage"]
        except ValueError as exc:
            self.problem.setText(str(exc))
            return
        self.fields["steering_inset"].setValue(values["steering_inset"] * 1000.)
        self.fields["rack_travel"].setValue(0.)
        self.problem.setText("Inset fitted at two-thirds lock. Rack travel will follow the steering stop.")

    def _dimensions(self):
        geometry = deepcopy(self.original)
        for key, field in self.fields.items():
            if key in geometry and field.value() == field.property("initial"):
                continue  # Retain sub-millimetre precision on unedited dimensions.
            if key == "rack_travel" and not field.value():
                geometry.pop(key, None)
            else:
                geometry[key] = field.value() / (1. if field.suffix() == "°" else 1000.)
        return geometry

    def accept(self):
        geometry = self._dimensions()
        bindings = {}
        for row, wheel in enumerate(self.rig["wheels"]):
            assigned = {}
            for col, role in enumerate(self.roles):
                if role in link_roles(wheel):
                    target = self.targets.item(row, col).text().strip()
                    if target:
                        assigned[role] = target
            if assigned:
                bindings[wheel["wheel_id"]] = assigned
        geometry["bindings"] = bindings
        try:
            self.geometry_values = normalize_vehicle_rig({**self.rig, "linkage": geometry})["linkage"]
        except ValueError as exc:
            self.problem.setText(str(exc))
            return
        super().accept()


class VehicleDriveDialog(QDialog):
    """Edit the engine, tires, service brakes and power distribution together."""

    def __init__(self, drive, parent=None, *, wheels=None, abs_settings=None, torque_split=None,
                 traction_control=None):
        super().__init__(parent)
        if wheels is None and isinstance(parent, VehicleRigEditorWidget):
            wheels = parent.wheels()
            abs_settings = parent.abs_settings
            torque_split = parent.torque_split
            traction_control = parent.traction_control
        self.driven = Counter(w.get("axle", "rear") for w in wheels or () if w.get("driven", True))
        self.drive = normalize_drivetrain(drive)
        self.abs_settings = deepcopy(abs_settings)
        self.torque_split = deepcopy(torque_split)
        self.traction_control = deepcopy(traction_control)
        self.setWindowTitle("Drivetrain, brakes and traction control")
        self.resize(680, 550)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.fields = {}
        self._engine_page()
        self._tire_page()
        self._split_page()
        self.use_abs, self.abs_fields = self._slip_page(
            "Brakes", "Enable anti-lock braking (ABS)", self.abs_settings, normalize_abs,
            "ABS releases service brake pressure when a wheel slides. The handbrake stays independent.",
            "pressure", "slower", "Below this speed ABS turns off so the vehicle can stop.")
        self.use_traction, self.traction_fields = self._slip_page(
            "Traction control", "Limit driven wheel spin", self.traction_control, normalize_traction_control,
            "Reduce engine torque when the driven wheels spin too fast. Restore it gradually as grip returns.",
            "torque", "faster", "Use this speed as the lower bound when measuring slip during launch.")
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        self.problem.setStyleSheet("color:#ffae80")
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _page(self, title, help_text):
        page = QWidget()
        layout = QVBoxLayout(page)
        note = QLabel(help_text)
        note.setWordWrap(True)
        layout.addWidget(note)
        self.tabs.addTab(page, title)
        return layout

    @staticmethod
    def _field(layout, label, value, tooltip=""):
        field = QLineEdit(str(value))
        field.setAccessibleName(label)
        field.setToolTip(tooltip)
        layout.addRow(label, field)
        return field

    def _engine_page(self):
        layout = self._page("Engine", "The gearbox selects a ratio from road speed and load. "
                            "Enter the torque available at full throttle for each engine speed.")
        grid = QGridLayout()
        for index, (key, label) in enumerate((
            ("idle_rpm", "Idle RPM"), ("redline_rpm", "Rev limit RPM"),
            ("downshift_rpm", "Shift down RPM"), ("upshift_rpm", "Shift up RPM"),
            ("shift_time", "Shift time (s)"), ("efficiency", "Efficiency (0–1)"),
            ("final_drive", "Final drive ratio"), ("reverse_ratio", "Reverse ratio"),
        )):
            row, column = divmod(index, 2)
            field = QLineEdit(str(self.drive[key]))
            self.fields[key] = field
            field.setAccessibleName(label)
            grid.addWidget(QLabel(label), row, column * 2)
            grid.addWidget(field, row, column * 2 + 1)
        layout.addLayout(grid)
        self.gears = QLineEdit(", ".join(map(str, self.drive["forward_gears"])))
        self.gears.setAccessibleName("Forward gear ratios")
        layout.addWidget(QLabel("Forward gear ratios, highest ratio first, separated by commas"))
        layout.addWidget(self.gears)
        self.curve = QTableWidget(0, 2)
        self.curve.setHorizontalHeaderLabels(["Engine speed (RPM)", "Torque (N·m)"])
        self.curve.horizontalHeader().setStretchLastSection(True)
        self.curve.setColumnWidth(0, 220)
        self.curve.setAccessibleName("Engine torque curve")
        for point in self.drive["torque_curve"]:
            self._append_point(*point)
        layout.addWidget(self.curve, 1)
        controls = QHBoxLayout()
        add, remove = QPushButton("Add point"), QPushButton("Remove selected point")
        add.clicked.connect(lambda: self._append_point("", ""))
        remove.clicked.connect(lambda: self.curve.removeRow(self.curve.currentRow()))
        controls.addWidget(add)
        controls.addWidget(remove)
        controls.addStretch()
        layout.addLayout(controls)

    def _append_point(self, rpm, torque):
        row = self.curve.rowCount()
        self.curve.insertRow(row)
        self.curve.setItem(row, 0, QTableWidgetItem(str(rpm)))
        self.curve.setItem(row, 1, QTableWidgetItem(str(torque)))

    def _tire_page(self):
        layout = self._page("Tire grip", "Acceleration, braking and cornering share each tire’s available grip. "
                            "Set tire stiffness in the wheel table to control how far each tire compresses.")
        fields = QFormLayout()
        for key, label, hint in (
            ("wheel_inertia", "Wheel inertia (kg·m²)", "Heavier wheels take longer to spin up and slow down."),
            ("friction", "Tire friction", "Higher friction allows more force before the tire slides."),
            ("longitudinal_stiffness", "Longitudinal stiffness", "How strongly the tire reacts to wheel spin or lock."),
            ("cornering_stiffness", "Cornering stiffness", "How strongly the tire resists sliding sideways."),
            ("camber_stiffness", "Camber stiffness", "Side force from a rolling tire leaning into a turn."),
        ):
            self.fields[key] = self._field(fields, label, self.drive[key], hint)
        layout.addLayout(fields)
        layout.addStretch()

    def _split_page(self):
        layout = self._page("Torque split", "Viscous lock resists differences in speed. "
                            "Rigid lock keeps speeds together and overrides the viscous value until unlocked.")
        self.use_split = QCheckBox("Set torque by axle")
        layout.addWidget(self.use_split)
        fields = QFormLayout()
        self.fields["differential_lock"] = self._field(
            fields, "Shared viscous lock (0–1)", self.drive["differential_lock"], "Applies when torque is shared equally.")
        split = self.torque_split or {}
        self.center_lock = self._field(fields, "Center viscous lock (0–1)", split.get("center_lock", 0.),
                                       "Reduces speed differences between driven axles.")
        layout.addLayout(fields)
        self.center_locked = QCheckBox("Rigidly lock the driven axles together")
        self.center_locked.setChecked(split.get("center_locked", False))
        self.center_locked.toggled.connect(lambda: self._set_split_enabled(self.use_split.isChecked()))
        layout.addWidget(self.center_locked)
        self.axles = QTableWidget(len(self.driven), 5)
        self.axles.setAccessibleName("Driven axle torque distribution")
        self.axles.setHorizontalHeaderLabels(["Driven axle", "Wheels", "Torque (%)", "Viscous (0–1)", "Rigid lock"])
        self.axles.horizontalHeader().setStretchLastSection(True)
        self.axles.horizontalHeaderItem(4).setToolTip("Force the wheels on this axle to turn together.")
        self.axles.horizontalHeaderItem(3).setToolTip("Reduces speed differences between wheels on this axle.")
        previous = {a["axle"]: a for a in split.get("axles", ())}
        order = [name for name in previous if name in self.driven] + [name for name in self.driven if name not in previous]
        self.driven = {name: self.driven[name] for name in order}
        for row, (name, count) in enumerate(self.driven.items()):
            item = previous.get(name, {})
            percent = format(Decimal(str(item.get("share", 0))) * 100, "f")
            for column, value in enumerate((name, count, percent, item.get("lock", 0.))):
                cell = QTableWidgetItem(str(value))
                if column < 2:
                    cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                self.axles.setItem(row, column, cell)
            locked = QTableWidgetItem()
            locked.setFlags((locked.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
            locked.setCheckState(Qt.Checked if item.get("locked", False) else Qt.Unchecked)
            locked.setData(Qt.AccessibleTextRole, f"Rigid lock for {name} axle")
            self.axles.setItem(row, 4, locked)
            self._lock_changed(locked)
        self.axles.resizeColumnsToContents()
        self.axles.setColumnWidth(3, max(116, self.axles.columnWidth(3)))
        self.axles.itemChanged.connect(self._lock_changed)
        self.total = QLabel()
        if not previous:
            self._share_equally()
        layout.addWidget(self.axles, 1)
        self.balance = QPushButton("Split equally per wheel")
        self.balance.clicked.connect(self._share_equally)
        self.total.setWordWrap(True)
        layout.addWidget(self.total)
        layout.addWidget(self.balance)
        self.axles.itemChanged.connect(self._update_total)
        self.use_split.toggled.connect(self._set_split_enabled)
        self.use_split.setChecked(self.torque_split is not None)
        self._set_split_enabled(self.use_split.isChecked())

    def _lock_changed(self, item):
        if item.column() == 4:
            viscous = self.axles.item(item.row(), 3)
            flags = Qt.ItemIsEditable | Qt.ItemIsEnabled
            locked = item.checkState() == Qt.Checked
            with QSignalBlocker(self.axles):
                item.setText("Locked" if locked else "Off")
                viscous.setFlags(viscous.flags() & ~flags if locked else viscous.flags() | flags)

    def _set_split_enabled(self, enabled):
        self.fields["differential_lock"].setEnabled(not enabled)
        self.center_locked.setEnabled(enabled and len(self.driven) > 1)
        self.center_lock.setEnabled(self.center_locked.isEnabled() and not self.center_locked.isChecked())
        self.axles.setEnabled(enabled)
        self.balance.setEnabled(enabled and bool(self.driven))
        self.total.setVisible(enabled)
        self._update_total()

    def _share_equally(self):
        # Distribute exact thousandths of a percent, including the remainder.
        with QSignalBlocker(self.axles):
            wheels = sum(self.driven.values())
            seen, last = 0, 0
            for row, count in enumerate(self.driven.values()):
                seen += count
                cumulative = round(100000 * seen / wheels)
                self.axles.item(row, 2).setText(f"{(cumulative - last) / 1000:g}")
                last = cumulative
        self._update_total()

    def _update_total(self):
        if not self.driven:
            self.total.setText("Check Drive on at least one wheel in the wheel table first.")
            return
        try:
            total = sum(float(_table_text(self.axles, i, 2)) for i in range(self.axles.rowCount()))
        except ValueError:
            self.total.setText("Enter a number for each torque percentage.")
            return
        label = f"Total {total:.8g}% of 100%"
        self.total.setText(label if abs(total - 100.) <= 1.e-7 else label + "  •  Adjust the shares to reach 100%.")

    def _slip_page(self, title, toggle, settings, normalize, note, output, direction, speed_hint):
        layout = self._page(title, note)
        enabled = QCheckBox(toggle)
        layout.addWidget(enabled)
        values = normalize(settings or {})
        controls = QWidget()
        fields = QFormLayout(controls)
        inputs = {}
        for key, label, hint in (
            ("slip_limit", "Reduce above slip (0–1)", f"0.18 means the tire turns 18% {direction} than road speed."),
            ("slip_restore", "Restore below slip (0–1)", "Choose a smaller value than the reduction threshold."),
            ("min_speed", "Minimum speed (m/s)" if output == "pressure" else "Speed floor (m/s)", speed_hint),
            ("release_rate", f"Reduce {output} (/s)", f"A rate of 8 removes full {output} in 0.125 seconds."),
            ("apply_rate", f"Restore {output} (/s)", f"A rate of 2 restores full {output} in 0.5 seconds."),
        ):
            inputs[key] = self._field(fields, label, values[key], hint)
        layout.addWidget(controls)
        layout.addStretch()
        enabled.setChecked(settings is not None)
        controls.setEnabled(enabled.isChecked())
        enabled.toggled.connect(controls.setEnabled)
        return enabled, inputs

    def _read_split(self):
        if not self.use_split.isChecked():
            return None
        try:
            rows = [{
                "axle": name,
                "share": float(Decimal(_table_text(self.axles, row, 2)) / 100),
                "lock": float(_table_text(self.axles, row, 3)),
            } for row, name in enumerate(self.driven)]
            center = float(self.center_lock.text())
        except (ValueError, ArithmeticError) as exc:
            raise ValueError("Enter a numeric torque percentage and lock value for each driven axle.") from exc
        if not rows:
            raise ValueError("Check Drive on at least one wheel in the wheel table first.")
        if abs(sum(row["share"] for row in rows) - 1.) > 1.e-9:
            raise ValueError("Allocate 100% of the torque between the driven axles.")
        split = {"center_lock": center, "axles": rows}
        # Preserve absent optional flags on assets authored before rigid locks.
        previous = self.torque_split or {}
        if self.center_locked.isChecked() or "center_locked" in previous:
            split["center_locked"] = self.center_locked.isChecked()
        explicit = {row["axle"] for row in previous.get("axles", ()) if "locked" in row}
        for row, axle in enumerate(rows):
            locked = self.axles.item(row, 4).checkState() == Qt.Checked
            if locked or axle["axle"] in explicit:
                axle["locked"] = locked
        return normalize_torque_split(split, self.driven)

    def accept(self):
        try:
            drive = {k: float(field.text()) if field.isEnabled() else self.drive[k]
                     for k, field in self.fields.items()}
            drive["forward_gears"] = [float(value) for value in self.gears.text().split(",")]
            drive["torque_curve"] = [[float(_table_text(self.curve, row, i)) for i in range(2)]
                                     for row in range(self.curve.rowCount())]
        except ValueError:
            self.problem.setText("Enter a number in each engine, tire and lock field and each torque curve cell.")
            return
        try:
            drive = normalize_drivetrain(drive)
        except ValueError as exc:
            self.problem.setText(str(exc))
            return
        try:
            split = self._read_split()
        except ValueError as exc:
            self.tabs.setCurrentIndex(2)
            self.problem.setText(str(exc))
            return
        assists = {}
        for key, enabled, fields, normalize in (
            ("abs", self.use_abs, self.abs_fields, normalize_abs),
            ("traction_control", self.use_traction, self.traction_fields, normalize_traction_control),
        ):
            if not enabled.isChecked():
                continue
            inputs = {}
            for name, field in fields.items():
                try:
                    inputs[name] = float(field.text())
                except ValueError:
                    self.tabs.setCurrentWidget(enabled.parentWidget())
                    field.setFocus()
                    self.problem.setText(f"Enter a number for {field.accessibleName()}.")
                    return
            try:
                assists[key] = normalize(inputs)
            except ValueError as exc:
                self.tabs.setCurrentWidget(enabled.parentWidget())
                self.problem.setText(str(exc))
                return
        self.drive, self.torque_split = drive, split
        self.abs_settings = assists.get("abs")
        self.traction_control = assists.get("traction_control")
        self.problem.clear()
        super().accept()


class VehicleTireDialog(QDialog):
    """Compare tire settings under a common static load before applying one undoable edit."""

    COLUMNS = ("tire_width", "radial_stiffness", "pressure_kpa", "reference_pressure_kpa")

    def __init__(self, wheels, mass, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Tires and contact patches")
        self.resize(840, 380)
        self.wheels = deepcopy(wheels)
        try:
            load = float(mass) * 9.81 / max(1, len(wheels))
        except (TypeError, ValueError):
            load = 0.
        self.load = load if math.isfinite(load) and load > 0. else 0.
        layout = QVBoxLayout(self)
        note = QLabel("Set width and stiffness first. Enter both the current pressure and the pressure at which "
                      "stiffness was measured. Clear both pressures to use fixed stiffness.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(len(wheels), len(self.COLUMNS) + 2)
        self.table.setAccessibleName("Wheel dimensions and pressure")
        self.table.setHorizontalHeaderLabels([
            "Wheel", "Width (m)", "Stiffness (N/m)", "Pressure (kPa)", "Reference (kPa)", "Estimated patch",
        ])
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        for column, hint in enumerate((
            "The wheel ID comes from Wheel Setup.",
            "Tire section width in metres. For example, 205 mm is 0.205 m.",
            "Radial stiffness at the reference pressure. Zero means a rigid tire.",
            "Current inflation pressure, in kilopascals. Use the same units for both pressure values.",
            "Pressure used to calibrate the tire’s radial stiffness.",
            "Estimated contact area, width and length using an even share of static chassis weight.",
        )):
            self.table.horizontalHeaderItem(column).setToolTip(hint)
        for row, wheel in enumerate(wheels):
            values = [wheel["wheel_id"], *(wheel.get(key, "") for key in self.COLUMNS), ""]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column in (0, len(values) - 1):
                    cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(row, column, cell)
            self._refresh(row)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemChanged.connect(lambda item: self._refresh(item.row()))
        layout.addWidget(self.table, 1)
        hint = (f"Estimated at {self.load:,.0f} N per wheel on level ground, assuming equal weight distribution. "
                "Actual loads vary as the vehicle moves." if self.load else "Set a positive vehicle mass for estimates.")
        caption = QLabel(hint)
        caption.setWordWrap(True)
        layout.addWidget(caption)
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        self.problem.setStyleSheet("color:#ffae80")
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _read_wheel(self, row):
        wheel = self.wheels[row].copy()
        for column, key in enumerate(self.COLUMNS, 1):
            text = _table_text(self.table, row, column)
            if not text and key != "radial_stiffness":
                wheel.pop(key, None)
                continue
            try:
                wheel[key] = float(text)
            except ValueError as exc:
                label = self.table.horizontalHeaderItem(column).text()
                raise ValueError(f"Enter a number for {label}.") from exc
        # Keep all validation (including pressure pairs) in the shared rig loader.
        normalize_vehicle_rig({"wheels": [wheel]})
        return wheel

    def _refresh(self, row):
        result = self.table.item(row, self.table.columnCount() - 1)
        try:
            wheel = self._read_wheel(row)
            patch = tire_footprint(wheel, self.load)
            if not self.load:
                label = "Check mass"
            elif not patch["area_m2"]:
                label = "Pressure off"
            else:
                label = (f"{patch['area_m2'] * 10000:.1f} cm² · {patch['width_m'] * 1000:.0f} mm wide"
                         f" × {patch['length_m'] * 1000:.0f} mm long")
            issue = ""
        except ValueError as exc:
            label, issue = "Check settings", str(exc)
        with QSignalBlocker(self.table):
            result.setText(label)
            result.setToolTip(issue)

    def accept(self):
        pending = []
        for row in range(len(self.wheels)):
            try:
                pending.append(self._read_wheel(row))
            except ValueError as exc:
                self.table.selectRow(row)
                self.problem.setText(f"{self.wheels[row]['wheel_id']} — {exc}")
                return
        self.wheels = pending
        self.problem.clear()
        super().accept()


class VehicleRigEditorWidget(QWidget):
    changed = Signal()
    bindRequested = Signal()
    referenceRequested = Signal(str)
    MANAGED_FIELDS = frozenset({"wheels", "linkage", "drivetrain", "abs", "torque_split", "traction_control"})

    HEADERS = (
        "Wheel ID", "Mount X", "Mount Y", "Mount Z", "Radius", "Rest length", "Travel",
        "Spring", "Damping", "Axle", "Steer", "Drive", "Brake torque", "Collision mask", "Wheel mesh",
        "Tire stiffness (N/m)",
    )
    _NUMBERS = ("radius", "suspension_rest_length", "suspension_travel", "spring_stiffness", "spring_damping")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        note = QLabel(
            "Place each mount in chassis-local metres (+Y up, +Z forward). Set a unique wheel ID and "
            "choose which wheels steer and drive. Leave Wheel mesh blank to generate a wheel when binding, or turn off visible wheels for simulation only."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color:#9cb4c5;")
        root.addWidget(note)
        reference = QHBoxLayout()
        self.reference = QComboBox()
        self.reference.setAccessibleName("Reference vehicle with calibrated low-speed steering")
        for key, label in REFERENCE_VEHICLES.items():
            self.reference.addItem(label, key)
        self.reference.setPlaceholderText("Choose a vehicle…")
        self.reference.setCurrentIndex(-1)
        self.apply_reference = QPushButton("Apply reference")
        self.apply_reference.setEnabled(False)
        self.reference.currentIndexChanged.connect(lambda i: self.apply_reference.setEnabled(i >= 0))
        self.apply_reference.setToolTip(
            "Replace vehicle dimensions, suspension, tires and drivetrain. Fit steering to the published "
            "turning circle at ride height. Keep compatible bindings. Review or Undo before saving."
        )
        self.apply_reference.clicked.connect(lambda: self.referenceRequested.emit(self.reference.currentData()))
        reference.addWidget(QLabel("Calibrated low-speed steering"))
        reference.addWidget(self.reference, 1)
        reference.addWidget(self.apply_reference)
        root.addLayout(reference)
        self.table = QTableWidget(0, len(self.HEADERS), self)
        self.table.setHorizontalHeaderLabels(list(self.HEADERS))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setMaximumWidth(158)
        for index, hint in {
            0: "Keep the same ID across Garden, Maya, Blender and Max.",
            5: "Distance from the mount to the unloaded wheel centre in metres.",
            6: "Extra travel below the rest length in metres.",
            7: "Spring stiffness in newtons per metre.",
            8: "Damping in newton seconds per metre.",
            9: "Two wheels with the same axle share an anti-roll bar.",
            12: "Maximum braking torque in newton metres.",
            13: "Use world_static, all or a positive decimal layer mask for Garden.",
            14: "Name of the wheel mesh or host node to animate. Use a different node per wheel.",
            15: "Radial tire stiffness in newtons per metre. Set 0 for a rigid tire. Higher values compress less.",
        }.items():
            self.table.horizontalHeaderItem(index).setToolTip(hint)
        self.table.setColumnWidth(15, 164)
        root.addWidget(self.table, 1)
        controls = QHBoxLayout()
        for label, callback in (
            ("4-wheel preset", self.create_four_wheel_rig),
            ("6-wheel preset", self.create_six_wheel_rig),
            ("+ Wheel", self.add_wheel),
            ("Delete wheel", self.delete_selected),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            controls.addWidget(button)
        controls.addStretch(1)
        bind = QPushButton("Bind to Level…")
        bind.setToolTip("Save the rig first. Choose a chassis in a saved level and preview the change.")
        bind.clicked.connect(self.bindRequested.emit)
        controls.addWidget(bind)
        root.addLayout(controls)
        self.use_linkage = QCheckBox("Mechanical IK")
        self.use_linkage.setToolTip("Swing the control arms, steer through tie rods and animate the driven shafts.")
        self.edit_linkage = QPushButton("Link dimensions and meshes…")
        self.edit_linkage.clicked.connect(self._edit_linkage)
        linkage_controls = QGridLayout()
        linkage_controls.addWidget(self.use_linkage, 0, 0)
        linkage_controls.addWidget(self.edit_linkage, 0, 1)
        self.use_drive = QCheckBox("Geared drivetrain")
        self.use_drive.setToolTip("Replace constant engine force with a torque curve, automatic gears and tire slip.")
        self.edit_drive = QPushButton("Gears, locks, ABS and traction…")
        self.edit_drive.setToolTip("Tune gears, tire grip, differential locks, anti-lock braking and traction control.")
        self.edit_drive.clicked.connect(self._edit_drive)
        self.use_drive.toggled.connect(self.edit_drive.setEnabled)
        self.use_drive.toggled.connect(self._changed)
        linkage_controls.addWidget(self.use_drive, 1, 0)
        linkage_controls.addWidget(self.edit_drive, 1, 1)
        tire_button = QPushButton("Tire stiffness")
        tire_button.setToolTip("Jump to the selected wheel’s tire stiffness. Use 0 for rigid tires.")
        tire_button.clicked.connect(self._focus_tire_stiffness)
        linkage_controls.addWidget(tire_button, 0, 2)
        self.edit_tires = QPushButton("Tires and pressure…")
        self.edit_tires.setToolTip("Compare width, stiffness, pressure and estimated tire contact area per wheel.")
        self.edit_tires.clicked.connect(self._edit_tires)
        linkage_controls.addWidget(self.edit_tires, 1, 2)
        linkage_controls.setColumnStretch(3, 1)
        root.addLayout(linkage_controls)
        self.load_linkage({})
        self.use_linkage.toggled.connect(self.edit_linkage.setEnabled)
        self.use_linkage.toggled.connect(self._changed)
        self.edit_tires.setEnabled(False)
        self.summary = QLabel("No wheels")
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        self.table.itemChanged.connect(self._changed)

    @staticmethod
    def reference_settings(current, reference):
        """Apply reference mechanics and preserve compatible artist and level bindings."""
        preset = vehicle_reference_rig(reference, fit_published_turn=True)
        old = [wheel_properties(wheel) for wheel in current.get("wheels", ())]
        available = {wheel["wheel_id"]: wheel for wheel in old}
        if len(available) != len(old):
            raise ValueError("Give each wheel a unique ID before applying a preset.")
        bindings = deepcopy(current.get("linkage", {}).get("bindings", {}))
        for wheel in preset["wheels"]:
            match = available.pop(wheel["wheel_id"], None)
            if match is None:
                # Preserve a custom wheel ID only for a unique axle and side.
                candidates = [row for row in available.values()
                              if row["axle"].casefold() == wheel["axle"].casefold()
                              and isinstance(row["mount_position"][0], (float, int))
                              and row["mount_position"][0] * wheel["mount_position"][0] > 0.]
                if len(candidates) == 1:
                    match = available.pop(candidates[0]["wheel_id"])
            if match is None:
                continue
            name = match["wheel_id"]
            removed = set(bindings.get(name, {})) - set(link_roles(wheel))
            if removed:
                raise ValueError(f"{name} cannot keep the {', '.join(sorted(removed))} binding. "
                                 "Reassign the link or use a separate rig.")
            # Preserve unknown host metadata while replacing all mechanical dimensions.
            wheel.update({key: value for key, value in match.items()
                          if key not in wheel or key in ("wheel_id", "mesh_binding", "collision_mask")})
        orphaned = [key for key, row in available.items() if row.get("mesh_binding") or bindings.get(key)]
        if orphaned:
            raise ValueError(f"No matching wheel for {', '.join(orphaned)}. Reassign its bindings or use a separate rig.")
        preset["chassis_binding"] = current.get("chassis_binding", "")
        preset["linkage"]["bindings"] = bindings
        return normalize_vehicle_rig({**current, **preset})

    def load_linkage(self, values):
        self.mass = values.get("mass", VehicleRigSettings().mass)
        self.traction_control = deepcopy(values.get("traction_control"))
        self.drive = deepcopy(values.get("drivetrain", {}))
        self.abs_settings = deepcopy(values.get("abs"))
        self.torque_split = deepcopy(values.get("torque_split"))
        with QSignalBlocker(self.use_drive):
            self.use_drive.setChecked("drivetrain" in values)
        self.edit_drive.setEnabled(self.use_drive.isChecked())
        self.linkage = deepcopy(values.get("linkage", {}))
        self.steer_stop = values.get("maximum_steer_angle", 32.)
        with QSignalBlocker(self.use_linkage):
            self.use_linkage.setChecked("linkage" in values)
        self.edit_linkage.setEnabled(self.use_linkage.isChecked())

    def _focus_tire_stiffness(self):
        if self.table.rowCount():
            row = max(0, self.table.currentRow())
            self.table.setCurrentCell(row, 15)
            self.table.scrollToItem(self.table.item(row, 15))
            self.table.setFocus()

    def _edit_tires(self):
        wheels = self.wheels()
        dialog = VehicleTireDialog(wheels, self.mass, self)
        try:
            if dialog.exec() == QDialog.Accepted and wheels != dialog.wheels:
                row = self.table.currentRow()
                self.load_wheels(dialog.wheels)
                if row >= 0:
                    self.table.selectRow(row)
                self.changed.emit()
        finally:
            dialog.deleteLater()

    def _edit_drive(self):
        dialog = VehicleDriveDialog(self.drive, self)
        try:
            if dialog.exec() == QDialog.Accepted:
                self.drive = dialog.drive
                self.abs_settings = dialog.abs_settings
                self.traction_control = dialog.traction_control
                self.torque_split = dialog.torque_split
                self._changed()
        finally:
            dialog.deleteLater()

    def apply_linkage(self, values):
        for key, data in (("drivetrain", self.drive), ("abs", self.abs_settings),
                          ("torque_split", self.torque_split), ("traction_control", self.traction_control)):
            if self.use_drive.isChecked() and data is not None:
                values[key] = deepcopy(data)
            else:
                values.pop(key, None)
        if self.use_linkage.isChecked():
            values["linkage"] = deepcopy(self.linkage)
        else:
            values.pop("linkage", None)

    def _edit_linkage(self):
        values = {"wheels": self.wheels(), "maximum_steer_angle": self.steer_stop}
        self.apply_linkage(values)
        dialog = VehicleLinkageDialog(values, self)
        try:
            if dialog.exec() == QDialog.Accepted:
                self.linkage = dialog.geometry_values
                self._changed()
        finally:
            dialog.deleteLater()

    def load_wheels(self, wheels: list[dict[str, Any]] | None) -> None:
        prepared = [wheel_properties(item) for item in wheels or ()]
        for item in prepared:
            mount = item.get("mount_position")
            if not isinstance(mount, (list, tuple)) or len(mount) != 3:
                raise ValueError("Wheel mounts require three coordinates.")
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
            for item in prepared:
                self._append_wheel(item)
        self._update_summary()

    def wheels(self) -> list[dict[str, Any]]:
        # Preserve invalid input in the undo snapshot. The shared validator explains
        # what must be fixed before saving instead of turning bad numbers into zero.
        values = []
        for row in range(self.table.rowCount()):
            def number(column: int) -> float | str:
                text = _table_text(self.table, row, column)
                try:
                    value = float(text)
                except ValueError:
                    return text
                return value if math.isfinite(value) else text

            item = deepcopy(self.table.item(row, 0).data(Qt.UserRole))
            item.update({
                "wheel_id": _table_text(self.table, row, 0),
                "mount_position": [number(column) for column in (1, 2, 3)],
                **{key: number(column) for column, key in enumerate(self._NUMBERS, start=4)},
                "axle": _table_text(self.table, row, 9),
                "steerable": self.table.item(row, 10).checkState() == Qt.Checked,
                "driven": self.table.item(row, 11).checkState() == Qt.Checked,
                "brake_torque": number(12),
                "collision_mask": _table_text(self.table, row, 13),
                "mesh_binding": _table_text(self.table, row, 14),
                "radial_stiffness": number(15),
            })
            values.append(item)
        return values

    def create_four_wheel_rig(self) -> None:
        self.load_wheels(vehicle_rig_preset(2)["wheels"])
        self.changed.emit()

    def create_six_wheel_rig(self) -> None:
        self.load_wheels(vehicle_rig_preset(3)["wheels"])
        self.changed.emit()

    def add_wheel(self) -> None:
        identifiers = {_table_text(self.table, row, 0) for row in range(self.table.rowCount())}
        number = self.table.rowCount() + 1
        while f"wheel_{number}" in identifiers:
            number += 1
        with QSignalBlocker(self.table):
            self._append_wheel({"wheel_id": f"wheel_{number}", "mount_position": [0, 0.56, 0]})
        self._changed()

    def delete_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        if rows:
            self._changed()

    def validation_issues(self) -> list[str]:
        try:
            rig = {"wheels": self.wheels(), "maximum_steer_angle": self.steer_stop}
            self.apply_linkage(rig)
            normalize_vehicle_rig(rig)
        except ValueError as exc:
            return [str(exc)]
        return []

    def _append_wheel(self, wheel: dict[str, Any]) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        settings = asdict(WheelRigSettings("", (0.0, 0.0, 0.0)))
        settings.update(wheel)
        values = (
            settings["wheel_id"], *settings["mount_position"], *(settings[key] for key in self._NUMBERS),
            settings["axle"], settings["steerable"], settings["driven"],
            settings["brake_torque"], settings["collision_mask"], settings["mesh_binding"],
            settings["radial_stiffness"],
        )
        for column, value in enumerate(values):
            cell = QTableWidgetItem(str(value))
            if column == 0:
                cell.setData(Qt.UserRole, wheel)
            elif column in (10, 11):
                cell.setFlags((cell.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
                cell.setText("")
                cell.setCheckState(Qt.Checked if value else Qt.Unchecked)
            self.table.setItem(row, column, cell)

    def _changed(self, *_args) -> None:
        self._update_summary()
        self.changed.emit()

    def _update_summary(self) -> None:
        rows = range(self.table.rowCount())
        # Keep wheel IDs visible while editing fields at the far right.
        with QSignalBlocker(self.table):
            self.table.setVerticalHeaderLabels([_table_text(self.table, row, 0) for row in rows])
        steer = sum(self.table.item(row, 10).checkState() == Qt.Checked for row in rows)
        driven = sum(self.table.item(row, 11).checkState() == Qt.Checked for row in rows)
        self.edit_tires.setEnabled(bool(rows))
        summary = [f"{len(rows)} wheels", f"{steer} steer", f"{driven} driven"]
        if self.use_drive.isChecked():
            if self.abs_settings is not None:
                summary.append("ABS on")
            if self.traction_control is not None:
                summary.append("Traction control on")
            if self.torque_split is not None:
                summary.append("Custom torque split")
                if self.torque_split.get("center_locked"):
                    summary.append("Center locked")
                locked = [row["axle"] for row in self.torque_split.get("axles", ()) if row.get("locked")]
                if locked:
                    summary.append(f"Locked axles {', '.join(locked)}")
        self.summary.setText(" • ".join(summary) if rows else "No wheels")


class RigAssetStructuredEditorWidget(QWidget):
    """Guided structured editing for canonical and specialist rig assets."""

    changed = Signal()
    correctiveTransferRequested = Signal()

    COLLECTIONS = {
        "tc.rig_definition": ("joints", "controls", "custom_attributes", "unsupported_nodes"),
        "tc.rig_mapping": ("roles", "unmapped_nodes"),
        "tc.rig_module": ("nodes", "inputs", "outputs"),
        "tc.control_shape_library": ("shapes",),
        "tc.constraint_graph": ("constraints", "connections"),
        "tc.deformer_graph": ("deformers", "connections"),
        "tc.corrective_shape_set": ("shapes", "drivers"),
        "tc.pose_library": ("poses",),
        "tc.rig_test_pose_set": ("tests",),
        "tc.rig_calibration_profile": ("measurements", "axis_conventions"),
        "tc.blend_shape_rig": ("channels",),
        "tc.pose_space_deformer": ("deformers",),
        "tc.muscle_rig": ("muscles", "tissue_layers"),
        "tc.facial_rig": ("controls", "poses", "correctives"),
        "tc.body_rig": ("controls", "modules", "spaces"),
        "tc.retarget_profile": ("chain_mapping",),
    }

    def __init__(self, type_id: str, parent=None) -> None:
        super().__init__(parent)
        self.type_id = str(type_id)
        self._values: dict[str, Any] = {}
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(6)
        purpose = QLabel(
            "Build animator-facing FACS controls and pose-driven correctives here. "
            "Controls preserve Action Unit identity across DCCs; correctives repair combined poses before Validate & Bake."
            if self.type_id == "tc.facial_rig" else
            "Select a row to edit its stable name and kind. Add, duplicate, or remove entries here; "
            "use the adjacent preview/graph pages to inspect relationships before Validate & Bake."
        )
        purpose.setWordWrap(True); purpose.setStyleSheet("color:#9fc6dd; padding:3px;")
        layout.addWidget(purpose)
        self.summary = QLabel("")
        self.summary.setStyleSheet("color:#79d7a5; font-weight:600;")
        layout.addWidget(self.summary)
        self.tree = QTreeWidget(self)
        self.tree.setHeaderLabels(["Name / Key", "Kind / Value", "Details"])
        self.tree.setAlternatingRowColors(True); self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.itemChanged.connect(self._item_changed)
        layout.addWidget(self.tree, 1)
        actions = QHBoxLayout()
        self.add_button = QPushButton("Add Entry")
        self.duplicate_button = QPushButton("Duplicate")
        self.remove_button = QPushButton("Remove")
        for button in (self.add_button, self.duplicate_button, self.remove_button): actions.addWidget(button)
        self.add_facs_button = QPushButton("Add Standard FACS Set")
        self.add_facs_button.setToolTip("Add bilateral FACS Action Units with ARKit-compatible output names.")
        self.add_facs_button.setVisible(self.type_id == "tc.facial_rig")
        self.add_corrective_button = QPushButton("Add Combination Corrective")
        self.add_corrective_button.setToolTip("Add a multi-control RBF corrective pose, similar to a facial pose driver.")
        self.add_corrective_button.setVisible(self.type_id == "tc.facial_rig")
        actions.addWidget(self.add_facs_button); actions.addWidget(self.add_corrective_button)
        self.transfer_button = QPushButton("Export Correctives…")
        self.transfer_button.setToolTip(
            "Build native mappings for Maya, Blender, Houdini, Unreal, Unity, USD, FBX, and glTF, with explicit bake fallbacks."
        )
        self.transfer_button.setVisible(self.type_id == "tc.blend_shape_rig")
        actions.addWidget(self.transfer_button)
        actions.addStretch(1); layout.addLayout(actions)
        self.add_button.clicked.connect(self._add)
        self.duplicate_button.clicked.connect(self._duplicate)
        self.remove_button.clicked.connect(self._remove)
        self.add_facs_button.clicked.connect(self._add_standard_facs)
        self.add_corrective_button.clicked.connect(self._add_combination_corrective)
        self.transfer_button.clicked.connect(self.correctiveTransferRequested)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._values = deepcopy(dict(values or {})); blocker = QSignalBlocker(self.tree); self.tree.clear()
        count = 0
        for key in self.COLLECTIONS.get(self.type_id, ()):
            section = QTreeWidgetItem([key.replace("_", " ").title(), "", ""])
            section.setData(0, Qt.UserRole, {"section": key})
            section.setFlags(section.flags() & ~Qt.ItemIsEditable)
            self.tree.addTopLevelItem(section)
            value = self._values.get(key)
            if isinstance(value, Mapping):
                rows = [{"name": str(name), "value": deepcopy(item)} for name, item in value.items()]
            elif isinstance(value, (list, tuple)):
                rows = [deepcopy(dict(item)) if isinstance(item, Mapping) else {"name": str(item)} for item in value]
            else:
                rows = []
            for row in rows:
                section.addChild(self._row_item(key, row)); count += 1
            section.setExpanded(True)
        del blocker
        self.tree.resizeColumnToContents(0); self.tree.resizeColumnToContents(1)
        self.summary.setText(f"{count} authored entries across {self.tree.topLevelItemCount()} structured sections")

    def settings(self) -> dict[str, Any]:
        values = deepcopy(self._values)
        for index in range(self.tree.topLevelItemCount()):
            section = self.tree.topLevelItem(index); meta = dict(section.data(0, Qt.UserRole) or {})
            key = str(meta.get("section") or ""); original = self._values.get(key)
            rows = []
            for child_index in range(section.childCount()):
                item = section.child(child_index); row = deepcopy(dict(item.data(0, Qt.UserRole) or {}))
                row["name"] = item.text(0).strip(); kind = item.text(1).strip()
                if "value" in row and len(row) <= 2:
                    row["value"] = self._parse_scalar(kind)
                elif kind:
                    row["type"] = kind
                rows.append(row)
            if isinstance(original, Mapping):
                values[key] = {str(row.pop("name")): row.pop("value", row) for row in rows if str(row.get("name") or "")}
            else:
                values[key] = rows
        return values

    def validation_issues(self) -> list[str]:
        from tech_connector.game_engine.assets.rig_asset_service import validate_rig_asset
        return [item.message for item in validate_rig_asset(self.type_id, self.settings()) if item.severity == "error"]

    def _row_item(self, section: str, row: dict[str, Any]) -> QTreeWidgetItem:
        name = str(row.get("name") or row.get("id") or "New Entry")
        kind = str(row.get("type") or row.get("module_type") or row.get("value") or "")
        details = ", ".join(sorted(key.replace("_", " ") for key in row if key not in {"name", "id", "type", "module_type", "value"})[:5])
        item = QTreeWidgetItem([name, kind, details]); item.setData(0, Qt.UserRole, deepcopy(row))
        item.setFlags(item.flags() | Qt.ItemIsEditable); item.setToolTip(2, "Fields preserved: " + (details or "name only"))
        return item

    def _selected_section(self) -> QTreeWidgetItem | None:
        item = self.tree.currentItem()
        if item is None:
            return self.tree.topLevelItem(0)
        return item if item.parent() is None else item.parent()

    def _add(self) -> None:
        section = self._selected_section()
        if section is None: return
        key = str(dict(section.data(0, Qt.UserRole) or {}).get("section") or "")
        item = self._row_item(key, {"name": f"New {key.replace('_', ' ').title()}"})
        section.addChild(item); section.setExpanded(True); self.tree.setCurrentItem(item); self.tree.editItem(item, 0)
        self._emit_changed()

    def _duplicate(self) -> None:
        item = self.tree.currentItem()
        if item is None or item.parent() is None: return
        row = deepcopy(dict(item.data(0, Qt.UserRole) or {})); row["name"] = f"{item.text(0)} Copy"
        copy_item = self._row_item(str(dict(item.parent().data(0, Qt.UserRole) or {}).get("section") or ""), row)
        item.parent().addChild(copy_item); self.tree.setCurrentItem(copy_item); self._emit_changed()

    def _section(self, name: str) -> QTreeWidgetItem | None:
        for index in range(self.tree.topLevelItemCount()):
            section = self.tree.topLevelItem(index)
            if str(dict(section.data(0, Qt.UserRole) or {}).get("section") or "") == name:
                return section
        return None

    def _add_standard_facs(self) -> None:
        section = self._section("controls")
        if section is None:
            return
        from tech_connector.game_engine.authoring.facs_facial_rig_service import default_facs_controls

        existing = {
            str(dict(section.child(index).data(0, Qt.UserRole) or {}).get("control_id") or section.child(index).text(0))
            for index in range(section.childCount())
        }
        for control in default_facs_controls():
            if control.control_id in existing:
                continue
            row = asdict(control); row["name"] = control.control_id
            row["type"] = control.action_unit
            section.addChild(self._row_item("controls", row))
        section.setExpanded(True); self._emit_changed()

    def _add_combination_corrective(self) -> None:
        section = self._section("correctives")
        if section is None:
            return
        index = section.childCount() + 1
        row = {
            "name": f"Combination Corrective {index}", "corrective_id": f"face_corrective_{index}",
            "target_id": f"corr_face_{index}", "center": {"smile_L": 1.0, "blink_L": 1.0},
            "radius": 0.35, "gain": 1.0, "kernel": "gaussian", "enabled": True,
        }
        item = self._row_item("correctives", row); section.addChild(item); section.setExpanded(True)
        self.tree.setCurrentItem(item); self._emit_changed()

    def _remove(self) -> None:
        item = self.tree.currentItem()
        if item is None or item.parent() is None: return
        item.parent().takeChild(item.parent().indexOfChild(item)); self._emit_changed()

    def _item_changed(self, item: QTreeWidgetItem, _column: int) -> None:
        if item.parent() is not None: self._emit_changed()

    def _emit_changed(self) -> None:
        count = sum(self.tree.topLevelItem(i).childCount() for i in range(self.tree.topLevelItemCount()))
        self.summary.setText(f"{count} authored entries • unsaved changes")
        self.changed.emit()

    @staticmethod
    def _parse_scalar(value: str) -> Any:
        try: return json.loads(value)
        except (TypeError, json.JSONDecodeError): return value


class RigAssetRelationshipViewportWidget(QWidget):
    """Rig-aware relationship viewport shared by every canonical rig asset editor."""

    MAX_NODES = 180
    CATEGORY_COLORS = {
        "joints": "#2674a8", "controls": "#c69b27", "constraints": "#965bc4",
        "deformers": "#c15f61", "modules": "#3b9b78", "mapping": "#4e88cb",
        "poses": "#a76591", "specialist": "#d0783c", "source": "#687784",
    }

    def __init__(self, type_id: str, parent=None) -> None:
        super().__init__(parent)
        self.type_id = str(type_id)
        self._values: dict[str, Any] = {}
        self._node_count = 0
        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(6)
        toolbar = QHBoxLayout()
        self.view_mode = QComboBox(self)
        self.view_mode.addItems(["Authored Relationships", "Evaluation Order", "Source Compatibility"])
        frame = QPushButton("Frame All", self)
        self.labels = QCheckBox("Labels", self); self.labels.setChecked(True)
        self.summary = QLabel("", self); self.summary.setStyleSheet("color:#8fd8ff; font-weight:600;")
        toolbar.addWidget(QLabel("Rig View")); toolbar.addWidget(self.view_mode); toolbar.addWidget(frame)
        toolbar.addWidget(self.labels); toolbar.addStretch(1); toolbar.addWidget(self.summary)
        root.addLayout(toolbar)
        self.scene = QGraphicsScene(self)
        self.view = GraphView(self.scene, self)
        self.view.setDragMode(QGraphicsView.ScrollHandDrag)
        self.view.setRenderHint(QPainter.Antialiasing, True)
        self.view.setStyleSheet("background:#071018; border:1px solid #1b3040;")
        root.addWidget(self.view, 1)
        self.selection = QLabel("Select a node to inspect its authored role and relationship count.", self)
        self.selection.setStyleSheet("color:#9fc6dd; padding:3px;"); root.addWidget(self.selection)
        frame.clicked.connect(self.frame_all)
        self.view_mode.currentTextChanged.connect(lambda _value: self._rebuild())
        self.labels.toggled.connect(lambda _value: self._rebuild())
        self.scene.selectionChanged.connect(self._selection_changed)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._values = deepcopy(dict(values or {})); self._rebuild()

    @property
    def node_count(self) -> int:
        return int(self._node_count)

    def frame_all(self) -> None:
        bounds = self.scene.itemsBoundingRect()
        if not bounds.isEmpty():
            self.view.fitInView(bounds.adjusted(-30, -30, 30, 30), Qt.KeepAspectRatio)

    def _relationship_data(self) -> tuple[list[dict[str, str]], list[tuple[str, str, str]]]:
        nodes: dict[str, dict[str, str]] = {}
        edges: list[tuple[str, str, str]] = []

        def add_node(name: Any, category: str, detail: str = "") -> str:
            identity = str(name or "").strip()
            if identity and identity not in nodes and len(nodes) < self.MAX_NODES:
                nodes[identity] = {"name": identity, "category": category, "detail": detail}
            return identity

        def add_edge(source: Any, target: Any, label: str) -> None:
            left = add_node(source, "source"); right = add_node(target, "source")
            if left and right and left != right and len(edges) < self.MAX_NODES * 3:
                edges.append((left, right, label))

        category_by_key = {
            "joints": "joints", "controls": "controls", "constraints": "constraints",
            "connections": "source", "deformers": "deformers", "modules": "modules",
            "roles": "mapping", "chain_mapping": "mapping", "poses": "poses", "tests": "poses",
            "measurements": "mapping", "axis_conventions": "mapping",
            "shapes": "controls", "drivers": "constraints", "channels": "specialist",
            "muscles": "specialist", "tissue_layers": "specialist", "spaces": "specialist",
            "correctives": "specialist", "unmapped_nodes": "source", "unsupported_nodes": "source",
        }
        for key, category in category_by_key.items():
            value = self._values.get(key)
            if isinstance(value, Mapping):
                rows = [{"name": name, "value": item} for name, item in value.items()]
            elif isinstance(value, (list, tuple)):
                rows = list(value)
            else:
                rows = []
            for index, raw in enumerate(rows):
                row = dict(raw) if isinstance(raw, Mapping) else {"name": str(raw)}
                name = row.get("name") or row.get("id") or row.get("role") or f"{key} {index + 1}"
                name = add_node(name, category, key)
                parent = row.get("parent") or row.get("parent_name")
                if parent: add_edge(parent, name, "parent")
                driver = row.get("driver") or row.get("source") or row.get("source_node")
                driven = row.get("driven") or row.get("target") or row.get("target_node")
                if driver and driven: add_edge(driver, driven, str(row.get("type") or key))
                elif driver and name: add_edge(driver, name, "drives")
                elif driven and name: add_edge(name, driven, "targets")
                children = row.get("nodes") or row.get("controls") or row.get("attachments") or ()
                if isinstance(children, (list, tuple)):
                    for child in children:
                        child_name = child.get("name") if isinstance(child, Mapping) else child
                        add_edge(name, child_name, "contains")
                if key in {"roles", "chain_mapping"}:
                    mapped = row.get("value") or row.get("node") or row.get("target")
                    if mapped and not isinstance(mapped, (dict, list, tuple)): add_edge(name, mapped, "maps")
        order = self._values.get("evaluation_order") or self._values.get("deformer_evaluation_order") or ()
        if self.view_mode.currentIndex() == 1 and isinstance(order, (list, tuple)):
            for left, right in zip(order, order[1:]): add_edge(left, right, "evaluates before")
        return list(nodes.values()), edges

    def _rebuild(self) -> None:
        self.scene.clear(); nodes, edges = self._relationship_data(); self._node_count = len(nodes)
        columns: dict[str, int] = {}; positions: dict[str, QPointF] = {}
        ordered_categories = list(self.CATEGORY_COLORS)
        for node in nodes:
            category = node["category"] if node["category"] in self.CATEGORY_COLORS else "source"
            column = ordered_categories.index(category); row = columns.get(category, 0); columns[category] = row + 1
            positions[node["name"]] = QPointF(column * 190.0, row * 76.0)
        edge_pen = QPen(QColor("#476579"), 1.5)
        for source, target, _label in edges:
            if source not in positions or target not in positions: continue
            start = positions[source] + QPointF(150.0, 25.0); end = positions[target] + QPointF(0.0, 25.0)
            path = QPainterPath(start); midpoint = (start.x() + end.x()) / 2.0
            path.cubicTo(midpoint, start.y(), midpoint, end.y(), end.x(), end.y())
            self.scene.addPath(path, edge_pen)
        for node in nodes:
            point = positions[node["name"]]; category = node["category"] if node["category"] in self.CATEGORY_COLORS else "source"
            item = self.scene.addRect(QRectF(point.x(), point.y(), 150.0, 50.0), QPen(QColor("#8fd8ff"), 1.0), QBrush(QColor(self.CATEGORY_COLORS[category])))
            item.setFlag(QGraphicsItem.ItemIsSelectable, True); item.setData(0, deepcopy(node))
            if self.labels.isChecked():
                label = self.scene.addSimpleText(node["name"][:24]); label.setBrush(QBrush(QColor("#f2f7fa")))
                label.setPos(point + QPointF(8.0, 7.0)); label.setAcceptedMouseButtons(Qt.NoButton)
                kind = self.scene.addSimpleText(category.replace("_", " ").title()); kind.setBrush(QBrush(QColor("#c4d5df")))
                kind.setPos(point + QPointF(8.0, 27.0)); kind.setAcceptedMouseButtons(Qt.NoButton)
        suffix = "" if len(nodes) < self.MAX_NODES else f" • preview capped at {self.MAX_NODES}"
        self.summary.setText(f"{len(nodes)} nodes • {len(edges)} relationships{suffix}")
        QTimer.singleShot(0, self.frame_all)

    def _selection_changed(self) -> None:
        selected = [item for item in self.scene.selectedItems() if isinstance(item.data(0), Mapping)]
        if not selected: return
        node = dict(selected[0].data(0) or {})
        name = str(node.get("name") or "Node")
        connections = sum(1 for source, target, _label in self._relationship_data()[1] if name in {source, target})
        self.selection.setText(f"{name} • {str(node.get('category') or 'source').replace('_', ' ').title()} • {connections} relationship(s)")
