"""Edit project defaults and build profiles."""

from __future__ import annotations
from copy import deepcopy
from typing import Any
from tech_connector.game_engine.assets import (
    AssetDatabase,
    BUILD_PLATFORM_TARGETS,
    SUPPORTED_BUILD_CONFIGURATIONS,
    plan_build_profile,
)
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


class BuildProfileEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, database: AssetDatabase, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.platform = QComboBox(self)
        self.platform.addItems(list(BUILD_PLATFORM_TARGETS))
        self.configuration = QComboBox(self)
        self.configuration.addItems(list(SUPPORTED_BUILD_CONFIGURATIONS))
        self.quality = QComboBox(self)
        self.quality.addItems(["low", "medium", "high", "cinematic"])
        self.entry_level = QLineEdit(self)
        self.entry_level.setPlaceholderText("Level asset ID")
        self.included_levels = QLineEdit(self)
        self.included_levels.setPlaceholderText("Additional level asset IDs, comma separated")
        self.output_directory = QLineEdit(self)
        self.incremental = QCheckBox("Reuse unchanged cooked assets", self)
        self.debug_symbols = QCheckBox("Include crash symbols", self)
        form.addRow("Platform", self.platform)
        form.addRow("Configuration", self.configuration)
        form.addRow("Quality", self.quality)
        form.addRow("Entry Level", self.entry_level)
        form.addRow("Included Levels", self.included_levels)
        form.addRow("Output Directory", self.output_directory)
        form.addRow("", self.incremental)
        form.addRow("", self.debug_symbols)
        root.addLayout(form)
        self.plan_button = QPushButton("Validate Package Plan")
        root.addWidget(self.plan_button)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("background:#0a121a; color:#9fb7c8; border:1px solid #1b3040; padding:10px;")
        root.addWidget(self.summary, 1)
        for control in (self.platform, self.configuration, self.quality):
            control.currentTextChanged.connect(self._changed)
        for control in (self.entry_level, self.included_levels, self.output_directory):
            control.editingFinished.connect(self._changed)
        self.incremental.toggled.connect(self._changed)
        self.debug_symbols.toggled.connect(self._changed)
        self.plan_button.clicked.connect(self._refresh_plan)

    def load_settings(self, values: dict[str, Any]) -> None:
        controls = (self.platform, self.configuration, self.quality, self.entry_level, self.included_levels, self.output_directory, self.incremental, self.debug_symbols)
        for control in controls:
            control.blockSignals(True)
        self.platform.setCurrentText(str(values.get("platform") or "windows"))
        self.configuration.setCurrentText(str(values.get("configuration") or "development"))
        self.quality.setCurrentText(str(values.get("quality_profile") or "high"))
        self.entry_level.setText(str(values.get("entry_level") or ""))
        self.included_levels.setText(", ".join(str(item) for item in values.get("included_levels") or ()))
        self.output_directory.setText(str(values.get("output_directory") or "Build"))
        self.incremental.setChecked(bool(values.get("incremental", True)))
        self.debug_symbols.setChecked(bool(values.get("include_debug_symbols", True)))
        for control in controls:
            control.blockSignals(False)
        self._refresh_plan()

    def settings(self) -> dict[str, Any]:
        return {
            "platform": self.platform.currentText(), "configuration": self.configuration.currentText(),
            "quality_profile": self.quality.currentText(), "entry_level": self.entry_level.text().strip(),
            "included_levels": [item.strip() for item in self.included_levels.text().split(",") if item.strip()],
            "output_directory": self.output_directory.text().strip() or "Build",
            "incremental": self.incremental.isChecked(), "include_debug_symbols": self.debug_symbols.isChecked(),
        }

    def validation_issues(self) -> list[str]:
        plan = plan_build_profile(self.database, self.settings())
        return [item.message for item in plan.diagnostics if item.severity == "error"]

    def _changed(self, *_args) -> None:
        self._refresh_plan()
        self.changed.emit()

    def _refresh_plan(self) -> None:
        plan = plan_build_profile(self.database, self.settings())
        details = "\n".join(f"[{item.severity.upper()}] {item.message}" for item in plan.diagnostics)
        self.summary.setText(
            f"{'READY TO PACKAGE' if plan.ready else 'PACKAGE BLOCKED'} • {len(plan.asset_ids)} dependency-closed assets\n"
            f"{plan.platform} / {plan.configuration} / {plan.quality_profile} • {plan.output_directory}"
            + (f"\n\n{details}" if details else "")
        )


class ProjectSettingsEditorWidget(QWidget):
    """Guided project defaults instead of a wall of nested JSON."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); self._loading = False; self._values: dict[str, Any] = {}
        root = QVBoxLayout(self)
        title = QLabel("Project Settings"); title.setStyleSheet("font-size:16px; font-weight:600;"); root.addWidget(title)
        hint = QLabel("Set the defaults used by Play, packaged builds, and new levels. Asset fields accept stable asset IDs and are validated before cooking.")
        hint.setWordWrap(True); root.addWidget(hint)
        form = QFormLayout(); self.display_name = QLineEdit(self); self.company = QLineEdit(self); self.version = QLineEdit(self)
        self.default_level = QLineEdit(self); self.ruleset = QLineEdit(self); self.character = QLineEdit(self); self.input_map = QLineEdit(self)
        self.quality = QComboBox(self); self.quality.addItems(("low", "medium", "high", "ultra"))
        self.frame_limit = QSpinBox(self); self.frame_limit.setRange(0, 1000); self.frame_limit.setSpecialValueText("Unlimited")
        self.hdr = QCheckBox("Enable HDR output when supported", self)
        self.fixed_step = QDoubleSpinBox(self); self.fixed_step.setRange(0.001, 0.1); self.fixed_step.setDecimals(6); self.fixed_step.setSuffix(" s")
        self.mixer = QLineEdit(self); self.master_volume = QDoubleSpinBox(self); self.master_volume.setRange(0.0, 1.0); self.master_volume.setSingleStep(0.05)
        self.build_profile = QLineEdit(self)
        for label, control in (("Game Name", self.display_name), ("Company", self.company), ("Version", self.version), ("Default Level", self.default_level), ("Ruleset", self.ruleset), ("Default Character", self.character), ("Input Map", self.input_map), ("Quality", self.quality), ("Frame Limit", self.frame_limit), ("HDR", self.hdr), ("Physics Fixed Step", self.fixed_step), ("Audio Mixer", self.mixer), ("Master Volume", self.master_volume), ("Build Profile", self.build_profile)): form.addRow(label, control)
        root.addLayout(form); root.addStretch(1)
        for control in (self.display_name, self.company, self.version, self.default_level, self.ruleset, self.character, self.input_map, self.mixer, self.build_profile): control.textChanged.connect(self._edited)
        self.quality.currentTextChanged.connect(self._edited); self.frame_limit.valueChanged.connect(self._edited); self.hdr.toggled.connect(self._edited)
        self.fixed_step.valueChanged.connect(self._edited); self.master_volume.valueChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self._values = deepcopy(values)
        project = dict(values.get("project") or {}); startup = dict(values.get("startup") or {}); gameplay = dict(values.get("gameplay") or {})
        rendering = dict(values.get("rendering") or {}); physics = dict(values.get("physics") or {}); audio = dict(values.get("audio") or {}); build = dict(values.get("build") or {})
        self.display_name.setText(str(project.get("display_name") or "Game")); self.company.setText(str(project.get("company") or "")); self.version.setText(str(project.get("version") or "0.1.0"))
        self.default_level.setText(str(startup.get("default_level_asset_id") or "")); self.ruleset.setText(str(gameplay.get("ruleset_asset_id") or "")); self.character.setText(str(gameplay.get("default_character_asset_id") or "")); self.input_map.setText(str(gameplay.get("input_map_asset_id") or ""))
        self.quality.setCurrentText(str(rendering.get("quality_profile") or "high")); self.frame_limit.setValue(int(rendering.get("frame_rate_limit") or 0)); self.hdr.setChecked(bool(rendering.get("hdr", True)))
        self.fixed_step.setValue(float(physics.get("fixed_time_step", 0.0166667))); self.mixer.setText(str(audio.get("mixer_asset_id") or "")); self.master_volume.setValue(float(audio.get("master_volume", 1.0))); self.build_profile.setText(str(build.get("default_build_profile_asset_id") or ""))
        self._loading = False

    def settings(self) -> dict[str, Any]:
        values = deepcopy(self._values)
        project = dict(values.get("project") or {}); project.update({"display_name": self.display_name.text().strip(), "company": self.company.text().strip(), "version": self.version.text().strip()})
        startup = dict(values.get("startup") or {}); startup["default_level_asset_id"] = self.default_level.text().strip()
        gameplay = dict(values.get("gameplay") or {}); gameplay.update({"ruleset_asset_id": self.ruleset.text().strip(), "default_character_asset_id": self.character.text().strip(), "input_map_asset_id": self.input_map.text().strip()})
        rendering = dict(values.get("rendering") or {}); rendering.update({"quality_profile": self.quality.currentText(), "frame_rate_limit": self.frame_limit.value(), "hdr": self.hdr.isChecked()})
        physics = dict(values.get("physics") or {}); physics["fixed_time_step"] = self.fixed_step.value()
        audio = dict(values.get("audio") or {}); audio.update({"mixer_asset_id": self.mixer.text().strip(), "master_volume": self.master_volume.value()})
        build = dict(values.get("build") or {}); build["default_build_profile_asset_id"] = self.build_profile.text().strip()
        values.update({"project": project, "startup": startup, "gameplay": gameplay, "rendering": rendering, "physics": physics, "audio": audio, "build": build}); return values

    def validation_issues(self) -> list[str]:
        import re
        issues = []
        if not self.display_name.text().strip(): issues.append("Game Name is required.")
        if not re.match(r"^\d+\.\d+\.\d+(?:[-+].+)?$", self.version.text().strip()): issues.append("Version should use semantic versioning, for example 1.0.0.")
        return issues

    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()
