"""Compare captured frames with reference images, landmarks and expected interface colors."""

from __future__ import annotations

from pathlib import Path
import struct
from typing import Any


def compare_bmp_baseline(
    reference: Path, actual: Path, *,
    channel_tolerance: int = 20, max_changed_fraction: float = 0.002,
    dynamic_rect: tuple[int, int, int, int] | None = None,
) -> dict[str, Any]:
    """Compare static pixels and, optionally, dynamic blue actor/gold obstacle landmarks."""
    def pixels(path: Path) -> tuple[tuple[int, int], bytes, int]:
        data = path.read_bytes()
        if len(data) < 54 or data[:2] != b"BM":
            raise ValueError("Visual regression requires a 24-bit BMP.")
        offset = struct.unpack_from("<I", data, 10)[0]
        width, height = struct.unpack_from("<ii", data, 18)
        planes = struct.unpack_from("<H", data, 26)[0]
        depth = struct.unpack_from("<H", data, 28)[0]
        compression = struct.unpack_from("<I", data, 30)[0]
        if (width <= 0 or height <= 0 or planes != 1 or depth != 24 or
                compression != 0 or offset < 54):
            raise ValueError("Visual regression requires an uncompressed 24-bit BMP.")
        stride = (width * 3 + 3) & ~3
        end = offset + stride * height
        if end > len(data):
            raise ValueError("Visual regression BMP is truncated.")
        return (width, height), data[offset:end], stride

    size_a, first, stride_a = pixels(reference)
    size_b, second, stride_b = pixels(actual)
    if size_a != size_b or stride_a != stride_b:
        return {"passed": False, "reason": "dimensions_changed",
                "reference_size": size_a, "actual_size": size_b}
    width, height = size_a
    if dynamic_rect is not None:
        x0, y0, x1, y1 = dynamic_rect
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
            raise ValueError("Dynamic visual region is outside the BMP.")
        if x0 == 0 and y0 == 0 and x1 == width and y1 == height:
            raise ValueError("Dynamic visual region cannot cover the entire BMP.")
    changed = 0
    total_delta = 0
    compared = 0
    landmarks = [{"blue": [], "gold": []}, {"blue": [], "gold": []}]
    for row in range(height):
        begin = row * stride_a
        for column in range(width):
            offset = begin + column * 3
            delta = max(abs(first[offset + channel] - second[offset + channel])
                        for channel in range(3))
            inside_dynamic = dynamic_rect is not None and x0 <= column < x1 and y0 <= height - 1 - row < y1
            if inside_dynamic:
                for image_index, image in enumerate((first, second)):
                    blue, green, red = image[offset:offset + 3]
                    point = (column, height - 1 - row)
                    if blue > red + 35 and blue > green + 15 and blue > 100 and red < 150:
                        landmarks[image_index]["blue"].append(point)
                    if red > 170 and green > 140 and blue < 190 and red > blue + 20:
                        landmarks[image_index]["gold"].append(point)
                continue
            total_delta += delta
            changed += delta > channel_tolerance
            compared += 1
    fraction = changed / compared
    semantic: dict[str, Any] = {}
    if dynamic_rect is not None:
        for color in ("blue", "gold"):
            expected, observed = (landmarks[index][color] for index in (0, 1))
            def bounds(points: list[tuple[int, int]]) -> tuple[int, int, int, int]:
                return (min(point[0] for point in points), min(point[1] for point in points),
                        max(point[0] for point in points), max(point[1] for point in points))
            expected_bounds = bounds(expected) if expected else None
            observed_bounds = bounds(observed) if observed else None
            count_ratio = min(len(expected), len(observed)) / max(len(expected), len(observed)) if expected and observed else 0.0
            aligned = bool(expected_bounds and observed_bounds and all(
                abs(a - b) <= 20 for a, b in zip(expected_bounds, observed_bounds)))
            semantic[color] = {"reference_pixels": len(expected), "actual_pixels": len(observed),
                               "count_ratio": count_ratio, "reference_bounds": expected_bounds,
                               "actual_bounds": observed_bounds, "passed": count_ratio >= 0.8 and aligned}
    passed = fraction <= max_changed_fraction and all(item["passed"] for item in semantic.values())
    return {"passed": passed, "changed_fraction": fraction,
            "mean_max_channel_delta": total_delta / compared,
            "channel_tolerance": channel_tolerance,
            "max_changed_fraction": max_changed_fraction,
            "dynamic_rect": dynamic_rect, "dynamic_landmarks": semantic,
            "reference": str(reference), "actual": str(actual)}


def check_visual_landmarks(screenshot: Path, *, button_x: float = 0.16,
                           button_y: float = 0.14, panel_y: float = 0.04) -> dict[str, Any]:
    """Probe stable HUD pixels in the actual captured D3D11 back buffer."""
    with screenshot.open("rb") as stream:
        header = stream.read(54)
        if len(header) != 54 or header[:2] != b"BM":
            raise ValueError("Visual baseline requires a 24-bit BMP screenshot.")
        offset = struct.unpack_from("<I", header, 10)[0]
        width, height = struct.unpack_from("<ii", header, 18)
        planes = struct.unpack_from("<H", header, 26)[0]
        depth = struct.unpack_from("<H", header, 28)[0]
        compression = struct.unpack_from("<I", header, 30)[0]
        if (depth != 24 or planes != 1 or compression != 0 or
                width < 400 or height < 200 or offset < 54):
            raise ValueError("Visual baseline has unsupported dimensions or pixel format.")
        row_bytes = (width * 3 + 3) & ~3
        stream.seek(0, 2)
        if stream.tell() < offset + row_bytes * height:
            raise ValueError("Visual baseline BMP is truncated.")

        def pixel(x: int, y: int) -> tuple[int, int, int]:
            stream.seek(offset + (height - 1 - y) * row_bytes + x * 3)
            blue, green, red = stream.read(3)
            return red, green, blue

        panel = pixel(round(width * 0.20), round(height * panel_y))
        button = pixel(round(width * button_x), round(height * button_y))
        sky = pixel(round(width * 0.42), round(height * 0.07))
    distance = lambda left, right: sum(abs(a - b) for a, b in zip(left, right))
    passed = distance(panel, sky) > 110 and distance(button, sky) > 95 and button[2] > button[0] + 25
    return {"passed": passed, "panel_rgb": panel, "button_rgb": button, "sky_rgb": sky,
            "panel_sky_distance": distance(panel, sky), "button_sky_distance": distance(button, sky)}


def check_ui_image_pixels(screenshot: Path) -> dict[str, Any]:
    """Check that the authored image rect contains actual texture detail, not a flat placeholder."""
    with screenshot.open("rb") as stream:
        header = stream.read(54)
        if len(header) != 54 or header[:2] != b"BM" or struct.unpack_from("<H", header, 28)[0] != 24:
            raise ValueError("UI image check requires a 24-bit BMP screenshot.")
        offset = struct.unpack_from("<I", header, 10)[0]
        width, height = struct.unpack_from("<ii", header, 18)
        planes = struct.unpack_from("<H", header, 26)[0]
        compression = struct.unpack_from("<I", header, 30)[0]
        if width < 400 or height < 200 or planes != 1 or compression != 0 or offset < 54:
            raise ValueError("UI image capture has unsupported dimensions or pixel format.")
        row_bytes = (width * 3 + 3) & ~3
        stream.seek(0, 2)
        if stream.tell() < offset + row_bytes * height:
            raise ValueError("UI image capture BMP is truncated.")
        # Interior of character_icon's 248,76,56,42 canvas rectangle.
        colors = []
        for canvas_y in (84, 92, 100, 108):
            for canvas_x in (255, 265, 275, 285, 295):
                x = round(canvas_x * width / 1280)
                y = round(canvas_y * height / 720)
                stream.seek(offset + (height - 1 - y) * row_bytes + x * 3)
                colors.append(tuple(stream.read(3)))
    luminance = [sum(color) for color in colors]
    spread = max(luminance) - min(luminance)
    return {"passed": len(set(colors)) >= 6 and spread >= 60,
            "distinct_colors": len(set(colors)), "luminance_spread": spread}
