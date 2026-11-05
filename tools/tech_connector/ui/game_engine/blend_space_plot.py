"""Interactive authored sample/weight view for animation blend spaces."""
from __future__ import annotations
import math
from typing import Any, Mapping
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget


class BlendSpacePlot(QWidget):
    positionChanged = Signal(float, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(160)
        self.setAccessibleName("Blend space interactive sample weights")
        self.setToolTip("Click or drag to preview animation blend weights")
        self._values: dict[str, Any] = {}
        self._weights: dict[str, float] = {}
        self._query = (0., 0.)

    def set_preview(self, values: Mapping[str, Any], weights: Mapping[str, float], x: float, y: float) -> None:
        self._values = dict(values)
        self._weights = dict(weights)
        self._query = (x,y)
        self.update()

    def _bounds(self) -> tuple[float, float, float, float]:
        axes = self._values.get("axes") or []
        result = []
        for index in range(2):
            axis = axes[index] if index < len(axes) else {}
            low, high = float(axis.get("minimum",-1)), float(axis.get("maximum",1))
            result.extend((low, high if high > low else low+1))
        return tuple(result)

    def _rect(self) -> QRectF:
        return QRectF(35,15,max(1,self.width()-55),max(1,self.height()-45))

    def _point(self, x: float, y: float) -> QPointF:
        low,high,bottom,top = self._bounds();r=self._rect()
        return QPointF(r.left()+(x-low)/(high-low)*r.width(),r.bottom()-(y-bottom)/(top-bottom)*r.height())

    def paintEvent(self, event: Any) -> None:
        painter=QPainter(self);painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(),QColor("#161a16"));painter.setPen(QPen(QColor("#1f5f3a"),1));r=self._rect();painter.drawRect(r)
        for i in range(1,4):
            x=r.left()+r.width()*i/4;y=r.top()+r.height()*i/4
            painter.drawLine(QPointF(x,r.top()),QPointF(x,r.bottom()));painter.drawLine(QPointF(r.left(),y),QPointF(r.right(),y))
        dimensions=int(self._values.get("dimensions",2));center_y=sum(self._bounds()[2:])/2
        painter.save();painter.setClipRect(r.adjusted(-12,-12,12,12))
        for i,sample in enumerate(self._values.get("samples") or []):
            position=sample.get("position") or []
            if len(position)<dimensions or not all(math.isfinite(float(v)) for v in position):continue
            key=str(sample.get("id") or sample.get("clip_asset_id") or f"sample_{i}")
            weight=self._weights.get(key,0.);point=self._point(float(position[0]),float(position[1]) if dimensions==2 else center_y)
            painter.setBrush(QColor("#69d69a") if weight else QColor("#33463a"));painter.setPen(QColor("#cfcfcf"));radius=4+8*weight;painter.drawEllipse(point,radius,radius)
            text=f"{key} {weight:.0%}"
            text_width=painter.fontMetrics().horizontalAdvance(text)
            label=QPointF(min(r.right()-text_width,max(r.left(),point.x()+8)),max(r.top()+14,point.y()-8))
            painter.drawText(label,text)
        point=self._point(self._query[0],self._query[1] if dimensions==2 else center_y)
        painter.setPen(QPen(QColor("#ffcf70"),2));painter.drawLine(point-QPointF(8,0),point+QPointF(8,0));painter.drawLine(point-QPointF(0,8),point+QPointF(0,8));painter.restore()
        low,high,bottom,top=self._bounds();painter.setPen(QColor("#cfcfcf"));painter.drawText(35,self.height()-8,f"{low:g}   ← X →   {high:g}     Y: {bottom:g} … {top:g}")

    def _move_query(self, event: Any) -> None:
        r=self._rect();low,high,bottom,top=self._bounds()
        u=max(0.,min(1.,(event.position().x()-r.left())/r.width()))
        v=max(0.,min(1.,(r.bottom()-event.position().y())/r.height()))
        self.positionChanged.emit(low+u*(high-low),bottom+v*(top-bottom))

    def mousePressEvent(self, event: Any) -> None:
        if event.button()==Qt.LeftButton:self._move_query(event)

    def mouseMoveEvent(self, event: Any) -> None:
        if event.buttons() & Qt.LeftButton:self._move_query(event)
