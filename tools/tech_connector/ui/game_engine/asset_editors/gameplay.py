"""Edit data fields, components and gameplay classes and inspect runtime behavior."""

from __future__ import annotations
from copy import deepcopy
import json
from pathlib import Path
from typing import Any
from tech_connector.game_engine.assets import (
    AssetDatabase,
    COMPONENT_TYPES,
    FIELD_TYPES,
    GAMEPLAY_CLASS_KINDS,
    REPLICATION_MODES,
    GameplayClassService,
)
from tech_connector.game_engine.runtime.graph_debugger_service import default_graph_debug_session_manager
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .table_values import (
    _render_json,
    _parse_cell_value,
    _table_text,
)


class DataSchemaEditorWidget(QWidget):
    """Spreadsheet-like schema editor for stable typed gameplay fields."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); self._loading = False; self._values: dict[str, Any] = {}
        root = QVBoxLayout(self)
        title = QLabel("Typed Fields"); title.setStyleSheet("font-size:16px; font-weight:600;"); root.addWidget(title)
        help_text = QLabel("Define stable field names, runtime types, defaults, constraints, and descriptions. Existing names should be migrated instead of silently renamed.")
        help_text.setWordWrap(True); root.addWidget(help_text)
        self.table = QTableWidget(0, 7, self)
        self.table.setHorizontalHeaderLabels(("Name", "Type", "Required", "Default (JSON)", "Minimum", "Maximum", "Description"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows); self.table.setAlternatingRowColors(True); root.addWidget(self.table, 1)
        actions = QHBoxLayout(); add = QPushButton("Add Field"); remove = QPushButton("Remove Selected")
        actions.addWidget(add); actions.addWidget(remove); actions.addStretch(1); root.addLayout(actions)
        add.clicked.connect(self._add_field); remove.clicked.connect(self._remove); self.table.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        import json
        self._loading = True; self._values = deepcopy(values); fields = [dict(row) for row in values.get("fields") or []]
        self.table.setRowCount(len(fields))
        for row, field in enumerate(fields):
            default = json.dumps(field.get("default"), separators=(",", ":")) if "default" in field else ""
            entries = (str(field.get("name") or ""), str(field.get("type") or "string"), "yes" if field.get("required") else "no", default, str(field.get("minimum", "")), str(field.get("maximum", "")), str(field.get("description") or ""))
            for column, value in enumerate(entries): self.table.setItem(row, column, QTableWidgetItem(value))
        self._loading = False

    def settings(self) -> dict[str, Any]:
        import json
        fields = []
        for row in range(self.table.rowCount()):
            item = {"name": self._text(row, 0), "type": self._text(row, 1) or "string", "required": self._text(row, 2).casefold() in {"yes", "true", "1", "on"}, "description": self._text(row, 6)}
            raw_default = self._text(row, 3)
            if raw_default:
                try: item["default"] = json.loads(raw_default)
                except json.JSONDecodeError: item["default"] = raw_default
            for key, column in (("minimum", 4), ("maximum", 5)):
                raw = self._text(row, column)
                if raw:
                    try: item[key] = float(raw)
                    except ValueError: item[key] = raw
            fields.append(item)
        return {**self._values, "fields": fields}

    def validation_issues(self) -> list[str]:
        import re
        fields = self.settings()["fields"]; names = [row["name"] for row in fields]; issues = []
        if len(names) != len(set(names)): issues.append("Field names must be unique.")
        if any(not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name) for name in names): issues.append("Field names must be stable identifiers.")
        unknown = sorted({row["type"] for row in fields} - set(FIELD_TYPES))
        if unknown: issues.append("Unsupported field types: " + ", ".join(unknown))
        return issues

    def _text(self, row: int, column: int) -> str:
        item = self.table.item(row, column); return item.text().strip() if item else ""

    def _add_field(self) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((f"field_{row + 1}", "string", "no", '""', "", "", "")): self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.selectRow(row); self.changed.emit()

    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedIndexes()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self.changed.emit()

    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class ComponentArchetypeEditorWidget(QWidget):
    """Hierarchy-oriented component composition editor with JSON property payloads."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); self._loading = False; self._values: dict[str, Any] = {}
        root = QVBoxLayout(self)
        title = QLabel("Component Hierarchy"); title.setStyleSheet("font-size:16px; font-weight:600;"); root.addWidget(title)
        hint = QLabel("Compose reusable gameplay objects from familiar engine components. Parent IDs form the scene hierarchy; properties remain typed JSON for Python and interchange parity.")
        hint.setWordWrap(True); root.addWidget(hint)
        self.table = QTableWidget(0, 6, self); self.table.setHorizontalHeaderLabels(("Name", "Type", "Stable ID", "Parent ID", "Enabled", "Properties (JSON)"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows); self.table.setAlternatingRowColors(True); root.addWidget(self.table, 1)
        actions = QHBoxLayout(); self.type = QComboBox(self); self.type.addItems(sorted(COMPONENT_TYPES)); add = QPushButton("Add Component"); remove = QPushButton("Remove Selected")
        actions.addWidget(self.type); actions.addWidget(add); actions.addWidget(remove); actions.addStretch(1); root.addLayout(actions)
        add.clicked.connect(self._add); remove.clicked.connect(self._remove); self.table.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        import json
        self._loading = True; self._values = deepcopy(values); components = [dict(row) for row in values.get("components") or []]
        self.table.setRowCount(len(components))
        for row, component in enumerate(components):
            entries = (str(component.get("name") or component.get("id") or "Component"), str(component.get("type") or "gameplay"), str(component.get("id") or ""), str(component.get("parent_id") or ""), "yes" if component.get("enabled", True) else "no", json.dumps(component.get("properties") or {}, separators=(",", ":")))
            for column, value in enumerate(entries): self.table.setItem(row, column, QTableWidgetItem(value))
        self._loading = False

    def settings(self) -> dict[str, Any]:
        import json
        components = []
        for row in range(self.table.rowCount()):
            try: properties = dict(json.loads(self._text(row, 5) or "{}"))
            except (json.JSONDecodeError, TypeError, ValueError): properties = {}
            components.append({"name": self._text(row, 0), "type": self._text(row, 1), "id": self._text(row, 2), "parent_id": self._text(row, 3), "enabled": self._text(row, 4).casefold() in {"yes", "true", "1", "on"}, "properties": properties})
        return {**self._values, "components": components}

    def validation_issues(self) -> list[str]:
        components = self.settings()["components"]; ids = [row["id"] for row in components]; known = set(ids); issues = []
        if any(not value for value in ids) or len(ids) != len(known): issues.append("Components require unique stable IDs.")
        missing = [row["parent_id"] for row in components if row["parent_id"] and row["parent_id"] not in known]
        if missing: issues.append("Missing component parents: " + ", ".join(sorted(set(missing))))
        return issues

    def _text(self, row: int, column: int) -> str:
        item = self.table.item(row, column); return item.text().strip() if item else ""

    def _add(self) -> None:
        row = self.table.rowCount(); kind = self.type.currentText(); component_id = f"{kind}_{row + 1}"
        self.table.insertRow(row)
        for column, value in enumerate((kind.replace("_", " ").title(), kind, component_id, "root" if row else "", "yes", "{}")): self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.selectRow(row); self.changed.emit()

    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedIndexes()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self.changed.emit()

    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class GameplayClassDefinitionEditorWidget(QWidget):
    """Class, variable, function, event, and replication authoring in one deliberate surface."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); self._loading = False; self._values: dict[str, Any] = {}
        root = QVBoxLayout(self)
        title = QLabel("Gameplay Class Definition"); title.setStyleSheet("font-size:16px; font-weight:600;"); root.addWidget(title)
        hint = QLabel("Define familiar Actor/Pawn-style classes with inheritance, interfaces, typed variables, callable functions, events, defaults, and network policy. Stable names preserve instances and hot reload.")
        hint.setWordWrap(True); root.addWidget(hint)
        form = QFormLayout(); self.kind = QComboBox(self); self.kind.addItems(sorted(GAMEPLAY_CLASS_KINDS)); self.parent_class = QLineEdit(self); self.abstract = QCheckBox("Cannot be spawned directly", self); self.interfaces = QLineEdit(self); self.interfaces.setPlaceholderText("Damageable, Interactable")
        self.replication = QComboBox(self); self.replication.addItems(sorted(REPLICATION_MODES)); self.replicate_movement = QCheckBox("Replicate movement", self); self.network_frequency = QDoubleSpinBox(self); self.network_frequency.setRange(0.1, 240.0); self.network_frequency.setSuffix(" Hz")
        for label, control in (("Class Kind", self.kind), ("Parent Class Asset ID", self.parent_class), ("Abstract", self.abstract), ("Interfaces", self.interfaces), ("Replication", self.replication), ("Movement", self.replicate_movement), ("Network Frequency", self.network_frequency)): form.addRow(label, control)
        root.addLayout(form)
        root.addWidget(QLabel("Variables")); self.variables = QTableWidget(0, 7, self); self.variables.setHorizontalHeaderLabels(("Name", "Type", "Default", "Instance Editable", "Expose on Spawn", "Save Game", "Replication")); self.variables.setSelectionBehavior(QAbstractItemView.SelectRows); root.addWidget(self.variables, 1)
        variable_actions = QHBoxLayout(); add_variable = QPushButton("Add Variable"); remove_variable = QPushButton("Remove Variable"); variable_actions.addWidget(add_variable); variable_actions.addWidget(remove_variable); variable_actions.addStretch(1); root.addLayout(variable_actions)
        root.addWidget(QLabel("Functions")); self.functions = QTableWidget(0, 5, self); self.functions.setHorizontalHeaderLabels(("Name", "Pure", "Authority", "Inputs (JSON)", "Outputs (JSON)")); self.functions.setSelectionBehavior(QAbstractItemView.SelectRows); root.addWidget(self.functions, 1)
        function_actions = QHBoxLayout(); add_function = QPushButton("Add Function"); remove_function = QPushButton("Remove Function"); function_actions.addWidget(add_function); function_actions.addWidget(remove_function); function_actions.addStretch(1); root.addLayout(function_actions)
        self.events = QPlainTextEdit(self); self.events.setPlaceholderText("On Begin Play\nOn Interact"); self.events.setMaximumHeight(80); root.addWidget(QLabel("Events (one per line)")); root.addWidget(self.events)
        for control in (self.kind, self.replication): control.currentTextChanged.connect(self._edited)
        for control in (self.parent_class, self.interfaces): control.textChanged.connect(self._edited)
        for control in (self.abstract, self.replicate_movement): control.toggled.connect(self._edited)
        self.network_frequency.valueChanged.connect(self._edited); self.variables.itemChanged.connect(self._edited); self.functions.itemChanged.connect(self._edited); self.events.textChanged.connect(self._edited)
        add_variable.clicked.connect(self._add_variable); remove_variable.clicked.connect(lambda: self._remove_rows(self.variables)); add_function.clicked.connect(self._add_function); remove_function.clicked.connect(lambda: self._remove_rows(self.functions))

    def load_settings(self, values: dict[str, Any]) -> None:
        import json
        self._loading = True; self._values = deepcopy(values); self.kind.setCurrentText(str(values.get("class_kind") or "actor")); self.parent_class.setText(str(values.get("parent_class_id") or "")); self.abstract.setChecked(bool(values.get("abstract"))); self.interfaces.setText(", ".join(str(row) for row in values.get("interfaces") or ()))
        replication = dict(values.get("replication") or {}); self.replication.setCurrentText(str(replication.get("mode") or "local")); self.replicate_movement.setChecked(bool(replication.get("replicate_movement"))); self.network_frequency.setValue(float(replication.get("network_frequency", 30.0)))
        variable_rows = [dict(row) for row in values.get("variables") or ()]; self.variables.setRowCount(len(variable_rows))
        for row, variable in enumerate(variable_rows):
            entries = (variable.get("name", ""), variable.get("type", "string"), json.dumps(variable.get("default"), separators=(",", ":")), "yes" if variable.get("instance_editable", True) else "no", "yes" if variable.get("expose_on_spawn", False) else "no", "yes" if variable.get("save_game", False) else "no", variable.get("replication", "local"))
            for column, value in enumerate(entries): self.variables.setItem(row, column, QTableWidgetItem(str(value)))
        function_rows = [dict(row) for row in values.get("functions") or ()]; self.functions.setRowCount(len(function_rows))
        for row, function in enumerate(function_rows):
            entries = (function.get("name", ""), "yes" if function.get("pure", False) else "no", function.get("authority", "any"), json.dumps(function.get("inputs") or [], separators=(",", ":")), json.dumps(function.get("outputs") or [], separators=(",", ":")))
            for column, value in enumerate(entries): self.functions.setItem(row, column, QTableWidgetItem(str(value)))
        self.events.setPlainText("\n".join(str(row) for row in values.get("events") or ())); self._loading = False

    def settings(self) -> dict[str, Any]:
        variables = []
        for row in range(self.variables.rowCount()):
            variables.append({"name": self._text(self.variables, row, 0), "type": self._text(self.variables, row, 1), "default": _parse_cell_value(self._text(self.variables, row, 2)), "instance_editable": self._yes(self.variables, row, 3), "expose_on_spawn": self._yes(self.variables, row, 4), "save_game": self._yes(self.variables, row, 5), "replication": self._text(self.variables, row, 6) or "local"})
        functions = []
        for row in range(self.functions.rowCount()):
            inputs = _parse_cell_value(self._text(self.functions, row, 3)); outputs = _parse_cell_value(self._text(self.functions, row, 4))
            functions.append({"name": self._text(self.functions, row, 0), "pure": self._yes(self.functions, row, 1), "authority": self._text(self.functions, row, 2) or "any", "inputs": inputs if isinstance(inputs, list) else [], "outputs": outputs if isinstance(outputs, list) else []})
        values = deepcopy(self._values); replication = dict(values.get("replication") or {}); replication.update({"mode": self.replication.currentText(), "replicate_movement": self.replicate_movement.isChecked(), "network_frequency": self.network_frequency.value()})
        values.update({"class_kind": self.kind.currentText(), "parent_class_id": self.parent_class.text().strip(), "abstract": self.abstract.isChecked(), "interfaces": [row.strip() for row in self.interfaces.text().split(",") if row.strip()], "variables": variables, "functions": functions, "events": [row.strip() for row in self.events.toPlainText().splitlines() if row.strip()], "replication": replication}); return values

    def _add_variable(self) -> None:
        row = self.variables.rowCount(); self.variables.insertRow(row)
        for column, value in enumerate((f"Variable{row + 1}", "float", "0.0", "yes", "no", "no", "local")): self.variables.setItem(row, column, QTableWidgetItem(value))
        self.variables.selectRow(row); self.changed.emit()

    def _add_function(self) -> None:
        row = self.functions.rowCount(); self.functions.insertRow(row)
        for column, value in enumerate((f"Function{row + 1}", "no", "any", "[]", "[]")): self.functions.setItem(row, column, QTableWidgetItem(value))
        self.functions.selectRow(row); self.changed.emit()

    def _remove_rows(self, table: QTableWidget) -> None:
        rows = sorted({item.row() for item in table.selectedIndexes()}, reverse=True)
        for row in rows: table.removeRow(row)
        if rows: self.changed.emit()

    @staticmethod
    def _text(table: QTableWidget, row: int, column: int) -> str:
        item = table.item(row, column); return item.text().strip() if item else ""

    @classmethod
    def _yes(cls, table: QTableWidget, row: int, column: int) -> bool:
        return cls._text(table, row, column).casefold() in {"yes", "true", "1", "on"}

    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class GameplayClassDebuggerWidget(QWidget):
    """Breakpoint, stepping, watches, instance selection, and compatible graph hot swap."""

    def __init__(self, project_root: str | Path, database: AssetDatabase, asset_id: str, parent=None) -> None:
        super().__init__(parent); self.service = GameplayClassService(project_root, database); self.asset_id = str(asset_id); self.manager = default_graph_debug_session_manager(); self.session = None
        root = QVBoxLayout(self); title = QLabel("Gameplay Graph Debugger"); title.setStyleSheet("font-size:16px; font-weight:600;"); root.addWidget(title)
        hint = QLabel("Editor Simulation uses an isolated copy. Runtime Session attaches to an already registered live instance. Breakpoints stop before a node; Step commits one atomic node; Apply Changes rolls back automatically when validation fails."); hint.setWordWrap(True); root.addWidget(hint)
        target = QHBoxLayout(); self.mode = QComboBox(self); self.mode.addItem("Editor Simulation", "editor_simulation"); self.mode.addItem("Runtime Session", "runtime_execution"); target.addWidget(QLabel("Mode")); target.addWidget(self.mode)
        target.addWidget(QLabel("Instance")); self.instance = QComboBox(self); self.instance.setEditable(True)
        self.entity = QComboBox(self); self.entity.setEditable(True); target.addWidget(QLabel("Entity")); target.addWidget(self.entity)
        refresh = QPushButton("Refresh Targets", self); refresh.clicked.connect(self.refresh_targets); target.addWidget(refresh)
        target.addWidget(self.instance, 1); attach = QPushButton("Attach & Run", self); attach.clicked.connect(self.attach); target.addWidget(attach); root.addLayout(target)
        debug_options = QFormLayout(); self.breakpoints = QLineEdit(self); self.breakpoints.setPlaceholderText("set_health, emit_event"); self.watches = QLineEdit(self); self.watches.setPlaceholderText("metadata.variables.Health, actors.Self.velocity, outputs.node_id"); debug_options.addRow("Breakpoints", self.breakpoints); debug_options.addRow("Watches", self.watches); root.addLayout(debug_options)
        self.nodes = QTableWidget(0, 4, self); self.nodes.setHorizontalHeaderLabels(("Break", "Node", "Operation", "Execution")); self.nodes.setMaximumHeight(170); self.nodes.setSelectionBehavior(QAbstractItemView.SelectRows); root.addWidget(self.nodes)
        controls = QHBoxLayout()
        for label, handler in (("Continue", self.continue_execution), ("Pause", self.pause), ("Step", self.step), ("Restart", self.restart), ("Apply Changes", self.hot_swap), ("Stop", self.stop)): button = QPushButton(label, self); button.clicked.connect(handler); controls.addWidget(button)
        controls.addStretch(1); root.addLayout(controls)
        self.context = QPlainTextEdit(self); self.context.setMaximumHeight(105); self.context.setPlainText('{"authority":"local","input_actions":{"Move":[0.0,0.0]},"actors":{"Self":{"velocity":[0.0,0.0,0.0]}},"metadata":{"variables":{}}}'); root.addWidget(self.context)
        self.status = QLabel("Ready"); root.addWidget(self.status)
        self.traces = QTableWidget(0, 5, self); self.traces.setHorizontalHeaderLabels(("Node", "Operation", "Time ms", "Inputs", "Output")); root.addWidget(self.traces, 1)
        self.watch_values = QTableWidget(0, 2, self); self.watch_values.setHorizontalHeaderLabels(("Watch", "Live Value")); self.watch_values.setMaximumHeight(130); root.addWidget(self.watch_values)
        self.details = QPlainTextEdit(self); self.details.setReadOnly(True); self.details.setMaximumHeight(150); root.addWidget(self.details)
        self.mode.currentIndexChanged.connect(self.refresh_targets); self.entity.currentTextChanged.connect(self._entity_changed); self.refresh_targets()

    def refresh_targets(self, *_args) -> None:
        current_instance = self.instance.currentText(); current_entity = self.entity.currentText(); runtime = self.mode.currentData() == "runtime_execution"
        sessions = [row for row in self.manager.list_sessions() if str(row.get("program_id") or "") == f"gameplay_class_{self.asset_id}"]
        self.instance.blockSignals(True); self.instance.clear()
        if not runtime: self.instance.addItem("EditorPreview")
        for row in sessions:
            if not runtime or row.get("execution_mode") == "runtime_execution": self.instance.addItem(str(row.get("instance_id") or ""), str(row.get("session_id") or ""))
        if current_instance: self.instance.setCurrentText(current_instance)
        self.instance.blockSignals(False)
        entities: list[str] = []
        try: entities.extend(str(value) for value in dict(json.loads(self.context.toPlainText() or "{}").get("actors") or {}))
        except (ValueError, TypeError): pass
        for row in sessions: entities.extend(str(value) for value in dict(dict(row.get("runtime_state") or {}).get("actors") or {}))
        self.entity.blockSignals(True); self.entity.clear(); self.entity.addItems(list(dict.fromkeys(entities or ["Self"]))); self.entity.setCurrentText(current_entity or "Self"); self.entity.blockSignals(False)

    def attach(self) -> dict[str, Any]:
        import json
        try:
            context = json.loads(self.context.toPlainText() or "{}")
            instance_id = self.instance.currentText().strip() or "EditorPreview"
            existing = next((row for row in self.manager.list_sessions() if row.get("program_id") == f"gameplay_class_{self.asset_id}" and row.get("instance_id") == instance_id), None)
            execution_mode = str(self.mode.currentData() or "editor_simulation")
            if execution_mode == "runtime_execution" and not existing:
                raise RuntimeError("No live runtime session is registered for this instance. Start Play or select Editor Simulation.")
            if existing:
                self.session = self.manager.session(str(existing["session_id"]))
                self._populate_nodes(self.session.manifest)
            else:
                session_id = f"editor:{self.asset_id}:{instance_id}"
                manifest = self.service.debug_manifest(self.asset_id); self._populate_nodes(manifest)
                self.session = self.manager.attach(session_id, instance_id, manifest, self.service.debug_context(self.asset_id, context), execution_mode=execution_mode, selected_entity_id=self.entity.currentText())
            self.session.set_breakpoints(self._breakpoint_ids()); self.session.set_watches(self._csv(self.watches.text()))
            if self.entity.currentText(): self.session.select_entity(self.entity.currentText())
            result = (self.session.snapshot() if existing else self.session.start()).to_dict()
        except Exception as exc:
            result = {"status": "failed", "error": {"message": str(exc)}, "traces": []}
        self._render(result); return result

    def run_preview(self) -> dict[str, Any]:
        return self.attach()

    def continue_execution(self) -> dict[str, Any]:
        return self._command("continue_execution")

    def pause(self) -> dict[str, Any]:
        return self._command("pause")

    def step(self) -> dict[str, Any]:
        return self._command("step")

    def restart(self) -> dict[str, Any]:
        return self._command("restart")

    def stop(self) -> dict[str, Any]:
        return self._command("stop")

    def hot_swap(self) -> dict[str, Any]:
        if self.session is None: return self.attach()
        try:
            manifest = self.service.debug_manifest(self.asset_id); result = self.session.hot_swap(manifest).to_dict(); self._populate_nodes(manifest)
        except Exception as exc:
            result = self.session.reject_hot_swap(str(exc)).to_dict()
        self._render(result); return result

    def _command(self, name: str) -> dict[str, Any]:
        if self.session is None: return self.attach()
        try:
            self.session.set_breakpoints(self._breakpoint_ids()); self.session.set_watches(self._csv(self.watches.text()))
            result = getattr(self.session, name)().to_dict()
        except Exception as exc: result = {"status": "failed", "error": {"message": str(exc)}, "traces": []}
        self._render(result); return result

    def _render(self, result: dict[str, Any]) -> None:
        import json
        traces = list(result.get("traces") or ()); self.traces.setRowCount(len(traces))
        for row, trace in enumerate(traces):
            values = (trace.get("node_id", ""), trace.get("operation", ""), f"{float(trace.get('elapsed_ms', 0.0)):.3f}", ", ".join(trace.get("input_names") or ()), trace.get("output_summary", ""))
            for column, value in enumerate(values): self.traces.setItem(row, column, QTableWidgetItem(str(value)))
        status = str(result.get("status") or "failed").upper(); reason = str(result.get("pause_reason") or ""); next_node = str(result.get("next_node_id") or "")
        mode = "RUNTIME" if result.get("execution_mode") == "runtime_execution" else "SIMULATION"
        hot_reload = dict(result.get("hot_reload") or {}); reload_status = " - HOT RELOAD ROLLED BACK" if hot_reload.get("rolled_back") else (" - HOT RELOAD APPLIED" if hot_reload.get("applied") else "")
        self.status.setText(f"{mode} - {status} - {len(traces)}/{int(result.get('instruction_count', len(traces)))} nodes" + (f" - {reason}" if reason else "") + (f" - next: {next_node}" if next_node else "") + reload_status)
        watches = dict(result.get("watches") or {}); self.watch_values.setRowCount(len(watches))
        for row, (path, value) in enumerate(watches.items()): self.watch_values.setItem(row, 0, QTableWidgetItem(str(path))); self.watch_values.setItem(row, 1, QTableWidgetItem(_render_json(value)))
        completed = {str(trace.get("node_id") or "") for trace in traces}; current = str(result.get("current_node_id") or "")
        for row in range(self.nodes.rowCount()):
            node_id = _table_text(self.nodes, row, 1); state = "NEXT" if node_id == next_node else ("CURRENT" if node_id == current else ("DONE" if node_id in completed else "WAITING")); self.nodes.setItem(row, 3, QTableWidgetItem(state))
        details = result.get("error") or {"selected_entity_id": result.get("selected_entity_id") or "", "hot_reload": hot_reload, "outputs": result.get("outputs") or {}, "runtime_state": result.get("runtime_state") or {}}
        self.details.setPlainText(json.dumps(details, indent=2, default=str))

    def _populate_nodes(self, manifest: dict[str, Any]) -> None:
        selected = set(self._csv(self.breakpoints.text()))
        if self.session is not None: selected.update(self.session.breakpoints)
        self.nodes.setRowCount(0)
        for node_id in manifest.get("execution_order") or ():
            node = next((dict(row) for row in manifest.get("nodes") or () if str(dict(row).get("node_id") or "") == str(node_id)), {})
            row = self.nodes.rowCount(); self.nodes.insertRow(row); check = QTableWidgetItem(""); check.setFlags(check.flags() | Qt.ItemIsUserCheckable); check.setCheckState(Qt.Checked if str(node_id) in selected else Qt.Unchecked); self.nodes.setItem(row, 0, check)
            for column, value in enumerate((node_id, node.get("operation", ""), "WAITING"), start=1): self.nodes.setItem(row, column, QTableWidgetItem(str(value)))

    def _breakpoint_ids(self) -> list[str]:
        values = self._csv(self.breakpoints.text())
        values.extend(_table_text(self.nodes, row, 1) for row in range(self.nodes.rowCount()) if self.nodes.item(row, 0) and self.nodes.item(row, 0).checkState() == Qt.Checked)
        return list(dict.fromkeys(value for value in values if value))

    def _entity_changed(self, entity_id: str) -> None:
        if self.session is None or not entity_id: return
        try: self._render(self.session.select_entity(entity_id).to_dict())
        except KeyError: pass

    @staticmethod
    def _csv(value: str) -> list[str]:
        return [row.strip() for row in str(value).split(",") if row.strip()]
