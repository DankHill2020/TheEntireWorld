"""Edit input actions, bindings and contexts and preview live input."""

from __future__ import annotations
from copy import deepcopy
from typing import Any
from tech_connector.game_engine.assets import audit_input_map
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .table_values import (
    _table_float,
    _table_text,
    _cell_is_checked,
    _is_int,
    _safe_int,
    _is_float,
    _safe_float,
)


class InputMapEditorWidget(QWidget):
    changed = Signal()

    HEADERS = ("Context", "Priority", "Action", "Value Type", "Device", "Key", "Modifiers", "Scale", "Consume")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        controls = QHBoxLayout()
        preset = QPushButton("Create Gameplay Defaults")
        add = QPushButton("+ Binding")
        remove = QPushButton("Delete Binding")
        controls.addWidget(preset)
        controls.addWidget(add)
        controls.addWidget(remove)
        controls.addStretch(1)
        root.addLayout(controls)
        self.table = QTableWidget(0, len(self.HEADERS), self)
        self.table.setHorizontalHeaderLabels(list(self.HEADERS))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.table, 1)
        self.audit_label = QLabel("No bindings")
        self.audit_label.setWordWrap(True)
        self.audit_label.setStyleSheet("background:#0a121a; color:#9fb7c8; border:1px solid #1b3040; padding:6px;")
        root.addWidget(self.audit_label)
        preset.clicked.connect(self.create_gameplay_defaults)
        add.clicked.connect(self.add_binding)
        remove.clicked.connect(self.delete_selected)
        self.table.itemChanged.connect(self._changed)

    def load_settings(self, values: dict[str, Any]) -> None:
        contexts = {}
        for context in values.get("contexts") or ():
            if isinstance(context, str):
                contexts[context] = 0
            elif isinstance(context, dict):
                contexts[str(context.get("id") or context.get("name") or "Gameplay")] = int(context.get("priority", 0))
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for action_name, raw in dict(values.get("actions") or {}).items():
            action = dict(raw) if isinstance(raw, dict) else {}
            for binding in action.get("bindings") or ():
                binding = dict(binding) if isinstance(binding, dict) else {}
                context = str(binding.get("context") or "Gameplay")
                self._append_binding({
                    "context": context, "priority": contexts.get(context, 0), "action": action_name,
                    "value_type": action.get("value_type", "button"), "device": binding.get("device", "keyboard_mouse"),
                    "key": binding.get("key", ""), "modifiers": binding.get("modifiers", []),
                    "scale": binding.get("scale", 1.0), "consume": binding.get("consume", True),
                })
        self.table.blockSignals(False)
        self._refresh_audit()

    def settings(self) -> dict[str, Any]:
        contexts: dict[str, dict[str, Any]] = {}
        actions: dict[str, dict[str, Any]] = {}
        for row in range(self.table.rowCount()):
            context = _table_text(self.table, row, 0) or "Gameplay"
            contexts[context] = {"id": context, "priority": int(_table_float(self.table, row, 1)), "enabled": True}
            action_name = _table_text(self.table, row, 2) or "Action"
            action = actions.setdefault(action_name, {"value_type": _table_text(self.table, row, 3) or "button", "bindings": []})
            action["bindings"].append({
                "context": context, "device": _table_text(self.table, row, 4) or "keyboard_mouse",
                "key": _table_text(self.table, row, 5),
                "modifiers": [item.strip() for item in _table_text(self.table, row, 6).split("+") if item.strip()],
                "scale": _table_float(self.table, row, 7), "consume": _cell_is_checked(self.table, row, 8),
            })
        return {"contexts": list(contexts.values()), "actions": actions}

    def create_gameplay_defaults(self) -> None:
        defaults = (
            ("Gameplay", 0, "MoveForward", "axis1d", "keyboard_mouse", "W", "", 1, True),
            ("Gameplay", 0, "MoveForward", "axis1d", "keyboard_mouse", "S", "", -1, True),
            ("Gameplay", 0, "MoveRight", "axis1d", "keyboard_mouse", "D", "", 1, True),
            ("Gameplay", 0, "MoveRight", "axis1d", "keyboard_mouse", "A", "", -1, True),
            ("Gameplay", 0, "Jump", "button", "keyboard_mouse", "Space", "", 1, True),
            ("Gameplay", 0, "LookX", "axis1d", "mouse", "MouseX", "", 1, False),
            ("Gameplay", 0, "LookY", "axis1d", "mouse", "MouseY", "", -1, False),
        )
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for values in defaults:
            self._append_binding(dict(zip(("context", "priority", "action", "value_type", "device", "key", "modifiers", "scale", "consume"), values)))
        self.table.blockSignals(False)
        self._changed()

    def add_binding(self) -> None:
        self.table.blockSignals(True)
        self._append_binding({"context": "Gameplay", "priority": 0, "action": "Action", "value_type": "button", "device": "keyboard_mouse", "key": "", "scale": 1, "consume": True})
        self.table.blockSignals(False)
        self._changed()

    def delete_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        if rows:
            self._changed()

    def validation_issues(self) -> list[str]:
        report = audit_input_map(self.settings())
        return [item.message for item in report.diagnostics if item.severity == "error"]

    def _append_binding(self, binding: dict[str, Any]) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        modifiers = binding.get("modifiers", "")
        if isinstance(modifiers, (list, tuple)):
            modifiers = "+".join(str(item) for item in modifiers)
        values = (
            binding.get("context", "Gameplay"), binding.get("priority", 0), binding.get("action", "Action"),
            binding.get("value_type", "button"), binding.get("device", "keyboard_mouse"), binding.get("key", ""),
            modifiers, binding.get("scale", 1), str(bool(binding.get("consume", True))).lower(),
        )
        for column, value in enumerate(values):
            self.table.setItem(row, column, QTableWidgetItem(str(value)))

    def _changed(self, *_args) -> None:
        self._refresh_audit()
        self.changed.emit()

    def _refresh_audit(self) -> None:
        report = audit_input_map(self.settings())
        errors = sum(item.severity == "error" for item in report.diagnostics)
        warnings = sum(item.severity == "warning" for item in report.diagnostics)
        details = "\n".join(f"[{item.severity.upper()}] {item.message}" for item in report.diagnostics[:5])
        self.audit_label.setText(f"{'READY' if report.valid else 'CONFLICTS'} • {errors} errors • {warnings} warnings" + (f"\n{details}" if details else ""))


class InputActionsEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); self._loading = False; self._actions: dict[str, dict[str, Any]] = {}
        self.table = QTableWidget(0, 6, self); self.table.setHorizontalHeaderLabels(["Action", "Value Type", "Trigger", "Threshold", "Dead Zone", "Sensitivity"]); self.table.setSelectionBehavior(QAbstractItemView.SelectRows); root.addWidget(self.table, 1)
        controls = QHBoxLayout(); add = QPushButton("+ Action"); remove = QPushButton("Delete"); controls.addWidget(add); controls.addWidget(remove); controls.addStretch(1); root.addLayout(controls)
        add.clicked.connect(self._add); remove.clicked.connect(self._remove); self.table.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._actions = deepcopy(dict(values.get("actions") or {})); self._loading = True; self.table.setRowCount(0)
        for name, raw in self._actions.items():
            data = dict(raw) if isinstance(raw, dict) else {}; self._append(str(name), str(data.get("value_type") or "button"), str(data.get("trigger") or "pressed"), float(data.get("threshold", 0.5)), float(data.get("dead_zone", 0.1)), float(data.get("sensitivity", 1.0)))
        self._loading = False

    def settings(self) -> dict[str, Any]:
        result = {}
        for row in range(self.table.rowCount()):
            name = _table_text(self.table, row, 0)
            name_item = self.table.item(row, 0)
            original_name = str(name_item.data(Qt.UserRole) or name) if name_item else name
            original = deepcopy(self._actions.get(original_name, {}))
            original.update({"value_type": _table_text(self.table, row, 1) or "button", "trigger": _table_text(self.table, row, 2) or "pressed", "threshold": _safe_float(_table_text(self.table, row, 3), 0.5), "dead_zone": _safe_float(_table_text(self.table, row, 4), 0.1), "sensitivity": _safe_float(_table_text(self.table, row, 5), 1.0)}); result[name] = original
        return {"actions": result}

    def validation_issues(self) -> list[str]:
        names = [_table_text(self.table, row, 0).strip() for row in range(self.table.rowCount())]
        issues = []
        if any(not name for name in names): issues.append("Every input action needs a name.")
        if len({name.casefold() for name in names}) != len(names): issues.append("Input action names must be unique.")
        for row in range(self.table.rowCount()):
            if not all(_is_float(_table_text(self.table, row, column)) for column in (3, 4, 5)): issues.append(f"Input action row {row + 1} has an invalid numeric setting.")
        return issues

    def _append(self, name: str, kind: str, trigger: str, threshold: float, dead_zone: float, sensitivity: float) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((name, kind, trigger, threshold, dead_zone, sensitivity)): self.table.setItem(row, column, QTableWidgetItem(str(value)))
        self.table.item(row, 0).setData(Qt.UserRole, name)
    def _add(self) -> None: self._append(f"Action{self.table.rowCount() + 1}", "button", "pressed", 0.5, 0.1, 1.0); self.changed.emit()
    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self.changed.emit()
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class InputContextsEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); self._loading = False
        self.table = QTableWidget(0, 4, self); self.table.setHorizontalHeaderLabels(["Context", "Priority", "Enabled", "Exclusive"]); self.table.setSelectionBehavior(QAbstractItemView.SelectRows); root.addWidget(self.table, 1)
        controls = QHBoxLayout(); add = QPushButton("+ Context"); remove = QPushButton("Delete"); controls.addWidget(add); controls.addWidget(remove); controls.addStretch(1); root.addLayout(controls)
        add.clicked.connect(self._add); remove.clicked.connect(self._remove); self.table.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self.table.setRowCount(0)
        for raw in values.get("contexts") or []:
            data = {"id": raw, "priority": 0} if isinstance(raw, str) else dict(raw); self._append(str(data.get("id") or data.get("name") or "Gameplay"), int(data.get("priority", 0)), bool(data.get("enabled", True)), bool(data.get("exclusive", False)))
        self._loading = False

    def settings(self) -> dict[str, Any]:
        return {"contexts": [{"id": _table_text(self.table, row, 0), "priority": _safe_int(_table_text(self.table, row, 1)), "enabled": _cell_is_checked(self.table, row, 2), "exclusive": _cell_is_checked(self.table, row, 3)} for row in range(self.table.rowCount()) if _table_text(self.table, row, 0)]}

    def validation_issues(self) -> list[str]:
        names = [_table_text(self.table, row, 0).strip() for row in range(self.table.rowCount())]
        issues = ["Input context names must be unique."] if len({name.casefold() for name in names}) != len(names) else []
        issues.extend(f"Input context row {row + 1} needs a whole-number priority." for row in range(self.table.rowCount()) if not _is_int(_table_text(self.table, row, 1)))
        return issues

    def _append(self, name: str, priority: int, enabled: bool, exclusive: bool) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((name, priority, "Yes" if enabled else "No", "Yes" if exclusive else "No")): self.table.setItem(row, column, QTableWidgetItem(str(value)))
    def _add(self) -> None: self._append(f"Context{self.table.rowCount() + 1}", self.table.rowCount(), True, False); self.changed.emit()
    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self.changed.emit()
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class InputLiveDebugWidget(QWidget):
    """Local action-value probe; it intentionally does not mutate the Input Map."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); form = QFormLayout()
        self.action = QComboBox(self); self.device = QComboBox(self); self.device.addItems(["keyboard_mouse", "gamepad", "touch"])
        self.value = QSlider(Qt.Horizontal, self); self.value.setRange(-1000, 1000)
        form.addRow("Action", self.action); form.addRow("Device", self.device); form.addRow("Simulated Value", self.value); root.addLayout(form)
        self.readout = QLabel("Select an action to inspect its normalized value and trigger state."); self.readout.setWordWrap(True); root.addWidget(self.readout); root.addStretch(1)
        self.action.currentTextChanged.connect(self._refresh); self.device.currentTextChanged.connect(self._refresh); self.value.valueChanged.connect(self._refresh)

    def load_settings(self, values: dict[str, Any]) -> None:
        current = self.action.currentText(); self.action.clear(); self.action.addItems(sorted(str(name) for name in dict(values.get("actions") or {}))); self.action.setCurrentText(current); self._refresh()

    def _refresh(self, *_args) -> None:
        value = self.value.value() / 1000.0; state = "Triggered" if abs(value) >= 0.5 else ("Actuated" if abs(value) > 0.1 else "Idle")
        self.readout.setText(f"{self.action.currentText() or 'No Action'} • {self.device.currentText()} • value {value:+.3f} • {state}\nThis probe mirrors runtime normalization without changing the authored binding.")
