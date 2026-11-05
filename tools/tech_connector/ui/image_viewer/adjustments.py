"""Raster color adjustments for the image editor's active layer."""

from __future__ import annotations

from PIL import Image, ImageFilter
from PySide6.QtGui import QImage


def _to_pil(image: QImage) -> Image.Image:
    rgba = image.convertToFormat(QImage.Format_RGBA8888)
    return Image.frombytes("RGBA", (rgba.width(), rgba.height()), bytes(rgba.bits()))


def _to_qimage(image: Image.Image) -> QImage:
    rgba = image.convert("RGBA")
    data = rgba.tobytes()
    return QImage(data, rgba.width, rgba.height, QImage.Format_RGBA8888).copy().convertToFormat(
        QImage.Format_ARGB32_Premultiplied
    )


def apply_levels(image: QImage, black: int, white: int, gamma: float) -> QImage:
    """Map input black/white points and gamma while preserving alpha."""
    if not 0 <= black < white <= 255 or not 0.1 <= gamma <= 10.0:
        raise ValueError("Levels require 0 ≤ black < white ≤ 255 and gamma 0.1–10.")
    source = _to_pil(image)
    red, green, blue, alpha = source.split()
    span = white - black
    lut = [round(255 * (max(0.0, min(1.0, (value - black) / span)) ** (1.0 / gamma)))
           for value in range(256)]
    return _to_qimage(Image.merge("RGBA", (red.point(lut), green.point(lut), blue.point(lut), alpha)))


def apply_hsv_vibrance(image: QImage, hue_degrees: int, saturation: int, vibrance: int) -> QImage:
    """Shift hue and adjust saturation, emphasizing muted colors for vibrance."""
    if not -180 <= hue_degrees <= 180 or not -100 <= saturation <= 100 or not -100 <= vibrance <= 100:
        raise ValueError("Hue must be ±180; saturation and vibrance must be ±100.")
    source = _to_pil(image)
    alpha = source.getchannel("A")
    hue, sat, value = source.convert("RGB").convert("HSV").split()
    offset = round(hue_degrees * 256 / 360)
    hue = hue.point(lambda channel: (channel + offset) % 256)
    def adjust_sat(channel: int) -> int:
        shifted = max(0.0, min(255.0, channel * (1.0 + saturation / 100.0)))
        muted = 1.0 - shifted / 255.0
        if vibrance >= 0:
            shifted += (255.0 - shifted) * (vibrance / 100.0) * muted
        else:
            shifted *= 1.0 + (vibrance / 100.0) * muted
        return round(max(0.0, min(255.0, shifted)))
    sat = sat.point(adjust_sat)
    rgb = Image.merge("HSV", (hue, sat, value)).convert("RGB")
    rgb.putalpha(alpha)
    return _to_qimage(rgb)


def make_drop_shadow(image: QImage, offset_x: int, offset_y: int, blur_radius: int,
                     opacity: int) -> QImage:
    """Make a separate, editable shadow layer from the source layer's alpha."""
    if not 0 <= blur_radius <= 100 or not 0 <= opacity <= 100:
        raise ValueError("Blur and opacity are outside their supported ranges.")
    source = _to_pil(image)
    alpha = source.getchannel("A")
    if alpha.getextrema()[0] == 255:
        raise ValueError("The active layer fills the canvas; a drop shadow needs transparent edges.")
    blurred = alpha.filter(ImageFilter.GaussianBlur(blur_radius)) if blur_radius else alpha
    shifted = Image.new("L", source.size, 0)
    shifted.paste(blurred, (offset_x, offset_y))
    shadow = Image.new("RGBA", source.size, (0, 0, 0, 0))
    shadow.putalpha(shifted.point(lambda value: round(value * opacity / 100.0)))
    return _to_qimage(shadow)
