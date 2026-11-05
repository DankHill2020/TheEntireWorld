"""Editable text and linked-image rendering for the image editor."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter


def text_extent(data: dict) -> tuple[float, float]:
    font = QFont(str(data.get("font_family") or "Arial"))
    font.setPixelSize(max(6, int(data.get("font_size") or 32)))
    metrics = QFontMetricsF(font)
    lines = str(data.get("text") or "").split("\n")
    width = max((metrics.horizontalAdvance(line) for line in lines), default=0.0)
    return width, metrics.lineSpacing() * max(1, len(lines))


def render_text(data: dict, width: int, height: int) -> QImage:
    image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    font = QFont(str(data.get("font_family") or "Arial"))
    font.setPixelSize(max(6, int(data.get("font_size") or 32)))
    metrics = QFontMetricsF(font)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.TextAntialiasing)
    painter.setFont(font)
    color = QColor(str(data.get("color") or "#ffffff"))
    painter.setPen(color if color.isValid() else QColor("#ffffff"))
    x = float(data.get("x", 0))
    y = float(data.get("y", 0)) + metrics.ascent()
    for line in str(data.get("text") or "").split("\n"):
        painter.drawText(x, y, line)
        y += metrics.lineSpacing()
    painter.end()
    return image


def render_linked(source: QImage, data: dict, width: int, height: int) -> QImage:
    image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    if source.isNull():
        return image
    scale = max(0.01, min(20.0, float(data.get("scale", 1.0))))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.drawImage(
        QRectF(float(data.get("x", 0)), float(data.get("y", 0)),
               source.width() * scale, source.height() * scale),
        source,
    )
    painter.end()
    return image


def load_link_source(path: str) -> QImage:
    source = QImage(str(Path(path)))
    if source.isNull():
        raise ValueError(f"Could not load linked image: {path}")
    return source


def image_content_bounds(layers: list, width: int, height: int) -> QRectF:
    """Bounds of visible raster content, excluding text annotations."""
    canvas = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.transparent)
    painter = QPainter(canvas)
    for layer in layers:
        if layer.visible and layer.smart_kind != "text":
            painter.setOpacity(layer.opacity)
            layer_image = layer.image
            if layer.mask is not None and layer.mask_enabled:
                layer_image = layer.image.copy()
                mask_painter = QPainter(layer_image)
                mask_painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                mask_painter.drawImage(0, 0, layer.mask)
                mask_painter.end()
            painter.drawImage(0, 0, layer_image)
    painter.end()
    try:
        from PIL import Image
        straight = canvas.convertToFormat(QImage.Format_RGBA8888)
        pixels = bytes(straight.constBits())
        content = Image.frombytes("RGBA", (width, height), pixels, "raw", "RGBA", straight.bytesPerLine())
        bounds = content.getchannel("A").getbbox()
        if bounds:
            left, top, right, bottom = bounds
            return QRectF(left, top, right - left, bottom - top)
    except ImportError:
        pass
    return QRectF(0, 0, width, height)


def align_data(data: dict, item_width: float, item_height: float,
               target: QRectF, horizontal: str, vertical: str, margin: int = 0) -> dict:
    result = dict(data)
    if horizontal == "Left":
        result["x"] = target.left() + margin
    elif horizontal == "Right":
        result["x"] = target.right() - item_width - margin
    else:
        result["x"] = target.center().x() - item_width / 2
    if vertical == "Top":
        result["y"] = target.top() + margin
    elif vertical == "Bottom":
        result["y"] = target.bottom() - item_height - margin
    else:
        result["y"] = target.center().y() - item_height / 2
    return result
