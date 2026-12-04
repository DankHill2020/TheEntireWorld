"""Embedded reference-pose joint viewport for skeleton assets."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget


def reference_joint_positions(bones: list[dict[str, Any]]) -> dict[str, tuple[float, float, float]]:
    """Resolve parent-relative joint translations without inventing missing bind poses."""
    named = {str(bone.get("name") or bone.get("id") or ""): bone for bone in bones}
    resolved: dict[str, tuple[float, float, float]] = {}

    def local_position(bone: dict[str, Any]) -> tuple[float, float, float]:
        pose = bone.get("reference_pose") or bone.get("transform") or {}
        raw = bone.get("reference_translation")
        if raw is None and isinstance(pose, dict):
            raw = pose.get("translation") or pose.get("position")
        if not isinstance(raw, (list, tuple)) or len(raw) < 3:
            return (0.0, 0.0, 0.0)
        try:
            point = tuple(float(raw[index]) for index in range(3))
        except (TypeError, ValueError):
            return (0.0, 0.0, 0.0)
        return point if all(math.isfinite(value) for value in point) else (0.0, 0.0, 0.0)

    def resolve(name: str, visiting: set[str]) -> tuple[float, float, float]:
        if name in resolved:
            return resolved[name]
        bone = named[name]
        local = local_position(bone)
        parent = str(bone.get("parent") or bone.get("parent_id") or "")
        if parent in named and parent not in visiting and parent != name:
            origin = resolve(parent, visiting | {name})
            local = tuple(local[index] + origin[index] for index in range(3))
        resolved[name] = local
        return local

    for name in named:
        if name:
            resolve(name, set())
    return resolved


def load_obj_preview(path: str | Path) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]], str]:
    """Load bounded OBJ geometry for an embedded preview; never substitute a fake mesh."""
    source = Path(path)
    if not source.is_file():
        return [], [], "Mesh source is missing."
    if source.suffix.casefold() != ".obj":
        return [], [], f"Embedded mesh preview does not yet read {source.suffix or 'this format'}."
    if source.stat().st_size > 20 * 1024 * 1024:
        return [], [], "Mesh source is too large for the embedded preview (20 MiB limit)."
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    try:
        with source.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if line.startswith("v "):
                    parts = line.split()
                    if len(parts) < 4 or len(vertices) >= 250_000:
                        return [], [], "Mesh source exceeds the preview vertex limit."
                    vertex = tuple(float(value) for value in parts[1:4])
                    if not all(math.isfinite(value) for value in vertex):
                        return [], [], "Mesh source has nonfinite vertex coordinates."
                    vertices.append(vertex)
                elif line.startswith("f "):
                    indices = []
                    for token in line.split()[1:]:
                        raw = int(token.split("/")[0])
                        index = raw - 1 if raw > 0 else len(vertices) + raw
                        if index < 0 or index >= len(vertices):
                            return [], [], "Mesh source has invalid face indices."
                        indices.append(index)
                    for index in range(1, len(indices) - 1):
                        if len(faces) >= 100_000:
                            return [], [], "Mesh source exceeds the preview triangle limit."
                        faces.append((indices[0], indices[index], indices[index + 1]))
    except (OSError, ValueError, IndexError):
        return [], [], "Mesh source could not be parsed for preview."
    if not vertices or not faces:
        return [], [], "Mesh source contains no renderable triangles."
    return vertices, faces, f"{len(vertices):,} vertices · {len(faces):,} triangles"


class SkeletonViewportWidget(QWidget):
    """Orthographic orbit view of reference joints; no skin or mesh is inferred."""

    boneSelected = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAccessibleName("Skeleton reference pose viewport")
        self.setMinimumSize(300, 260)
        self._bones: list[dict[str, Any]] = []
        self._positions: dict[str, tuple[float, float, float]] = {}
        self._screen_positions: dict[str, QPointF] = {}
        self._mesh_vertices: list[tuple[float, float, float]] = []
        self._mesh_faces: list[tuple[int, int, int]] = []
        self._mesh_status = ""
        self._hit_volumes: list[dict[str, Any]] = []
        self._mode = "lit"
        self._selected = ""
        self._yaw = -0.35
        self._pitch = 0.15
        self._zoom = 1.0
        self._drag_start = None
        self._dragged = False

    def set_bones(self, bones: list[dict[str, Any]]) -> None:
        self._bones = [dict(bone) for bone in bones]
        self._positions = reference_joint_positions(self._bones)
        if self._selected not in self._positions:
            self._selected = ""
        self.update()

    def set_selected_bone(self, name: str) -> None:
        self._selected = name if name in self._positions else ""
        self.update()

    def set_hit_volumes(self, volumes: list[dict[str, Any]]) -> None:
        """Overlay authored combat volumes on their reference-pose bones."""
        self._hit_volumes = [dict(volume) for volume in volumes if isinstance(volume, dict)]
        self.update()

    def set_mesh(self, vertices: list[tuple[float, float, float]], faces: list[tuple[int, int, int]], status: str = "") -> None:
        self._mesh_vertices = vertices
        self._mesh_faces = faces
        self._mesh_status = status
        self.update()

    def set_mode(self, mode: str) -> None:
        self._mode = str(mode or "lit")
        self.update()

    def _project(self, point: tuple[float, float, float], center: tuple[float, float, float], scale: float) -> QPointF:
        x, y, z = (point[index] - center[index] for index in range(3))
        side = x * math.cos(self._yaw) + z * math.sin(self._yaw)
        depth = -x * math.sin(self._yaw) + z * math.cos(self._yaw)
        height = y * math.cos(self._pitch) - depth * math.sin(self._pitch)
        return QPointF(self.width() / 2 + side * scale, self.height() / 2 - height * scale)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor("#08131e"))
        painter.setPen(QColor("#bdd3e4"))
        painter.drawText(14, 23, "REFERENCE SKELETON · JOINTS")
        painter.setPen(QColor("#829eaf"))
        painter.drawText(14, self.height() - 14, "Drag: orbit  ·  Wheel: zoom  ·  Click: select bone")
        if not self._positions and not self._mesh_vertices:
            painter.drawText(self.rect(), Qt.AlignCenter, self._mesh_status or "No bones to preview")
            painter.end()
            return
        points = list(self._mesh_vertices) if self._mesh_vertices else list(self._positions.values())
        bounds_min = tuple(min(point[index] for point in points) for index in range(3))
        bounds_max = tuple(max(point[index] for point in points) for index in range(3))
        center = tuple((bounds_min[index] + bounds_max[index]) / 2 for index in range(3))
        span = max(bounds_max[index] - bounds_min[index] for index in range(3))
        scale = min(self.width() * 0.78, self.height() * 0.72) * self._zoom / max(span, 0.1)
        if self._mesh_vertices:
            if self._mode in {"lit", "wireframe"}:
                step = max(1, math.ceil(len(self._mesh_faces) / 6000))
                projected = [self._project(vertex, center, scale) for vertex in self._mesh_vertices]
                faces = self._mesh_faces[::step]
                def view_depth(index: int) -> float:
                    x, y, z = self._mesh_vertices[index]
                    rotated = -x * math.sin(self._yaw) + z * math.cos(self._yaw)
                    return y * math.sin(self._pitch) + rotated * math.cos(self._pitch)
                faces = sorted(faces, key=lambda face: sum(view_depth(index) for index in face) / 3)
                for face in faces:
                    polygon = QPolygonF([projected[index] for index in face])
                    painter.setPen(QPen(QColor("#347293" if self._mode == "lit" else "#69b7d7"), 0.7))
                    painter.setBrush(QColor("#1c4055") if self._mode == "lit" else Qt.NoBrush)
                    painter.drawPolygon(polygon)
            else:
                painter.setPen(QColor("#efbd86"))
                painter.drawText(14, 46, f"{self._mode.replace('_', ' ').title()} needs source data not loaded by this preview.")
            painter.setPen(QColor("#829eaf"))
            painter.drawText(14, 44 if self._mode in {"lit", "wireframe"} else 66, self._mesh_status)
        elif self._mesh_status:
            painter.setPen(QColor("#efbd86"))
            painter.drawText(14, 45, self._mesh_status)
        self._screen_positions = {name: self._project(point, center, scale) for name, point in self._positions.items()}
        by_name = {str(bone.get("name") or bone.get("id") or ""): bone for bone in self._bones}
        for name, bone in by_name.items():
            parent = str(bone.get("parent") or bone.get("parent_id") or "")
            if name in self._screen_positions and parent in self._screen_positions:
                highlighted = name == self._selected or parent == self._selected
                painter.setPen(QPen(QColor("#67e8bd" if highlighted else "#60a8d0"), 2 if highlighted else 1.4))
                painter.drawLine(self._screen_positions[parent], self._screen_positions[name])
        for name, point in self._screen_positions.items():
            selected = name == self._selected
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#ffe29b" if selected else "#9cd9f6"))
            painter.drawEllipse(point, 5 if selected else 3, 5 if selected else 3)
        for volume in self._hit_volumes:
            if not bool(volume.get("enabled", True)):
                continue
            bone_name = str(volume.get("bone_id") or "")
            bone_position = self._positions.get(bone_name)
            if bone_position is None:
                continue
            offset = volume.get("center_offset") or (0.0, 0.0, 0.0)
            try:
                center_3d = tuple(bone_position[index] + float(offset[index]) for index in range(3))
            except (TypeError, ValueError, IndexError):
                center_3d = bone_position
            center_2d = self._project(center_3d, center, scale)
            raw_color = volume.get("color") or (0.75, 0.35, 1.0, 0.38)
            try:
                color = QColor.fromRgbF(*(float(raw_color[index]) for index in range(4)))
            except (TypeError, ValueError, IndexError):
                color = QColor(190, 90, 255, 105)
            outline = QColor(color); outline.setAlpha(225)
            painter.setPen(QPen(outline, 2.0)); painter.setBrush(color)
            shape = str(volume.get("shape") or "capsule")
            radius = max(3.0, float(volume.get("radius", 0.15)) * scale)
            half_height = max(radius, float(volume.get("half_height", 0.25)) * scale)
            if shape == "sphere":
                painter.drawEllipse(center_2d, radius, radius)
            elif shape == "box":
                extents = volume.get("half_extents") or (0.15, 0.25, 0.15)
                try:
                    width = max(4.0, float(extents[0]) * scale * 2.0)
                    height = max(4.0, float(extents[1]) * scale * 2.0)
                except (TypeError, ValueError, IndexError):
                    width, height = radius * 2.0, half_height * 2.0
                painter.drawRect(center_2d.x() - width / 2.0, center_2d.y() - height / 2.0, width, height)
            else:
                painter.drawRoundedRect(
                    center_2d.x() - radius, center_2d.y() - half_height,
                    radius * 2.0, half_height * 2.0, radius, radius,
                )
            painter.setPen(outline)
            painter.drawText(center_2d + QPointF(radius + 4.0, -4.0), str(volume.get("zone_id") or ""))
        if self._selected:
            point = self._screen_positions[self._selected]
            painter.setPen(QColor("#ffe29b"))
            painter.drawText(point + QPointF(9, -8), self._selected)
        if max(bounds_max[index] - bounds_min[index] for index in range(3)) < 0.001:
            painter.setPen(QColor("#efbd86"))
            painter.drawText(14, 45, "Reference translations unavailable; joints overlap at the origin.")
        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_start = event.position()
            self._dragged = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_start is not None and event.buttons() & Qt.LeftButton:
            delta = event.position() - self._drag_start
            if abs(delta.x()) + abs(delta.y()) > 2:
                self._dragged = True
                self._yaw += delta.x() * 0.008
                self._pitch = max(-1.25, min(1.25, self._pitch + delta.y() * 0.008))
                self._drag_start = event.position()
                self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and not self._dragged:
            candidates = ((name, (point - event.position()).manhattanLength()) for name, point in self._screen_positions.items())
            nearest = min(candidates, key=lambda item: item[1], default=("", float("inf")))
            if nearest[1] <= 12:
                self.set_selected_bone(nearest[0])
                self.boneSelected.emit(nearest[0])
        self._drag_start = None
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:
        self._zoom = max(0.2, min(8.0, self._zoom * (1.12 if event.angleDelta().y() > 0 else 1 / 1.12)))
        self.update()
        event.accept()
