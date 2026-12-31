"""Draw, erase and clear review strokes on the viewport."""

from __future__ import annotations

import math
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor
from tech_connector.ui.dcc_viewer.mesh_painter.support import (
    SyncSketchMarkupOverlay,
    SyncSketchMarkupStroke,
)


class ReviewMarkups:
    """Draw, erase and clear review strokes on the viewport."""

    def current_syncsketch_markup_overlay(self, *, create: bool = True) -> SyncSketchMarkupOverlay | None:
        store = getattr(self, "syncsketch_markup_store", None)
        if store is None:
            return None
        frame = int(getattr(self, "_current_dcc_frame", 1) or 1)
        if create:
            return store.get_overlay_for_frame(frame)
        return store.frame_markups.get(frame)

    def set_syncsketch_markup_mode(self, enabled: bool) -> None:
        self.syncsketch_markup_enabled = bool(enabled)
        overlay = self.current_syncsketch_markup_overlay(create=bool(enabled))
        if overlay is not None:
            overlay.markup_enabled = bool(enabled)
        if hasattr(self, "syncsketch_markup_btn") and self.syncsketch_markup_btn.isChecked() != bool(enabled):
            self.syncsketch_markup_btn.setChecked(bool(enabled))
        self.is_syncsketch_markup_drawing = False
        self._active_syncsketch_markup_stroke = None
        self._resolved_shaded_status = "SyncSketch markup mode on." if enabled else "SyncSketch markup mode off."
        self.update_viewport_status()
        if getattr(self, "canvas", None) is not None:
            self.canvas.setCursor(Qt.CrossCursor)
            self.canvas.update()

    def toggle_syncsketch_markup_mode(self) -> None:
        self.set_syncsketch_markup_mode(not bool(getattr(self, "syncsketch_markup_enabled", False)))

    def begin_syncsketch_markup_stroke(self, pos: QPointF) -> None:
        overlay = self.current_syncsketch_markup_overlay(create=True)
        if overlay is None:
            return
        self.push_viewer_undo_state("SyncSketch markup")
        stroke = SyncSketchMarkupStroke("Pen", QColor(self.primary_color), max(2, min(18, int(self.brush_size / 8))))
        stroke.points.append(QPointF(pos))
        overlay.markup_enabled = True
        overlay.strokes.append(stroke)
        self._active_syncsketch_markup_stroke = stroke
        self.is_syncsketch_markup_drawing = True
        self._resolved_shaded_status = "SyncSketch markup stroke."
        self.update_viewport_status()

    def extend_syncsketch_markup_stroke(self, pos: QPointF) -> None:
        stroke = getattr(self, "_active_syncsketch_markup_stroke", None)
        if stroke is None:
            return
        if not stroke.points or math.hypot(pos.x() - stroke.points[-1].x(), pos.y() - stroke.points[-1].y()) >= 1.5:
            stroke.points.append(QPointF(pos))
            if getattr(self, "canvas", None) is not None:
                self.canvas.update()

    def end_syncsketch_markup_stroke(self) -> None:
        self.is_syncsketch_markup_drawing = False
        self._active_syncsketch_markup_stroke = None
        marked = []
        store = getattr(self, "syncsketch_markup_store", None)
        if store is not None:
            marked = store.get_marked_up_frame_indices()
        self._resolved_shaded_status = f"SyncSketch markup saved on {len(marked)} frame(s)."
        self.update_viewport_status()

    def begin_syncsketch_markup_erase(self, pos: QPointF) -> None:
        if str(getattr(self, "viewport_mode", "Paint") or "Paint") != "Paint":
            return
        self.push_viewer_undo_state("Erase SyncSketch markup")
        self._syncsketch_markup_erase_active = True
        self.erase_syncsketch_markup_at(pos)

    def erase_syncsketch_markup_at(self, pos: QPointF) -> int:
        overlay = self.current_syncsketch_markup_overlay(create=False)
        if overlay is None or not overlay.strokes:
            return 0
        radius = max(8.0, float(getattr(self, "brush_size", 24)) * 0.5)
        kept: list[SyncSketchMarkupStroke] = []
        removed = 0
        for stroke in overlay.strokes:
            if self._syncsketch_stroke_hits_point(stroke, pos, radius):
                removed += 1
            else:
                kept.append(stroke)
        if removed:
            overlay.strokes = kept
            self._resolved_shaded_status = f"Erased {removed} SyncSketch markup stroke(s)."
            self.update_viewport_status()
            if getattr(self, "canvas", None) is not None:
                self.canvas.update()
        return removed

    def end_syncsketch_markup_erase(self) -> None:
        self._syncsketch_markup_erase_active = False

    def _syncsketch_stroke_hits_point(self, stroke: SyncSketchMarkupStroke, pos: QPointF, radius: float) -> bool:
        points = list(getattr(stroke, "points", []) or [])
        if not points:
            return False
        px, py = float(pos.x()), float(pos.y())
        for point in points:
            if math.hypot(px - float(point.x()), py - float(point.y())) <= radius:
                return True
        for index in range(1, len(points)):
            if self._distance_to_screen_segment(pos, points[index - 1], points[index]) <= radius:
                return True
        return False

    def clear_all_syncsketch_markups(self) -> None:
        store = getattr(self, "syncsketch_markup_store", None)
        if store is None or not getattr(store, "frame_markups", {}):
            self._resolved_shaded_status = "No SyncSketch markups to clear."
            self.update_viewport_status()
            return
        self.push_viewer_undo_state("Clear SyncSketch markups")
        store.frame_markups.clear()
        self.is_syncsketch_markup_drawing = False
        self._active_syncsketch_markup_stroke = None
        self._resolved_shaded_status = "Cleared all SyncSketch markups."
        self.update_viewport_status()
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()
