"""Create effects and edit emitters, timing and performance budgets."""

from __future__ import annotations
from copy import deepcopy
import json
from typing import Any
import uuid
from tech_connector.game_engine.assets import (
    EFFECT_PHASES,
    MODULE_LIBRARY,
    RENDERER_TYPES,
    SIMULATION_TARGETS,
    estimate_effect_cost,
)
from tech_connector.game_engine.authoring.ai_fx_creation_service import (
    effect_fingerprint,
    propose_fx_from_prompt,
)
from tech_connector.game_engine.authoring.ai_fx_media_service import preview_fx_media_generation
from tech_connector.game_engine.runtime.tc_effect_system_service import QUALITY_PROFILES
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .table_values import (
    _table_text,
    _is_float,
    _safe_float,
)


class AIFxCreationEditorWidget(QWidget):
    """Prompt-driven authoring front end for ordinary native Effect Systems."""

    proposalApplied = Signal(dict)
    mediaGenerationRequested = Signal(dict)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._source: dict[str, Any] = {}
        self._proposal: dict[str, Any] | None = None
        root = QVBoxLayout(self)
        intro = QLabel(
            "Describe the result you want. AI Create builds the same emitter stacks, modules, renderers, "
            "events, data channels, scalability settings, and budgets used everywhere else in Tech Connector."
        )
        intro.setWordWrap(True); root.addWidget(intro)
        self.prompt = QPlainTextEdit(self)
        self.prompt.setPlaceholderText(
            "Example: A large one-shot blue shield impact with sparks, a refractive ripple, collision, "
            "and a mobile-safe quality tier."
        )
        self.prompt.setMaximumHeight(110); root.addWidget(self.prompt)
        options = QHBoxLayout()
        self.platform = QComboBox(self); self.platform.addItems(["desktop", "mobile", "windows", "linux", "macos"])
        self.quality = QComboBox(self); self.quality.addItems(["high", "cinematic", "medium", "low", "mobile"])
        self.preview_button = QPushButton("Generate Safe Preview", self)
        self.apply_button = QPushButton("Apply Preview to Effect", self); self.apply_button.setEnabled(False)
        self.media_preview_button = QPushButton("Preview Native Media", self)
        self.media_generate_button = QPushButton("Generate Media Assets", self); self.media_generate_button.setEnabled(False)
        options.addWidget(QLabel("Platform")); options.addWidget(self.platform)
        options.addWidget(QLabel("Quality")); options.addWidget(self.quality)
        options.addStretch(1); options.addWidget(self.preview_button); options.addWidget(self.apply_button)
        root.addLayout(options)
        media_options = QHBoxLayout(); media_options.addStretch(1)
        media_options.addWidget(self.media_preview_button); media_options.addWidget(self.media_generate_button)
        root.addLayout(media_options)
        self.summary = QLabel("No proposal generated yet.", self); self.summary.setWordWrap(True)
        self.summary.setStyleSheet("background:#0a121a; color:#a8c4d8; border:1px solid #1b4058; padding:9px;")
        root.addWidget(self.summary)
        self.review = QPlainTextEdit(self); self.review.setReadOnly(True)
        self.review.setPlaceholderText("The proposed graph changes, validation results, and cost will appear here.")
        root.addWidget(self.review, 1)
        self.preview_button.clicked.connect(self._preview)
        self.apply_button.clicked.connect(self._apply)
        self.media_preview_button.clicked.connect(self._preview_media)
        self.media_generate_button.clicked.connect(self._generate_media)
        self.prompt.textChanged.connect(self._invalidate)
        self.platform.currentTextChanged.connect(self._invalidate)
        self.quality.currentTextChanged.connect(self._invalidate)

    def load_settings(self, values: dict[str, Any]) -> None:
        incoming = deepcopy(dict(values or {}))
        if effect_fingerprint(incoming) != effect_fingerprint(self._source):
            self._source = incoming
            self._proposal = None
            self.apply_button.setEnabled(False)

    def _invalidate(self, *_args) -> None:
        self._proposal = None; self._media_proposal = None
        self.apply_button.setEnabled(False); self.media_generate_button.setEnabled(False)

    def _preview(self) -> None:
        try:
            proposal = propose_fx_from_prompt(
                self.prompt.toPlainText(), existing=self._source,
                platform=self.platform.currentText(), quality=self.quality.currentText(),
            )
        except Exception as exc:
            self.summary.setText(f"Preview could not be created: {exc}")
            self.review.clear(); self.apply_button.setEnabled(False); return
        self._proposal = proposal
        errors = sum(row.get("severity") == "error" for row in proposal["diagnostics"])
        warnings = sum(row.get("severity") == "warning" for row in proposal["diagnostics"])
        state = "READY TO APPLY" if proposal["safe_to_apply"] else "NEEDS ATTENTION"
        self.summary.setText(f"{state} • {proposal['summary']} • {errors} error(s), {warnings} warning(s)")
        sections = ["WHY THIS GRAPH", *[f"• {value}" for value in proposal["decisions"]], "", "EXACT CHANGES"]
        for change in proposal["changes"]:
            detail = change.get("detail")
            sections.append(f"• {change['path']}: {change.get('before')} → {change.get('after')}" + (f" ({', '.join(detail)})" if detail else ""))
        sections.extend(["", "VALIDATION"])
        sections.extend(f"• [{row['severity'].upper()}] {row['message']}" for row in proposal["diagnostics"])
        if not proposal["diagnostics"]: sections.append("• Every required validation gate passed.")
        cost = proposal["cost"]
        sections.extend(["", "PERFORMANCE", f"• {cost['estimated_live_particles']:,} estimated live particles / {cost['maximum_particles']:,} budget", f"• {cost['alu_operations_per_second']:,} ALU ops/s • {cost['estimated_memory_bytes'] / 1_048_576:.2f} MiB"])
        self.review.setPlainText("\n".join(sections))
        self.apply_button.setEnabled(bool(proposal["safe_to_apply"]))

    def _apply(self) -> None:
        if not self._proposal: return
        if effect_fingerprint(self._source) != str(self._proposal.get("source_fingerprint") or ""):
            self.summary.setText("The effect changed after preview. Generate a fresh preview before applying.")
            self.apply_button.setEnabled(False); return
        self.proposalApplied.emit(deepcopy(dict(self._proposal["properties"])))
        self._source = deepcopy(dict(self._proposal["properties"]))
        self._proposal = None; self.apply_button.setEnabled(False)
        self.summary.setText("APPLIED TO EDITOR • Review the emitter stack and viewport, then Save. Undo remains available.")

    def _preview_media(self) -> None:
        try:
            self._media_proposal = preview_fx_media_generation(self.prompt.toPlainText(), self._source)
        except Exception as exc:
            self.summary.setText(f"Media preview could not be created: {exc}"); return
        artifacts = self._media_proposal["artifacts"]
        self.summary.setText(f"MEDIA PLAN READY • {len(artifacts)} native asset(s), approximately {self._media_proposal['estimated_disk_bytes'] / 1_048_576:.2f} MiB.")
        self.review.setPlainText("NATIVE MEDIA ASSETS\n" + "\n".join(
            f"• {row['kind'].title()}: {row['name']} ({row['format']})" for row in artifacts
        ) + "\n\nGenerated assets remain editable, replaceable, and provenance-tracked. The effect stores only normal asset references.")
        self.media_generate_button.setEnabled(True)

    def _generate_media(self) -> None:
        proposal = getattr(self, "_media_proposal", None)
        if not isinstance(proposal, dict): return
        self.mediaGenerationRequested.emit(deepcopy(proposal))
        self.media_generate_button.setEnabled(False)


class FxBudgetProfilerWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.quality = QComboBox(self)
        self.quality.addItem("Automatic", "auto")
        for key, profile in QUALITY_PROFILES.items():
            self.quality.addItem(profile.name, key)
        form.addRow("Scalability Target", self.quality)
        root.addLayout(form)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("background:#0a121a; color:#9fb7c8; border:1px solid #1b3040; padding:10px;")
        root.addWidget(self.summary, 1)
        self._values: dict[str, Any] = {}
        self._live_profile: dict[str, Any] = {}
        self.quality.currentIndexChanged.connect(self._quality_changed)

    def load_effect(self, values: dict[str, Any]) -> None:
        self._values = dict(values)
        quality = str(values.get("scalability") or "auto")
        index = self.quality.findData(quality)
        self.quality.blockSignals(True)
        self.quality.setCurrentIndex(max(0, index))
        self.quality.blockSignals(False)
        self._refresh()

    def scalability(self) -> str:
        return str(self.quality.currentData() or "auto")

    def load_runtime_profile(self, profile: dict[str, Any]) -> None:
        self._live_profile = dict(profile or {})
        self._refresh()

    def _quality_changed(self, *_args) -> None:
        self._values["scalability"] = self.scalability()
        self._refresh()
        self.changed.emit()

    def _refresh(self) -> None:
        emitters = list(self._values.get("emitters") or ())
        profile_key = self.scalability()
        profile = QUALITY_PROFILES.get(profile_key, QUALITY_PROFILES["high"])
        estimate = estimate_effect_cost(self._values, quality=profile_key if profile_key != "auto" else "high")
        status = estimate.status.replace("_", " ").upper()
        module_applications = sum(
            max(0.0, float(emitter.get("spawn_rate") or 0.0))
            * max(1, len(emitter.get("modules") or ()))
            for emitter in emitters
        )
        recommendations = "\n".join(f"• {value}" for value in estimate.recommendations) or "No automatic optimization warnings."
        live = self._live_profile
        renderer = dict(live.get("renderer") or {})
        live_summary = "No live Garden sample yet. Press Open Preview and play the effect in the existing viewport."
        if live:
            budget = live.get("within_budget")
            budget_label = "WITHIN BUDGET" if budget is True else "OVER BUDGET" if budget is False else "UNRATED"
            live_summary = (
                f"LIVE GARDEN • {budget_label}\n"
                f"{str(live.get('execution_backend') or 'unknown')} on {str(live.get('execution_device') or 'unknown')} • "
                f"average {float(live.get('average_ms', 0.0) or 0.0):.2f} ms • P95 {float(live.get('p95_ms', 0.0) or 0.0):.2f} ms\n"
                f"GPU resident {'yes' if live.get('gpu_resident') else 'no'} • readback-free {'yes' if live.get('readback_free') else 'no'} • "
                f"{int(live.get('synchronization_points', 0) or 0)} sync point(s) • {float(live.get('memory_bytes', 0) or 0) / 1_048_576:.2f} MiB\n"
                f"Renderer {float(renderer.get('total_upload_ms', 0.0) or 0.0):.2f} ms upload • "
                f"{int(renderer.get('draw_calls', 0) or 0)} draw(s) • {int(renderer.get('total_rendered', 0) or 0):,} rendered"
            )
        self.summary.setText(
            f"{live_summary}\n\n"
            f"AUTHORED COST ESTIMATE • {status}\n\n"
            f"{len(emitters)} emitters • {estimate.estimated_live_particles:,} estimated live particles of {profile.max_particles:,}\n"
            f"{estimate.alu_operations_per_second:,} ALU ops/s • {estimate.texture_reads_per_second:,} texture reads/s • {estimate.estimated_memory_bytes / 1_048_576:.2f} MiB particle memory\n"
            f"{module_applications:,.0f} estimated module applications/second\n"
            f"{estimate.cpu_event_emitters} CPU event/data writers • {profile.target_frame_ms:g} ms FX target\n"
            f"Spawn scale {profile.spawn_scale:g}× • render scale {profile.render_scale:g}× • update stride {profile.update_stride}\n\n"
            f"{recommendations}"
        )


class EmitterStackEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAccessibleName("Effect emitter stack editor")
        self._loading = False
        root = QVBoxLayout(self)
        heading = QLabel("Emitter Stack")
        heading.setStyleSheet("font-size:16px; font-weight:600;")
        root.addWidget(heading)
        guidance = QLabel("Select an emitter, choose its simulation target and renderer, then build ordered phase-aware module stacks.")
        guidance.setWordWrap(True)
        root.addWidget(guidance)
        content = QHBoxLayout()
        self.stack = QListWidget(self)
        self.stack.setAccessibleName("Effect emitters")
        self.stack.setDragDropMode(QAbstractItemView.InternalMove)
        content.addWidget(self.stack, 1)
        right = QVBoxLayout()
        details = QFormLayout()
        self.simulation_target = QComboBox(self); self.simulation_target.addItems(list(SIMULATION_TARGETS))
        self.capacity = QSpinBox(self); self.capacity.setRange(1, 10_000_000)
        self.spawn_rate = QDoubleSpinBox(self)
        self.spawn_rate.setRange(0.0, 10_000_000.0)
        self.spawn_rate.setDecimals(2)
        self.lifetime = QDoubleSpinBox(self); self.lifetime.setRange(0.001, 3600.0); self.lifetime.setDecimals(3)
        details.addRow("Simulation", self.simulation_target)
        details.addRow("Capacity", self.capacity)
        details.addRow("Spawn Rate", self.spawn_rate)
        details.addRow("Lifetime", self.lifetime)
        right.addLayout(details)
        right.addWidget(QLabel("Renderer Stack"))
        renderer_row = QHBoxLayout()
        self.renderers = QListWidget(self); self.renderers.setMinimumHeight(90)
        self.renderers.setAccessibleName("Selected emitter renderers")
        renderer_row.addWidget(self.renderers, 1)
        renderer_buttons = QVBoxLayout()
        add_renderer = QPushButton("+ Renderer", self); remove_renderer = QPushButton("Remove", self)
        renderer_buttons.addWidget(add_renderer); renderer_buttons.addWidget(remove_renderer); renderer_buttons.addStretch(1)
        renderer_row.addLayout(renderer_buttons)
        right.addLayout(renderer_row)
        renderer_details = QFormLayout()
        self.renderer = QComboBox(self); self.renderer.addItems(list(RENDERER_TYPES))
        self.renderer_material = QLineEdit(self); self.renderer_material.setPlaceholderText("Optional material asset ID")
        self.renderer_blend = QComboBox(self); self.renderer_blend.addItems(["additive", "alpha", "opaque", "masked", "refractive"])
        self.renderer_enabled = QCheckBox("Render this layer", self); self.renderer_enabled.setChecked(True)
        renderer_details.addRow("Selected Type", self.renderer)
        renderer_details.addRow("Material", self.renderer_material)
        renderer_details.addRow("Blend Mode", self.renderer_blend)
        renderer_details.addRow("", self.renderer_enabled)
        right.addLayout(renderer_details)
        self.modules = QListWidget(self); self.modules.setDragDropMode(QAbstractItemView.InternalMove)
        self.modules.setAccessibleName("Selected emitter module stack")
        right.addWidget(QLabel("Modules execute top to bottom within their phase."))
        right.addWidget(self.modules, 1)
        module_controls = QHBoxLayout()
        self.module_type = QComboBox(self)
        for name, spec in MODULE_LIBRARY.items(): self.module_type.addItem(name.replace("_", " ").title(), name)
        self.module_phase = QComboBox(self); self.module_phase.addItems(list(EFFECT_PHASES))
        add_module = QPushButton("Add Module"); remove_module = QPushButton("Remove")
        module_controls.addWidget(self.module_type, 1); module_controls.addWidget(self.module_phase, 1)
        module_controls.addWidget(add_module); module_controls.addWidget(remove_module)
        right.addLayout(module_controls)
        self.module_help = QLabel(""); self.module_help.setWordWrap(True); self.module_help.setStyleSheet("color:#91a8b8;")
        right.addWidget(self.module_help)
        parameter_heading = QLabel("Selected Module Parameters")
        parameter_heading.setStyleSheet("font-weight:600;")
        parameter_heading.setToolTip("Values accept numbers, true/false, strings, arrays, and objects.")
        right.addWidget(parameter_heading)
        self.module_parameters = QTableWidget(0, 2, self)
        self.module_parameters.setAccessibleName("Selected effect module parameters")
        self.module_parameters.setHorizontalHeaderLabels(["Parameter", "Value"])
        self.module_parameters.setToolTip(
            "Edit the selected module without leaving the emitter stack. "
            "Examples: lifetime = [0.5, 1.5], vector = [0, -9.81, 0], strength = 4.0"
        )
        self.module_parameters.setMinimumHeight(120)
        right.addWidget(self.module_parameters)
        parameter_controls = QHBoxLayout()
        add_parameter = QPushButton("+ Parameter")
        remove_parameter = QPushButton("Remove Parameter")
        parameter_controls.addWidget(add_parameter); parameter_controls.addWidget(remove_parameter); parameter_controls.addStretch(1)
        right.addLayout(parameter_controls)
        content.addLayout(right, 2)
        root.addLayout(content, 1)
        controls = QHBoxLayout()
        add = QPushButton("+ Emitter")
        remove = QPushButton("Delete")
        up = QPushButton("Move Up")
        down = QPushButton("Move Down")
        for button in (add, remove, up, down):
            controls.addWidget(button)
        controls.addStretch(1)
        root.addLayout(controls)
        add.clicked.connect(self.add_emitter)
        remove.clicked.connect(self.delete_selected)
        up.clicked.connect(lambda: self.move_selected(-1))
        down.clicked.connect(lambda: self.move_selected(1))
        self.stack.model().rowsMoved.connect(self.changed)
        self.stack.currentRowChanged.connect(self._load_current)
        for widget in (self.simulation_target, self.capacity, self.spawn_rate, self.lifetime):
            signal = widget.currentIndexChanged if isinstance(widget, QComboBox) else widget.valueChanged
            signal.connect(self._update_current)
        self.renderers.currentRowChanged.connect(self._selected_renderer_changed)
        self.renderer.currentIndexChanged.connect(self._renderer_edited)
        self.renderer_material.editingFinished.connect(self._renderer_edited)
        self.renderer_blend.currentIndexChanged.connect(self._renderer_edited)
        self.renderer_enabled.toggled.connect(self._renderer_edited)
        add_renderer.clicked.connect(self._add_renderer)
        remove_renderer.clicked.connect(self._remove_renderer)
        self.modules.model().rowsMoved.connect(self._modules_changed)
        self.modules.currentRowChanged.connect(self._selected_module_changed)
        self.module_type.currentIndexChanged.connect(self._module_type_changed)
        add_module.clicked.connect(self._add_module); remove_module.clicked.connect(self._remove_module)
        add_parameter.clicked.connect(self._add_module_parameter)
        remove_parameter.clicked.connect(self._remove_module_parameter)
        self.module_parameters.itemChanged.connect(self._module_parameters_changed)
        self._module_type_changed()

    def load_emitters(self, emitters: list[dict[str, Any]] | None) -> None:
        self._loading = True
        self.stack.clear()
        for emitter in emitters or []:
            item = QListWidgetItem(str(emitter.get("name") or "Emitter"))
            payload = dict(emitter)
            structured = []
            for index, module in enumerate(payload.get("modules") or []):
                if isinstance(module, dict): structured.append(dict(module))
                else:
                    kind = {"forces": "gravity", "render": "color_over_life"}.get(str(module), str(module))
                    phase = MODULE_LIBRARY.get(kind, (("particle_update",),))[0][0]
                    structured.append({"id": f"{payload.get('id', 'emitter')}_module_{index}", "type": kind, "phase": phase, "enabled": True, "parameters": {}, "version": 1})
            payload["modules"] = structured
            self.stack.addItem(item)
            item.setData(Qt.UserRole, payload)
        self._loading = False
        if self.stack.count():
            self.stack.setCurrentRow(0)

    def add_emitter(self, name: str = "") -> None:
        index = self.stack.count() + 1
        payload = {
            "id": f"emitter_{uuid.uuid4().hex[:10]}", "name": str(name or f"Emitter {index}"),
            "enabled": True, "simulation_target": "auto", "capacity": 1024, "spawn_rate": 25.0,
            "lifetime": 2.0, "loop": True, "persistent_ids": False,
            "modules": [
                {"id": uuid.uuid4().hex, "type": "initialize", "phase": "particle_spawn", "enabled": True, "parameters": {}, "version": 1},
                {"id": uuid.uuid4().hex, "type": "gravity", "phase": "particle_update", "enabled": True, "parameters": {}, "version": 1},
            ],
            "renderers": [{"id": uuid.uuid4().hex, "type": "sprite", "material_asset_id": "", "blend_mode": "additive"}],
        }
        item = QListWidgetItem(payload["name"])
        item.setData(Qt.UserRole, payload)
        self.stack.addItem(item)
        self.stack.setCurrentItem(item)
        self.changed.emit()

    def delete_selected(self) -> None:
        row = self.stack.currentRow()
        if row >= 0:
            self.stack.takeItem(row)
            self.changed.emit()

    def move_selected(self, offset: int) -> None:
        row = self.stack.currentRow()
        target = row + int(offset)
        if row < 0 or target < 0 or target >= self.stack.count():
            return
        item = self.stack.takeItem(row)
        self.stack.insertItem(target, item)
        self.stack.setCurrentRow(target)
        self.changed.emit()

    def emitters(self) -> list[dict[str, Any]]:
        self._store_current()
        return [dict(self.stack.item(index).data(Qt.UserRole) or {}) for index in range(self.stack.count())]

    def validation_issues(self) -> list[str]:
        issues = []
        for emitter in self.emitters():
            if float(emitter.get("spawn_rate", 0.0)) < 0.0:
                issues.append(f"{emitter.get('name') or 'Emitter'} has a negative spawn rate.")
            if not emitter.get("modules"):
                issues.append(f"{emitter.get('name') or 'Emitter'} has no modules.")
        return issues

    def _load_current(self, _row: int = -1) -> None:
        item = self.stack.currentItem()
        payload = dict(item.data(Qt.UserRole) or {}) if item is not None else {}
        self._loading = True
        self.simulation_target.setCurrentText(str(payload.get("simulation_target") or "auto"))
        self.capacity.setValue(max(1, int(payload.get("capacity") or payload.get("max_particles") or 1024)))
        self.spawn_rate.setValue(float(payload.get("spawn_rate", 0.0)))
        self.lifetime.setValue(max(0.001, float(payload.get("lifetime") or payload.get("duration") or 1.0)))
        renderers = list(payload.get("renderers") or ([payload.get("renderer")] if payload.get("renderer") else []))
        self.renderers.clear()
        for renderer in renderers:
            data = dict(renderer or {})
            data.setdefault("id", uuid.uuid4().hex)
            data.setdefault("type", "sprite")
            data.setdefault("enabled", True)
            data.setdefault("material_asset_id", "")
            data.setdefault("blend_mode", "additive")
            renderer_item = QListWidgetItem(self._renderer_label(data)); renderer_item.setData(Qt.UserRole, data)
            self.renderers.addItem(renderer_item)
        self.modules.clear()
        self.module_parameters.setRowCount(0)
        for module in payload.get("modules") or []:
            row = dict(module); widget_item = QListWidgetItem(self._module_label(row)); widget_item.setData(Qt.UserRole, row); self.modules.addItem(widget_item)
        self._loading = False
        if self.renderers.count():
            self.renderers.setCurrentRow(0)
        if self.modules.count():
            self.modules.setCurrentRow(0)

    def _update_current(self, *_args) -> None:
        if self._loading: return
        if self._store_current():
            self.changed.emit()

    def _store_current(self) -> bool:
        item = self.stack.currentItem()
        if item is None:
            return False
        payload = dict(item.data(Qt.UserRole) or {})
        payload["simulation_target"] = self.simulation_target.currentText()
        payload["capacity"] = int(self.capacity.value())
        payload["spawn_rate"] = float(self.spawn_rate.value())
        payload["lifetime"] = float(self.lifetime.value())
        payload["modules"] = [dict(self.modules.item(index).data(Qt.UserRole) or {}) for index in range(self.modules.count())]
        self._store_selected_renderer()
        payload["renderers"] = [
            dict(self.renderers.item(index).data(Qt.UserRole) or {})
            for index in range(self.renderers.count())
        ]
        item.setData(Qt.UserRole, payload)
        return True

    @staticmethod
    def _renderer_label(renderer: dict[str, Any]) -> str:
        kind = str(renderer.get("type") or "sprite").replace("_", " ").title()
        blend = str(renderer.get("blend_mode") or "additive").replace("_", " ").title()
        return f"{kind} · {blend}" + ("" if renderer.get("enabled", True) else " · Disabled")

    def _selected_renderer_changed(self, _row: int) -> None:
        item = self.renderers.currentItem()
        renderer = dict(item.data(Qt.UserRole) or {}) if item is not None else {}
        self._loading = True
        self.renderer.setCurrentText(str(renderer.get("type") or "sprite"))
        self.renderer_material.setText(str(renderer.get("material_asset_id") or ""))
        self.renderer_blend.setCurrentText(str(renderer.get("blend_mode") or "additive"))
        self.renderer_enabled.setChecked(bool(renderer.get("enabled", True)))
        for control in (self.renderer, self.renderer_material, self.renderer_blend, self.renderer_enabled):
            control.setEnabled(item is not None)
        self._loading = False

    def _store_selected_renderer(self) -> bool:
        item = self.renderers.currentItem()
        if item is None:
            return False
        renderer = dict(item.data(Qt.UserRole) or {})
        renderer.setdefault("id", uuid.uuid4().hex)
        renderer["type"] = self.renderer.currentText()
        renderer["material_asset_id"] = self.renderer_material.text().strip()
        renderer["blend_mode"] = self.renderer_blend.currentText()
        renderer["enabled"] = self.renderer_enabled.isChecked()
        item.setData(Qt.UserRole, renderer)
        item.setText(self._renderer_label(renderer))
        return True

    def _renderer_edited(self, *_args) -> None:
        if self._loading:
            return
        if self._store_selected_renderer() and self._store_current():
            self.changed.emit()

    def _add_renderer(self) -> None:
        renderer = {
            "id": uuid.uuid4().hex,
            "type": "sprite",
            "enabled": True,
            "material_asset_id": "",
            "blend_mode": "additive",
        }
        item = QListWidgetItem(self._renderer_label(renderer)); item.setData(Qt.UserRole, renderer)
        self.renderers.addItem(item); self.renderers.setCurrentItem(item)
        if self._store_current(): self.changed.emit()

    def _remove_renderer(self) -> None:
        row = self.renderers.currentRow()
        if row < 0:
            return
        self.renderers.takeItem(row)
        if self.renderers.count(): self.renderers.setCurrentRow(min(row, self.renderers.count() - 1))
        if self._store_current(): self.changed.emit()

    def _module_label(self, module: dict[str, Any]) -> str:
        return f"{str(module.get('phase') or 'particle_update').replace('_', ' ').title()}  ·  {str(module.get('type') or 'module').replace('_', ' ').title()}"

    def _module_type_changed(self, *_args) -> None:
        kind = str(self.module_type.currentData() or "initialize"); spec = MODULE_LIBRARY.get(kind)
        if not spec: return
        allowed = list(spec[0]); self.module_phase.clear(); self.module_phase.addItems(allowed)
        self.module_help.setText(f"{spec[4]}  •  ALU {spec[1]}  •  texture reads {spec[2]}  •  {'GPU ready' if spec[3] else 'CPU only'}")

    def _add_module(self) -> None:
        kind = str(self.module_type.currentData() or "initialize")
        module = {"id": uuid.uuid4().hex, "type": kind, "phase": self.module_phase.currentText(), "enabled": True, "parameters": {}, "version": 1}
        item = QListWidgetItem(self._module_label(module)); item.setData(Qt.UserRole, module); self.modules.addItem(item); self.modules.setCurrentItem(item)
        self._modules_changed()

    def _remove_module(self) -> None:
        row = self.modules.currentRow()
        if row >= 0: self.modules.takeItem(row); self._modules_changed()

    def _modules_changed(self, *_args) -> None:
        if not self._loading and self._store_current(): self.changed.emit()

    def _selected_module_changed(self, _row: int) -> None:
        item = self.modules.currentItem()
        self._loading = True
        self.module_parameters.setRowCount(0)
        if item is None:
            self._loading = False
            return
        module = dict(item.data(Qt.UserRole) or {}); index = self.module_type.findData(str(module.get("type") or ""))
        if index >= 0: self.module_type.setCurrentIndex(index)
        phase_index = self.module_phase.findText(str(module.get("phase") or ""))
        if phase_index >= 0: self.module_phase.setCurrentIndex(phase_index)
        for key, value in dict(module.get("parameters") or {}).items():
            row = self.module_parameters.rowCount(); self.module_parameters.insertRow(row)
            self.module_parameters.setItem(row, 0, QTableWidgetItem(str(key)))
            self.module_parameters.setItem(row, 1, QTableWidgetItem(json.dumps(value, separators=(",", ":"))))
        self._loading = False

    def _add_module_parameter(self) -> None:
        if self.modules.currentItem() is None:
            return
        row = self.module_parameters.rowCount(); self.module_parameters.insertRow(row)
        self.module_parameters.setItem(row, 0, QTableWidgetItem("parameter"))
        self.module_parameters.setItem(row, 1, QTableWidgetItem("0.0"))
        self.module_parameters.setCurrentCell(row, 0)
        self.module_parameters.editItem(self.module_parameters.item(row, 0))
        self._module_parameters_changed()

    def _remove_module_parameter(self) -> None:
        rows = sorted({item.row() for item in self.module_parameters.selectedItems()}, reverse=True)
        if not rows and self.module_parameters.currentRow() >= 0:
            rows = [self.module_parameters.currentRow()]
        for row in rows:
            self.module_parameters.removeRow(row)
        if rows:
            self._module_parameters_changed()

    def _module_parameters_changed(self, *_args) -> None:
        if self._loading:
            return
        item = self.modules.currentItem()
        if item is None:
            return
        parameters: dict[str, Any] = {}
        for row in range(self.module_parameters.rowCount()):
            key_item = self.module_parameters.item(row, 0); value_item = self.module_parameters.item(row, 1)
            key = key_item.text().strip() if key_item is not None else ""
            if not key:
                continue
            text = value_item.text().strip() if value_item is not None else ""
            try:
                parameters[key] = json.loads(text)
            except json.JSONDecodeError:
                parameters[key] = text
        module = dict(item.data(Qt.UserRole) or {})
        module["parameters"] = parameters
        item.setData(Qt.UserRole, module)
        self._modules_changed()


class EffectTimelineEditorWidget(QWidget):
    changed = Signal()
    playbackRequested = Signal(str, dict)

    def __init__(self, parent=None) -> None:
        super().__init__(parent); self.setAccessibleName("Effect timeline editor"); root = QVBoxLayout(self)
        transport = QHBoxLayout()
        self.play_button = QPushButton("Play in Garden", self)
        self.pause_button = QPushButton("Pause", self)
        self.step_button = QPushButton("Step", self)
        self.reset_button = QPushButton("Reset", self)
        self.record_cache_button = QPushButton("Record Cache", self)
        self.stop_cache_button = QPushButton("Stop Recording", self)
        for button in (
            self.play_button, self.pause_button, self.step_button, self.reset_button,
            self.record_cache_button, self.stop_cache_button,
        ):
            transport.addWidget(button)
        transport.addStretch(1)
        root.addLayout(transport)
        playback_form = QFormLayout()
        self.preview_fps = QDoubleSpinBox(self); self.preview_fps.setRange(1.0, 240.0); self.preview_fps.setValue(30.0); self.preview_fps.setSuffix(" FPS")
        self.time_scale = QDoubleSpinBox(self); self.time_scale.setRange(0.01, 4.0); self.time_scale.setValue(1.0); self.time_scale.setSingleStep(0.25); self.time_scale.setSuffix("×")
        self.deterministic = QCheckBox("Use a fixed simulation step", self); self.deterministic.setChecked(True)
        playback_form.addRow("Preview Rate", self.preview_fps)
        playback_form.addRow("Time Scale", self.time_scale)
        playback_form.addRow("Deterministic Preview", self.deterministic)
        root.addLayout(playback_form)
        self.live_status = QLabel("Uses the existing Garden viewport. Play will open this effect there if needed.", self)
        self.live_status.setWordWrap(True)
        self.live_status.setStyleSheet("color:#91b9d1; padding:4px 0;")
        root.addWidget(self.live_status)
        form = QFormLayout()
        self.duration = QDoubleSpinBox(self); self.duration.setRange(0.01, 36000.0); self.duration.setDecimals(3)
        self.loop = QCheckBox("Loop the system")
        self.warmup = QDoubleSpinBox(self); self.warmup.setRange(0.0, 3600.0); self.warmup.setDecimals(3)
        self.fixed_step = QDoubleSpinBox(self); self.fixed_step.setRange(0.0001, 1.0); self.fixed_step.setDecimals(6)
        form.addRow("Duration", self.duration); form.addRow("Playback", self.loop); form.addRow("Warmup Seconds", self.warmup); form.addRow("Warmup Step", self.fixed_step); root.addLayout(form)
        self.emitters = QTableWidget(0, 4, self); self.emitters.setAccessibleName("Effect timeline emitters"); self.emitters.setHorizontalHeaderLabels(["Emitter", "Enabled", "Spawn Rate", "Lifetime"]); root.addWidget(self.emitters, 1)
        self._values: dict[str, Any] = {}; self._loading = False
        for widget in (self.duration, self.warmup, self.fixed_step): widget.valueChanged.connect(self._edited)
        self.loop.toggled.connect(self._edited); self.emitters.itemChanged.connect(self._edited)
        self.play_button.clicked.connect(lambda: self._request_playback("play"))
        self.pause_button.clicked.connect(lambda: self._request_playback("pause"))
        self.step_button.clicked.connect(lambda: self._request_playback("step"))
        self.reset_button.clicked.connect(lambda: self._request_playback("reset"))
        self.record_cache_button.clicked.connect(lambda: self._request_playback("start_cache"))
        self.stop_cache_button.clicked.connect(lambda: self._request_playback("stop_cache"))
        self.preview_fps.valueChanged.connect(lambda _value: self._request_playback("configure"))
        self.time_scale.valueChanged.connect(lambda _value: self._request_playback("configure"))
        self.deterministic.toggled.connect(lambda _value: self._request_playback("configure"))

    def load_settings(self, values: dict[str, Any]) -> None:
        self._values = deepcopy(values); self._loading = True; self.duration.setValue(float(values.get("duration", 5.0))); self.loop.setChecked(bool(values.get("loop", False)))
        warmup = dict(values.get("warmup") or {}); self.warmup.setValue(float(warmup.get("seconds", 0.0))); self.fixed_step.setValue(float(warmup.get("step_seconds", 1.0 / 30.0))); self.emitters.setRowCount(0)
        for emitter in values.get("emitters") or []:
            row = self.emitters.rowCount(); self.emitters.insertRow(row)
            for column, value in enumerate((emitter.get("name", "Emitter"), "Yes" if emitter.get("enabled", True) else "No", emitter.get("spawn_rate", 0.0), emitter.get("lifetime", 1.0))):
                item = QTableWidgetItem(str(value)); item.setFlags(item.flags() & ~Qt.ItemIsEditable); self.emitters.setItem(row, column, item)
        self._loading = False

    def settings(self) -> dict[str, Any]:
        return {"duration": self.duration.value(), "loop": self.loop.isChecked(), "warmup": {"seconds": self.warmup.value(), "step_seconds": self.fixed_step.value()}}

    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()

    def playback_settings(self) -> dict[str, Any]:
        return {
            "frame_rate": float(self.preview_fps.value()),
            "time_scale": float(self.time_scale.value()),
            "fixed_step": bool(self.deterministic.isChecked()),
        }

    def _request_playback(self, action: str) -> None:
        payload = self.playback_settings()
        self.playbackRequested.emit(str(action), payload)
        labels = {
            "play": "Playing in the existing Garden viewport.",
            "pause": "Garden FX preview paused.",
            "step": "Advanced one deterministic FX frame.",
            "reset": "Reset the Garden FX preview to its initial state.",
            "start_cache": "Recording deterministic cache frames from the Garden preview.",
            "stop_cache": "Stopped recording; captured frames remain available for bake/export.",
            "configure": f"Preview: {payload['frame_rate']:g} FPS at {payload['time_scale']:g}×.",
        }
        self.live_status.setText(labels.get(action, "Garden FX preview updated."))


class EffectScalabilityEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self)
        self.table = QTableWidget(0, 4, self); self.table.setHorizontalHeaderLabels(["Quality", "Spawn Scale", "Capacity Scale", "Disabled Emitter IDs"]); root.addWidget(self.table, 1)
        self._loading = False; self.table.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self.table.setRowCount(0)
        for quality, override in dict(values.get("quality_overrides") or {}).items():
            row = self.table.rowCount(); self.table.insertRow(row); data = dict(override)
            for column, value in enumerate((quality, data.get("spawn_scale", 1.0), data.get("capacity_scale", 1.0), ",".join(str(item) for item in data.get("disabled_emitters") or []))): self.table.setItem(row, column, QTableWidgetItem(str(value)))
        self._loading = False

    def settings(self) -> dict[str, Any]:
        return {"quality_overrides": {_table_text(self.table, row, 0): {"spawn_scale": _safe_float(_table_text(self.table, row, 1), 1.0), "capacity_scale": _safe_float(_table_text(self.table, row, 2), 1.0), "disabled_emitters": [item.strip() for item in _table_text(self.table, row, 3).split(",") if item.strip()]} for row in range(self.table.rowCount()) if _table_text(self.table, row, 0)}}

    def validation_issues(self) -> list[str]:
        issues = []
        for row in range(self.table.rowCount()):
            quality = _table_text(self.table, row, 0) or f"Row {row + 1}"
            spawn_text = _table_text(self.table, row, 1); capacity_text = _table_text(self.table, row, 2)
            if not _is_float(spawn_text) or not _is_float(capacity_text):
                issues.append(f"{quality} scalability values must be numeric.")
            elif float(spawn_text) <= 0 or float(capacity_text) <= 0:
                issues.append(f"{quality} scalability values must be greater than zero.")
        return issues

    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()
