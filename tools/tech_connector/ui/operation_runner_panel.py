"""Discoverable, safe runner for registered Unreal and native editor tools."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Callable, Mapping

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)


@dataclass(frozen=True)
class UnifiedOperationEntry:
    key: str
    label: str
    domain: str
    description: str
    required: tuple[str, ...]
    optional: tuple[str, ...]
    defaults: Mapping[str, Any]
    mutates_project: bool
    target: str
    equivalents: tuple[str, ...] = ()
    parity_status: str = ""


def unified_operation_catalog() -> tuple[UnifiedOperationEntry, ...]:
    """Return both public tool catalogs without duplicating their contracts."""
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
    )
    from tech_connector.game_engine.integration.engine_prompt_parity_service import (
        NATIVE_EDITOR_PARITY_MAP,
        unreal_native_parity_classification,
    )
    from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS

    entries: list[UnifiedOperationEntry] = []
    native_to_unreal: dict[str, list[str]] = {}
    for unreal_key, native_key in NATIVE_EDITOR_PARITY_MAP.items():
        native_to_unreal.setdefault(native_key, []).append(unreal_key)
    for key, operation in UNREAL_OPERATIONS.items():
        parity = unreal_native_parity_classification(key)
        equivalent = str(parity.get("target") or "")
        entries.append(
            UnifiedOperationEntry(
                key=key,
                label=operation.label,
                domain="unreal",
                description=operation.description,
                required=tuple(operation.required),
                optional=tuple(operation.optional),
                defaults=dict(operation.optional),
                mutates_project=bool(operation.mutates_project),
                target=operation.function,
                equivalents=(equivalent,) if equivalent else (),
                parity_status=str(parity.get("status") or ""),
            )
        )
    for key, operation in native_editor_operation_catalog().items():
        entries.append(
            UnifiedOperationEntry(
                key=key,
                label=operation.method.replace("_", " ").title(),
                domain="native",
                description=operation.description,
                required=tuple(operation.required),
                optional=tuple(operation.optional),
                defaults={},
                mutates_project=bool(operation.mutates_project),
                target=operation.method,
                equivalents=tuple(sorted(native_to_unreal.get(key, ()))),
                parity_status="implemented" if key in native_to_unreal else "native_only",
            )
        )
    return tuple(sorted(entries, key=lambda item: (item.domain, item.label.casefold(), item.key)))


def validate_operation_arguments(
    entry: UnifiedOperationEntry, text: str
) -> tuple[dict[str, Any] | None, str]:
    try:
        value = json.loads(text or "{}")
    except json.JSONDecodeError as exc:
        return None, f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
    if not isinstance(value, dict):
        return None, "Arguments must be a JSON object."
    missing = [name for name in entry.required if value.get(name) in (None, "")]
    if missing:
        return None, "Missing required arguments: " + ", ".join(missing)
    return value, ""


def contextual_operation_arguments(
    entry: UnifiedOperationEntry,
    arguments: Mapping[str, Any],
    context: Mapping[str, Any],
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Fill only unambiguous target slots; never reuse one target for two roles."""
    resolved = dict(arguments)
    attached: list[str] = []
    parameter_names = tuple(dict.fromkeys((*entry.required, *entry.optional)))

    def empty(name: str) -> bool:
        return resolved.get(name) in (None, "")

    def fill_unique(names: list[str], values: list[Any], label: str) -> None:
        candidates = [name for name in names if empty(name)]
        usable = [value for value in values if value not in (None, "")]
        if len(candidates) == 1 and len(usable) == 1:
            resolved[candidates[0]] = usable[0]
            attached.append(f"{label} → {candidates[0]}")

    def fill_ordered_pair(
        first_name: str, second_name: str, values: list[Any], label: str,
    ) -> None:
        usable = [value for value in values if value not in (None, "")]
        if (
            first_name in parameter_names and second_name in parameter_names
            and empty(first_name) and empty(second_name) and len(usable) == 2
        ):
            resolved[first_name], resolved[second_name] = usable
            attached.append(f"{label} → {first_name}, {second_name}")

    native_ids = [str(value) for value in context.get("native_asset_ids") or () if str(value)]
    native_slots = [
        name for name in parameter_names
        if name == "asset_id" or name.endswith("_asset_id")
    ]
    if entry.domain == "native":
        fill_unique(native_slots, native_ids, "selected native asset")
        plural_native = [name for name in parameter_names if name in {"asset_ids", "selected_asset_ids"}]
        if len(plural_native) == 1 and native_ids and empty(plural_native[0]):
            resolved[plural_native[0]] = native_ids
            attached.append(f"selected native assets → {plural_native[0]}")

    unreal_paths = [str(value) for value in context.get("unreal_asset_paths") or () if str(value)]
    unreal_slot_names = {
        "asset_path", "blueprint_path", "anim_bp_path", "sequence_path",
        "skeleton_path", "skeletal_mesh_path", "physics_asset_path",
        "target_path", "world_path", "level_path", "material_path",
    }
    unreal_slots = [name for name in parameter_names if name in unreal_slot_names]
    if entry.domain == "unreal":
        fill_unique(unreal_slots, unreal_paths, "selected Unreal asset")
        plural_unreal = [name for name in parameter_names if name in {"asset_paths", "selected_assets"}]
        if len(plural_unreal) == 1 and unreal_paths and empty(plural_unreal[0]):
            resolved[plural_unreal[0]] = unreal_paths
            attached.append(f"selected Unreal assets → {plural_unreal[0]}")

    actors = [str(value) for value in context.get("selected_actor_ids") or () if str(value)]
    plural_actor_slots = [
        name for name in parameter_names
        if name in {"actor_ids", "actor_labels", "actor_paths", "selected_actors"}
    ]
    if len(plural_actor_slots) == 1 and actors and empty(plural_actor_slots[0]):
        resolved[plural_actor_slots[0]] = actors
        attached.append(f"selected actors → {plural_actor_slots[0]}")

    file_values = [str(value) for value in context.get("attached_files") or () if str(value)]
    current_file = str(context.get("current_file_path") or "")
    if not file_values and current_file:
        file_values = [current_file]
    file_slots = [
        name for name in parameter_names
        if name in {"file_path", "source_path", "json_path", "anim_dict_path"}
    ]
    fill_unique(file_slots, file_values, "current file")

    function_name = str(context.get("current_function") or "")
    fill_unique(
        [name for name in parameter_names if name == "function_name"],
        [function_name] if function_name else [],
        "current function",
    )
    class_name = str(context.get("current_class") or "")
    fill_unique(
        [name for name in parameter_names if name == "class_name"],
        [class_name] if class_name else [],
        "current class",
    )
    selection_text = str(context.get("selection_text") or "")
    fill_unique(
        [
            name for name in parameter_names
            if name in {"selected_text", "selection_text", "source_text", "code"}
        ],
        [selection_text] if selection_text else [],
        "highlighted code",
    )
    cursor_line = context.get("cursor_line")
    fill_unique(
        [name for name in parameter_names if name in {"line", "line_number"}],
        [cursor_line] if cursor_line not in (None, "", 0) else [],
        "cursor line",
    )
    cursor_column = context.get("cursor_column")
    fill_unique(
        [name for name in parameter_names if name in {"column", "column_number"}],
        [cursor_column] if cursor_column not in (None, "", 0) else [],
        "cursor column",
    )

    graph_name = str(context.get("active_graph_name") or context.get("graph_name") or "")
    fill_unique(
        [name for name in parameter_names if name == "graph_name"],
        [graph_name] if graph_name else [],
        "active graph",
    )
    selected_nodes = list(
        context.get("ordered_selected_nodes") or context.get("selected_node_ids") or ()
    )
    fill_ordered_pair("source_node", "target_node", selected_nodes, "ordered selected nodes")
    fill_unique(
        [name for name in parameter_names if name in {"node_id", "node_name"}],
        selected_nodes,
        "selected node",
    )
    selected_pins = list(
        context.get("ordered_selected_pins") or context.get("selected_pin_ids") or ()
    )
    fill_ordered_pair("source_pin", "target_pin", selected_pins, "ordered selected pins")
    fill_unique(
        [name for name in parameter_names if name in {"pin_id", "pin_name"}],
        selected_pins,
        "selected pin",
    )
    return resolved, tuple(attached)


class OperationExecutionWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        executor: Callable[[str, Mapping[str, Any]], Any],
        operation_key: str,
        arguments: Mapping[str, Any],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._executor = executor
        self._operation_key = operation_key
        self._arguments = dict(arguments)

    def run(self) -> None:
        try:
            self.completed.emit(self._executor(self._operation_key, self._arguments))
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class OperationCatalogWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, loader: Callable[[], tuple[UnifiedOperationEntry, ...]], parent=None) -> None:
        super().__init__(parent)
        self._loader = loader

    def run(self) -> None:
        try:
            self.completed.emit(tuple(self._loader()))
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class OperationContextWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, provider: Callable[[], Mapping[str, Any]], parent=None) -> None:
        super().__init__(parent)
        self._provider = provider

    def run(self) -> None:
        try:
            self.completed.emit(dict(self._provider() or {}))
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class OperationRunnerPanel(QWidget):
    """One searchable operation surface for Unreal and Tech Connector Engine."""

    executionStarted = Signal(str)
    executionFinished = Signal(str, bool)

    def __init__(
        self,
        unreal_executor: Callable[[str, Mapping[str, Any]], Any],
        native_executor: Callable[[str, Mapping[str, Any]], Any],
        parent: QWidget | None = None,
        *,
        catalog_loader: Callable[[], tuple[UnifiedOperationEntry, ...]] = unified_operation_catalog,
        local_context_provider: Callable[[], Mapping[str, Any]] | None = None,
        remote_context_provider: Callable[[], Mapping[str, Any]] | None = None,
    ) -> None:
        super().__init__(parent)
        self._executors = {"unreal": unreal_executor, "native": native_executor}
        self._catalog_loader = catalog_loader
        self._local_context_provider = local_context_provider
        self._remote_context_provider = remote_context_provider
        self._entries: tuple[UnifiedOperationEntry, ...] = ()
        self._entries_by_key: dict[str, UnifiedOperationEntry] = {}
        self._loaded = False
        self._catalog_loading = False
        self._catalog_worker: OperationCatalogWorker | None = None
        self._preview_fingerprint = ""
        self._syncing_arguments = False
        self._workers: set[OperationExecutionWorker] = set()
        self._context_worker: OperationContextWorker | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(7)

        title_row = QHBoxLayout()
        title = QLabel("User Tools")
        title.setStyleSheet("font-weight:600; color:#dcecff; font-size:14px;")
        title_row.addWidget(title)
        self.count_label = QLabel("Loads when opened")
        self.count_label.setStyleSheet("color:#7f9bb3;")
        title_row.addWidget(self.count_label)
        title_row.addStretch(1)
        root.addLayout(title_row)

        help_label = QLabel(
            "Browse the same actions available to prompts. Read-only tools run directly; "
            "changes require a reviewed preview and confirmation."
        )
        help_label.setWordWrap(True)
        help_label.setStyleSheet("color:#91a7ba;")
        root.addWidget(help_label)

        filters = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search tools, capabilities, or targets…")
        self.search_edit.setClearButtonEnabled(True)
        filters.addWidget(self.search_edit, 1)
        self.domain_combo = QComboBox()
        self.domain_combo.addItem("All tools", "all")
        self.domain_combo.addItem("Unreal", "unreal")
        self.domain_combo.addItem("Tech Connector Engine", "native")
        filters.addWidget(self.domain_combo)
        root.addLayout(filters)

        splitter = QSplitter(Qt.Horizontal)
        self.operation_list = QListWidget()
        self.operation_list.setUniformItemSizes(True)
        self.operation_list.setMinimumWidth(320)
        splitter.addWidget(self.operation_list)

        details = QFrame()
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(10, 0, 0, 0)
        self.operation_title = QLabel("Select a tool")
        self.operation_title.setWordWrap(True)
        self.operation_title.setStyleSheet("font-weight:600; color:#dcecff;")
        details_layout.addWidget(self.operation_title)
        self.safety_label = QLabel("")
        details_layout.addWidget(self.safety_label)
        self.description_label = QLabel("")
        self.description_label.setWordWrap(True)
        details_layout.addWidget(self.description_label)
        self.contract_label = QLabel("")
        self.contract_label.setWordWrap(True)
        self.contract_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.contract_label.setStyleSheet("color:#8fa8bc;")
        details_layout.addWidget(self.contract_label)
        self.context_label = QLabel("Context: active project + explicit arguments")
        self.context_label.setStyleSheet("color:#6ca6cf;")
        context_row = QHBoxLayout()
        context_row.addWidget(self.context_label, 1)
        self.attach_context_button = QPushButton("Use current selection")
        self.attach_context_button.setToolTip(
            "Attach the current editor/native asset and query the live Unreal selection without guessing among multiple targets."
        )
        context_row.addWidget(self.attach_context_button)
        details_layout.addLayout(context_row)
        details_layout.addWidget(QLabel("Parameters"))
        self.parameter_table = QTableWidget(0, 3)
        self.parameter_table.setHorizontalHeaderLabels(["Parameter", "Value", "Requirement"])
        self.parameter_table.verticalHeader().setVisible(False)
        self.parameter_table.horizontalHeader().setStretchLastSection(True)
        self.parameter_table.setMinimumHeight(150)
        self.parameter_table.setAlternatingRowColors(True)
        details_layout.addWidget(self.parameter_table)
        self.advanced_arguments_button = QPushButton("Show advanced JSON")
        self.advanced_arguments_button.setCheckable(True)
        details_layout.addWidget(self.advanced_arguments_button)
        self.arguments_edit = QPlainTextEdit("{}")
        self.arguments_edit.setMinimumHeight(130)
        self.arguments_edit.setPlaceholderText('{"asset_path": "/Game/…"}')
        self.arguments_edit.setVisible(False)
        details_layout.addWidget(self.arguments_edit)
        self.validation_label = QLabel("")
        self.validation_label.setWordWrap(True)
        details_layout.addWidget(self.validation_label)
        self.preview_edit = QPlainTextEdit()
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setPlaceholderText("A safety preview or result will appear here.")
        details_layout.addWidget(self.preview_edit, 1)
        self.run_button = QPushButton("Run")
        self.run_button.setEnabled(False)
        details_layout.addWidget(self.run_button)
        splitter.addWidget(details)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([390, 760])
        root.addWidget(splitter, 1)

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(90)
        self._filter_timer.timeout.connect(self._filter_entries)
        self.search_edit.textChanged.connect(self._filter_timer.start)
        self.domain_combo.currentIndexChanged.connect(self._filter_entries)
        self.operation_list.currentItemChanged.connect(self._select_item)
        self.arguments_edit.textChanged.connect(self._arguments_changed)
        self.parameter_table.cellChanged.connect(self._parameter_table_changed)
        self.advanced_arguments_button.toggled.connect(self._set_advanced_arguments_visible)
        self.attach_context_button.clicked.connect(self.use_current_context)
        self.run_button.clicked.connect(self.request_execution)

    def _set_advanced_arguments_visible(self, visible: bool) -> None:
        self.arguments_edit.setVisible(bool(visible))
        self.advanced_arguments_button.setText(
            "Hide advanced JSON" if visible else "Show advanced JSON"
        )

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        if not self._loaded:
            QTimer.singleShot(0, self._start_catalog_load)

    def _start_catalog_load(self) -> None:
        if self._loaded or self._catalog_loading:
            return
        self._catalog_loading = True
        self.count_label.setText("Loading tools…")
        worker = OperationCatalogWorker(self._catalog_loader, self)
        self._catalog_worker = worker
        worker.completed.connect(self._catalog_loaded)
        worker.failed.connect(self._catalog_failed)
        worker.finished.connect(lambda w=worker: self._catalog_worker_finished(w))
        worker.start()

    def _catalog_loaded(self, entries) -> None:
        self._apply_catalog(tuple(entries))

    def _catalog_failed(self, error: str) -> None:
        self.count_label.setText("Catalog unavailable")
        self.preview_edit.setPlainText(f"Could not load user tools: {error}")

    def _catalog_worker_finished(self, worker: OperationCatalogWorker) -> None:
        self._catalog_loading = False
        if self._catalog_worker is worker:
            self._catalog_worker = None
        worker.deleteLater()

    def _apply_catalog(self, entries: tuple[UnifiedOperationEntry, ...]) -> None:
        self._entries = entries
        self._entries_by_key = {entry.key: entry for entry in self._entries}
        self._loaded = True
        self._filter_entries()

    def load_catalog(self) -> None:
        if self._loaded or self._catalog_loading:
            return
        try:
            self._apply_catalog(tuple(self._catalog_loader()))
        except Exception as exc:
            self.count_label.setText("Catalog unavailable")
            self.preview_edit.setPlainText(f"Could not load user tools: {exc}")

    def _filter_entries(self, *_args) -> None:
        if not self._loaded:
            return
        query = self.search_edit.text().strip().casefold()
        domain = str(self.domain_combo.currentData() or "all")
        current_key = self.current_operation_key()
        self.operation_list.blockSignals(True)
        self.operation_list.clear()
        visible = []
        for entry in self._entries:
            if domain != "all" and entry.domain != domain:
                continue
            haystack = " ".join(
                (entry.key, entry.label, entry.description, entry.target, *entry.equivalents)
            ).casefold()
            if query and query not in haystack:
                continue
            visible.append(entry)
            item = QListWidgetItem(entry.label)
            item.setData(Qt.UserRole, entry.key)
            item.setToolTip(f"{entry.key}\n{entry.description}")
            self.operation_list.addItem(item)
            if entry.key == current_key:
                self.operation_list.setCurrentItem(item)
        self.operation_list.blockSignals(False)
        self.count_label.setText(f"{len(visible)} of {len(self._entries)} tools")
        if self.operation_list.currentRow() < 0 and self.operation_list.count():
            self.operation_list.setCurrentRow(0)
        elif not self.operation_list.count():
            self._show_entry(None)

    def current_operation_key(self) -> str:
        item = self.operation_list.currentItem()
        return str(item.data(Qt.UserRole)) if item is not None else ""

    def current_entry(self) -> UnifiedOperationEntry | None:
        return self._entries_by_key.get(self.current_operation_key())

    def select_operation(self, operation_key: str) -> bool:
        self.load_catalog()
        for row in range(self.operation_list.count()):
            item = self.operation_list.item(row)
            if item.data(Qt.UserRole) == operation_key:
                self.operation_list.setCurrentRow(row)
                return True
        return False

    def _select_item(self, current, _previous) -> None:
        key = str(current.data(Qt.UserRole)) if current is not None else ""
        self._show_entry(self._entries_by_key.get(key))

    def _show_entry(self, entry: UnifiedOperationEntry | None) -> None:
        self._preview_fingerprint = ""
        if entry is None:
            self.operation_title.setText("No matching tool")
            self.safety_label.clear()
            self.description_label.clear()
            self.contract_label.clear()
            self.run_button.setEnabled(False)
            return
        host = "Unreal" if entry.domain == "unreal" else "Tech Connector Engine"
        self.operation_title.setText(f"{entry.label}  ·  {host}")
        self.safety_label.setText("CHANGE — preview required" if entry.mutates_project else "READ ONLY — runs directly")
        self.safety_label.setStyleSheet(
            "color:#ffb25b; font-weight:600;" if entry.mutates_project
            else "color:#65d68a; font-weight:600;"
        )
        self.description_label.setText(entry.description or entry.key)
        required = ", ".join(entry.required) or "none"
        optional = ", ".join(entry.optional) or "none"
        equivalents = ", ".join(entry.equivalents) or "No direct one-to-one counterpart"
        prompt_phrase = (
            f"In Unreal, {entry.label}"
            if entry.domain == "unreal"
            else f"In our engine, {entry.target.replace('_', ' ')}"
        )
        self.contract_label.setText(
            f"Operation: {entry.key}\nTarget: {entry.target}\n"
            f"Prompt phrase: {prompt_phrase}\n"
            f"Required: {required}\nOptional: {optional}\n"
            f"Engine parity: {entry.parity_status or 'not classified'}\n"
            f"Equivalent: {equivalents}"
        )
        self._populate_parameter_table(entry, dict(entry.defaults))
        self._set_arguments_json(dict(entry.defaults))
        self._apply_local_context()
        self.preview_edit.clear()
        self.run_button.setEnabled(True)
        self._update_run_button(entry)
        self._validate_current_arguments()

    def _apply_local_context(self) -> tuple[str, ...]:
        if self._local_context_provider is None:
            return ()
        try:
            context = dict(self._local_context_provider() or {})
        except Exception as exc:
            self.context_label.setText(f"Context unavailable: {exc}")
            return ()
        return self._apply_context(context)

    def _apply_context(self, context: Mapping[str, Any]) -> tuple[str, ...]:
        entry = self.current_entry()
        if entry is None:
            return ()
        current, error = validate_operation_arguments(entry, self.arguments_edit.toPlainText())
        if current is None:
            try:
                parsed = json.loads(self.arguments_edit.toPlainText() or "{}")
                current = parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                current = {}
        resolved, attached = contextual_operation_arguments(entry, current, context)
        if attached:
            self._populate_parameter_table(entry, resolved)
            self._set_arguments_json(resolved)
            self._preview_fingerprint = ""
            self.context_label.setText("Context: " + "; ".join(attached))
            self._validate_current_arguments()
        elif error:
            self.context_label.setText("Context: no single unambiguous target found")
        else:
            self.context_label.setText("Context: current arguments preserved")
        return attached

    def use_current_context(self) -> None:
        local_attached = self._apply_local_context()
        if self._remote_context_provider is None or self._context_worker is not None:
            if not local_attached and self._remote_context_provider is None:
                self.context_label.setText("Context: no current selection is available")
            return
        worker = OperationContextWorker(self._remote_context_provider, self)
        self._context_worker = worker
        self.attach_context_button.setEnabled(False)
        self.attach_context_button.setText("Reading selection…")
        worker.completed.connect(self._remote_context_ready)
        worker.failed.connect(self._remote_context_failed)
        worker.finished.connect(lambda w=worker: self._context_worker_finished(w))
        worker.start()

    def _remote_context_ready(self, context) -> None:
        attached = self._apply_context(dict(context or {}))
        if not attached:
            self.context_label.setText("Context: Unreal returned no single matching target")

    def _remote_context_failed(self, error: str) -> None:
        self.context_label.setText(f"Context: Unreal selection unavailable — {error}")

    def _context_worker_finished(self, worker: OperationContextWorker) -> None:
        if self._context_worker is worker:
            self._context_worker = None
        self.attach_context_button.setEnabled(True)
        self.attach_context_button.setText("Use current selection")
        worker.deleteLater()

    def _arguments_changed(self) -> None:
        if self._syncing_arguments:
            return
        self._preview_fingerprint = ""
        entry = self.current_entry()
        if entry is not None:
            self._update_run_button(entry)
            try:
                arguments = json.loads(self.arguments_edit.toPlainText() or "{}")
            except json.JSONDecodeError:
                arguments = None
            if isinstance(arguments, dict):
                self._populate_parameter_table(entry, arguments)
        self._validate_current_arguments()

    def _set_arguments_json(self, arguments: Mapping[str, Any]) -> None:
        self._syncing_arguments = True
        try:
            self.arguments_edit.setPlainText(json.dumps(dict(arguments), indent=2, default=str))
        finally:
            self._syncing_arguments = False

    def _populate_parameter_table(
        self, entry: UnifiedOperationEntry, arguments: Mapping[str, Any]
    ) -> None:
        self._syncing_arguments = True
        try:
            names = tuple(dict.fromkeys((*entry.required, *entry.optional)))
            self.parameter_table.setRowCount(len(names))
            for row, name in enumerate(names):
                name_item = QTableWidgetItem(name.replace("_", " ").title())
                name_item.setData(Qt.UserRole, name)
                name_item.setFlags(name_item.flags() & ~Qt.ItemIsEditable)
                name_item.setToolTip(name)
                self.parameter_table.setItem(row, 0, name_item)
                value = arguments.get(name, entry.defaults.get(name, ""))
                if isinstance(value, (dict, list, tuple)):
                    display = json.dumps(value, separators=(", ", ": "), default=str)
                elif value is None:
                    display = ""
                else:
                    display = str(value)
                self.parameter_table.setItem(row, 1, QTableWidgetItem(display))
                requirement = "Required" if name in entry.required else "Optional"
                requirement_item = QTableWidgetItem(requirement)
                requirement_item.setFlags(requirement_item.flags() & ~Qt.ItemIsEditable)
                requirement_item.setForeground(
                    Qt.GlobalColor.red if name in entry.required else Qt.GlobalColor.gray
                )
                self.parameter_table.setItem(row, 2, requirement_item)
            self.parameter_table.resizeColumnToContents(0)
            self.parameter_table.resizeColumnToContents(2)
        finally:
            self._syncing_arguments = False

    @staticmethod
    def _coerce_parameter_value(text: str) -> Any:
        value = str(text).strip()
        if not value:
            return ""
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return value

    def _parameter_table_changed(self, _row: int, _column: int) -> None:
        if self._syncing_arguments:
            return
        arguments: dict[str, Any] = {}
        entry = self.current_entry()
        if entry is None:
            return
        for row in range(self.parameter_table.rowCount()):
            name_item = self.parameter_table.item(row, 0)
            value_item = self.parameter_table.item(row, 1)
            if name_item is None:
                continue
            name = str(name_item.data(Qt.UserRole) or "")
            raw_value = value_item.text() if value_item is not None else ""
            if raw_value.strip() or name in entry.required:
                arguments[name] = self._coerce_parameter_value(raw_value)
        self._preview_fingerprint = ""
        self._update_run_button(entry)
        self._set_arguments_json(arguments)
        self._validate_current_arguments()

    def _validate_current_arguments(self) -> bool:
        entry = self.current_entry()
        if entry is None:
            return False
        _arguments, error = validate_operation_arguments(entry, self.arguments_edit.toPlainText())
        self.validation_label.setText(error or "Arguments valid")
        self.validation_label.setStyleSheet("color:#ff6b6b;" if error else "color:#65d68a;")
        self.run_button.setEnabled(not bool(error) and not bool(self._workers))
        return not bool(error)

    def _fingerprint(self, entry: UnifiedOperationEntry, arguments: Mapping[str, Any]) -> str:
        return json.dumps([entry.key, arguments], sort_keys=True, separators=(",", ":"), default=str)

    def _update_run_button(self, entry: UnifiedOperationEntry) -> None:
        if not entry.mutates_project:
            self.run_button.setText("Run read-only tool")
        elif self._preview_fingerprint:
            self.run_button.setText("Apply reviewed change")
        else:
            self.run_button.setText("Preview change")

    def request_execution(self) -> None:
        entry = self.current_entry()
        if entry is None:
            return
        arguments, error = validate_operation_arguments(entry, self.arguments_edit.toPlainText())
        if error or arguments is None:
            self._validate_current_arguments()
            return
        fingerprint = self._fingerprint(entry, arguments)
        if entry.mutates_project and self._preview_fingerprint != fingerprint:
            self._preview_fingerprint = fingerprint
            self.preview_edit.setPlainText(
                "REVIEW BEFORE APPLYING\n\n"
                f"Operation: {entry.key}\n"
                f"Target: {entry.target}\n"
                f"Arguments:\n{json.dumps(arguments, indent=2, default=str)}\n\n"
                "The existing operation service will create validation/undo protection where supported. "
                "Review the active project and every target above, then choose Apply reviewed change."
            )
            self._update_run_button(entry)
            return
        if entry.mutates_project and not self._confirm_mutation(entry):
            return
        self._start_worker(entry, arguments)

    def _confirm_mutation(self, entry: UnifiedOperationEntry) -> bool:
        answer = QMessageBox.question(
            self,
            "Apply reviewed change?",
            f"Run {entry.label} against the active project?\n\n{entry.key}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return answer == QMessageBox.Yes

    def _start_worker(self, entry: UnifiedOperationEntry, arguments: Mapping[str, Any]) -> None:
        executor = self._executors[entry.domain]
        worker = OperationExecutionWorker(executor, entry.key, arguments, self)
        self._workers.add(worker)
        self.run_button.setEnabled(False)
        self.run_button.setText("Running…")
        self.preview_edit.setPlainText(f"Running {entry.key}…")
        self.executionStarted.emit(entry.key)
        worker.completed.connect(lambda result, w=worker, e=entry: self._worker_finished(w, e, True, result))
        worker.failed.connect(lambda error, w=worker, e=entry: self._worker_finished(w, e, False, error))
        worker.start()

    def _worker_finished(
        self,
        worker: OperationExecutionWorker,
        entry: UnifiedOperationEntry,
        ok: bool,
        value: Any,
    ) -> None:
        self._workers.discard(worker)
        worker.deleteLater()
        if entry.domain == "unreal" and isinstance(value, tuple) and len(value) == 3:
            label, unreal_ok, result = value
            ok = bool(unreal_ok)
            value = {"label": label, "ok": ok, "result": result}
        rendered = value if isinstance(value, str) else json.dumps(value, indent=2, default=str)
        self.preview_edit.setPlainText(("Completed\n\n" if ok else "Failed\n\n") + rendered)
        self._preview_fingerprint = ""
        self._update_run_button(entry)
        self._validate_current_arguments()
        self.executionFinished.emit(entry.key, ok)
