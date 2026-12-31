"""Read the source skeleton and scale its joints and axes to the mesh."""

from __future__ import annotations
from pathlib import Path
import re
from typing import Dict, Tuple

from .body_landmarks import (
    _sanitize_studio_template_core_points,
)
from .mesh_sections import (
    get_mesh_bounds,
)
from .skeleton_layout import (
    Vector3,
    DEFAULT_PLACEMENT_TEMPLATE,
    TEMPLATE_CORE_JOINTS,
)


_TEMPLATE_POINT_CACHE: Dict[Tuple[str, float], Dict[str, Vector3]] = {}
_TEMPLATE_AXIS_CACHE: Dict[Tuple[str, float], Dict[str, Dict[str, Vector3]]] = {}
def extract_studio_template_core_points(
    template_path: str = DEFAULT_PLACEMENT_TEMPLATE,
) -> Dict[str, Vector3]:
    """Read authored bind-pose world positions directly from a Maya ASCII template."""
    source = Path(template_path).expanduser().resolve()
    if not source.exists():
        raise RuntimeError("Rig template does not exist: {0}".format(source))
    if source.suffix.lower() != ".ma":
        raise RuntimeError(
            "Placement extraction requires a Maya ASCII template with bind-pose matrices: {0}".format(source)
        )
    cache_key = (str(source).lower(), float(source.stat().st_mtime))
    cached = _TEMPLATE_POINT_CACHE.get(cache_key)
    if cached:
        return dict(cached)

    contents = source.read_text(encoding="utf-8", errors="replace")
    joint_blocks = {}
    block_pattern = re.compile(
        r'createNode\s+joint\s+-n\s+"([^"]+)"[^;]*;(.*?)(?=\ncreateNode\s|\Z)',
        re.DOTALL,
    )
    matrix_pattern = re.compile(
        r'setAttr\s+"\.bps"\s+-type\s+"matrix"\s+(.*?);',
        re.DOTALL,
    )
    translation_pattern = re.compile(
        r'setAttr\s+"\.t"\s+-type\s+"double3"\s+(.*?);',
        re.DOTALL,
    )
    number_pattern = re.compile(
        r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'
    )
    for match in block_pattern.finditer(contents):
        joint_blocks[match.group(1)] = match.group(2)

    points = {}
    missing = []
    for canonical_name, template_name in TEMPLATE_CORE_JOINTS.items():
        block = joint_blocks.get(template_name, "")
        matrix_match = matrix_pattern.search(block)
        if not matrix_match:
            missing.append(template_name)
            continue
        values = [float(value) for value in number_pattern.findall(matrix_match.group(1))]
        if len(values) != 16:
            missing.append(template_name)
            continue
        points[canonical_name] = (values[12], values[13], values[14])
    if missing:
        raise RuntimeError(
            "Studio rig template is missing usable bind-pose matrices for: {0}".format(
                ", ".join(missing)
            )
        )
    points = _sanitize_studio_template_core_points(points)
    _TEMPLATE_POINT_CACHE.clear()
    _TEMPLATE_POINT_CACHE[cache_key] = dict(points)
    return points


def extract_studio_template_joint_axes(
    template_path: str = DEFAULT_PLACEMENT_TEMPLATE,
) -> Dict[str, Dict[str, Vector3]]:
    """Read each joint's authored world-space XYZ basis from its bind matrix."""
    source = Path(template_path).expanduser().resolve()
    if not source.exists() or source.suffix.lower() != ".ma":
        raise RuntimeError(
            "Joint-axis extraction requires the Maya ASCII rig template: {0}".format(
                source
            )
        )
    cache_key = (str(source).lower(), float(source.stat().st_mtime))
    cached = _TEMPLATE_AXIS_CACHE.get(cache_key)
    if cached is not None:
        return {name: dict(axes) for name, axes in cached.items()}

    contents = source.read_text(encoding="utf-8", errors="replace")
    block_pattern = re.compile(
        r'createNode\s+joint\s+-n\s+"([^"]+)"[^;]*;(.*?)(?=\ncreateNode\s|\Z)',
        re.DOTALL,
    )
    matrix_pattern = re.compile(
        r'setAttr\s+"\.bps"\s+-type\s+"matrix"\s+(.*?);',
        re.DOTALL,
    )
    translation_pattern = re.compile(
        r'setAttr\s+"\.t"\s+-type\s+"double3"\s+(.*?);',
        re.DOTALL,
    )
    number_pattern = re.compile(
        r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'
    )
    axes_by_name = {}
    for match in block_pattern.finditer(contents):
        matrix_match = matrix_pattern.search(match.group(2))
        if not matrix_match:
            continue
        values = [
            float(value) for value in number_pattern.findall(matrix_match.group(1))
        ]
        if len(values) != 16:
            continue
        axes = {
            "x": tuple(values[0:3]),
            "y": tuple(values[4:7]),
            "z": tuple(values[8:11]),
        }
        translation_match = translation_pattern.search(match.group(2))
        if translation_match:
            translation = [
                float(value)
                for value in number_pattern.findall(translation_match.group(1))
            ]
            if len(translation) == 3:
                axes["translate"] = tuple(translation)
        axes_by_name[match.group(1)] = axes
    if not axes_by_name:
        raise RuntimeError(
            "Rig template contains no usable bind-pose joint axes: {0}".format(
                source
            )
        )
    _TEMPLATE_AXIS_CACHE.clear()
    _TEMPLATE_AXIS_CACHE[cache_key] = axes_by_name
    return {name: dict(axes) for name, axes in axes_by_name.items()}


def solve_studio_template_points(
    mesh: str,
    template_path: str = DEFAULT_PLACEMENT_TEMPLATE,
) -> Tuple[Dict[str, Vector3], Dict[str, float]]:
    """Scale the authored studio skeleton into the target mesh as the proposal."""
    source_points = extract_studio_template_core_points(template_path)
    bounds = get_mesh_bounds(mesh)
    source_values = list(source_points.values())
    source_min_x = min(point[0] for point in source_values)
    source_max_x = max(point[0] for point in source_values)
    source_min_y = min(point[1] for point in source_values)
    source_max_y = max(point[1] for point in source_values)
    source_center_x = (source_min_x + source_max_x) * 0.5
    source_width = max(source_max_x - source_min_x, 1.0e-6)
    source_height = max(source_max_y - source_min_y, 1.0e-6)
    source_center_z_values = [
        source_points[name][2]
        for name in ("origin", "pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "neck", "head")
        if name in source_points
    ]
    source_center_z = sum(source_center_z_values) / float(len(source_center_z_values))
    target_center = bounds["center"]
    target_min = bounds["min"]

    points = {}
    for name, point in source_points.items():
        x_normalized = (point[0] - source_center_x) / source_width
        y_normalized = (point[1] - source_min_y) / source_height
        points[name] = (
            target_center.x + x_normalized * bounds["width"],
            target_min.y + y_normalized * bounds["height"],
            target_center.z + ((point[2] - source_center_z) / source_height) * bounds["height"],
        )
    return points, {name: 0.72 for name in points}
