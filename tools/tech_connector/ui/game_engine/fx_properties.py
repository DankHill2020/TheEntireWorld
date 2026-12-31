"""Preset-aware live properties inspector for Tech Connector FX systems."""

from __future__ import annotations

import time

import json
import random
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QProgressBar,
    QSpinBox,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tech_connector.game_engine.runtime.tc_effect_system_service import QUALITY_PROFILES, effect_preset_names
from tech_connector.game_engine.runtime.tc_exotic_simulation_service import EXOTIC_SIMULATION_PRESETS
from tech_connector.game_engine.runtime.tc_fx_workflow_service import FX_SOLVER_PROFILES
from tech_connector.game_engine.runtime.tc_simulation_ir_service import plan_simulation_backend, simulation_backend_statuses
from tech_connector.ui.design_system import component_stylesheet, set_status_state, set_ui_role
from tech_connector.ui.icons import configure_button
from tech_connector.ui.ux_polish import (
    ContextRecipeCard,
    WorkflowRecipe,
    apply_property_guidance,
    apply_widget_discoverability,
)


def _display_name(value: str) -> str:
    return str(value or "").replace("_", " ").strip().title()


class FxPropertiesDialog(QDialog):
    """Edit the active modular effect without hiding its advanced controls."""

    create_requested = Signal(str, str, int)
    parameter_changed = Signal(str, object)
    renderer_changed = Signal(str, str)
    solo_emitter_requested = Signal(str, bool)
    emitter_manipulation_requested = Signal(str, bool, bool)
    renderer_budget_changed = Signal(object)
    renderer_stats_requested = Signal()
    debug_capture_requested = Signal(object)
    preview_toggled = Signal(bool)
    bake_requested = Signal()
    reset_requested = Signal()
    simulation_lab_create_requested = Signal(str, str, int, int, str, float)
    simulation_lab_view_changed = Signal(object)

    def __init__(self, effect_system: Any = None, parent=None):
        super().__init__(parent)
        self.effect_system = effect_system
        self._updating = False
        self._target_upload_ms = 4.0
        self.telemetry_timer = QTimer(self)
        self.telemetry_timer.setInterval(1000)
        self.telemetry_timer.timeout.connect(self.renderer_stats_requested)
        self.setWindowTitle("FX Properties")
        self.setMinimumSize(620, 640)
        self.resize(700, 760)
        self.setStyleSheet(component_stylesheet())
        self._build_ui()
        self.set_effect_system(effect_system)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        title = QLabel("FX Properties")
        set_ui_role(title, "pageTitle")
        root.addWidget(title)
        subtitle = QLabel("Create an effect, tune its emitters live, then preview or bake the active timeline range.")
        subtitle.setWordWrap(True)
        set_ui_role(subtitle, "muted")
        root.addWidget(subtitle)

        self.workflow_guide = ContextRecipeCard(WorkflowRecipe(
            "How to build an effect",
            ("Choose a preset and Recreate", "Preview", "Drag the emitter in the viewport",
             "Tune the Performance tab", "Bake the approved range"),
            requires="No selection is required to create an effect. Select an emitter before editing or dragging it.",
            preview="Manipulate in viewport activates the emitter and live preview; turn off ‘Move existing particles’ to paint trails.",
            output="Bake makes the result deterministic for playback and export; the live setup remains editable.",
            tip="Start with Realtime quality and Automatic execution. Increase quality only after motion and collisions feel right.",
        ), self)
        root.addWidget(self.workflow_guide)

        self.property_tabs = QTabWidget(self)
        root.addWidget(self.property_tabs, 1)

        creation_panel = QFrame(self)
        set_ui_role(creation_panel, "panel")
        creation_form = QFormLayout(creation_panel)
        creation_form.setContentsMargins(12, 12, 12, 12)
        creation_form.setSpacing(8)

        self.preset_combo = QComboBox(creation_panel)
        for preset in effect_preset_names():
            self.preset_combo.addItem(_display_name(preset), preset)
        creation_form.addRow("Effect", self.preset_combo)

        self.quality_combo = QComboBox(creation_panel)
        quality_order = ("realtime", "high", "cinematic", "medium", "low", "mobile", "toony", "stylized", "retro")
        for quality in quality_order:
            profile = QUALITY_PROFILES[quality]
            self.quality_combo.addItem(
                f"{profile.name} · {profile.max_particles:,} particles · {profile.target_frame_ms:g} ms target",
                quality,
            )
        self.quality_combo.currentIndexChanged.connect(self._quality_changed)
        creation_form.addRow("Quality", self.quality_combo)
        self.quality_details = QLabel(creation_panel)
        self.quality_details.setWordWrap(True)
        set_ui_role(self.quality_details, "muted")
        creation_form.addRow("", self.quality_details)

        seed_row = QWidget(creation_panel)
        seed_layout = QHBoxLayout(seed_row)
        seed_layout.setContentsMargins(0, 0, 0, 0)
        seed_layout.setSpacing(6)
        self.seed_spin = QSpinBox(seed_row)
        self.seed_spin.setRange(0, 2_147_483_647)
        self.seed_spin.setValue(1)
        self.seed_spin.editingFinished.connect(self._seed_changed)
        seed_layout.addWidget(self.seed_spin, 1)
        randomize_btn = QPushButton("Randomize", seed_row)
        configure_button(randomize_btn, "sparkles", text="Randomize", tooltip="Choose a new deterministic variation seed.")
        randomize_btn.clicked.connect(lambda: self.seed_spin.setValue(random.randint(1, 2_147_483_647)))
        seed_layout.addWidget(randomize_btn)
        creation_form.addRow("Variation seed", seed_row)

        create_btn = QPushButton("Create effect", creation_panel)
        configure_button(create_btn, "sparkles", text="Create / Recreate", tooltip="Create this preset with the selected quality and seed.", role="primary")
        create_btn.clicked.connect(self._emit_create)
        creation_form.addRow("", create_btn)
        self.property_tabs.addTab(creation_panel, "Create")

        lab_panel = QFrame(self)
        set_ui_role(lab_panel, "panel")
        lab_form = QFormLayout(lab_panel)
        lab_form.setContentsMargins(12, 12, 12, 12)
        lab_form.setSpacing(8)
        lab_intro = QLabel(
            "Build scale-aware orbital, plasma, molecular, and exotic-matter simulations with explicit accuracy labels.",
            lab_panel,
        )
        lab_intro.setWordWrap(True)
        set_ui_role(lab_intro, "muted")
        lab_form.addRow(lab_intro)
        self.lab_preset_combo = QComboBox(lab_panel)
        for preset in EXOTIC_SIMULATION_PRESETS.values():
            self.lab_preset_combo.addItem(f"{preset.name} · {_display_name(preset.family)}", preset.preset_id)
        lab_form.addRow("Simulation", self.lab_preset_combo)
        self.lab_accuracy_combo = QComboBox(lab_panel)
        for accuracy in ("grounded", "approximation", "cinematic"):
            self.lab_accuracy_combo.addItem(_display_name(accuracy), accuracy)
        lab_form.addRow("Accuracy", self.lab_accuracy_combo)
        self.lab_particle_count = QSpinBox(lab_panel)
        self.lab_particle_count.setRange(2, 2_000_000)
        self.lab_particle_count.setValue(512)
        self.lab_particle_count.setSingleStep(128)
        lab_form.addRow("Particles", self.lab_particle_count)
        self.lab_interaction_method = QComboBox(lab_panel)
        self.lab_interaction_method.addItem("Automatic · exact nearby, tree at scale", "auto")
        self.lab_interaction_method.addItem("Exact · highest small-system accuracy", "exact")
        self.lab_interaction_method.addItem("Barnes–Hut · scalable approximation", "barnes_hut")
        lab_form.addRow("Long-range solve", self.lab_interaction_method)
        self.lab_opening_angle = QDoubleSpinBox(lab_panel)
        self.lab_opening_angle.setRange(0.1, 1.5)
        self.lab_opening_angle.setSingleStep(0.05)
        self.lab_opening_angle.setDecimals(2)
        self.lab_opening_angle.setValue(0.65)
        self.lab_opening_angle.setToolTip("Lower values are more accurate; higher values visit fewer tree nodes.")
        lab_form.addRow("Tree accuracy θ", self.lab_opening_angle)
        self.lab_seed_spin = QSpinBox(lab_panel)
        self.lab_seed_spin.setRange(0, 2_147_483_647)
        self.lab_seed_spin.setValue(1)
        lab_form.addRow("Deterministic seed", self.lab_seed_spin)
        view_row = QWidget(lab_panel)
        view_layout = QHBoxLayout(view_row)
        view_layout.setContentsMargins(0, 0, 0, 0)
        self.lab_field_lines = QCheckBox("Field lines", view_row)
        self.lab_field_lines.setChecked(True)
        self.lab_trails = QCheckBox("Trails", view_row)
        self.lab_trails.setChecked(True)
        self.lab_diagnostics = QCheckBox("Conservation", view_row)
        self.lab_diagnostics.setChecked(True)
        for control in (self.lab_field_lines, self.lab_trails, self.lab_diagnostics):
            control.toggled.connect(self._emit_simulation_lab_view)
            view_layout.addWidget(control)
        lab_form.addRow("Overlays", view_row)
        lab_create = QPushButton("Create physics lab", lab_panel)
        configure_button(
            lab_create, "sparkles", text="Create and preview",
            tooltip="Create the selected simulation, activate it, and begin live preview.", role="primary",
        )
        lab_create.clicked.connect(self._emit_simulation_lab_create)
        lab_form.addRow("", lab_create)
        self.property_tabs.addTab(lab_panel, "Physics Lab")
        self.lab_preset_combo.currentIndexChanged.connect(self._simulation_lab_preset_changed)
        self._simulation_lab_preset_changed()

        self.active_summary = QLabel("No active FX system")
        self.active_summary.setWordWrap(True)
        set_ui_role(self.active_summary, "status")
        root.addWidget(self.active_summary)

        emitter_panel = QFrame(self)
        set_ui_role(emitter_panel, "panel")
        emitter_form = QFormLayout(emitter_panel)
        emitter_form.setContentsMargins(12, 12, 12, 12)
        emitter_form.setSpacing(8)

        self.emitter_combo = QComboBox(emitter_panel)
        self.emitter_combo.currentIndexChanged.connect(self._emitter_selection_changed)
        emitter_form.addRow("Emitter", self.emitter_combo)

        self.emitter_enabled = QCheckBox("Enabled", emitter_panel)
        self.emitter_enabled.toggled.connect(lambda value: self._emit_emitter_property("enabled", bool(value)))
        emitter_form.addRow("State", self.emitter_enabled)

        self.spawn_rate = QDoubleSpinBox(emitter_panel)
        self.spawn_rate.setRange(0.0, 1_000_000.0)
        self.spawn_rate.setDecimals(2)
        self.spawn_rate.setSuffix(" / sec")
        self.spawn_rate.valueChanged.connect(lambda value: self._emit_emitter_property("spawn_rate", float(value)))
        emitter_form.addRow("Spawn rate", self.spawn_rate)

        self.burst_count = QSpinBox(emitter_panel)
        self.burst_count.setRange(0, 1_000_000)
        self.burst_count.valueChanged.connect(lambda value: self._emit_emitter_property("burst_count", int(value)))
        emitter_form.addRow("Burst", self.burst_count)

        self.emitter_particle_cap = QSpinBox(emitter_panel)
        self.emitter_particle_cap.setRange(0, 100_000)
        self.emitter_particle_cap.setSingleStep(500)
        self.emitter_particle_cap.setSpecialValueText("Use quality limit")
        self.emitter_particle_cap.valueChanged.connect(
            lambda value: self._emit_emitter_property("max_particles", int(value))
        )
        emitter_form.addRow("Emitter cap", self.emitter_particle_cap)

        self.update_rate_divisor = QSpinBox(emitter_panel)
        self.update_rate_divisor.setRange(1, 8)
        self.update_rate_divisor.setValue(1)
        self.update_rate_divisor.setSuffix("× frame interval")
        self.update_rate_divisor.valueChanged.connect(
            lambda value: self._emit_emitter_property("update_rate_divisor", int(value))
        )
        emitter_form.addRow("Update rate", self.update_rate_divisor)

        self.duration = QDoubleSpinBox(emitter_panel)
        self.duration.setRange(0.01, 86_400.0)
        self.duration.setDecimals(2)
        self.duration.setSuffix(" sec")
        self.duration.valueChanged.connect(lambda value: self._emit_emitter_property("duration", float(value)))
        emitter_form.addRow("Duration", self.duration)

        self.looping = QCheckBox("Loop continuously", emitter_panel)
        self.looping.toggled.connect(lambda value: self._emit_emitter_property("looping", bool(value)))
        emitter_form.addRow("Playback", self.looping)

        self.renderer_combo = QComboBox(emitter_panel)
        for label, renderer_type in (
            ("Sprite", "sprite"), ("Volume sprite", "volume_sprite"), ("Ribbon", "ribbon"),
            ("Beam", "beam"), ("Line", "line"), ("Mesh", "mesh"), ("Metaball", "metaball"),
            ("Decal", "decal"), ("Volume", "volume"),
        ):
            self.renderer_combo.addItem(label, renderer_type)
        self.renderer_combo.currentIndexChanged.connect(self._renderer_changed)
        emitter_form.addRow("Renderer", self.renderer_combo)

        self.solo_btn = QPushButton("Solo emitter", emitter_panel)
        self.solo_btn.setCheckable(True)
        configure_button(self.solo_btn, "layers", text="Solo emitter", tooltip="Temporarily mute every other emitter for focused tuning.")
        self.solo_btn.toggled.connect(self._solo_changed)
        emitter_form.addRow("Isolation", self.solo_btn)

        self.manipulate_emitter_btn = QPushButton("Manipulate in viewport", emitter_panel)
        self.manipulate_emitter_btn.setCheckable(True)
        configure_button(
            self.manipulate_emitter_btn, "move", text="Manipulate in viewport",
            tooltip="Activate this emitter, start preview, then drag its cyan viewport handle.", role="primary",
        )
        self.manipulate_emitter_btn.toggled.connect(self._toggle_emitter_manipulation)
        emitter_form.addRow("Interaction", self.manipulate_emitter_btn)

        self.carry_emitter_particles = QCheckBox("Move existing particles and trails", emitter_panel)
        self.carry_emitter_particles.setToolTip(
            "Leave off to paint a natural trail while dragging; enable to carry the whole emitted effect."
        )
        self.carry_emitter_particles.toggled.connect(self._manipulation_carry_changed)
        emitter_form.addRow("Drag behavior", self.carry_emitter_particles)
        self.property_tabs.addTab(emitter_panel, "Emitter")

        performance_title = QLabel("Performance budget")
        set_ui_role(performance_title, "sectionTitle")
        root.addWidget(performance_title)
        performance_panel = QFrame(self)
        set_ui_role(performance_panel, "panel")
        performance_form = QFormLayout(performance_panel)
        performance_form.setContentsMargins(12, 12, 12, 12)
        performance_form.setSpacing(8)

        self.performance_preset = QComboBox(performance_panel)
        self.performance_preset.addItem("Balanced desktop", "balanced")
        self.performance_preset.addItem("Cinematic", "cinematic")
        self.performance_preset.addItem("Fast realtime", "fast")
        self.performance_preset.addItem("Competitive / low latency", "competitive")
        self.performance_preset.addItem("Mobile", "mobile")
        self.performance_preset.currentIndexChanged.connect(self._apply_performance_preset)
        performance_form.addRow("Preset", self.performance_preset)

        self.adaptive_budget = QCheckBox("Adapt particle counts to hold the frame budget", performance_panel)
        self.adaptive_budget.setChecked(True)
        performance_form.addRow("Adaptive", self.adaptive_budget)

        self.upload_budget_ms = QDoubleSpinBox(performance_panel)
        self.upload_budget_ms.setRange(0.25, 33.0)
        self.upload_budget_ms.setDecimals(2)
        self.upload_budget_ms.setValue(4.0)
        self.upload_budget_ms.setSuffix(" ms")
        performance_form.addRow("GPU upload target", self.upload_budget_ms)

        self.particle_budget = QSpinBox(performance_panel)
        self.particle_budget.setRange(100, 100_000)
        self.particle_budget.setSingleStep(1000)
        self.particle_budget.setValue(20_000)
        self.particle_budget.setSuffix(" / stream")
        performance_form.addRow("Particle budget", self.particle_budget)

        self.mesh_budget = QSpinBox(performance_panel)
        self.mesh_budget.setRange(100, 250_000)
        self.mesh_budget.setSingleStep(1000)
        self.mesh_budget.setValue(50_000)
        self.mesh_budget.setSuffix(" instances")
        performance_form.addRow("Mesh budget", self.mesh_budget)

        self.cull_distance = QDoubleSpinBox(performance_panel)
        self.cull_distance.setRange(0.0, 100_000.0)
        self.cull_distance.setDecimals(1)
        self.cull_distance.setValue(250.0)
        self.cull_distance.setSuffix(" scene units")
        self.cull_distance.setSpecialValueText("No distance culling")
        performance_form.addRow("Cull distance", self.cull_distance)

        budget_actions = QWidget(performance_panel)
        budget_actions_layout = QHBoxLayout(budget_actions)
        budget_actions_layout.setContentsMargins(0, 0, 0, 0)
        budget_actions_layout.setSpacing(6)
        apply_budget_btn = QPushButton("Apply budget", budget_actions)
        configure_button(apply_budget_btn, "check", text="Apply budget", tooltip="Apply these limits to the live GPU renderer.", role="primary")
        apply_budget_btn.clicked.connect(self._emit_renderer_budget)
        budget_actions_layout.addWidget(apply_budget_btn)
        refresh_stats_btn = QPushButton("Refresh stats", budget_actions)
        configure_button(refresh_stats_btn, "refresh", text="Refresh stats", tooltip="Read current particle, draw-call, and upload telemetry.")
        refresh_stats_btn.clicked.connect(self.renderer_stats_requested)
        budget_actions_layout.addWidget(refresh_stats_btn)
        budget_actions_layout.addStretch(1)
        performance_form.addRow("", budget_actions)

        self.budget_pressure = QProgressBar(performance_panel)
        self.budget_pressure.setRange(0, 100)
        self.budget_pressure.setValue(0)
        self.budget_pressure.setFormat("Waiting for renderer telemetry")
        performance_form.addRow("Budget pressure", self.budget_pressure)
        self.telemetry_label = QLabel("Preview the effect to collect live renderer statistics.", performance_panel)
        self.telemetry_label.setWordWrap(True)
        set_ui_role(self.telemetry_label, "muted")
        performance_form.addRow("", self.telemetry_label)
        self.property_tabs.addTab(performance_panel, "Performance")

        debug_panel = QFrame(self)
        set_ui_role(debug_panel, "panel")
        debug_layout = QVBoxLayout(debug_panel)
        debug_layout.setContentsMargins(12, 12, 12, 12)
        debug_layout.setSpacing(8)
        debug_intro = QLabel(
            "Capture the native runtime timeline, pause on a measurable condition, and inspect exact particle and emitter state.",
            debug_panel,
        )
        debug_intro.setWordWrap(True)
        set_ui_role(debug_intro, "muted")
        debug_layout.addWidget(debug_intro)

        debug_controls = QFrame(debug_panel)
        debug_form = QFormLayout(debug_controls)
        debug_form.setContentsMargins(0, 0, 0, 0)
        debug_form.setSpacing(6)
        self.debug_frames = QSpinBox(debug_controls)
        self.debug_frames.setRange(1, 600)
        self.debug_frames.setValue(60)
        debug_form.addRow("Frames", self.debug_frames)
        self.debug_particle_limit = QSpinBox(debug_controls)
        self.debug_particle_limit.setRange(0, 10_000)
        self.debug_particle_limit.setValue(256)
        debug_form.addRow("Particle rows", self.debug_particle_limit)
        breakpoint_row = QWidget(debug_controls)
        breakpoint_layout = QHBoxLayout(breakpoint_row)
        breakpoint_layout.setContentsMargins(0, 0, 0, 0)
        breakpoint_layout.setSpacing(6)
        self.debug_breakpoint_enabled = QCheckBox("Pause when", breakpoint_row)
        breakpoint_layout.addWidget(self.debug_breakpoint_enabled)
        self.debug_breakpoint_metric = QComboBox(breakpoint_row)
        for label, value in (
            ("Live particles", "alive_particles"),
            ("Budget pressure", "budget_pressure"),
            ("Rejected spawns", "budget_rejected_spawns"),
            ("Events", "event_count"),
            ("Collisions", "collision_count"),
            ("Frame time (ms)", "frame_ms"),
        ):
            self.debug_breakpoint_metric.addItem(label, value)
        breakpoint_layout.addWidget(self.debug_breakpoint_metric, 1)
        self.debug_breakpoint_operator = QComboBox(breakpoint_row)
        for operator in (">=", ">", "==", "!=", "<", "<="):
            self.debug_breakpoint_operator.addItem(operator, operator)
        breakpoint_layout.addWidget(self.debug_breakpoint_operator)
        self.debug_breakpoint_value = QDoubleSpinBox(breakpoint_row)
        self.debug_breakpoint_value.setRange(-1_000_000_000.0, 1_000_000_000.0)
        self.debug_breakpoint_value.setDecimals(3)
        self.debug_breakpoint_value.setValue(1.0)
        breakpoint_layout.addWidget(self.debug_breakpoint_value)
        debug_form.addRow("Breakpoint", breakpoint_row)
        debug_layout.addWidget(debug_controls)

        capture_debug = QPushButton("Capture runtime trace", debug_panel)
        configure_button(
            capture_debug,
            "search",
            text="Capture runtime trace",
            tooltip="Run a bounded deterministic copy of the active effect and inspect its frames.",
            role="primary",
        )
        capture_debug.clicked.connect(self._emit_debug_capture)
        debug_layout.addWidget(capture_debug)
        self.debug_status = QLabel("Capture a trace to see frame time, particle pressure, events, and emitter state.", debug_panel)
        self.debug_status.setWordWrap(True)
        set_ui_role(self.debug_status, "muted")
        debug_layout.addWidget(self.debug_status)
        self.debug_tree = QTreeWidget(debug_panel)
        self.debug_tree.setColumnCount(4)
        self.debug_tree.setHeaderLabels(["Frame / Emitter", "Particles", "Frame ms", "Events"])
        self.debug_tree.setAlternatingRowColors(True)
        debug_layout.addWidget(self.debug_tree, 1)
        self.property_tabs.addTab(debug_panel, "Debug")

        advanced_panel = QWidget(self)
        advanced_layout = QVBoxLayout(advanced_panel)
        advanced_layout.setContentsMargins(12, 12, 12, 12)
        advanced_layout.setSpacing(8)
        advanced_title = QLabel("Advanced module properties")
        set_ui_role(advanced_title, "sectionTitle")
        advanced_layout.addWidget(advanced_title)
        advanced_help = QLabel("Double-click a value to edit it. Lists and vectors use JSON, for example [0, 1, 0].")
        advanced_help.setWordWrap(True)
        set_ui_role(advanced_help, "muted")
        advanced_layout.addWidget(advanced_help)

        self.module_tree = QTreeWidget(self)
        self.module_tree.setColumnCount(3)
        self.module_tree.setHeaderLabels(["Module", "Property", "Value"])
        self.module_tree.setAlternatingRowColors(True)
        self.module_tree.setRootIsDecorated(False)
        self.module_tree.itemChanged.connect(self._module_value_changed)
        advanced_layout.addWidget(self.module_tree, 1)
        self.property_tabs.addTab(advanced_panel, "Advanced")

        workflow_panel = QFrame(self)
        set_ui_role(workflow_panel, "panel")
        workflow_layout = QVBoxLayout(workflow_panel)
        workflow_layout.setContentsMargins(12, 12, 12, 12)
        workflow_layout.setSpacing(8)
        workflow_form = QFormLayout()

        self.solver_profile_combo = QComboBox(workflow_panel)
        for profile in FX_SOLVER_PROFILES.values():
            self.solver_profile_combo.addItem(profile.name, profile.profile_id)
        self.solver_profile_combo.currentIndexChanged.connect(self._solver_profile_changed)
        workflow_form.addRow("Solver", self.solver_profile_combo)

        self.backend_combo = QComboBox(workflow_panel)
        self.backend_combo.addItem("Automatic", "auto")
        self.backend_combo.setToolTip(
            "Automatic starts with the native CPU solver. Choose another solver to prefer it for this effect. "
            "Play the preview to see which solver ran and why it changed."
        )
        for status in simulation_backend_statuses():
            device = str(status["execution_device"]).upper()
            state = "ready" if status["available"] else "fallback"
            self.backend_combo.addItem(
                f"{_display_name(status['backend_id'])} · {device} · {state}", status["backend_id"]
            )
        self.backend_combo.currentIndexChanged.connect(self._backend_preference_changed)
        workflow_form.addRow("Execution", self.backend_combo)
        self.initialize_gpu_btn = QPushButton("Initialize GPU compute", workflow_panel)
        configure_button(
            self.initialize_gpu_btn, "sparkles", text="Initialize GPU compute",
            tooltip="Probe and activate the qualified native D3D11 compute executor.",
        )
        self.initialize_gpu_btn.clicked.connect(self._initialize_gpu_backend)
        workflow_form.addRow("GPU", self.initialize_gpu_btn)
        workflow_layout.addLayout(workflow_form)

        self.backend_status = QLabel(workflow_panel)
        self.backend_status.setWordWrap(True)
        set_ui_role(self.backend_status, "status")
        workflow_layout.addWidget(self.backend_status)

        self.workflow_tree = QTreeWidget(workflow_panel)
        self.workflow_tree.setColumnCount(3)
        self.workflow_tree.setHeaderLabels(["Stage", "State", "Purpose"])
        self.workflow_tree.setRootIsDecorated(False)
        self.workflow_tree.setAlternatingRowColors(True)
        workflow_layout.addWidget(self.workflow_tree, 1)

        controls_title = QLabel("Artist controls", workflow_panel)
        set_ui_role(controls_title, "sectionTitle")
        workflow_layout.addWidget(controls_title)
        self.solver_controls_tree = QTreeWidget(workflow_panel)
        self.solver_controls_tree.setColumnCount(3)
        self.solver_controls_tree.setHeaderLabels(["Property", "Value", "Purpose"])
        self.solver_controls_tree.setRootIsDecorated(False)
        self.solver_controls_tree.setAlternatingRowColors(True)
        self.solver_controls_tree.itemChanged.connect(self._solver_control_changed)
        workflow_layout.addWidget(self.solver_controls_tree, 1)

        workflow_help = QLabel(
            "Simulation, secondary FX, surfacing, and caching stay separate so expensive stages can be previewed, "
            "checkpointed, or rebuilt independently.", workflow_panel
        )
        workflow_help.setWordWrap(True)
        set_ui_role(workflow_help, "muted")
        workflow_layout.addWidget(workflow_help)
        self.property_tabs.addTab(workflow_panel, "Pipeline")

        actions = QHBoxLayout()
        self.preview_btn = QPushButton("Preview", self)
        self.preview_btn.setCheckable(True)
        configure_button(self.preview_btn, "play", text="Preview", tooltip="Play or pause the live effect preview.", role="primary")
        self.preview_btn.toggled.connect(self._preview_changed)
        actions.addWidget(self.preview_btn)

        reset_btn = QPushButton("Reset", self)
        configure_button(reset_btn, "refresh", text="Reset", tooltip="Reset the active simulation to its initial state.")
        reset_btn.clicked.connect(self.reset_requested)
        actions.addWidget(reset_btn)

        bake_btn = QPushButton("Bake", self)
        configure_button(bake_btn, "save", text="Bake range", tooltip="Bake the active effect across the timeline range.")
        bake_btn.clicked.connect(self.bake_requested)
        actions.addWidget(bake_btn)
        actions.addStretch(1)

        close_btn = QPushButton("Close", self)
        configure_button(close_btn, "close", text="Close", tooltip="Close FX properties.")
        close_btn.clicked.connect(self.close)
        actions.addWidget(close_btn)
        root.addLayout(actions)
        self._update_quality_details()
        self._apply_field_guidance()
        apply_widget_discoverability(self)

    def _apply_field_guidance(self) -> None:
        apply_property_guidance(
            self.spawn_rate, "How many particles this emitter creates each second.",
            safe_start="Raise it slowly while previewing.", consequence="Large values increase simulation and rendering cost.",
        )
        apply_property_guidance(
            self.burst_count, "Particles emitted instantly when the emitter starts.",
            safe_start="Use 0 for continuous effects; small bursts for impacts.", consequence="A large burst can create a one-frame performance spike.",
        )
        apply_property_guidance(
            self.update_rate_divisor, "Updates this emitter less often to save simulation time.",
            safe_start="1 for hero motion; 2 for background effects.", consequence="Higher values can make fast motion look stepped.",
        )
        apply_property_guidance(
            self.adaptive_budget, "Automatically scales particle work to protect the frame-time target.",
            safe_start="Leave enabled during interactive work.", consequence="Counts may vary slightly as the scene load changes.",
        )
        apply_property_guidance(
            self.upload_budget_ms, "Maximum frame time targeted for sending live FX data to the GPU.",
            safe_start="4 ms for desktop; 2 ms for low-latency work.", consequence="A larger value permits denser effects but leaves less time for the rest of the frame.",
        )
        apply_property_guidance(
            self.cull_distance, "Stops rendering this effect after the chosen camera distance.",
            safe_start="Use the smallest distance that still covers the shot.", consequence="Zero disables distance culling and can waste GPU work.",
        )
        apply_property_guidance(
            self.lab_opening_angle, "Balances long-range interaction accuracy against tree-solver speed.",
            safe_start="0.65 for exploration; reduce toward 0.4 for validation.", consequence="Lower values are more accurate and more expensive.",
        )
        apply_property_guidance(
            self.backend_combo, "Chooses where simulation work executes.",
            safe_start="Automatic uses qualified GPU compute and falls back explicitly.", consequence="Forced backends can be unavailable on another machine.",
        )

    def set_effect_system(self, effect_system: Any) -> None:
        self.effect_system = effect_system
        self._updating = True
        try:
            self.emitter_combo.clear()
            if effect_system is None:
                self.active_summary.setText("No active FX system · choose a preset above to begin")
                self.active_summary.setProperty("statusState", "")
                set_ui_role(self.active_summary, "status")
                self.manipulate_emitter_btn.setChecked(False)
                self.manipulate_emitter_btn.setText("Manipulate in viewport")
                self._manipulated_emitter_id = ""
                self._set_editor_enabled(False)
                self.module_tree.clear()
                return
            set_status_state(self.active_summary, "ok", (
                f"{effect_system.name} · {len(effect_system.emitters)} emitters · "
                f"{_display_name(effect_system.quality)} quality · seed {effect_system.deterministic_seed}"
            ))
            quality_index = self.quality_combo.findData(str(effect_system.quality))
            if quality_index >= 0:
                self.quality_combo.setCurrentIndex(quality_index)
            self.seed_spin.setValue(int(effect_system.deterministic_seed))
            for emitter in effect_system.emitters:
                self.emitter_combo.addItem(emitter.name, emitter.emitter_id)
            self._set_editor_enabled(bool(effect_system.emitters))
        finally:
            self._updating = False
        self._load_selected_emitter()
        self._load_workflow()

    def set_previewing(self, previewing: bool) -> None:
        self.preview_btn.blockSignals(True)
        self.preview_btn.setChecked(bool(previewing))
        self.preview_btn.setText("Pause" if previewing else "Preview")
        self.preview_btn.blockSignals(False)
        if previewing:
            self.telemetry_timer.start()
        else:
            self.telemetry_timer.stop()

    def _set_editor_enabled(self, enabled: bool) -> None:
        for control in (
            self.emitter_combo,
            self.emitter_enabled,
            self.spawn_rate,
            self.burst_count,
            self.emitter_particle_cap,
            self.update_rate_divisor,
            self.duration,
            self.looping,
            self.renderer_combo,
            self.solo_btn,
            self.manipulate_emitter_btn,
            self.carry_emitter_particles,
            self.module_tree,
            self.solver_profile_combo,
            self.backend_combo,
            self.initialize_gpu_btn,
            self.workflow_tree,
            self.solver_controls_tree,
            self.preview_btn,
        ):
            control.setEnabled(enabled)

    def _load_workflow(self) -> None:
        self.workflow_tree.clear()
        self.solver_controls_tree.clear()
        if self.effect_system is None:
            set_status_state(self.backend_status, "warning", "Create an effect to inspect its solver pipeline.")
            return
        self._updating = True
        try:
            solver_id = str(getattr(self.effect_system, "solver_profile", "particle_realtime"))
            solver_index = self.solver_profile_combo.findData(solver_id)
            if solver_index >= 0:
                self.solver_profile_combo.setCurrentIndex(solver_index)
            backend = str(getattr(self.effect_system, "backend_preference", "auto"))
            backend_index = self.backend_combo.findData(backend)
            if backend_index >= 0:
                self.backend_combo.setCurrentIndex(backend_index)
            workflow = dict(getattr(self.effect_system, "workflow", {}) or {})
            for stage in workflow.get("stages", []):
                detail = str(stage.get("detail", ""))
                if stage.get("optional"):
                    detail = f"Optional · {detail}"
                if stage.get("cacheable"):
                    detail = f"Cacheable · {detail}"
                self.workflow_tree.addTopLevelItem(QTreeWidgetItem([
                    str(stage.get("label", stage.get("stage_id", "Stage"))),
                    _display_name(str(stage.get("state", "ready"))),
                    detail,
                ]))
            self.workflow_tree.resizeColumnToContents(0)
            self.workflow_tree.resizeColumnToContents(1)
            profile = FX_SOLVER_PROFILES.get(solver_id)
            parameters = dict(getattr(self.effect_system, "parameters", {}) or {})
            if profile is not None:
                for control in profile.controls:
                    parameter_name = f"solver_{control.control_id}"
                    value = parameters.get(parameter_name, control.default)
                    label = f"{control.label} ({control.unit})" if control.unit else control.label
                    item = QTreeWidgetItem([label, self._format_value(value), control.help_text])
                    item.setData(1, Qt.UserRole, f"parameters.{parameter_name}")
                    item.setData(1, Qt.UserRole + 1, value)
                    item.setData(1, Qt.UserRole + 2, (control.minimum, control.maximum))
                    item.setFlags(item.flags() | Qt.ItemIsEditable)
                    self.solver_controls_tree.addTopLevelItem(item)
            self.solver_controls_tree.resizeColumnToContents(0)
            self.solver_controls_tree.resizeColumnToContents(1)
            self._update_backend_status()
        finally:
            self._updating = False

    def _update_backend_status(self) -> None:
        self._last_solver_summary = None
        requested = str(self.backend_combo.currentData() or "auto")
        workflow = getattr(self.effect_system, "workflow", {}) or {}
        domain = (workflow.get("solver") or {}).get("domain")
        plan = plan_simulation_backend(["effect", domain] if domain else ["effect"], backend=requested)
        name = _display_name(plan["planned_backend"])
        device = plan["execution_device"].upper()
        prefix = "Automatic · " if requested == "auto" else ""
        reasons = " ".join(item["message"] for item in plan["diagnostics"])
        set_status_state(
            self.backend_status, "warning" if reasons else "ok",
            f"{prefix}{device} preview planned with {name}. {reasons or 'Press Play to see which solver runs.'}",
        )

    def _refresh_backend_options(self) -> None:
        selected = str(self.backend_combo.currentData() or "auto")
        statuses = {status["backend_id"]: status for status in simulation_backend_statuses()}
        for index in range(1, self.backend_combo.count()):
            backend_id = str(self.backend_combo.itemData(index))
            status = statuses.get(backend_id, {})
            device = str(status.get("execution_device", "cpu")).upper()
            state = "ready" if status.get("available") else "fallback"
            self.backend_combo.setItemText(index, f"{_display_name(backend_id)} · {device} · {state}")
        selected_index = self.backend_combo.findData(selected)
        if selected_index >= 0:
            self.backend_combo.setCurrentIndex(selected_index)

    def _initialize_gpu_backend(self) -> None:
        try:
            from tech_connector.game_engine.runtime.tc_gpu_compute_service import install_native_gpu_backend
            service = install_native_gpu_backend()
        except Exception as error:
            set_status_state(self.backend_status, "error", f"GPU compute initialization failed · {error}")
            return
        self._refresh_backend_options()
        gpu_index = self.backend_combo.findData("gpu_compute")
        if gpu_index >= 0:
            if gpu_index == self.backend_combo.currentIndex():
                self._backend_preference_changed()
            else:
                self.backend_combo.setCurrentIndex(gpu_index)
        set_status_state(
            self.backend_status, "ok",
            f"GPU compute ready · {service.device_description} · qualified particle integration stage.",
        )

    def _solver_profile_changed(self) -> None:
        if self._updating or self.effect_system is None:
            return
        self.parameter_changed.emit("solver_profile", str(self.solver_profile_combo.currentData()))
        QTimer.singleShot(0, self._load_workflow)

    def _backend_preference_changed(self) -> None:
        self._update_backend_status()
        if self._updating or self.effect_system is None:
            return
        self.parameter_changed.emit("backend_preference", str(self.backend_combo.currentData()))
        QTimer.singleShot(0, self._load_workflow)

    def _solver_control_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating or column != 1:
            return
        path = str(item.data(1, Qt.UserRole) or "")
        original = item.data(1, Qt.UserRole + 1)
        limits = item.data(1, Qt.UserRole + 2) or (float("-inf"), float("inf"))
        try:
            value = float(item.text(1))
            value = max(float(limits[0]), min(float(limits[1]), value))
        except (TypeError, ValueError):
            self._updating = True
            item.setText(1, self._format_value(original))
            self._updating = False
            return
        item.setData(1, Qt.UserRole + 1, value)
        self._updating = True
        item.setText(1, self._format_value(value))
        self._updating = False
        self.parameter_changed.emit(path, value)

    def _emit_create(self) -> None:
        self.create_requested.emit(
            str(self.preset_combo.currentData()),
            str(self.quality_combo.currentData()),
            int(self.seed_spin.value()),
        )

    def _emit_simulation_lab_create(self) -> None:
        self.simulation_lab_create_requested.emit(
            str(self.lab_preset_combo.currentData()),
            str(self.lab_accuracy_combo.currentData()),
            int(self.lab_seed_spin.value()),
            int(self.lab_particle_count.value()),
            str(self.lab_interaction_method.currentData()),
            float(self.lab_opening_angle.value()),
        )

    def _simulation_lab_preset_changed(self) -> None:
        preset_id = str(self.lab_preset_combo.currentData() or "")
        preset = EXOTIC_SIMULATION_PRESETS.get(preset_id)
        if preset is not None:
            accuracy_index = self.lab_accuracy_combo.findData(preset.accuracy)
            if accuracy_index >= 0:
                self.lab_accuracy_combo.setCurrentIndex(accuracy_index)
        defaults = {
            "binary_star": 2, "asteroid_ring": 512, "accretion_disk": 1500,
            "roche_breakup": 64, "stellar_merger": 2, "magnetosphere": 384,
            "pic_double_layer": 96, "aurora_curtain": 160, "plasma_jet": 192,
            "molecular_gas": 125, "ferrofluid_lab": 256,
        }
        self.lab_particle_count.setValue(defaults.get(preset_id, 512))

    def _emit_simulation_lab_view(self) -> None:
        self.simulation_lab_view_changed.emit({
            "field_lines": bool(self.lab_field_lines.isChecked()),
            "trails": bool(self.lab_trails.isChecked()),
            "conservation": bool(self.lab_diagnostics.isChecked()),
        })

    def _quality_changed(self) -> None:
        self._update_quality_details()
        if not self._updating and self.effect_system is not None:
            self.parameter_changed.emit("quality", str(self.quality_combo.currentData()))

    def _seed_changed(self) -> None:
        if not self._updating and self.effect_system is not None:
            self.parameter_changed.emit("deterministic_seed", int(self.seed_spin.value()))

    def _update_quality_details(self) -> None:
        quality = str(self.quality_combo.currentData() or "high")
        profile = QUALITY_PROFILES.get(quality, QUALITY_PROFILES["high"])
        features = []
        features.append("dynamic lights" if profile.enable_lights else "lights disabled")
        features.append("volumes" if profile.enable_volumes else "volumes disabled")
        features.append(f"{profile.solver_substeps} solver step{'s' if profile.solver_substeps != 1 else ''}")
        self.quality_details.setText(
            f"{profile.spawn_scale:g}× spawn density · {profile.render_scale:g}× render scale · "
            f"{', '.join(features)} · {profile.art_style} style"
        )

    def _selected_emitter(self) -> Any:
        if self.effect_system is None:
            return None
        emitter_id = str(self.emitter_combo.currentData() or "")
        return next((emitter for emitter in self.effect_system.emitters if emitter.emitter_id == emitter_id), None)

    def _load_selected_emitter(self) -> None:
        if self._updating:
            return
        emitter = self._selected_emitter()
        self._updating = True
        try:
            self.module_tree.clear()
            if emitter is None:
                self.renderer_label.setText("—")
                return
            self.emitter_enabled.setChecked(bool(emitter.enabled))
            self.spawn_rate.setValue(float(emitter.spawn_rate))
            self.burst_count.setValue(int(emitter.burst_count))
            self.emitter_particle_cap.setValue(int(getattr(emitter, "max_particles", 0)))
            self.update_rate_divisor.setValue(max(1, int(getattr(emitter, "update_rate_divisor", 1))))
            self.duration.setValue(float(emitter.duration))
            self.looping.setChecked(bool(emitter.looping))
            renderer = dict(emitter.renderer or {})
            renderer_type = str(renderer.get("type") or "sprite")
            renderer_index = self.renderer_combo.findData(renderer_type)
            if renderer_index < 0:
                self.renderer_combo.addItem(_display_name(renderer_type), renderer_type)
                renderer_index = self.renderer_combo.count() - 1
            self.renderer_combo.setCurrentIndex(renderer_index)
            self.solo_btn.setChecked(False)
            for module in emitter.modules:
                for name, value in module.parameters.items():
                    item = QTreeWidgetItem([_display_name(module.module_type), _display_name(name), self._format_value(value)])
                    item.setData(2, Qt.UserRole, f"emitter.{emitter.emitter_id}.module.{module.module_type}.{name}")
                    item.setData(2, Qt.UserRole + 1, value)
                    item.setFlags(item.flags() | Qt.ItemIsEditable)
                    self.module_tree.addTopLevelItem(item)
            self.module_tree.resizeColumnToContents(0)
            self.module_tree.resizeColumnToContents(1)
        finally:
            self._updating = False

    def _emitter_selection_changed(self) -> None:
        if self._updating:
            return
        previous = str(getattr(self, "_manipulated_emitter_id", "") or "")
        self._load_selected_emitter()
        if not self.manipulate_emitter_btn.isChecked():
            return
        emitter = self._selected_emitter()
        current = str(getattr(emitter, "emitter_id", "") or "")
        if previous and previous != current:
            self.emitter_manipulation_requested.emit(previous, False, False)
        if current:
            self._manipulated_emitter_id = current
            self.emitter_manipulation_requested.emit(
                current, True, bool(self.carry_emitter_particles.isChecked())
            )

    def _toggle_emitter_manipulation(self, active: bool) -> None:
        if self._updating:
            return
        emitter = self._selected_emitter()
        emitter_id = str(getattr(emitter, "emitter_id", "") or "")
        if active and emitter_id:
            self._manipulated_emitter_id = emitter_id
            self.manipulate_emitter_btn.setText("Stop manipulating")
            self.emitter_manipulation_requested.emit(
                emitter_id, True, bool(self.carry_emitter_particles.isChecked())
            )
            return
        emitter_id = str(getattr(self, "_manipulated_emitter_id", "") or emitter_id)
        self._manipulated_emitter_id = ""
        self.manipulate_emitter_btn.setText("Manipulate in viewport")
        if emitter_id:
            self.emitter_manipulation_requested.emit(emitter_id, False, False)

    def _manipulation_carry_changed(self, carry: bool) -> None:
        if self._updating or not self.manipulate_emitter_btn.isChecked():
            return
        emitter_id = str(getattr(self, "_manipulated_emitter_id", "") or "")
        if emitter_id:
            self.emitter_manipulation_requested.emit(emitter_id, True, bool(carry))

    def _emit_emitter_property(self, name: str, value: Any) -> None:
        if self._updating:
            return
        emitter_id = str(self.emitter_combo.currentData() or "")
        if emitter_id:
            self.parameter_changed.emit(f"emitter.{emitter_id}.{name}", value)

    def _renderer_changed(self) -> None:
        if self._updating:
            return
        emitter_id = str(self.emitter_combo.currentData() or "")
        renderer_type = str(self.renderer_combo.currentData() or "sprite")
        if emitter_id:
            self.renderer_changed.emit(emitter_id, renderer_type)

    def _solo_changed(self, soloed: bool) -> None:
        if self._updating:
            return
        emitter_id = str(self.emitter_combo.currentData() or "")
        if emitter_id:
            self.solo_emitter_requested.emit(emitter_id, bool(soloed))

    def _emit_renderer_budget(self) -> None:
        self._target_upload_ms = float(self.upload_budget_ms.value())
        budget = {
            "target_upload_ms": self._target_upload_ms,
            "particle_budget": int(self.particle_budget.value()),
            "mesh_instance_budget": int(self.mesh_budget.value()),
            "cull_distance": float(self.cull_distance.value()),
            "adaptive": bool(self.adaptive_budget.isChecked()),
        }
        self.renderer_budget_changed.emit(budget)
        if self.effect_system is not None:
            self.parameter_changed.emit("performance_contract.target_frame_ms", self._target_upload_ms)
            self.parameter_changed.emit("performance_contract.maximum_particles", budget["particle_budget"])
            self.parameter_changed.emit("performance_contract.adaptive", budget["adaptive"])

    def _apply_performance_preset(self) -> None:
        presets = {
            "balanced": (4.0, 20_000, 50_000, 250.0, True),
            "cinematic": (8.0, 75_000, 150_000, 1000.0, True),
            "fast": (2.5, 10_000, 24_000, 180.0, True),
            "competitive": (1.5, 5_000, 12_000, 120.0, True),
            "mobile": (1.0, 3_500, 8_000, 80.0, True),
        }
        target, particles, meshes, distance, adaptive = presets[str(self.performance_preset.currentData() or "balanced")]
        self.upload_budget_ms.setValue(target)
        self.particle_budget.setValue(particles)
        self.mesh_budget.setValue(meshes)
        self.cull_distance.setValue(distance)
        self.adaptive_budget.setChecked(adaptive)

    def set_performance_budget(self, budget: dict[str, Any]) -> None:
        values = dict(budget or {})
        self._target_upload_ms = float(values.get("target_upload_ms", 4.0))
        self.upload_budget_ms.setValue(self._target_upload_ms)
        self.particle_budget.setValue(int(values.get("particle_budget_per_stream", values.get("particle_budget", 20_000))))
        self.mesh_budget.setValue(int(values.get("mesh_instance_budget", 50_000)))
        self.cull_distance.setValue(float(values.get("cull_distance", 250.0)))
        self.adaptive_budget.setChecked(bool(values.get("adaptive", True)))

    def set_renderer_stats(self, stats: dict[str, Any]) -> None:
        values = dict(stats or {})
        rendered = int(values.get("total_rendered", 0))
        draw_calls = int(values.get("draw_calls", 0))
        dropped = int(values.get("total_dropped", 0))
        upload_ms = float(values.get("upload_ema_ms", values.get("total_upload_ms", 0.0)))
        target = max(0.01, float(self._target_upload_ms))
        pressure = max(0, min(100, int(round(upload_ms / target * 100.0))))
        self.budget_pressure.setValue(pressure)
        self.budget_pressure.setFormat(f"{upload_ms:.2f} / {target:.2f} ms · {pressure}%")
        self.telemetry_label.setText(
            f"{rendered:,} particles rendered · {draw_calls} draw calls · "
            f"{dropped:,} culled or budget-limited · "
            f"{'within budget' if upload_ms <= target else 'over budget; adaptive scaling recommended'}"
        )

    def set_execution_telemetry(self, telemetry: dict[str, Any]) -> None:
        values = dict(telemetry or {})
        if "execution_backend" in values:
            receipt = values.get("backend_receipt") or {}
            reasons = receipt.get("fallback_reasons") or []
            actual = _display_name(str(values["execution_backend"]))
            count = int(values.get("particle_count", 0))
            summary = (actual, bool(values.get("resident_output")), tuple(reasons), count == 0)
            now = time.monotonic()
            if summary == getattr(self, "_last_solver_summary", None) and now - self._last_solver_time < 0.2:
                return
            self._last_solver_summary, self._last_solver_time = summary, now
            message = f"Running on {actual} · {count:,} particles · {float(values.get('elapsed_ms', 0)):.2f} ms"
            if values.get("execution_device") == "gpu":
                if receipt.get("dispatch_telemetry", {}).get("workgroups") == 0:
                    message += " · No GPU work this tick"
                else:
                    message += " · Output on GPU" if values.get("resident_output") else " · Output copied to CPU"
            if reasons:
                message += " · " + " ".join(map(str, reasons))
            state = "warning" if reasons else "ok"
            if self.backend_status.property("statusState") == state:
                self.backend_status.setText(message)
            else:
                set_status_state(self.backend_status, state, message)
            return
        backend = str(values.get("backend", "reference_cpu"))
        dispatch_ms = float(values.get("dispatch_ms", 0.0))
        particle_count = int(values.get("particle_count", 0))
        resident = bool(values.get("gpu_resident", False))
        upload = int(values.get("upload_bytes", 0))
        readback = int(values.get("readback_bytes", 0))
        synchronized = bool(values.get("synchronized_readback", True))
        session_id = int(values.get("session_id", 0))
        stages = [_display_name(str(stage)) for stage in values.get("supported_stages", [])]
        state = "ok" if backend not in {"", "reference_cpu"} else "warning"
        if resident and not synchronized:
            residency = "GPU-resident · no particle readback"
        else:
            residency = (
                f"synchronized · {upload / 1024.0:.1f} KiB up · {readback / 1024.0:.1f} KiB back"
            )
        coverage = f" · {', '.join(stages)}" if stages else ""
        session = f" · session {session_id}" if session_id > 0 else ""
        set_status_state(
            self.backend_status, state,
            f"{_display_name(backend)} · {particle_count:,} particles · {dispatch_ms:.2f} ms · "
            f"{residency}{session}{coverage}",
        )

    def _emit_debug_capture(self) -> None:
        breakpoints = []
        if self.debug_breakpoint_enabled.isChecked():
            breakpoints.append({
                "metric": str(self.debug_breakpoint_metric.currentData()),
                "operator": str(self.debug_breakpoint_operator.currentData()),
                "value": float(self.debug_breakpoint_value.value()),
            })
        set_status_state(self.debug_status, "working", "Capturing the native FX timeline…")
        self.debug_capture_requested.emit({
            "frame_count": int(self.debug_frames.value()),
            "particle_limit": int(self.debug_particle_limit.value()),
            "breakpoints": breakpoints,
        })

    def set_debug_session(self, session: dict[str, Any]) -> None:
        values = dict(session or {})
        overlay = dict(values.get("profile_overlay") or {})
        triggered = dict(values.get("triggered_breakpoint") or {})
        state = "warning" if triggered else "ok"
        detail = (
            f"{int(values.get('frames_captured', 0))} frames · "
            f"p95 {float(overlay.get('p95_frame_ms', 0.0)):.2f} ms · "
            f"peak {int(overlay.get('peak_live_particles', 0)):,} particles · "
            f"{int(overlay.get('frames_over_target', 0))} frames over target"
        )
        if triggered:
            detail += (
                f" · paused on {triggered.get('metric')} {triggered.get('operator')} "
                f"{triggered.get('value')} at frame {triggered.get('frame')}"
            )
        set_status_state(self.debug_status, state, detail)
        self.debug_tree.clear()
        for frame in values.get("frames") or ():
            metrics = dict(frame.get("metrics") or {})
            parent = QTreeWidgetItem([
                f"Frame {int(frame.get('frame', 0))}",
                str(int(metrics.get("alive_particles", 0))),
                f"{float(metrics.get('frame_ms', 0.0)):.3f}",
                str(int(metrics.get("event_count", 0))),
            ])
            self.debug_tree.addTopLevelItem(parent)
            for emitter in frame.get("emitters") or ():
                parent.addChild(QTreeWidgetItem([
                    str(emitter.get("name") or emitter.get("emitter_id") or "Emitter"),
                    str(int(emitter.get("live_particles", 0))),
                    "",
                    "",
                ]))
        self.debug_tree.resizeColumnToContents(0)

    def _module_value_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating or column != 2:
            return
        path = str(item.data(2, Qt.UserRole) or "")
        original = item.data(2, Qt.UserRole + 1)
        try:
            value = self._parse_value(item.text(2), original)
        except (TypeError, ValueError, json.JSONDecodeError):
            self._updating = True
            item.setText(2, self._format_value(original))
            self._updating = False
            return
        item.setData(2, Qt.UserRole + 1, value)
        self.parameter_changed.emit(path, value)

    def _preview_changed(self, previewing: bool) -> None:
        self.preview_btn.setText("Pause" if previewing else "Preview")
        if previewing:
            self.telemetry_timer.start()
            self.renderer_stats_requested.emit()
        else:
            self.telemetry_timer.stop()
        self.preview_toggled.emit(bool(previewing))

    @staticmethod
    def _format_value(value: Any) -> str:
        if isinstance(value, (tuple, list, dict)):
            return json.dumps(value)
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)

    @staticmethod
    def _parse_value(text: str, original: Any) -> Any:
        if isinstance(original, bool):
            value = text.strip().lower()
            if value not in {"true", "false", "1", "0", "yes", "no"}:
                raise ValueError(value)
            return value in {"true", "1", "yes"}
        if isinstance(original, int) and not isinstance(original, bool):
            return int(text)
        if isinstance(original, float):
            return float(text)
        if isinstance(original, (tuple, list, dict)):
            parsed = json.loads(text)
            return tuple(parsed) if isinstance(original, tuple) else parsed
        return text


__all__ = ["FxPropertiesDialog"]
