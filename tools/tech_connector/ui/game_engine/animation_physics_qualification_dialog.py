from __future__ import annotations

"""Non-blocking qualification UI for gameplay animation and physics systems."""

from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout,
)


class _QualificationWorker(QThread):
    completed = Signal(dict)
    failed = Signal(str)

    def __init__(self, output: Path, *, include_native: bool, include_unreal: bool, include_character: bool, parent=None) -> None:
        super().__init__(parent)
        self.output = output
        self.include_native = include_native
        self.include_unreal = include_unreal
        self.include_character = include_character

    def run(self) -> None:
        try:
            from tech_connector.game_engine.integration.animation_physics_runtime_qualification_service import (
                qualify_animation_physics_runtime,
            )
            result = qualify_animation_physics_runtime(
                self.output,
                include_native_player=self.include_native,
                include_unreal=self.include_unreal,
                include_character_fixture=self.include_character,
            )
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        self.completed.emit(result)


class AnimationPhysicsQualificationDialog(QDialog):
    """Run the complete gate without freezing the Garden editor."""

    def __init__(self, project_root: str | Path, parent=None) -> None:
        super().__init__(parent)
        self.project_root = Path(project_root).expanduser().resolve()
        self._worker: _QualificationWorker | None = None
        self._report = Path()
        self.setWindowTitle("Animation & Physics Qualification")
        self.resize(720, 560)

        root = QVBoxLayout(self)
        heading = QLabel("Verify gameplay animation, motion matching, IK, and physics", self)
        heading.setStyleSheet("font-size: 16px; font-weight: 700;")
        root.addWidget(heading)
        explanation = QLabel(
            "Runs deterministic behavior and timing checks in Tech Connector. Optional stages run the "
            "native player and an isolated Unreal 5.8 editor project. Your game project is not modified. "
            "A complete character run normally takes about one minute after caches are warm.",
            self,
        )
        explanation.setWordWrap(True)
        root.addWidget(explanation)

        output_row = QHBoxLayout()
        output_row.addWidget(QLabel("Results folder", self))
        self.output = QLineEdit(str(self.project_root / ".tech_connector" / "qualification" / "animation_physics"), self)
        self.output.setAccessibleName("Qualification results folder")
        output_row.addWidget(self.output, 1)
        browse = QPushButton("Browse…", self); browse.clicked.connect(self._browse); output_row.addWidget(browse)
        root.addLayout(output_row)

        self.native = QCheckBox("Include native-player physics stress test", self); self.native.setChecked(True)
        self.unreal = QCheckBox("Compare installed Unreal 5.8 feature and asset support", self); self.unreal.setChecked(True)
        self.unreal.setToolTip("Uses a disposable headless project and can take about a minute on its first run.")
        self.character = QCheckBox("Import, reopen, and cook the skeletal character fixture", self)
        from tech_connector.game_engine.integration.animation_physics_runtime_qualification_service import (
            animation_physics_qualification_environment,
        )
        environment = animation_physics_qualification_environment(self.output.text())
        character_ready = bool(environment.get("character_fixture") and environment.get("unreal_adapter"))
        self.character.setChecked(character_ready); self.character.setEnabled(character_ready)
        self.character.setToolTip(
            "Exercises Skeleton, AnimSequence, AnimBlueprint, Pose Search, IK Rig, PhysicsAsset, and cook. "
            + ("" if character_ready else "A local animation fixture and compiled Unreal adapter are required.")
        )
        root.addWidget(self.native); root.addWidget(self.unreal); root.addWidget(self.character)

        self.progress = QProgressBar(self); self.progress.setRange(0, 1); self.progress.setValue(0); self.progress.setFormat("Ready")
        root.addWidget(self.progress)
        self.summary = QPlainTextEdit(self); self.summary.setReadOnly(True)
        self.summary.setPlaceholderText("Results show pass/fail status, measured p95 timings, and remaining qualification boundaries.")
        root.addWidget(self.summary, 1)

        buttons = QHBoxLayout()
        self.open_results = QPushButton("Open Results Folder", self); self.open_results.setEnabled(False); self.open_results.clicked.connect(self._open_results)
        buttons.addWidget(self.open_results); buttons.addStretch(1)
        close = QPushButton("Close", self); close.clicked.connect(self.close); buttons.addWidget(close)
        self.run_button = QPushButton("Run Qualification", self); self.run_button.setDefault(True); self.run_button.clicked.connect(self._run); buttons.addWidget(self.run_button)
        root.addLayout(buttons)

    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose Results Folder", self.output.text())
        if path:
            self.output.setText(path)

    def _run(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        target = Path(self.output.text()).expanduser()
        if not target.is_absolute():
            target = self.project_root / target
        self.run_button.setEnabled(False); self.native.setEnabled(False); self.unreal.setEnabled(False); self.character.setEnabled(False)
        self.progress.setRange(0, 0); self.progress.setFormat("Qualifying in the background…")
        self.summary.setPlainText(
            "Running Tech Connector behavior and timing checks…\n"
            + ("Then checking installed Unreal 5.8 in an isolated project.\n" if self.unreal.isChecked() else "")
            + "Garden remains usable while this runs."
        )
        self._worker = _QualificationWorker(
            target, include_native=self.native.isChecked(), include_unreal=self.unreal.isChecked(),
            include_character=self.character.isChecked(), parent=self,
        )
        self._worker.completed.connect(self._completed); self._worker.failed.connect(self._failed); self._worker.finished.connect(self._worker_finished)
        self._worker.start()

    def _worker_finished(self) -> None:
        self.run_button.setEnabled(True); self.native.setEnabled(True); self.unreal.setEnabled(True)
        from tech_connector.game_engine.integration.animation_physics_runtime_qualification_service import (
            animation_physics_qualification_environment,
        )
        environment = animation_physics_qualification_environment(self.output.text())
        self.character.setEnabled(bool(environment.get("character_fixture") and environment.get("unreal_adapter")))
        self.progress.setRange(0, 1)

    def _completed(self, result: dict[str, Any]) -> None:
        self.progress.setValue(1); self.progress.setFormat(str(result.get("status") or "complete").title())
        report = str(result.get("report") or ""); self._report = Path(report) if report else Path(); self.open_results.setEnabled(bool(report))
        lines = [f"Overall: {str(result.get('status') or 'unknown').upper()}", ""]
        for label, row in (result.get("systems") or {}).items():
            timing = row.get("timing") or {}; suffix = f" — p95 {timing['p95_ms']:.3f} ms" if "p95_ms" in timing else ""
            lines.append(f"{label.replace('_', ' ').title()}: {str(row.get('status') or 'unknown').upper()}{suffix}")
        unreal = result.get("unreal_5_8") or {}
        character = result.get("unreal_character_fixture") or {}
        unreal_receipt = unreal.get("receipt") or {}
        control_rig = (((unreal_receipt.get("asset_roundtrip") or {}).get("fixtures") or {}).get("control_rig") or {})
        character_stages = character.get("stages") or {}
        golden = character_stages.get("golden_pose_comparison") or {}
        motion_parity = character_stages.get("motion_database_parity") or {}
        cook = character_stages.get("cook") or {}
        lines.extend([
            "", f"Unreal 5.8 comparison: {str(unreal.get('status') or 'not run').upper()}",
            f"Control Rig compile / execute / reopen: {str(control_rig.get('status') or 'not run').upper()}",
            f"Skeletal import / reopen / cook: {str(character.get('status') or 'not run').upper()}",
            (f"Golden pose: {str(golden.get('status') or 'not run').upper()} — "
             f"{int(golden.get('shared_bone_count', 0) or 0)} bones, "
             f"{int(golden.get('sample_count', 0) or 0)} samples"),
            (f"TC / Unreal Pose Search decisions: {str(motion_parity.get('status') or 'not run').upper()} — "
             f"{int(motion_parity.get('identical_decision_count', 0) or 0)} / "
             f"{int(motion_parity.get('query_count', 0) or 0)} identical"),
            f"Cooked Unreal packages: {int(cook.get('cooked_package_count', 0) or 0)}",
            "", str(result.get("qualification_boundary") or ""),
        ])
        if report:
            lines.extend(["", f"Full receipt: {report}"])
        self.summary.setPlainText("\n".join(lines))

    def _failed(self, error: str) -> None:
        self.progress.setValue(0); self.progress.setFormat("Failed"); self.summary.setPlainText("Qualification could not complete.\n\n" + error)
        QMessageBox.warning(self, "Qualification failed", error)

    def _open_results(self) -> None:
        folder = self._report.parent if self._report else Path(self.output.text())
        if folder.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def closeEvent(self, event) -> None:
        if self._worker is not None and self._worker.isRunning():
            self.hide(); event.ignore(); return
        super().closeEvent(event)


__all__ = ["AnimationPhysicsQualificationDialog"]
