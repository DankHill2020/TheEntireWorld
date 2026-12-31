"""Draw a lightweight layout from the same entity transforms that the starter uses."""

from __future__ import annotations

from collections.abc import Mapping
from math import cos, isfinite, radians, sin

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget


_MARKERS = {
    "Start": ("#83e6ff", {"player", "player_vehicle", "xr_origin", "ar_session"}),
    "Pickup": ("#ffd779", {"pickup"}),
    "Item": ("#c1f6b3", {"item_pickup", "weapon_pickup", "health_pickup", "ammo_pickup", "grabbable"}),
    "Enemy": ("#ff8881", {"enemy", "fighter_opponent"}),
    "Target": ("#c7adff", {"race_checkpoint", "navigation_target", "automatic_door", "interactable", "ar_placeable"}),
}
_SYMBOL = {role: label for label, (_, roles) in _MARKERS.items() for role in roles}
_SURFACES = {"walkable_surface", "drop_through_platform", "jump_pad", "platforming_obstacle"}
_PROPS = {"interactive_prop", "navigation_obstacle", "offroad_obstacle", "environment_architecture",
          "stage_boundary", "strategy_unit", "environment_prop"}


def _coordinates(value):
    """Only draw complete, finite vectors from the level document."""
    if not isinstance(value, (tuple, list)) or len(value) != 3:
        return None
    if not all(isinstance(axis, (int, float)) and not isinstance(axis, bool) for axis in value):
        return None
    try:
        vector = tuple(map(float, value))
    except OverflowError:
        return None
    return vector if all(isfinite(axis) for axis in vector) else None


def _project(x, y, z):
    return QPointF(-x - z * 0.35, -y - (z - x * 0.35) * 0.48)


def _block(position, scale, rotation):
    x, y, z = position
    a, b, c = (value * 0.5 for value in scale)
    rx, ry, rz = map(radians, rotation)

    def corner(i, j, k):
        j, k = j * cos(rx) - k * sin(rx), j * sin(rx) + k * cos(rx)
        i, k = i * cos(ry) + k * sin(ry), k * cos(ry) - i * sin(ry)
        i, j = i * cos(rz) - j * sin(rz), j * cos(rz) + i * sin(rz)
        return _project(x + i, y + j, z + k)

    return [corner(i, j, k) for j in (-b, b) for i, k in ((-a, -c), (a, -c), (a, c), (-a, c))]


class TemplateLayoutPreview(QWidget):
    """A schematic of the spawn area. No assets, GPU resources or scene workers are allocated."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(max(172, self.fontMetrics().height() * 6 + 50))
        self.setAccessibleName("Starter level layout")
        self.bounds = QRectF(-1, -1, 2, 2)
        self.legend = []
        self.blocks = []
        self.markers = []
        self.setToolTip("Schematic of the starting area. Open the level to see actual meshes and materials.")

    def set_world(self, world):
        self.blocks.clear()
        self.markers.clear()
        entities = world.get("entities") if isinstance(world, Mapping) else None
        if not isinstance(entities, (list, tuple)):
            entities = ()
        for entity in entities:
            if not isinstance(entity, Mapping):
                continue
            role = entity.get("role")
            transform = entity.get("transform")
            if not isinstance(role, str) or not isinstance(transform, Mapping):
                continue
            position = _coordinates(transform.get("position"))
            if position is None:
                continue
            if role in _SYMBOL:
                point = _project(*position)
                if isfinite(point.x()) and isfinite(point.y()):
                    self.markers.append((_SYMBOL[role], point))
            elif role in _SURFACES or role in _PROPS:
                scale = _coordinates(transform.get("scale", (1, 1, 1)))
                rotation = _coordinates(transform.get("rotation", (0, 0, 0)))
                if scale is None or rotation is None:
                    continue
                corners = _block(position, scale, rotation)
                if not all(isfinite(point.x()) and isfinite(point.y()) for point in corners):
                    continue
                self.blocks.append((position[2] - position[0] * 0.35, role in _SURFACES, corners))
        # Fit the playable area, leaving large ground planes as background.
        points = [point for _, point in self.markers]
        for _, surface, corners in self.blocks:
            if not surface or QPolygonF(corners).boundingRect().width() < 32:
                points.extend(corners)
        bounds = QPolygonF(points).boundingRect().adjusted(-1.2, -1.2, 1.2, 1.2)
        if not bounds.isValid() or not isfinite(bounds.width()) or not isfinite(bounds.height()):
            self.markers.clear()
            self.blocks.clear()
            bounds = QRectF(-1, -1, 2, 2)
        self.bounds = bounds
        self.blocks.sort(key=lambda block: block[0], reverse=True)
        self.legend = [key for key in _MARKERS if any(key == label for label, _ in self.markers)]
        counts = [f"{label} ({sum(tag == label for tag, _ in self.markers)})" for label in self.legend]
        self.setAccessibleDescription(", ".join(counts) or "Open floor")
        line = max(21, self.fontMetrics().height() + 3)
        self.setMinimumHeight(max(172, (len(self.legend) + 1) * line + 18))
        self.update()

    @staticmethod
    def _symbol(painter, label, point):
        color = QColor(_MARKERS[label][0])
        painter.setPen(QPen(QColor("#0c1c2a"), 1.6))
        painter.setBrush(color)
        if label == "Start":
            painter.drawEllipse(point, 6, 6)
            painter.setBrush(QColor("#173446"))
            painter.drawEllipse(point, 2, 2)
        else:
            offsets = {"Pickup": [(0, -6), (5, 0), (0, 6), (-5, 0)],
                       "Item": [(-6, -2), (6, -2), (6, 2), (-6, 2)],
                       "Enemy": [(0, -6), (6, 5), (-6, 5)],
                       "Target": [(-5, -5), (5, -5), (5, 5), (-5, 5)]}
            painter.drawPolygon(QPolygonF([point + QPointF(*offset) for offset in offsets[label]]))

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            background = QLinearGradient(0, 0, self.width(), self.height())
            background.setColorAt(0, QColor("#173249"))
            background.setColorAt(1, QColor("#0c1e31"))
            painter.setBrush(background)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(QRectF(self.rect()), 8, 8)
            metrics = self.fontMetrics()
            line = max(21, metrics.height() + 3)
            side = max(metrics.horizontalAdvance(s) for s in ("Layout", *self.legend)) + 48
            area = QRectF(side, 12, max(1, self.width() - side - 14), self.height() - 22)
            scale = min(area.width() / self.bounds.width(), area.height() / self.bounds.height())

            def at(point):
                return area.center() + (point - self.bounds.center()) * scale

            painter.save()
            painter.setClipRect(QRectF(side, 2, self.width() - side - 2, self.height() - 4))
            painter.setPen(QPen(QColor("#25435b"), 1))
            for x in range(-self.width(), self.width() * 2, 29):
                for slope in (0.35, -2.85):
                    painter.drawLine(QPointF(x, 0), QPointF(x + slope * self.height(), self.height()))
            for _, surface, corners in self.blocks:
                if surface and QPolygonF(corners).boundingRect().width() >= 32:
                    continue
                points = [at(p) for p in corners]
                color = QColor("#5aa99d" if surface else "#809dbb")
                painter.setPen(QPen(QColor("#1a384a"), 0.8))
                for face, factor in (((1, 2, 6, 5), 155), ((0, 1, 5, 4), 130), ((4, 5, 6, 7), 100)):
                    painter.setBrush(color.darker(factor))
                    painter.drawPolygon(QPolygonF([points[i] for i in face]))
            for label, point in self.markers:
                self._symbol(painter, label, at(point))
            painter.restore()
            painter.setPen(QColor("#c0d9eb"))
            painter.drawText(14, line, "Layout")
            for index, label in enumerate(self.legend):
                y = line * (index + 2)
                self._symbol(painter, label, QPointF(20, y - metrics.ascent() / 3))
                painter.setPen(QColor("#eef8ff"))
                painter.drawText(34, y, label)
