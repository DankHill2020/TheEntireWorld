"""Build reusable implementation contracts and action templates for capability gaps."""
from __future__ import annotations

from pathlib import Path
from typing import Any


def _qt_runner_contract():
    expected_code_dependencies = ["Qt pattern scan", "operation catalog scan", "existing execution-service dispatch path"]
    expected_code_payload = {
        "expected_files": [
            {
                "path": "tech_connector/ui/operation_runner_panel.py",
                "purpose": "Reusable PySide panel for browsing registered operations, editing JSON args, and non-blocking run/queue dispatch.",
            },
            {
                "path": "tech_connector/app/main_window_ui.py or app tab composition module",
                "purpose": "Add OperationRunnerPanel to the app/tab layout without duplicating existing workflow UI.",
            },
            {
                "path": "tech_connector/examples/tests/test_operation_runner_panel.py",
                "purpose": "Focused tests for catalog loading, JSON template generation, and worker payload creation.",
            },
        ],
        "expected_imports": [
            "PySide6.QtCore.QThread, Signal, Qt",
            "PySide6.QtWidgets.QWidget, QComboBox, QLineEdit, QPushButton, QPlainTextEdit, QTableWidget, QTableWidgetItem",
            "tech_connector.services.unreal.unreal_operation_service.operation_catalog",
            "tech_connector.services.unreal.unreal_operation_service.unreal_operation_payload",
            "tech_connector.game_engine.integration.dcc_operation_service.dcc_operation_registry",
            "tech_connector.router.command_router.CommandRouter",
        ],
        "expected_classes": [
            {"name": "OperationRow", "kind": "dataclass", "fields": ["host", "key", "label", "function", "required", "optional", "mutates_project"]},
            {"name": "OperationBackend", "kind": "service adapter", "methods": ["run_operation(host, operation_key, params)"]},
            {"name": "OperationRunWorker", "kind": "QThread", "signals": ["progress = Signal(str)", "finished = Signal(bool, object)"], "methods": ["__init__(host, operation_key, args_json)", "run()"]},
            {"name": "OperationRunnerPanel", "kind": "QWidget", "methods": ["__init__()", "refresh_catalog()", "populate_args_template()", "run_selected_operation()", "_on_finished()", "_set_rows()", "_selected_row()"]},
        ],
        "method_contracts": [
            {"method": "OperationRow.from_unreal", "inputs": ["operation catalog item"], "side_effects": [], "errors": ["missing key/function metadata"], "returns_or_emits": ["OperationRow"]},
            {"method": "OperationRow.from_dcc", "inputs": ["host", "DCC operation registry item"], "side_effects": [], "errors": ["missing function metadata"], "returns_or_emits": ["OperationRow"]},
            {"method": "OperationBackend.run_operation", "inputs": ["host", "operation_key", "params"], "side_effects": ["calls CommandRouter backend or injected fake"], "errors": ["unknown_host", "backend_exception"], "returns_or_emits": ["structured result with label/ok/result"]},
            {"method": "OperationRunnerPanel.refresh_catalog", "inputs": ["Unreal catalog", "DCC registries"], "side_effects": ["replaces operation table rows", "refreshes argument template for selection"], "errors": ["catalog import unavailable"], "returns_or_emits": ["row count", "error text"]},
            {"method": "OperationRunnerPanel.populate_args_template", "inputs": ["selected OperationRow"], "side_effects": ["writes formatted JSON to args editor"], "errors": ["operation_not_selected"], "returns_or_emits": ["JSON argument template"]},
            {"method": "OperationRunnerPanel.run_selected_operation", "inputs": ["selected OperationRow", "JSON editor text"], "side_effects": ["validates JSON", "starts OperationRunWorker", "disables Run button"], "errors": ["invalid_json", "operation_not_selected", "worker_already_running"], "returns_or_emits": ["progress message"]},
            {"method": "OperationRunWorker.run", "inputs": ["host", "operation_key", "args_json"], "side_effects": ["builds queued payload only", "does not touch UI widgets"], "errors": ["invalid_json", "operation_not_registered"], "returns_or_emits": ["progress", "finished"]},
        ],
        "representative_code": (
            "@dataclass(frozen=True)\n"
            "class OperationRow:\n"
            "    host: str\n"
            "    key: str\n"
            "    label: str\n"
            "    function: str\n"
            "    required: tuple[str, ...] = ()\n"
            "    optional: tuple[str, ...] = ()\n"
            "    mutates_project: bool = False\n\n"
            "    @classmethod\n"
            "    def from_unreal(cls, item: dict[str, Any]) -> 'OperationRow':\n"
            "        return cls('unreal', item['key'], item.get('label', item['key']), item.get('function', ''), tuple(item.get('required') or item.get('required_args') or ()), tuple((item.get('optional') or item.get('optional_args') or {}).keys() if isinstance(item.get('optional') or item.get('optional_args'), dict) else item.get('optional') or item.get('optional_args') or ()), bool(item.get('mutates_project')))\n\n"
            "    @classmethod\n"
            "    def from_dcc(cls, host: str, item: Any) -> 'OperationRow':\n"
            "        required = getattr(item, 'required', getattr(item, 'required_args', ()))\n"
            "        optional = getattr(item, 'optional', getattr(item, 'optional_args', ()))\n"
            "        optional_names = tuple(optional.keys()) if isinstance(optional, dict) else tuple(optional)\n"
            "        return cls(host, item.key, item.label, item.function, tuple(required), optional_names, bool(item.mutates_project))\n\n"
            "class OperationBackend:\n"
            "    def __init__(self, router: Any | None = None):\n"
            "        self.router = router or CommandRouter()\n\n"
            "    def run_operation(self, host: str, operation_key: str, params: dict[str, Any]) -> dict[str, Any]:\n"
            "        try:\n"
            "            if host == 'unreal':\n"
            "                label, ok, result = self.router.execute_unreal_operation(operation_key, params)\n"
            "            elif host in {'maya', 'blender', 'houdini', 'motionbuilder', 'substance_painter', 'unity'} and hasattr(self.router, 'execute_registered_dcc_operation'):\n"
            "                label, ok, result = self.router.execute_registered_dcc_operation(host, operation_key, params)\n"
            "            elif host in {'maya', 'blender', 'houdini', 'motionbuilder', 'substance_painter', 'unity'}:\n"
            "                return {'ok': False, 'error': 'backend_adapter_required', 'host': host, 'operation': operation_key, 'params': params}\n"
            "            else:\n"
            "                return {'ok': False, 'error': 'unknown_host', 'host': host, 'operation': operation_key}\n"
            "            return {'ok': bool(ok), 'label': label, 'result': result, 'host': host, 'operation': operation_key}\n"
            "        except Exception as exc:\n"
            "            return {'ok': False, 'error': 'backend_exception', 'detail': str(exc), 'host': host, 'operation': operation_key}\n\n"
            "class OperationRunWorker(QThread):\n"
            "    progress = Signal(str)\n"
            "    finished = Signal(bool, object)\n\n"
            "    def __init__(self, host: str = '', operation_key: str = '', args_json: str = '', backend: OperationBackend | None = None):\n"
            "        super().__init__()\n"
            "        self.progress = Signal(str)\n"
            "        self.finished = Signal(bool, object)\n"
            "        self.host = host\n"
            "        self.operation_key = operation_key\n"
            "        self.args_json = args_json\n\n"
            "        self.backend = backend or OperationBackend()\n\n"
            "    def run(self):\n"
            "        try:\n"
            "            params = json.loads(self.args_json or '{}')\n"
            "        except json.JSONDecodeError as exc:\n"
            "            self.finished.emit(False, {'error': 'invalid_json', 'detail': str(exc)})\n"
            "            return\n"
            "        self.progress.emit(f'Preparing {self.host}:{self.operation_key}')\n"
            "        if self.host == 'unreal':\n"
            "            payload = unreal_operation_payload(self.operation_key, params)\n"
            "            params = payload['kwargs']\n"
            "        elif self.operation_key not in dcc_operation_registry(self.host):\n"
            "            self.finished.emit(False, {'error': 'operation_not_registered'})\n"
            "            return\n"
            "        result = self.backend.run_operation(self.host, self.operation_key, params)\n"
            "        self.finished.emit(bool(result.get('ok')), result)\n\n"
            "class OperationRunnerPanel(QWidget):\n"
            "    def __init__(self, backend: OperationBackend | None = None):\n"
            "        super().__init__()\n"
            "        self.backend = backend or OperationBackend()\n"
            "        self._rows: list[OperationRow] = []\n"
            "        self.selected_index = 0\n"
            "        self.args_editor = _PlainTextBuffer()\n"
            "        self.result_editor = _PlainTextBuffer()\n"
            "        self.run_button = _ButtonState()\n"
            "        self.worker = None\n"
            "        self.refresh_catalog()\n\n"
            "    def refresh_catalog(self):\n"
            "        rows = [OperationRow.from_unreal(item) for item in operation_catalog()]\n"
            "        for host in ('blender', 'maya'):\n"
            "            rows.extend(OperationRow.from_dcc(host, item) for item in dcc_operation_registry(host).values())\n"
            "        self._set_rows(rows)\n\n"
            "    def _set_rows(self, rows: list[OperationRow]):\n"
            "        self._rows = list(rows)\n"
            "        self.selected_index = 0 if self._rows else -1\n"
            "        if self._rows:\n"
            "            self.populate_args_template()\n"
            "        return len(self._rows)\n\n"
            "    def _selected_row(self) -> OperationRow:\n"
            "        if self.selected_index < 0 or self.selected_index >= len(self._rows):\n"
            "            raise ValueError('operation_not_selected')\n"
            "        return self._rows[self.selected_index]\n\n"
            "    def populate_args_template(self):\n"
            "        row = self._selected_row()\n"
            "        template = {name: '' for name in (*row.required, *row.optional)}\n"
            "        self.args_editor.setPlainText(json.dumps(template, indent=2))\n"
            "        return template\n\n"
            "    def run_selected_operation(self):\n"
            "        row = self._selected_row()\n"
            "        self.run_button.setEnabled(False)\n"
            "        self.worker = OperationRunWorker(row.host, row.key, self.args_editor.toPlainText(), self.backend)\n"
            "        self.worker.progress.connect(self.result_editor.appendPlainText)\n"
            "        self.worker.finished.connect(self._on_finished)\n"
            "        self.worker.start()\n\n"
            "    def _on_finished(self, ok: bool, payload: object):\n"
            "        self.run_button.setEnabled(True)\n"
            "        self.result_editor.setPlainText(json.dumps({'ok': ok, 'result': payload}, indent=2, default=str))\n\n"
            "class _PlainTextBuffer:\n"
            "    def __init__(self):\n"
            "        self.text = ''\n"
            "    def setPlainText(self, text: str):\n"
            "        self.text = text\n"
            "    def appendPlainText(self, text: str):\n"
            "        self.text = f'{self.text}\\n{text}'.strip()\n"
            "    def toPlainText(self) -> str:\n"
            "        return self.text\n\n"
            "class _ButtonState:\n"
            "    def __init__(self):\n"
            "        self.enabled = True\n"
            "    def setEnabled(self, enabled: bool):\n"
            "        self.enabled = bool(enabled)"
        ),
        "integration_points": [
            "Return a standalone OperationRunnerPanel that can be embedded in any host window; only register it in an app tab/menu when the prompt explicitly asks for persistent integration.",
            "Route actual execution through existing DCC/Unreal execution services after payload preview is valid.",
            "Keep UI responsive by disabling Run button while OperationRunWorker is active and appending progress/results via signals.",
        ],
        "repo_grounding": [
            {"purpose": "Qt style source", "source": "code.search_project result matching QWidget/QThread/QPlainTextEdit"},
            {"purpose": "Unreal operation catalog source", "source": "tech_connector.services.unreal.unreal_operation_service.operation_catalog"},
            {"purpose": "DCC registry source", "source": "tech_connector.game_engine.integration.dcc_operation_service.dcc_operation_registry"},
        ],
        "pre_patch_review": [
            "All referenced imports exist or the patch adds a guarded fallback.",
            "The UI constructs real Qt widgets for search, host filtering, operation selection, argument editing, progress, and result display.",
            "No UI widget is mutated directly from OperationRunWorker.run.",
            "Run button is disabled during active worker execution and re-enabled on finished/error.",
            "Invalid JSON and missing operation selection produce visible errors.",
            "Tests assert catalog loading, JSON template generation, and queued payload creation.",
        ],
        "acceptance_tests": [
            {"name": "loads_unreal_and_dcc_catalog_rows", "asserts": ["operation_catalog called", "dcc_operation_registry called for blender and maya", "rows include host/key/function"]},
            {"name": "builds_json_template_from_selected_operation", "asserts": ["required and optional args are present", "template is valid JSON"]},
            {"name": "invalid_json_does_not_start_host_execution", "asserts": ["finished emits ok=False", "error is invalid_json"]},
            {"name": "unreal_operation_calls_backend_adapter", "asserts": ["unreal_operation_payload validates selected key and params", "CommandRouter.execute_unreal_operation is called through OperationBackend", "result status is backend_called in disposable test"]},
            {"name": "worker_does_not_block_or_touch_widgets", "asserts": ["execution path is in QThread", "UI updates happen through signals"]},
        ],
        "quality_gates": [
            {"gate": "syntax", "tool": "python -m py_compile", "pass_condition": "all changed Python files compile"},
            {"gate": "import", "tool": "focused import test", "pass_condition": "new panel imports with PySide available or cleanly skipped in headless tests"},
            {"gate": "contract", "tool": "unit tests", "pass_condition": "method contracts are covered by focused assertions"},
            {"gate": "ui_threading", "tool": "static review plus unit test", "pass_condition": "worker never mutates QWidget instances directly"},
            {"gate": "dispatch_safety", "tool": "unit tests", "pass_condition": "run operation builds/queues payload and reports host disconnection rather than blocking UI"},
        ],
        "quality_bar": {
            "target_level": "first_try_usable_integrated_tool",
            "current_level": "functional_generated_ui_smoke_validated",
            "confidence": "medium",
            "proven": [
                "Generated artifact constructs a real QWidget layout with QComboBox host filtering, QLineEdit search, QTableWidget operation selection, QPlainTextEdit JSON arguments, QPushButton execution, and progress/result output.",
                "Generated artifact has explicit imports for the real Unreal operation catalog, DCC registry, and CommandRouter.",
                "UI flow is decomposed as panel -> worker -> backend -> CommandRouter.",
                "Disposable validation can import the generated module, instantiate the panel, build JSON templates, run Unreal and DCC operations through backend adapters, and report invalid JSON.",
                "Worker contract avoids direct widget mutation and reports results through progress/finished signals.",
            ],
            "not_yet_proven": [
                "The disposable UI uses headless stand-ins when PySide6 is unavailable, so real rendered QTableWidget visuals are not live-validated in that runtime.",
                "Host-window embedding is intentionally not performed unless the prompt asks to install the panel into a specific app shell.",
                "Real host availability/error states need to be exercised against connected Unreal/Maya/Blender sessions before claiming direct execution confidence.",
            ],
            "promotion_requirements": [
                "Run focused Qt tests in a PySide-capable runtime using qtbot or equivalent interaction helpers.",
                "Run backend adapter tests against fake bridges and at least one live connected host smoke test.",
                "Capture readback evidence: selected operation, payload, backend call, result/error text, and host status handling.",
            ],
            "blocks_first_try_claim": True,
        },
        "implementation_risks": [
            {"risk": "PySide may not be installed in headless test runtime", "mitigation": "guard UI tests with import skip while keeping payload/service tests deterministic"},
            {"risk": "operation_catalog return shape may differ from expected dict keys", "mitigation": "normalize through OperationRow.from_unreal with defaults and focused catalog fixture"},
            {"risk": "real execution path may require host status checks", "mitigation": "queue/preview payload first and defer direct host execution to existing execution service"},
        ],
        "readback_plan": [
            "Import OperationRunnerPanel or skip with explicit PySide unavailable reason.",
            "Instantiate panel with mocked operation catalogs.",
            "Select one Unreal operation and verify JSON template/result payload.",
            "Run worker with invalid JSON and verify structured error.",
            "Verify no direct host execution is attempted from the UI thread.",
        ],
    }
    expected_code_payload["representative_code"] = (
        "@dataclass(frozen=True)\n"
        "class OperationRow:\n"
        "    host: str\n"
        "    key: str\n"
        "    label: str\n"
        "    function: str\n"
        "    required: tuple[str, ...] = ()\n"
        "    optional: tuple[str, ...] = ()\n"
        "    mutates_project: bool = False\n\n"
        "    @classmethod\n"
        "    def from_unreal(cls, item: dict[str, Any]) -> 'OperationRow':\n"
        "        optional = item.get('optional') or item.get('optional_args') or ()\n"
        "        optional_names = tuple(optional.keys()) if isinstance(optional, dict) else tuple(optional)\n"
        "        return cls('unreal', item['key'], item.get('label', item['key']), item.get('function', ''), tuple(item.get('required') or item.get('required_args') or ()), optional_names, bool(item.get('mutates_project')))\n\n"
        "    @classmethod\n"
        "    def from_dcc(cls, host: str, item: Any) -> 'OperationRow':\n"
        "        required = getattr(item, 'required', getattr(item, 'required_args', ()))\n"
        "        optional = getattr(item, 'optional', getattr(item, 'optional_args', ()))\n"
        "        optional_names = tuple(optional.keys()) if isinstance(optional, dict) else tuple(optional)\n"
        "        return cls(host, item.key, item.label, item.function, tuple(required), optional_names, bool(item.mutates_project))\n\n"
        "class OperationBackend:\n"
        "    def __init__(self, router: Any | None = None):\n"
        "        self.router = router or CommandRouter()\n\n"
        "    def run_operation(self, host: str, operation_key: str, params: dict[str, Any]) -> dict[str, Any]:\n"
        "        try:\n"
        "            if host == 'unreal':\n"
        "                label, ok, result = self.router.execute_unreal_operation(operation_key, params)\n"
        "            elif host in {'maya', 'blender', 'houdini', 'motionbuilder', 'substance_painter', 'unity'} and hasattr(self.router, 'execute_registered_dcc_operation'):\n"
        "                label, ok, result = self.router.execute_registered_dcc_operation(host, operation_key, params)\n"
        "            elif host in {'maya', 'blender', 'houdini', 'motionbuilder', 'substance_painter', 'unity'}:\n"
        "                return {'ok': False, 'error': 'backend_adapter_required', 'host': host, 'operation': operation_key, 'params': params}\n"
        "            else:\n"
        "                return {'ok': False, 'error': 'unknown_host', 'host': host, 'operation': operation_key}\n"
        "            return {'ok': bool(ok), 'label': label, 'result': result, 'host': host, 'operation': operation_key}\n"
        "        except Exception as exc:\n"
        "            return {'ok': False, 'error': 'backend_exception', 'detail': str(exc), 'host': host, 'operation': operation_key}\n\n"
        "class OperationRunWorker(QThread):\n"
        "    progress = Signal(str)\n"
        "    finished = Signal(bool, object)\n\n"
        "    def __init__(self, host: str = '', operation_key: str = '', args_json: str = '', backend: OperationBackend | None = None):\n"
        "        super().__init__()\n"
        "        self.host = host\n"
        "        self.operation_key = operation_key\n"
        "        self.args_json = args_json\n"
        "        self.backend = backend or OperationBackend()\n\n"
        "    def run(self):\n"
        "        try:\n"
        "            params = json.loads(self.args_json or '{}')\n"
        "        except json.JSONDecodeError as exc:\n"
        "            self.finished.emit(False, {'error': 'invalid_json', 'detail': str(exc)})\n"
        "            return\n"
        "        self.progress.emit(f'Preparing {self.host}:{self.operation_key}')\n"
        "        if self.host == 'unreal':\n"
        "            payload = unreal_operation_payload(self.operation_key, params)\n"
        "            params = payload['kwargs']\n"
        "        elif self.operation_key not in dcc_operation_registry(self.host):\n"
        "            self.finished.emit(False, {'error': 'operation_not_registered'})\n"
        "            return\n"
        "        result = self.backend.run_operation(self.host, self.operation_key, params)\n"
        "        self.finished.emit(bool(result.get('ok')), result)\n\n"
        "class OperationRunnerPanel(QWidget):\n"
        "    def __init__(self, backend: OperationBackend | None = None):\n"
        "        super().__init__()\n"
        "        self.backend = backend or OperationBackend()\n"
        "        self._all_rows: list[OperationRow] = []\n"
        "        self._visible_rows: list[OperationRow] = []\n"
        "        self.worker = None\n"
        "        self.host_filter = QComboBox()\n"
        "        self.host_filter.addItems(['all', 'unreal', 'blender', 'maya'])\n"
        "        self.search_edit = QLineEdit()\n"
        "        self.search_edit.setPlaceholderText('Search operations, labels, functions, args')\n"
        "        self.operation_table = QTableWidget(0, 6)\n"
        "        self.operation_table.setHorizontalHeaderLabels(['Host', 'Operation', 'Label', 'Function', 'Required', 'Mutates'])\n"
        "        self.operation_table.setSelectionBehavior(QTableWidget.SelectRows)\n"
        "        self.operation_table.setSelectionMode(QTableWidget.SingleSelection)\n"
        "        self.args_editor = QPlainTextEdit()\n"
        "        self.args_editor.setPlaceholderText('JSON arguments for the selected operation')\n"
        "        self.run_button = QPushButton('Run / Queue')\n"
        "        self.progress_label = QLabel('Ready')\n"
        "        self.result_editor = QPlainTextEdit()\n"
        "        self.result_editor.setReadOnly(True)\n"
        "        self._build_layout()\n"
        "        self.host_filter.currentTextChanged.connect(self.apply_filters)\n"
        "        self.search_edit.textChanged.connect(self.apply_filters)\n"
        "        self.operation_table.itemSelectionChanged.connect(self.populate_args_template)\n"
        "        self.run_button.clicked.connect(self.run_selected_operation)\n"
        "        self.refresh_catalog()\n\n"
        "    def _build_layout(self):\n"
        "        filters = QHBoxLayout()\n"
        "        filters.addWidget(QLabel('Host'))\n"
        "        filters.addWidget(self.host_filter)\n"
        "        filters.addWidget(QLabel('Search'))\n"
        "        filters.addWidget(self.search_edit, 1)\n"
        "        layout = QVBoxLayout(self)\n"
        "        layout.addLayout(filters)\n"
        "        layout.addWidget(self.operation_table, 2)\n"
        "        layout.addWidget(QLabel('Arguments'))\n"
        "        layout.addWidget(self.args_editor, 1)\n"
        "        layout.addWidget(self.run_button)\n"
        "        layout.addWidget(self.progress_label)\n"
        "        layout.addWidget(self.result_editor, 1)\n\n"
        "    def refresh_catalog(self):\n"
        "        rows = [OperationRow.from_unreal(item) for item in operation_catalog()]\n"
        "        for host in ('blender', 'maya'):\n"
        "            rows.extend(OperationRow.from_dcc(host, item) for item in dcc_operation_registry(host).values())\n"
        "        self._all_rows = rows\n"
        "        self.apply_filters()\n"
        "        return len(rows)\n\n"
        "    def apply_filters(self, *_):\n"
        "        host = self.host_filter.currentText() if hasattr(self.host_filter, 'currentText') else 'all'\n"
        "        query = self.search_edit.text().strip().lower() if hasattr(self.search_edit, 'text') else ''\n"
        "        visible = []\n"
        "        for row in self._all_rows:\n"
        "            haystack = ' '.join([row.host, row.key, row.label, row.function, ' '.join(row.required), ' '.join(row.optional)]).lower()\n"
        "            if host != 'all' and row.host != host:\n"
        "                continue\n"
        "            if query and query not in haystack:\n"
        "                continue\n"
        "            visible.append(row)\n"
        "        self._set_rows(visible)\n"
        "        return len(visible)\n\n"
        "    def _set_rows(self, rows: list[OperationRow]):\n"
        "        self._visible_rows = list(rows)\n"
        "        self.operation_table.setRowCount(len(self._visible_rows))\n"
        "        for index, row in enumerate(self._visible_rows):\n"
        "            values = [row.host, row.key, row.label, row.function, ', '.join(row.required), 'yes' if row.mutates_project else 'no']\n"
        "            for column, value in enumerate(values):\n"
        "                item = QTableWidgetItem(value)\n"
        "                item.setData(Qt.UserRole, row)\n"
        "                self.operation_table.setItem(index, column, item)\n"
        "        if self._visible_rows:\n"
        "            self.operation_table.selectRow(0)\n"
        "            self.populate_args_template()\n"
        "        else:\n"
        "            self.args_editor.setPlainText('{}')\n"
        "        return len(self._visible_rows)\n\n"
        "    def _selected_row(self) -> OperationRow:\n"
        "        index = self.operation_table.currentRow()\n"
        "        if index < 0 or index >= len(self._visible_rows):\n"
        "            raise ValueError('operation_not_selected')\n"
        "        return self._visible_rows[index]\n\n"
        "    def populate_args_template(self):\n"
        "        row = self._selected_row()\n"
        "        template = {name: '' for name in (*row.required, *row.optional)}\n"
        "        self.args_editor.setPlainText(json.dumps(template, indent=2))\n"
        "        return template\n\n"
        "    def run_selected_operation(self):\n"
        "        try:\n"
        "            row = self._selected_row()\n"
        "        except ValueError as exc:\n"
        "            self._on_finished(False, {'error': str(exc)})\n"
        "            return\n"
        "        self.run_button.setEnabled(False)\n"
        "        self.progress_label.setText(f'Queued {row.host}:{row.key}')\n"
        "        self.worker = OperationRunWorker(row.host, row.key, self.args_editor.toPlainText(), self.backend)\n"
        "        self.worker.progress.connect(self.progress_label.setText)\n"
        "        self.worker.finished.connect(self._on_finished)\n"
        "        self.worker.start()\n\n"
        "    def _on_finished(self, ok: bool, payload: object):\n"
        "        self.run_button.setEnabled(True)\n"
        "        self.progress_label.setText('Complete' if ok else 'Failed')\n"
        "        self.result_editor.setPlainText(json.dumps({'ok': ok, 'result': payload}, indent=2, default=str))\n"
    )
    return expected_code_dependencies, expected_code_payload


def _rollback_journal_contract():
    expected_code_dependencies = ["project edit transaction scan", "existing write/apply boundaries", "focused rollback recovery tests"]
    expected_code_payload = {
        "expected_files": [
            {"path": "tech_connector/services/project_edit_transaction_service.py", "purpose": "Integrate journal creation, snapshots, and rollback into multi-file edit transactions."},
            {"path": "tech_connector/services/project_edit_rollback_journal_service.py", "purpose": "Typed rollback journal records and recovery helpers."},
            {"path": "tech_connector/examples/tests/test_project_edit_rollback_journal_service.py", "purpose": "Regression coverage for failed write recovery and multi-file rollback."},
        ],
        "expected_imports": ["dataclasses.dataclass", "pathlib.Path", "json", "time", "typing.Any"],
        "expected_classes": [
            {"name": "RollbackJournalEntry", "kind": "dataclass", "fields": ["path", "before_hash", "after_hash", "backup_path", "operation", "timestamp"]},
            {"name": "ProjectEditRollbackJournal", "kind": "service", "methods": ["begin()", "snapshot_file(path)", "record_change(path)", "rollback()", "finalize()"]},
        ],
        "method_contracts": [
            {"method": "ProjectEditRollbackJournal.begin", "inputs": ["transaction id", "project root"], "side_effects": ["creates journal directory", "opens manifest"], "errors": ["journal_path_unwritable"], "returns_or_emits": ["journal id"]},
            {"method": "ProjectEditRollbackJournal.snapshot_file", "inputs": ["Path"], "side_effects": ["copies before image", "records before hash"], "errors": ["path_outside_project", "file_missing"], "returns_or_emits": ["RollbackJournalEntry"]},
            {"method": "ProjectEditRollbackJournal.record_change", "inputs": ["Path"], "side_effects": ["stores after hash", "updates manifest"], "errors": ["snapshot_missing"], "returns_or_emits": ["updated entry"]},
            {"method": "ProjectEditRollbackJournal.rollback", "inputs": ["journal entries"], "side_effects": ["restores backups", "removes newly-created files when safe"], "errors": ["hash_mismatch", "restore_failed"], "returns_or_emits": ["rollback evidence"]},
            {"method": "ProjectEditRollbackJournal.finalize", "inputs": ["validation result"], "side_effects": ["marks journal committed or retained-for-debug"], "errors": [], "returns_or_emits": ["final journal status"]},
        ],
        "representative_code": (
            "@dataclass(frozen=True)\n"
            "class RollbackJournalEntry:\n"
            "    path: str\n"
            "    before_hash: str\n"
            "    after_hash: str = ''\n"
            "    backup_path: str = ''\n\n"
            "class ProjectEditRollbackJournal:\n"
            "    def __init__(self, project_root: Path, journal_root: Path):\n"
            "        self.project_root = project_root.resolve()\n"
            "        self.journal_root = journal_root\n"
            "        self.entries: dict[Path, RollbackJournalEntry] = {}\n\n"
            "    def snapshot_file(self, path: Path) -> RollbackJournalEntry:\n"
            "        target = path.resolve()\n"
            "        if self.project_root not in target.parents and target != self.project_root:\n"
            "            raise ValueError('path_outside_project')\n"
            "        before_hash = _sha256(target) if target.exists() else ''\n"
            "        backup_path = self._backup_path_for(target)\n"
            "        if target.exists():\n"
            "            backup_path.parent.mkdir(parents=True, exist_ok=True)\n"
            "            shutil.copy2(target, backup_path)\n"
            "        entry = RollbackJournalEntry(str(target), before_hash, backup_path=str(backup_path))\n"
            "        self.entries[target] = entry\n"
            "        self._write_manifest()\n"
            "        return entry\n\n"
            "    def record_change(self, path: Path) -> None:\n"
            "        target = path.resolve()\n"
            "        entry = self.entries[target]\n"
            "        self.entries[target] = replace(entry, after_hash=_sha256(target) if target.exists() else '')\n"
            "        self._write_manifest()\n\n"
            "    def rollback(self) -> dict[str, Any]:\n"
            "        restored = []\n"
            "        for target, entry in reversed(self.entries.items()):\n"
            "            if entry.backup_path and Path(entry.backup_path).exists():\n"
            "                shutil.copy2(entry.backup_path, target)\n"
            "            elif target.exists():\n"
            "                target.unlink()\n"
            "            restored.append(str(target))\n"
            "        return {'status': 'rolled_back', 'restored': restored}"
        ),
        "integration_points": [
            "Wrap multi-file project edits before first write.",
            "Record backup paths and hashes before mutation.",
            "On failed write/test validation, restore files from journal and report rollback evidence.",
        ],
        "repo_grounding": [
            {"purpose": "Edit transaction boundary", "source": "code.inspect_symbols result for apply_patch/project edit services"},
            {"purpose": "Existing result shape", "source": "neighboring service functions returning structured dict status"},
            {"purpose": "Test style", "source": "focused unittest modules under tech_connector/examples/tests"},
        ],
        "pre_patch_review": [
            "Every mutated path is resolved under the active project root before snapshot or restore.",
            "Existing files are copied before first write; newly-created files can be removed on rollback.",
            "Manifest writes are deterministic JSON and include before/after hashes.",
            "Rollback returns explicit restored paths and failures.",
            "Tests simulate a failed second write and verify the first file is restored.",
        ],
        "acceptance_tests": [
            {"name": "snapshots_existing_file_before_write", "asserts": ["backup exists", "before hash matches original"]},
            {"name": "rolls_back_after_failed_second_write", "asserts": ["first file restored", "new file removed or marked", "failure evidence returned"]},
            {"name": "rejects_paths_outside_project", "asserts": ["ValueError path_outside_project", "no backup written"]},
            {"name": "manifest_is_deterministic_json", "asserts": ["entries include path/before_hash/after_hash/backup_path", "stable ordering"]},
        ],
        "quality_gates": [
            {"gate": "syntax", "tool": "python -m py_compile", "pass_condition": "rollback journal service and transaction integration compile"},
            {"gate": "path_safety", "tool": "unit tests", "pass_condition": "outside-root paths are rejected before filesystem mutation"},
            {"gate": "rollback_integrity", "tool": "unit tests", "pass_condition": "hashes and restored file contents match pre-write state"},
            {"gate": "transaction_integration", "tool": "focused service tests", "pass_condition": "failed write invokes rollback and reports evidence"},
        ],
        "implementation_risks": [
            {"risk": "existing edit service may not have a single transaction boundary", "mitigation": "wrap the narrowest common apply/write function discovered by code.inspect_symbols"},
            {"risk": "newly-created files need different rollback semantics than modified files", "mitigation": "record missing before_hash and remove only paths created inside project root"},
        ],
        "readback_plan": [
            "Create a temporary project root fixture.",
            "Snapshot, mutate, and record one existing file.",
            "Simulate a later failed write.",
            "Run rollback and compare restored contents and hashes.",
            "Inspect journal manifest for deterministic recovery evidence.",
        ],
    }
    return expected_code_dependencies, expected_code_payload


def _router_evidence_contract():
    expected_code_dependencies = ["prompt router scan", "evidence ranking scan", "deterministic fuzz fixture contract"]
    expected_code_payload = {
        "expected_files": [
            {"path": "tech_connector/services/prompt/prompt_route_service.py", "purpose": "Emit deterministic route evidence and ambiguity metadata."},
            {"path": "tech_connector/services/reasoning/evidence_ranking_service.py", "purpose": "Return structured attribution paths for target ranking."},
            {"path": "tech_connector/examples/tests/fixtures/prompt_route_fuzz_cases.json", "purpose": "Deterministic fuzz regression corpus."},
            {"path": "tech_connector/examples/tests/test_prompt_route_fuzz_corpus.py", "purpose": "Stable regression tests for fuzzy prompt routing."},
        ],
        "expected_imports": ["dataclasses.dataclass", "json", "typing.Any"],
        "expected_classes": [
            {"name": "RouteEvidence", "kind": "dataclass", "fields": ["route", "score", "signals", "ambiguity"]},
            {"name": "AttributionPath", "kind": "dataclass", "fields": ["type", "source", "query_fragment", "evidence", "weight"]},
            {"name": "PromptRouteFuzzCase", "kind": "fixture schema", "fields": ["seed", "mutation", "expected_route", "expected_signals"]},
        ],
        "method_contracts": [
            {"method": "load_prompt_route_fuzz_cases", "inputs": ["fixture path"], "side_effects": [], "errors": ["invalid_fixture_schema"], "returns_or_emits": ["PromptRouteFuzzCase list"]},
            {"method": "route_with_evidence", "inputs": ["prompt text"], "side_effects": [], "errors": ["empty_prompt"], "returns_or_emits": ["RouteEvidence"]},
            {"method": "rank_target_with_attributions", "inputs": ["query", "candidate targets", "active context"], "side_effects": [], "errors": [], "returns_or_emits": ["ranked targets with AttributionPath list"]},
            {"method": "test_fuzz_corpus_routes", "inputs": ["deterministic fixture corpus"], "side_effects": [], "errors": ["route mismatch", "missing required evidence signal"], "returns_or_emits": ["stable regression result"]},
        ],
        "representative_code": (
            "@dataclass(frozen=True)\n"
            "class RouteEvidence:\n"
            "    route: str\n"
            "    score: float\n"
            "    signals: dict[str, Any]\n"
            "    ambiguity: dict[str, Any]\n\n"
            "@dataclass(frozen=True)\n"
            "class AttributionPath:\n"
            "    type: str\n"
            "    source: str\n"
            "    query_fragment: str\n"
            "    evidence: str\n"
            "    weight: float\n\n"
            "@dataclass(frozen=True)\n"
            "class PromptRouteFuzzCase:\n"
            "    seed: str\n"
            "    mutation: str\n"
            "    expected_route: str\n"
            "    expected_signals: tuple[str, ...]\n\n"
            "def route_with_evidence(prompt: str) -> RouteEvidence:\n"
            "    signals = collect_route_signals(prompt)\n"
            "    evidence = rank_route_candidates(signals)\n"
            "    return RouteEvidence(route=evidence.route, score=evidence.score, signals=signals, ambiguity=evidence.ambiguity)\n\n"
            "def load_prompt_route_fuzz_cases(path: Path) -> list[PromptRouteFuzzCase]:\n"
            "    raw_cases = json.loads(path.read_text(encoding='utf-8'))\n"
            "    return [PromptRouteFuzzCase(**item) for item in raw_cases]\n\n"
            "def rank_target_with_attributions(query: str, candidates: list[Any], context: dict[str, Any]) -> list[Any]:\n"
            "    ranked = []\n"
            "    for candidate in candidates:\n"
            "        attributions = collect_attribution_paths(query, candidate, context)\n"
            "        ranked.append(with_score(candidate, sum(path.weight for path in attributions), attributions))\n"
            "    return sorted(ranked, key=lambda item: item.score, reverse=True)"
        ),
        "integration_points": [
            "Keep fuzz generation optional; promote reviewed mutations into the deterministic fixture.",
            "Expose top attribution paths in route metadata and compact planner output.",
            "Assert both selected route and defensible evidence in tests.",
        ],
        "repo_grounding": [
            {"purpose": "Router implementation", "source": "tech_connector/services/prompt/prompt_route_service.py"},
            {"purpose": "Ranking implementation", "source": "tech_connector/services/reasoning/evidence_ranking_service.py"},
            {"purpose": "Regression corpus", "source": "tech_connector/examples/tests/fixtures/prompt_route_fuzz_cases.json"},
        ],
        "pre_patch_review": [
            "Ollama/generated fuzzing is optional and never required for normal deterministic tests.",
            "Fixture cases include seed, mutation, expected route, and required evidence signals.",
            "Attribution paths are structured data, not prose-only explanations.",
            "UI/debug renderers consume the same attribution payload used by tests.",
            "Tests assert both selected route and at least one defensible attribution signal.",
        ],
        "acceptance_tests": [
            {"name": "deterministic_fuzz_corpus_routes", "asserts": ["each mutation yields expected route", "no network or Ollama dependency"]},
            {"name": "route_evidence_contains_required_signals", "asserts": ["signals include matched trigger/source", "ambiguity is explicit"]},
            {"name": "target_ranking_returns_attribution_paths", "asserts": ["top target includes semantic/open-tab/cursor paths when available"]},
            {"name": "weak_signals_are_debug_only", "asserts": ["compact UI payload limits top reasons", "full trace remains available"]},
        ],
        "quality_gates": [
            {"gate": "determinism", "tool": "unit tests", "pass_condition": "fixture tests pass repeatedly without model calls"},
            {"gate": "schema", "tool": "fixture validation test", "pass_condition": "all fuzz cases and attribution paths match schema"},
            {"gate": "explainability", "tool": "route/ranking tests", "pass_condition": "selected route/target has at least one defensible attribution"},
            {"gate": "performance", "tool": "timed focused tests", "pass_condition": "corpus route test stays under local timeout budget"},
        ],
        "implementation_risks": [
            {"risk": "attribution payload can become noisy", "mitigation": "store full trace but expose top weighted reasons by default"},
            {"risk": "fuzz generator nondeterminism can poison CI", "mitigation": "keep generator optional and promote reviewed cases into checked-in corpus"},
        ],
        "readback_plan": [
            "Load deterministic fuzz fixture corpus.",
            "Route each mutation and assert expected route plus required evidence signals.",
            "Rank sample blueprint targets and assert structured AttributionPath output.",
            "Render compact trace payload and verify top reasons are bounded.",
        ],
    }
    return expected_code_dependencies, expected_code_payload


def _default_code_contract():
    expected_code_dependencies = ["code.search_project output", "code.inspect_symbols output", "existing service/test conventions"]
    expected_code_payload = {
        "expected_files": [
            {"path": "resolved source module from code.inspect_symbols", "purpose": "Implement the requested behavior in the owning module."},
            {"path": "resolved focused test module from code.inspect_symbols", "purpose": "Prove the requested behavior and edge case."},
        ],
        "expected_imports": ["imports resolved from existing module patterns"],
        "expected_classes": [
            {"name": "ResolvedImplementationUnit", "kind": "function/class/service", "methods": ["inspect current contract", "apply scoped behavior", "return structured result"]},
        ],
        "method_contracts": [
            {"method": "resolved_entrypoint", "inputs": ["requested behavior", "resolved project context"], "side_effects": ["only scoped file changes from patch plan"], "errors": ["missing_target", "ambiguous_contract", "validation_failed"], "returns_or_emits": ["structured result"]},
            {"method": "focused_regression_test", "inputs": ["requested behavior", "edge case"], "side_effects": [], "errors": ["assertion mismatch"], "returns_or_emits": ["deterministic test proof"]},
        ],
        "representative_code": (
            "def requested_behavior_entrypoint(...):\n"
            "    current = inspect_existing_state(...)\n"
            "    result = apply_scoped_change(current, ...)\n"
            "    return validate_and_report(result)"
        ),
        "integration_points": ["Use existing service boundaries and focused tests discovered by code.inspect_symbols."],
        "repo_grounding": [
            {"purpose": "Source ownership", "source": "code.inspect_symbols result for target module"},
            {"purpose": "Call contract", "source": "callers and tests discovered before patching"},
        ],
        "pre_patch_review": [
            "Target file, owner symbol, and focused test file are resolved before writing.",
            "All planned imports are already present nearby or explicitly added.",
            "The representative code has no ellipsis in the final patch plan.",
            "Validation command list is specific enough to run without broad discovery.",
        ],
        "acceptance_tests": [
            {"name": "focused_behavior_regression", "asserts": ["requested behavior succeeds", "main edge case is covered"]},
            {"name": "unchanged_contracts_remain_compatible", "asserts": ["existing callers/tests still pass"]},
        ],
        "quality_gates": [
            {"gate": "syntax", "tool": "python -m py_compile", "pass_condition": "changed Python files compile"},
            {"gate": "focused_tests", "tool": "python -m unittest or project runner", "pass_condition": "focused regression tests pass"},
            {"gate": "patch_scope", "tool": "changed-file review", "pass_condition": "changed files match patch plan"},
        ],
        "quality_bar": {
            "target_level": "first_try_usable_generated_code",
            "current_level": "planned_code_with_pre_patch_validation",
            "confidence": "medium",
            "proven": [
                "Plan includes expected files, imports, classes/method contracts, representative code, and focused acceptance tests.",
                "Generated code must pass code.validate_expected_code before patching.",
                "Patch must be applied and imported in a disposable workspace before it can be marked truly passing.",
            ],
            "not_yet_proven": [
                "No live DCC/editor host smoke has run unless the host bridge is connected.",
                "Real UI rendering is only proven after a PySide/host-capable runtime test.",
            ],
            "promotion_requirements": [
                "Run generated patch validation in a temp workspace.",
                "Run focused tests and host smoke/readback where applicable.",
                "Capture exact output, errors, and rollback instructions.",
            ],
            "blocks_first_try_claim": True,
        },
        "implementation_risks": [
            {"risk": "generic code prompt may still be under-specified", "mitigation": "block patch if target file/symbol/test cannot be resolved"},
        ],
        "readback_plan": [
            "Inspect resolved source and test files.",
            "Apply patch only after imports and owner symbols are known.",
            "Run syntax and focused tests.",
            "Report remaining ambiguity or validation failures with exact paths.",
        ],
    }
    return expected_code_dependencies, expected_code_payload


def _operation_runner_files(expected_code_payload) -> list[dict[str, str]]:
    return [
        {
            "path": "tech_connector/ui/operation_runner_panel.py",
            "content": (
                "from __future__ import annotations\n\n"
                "import json\n"
                "from dataclasses import dataclass\n"
                "from typing import Any\n\n"
                "try:\n"
                "    from PySide6.QtCore import Qt, QThread, Signal\n"
                "    from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget\n"
                "except Exception:\n"
                "    class Qt:\n"
                "        UserRole = 32\n"
                "    class Signal:\n"
                "        def __init__(self, *args):\n"
                "            self.events = []\n"
                "            self.callbacks = []\n"
                "        def emit(self, *args):\n"
                "            self.events.append(args)\n"
                "            for callback in self.callbacks:\n"
                "                callback(*args)\n"
                "        def connect(self, callback):\n"
                "            self.callbacks.append(callback)\n"
                "    class QThread:\n"
                "        def start(self):\n"
                "            self.run()\n"
                "        def wait(self, timeout=0):\n"
                "            return True\n"
                "    class QWidget:\n"
                "        def __init__(self, *args):\n"
                "            self.layout = None\n\n"
                "    class QComboBox:\n"
                "        def __init__(self):\n"
                "            self.items = []\n"
                "            self.index = 0\n"
                "            self.currentTextChanged = Signal(str)\n"
                "        def addItems(self, items):\n"
                "            self.items.extend(items)\n"
                "        def currentText(self):\n"
                "            return self.items[self.index] if self.items else ''\n"
                "        def setCurrentText(self, text):\n"
                "            if text in self.items:\n"
                "                self.index = self.items.index(text)\n"
                "                self.currentTextChanged.emit(text)\n"
                "    class QHBoxLayout:\n"
                "        def __init__(self, *args):\n"
                "            self.children = []\n"
                "        def addWidget(self, widget, *args):\n"
                "            self.children.append(widget)\n"
                "        def addLayout(self, layout, *args):\n"
                "            self.children.append(layout)\n"
                "    class QLabel:\n"
                "        def __init__(self, text=''):\n"
                "            self._text = text\n"
                "        def setText(self, text):\n"
                "            self._text = text\n"
                "        def text(self):\n"
                "            return self._text\n"
                "    class QLineEdit:\n"
                "        def __init__(self):\n"
                "            self._text = ''\n"
                "            self.textChanged = Signal(str)\n"
                "        def setPlaceholderText(self, text):\n"
                "            self.placeholder = text\n"
                "        def setText(self, text):\n"
                "            self._text = text\n"
                "            self.textChanged.emit(text)\n"
                "        def text(self):\n"
                "            return self._text\n"
                "    class QPlainTextEdit:\n"
                "        def __init__(self):\n"
                "            self._text = ''\n"
                "        def setPlaceholderText(self, text):\n"
                "            self.placeholder = text\n"
                "        def setReadOnly(self, value):\n"
                "            self.read_only = bool(value)\n"
                "        def setPlainText(self, text):\n"
                "            self._text = text\n"
                "        def appendPlainText(self, text):\n"
                "            self._text = f'{self._text}\\n{text}'.strip()\n"
                "        def toPlainText(self):\n"
                "            return self._text\n"
                "    class QPushButton:\n"
                "        def __init__(self, text=''):\n"
                "            self.text = text\n"
                "            self.enabled = True\n"
                "            self.clicked = Signal()\n"
                "        def setEnabled(self, enabled):\n"
                "            self.enabled = bool(enabled)\n"
                "        def isEnabled(self):\n"
                "            return self.enabled\n"
                "    class QTableWidget:\n"
                "        SelectRows = 1\n"
                "        SingleSelection = 1\n"
                "        def __init__(self, rows=0, columns=0):\n"
                "            self.rows = rows\n"
                "            self.columns = columns\n"
                "            self.items = {}\n"
                "            self.current_row = -1\n"
                "            self.itemSelectionChanged = Signal()\n"
                "        def setHorizontalHeaderLabels(self, labels):\n"
                "            self.headers = list(labels)\n"
                "        def setSelectionBehavior(self, mode):\n"
                "            self.selection_behavior = mode\n"
                "        def setSelectionMode(self, mode):\n"
                "            self.selection_mode = mode\n"
                "        def setRowCount(self, count):\n"
                "            self.rows = count\n"
                "        def setItem(self, row, column, item):\n"
                "            self.items[(row, column)] = item\n"
                "        def selectRow(self, row):\n"
                "            self.current_row = row\n"
                "            self.itemSelectionChanged.emit()\n"
                "        def currentRow(self):\n"
                "            return self.current_row\n"
                "    class QTableWidgetItem:\n"
                "        def __init__(self, text=''):\n"
                "            self._text = text\n"
                "            self.data_values = {}\n"
                "        def text(self):\n"
                "            return self._text\n"
                "        def setData(self, role, value):\n"
                "            self.data_values[role] = value\n"
                "        def data(self, role):\n"
                "            return self.data_values.get(role)\n"
                "    class QVBoxLayout:\n"
                "        def __init__(self, *args):\n"
                "            self.children = []\n"
                "        def addWidget(self, widget, *args):\n"
                "            self.children.append(widget)\n"
                "        def addLayout(self, layout, *args):\n"
                "            self.children.append(layout)\n\n"
                "from tech_connector.services.unreal.unreal_operation_service import operation_catalog, unreal_operation_payload\n"
                "from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry\n"
                "from tech_connector.router.command_router import CommandRouter\n\n"
                f"{expected_code_payload.get('representative_code', '')}\n"
            ),
        },
        {
            "path": "tech_connector/services/unreal/unreal_operation_service.py",
            "content": (
                "def operation_catalog():\n"
                "    return [{'key': 'blueprint.scan', 'label': 'Scan Blueprint', 'function': 'unreal_tools.blueprint.scan', 'required': ['asset_path'], 'optional': {}, 'mutates_project': False}]\n\n"
                "def unreal_operation_payload(operation_key, params):\n"
                "    if operation_key != 'blueprint.scan':\n"
                "        raise ValueError('unknown operation')\n"
                "    if not params.get('asset_path'):\n"
                "        raise ValueError('asset_path required')\n"
                "    return {'operation': operation_key, 'kwargs': dict(params)}\n"
            ),
        },
        {
            "path": "tech_connector/game_engine/integration/dcc_operation_service.py",
            "content": (
                "from dataclasses import dataclass\n\n"
                "@dataclass(frozen=True)\n"
                "class DccOperation:\n"
                "    key: str\n"
                "    label: str\n"
                "    function: str\n"
                "    required: tuple[str, ...] = ()\n"
                "    optional: dict = None\n"
                "    mutates_project: bool = False\n\n"
                "def dcc_operation_registry(host):\n"
                "    if host == 'blender':\n"
                "        return {'blender.scan_animation': DccOperation('blender.scan_animation', 'Scan Blender Animation', 'tech_connector.game_engine.integration.dcc_operation_service.blender.scan_animation', ('armature_name',), {}, False)}\n"
                "    if host == 'maya':\n"
                "        return {'maya.scan_facial_rig': DccOperation('maya.scan_facial_rig', 'Scan Maya Facial Rig', 'ai_studio.maya.generated.maya_scan_facial_rig', (), {}, False)}\n"
                "    return {}\n"
            ),
        },
        {
            "path": "tech_connector/router/command_router.py",
            "content": (
                "class CommandRouter:\n"
                "    def __init__(self):\n"
                "        self.calls = []\n"
                "    def execute_unreal_operation(self, operation_key, params):\n"
                "        self.calls.append(('unreal', operation_key, params))\n"
                "        return 'Fake Unreal Backend', True, {'status': 'backend_called', 'operation': operation_key, 'params': params}\n"
                "    def execute_registered_dcc_operation(self, host, operation_key, params):\n"
                "        self.calls.append((host, operation_key, params))\n"
                "        return f'{host.title()} Backend', True, {'status': 'dcc_backend_called', 'host': host, 'operation': operation_key, 'params': params}\n"
            ),
        },
        {
            "path": "tech_connector/examples/tests/test_operation_runner_panel.py",
            "content": (
                "import os\n"
                "import unittest\n\n"
                "os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')\n\n"
                "from PySide6.QtWidgets import QApplication\n"
                "from tech_connector.ui.operation_runner_panel import OperationRow, OperationRunWorker, OperationRunnerPanel, operation_catalog\n\n"
                "class TestOperationRunnerPanel(unittest.TestCase):\n"
                "    @classmethod\n"
                "    def setUpClass(cls):\n"
                "        cls.app = QApplication.instance() or QApplication([])\n\n"
                "    def test_worker_builds_unreal_payload_and_reports_invalid_json(self):\n"
                "        row = OperationRow.from_unreal(operation_catalog()[0])\n"
                "        self.assertEqual(row.host, 'unreal')\n"
                "        worker = OperationRunWorker()\n"
                "        worker.host = 'unreal'\n"
                "        worker.operation_key = 'blueprint.scan'\n"
                "        worker.args_json = '{\"asset_path\": \"/Game/Test/BP_Test\"}'\n"
                "        worker_results = []\n"
                "        worker.finished.connect(lambda ok, payload: worker_results.append((ok, payload)))\n"
                "        worker.run()\n"
                "        self.assertTrue(worker_results[-1][0])\n"
                "        self.assertEqual(worker_results[-1][1]['result']['status'], 'backend_called')\n"
                "        bad_worker = OperationRunWorker()\n"
                "        bad_worker.host = 'unreal'\n"
                "        bad_worker.operation_key = 'blueprint.scan'\n"
                "        bad_worker.args_json = '{bad json}'\n"
                "        bad_results = []\n"
                "        bad_worker.finished.connect(lambda ok, payload: bad_results.append((ok, payload)))\n"
                "        bad_worker.run()\n"
                "        self.assertFalse(bad_results[-1][0])\n"
                "        self.assertEqual(bad_results[-1][1]['error'], 'invalid_json')\n"
                "\n"
                "    def test_panel_refresh_template_run_and_result_output(self):\n"
                "        panel = OperationRunnerPanel()\n"
                "        self.assertGreaterEqual(len(panel._visible_rows), 1)\n"
                "        panel.search_edit.setText('blueprint')\n"
                "        self.assertEqual(panel.apply_filters(), 1)\n"
                "        template = panel.populate_args_template()\n"
                "        self.assertIn('asset_path', template)\n"
                "        panel.args_editor.setPlainText('{\"asset_path\": \"/Game/Test/BP_Test\"}')\n"
                "        panel.run_selected_operation()\n"
                "        panel.worker.wait(5000)\n"
                "        QApplication.processEvents()\n"
                "        self.assertTrue(panel.run_button.isEnabled())\n"
                "        self.assertIn('backend_called', panel.result_editor.toPlainText())\n"
                "        panel.search_edit.setText('')\n"
                "        panel.host_filter.setCurrentText('blender')\n"
                "        self.assertEqual(panel.apply_filters(), 1)\n"
                "        panel.operation_table.selectRow(0)\n"
                "        template = panel.populate_args_template()\n"
                "        self.assertIn('armature_name', template)\n"
                "        panel.args_editor.setPlainText('{\"armature_name\": \"MannyRig\"}')\n"
                "        panel.run_selected_operation()\n"
                "        panel.worker.wait(5000)\n"
                "        QApplication.processEvents()\n"
                "        self.assertIn('dcc_backend_called', panel.result_editor.toPlainText())\n"
            ),
        },
    ]


def _validation_commands_for_python_files(files: list[dict[str, str]]) -> list[list[str]]:
    """Compile the staged modules and import each test by its workspace-relative path."""
    paths = [Path(row["path"]) for row in files if row["path"].endswith(".py")]
    if not paths:
        return []
    commands = [["python", "-m", "py_compile", *(path.as_posix() for path in paths)]]
    tests = [".".join(path.with_suffix("").parts) for path in paths if path.name.startswith("test_")]
    if tests:
        commands.append(["python", "-m", "unittest", *tests])
    return commands


def _code_action_plans(
    prompt, expected_code_dependencies, expected_code_payload, wants_qt_operation_runner
) -> dict[str, dict[str, Any]]:
    patch_files = _operation_runner_files(expected_code_payload) if wants_qt_operation_runner else []
    return {
        "code.search_project": {
            "callable": "tech_connector.services.code_operation_service.search_project",
            "implementation_status": "registered_operation",
            "arguments": {
                "root": "active project root",
                "search_terms": (
                    [
                        "QWidget",
                        "QThread",
                        "Signal",
                        "QPlainTextEdit",
                        "QTableWidget",
                        "operation_catalog",
                        "dcc_operation_registry",
                        "unreal_operation_payload",
                    ]
                    if wants_qt_operation_runner
                    else [
                        "rollback journal",
                        "prompt router",
                        "fuzz regression",
                        "attribution paths",
                        "service tests",
                    ]
                ),
                "file_globs": ["*.py", "*.json", "*.md"],
                "exclude_globs": ["**/.*/**", "**/__pycache__/**", "**/*.sqlite", "**/*.sqlite-*"],
                "prompt": prompt,
            },
            "dependencies": ["project root", "file index or rg-compatible search"],
            "expected_outputs": ["candidate source files", "candidate test files", "matched terms"],
        },
        "code.inspect_symbols": {
            "callable": "tech_connector.services.code_operation_service.inspect_symbols",
            "implementation_status": "registered_operation",
            "arguments": {
                "source_files": "candidate files from code.search_project",
                "symbol_queries": (
                    [
                        "OperationRunnerPanel",
                        "QWidget/QDialog tab panels",
                        "QThread worker patterns",
                        "operation_catalog",
                        "dcc_operation_registry",
                        "unreal_operation_payload",
                        "DccExecutionRequest",
                    ]
                    if wants_qt_operation_runner
                    else ["service classes", "route/planner functions", "test cases", "dataclasses/contracts"]
                ),
                "include_callers": True,
                "include_tests": True,
            },
            "dependencies": ["code.search_project output", "AST/symbol index or direct file reads"],
            "expected_outputs": ["symbols", "call sites", "existing behavior summary", "test target list"],
        },
        "code.plan_patch": {
            "callable": "tech_connector.services.code_operation_service.plan_patch",
            "implementation_status": "registered_operation",
            "arguments": {
                "requested_behavior": prompt,
                "target_files": (
                    [
                        "tech_connector/ui/operation_runner_panel.py",
                        "tech_connector/app/main_window_ui.py or existing tab registration module",
                        "tech_connector/examples/tests/test_operation_runner_panel.py",
                    ]
                    if wants_qt_operation_runner
                    else "resolved from code.inspect_symbols"
                ),
                "edit_policy": "scoped patch only; preserve unrelated user changes",
                "rollback_policy": "record changed files and validation command before mutation",
                "ui_contract": (
                    {
                        "widget": "OperationRunnerPanel(QWidget)",
                        "worker": "OperationRunWorker(QThread)",
                        "controls": ["host combo", "search field", "operation table", "JSON args editor", "run/queue button", "progress/result output"],
                        "non_blocking": "all execution/queue preparation goes through QThread signals",
                        "dispatch": ["unreal_operation_payload", "dcc_operation_registry", "DccExecutionRequest or existing route handler"],
                    }
                    if wants_qt_operation_runner
                    else {}
                ),
            },
            "dependencies": ["code.inspect_symbols output", "current file contents"],
            "expected_outputs": ["patch plan", "changed file list", "validation command list"],
        },
        "code.plan_expected_code": {
            "callable": "tech_connector.services.code_operation_service.plan_expected_code",
            "implementation_status": "registered_operation",
            "arguments": {
                "requested_behavior": prompt,
                **expected_code_payload,
            },
            "dependencies": expected_code_dependencies,
            "expected_outputs": ["expected code artifact", "file/class/method plan", "representative implementation skeleton"],
        },
        "code.validate_expected_code": {
            "callable": "tech_connector.services.code_operation_service.validate_expected_code",
            "implementation_status": "registered_operation",
            "arguments": {
                "representative_code": expected_code_payload.get("representative_code", ""),
                "expected_classes": expected_code_payload.get("expected_classes", []),
                "method_contracts": expected_code_payload.get("method_contracts", []),
                "quality_gates": expected_code_payload.get("quality_gates", []),
                "acceptance_tests": expected_code_payload.get("acceptance_tests", []),
                "executable_fixture_code": (
                    "class Signal:\n"
                    "    def __init__(self, *args):\n"
                    "        self.events = []\n"
                    "        self.callbacks = []\n"
                    "    def emit(self, *args):\n"
                    "        self.events.append(args)\n"
                    "        for callback in self.callbacks:\n"
                    "            callback(*args)\n"
                    "    def connect(self, callback):\n"
                    "        self.callbacks.append(callback)\n\n"
                    "class QThread:\n"
                    "    def start(self):\n"
                    "        self.run()\n\n"
                    "    def wait(self, timeout=0):\n"
                    "        return True\n\n"
                    "class Qt:\n"
                    "    UserRole = 32\n\n"
                    "class QWidget:\n"
                    "    def __init__(self, *args):\n"
                    "        self.layout = None\n\n"
                    "class QHBoxLayout:\n"
                    "    def __init__(self, *args):\n"
                    "        self.children = []\n"
                    "    def addWidget(self, widget, *args):\n"
                    "        self.children.append(widget)\n"
                    "    def addLayout(self, layout, *args):\n"
                    "        self.children.append(layout)\n\n"
                    "class QVBoxLayout(QHBoxLayout):\n"
                    "    pass\n\n"
                    "class QLabel:\n"
                    "    def __init__(self, text=''):\n"
                    "        self._text = text\n"
                    "    def setText(self, text):\n"
                    "        self._text = text\n"
                    "    def text(self):\n"
                    "        return self._text\n\n"
                    "class QComboBox:\n"
                    "    def __init__(self):\n"
                    "        self.items = []\n"
                    "        self.index = 0\n"
                    "        self.currentTextChanged = Signal(str)\n"
                    "    def addItems(self, items):\n"
                    "        self.items.extend(items)\n"
                    "    def currentText(self):\n"
                    "        return self.items[self.index] if self.items else ''\n"
                    "    def setCurrentText(self, text):\n"
                    "        if text in self.items:\n"
                    "            self.index = self.items.index(text)\n"
                    "            self.currentTextChanged.emit(text)\n\n"
                    "class QLineEdit:\n"
                    "    def __init__(self):\n"
                    "        self._text = ''\n"
                    "        self.textChanged = Signal(str)\n"
                    "    def setPlaceholderText(self, text):\n"
                    "        self.placeholder = text\n"
                    "    def setText(self, text):\n"
                    "        self._text = text\n"
                    "        self.textChanged.emit(text)\n"
                    "    def text(self):\n"
                    "        return self._text\n\n"
                    "class QPlainTextEdit:\n"
                    "    def __init__(self):\n"
                    "        self._text = ''\n"
                    "        self.read_only = False\n"
                    "    def setPlaceholderText(self, text):\n"
                    "        self.placeholder = text\n"
                    "    def setReadOnly(self, value):\n"
                    "        self.read_only = bool(value)\n"
                    "    def setPlainText(self, text):\n"
                    "        self._text = text\n"
                    "    def appendPlainText(self, text):\n"
                    "        self._text = f'{self._text}\\n{text}'.strip()\n"
                    "    def toPlainText(self):\n"
                    "        return self._text\n\n"
                    "class QPushButton:\n"
                    "    def __init__(self, text=''):\n"
                    "        self.text = text\n"
                    "        self.enabled = True\n"
                    "        self.clicked = Signal()\n"
                    "    def setEnabled(self, enabled):\n"
                    "        self.enabled = bool(enabled)\n"
                    "    def isEnabled(self):\n"
                    "        return self.enabled\n\n"
                    "class QTableWidgetItem:\n"
                    "    def __init__(self, text=''):\n"
                    "        self._text = text\n"
                    "        self.data_values = {}\n"
                    "    def text(self):\n"
                    "        return self._text\n"
                    "    def setData(self, role, value):\n"
                    "        self.data_values[role] = value\n"
                    "    def data(self, role):\n"
                    "        return self.data_values.get(role)\n\n"
                    "class QTableWidget:\n"
                    "    SelectRows = 1\n"
                    "    SingleSelection = 1\n"
                    "    def __init__(self, rows=0, columns=0):\n"
                    "        self.rows = rows\n"
                    "        self.columns = columns\n"
                    "        self.items = {}\n"
                    "        self.current_row = -1\n"
                    "        self.itemSelectionChanged = Signal()\n"
                    "    def setHorizontalHeaderLabels(self, labels):\n"
                    "        self.headers = list(labels)\n"
                    "    def setSelectionBehavior(self, mode):\n"
                    "        self.selection_behavior = mode\n"
                    "    def setSelectionMode(self, mode):\n"
                    "        self.selection_mode = mode\n"
                    "    def setRowCount(self, count):\n"
                    "        self.rows = count\n"
                    "    def setItem(self, row, column, item):\n"
                    "        self.items[(row, column)] = item\n"
                    "    def selectRow(self, row):\n"
                    "        self.current_row = row\n"
                    "        self.itemSelectionChanged.emit()\n"
                    "    def currentRow(self):\n"
                    "        return self.current_row\n\n"
                    "def operation_catalog():\n"
                    "    return [{'key': 'blueprint.scan', 'label': 'Scan Blueprint', 'function': 'unreal_tools.blueprint.scan', 'required_args': ['asset_path'], 'optional_args': [], 'mutates_project': False}]\n\n"
                    "class DccOperation:\n"
                    "    key = 'blender.scan_animation'\n"
                    "    label = 'Scan Blender Animation'\n"
                    "    function = 'tech_connector.game_engine.integration.dcc_operation_service.blender.scan_animation'\n"
                    "    required_args = ('armature_name',)\n"
                    "    optional_args = ()\n"
                    "    mutates_project = False\n\n"
                    "def dcc_operation_registry(host):\n"
                    "    return {'blender.scan_animation': DccOperation()}\n\n"
                    "def unreal_operation_payload(operation_key, params):\n"
                    "    return {'operation': operation_key, 'kwargs': params}\n\n"
                    "class CommandRouter:\n"
                    "    def __init__(self):\n"
                    "        self.calls = []\n"
                    "    def execute_unreal_operation(self, operation_key, params):\n"
                    "        self.calls.append(('unreal', operation_key, params))\n"
                    "        return 'Fake Unreal Backend', True, {'status': 'backend_called', 'operation': operation_key, 'params': params}\n"
                    "    def execute_registered_dcc_operation(self, host, operation_key, params):\n"
                    "        self.calls.append((host, operation_key, params))\n"
                    "        return f'{host.title()} Backend', True, {'status': 'dcc_backend_called', 'host': host, 'operation': operation_key, 'params': params}\n"
                    if wants_qt_operation_runner
                    else ""
                ),
                "smoke_test_code": (
                    "row = OperationRow.from_unreal(operation_catalog()[0])\n"
                    "assert row.host == 'unreal'\n"
                    "worker = OperationRunWorker()\n"
                    "worker.host = 'unreal'\n"
                    "worker.operation_key = 'blueprint.scan'\n"
                    "worker.args_json = '{\"asset_path\": \"/Game/Test/BP_Test\"}'\n"
                    "worker_results = []\n"
                    "worker.finished.connect(lambda ok, payload: worker_results.append((ok, payload)))\n"
                    "worker.run()\n"
                    "assert worker_results[-1][0] is True\n"
                    "assert worker_results[-1][1]['result']['status'] == 'backend_called'\n"
                    "bad_worker = OperationRunWorker()\n"
                    "bad_worker.host = 'unreal'\n"
                    "bad_worker.operation_key = 'blueprint.scan'\n"
                    "bad_worker.args_json = '{bad json}'\n"
                    "bad_results = []\n"
                    "bad_worker.finished.connect(lambda ok, payload: bad_results.append((ok, payload)))\n"
                    "bad_worker.run()\n"
                    "assert bad_results[-1][0] is False\n"
                    "assert bad_results[-1][1]['error'] == 'invalid_json'\n"
                    "panel = OperationRunnerPanel()\n"
                    "assert len(panel._visible_rows) >= 1\n"
                    "panel.search_edit.setText('blueprint')\n"
                    "assert panel.apply_filters() == 1\n"
                    "template = panel.populate_args_template()\n"
                    "assert 'asset_path' in template\n"
                    "panel.args_editor.setPlainText('{\"asset_path\": \"/Game/Test/BP_Test\"}')\n"
                    "panel.run_selected_operation()\n"
                    "panel.worker.wait(5000)\n"
                    "assert panel.run_button.isEnabled() is True\n"
                    "assert 'backend_called' in panel.result_editor.toPlainText()\n"
                    "panel.search_edit.setText('')\n"
                    "panel.host_filter.setCurrentText('blender')\n"
                    "assert panel.apply_filters() == 1\n"
                    "panel.operation_table.selectRow(0)\n"
                    "template = panel.populate_args_template()\n"
                    "assert 'armature_name' in template\n"
                    "panel.args_editor.setPlainText('{\"armature_name\": \"MannyRig\"}')\n"
                    "panel.run_selected_operation()\n"
                    "panel.worker.wait(5000)\n"
                    "assert 'dcc_backend_called' in panel.result_editor.toPlainText()\n"
                    if wants_qt_operation_runner
                    else ""
                ),
                "allow_exec": wants_qt_operation_runner,
            },
            "dependencies": ["code.plan_expected_code output", "safe disposable fixture for generated code"],
            "expected_outputs": ["static validation result", "mocked smoke test result when available", "quality gate evidence"],
        },
        "code.validate_patch_in_temp_workspace": {
            "callable": "tech_connector.services.code_operation_service.validate_patch_in_temp_workspace",
            "implementation_status": "registered_operation",
            "arguments": {
                "source_root": ".",
                "expected_files": expected_code_payload.get("expected_files", []),
                "patch_files": patch_files,
                "representative_code": expected_code_payload.get("representative_code", ""),
                "validation_commands": _validation_commands_for_python_files(patch_files),
                "copy_paths": [],
                "timeout_seconds": 30,
                "keep_workspace": True,
            },
            "dependencies": ["code.validate_expected_code passed", "disposable temp directory", "focused validation command list"],
            "expected_outputs": ["temp workspace path", "written generated files", "validation command exit codes", "no live tree mutation"],
        },
        "code.apply_patch": {
            "callable": "tech_connector.services.code_operation_service.apply_patch",
            "implementation_status": "registered_operation",
            "arguments": {
                "patch_source": "code.plan_patch output",
                "mechanism": "apply_patch",
                "safety": ["no unrelated refactor", "no staged-file mutation unless requested", "no destructive git commands"],
            },
            "dependencies": ["patch plan", "current file contents"],
            "expected_outputs": ["modified source files", "patch application result"],
        },
        "code.update_tests": {
            "callable": "tech_connector.services.code_operation_service.update_tests",
            "implementation_status": "registered_operation",
            "arguments": {
                "test_targets": "focused tests from code.inspect_symbols",
                "assertions": [
                    "operation reaches concrete callable",
                    "arguments/dependencies/validation are present",
                    "ambiguous prompt behavior is deterministic",
                ],
                "fixtures": "deterministic corpus fixture when prompt fuzzing is involved",
            },
            "dependencies": ["code.apply_patch", "test framework"],
            "expected_outputs": ["focused regression tests", "fixture updates if needed"],
        },
        "code.run_tests": {
            "callable": "tech_connector.services.code_operation_service.run_tests",
            "implementation_status": "registered_operation",
            "arguments": {
                "commands": ["python -m py_compile <changed python files>", "python -m unittest <focused tests>"],
                "timeout_policy": "focused first; broaden only when blast radius requires it",
                "report": ["commands", "exit codes", "failures", "remaining gaps"],
            },
            "dependencies": ["modified source files", "modified tests", "local Python runtime"],
            "expected_outputs": ["compile/test results", "failure summary", "remaining-risk report"],
        },
    }


def _unreal_graph_plans(capability) -> dict[str, dict[str, Any]]:
    return {
        "blueprint.scan": {
            "implementation_status": "registered_operation",
            "arguments": {
                "asset_paths": (
                    ["ABP_Locomotion", "ABP_Combat"]
                    if capability in {"abp_target_scan", "abp_crawl_integration"}
                    else (
                        ["BP_Rifle", "BP_Enemy"]
                        if capability == "niagara_target_scan"
                        else ["resolved facial AnimBP", "resolved MetaHuman asset"] if capability == "facial_animbp_slot_wiring" else ["resolved target asset"]
                    )
                ),
                "include_graphs": True,
                "include_variables": True,
                "include_components": True,
                "include_compile_status": True,
            },
            "dependencies": ["Unreal editor connection", "asset registry", "Blueprint graph readback support"],
            "expected_outputs": ["graph inventory", "variable/component list", "compile status", "target insertion points"],
        },
        "anim_graph.add_state": {
            "implementation_status": "registered_operation",
            "arguments": {
                "anim_blueprint": "resolved ABP_Locomotion or ABP_Combat asset path",
                "state_machine": "resolved locomotion/combat state machine",
                "state_name": "Crouch_Crawl",
                "pose_source": "resolved crawl animation or crawl BlendSpace",
                "metadata": {"feature": "rifle crouch-crawl", "preserve_existing_states": True},
            },
            "dependencies": ["blueprint.scan", "crawl animation/BlendSpace", "AnimGraph mutation wrapper"],
            "expected_outputs": ["new state asset graph node", "state readback record"],
        },
        "anim_graph.add_transition_rule": {
            "implementation_status": "registered_operation",
            "arguments": {
                "anim_blueprint": "resolved AnimBlueprint asset path",
                "state_machine": "resolved state machine",
                "transitions": [
                    {
                        "from": "Locomotion/IdleWalkRun or CombatLocomotion",
                        "to": "Crouch_Crawl",
                        "predicates": ["bIsCrouching", "bHasRifle", "speed <= crawl_max_speed", "not bIsJumping", "not bIsSprinting"],
                    },
                    {
                        "from": "Crouch_Crawl",
                        "to": "Locomotion/IdleWalkRun or CombatLocomotion",
                        "predicates": ["not bIsCrouching or bIsJumping or bIsSprinting"],
                    },
                ],
                "preserve_rules": ["sprint", "jump", "aim offset"],
            },
            "dependencies": ["anim_graph.add_state", "variable contract", "transition rule graph synthesis"],
            "expected_outputs": ["transition edges", "rule graphs", "predicate readback"],
        },
        "anim_graph.wire_state_machine_to_output_pose": {
            "implementation_status": "registered_operation",
            "arguments": {
                "anim_blueprint": "resolved AnimBlueprint asset path",
                "state_machine": "resolved state machine",
                "output_pose": "Final Animation Pose",
                "preserve_existing_pose_chain": True,
            },
            "dependencies": ["anim_graph.add_state", "anim_graph.add_transition_rule"],
            "expected_outputs": ["connected output pose pins", "graph readback proof"],
        },
        "blueprint.compile_and_save": {
            "implementation_status": "registered_operation",
            "arguments": {
                "asset_paths": ["resolved Blueprint/AnimBlueprint assets"],
                "save": True,
                "reload_after_save": True,
                "fail_on_compile_error": True,
            },
            "dependencies": ["all intended graph/asset mutations complete"],
            "expected_outputs": ["compile result", "save result", "reload/readback result"],
        },
        "niagara.create_emitter": {
            "implementation_status": "registered_operation",
            "arguments": {
                "emitters": [
                    {
                        "name": "NS_MuzzleFlash or NE_MuzzleFlash",
                        "package_path": "/Game/FX/Weapons",
                        "template": "resolved existing muzzle flash template or empty emitter",
                        "parameters": {"duration": "short burst", "socket": "Muzzle", "visibility": "cosmetic replicated event"},
                    },
                    {
                        "name": "NS_BulletImpact or NE_BulletImpact",
                        "package_path": "/Game/FX/Impacts",
                        "template": "resolved impact template or empty emitter",
                        "parameters": {"surface_response": "material/physical surface driven", "spawn_at": "hit result"},
                    },
                ]
            },
            "dependencies": ["Niagara plugin/API availability", "target content folder", "asset save/readback"],
            "expected_outputs": ["Niagara emitter/system assets", "readback class/property proof"],
        },
        "blueprint.attach_to_socket": {
            "callable": "unreal_tools.blueprint.attach_to_socket",
            "implementation_status": "registered_operation",
            "arguments": {
                "blueprint_path": "BP_Rifle or resolved weapon Blueprint",
                "component_name": "AIStudio_MuzzleFlashFX",
                "component_class": "/Script/Niagara.NiagaraComponent",
                "asset_path": "resolved Niagara muzzle effect",
                "socket_name": "Muzzle or resolved weapon muzzle socket",
                "attach_parent": "resolved skeletal mesh/component if available",
                "save": True,
            },
            "dependencies": ["blueprint.scan", "niagara.create_emitter", "socket readback"],
            "expected_outputs": ["socket attachment/spawn graph", "resolved socket proof"],
        },
        "blueprint.add_event": {
            "callable": "unreal_tools.blueprint.add_event",
            "implementation_status": "registered_operation",
            "arguments": {
                "blueprint": "resolved target Blueprint or AnimBlueprint",
                "events_or_functions": (
                    ["Expose/confirm bIsCrouching", "Expose/confirm bHasRifle", "Expose/confirm GroundSpeed", "Expose/confirm bIsJumping/bIsSprinting"]
                    if capability == "crawl_variable_contract"
                    else ["FireWeapon", "SpawnMuzzleFlash", "OnBulletImpact", "GameplayCue/replication boundary"]
                ),
                "graph": "AnimBlueprint EventGraph / variable update graph" if capability == "crawl_variable_contract" else "EventGraph or resolved function graph",
                "pin_contract": (
                    "animation update exec, movement component reads, weapon state read, boolean/float variable writes"
                    if capability == "crawl_variable_contract"
                    else "exec, target component, hit result, instigator, cosmetic authority guard"
                ),
            },
            "dependencies": ["blueprint.scan", "domain variable/event contract"],
            "expected_outputs": ["event/function nodes", "pin wiring", "compile-safe graph"],
        },
        "unreal.create_validation_map": {
            "callable": "unreal_tools.level.create_validation_map",
            "implementation_status": "registered_operation",
            "arguments": {
                "map_path": "/Game/Developers/AI_Validation/Disposable_TestMap",
                "spawn_actors": ["resolved character/weapon/enemy test actors"],
                "test_steps": ["trigger feature", "capture readback/log/proof", "restore or keep disposable map only"],
            },
            "dependencies": ["compiled assets", "safe disposable content path"],
            "expected_outputs": ["validation map", "spawn/test report", "rollback note"],
        },
    }


def _animation_transfer_plans() -> dict[str, dict[str, Any]]:
    return {
        "blender.scan_animation": {
            "callable": "dcc_operation_service.execute_registered_operation",
            "implementation_status": "registered_operation",
            "arguments": {
                "host": "blender",
                "operation_key": "blender.scan_animation",
                "scene": "active Blender scene or supplied .blend",
                "include_actions": True,
                "include_selected": True,
            },
            "dependencies": ["Blender connection", "active scene/readback"],
            "expected_outputs": ["armature/action inventory", "selected objects", "frame range", "scene scale"],
        },
        "blender.clean_animation": {
            "callable": "dcc_operation_service.execute_registered_operation",
            "implementation_status": "registered_operation",
            "arguments": {
                "scene": "active Blender scene or supplied .blend",
                "armature": "resolved source armature",
                "action": "resolved crawl/mocap action",
                "cleanup": ["trim frame range", "remove jitter", "normalize root motion", "set scale/axes for Unreal"],
            },
            "dependencies": ["Blender connection", "source action readback"],
            "expected_outputs": ["cleaned action", "frame/root-motion report"],
        },
        "blender.export_fbx": {
            "callable": "dcc_operation_service.execute_registered_operation",
            "implementation_status": "registered_operation",
            "arguments": {
                "output_path": "job_workspace/exports/crawl_cleaned.fbx",
                "selection": "resolved armature/action",
                "settings": {"axis_forward": "-Y", "axis_up": "Z", "apply_unit_scale": True, "bake_animation": True},
            },
            "dependencies": ["blender.clean_animation"],
            "expected_outputs": ["FBX file", "export settings manifest"],
        },
        "import_unreal_asset": {
            "implementation_status": "registered_operation",
            "arguments": {
                "source_file": "resolved FBX/animation/DNA-derived file",
                "destination_path": "/Game/Imported/AI_Staging",
                "target_skeleton": "resolved Manny/MetaHuman skeleton",
                "import_options": {"animation": True, "skeletal_mesh": False, "import_materials": False},
            },
            "dependencies": ["source file exists", "target Unreal skeleton/project path"],
            "expected_outputs": ["imported Unreal asset path", "import log", "asset load proof"],
        },
        "unreal.retarget_animation": {
            "callable": "unreal_tools.animation.retarget_animation",
            "implementation_status": "registered_operation",
            "arguments": {
                "source_animation": "imported animation asset",
                "source_skeletal_mesh_path": "resolved source skeletal mesh",
                "target_skeletal_mesh_path": "Manny target skeletal mesh",
                "output_path": "/Game/Animations/Retargeted",
                "retargeter_path": "resolved IK Retargeter if already known",
                "destination_suffix": "_Retargeted",
                "save": True,
            },
            "dependencies": ["import_unreal_asset", "IK rig/retargeter availability"],
            "expected_outputs": ["Manny-compatible animation asset", "retarget report"],
        },
        "unreal.create_blendspace": {
            "callable": "unreal_tools.animation.create_blendspace",
            "implementation_status": "registered_operation",
            "arguments": {
                "asset_path": "/Game/Animations/Locomotion/BS_Crawl",
                "skeleton_path": "Manny skeleton",
                "samples": [{"animation": "retargeted crawl animation", "axis": {"speed": "crawl speed", "direction": 0}}],
                "axis_x": {"name": "Speed", "min": 0.0, "max": "crawl_max_speed", "grid_num": 4},
                "axis_y": {"name": "Direction", "min": -180.0, "max": 180.0, "grid_num": 4},
                "save": True,
            },
            "dependencies": ["unreal.retarget_animation"],
            "expected_outputs": ["BlendSpace asset", "sample readback"],
        },
        "maya.adjust_facial_control_rig": {
            "callable": "dcc_operation_service.execute_registered_operation",
            "implementation_status": "registered_operation",
            "arguments": {
                "scene": "active Maya scene or supplied file",
                "control_set": "resolved MetaHuman facial controls",
                "expression": "requested facial expression",
                "animation_range": "resolved or user-provided frame range",
                "export_path": "job_workspace/exports/metahuman_expression.fbx",
            },
            "dependencies": ["Maya connection", "facial controls readback"],
            "expected_outputs": ["keyed facial animation", "exported animation file"],
        },
        "maya.scan_facial_rig": {
            "callable": "dcc_operation_service.execute_registered_operation",
            "implementation_status": "registered_operation",
            "arguments": {
                "host": "maya",
                "operation_key": "maya.scan_facial_rig",
                "scene": "active Maya scene or supplied file",
                "control_patterns": ["*_ctrl", "*CTRL*", "*face*", "*jaw*", "*brow*", "*eye*", "*mouth*"],
                "include_selection": True,
            },
            "dependencies": ["Maya connection", "active scene/readback"],
            "expected_outputs": ["facial control candidates", "selection", "timeline range", "export readiness"],
        },
        "metahuman.propagate_dna": {
            "callable": "tech_connector.services.unreal.metahuman_dna_operation_service.propagate_dna",
            "implementation_status": "registered_operation",
            "arguments": {
                "metahuman_dna_path": "resolved DNA file",
                "animation_or_scene_delta": "Maya facial adjustment output",
                "tool_root": "available external_tools/MetaHumanDNA under the configured tools root",
                "output_path": "job_workspace/exports/metahuman_dna_update",
                "skip_if_unavailable": True,
            },
            "dependencies": ["MetaHumanDNA availability", "DNA source path", "Maya adjustment output"],
            "expected_outputs": ["DNA output/provenance or explicit unavailable reason"],
        },
        "unreal.hook_facial_animbp_slot": {
            "callable": "unreal_tools.blueprint.hook_facial_animbp_slot",
            "implementation_status": "registered_operation",
            "arguments": {
                "facial_anim_blueprint": "resolved facial AnimBP",
                "slot_name": "resolved facial slot",
                "animation_asset": "imported facial animation asset",
                "compile_after_wiring": True,
            },
            "dependencies": ["blueprint.scan", "import_unreal_asset"],
            "expected_outputs": ["slot wiring readback", "compile result"],
        },
        "sequencer.validate_playback": {
            "callable": "unreal_tools.sequencer.validate_playback",
            "implementation_status": "registered_operation",
            "arguments": {
                "sequence_path": "/Game/Developers/AI_Validation/Seq_FacialPlayback_Proof",
                "actor": "resolved MetaHuman actor or spawned validation actor",
                "animation_asset": "imported/hooked facial animation",
                "capture": ["playback status", "frame range", "warnings"],
            },
            "dependencies": ["unreal.hook_facial_animbp_slot", "validation level/actor"],
            "expected_outputs": ["Sequencer playback report", "validation proof artifact"],
        },
    }
