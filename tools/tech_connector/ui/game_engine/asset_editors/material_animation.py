"""Edit persistent material tracks. The local playhead never mutates the document."""
from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QElapsedTimer, QLocale, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from shiboken6 import isValid
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QSizePolicy, QSlider, QWidget,
)

from tech_connector.game_engine.rendering.material_animation import (
    animation_channels, clip_time, normalize_animation, sample_material,
)
from tech_connector.game_engine.rendering.surface_authoring import normalized_detail
from .table_values import _get_nested_value


def _combo(name):
    combo = QComboBox()
    combo.setAccessibleName(name)
    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(6)
    combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return combo


class _TimeBox(QDoubleSpinBox):
    """Imported frame times must match their stored keys, even at 1/24 s."""
    def textFromValue(self, value):
        return self.locale().toString(value, "f", QLocale.FloatingPointShortest)


def _seconds(name):
    box = _TimeBox()
    box.setAccessibleName(name)
    box.setSuffix(" s")
    box.setDecimals(20)
    box.setRange(0., 86400.)
    box.setSingleStep(.1)
    box.setKeyboardTracking(False)
    return box


def _row(*widgets):
    layout = QHBoxLayout()
    for widget in widgets:
        layout.addWidget(widget)
    return layout


class MaterialAnimationEditor(QWidget):
    """One saved set of curves shared by the CPU sample and the native player."""

    beforeCommand = Signal()
    changed = Signal()
    timeChanged = Signal(float)

    def __init__(self, parent=None, *, layer=False):
        super().__init__(parent)
        self._payload_key = "animation" if layer else "material_animation"
        self._properties = {}
        self._tracks = {}
        self._invalid = False
        self._original = None
        self._channels = {}
        self._clock = QElapsedTimer()
        self._playback_seconds = None
        self._timer = QTimer(self, interval=83)
        self._timer.timeout.connect(self._advance)
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        self.play = QPushButton("Play swatch")
        self.play.setCheckable(True)
        self.play.setToolTip("Play the CPU swatch. Use Lit view or Play in Editor to check native shading.")
        self.scrub = QSlider(Qt.Horizontal)
        self.scrub.setRange(0, 10000)
        self.scrub.setAccessibleName("Scrub material time")
        form.addRow(_row(self.play, self.scrub))
        self.duration = _seconds("Clip length")
        self.duration.setMinimum(.01)
        self.duration.setValue(2.)
        self.loop = QCheckBox("Loop")
        self.loop.setChecked(True)
        form.addRow("Length", _row(self.duration, self.loop))
        self.interpolation = _combo("Key interpolation")
        self.interpolation.addItems(["Linear", "Smooth", "Step"])
        self.interpolation.setToolTip("Linear blends at a steady rate. Smooth eases in and out. Step holds each key.")
        form.addRow("Blend", self.interpolation)
        self.options = QCheckBox("Playback options")
        self.options.setToolTip("Change playback rate, direction and offset without retiming keys.")
        form.addRow(self.options)
        self.playback = QWidget()
        playback = QFormLayout(self.playback)
        playback.setContentsMargins(0, 0, 0, 0)
        playback.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.rate = QDoubleSpinBox()
        self.rate.setAccessibleName("Animation playback rate")
        self.rate.setDecimals(4)
        self.rate.setRange(-16., 16.)
        self.rate.setSingleStep(.25)
        self.rate.setValue(1.)
        self.rate.setToolTip("1× is normal speed. Use a negative rate to start from the end or zero to pause.")
        self.offset = _seconds("Playback offset")
        self.ping_pong = QCheckBox("Ping-pong")
        self.ping_pong.setToolTip("Reverse direction at each end of the clip.")
        playback.addRow("Rate", _row(self.rate, self.ping_pong))
        playback.addRow("Offset", self.offset)
        self.playback.hide()
        self.options.toggled.connect(self.playback.setVisible)
        form.addRow(self.playback)
        self.channel = _combo("Animated property")
        form.addRow("Property", self.channel)
        self.keys = _combo("Saved keys on this property")
        form.addRow("Keys", self.keys)
        self.time = _seconds("Key time")
        form.addRow("Time", self.time)
        self.value = QDoubleSpinBox()
        self.value.setDecimals(5)
        self.value.setAccessibleName("Key value")
        self.value.setSingleStep(.05)
        self.color = QLineEdit()
        self.color.setAccessibleName("Key color")
        self.color.setMinimumWidth(72)
        self.pick = QPushButton("Pick…")
        form.addRow("Value", _row(self.value, self.color, self.pick))
        self.add = QPushButton("Add key")
        self.add.setToolTip("Store this time and value. Later keys interpolate from the preceding one.")
        self.remove = QPushButton("Remove key")
        self.remove.setToolTip("Remove the key at this exact time. Removing the last key restores the property.")
        form.addRow(_row(self.add, self.remove))
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setTextFormat(Qt.PlainText)
        form.addRow(self.hint)

        self.play.toggled.connect(self._toggle)
        self.scrub.sliderPressed.connect(self._pause)
        self.scrub.valueChanged.connect(lambda v: self.time.setValue(v * self.duration.value() / 10000.))
        self.time.valueChanged.connect(self._manual_seek)
        self.channel.currentIndexChanged.connect(self._track_changed)
        self.keys.activated.connect(self._jump_to_key)
        self.pick.clicked.connect(self._pick_color)
        self.add.clicked.connect(self._store_key)
        self.remove.clicked.connect(self._remove_key)
        self.duration.valueChanged.connect(self._length_changed)
        self.interpolation.currentIndexChanged.connect(self._settings_changed)
        self.loop.toggled.connect(self._settings_changed)
        self.rate.valueChanged.connect(self._settings_changed)
        self.offset.valueChanged.connect(self._settings_changed)
        self.ping_pong.toggled.connect(self._settings_changed)

    @property
    def payload(self):
        if self._original is not None or self._invalid:
            return deepcopy(self._original)
        return self._clip(self._tracks) if self._tracks else {}

    def _clip(self, tracks):
        clip = {"duration": self.duration.value(), "interpolation": self.interpolation.currentText().lower(),
                "loop": self.loop.isChecked(), "tracks": deepcopy(tracks)}
        if self.rate.value() != 1.:
            clip["playback_rate"] = self.rate.value()
        if self.offset.value():
            clip["offset"] = self.offset.value()
        if self.ping_pong.isChecked():
            clip["ping_pong"] = True
        return clip

    def load_settings(self, values):
        self._pause()
        self._playback_seconds = None
        self._invalid = False
        animation = values.get(self._payload_key, {})
        self._original = deepcopy(animation)
        try:
            clip = normalize_animation(animation, values)
        except (TypeError, ValueError):
            # Preserve unknown data verbatim. The parent reports the validation error on save.
            self._invalid = True
            clip = {}
        self._tracks = clip.get("tracks", {})
        with QSignalBlocker(self.duration), QSignalBlocker(self.interpolation), QSignalBlocker(self.loop):
            self.duration.setValue(clip.get("duration", 2.))
            self.interpolation.setCurrentText(clip.get("interpolation", "linear").title())
            self.loop.setChecked(clip.get("loop", True))
        with QSignalBlocker(self.rate), QSignalBlocker(self.offset), QSignalBlocker(self.ping_pong):
            self.rate.setValue(clip.get("playback_rate", 1.))
            self.offset.setValue(clip.get("offset", 0.))
            self.ping_pong.setChecked(clip.get("ping_pong", False))
        self.options.setChecked(bool(self.rate.value() != 1. or self.offset.value() or self.ping_pong.isChecked()))
        with QSignalBlocker(self.time):
            self.time.setMaximum(self.duration.value())
            self.time.setValue(0.)
        self.update_channels(values, force=True)
        self._seek()

    def update_channels(self, values, *, force=False):
        self._properties = values
        available = animation_channels(values)
        if available == self._channels and not force:
            return
        self._channels = available
        previous = self.channel.currentData()
        with QSignalBlocker(self.channel):
            self.channel.clear()
            for key in dict.fromkeys([*self._tracks, *available]):
                count = len(self._tracks.get(key, ()))
                label = available[key][0] if key in available else f"Unavailable · {key}"
                self.channel.addItem(f"{label}  ({count})" if count else label, key)
            self.channel.setCurrentIndex(max(0, self.channel.findData(previous)))
        self._track_changed()

    def _track_changed(self):
        key = self.channel.currentData()
        _, low, high = self._channels.get(key, ("", 0., 1.))
        self.value.setVisible(low is not None)
        self.color.setVisible(low is None)
        self.pick.setVisible(low is None)
        if low is not None:
            self.value.setRange(low, high)
        self.keys.clear()
        self.keys.addItem("Choose a key…")
        for seconds, value in self._tracks.get(key, ()):
            self.keys.addItem(f"{seconds:g} s   ·   {value}", seconds)
        self.keys.setEnabled(self.keys.count() > 1)
        self._seek()

    def _manual_seek(self):
        self._playback_seconds = None
        self._seek()

    def _seek(self):
        seconds = self.time.value()
        preview_time = self._playback_seconds if self._playback_seconds is not None else seconds
        with QSignalBlocker(self.scrub):
            self.scrub.setValue(round(10000 * seconds / self.duration.value()))
        key = self.channel.currentData()
        track = self._tracks.get(key, ())
        index = next((i for i, pair in enumerate(track, 1) if pair[0] == seconds), 0)
        self.keys.setCurrentIndex(index)
        self.add.setText("Update key" if index else "Add key")
        paused = not self.play.isChecked()
        self.remove.setEnabled(paused and bool(index))
        self.add.setEnabled(paused and key in self._channels and not self._invalid)
        if index:
            value = track[index - 1][1]
        else:
            try:
                sample = sample_material({**self._properties, self._payload_key: self.payload}, preview_time)
                if "surface_detail" in sample:
                    sample["surface_detail"] = normalized_detail(sample["surface_detail"])
                value = _get_nested_value(sample, key)
            except (ValueError, TypeError, KeyError):
                value = None
        if isinstance(value, str):
            self.color.setText(value)
        elif isinstance(value, (int, float)):
            self.value.setValue(value)
        else:
            self.color.setText("#ffffff")
            self.value.setValue(0.)
        if self._invalid:
            self.hint.setText("Unsupported animation. Check validation before editing.")
        elif key not in self._channels:
            self.hint.setText("Switch back to a compatible pattern or remove each unavailable key.")
        elif len(track) < 2:
            self.hint.setText("Set a value and add a key. Move Time and add another to animate.")
        else:
            self.hint.setText(f"{len(track)} keys · Select a key to edit it. Save to update Lit view.")
        self.timeChanged.emit(preview_time)

    def _pick_color(self):
        selected = QColorDialog.getColor(QColor(self.color.text()), self, "Key color")
        if selected.isValid():
            self.color.setText(selected.name())

    def _jump_to_key(self, index):
        if index > 0:
            self._pause()
            self.time.setValue(self.keys.itemData(index))
            self._manual_seek()

    def _store_key(self):
        self._pause()
        key = self.channel.currentData()
        seconds = self.time.value()
        value = self.color.text().strip() if self._channels[key][1] is None else self.value.value()
        keys = [entry for entry in self._tracks.get(key, ()) if entry[0] != seconds]
        keys.append([seconds, value])
        try:
            result = normalize_animation(self._clip({key: sorted(keys)}), self._properties)
        except (TypeError, ValueError) as error:
            self.hint.setText(str(error))
            return
        self.beforeCommand.emit()
        self._tracks[key] = result["tracks"][key]
        self._edited()

    def _remove_key(self):
        self._pause()
        key = self.channel.currentData()
        self.beforeCommand.emit()
        self._tracks[key] = [entry for entry in self._tracks[key] if entry[0] != self.time.value()]
        if not self._tracks[key]:
            del self._tracks[key]
        self._edited()

    def _edited(self):
        self._original = None
        self.update_channels(self._properties, force=True)
        self.changed.emit()

    def _settings_changed(self):
        if self._tracks:
            self._original = None
            self.changed.emit()

    def _length_changed(self):
        end = max((track[-1][0] for track in self._tracks.values()), default=.01)
        if self.duration.value() < end:
            with QSignalBlocker(self.duration):
                self.duration.setValue(end)
            self.time.setMaximum(self.duration.value())
            self._seek()
            self.hint.setText(f"Length must include the last key at {end:g} s.")
        else:
            self.time.setMaximum(self.duration.value())
            self._seek()
        self._settings_changed()

    def _pause(self):
        self.play.setChecked(False)

    def _toggle(self, checked):
        self.play.setText("Pause" if checked else "Play swatch")
        for widget in (self.time, self.value, self.color, self.add, self.remove, self.pick):
            widget.setDisabled(checked)
        if checked:
            if self._playback_seconds is None:
                self._playback_seconds = self.time.value() if self.time.value() < self.duration.value() else 0.
            self._clock.start()
            self._timer.start()
        else:
            self._timer.stop()
            self._seek()

    def _advance(self):
        seconds = round((self._playback_seconds or 0.) + self._clock.restart() / 1000., 6)
        duration, rate = self.duration.value(), self.rate.value()
        clip = self._clip({})
        period = duration * (2 if clip.get("ping_pong") else 1)
        end = (duration + self.offset.value() if rate < 0 else period - self.offset.value())
        finished = not self.loop.isChecked() and rate and seconds * abs(rate) >= end
        self._playback_seconds = max(end / abs(rate), 0.) if finished else seconds
        with QSignalBlocker(self.time):
            self.time.setValue(round(clip_time(clip, self._playback_seconds), 6))
        self._seek()
        if finished:
            self._pause()
            self._playback_seconds = None

    def hideEvent(self, event):
        # Qt may already have disposed child widgets during application shutdown.
        if isValid(self.play) and isValid(self._timer):
            self._pause()
        super().hideEvent(event)
