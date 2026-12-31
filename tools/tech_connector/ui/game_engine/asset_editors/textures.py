"""Inspect texture data, channels, mipmaps and platform settings."""

from __future__ import annotations
from typing import Any
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .table_values import (
    _table_text,
    _is_int,
    _safe_int,
)


class TextureInspectorEditorWidget(QWidget):
    """Texture import intent, mip, compression, and channel-packing controls."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self); form = QFormLayout()
        self.usage = QComboBox(self); self.usage.addItems(["color", "normal", "masks", "hdr", "ui", "data", "cubemap", "volume"])
        self.color_space = QComboBox(self); self.color_space.addItems(["srgb", "linear", "acescg"])
        self.compression = QComboBox(self); self.compression.addItems(["auto", "bc1", "bc3", "bc5", "bc6h", "bc7", "astc", "etc2", "uncompressed"])
        self.mips = QCheckBox("Generate full mip chain", self)
        self.max_size = QComboBox(self); self.max_size.addItems(["0", "256", "512", "1024", "2048", "4096", "8192", "16384"])
        self.streaming = QCheckBox("Stream high-resolution mips", self)
        self.virtual = QCheckBox("Virtual texture", self)
        self.channel_pack = QLineEdit(self); self.channel_pack.setPlaceholderText("R=AO, G=Roughness, B=Metalness, A=Mask")
        form.addRow("Usage", self.usage); form.addRow("Color Space", self.color_space)
        form.addRow("Compression", self.compression); form.addRow("Mips", self.mips)
        form.addRow("Maximum Size", self.max_size); form.addRow("Streaming", self.streaming)
        form.addRow("Virtual Texture", self.virtual); form.addRow("Channel Packing", self.channel_pack)
        root.addLayout(form)
        self.summary = QLabel(self); self.summary.setWordWrap(True); root.addWidget(self.summary); root.addStretch(1)
        for widget in (self.usage, self.color_space, self.compression, self.max_size): widget.currentTextChanged.connect(self._edited)
        for widget in (self.mips, self.streaming, self.virtual): widget.toggled.connect(self._edited)
        self.channel_pack.editingFinished.connect(self._edited)
        self._loading = False

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True
        self.usage.setCurrentText(str(values.get("usage") or "color"))
        self.color_space.setCurrentText(str(values.get("color_space") or "srgb"))
        self.compression.setCurrentText(str(values.get("compression") or "auto"))
        self.mips.setChecked(bool(values.get("generate_mips", True)))
        self.max_size.setCurrentText(str(values.get("max_size", 0)))
        self.streaming.setChecked(bool(values.get("streaming", True)))
        self.virtual.setChecked(bool(values.get("virtual_texture", False)))
        self.channel_pack.setText(str(values.get("channel_packing") or ""))
        self._loading = False; self._refresh_summary()

    def settings(self) -> dict[str, Any]:
        return {"usage": self.usage.currentText(), "color_space": self.color_space.currentText(),
                "compression": self.compression.currentText(), "generate_mips": self.mips.isChecked(),
                "max_size": int(self.max_size.currentText()), "streaming": self.streaming.isChecked(),
                "virtual_texture": self.virtual.isChecked(), "channel_packing": self.channel_pack.text().strip()}

    def validation_issues(self) -> list[str]:
        issues = []
        if self.usage.currentText() in {"normal", "masks", "data"} and self.color_space.currentText() != "linear":
            issues.append(f"{self.usage.currentText().title()} textures should use Linear color space.")
        if self.usage.currentText() == "normal" and self.compression.currentText() not in {"auto", "bc5", "astc", "uncompressed"}:
            issues.append("Normal maps should use BC5, ASTC, or automatic compression.")
        return issues

    def _edited(self, *_args) -> None:
        if not self._loading:
            if self.usage.currentText() in {"normal", "masks", "data"}: self.color_space.setCurrentText("linear")
            self._refresh_summary(); self.changed.emit()

    def _refresh_summary(self) -> None:
        self.summary.setText(f"{self.usage.currentText().title()} • {self.color_space.currentText()} • {self.compression.currentText().upper()} • " + ("mipped" if self.mips.isChecked() else "no mips"))


class TextureChannelEditorWidget(QWidget):
    """Channel interpretation and normal/alpha transforms applied before cook."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); form = QFormLayout(self); self._loading = False
        self.swizzles = []
        for channel in "RGBA":
            control = QComboBox(self); control.addItems(["R", "G", "B", "A", "0", "1"])
            form.addRow(f"Output {channel}", control); self.swizzles.append(control)
            control.currentTextChanged.connect(self._edited)
        self.alpha = QComboBox(self); self.alpha.addItems(["straight", "premultiplied", "opaque", "coverage"])
        self.flip_green = QCheckBox("Flip green channel for DirectX-style normal maps", self)
        form.addRow("Alpha Interpretation", self.alpha); form.addRow("Normal Convention", self.flip_green)
        self.alpha.currentTextChanged.connect(self._edited); self.flip_green.toggled.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        channels = dict(values.get("channels") or {}); swizzle = str(channels.get("swizzle") or "RGBA").upper()
        self._loading = True
        for index, control in enumerate(self.swizzles): control.setCurrentText(swizzle[index] if index < len(swizzle) else "RGBA"[index])
        self.alpha.setCurrentText(str(channels.get("alpha_mode") or "straight")); self.flip_green.setChecked(bool(channels.get("flip_green", False))); self._loading = False

    def settings(self) -> dict[str, Any]:
        return {"channels": {"swizzle": "".join(control.currentText() for control in self.swizzles), "alpha_mode": self.alpha.currentText(), "flip_green": self.flip_green.isChecked()}}

    def validation_issues(self) -> list[str]:
        return []

    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class TextureMipEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); form = QFormLayout(self); self._loading = False
        self.filter = QComboBox(self); self.filter.addItems(["kaiser", "lanczos", "box", "nearest"])
        self.address = QComboBox(self); self.address.addItems(["wrap", "clamp", "mirror", "border"])
        self.lod_bias = QDoubleSpinBox(self); self.lod_bias.setRange(-8.0, 16.0); self.lod_bias.setDecimals(2)
        self.sharpen = QDoubleSpinBox(self); self.sharpen.setRange(0.0, 10.0); self.sharpen.setDecimals(2)
        self.preserve_coverage = QCheckBox("Preserve alpha-test coverage", self)
        self.alpha_reference = QDoubleSpinBox(self); self.alpha_reference.setRange(0.0, 1.0); self.alpha_reference.setDecimals(3); self.alpha_reference.setValue(0.5)
        for label, widget in (("Downsample Filter", self.filter), ("Address Mode", self.address), ("LOD Bias", self.lod_bias), ("Sharpen", self.sharpen), ("Alpha Coverage", self.preserve_coverage), ("Alpha Reference", self.alpha_reference)): form.addRow(label, widget)
        for widget in (self.filter, self.address): widget.currentTextChanged.connect(self._edited)
        for widget in (self.lod_bias, self.sharpen, self.alpha_reference): widget.valueChanged.connect(self._edited)
        self.preserve_coverage.toggled.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        settings = dict(values.get("mip_settings") or {}); self._loading = True
        self.filter.setCurrentText(str(settings.get("filter") or "kaiser")); self.address.setCurrentText(str(settings.get("address_mode") or "wrap")); self.lod_bias.setValue(float(settings.get("lod_bias", 0.0))); self.sharpen.setValue(float(settings.get("sharpen", 0.0))); self.preserve_coverage.setChecked(bool(settings.get("preserve_alpha_coverage", False))); self.alpha_reference.setValue(float(settings.get("alpha_reference", 0.5))); self._loading = False

    def settings(self) -> dict[str, Any]:
        return {"mip_settings": {"filter": self.filter.currentText(), "address_mode": self.address.currentText(), "lod_bias": self.lod_bias.value(), "sharpen": self.sharpen.value(), "preserve_alpha_coverage": self.preserve_coverage.isChecked(), "alpha_reference": self.alpha_reference.value()}}

    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class TexturePlatformEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); self._loading = False
        root.addWidget(QLabel("Optional platform overrides; Automatic inherits the shared import settings."))
        self.table = QTableWidget(0, 4, self); self.table.setHorizontalHeaderLabels(["Platform", "Format", "Max Size", "Quality"]); root.addWidget(self.table, 1)
        controls = QHBoxLayout(); add = QPushButton("+ Platform"); remove = QPushButton("Delete"); controls.addWidget(add); controls.addWidget(remove); controls.addStretch(1); root.addLayout(controls)
        add.clicked.connect(self._add); remove.clicked.connect(self._remove); self.table.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self.table.setRowCount(0)
        for platform, override in dict(values.get("platform_overrides") or {}).items():
            data = dict(override); self._append(str(platform), str(data.get("format") or "auto"), int(data.get("max_size", 0)), str(data.get("quality") or "normal"))
        self._loading = False

    def settings(self) -> dict[str, Any]:
        return {"platform_overrides": {_table_text(self.table, row, 0): {"format": _table_text(self.table, row, 1) or "auto", "max_size": _safe_int(_table_text(self.table, row, 2)), "quality": _table_text(self.table, row, 3) or "normal"} for row in range(self.table.rowCount()) if _table_text(self.table, row, 0)}}

    def validation_issues(self) -> list[str]:
        names = [_table_text(self.table, row, 0).casefold() for row in range(self.table.rowCount())]
        issues = ["Texture platform overrides must use unique platform names."] if len(names) != len(set(names)) else []
        issues.extend(f"Texture platform row {row + 1} needs a whole-number maximum size." for row in range(self.table.rowCount()) if not _is_int(_table_text(self.table, row, 2)))
        return issues

    def _append(self, platform: str, texture_format: str, max_size: int, quality: str) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((platform, texture_format, max_size, quality)): self.table.setItem(row, column, QTableWidgetItem(str(value)))
    def _add(self) -> None: self._append("windows", "auto", 0, "normal"); self.changed.emit()
    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self.changed.emit()
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()
