"""Preview waveforms and edit mixing and distance attenuation."""

from __future__ import annotations
from copy import deepcopy
import json
from pathlib import Path
import shutil
import struct
import subprocess
import wave
from typing import Any
from PySide6.QtCore import QPointF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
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

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
except ImportError:  # pragma: no cover - minimal Qt deployments still retain waveform editing.
    QAudioOutput = QMediaPlayer = None


class WaveformCanvas(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.samples: list[float] = []
        self.setMinimumHeight(180)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#071018"))
        painter.setPen(QPen(QColor("#ff83b7"), 1.0))
        if not self.samples:
            painter.setPen(QColor("#7890a1"))
            painter.drawText(self.rect(), Qt.AlignCenter, "Waveform preview unavailable for this encoded source")
            return
        center = self.height() * 0.5
        step = max(1, len(self.samples) // max(1, self.width()))
        visible = self.samples[::step][: self.width()]
        for x, sample in enumerate(visible):
            magnitude = min(center - 3, abs(float(sample)) * (center - 3))
            painter.drawLine(QPointF(x, center - magnitude), QPointF(x, center + magnitude))


class AudioWaveformEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        self.canvas = WaveformCanvas(self)
        root.addWidget(self.canvas)
        transport = QHBoxLayout()
        self.play_button = QPushButton("Play")
        self.stop_button = QPushButton("Stop")
        self.position = QSlider(Qt.Horizontal, self)
        self.position.setRange(0, 0)
        self.position_label = QLabel("0.000 / 0.000 s")
        transport.addWidget(self.play_button)
        transport.addWidget(self.stop_button)
        transport.addWidget(self.position, 1)
        transport.addWidget(self.position_label)
        root.addLayout(transport)
        form = QFormLayout()
        self.trim_start = QDoubleSpinBox(self)
        self.trim_end = QDoubleSpinBox(self)
        for control in (self.trim_start, self.trim_end):
            control.setRange(0.0, 86400.0)
            control.setDecimals(3)
            control.setSuffix(" s")
        self.loop = QCheckBox("Loop playback", self)
        self.volume = QDoubleSpinBox(self)
        self.volume.setRange(0.0, 1.0)
        self.volume.setSingleStep(0.05)
        self.volume.setValue(0.8)
        form.addRow("Trim Start", self.trim_start)
        form.addRow("Trim End", self.trim_end)
        form.addRow("Preview Volume", self.volume)
        form.addRow("", self.loop)
        root.addLayout(form)
        self.info = QLabel("")
        root.addWidget(self.info)
        self.trim_start.valueChanged.connect(self.changed)
        self.trim_end.valueChanged.connect(self.changed)
        self.loop.toggled.connect(self.changed)
        self.volume.valueChanged.connect(self._volume_changed)
        self.volume.valueChanged.connect(self.changed)
        self.play_button.clicked.connect(self.toggle_playback)
        self.stop_button.clicked.connect(self.stop_playback)
        self.position.sliderMoved.connect(self._seek)
        self._duration_ms = 0
        self._media_player = None
        self._audio_output = None
        if QMediaPlayer is not None and QAudioOutput is not None:
            self._media_player = QMediaPlayer(self)
            self._audio_output = QAudioOutput(self)
            self._media_player.setAudioOutput(self._audio_output)
            self._media_player.positionChanged.connect(self._position_changed)
            self._media_player.durationChanged.connect(self._duration_changed)
            self._media_player.playbackStateChanged.connect(self._playback_state_changed)
            self._media_player.mediaStatusChanged.connect(self._media_status_changed)

    def load_audio(self, path: str | Path, settings: dict[str, Any] | None = None) -> None:
        options = dict(settings or {})
        self.canvas.samples = []
        duration = 0.0
        try:
            with wave.open(str(path), "rb") as stream:
                channels = max(1, stream.getnchannels())
                width = stream.getsampwidth()
                rate = max(1, stream.getframerate())
                frames = stream.getnframes()
                duration = frames / float(rate)
                raw = stream.readframes(frames)
            if width in {1, 2}:
                stride = max(1, frames // 12000)
                scale = 127.0 if width == 1 else 32767.0
                samples = []
                byte_stride = width * channels
                for frame in range(0, frames, stride):
                    offset = frame * byte_stride
                    if offset + width > len(raw):
                        break
                    value = int.from_bytes(raw[offset:offset + width], "little", signed=width > 1)
                    if width == 1:
                        value -= 128
                    samples.append(float(value) / scale)
                self.canvas.samples = samples
                self.info.setText(f"{channels} channel(s) • {rate} Hz • {duration:.3f} s")
        except (OSError, wave.Error):
            decoded, duration = _decode_compressed_audio(path)
            if decoded:
                self.canvas.samples = decoded
                self.info.setText(f"Decoded waveform preview • {duration:.3f} s • local FFmpeg backend")
            else:
                self.info.setText("Encoded audio remains playable at runtime; install FFmpeg for waveform decoding.")
        self.trim_start.setValue(float(options.get("trim_start", 0.0)))
        self.trim_end.setValue(float(options.get("trim_end", duration)))
        self.loop.setChecked(bool(options.get("loop", False)))
        self.volume.setValue(float(options.get("volume", 0.8)))
        self._duration_ms = max(0, round(duration * 1000.0))
        self.position.setRange(0, self._duration_ms)
        self._update_position_label(0)
        if self._media_player is not None:
            self._media_player.setSource(QUrl.fromLocalFile(str(Path(path).resolve())))
            self._volume_changed()
        self.canvas.update()

    def settings(self) -> dict[str, Any]:
        return {
            "trim_start": float(self.trim_start.value()),
            "trim_end": float(self.trim_end.value()),
            "loop": bool(self.loop.isChecked()),
            "volume": float(self.volume.value()),
        }

    def validation_issues(self) -> list[str]:
        if self.trim_end.value() and self.trim_end.value() < self.trim_start.value():
            return ["Audio trim end must be greater than or equal to trim start."]
        return []

    def toggle_playback(self) -> None:
        if self._media_player is None:
            self.info.setText("Audio playback backend is unavailable; waveform and trim editing remain active.")
            return
        if self._media_player.playbackState() == QMediaPlayer.PlayingState:
            self._media_player.pause()
        else:
            start_ms = round(self.trim_start.value() * 1000.0)
            end_ms = round(self.trim_end.value() * 1000.0)
            if self._media_player.position() < start_ms or (end_ms and self._media_player.position() >= end_ms):
                self._media_player.setPosition(start_ms)
            self._media_player.play()

    def stop_playback(self) -> None:
        if self._media_player is not None:
            self._media_player.stop()
            self._media_player.setPosition(round(self.trim_start.value() * 1000.0))

    def _seek(self, position: int) -> None:
        if self._media_player is not None:
            self._media_player.setPosition(int(position))

    def _position_changed(self, position: int) -> None:
        self.position.blockSignals(True)
        self.position.setValue(int(position))
        self.position.blockSignals(False)
        self._update_position_label(position)
        end_ms = round(self.trim_end.value() * 1000.0)
        if end_ms and position >= end_ms and self._media_player is not None:
            if self.loop.isChecked():
                self._media_player.setPosition(round(self.trim_start.value() * 1000.0))
            else:
                self._media_player.pause()

    def _duration_changed(self, duration: int) -> None:
        self._duration_ms = max(self._duration_ms, int(duration))
        self.position.setMaximum(self._duration_ms)
        self._update_position_label(self.position.value())

    def _playback_state_changed(self, state) -> None:
        self.play_button.setText("Pause" if state == QMediaPlayer.PlayingState else "Play")

    def _media_status_changed(self, status) -> None:
        if self._media_player is not None and status == QMediaPlayer.EndOfMedia and self.loop.isChecked():
            self._media_player.setPosition(round(self.trim_start.value() * 1000.0))
            self._media_player.play()

    def _volume_changed(self, *_args) -> None:
        if self._audio_output is not None:
            self._audio_output.setVolume(float(self.volume.value()))

    def _update_position_label(self, position: int) -> None:
        self.position_label.setText(f"{position / 1000.0:.3f} / {self._duration_ms / 1000.0:.3f} s")


class AudioMixerEditorWidget(QWidget):
    """Compact submix console with editable routing, levels, effects, and sends."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._loading = False
        self._values: dict[str, Any] = {}
        root = QVBoxLayout(self)
        heading = QLabel("Audio Mixer")
        heading.setStyleSheet("font-size:16px; font-weight:600;")
        root.addWidget(heading)
        guidance = QLabel(
            "Route sources through submix groups, balance gain in decibels, and author DSP chains and auxiliary sends. "
            "Master output is protected so a valid runtime route always remains."
        )
        guidance.setWordWrap(True)
        root.addWidget(guidance)
        self.table = QTableWidget(0, 7, self)
        self.table.setHorizontalHeaderLabels(("Group", "Parent", "Volume dB", "Mute", "Solo", "DSP Chain", "Sends"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        root.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.add_button = QPushButton("Add Submix")
        self.remove_button = QPushButton("Remove Selected")
        actions.addWidget(self.add_button)
        actions.addWidget(self.remove_button)
        actions.addStretch(1)
        root.addLayout(actions)
        self.table.itemChanged.connect(self._edited)
        self.add_button.clicked.connect(self._add_group)
        self.remove_button.clicked.connect(self._remove_selected)

    def load_settings(self, values: dict[str, Any]) -> None:
        import json
        self._loading = True
        self._values = deepcopy(values)
        groups = [dict(row) for row in values.get("groups") or ()]
        self.table.setRowCount(len(groups))
        for row, group in enumerate(groups):
            entries = (
                str(group.get("name") or group.get("id") or "Submix"),
                str(group.get("parent_id") or ""),
                f"{float(group.get('volume_db', 0.0)):g}",
                "yes" if bool(group.get("mute")) else "no",
                "yes" if bool(group.get("solo")) else "no",
                json.dumps(group.get("effects") or [], separators=(",", ":")),
                json.dumps(group.get("sends") or [], separators=(",", ":")),
            )
            for column, value in enumerate(entries):
                item = QTableWidgetItem(value)
                item.setData(Qt.UserRole, str(group.get("id") or ""))
                if str(group.get("id")) == "master" and column in {0, 1}:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(row, column, item)
        self._loading = False

    def settings(self) -> dict[str, Any]:
        import json
        groups = []
        used: set[str] = set()
        for row in range(self.table.rowCount()):
            name = self._text(row, 0) or "Submix"
            stored_id = str(self.table.item(row, 0).data(Qt.UserRole) or "") if self.table.item(row, 0) else ""
            group_id = stored_id or "".join(char.lower() if char.isalnum() else "_" for char in name).strip("_") or "submix"
            candidate = group_id; suffix = 2
            while candidate in used:
                candidate, suffix = f"{group_id}_{suffix}", suffix + 1
            group_id = candidate; used.add(group_id)
            try: effects = list(json.loads(self._text(row, 5) or "[]"))
            except (json.JSONDecodeError, TypeError): effects = []
            try: sends = list(json.loads(self._text(row, 6) or "[]"))
            except (json.JSONDecodeError, TypeError): sends = []
            try: volume = float(self._text(row, 2) or 0.0)
            except ValueError: volume = 0.0
            groups.append({
                "id": group_id, "name": name, "parent_id": self._text(row, 1),
                "volume_db": max(-96.0, min(24.0, volume)),
                "mute": self._text(row, 3).casefold() in {"1", "true", "yes", "on"},
                "solo": self._text(row, 4).casefold() in {"1", "true", "yes", "on"},
                "effects": effects, "sends": sends,
            })
        return {**self._values, "groups": groups}

    def validation_issues(self) -> list[str]:
        groups = self.settings()["groups"]
        ids = {row["id"] for row in groups}
        issues = []
        if "master" not in ids:
            issues.append("Audio Mixer requires a Master group.")
        for row in groups:
            if row["parent_id"] and row["parent_id"] not in ids:
                issues.append(f"{row['name']} routes to missing parent '{row['parent_id']}'.")
        return issues

    def _text(self, row: int, column: int) -> str:
        item = self.table.item(row, column)
        return item.text().strip() if item is not None else ""

    def _edited(self, *_args) -> None:
        if not self._loading:
            self.changed.emit()

    def _add_group(self) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        defaults = ("New Submix", "master", "0", "no", "no", "[]", "[]")
        for column, value in enumerate(defaults): self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.selectRow(row); self.changed.emit()

    def _remove_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        removed = False
        for row in rows:
            item = self.table.item(row, 0)
            if item is not None and str(item.data(Qt.UserRole) or "") == "master":
                continue
            self.table.removeRow(row); removed = True
        if removed: self.changed.emit()


class AttenuationCurveCanvas(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.minimum_distance = 1.0
        self.maximum_distance = 50.0
        self.model = "inverse"
        self.setMinimumHeight(190)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#071018"))
        area = self.rect().adjusted(44, 18, -18, -32)
        painter.setPen(QPen(QColor("#284253"), 1.0))
        for step in range(5):
            y = area.top() + area.height() * step / 4.0
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
        painter.setPen(QPen(QColor("#7cdcff"), 2.0))
        path = QPainterPath(); span = max(0.001, self.maximum_distance - self.minimum_distance)
        for pixel in range(max(2, area.width())):
            distance = self.maximum_distance * pixel / max(1, area.width() - 1)
            t = max(0.0, min(1.0, (distance - self.minimum_distance) / span))
            if self.model == "linear": value = 1.0 - t
            elif self.model == "logarithmic": value = (1.0 - t) ** 2.0
            else: value = 1.0 / (1.0 + 7.0 * t) if t < 1.0 else 0.0
            point = QPointF(area.left() + pixel, area.bottom() - value * area.height())
            if pixel == 0: path.moveTo(point)
            else: path.lineTo(point)
        painter.drawPath(path)
        painter.setPen(QColor("#9eb2c0"))
        painter.drawText(4, area.top() + 5, "1.0")
        painter.drawText(4, area.bottom(), "0.0")
        painter.drawText(area.left(), self.height() - 8, "Listener distance")
        painter.drawText(area.right() - 72, self.height() - 8, f"{self.maximum_distance:g} m")


class AudioAttenuationEditorWidget(QWidget):
    """Spatial audio distance model with a live attenuation preview."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._loading = False
        self._values: dict[str, Any] = {}
        root = QVBoxLayout(self)
        heading = QLabel("Distance & Spatialization")
        heading.setStyleSheet("font-size:16px; font-weight:600;")
        root.addWidget(heading)
        self.canvas = AttenuationCurveCanvas(self); root.addWidget(self.canvas)
        form = QFormLayout()
        self.model = QComboBox(self); self.model.addItems(("inverse", "linear", "logarithmic", "custom"))
        self.minimum = QDoubleSpinBox(self); self.maximum = QDoubleSpinBox(self)
        for control in (self.minimum, self.maximum):
            control.setRange(0.0, 1_000_000.0); control.setDecimals(2); control.setSuffix(" m")
        self.spatial_blend = QDoubleSpinBox(self); self.spatial_blend.setRange(0.0, 1.0); self.spatial_blend.setSingleStep(0.05)
        self.doppler = QDoubleSpinBox(self); self.doppler.setRange(0.0, 10.0); self.doppler.setSingleStep(0.1)
        self.spread = QDoubleSpinBox(self); self.spread.setRange(0.0, 360.0); self.spread.setSuffix("°")
        self.occlusion = QCheckBox("Trace geometry for obstruction", self)
        self.reverb = QCheckBox("Send by distance to reverb", self)
        form.addRow("Distance Model", self.model); form.addRow("Full Volume Until", self.minimum)
        form.addRow("Silent At", self.maximum); form.addRow("2D ↔ 3D Blend", self.spatial_blend)
        form.addRow("Doppler Scale", self.doppler); form.addRow("Source Spread", self.spread)
        form.addRow("Occlusion", self.occlusion); form.addRow("Environment", self.reverb)
        root.addLayout(form)
        for control in (self.model, self.minimum, self.maximum, self.spatial_blend, self.doppler, self.spread, self.occlusion, self.reverb):
            signal = control.currentTextChanged if isinstance(control, QComboBox) else (control.toggled if isinstance(control, QCheckBox) else control.valueChanged)
            signal.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self._values = deepcopy(values)
        self.model.setCurrentText(str(values.get("distance_model") or "inverse"))
        self.minimum.setValue(float(values.get("minimum_distance", 1.0)))
        self.maximum.setValue(float(values.get("maximum_distance", 50.0)))
        self.spatial_blend.setValue(float(values.get("spatial_blend", 1.0)))
        self.doppler.setValue(float(values.get("doppler_scale", 1.0)))
        self.spread.setValue(float(values.get("spread_degrees", 0.0)))
        self.occlusion.setChecked(bool(dict(values.get("occlusion") or {}).get("enabled")))
        self.reverb.setChecked(bool(dict(values.get("reverb_send") or {}).get("enabled", True)))
        self._loading = False; self._update_canvas()

    def settings(self) -> dict[str, Any]:
        result = deepcopy(self._values)
        occlusion = dict(result.get("occlusion") or {}); occlusion["enabled"] = self.occlusion.isChecked()
        reverb = dict(result.get("reverb_send") or {}); reverb["enabled"] = self.reverb.isChecked()
        result.update({
            "distance_model": self.model.currentText(), "minimum_distance": self.minimum.value(),
            "maximum_distance": self.maximum.value(), "spatial_blend": self.spatial_blend.value(),
            "doppler_scale": self.doppler.value(), "spread_degrees": self.spread.value(),
            "occlusion": occlusion, "reverb_send": reverb,
        })
        return result

    def validation_issues(self) -> list[str]:
        if self.maximum.value() <= self.minimum.value():
            return ["Silent distance must be greater than the full-volume distance."]
        return []

    def _edited(self, *_args) -> None:
        self._update_canvas()
        if not self._loading: self.changed.emit()

    def _update_canvas(self) -> None:
        self.canvas.minimum_distance = self.minimum.value()
        self.canvas.maximum_distance = max(self.maximum.value(), 0.001)
        self.canvas.model = self.model.currentText()
        self.canvas.update()


def _decode_compressed_audio(path: str | Path) -> tuple[list[float], float]:
    executable = shutil.which("ffmpeg")
    if not executable or not Path(path).is_file():
        return [], 0.0
    try:
        result = subprocess.run(
            [
                executable, "-v", "error", "-i", str(path), "-t", "120",
                "-f", "f32le", "-ac", "1", "-ar", "8000", "pipe:1",
            ],
            capture_output=True, check=False, timeout=15.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return [], 0.0
    if result.returncode != 0 or len(result.stdout) < 4:
        return [], 0.0
    count = len(result.stdout) // 4
    stride = max(1, count // 12000)
    samples = [
        float(struct.unpack_from("<f", result.stdout, index * 4)[0])
        for index in range(0, count, stride)
    ]
    return samples, count / 8000.0
