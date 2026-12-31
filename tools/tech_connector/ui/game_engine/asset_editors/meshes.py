"""Inspect and preview procedural and imported geometry and edit material slots."""

from __future__ import annotations
from copy import deepcopy
import json
import math
from pathlib import Path
from typing import Any
from tech_connector.game_engine.assets import AssetDatabase, ProceduralGraphAssetService
from tech_connector.game_engine.authoring.procedural_graph_tooling_service import build_procedural_execution_plan
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from tech_connector.ui.game_engine.skeleton_viewport import SkeletonViewportWidget, load_obj_preview

from .table_values import (
    _table_text,
    _is_int,
    _safe_int,
)


class ProceduralGeometryPreviewCanvas(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent); self.meshes: dict[str, dict[str, Any]] = {}; self.angle = 35.0
        self.setMinimumHeight(320)

    def set_geometry(self, meshes: dict[str, dict[str, Any]], angle: float | None = None) -> None:
        self.meshes = deepcopy(meshes)
        if angle is not None: self.angle = float(angle)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self); painter.setRenderHint(QPainter.Antialiasing, True); painter.fillRect(self.rect(), QColor("#071018"))
        all_points = [tuple(float(v) for v in point[:3]) for mesh in self.meshes.values() for point in mesh.get("vertices") or ()]
        if not all_points:
            painter.setPen(QColor("#8aa4b5")); painter.drawText(self.rect(), Qt.AlignCenter, "Cook the graph to preview generated geometry")
            return
        radians = math.radians(self.angle); cosine, sine = math.cos(radians), math.sin(radians)
        transformed = [(point[0] * cosine - point[2] * sine, point[1]) for point in all_points]
        minimum = [min(point[axis] for point in transformed) for axis in (0, 1)]; maximum = [max(point[axis] for point in transformed) for axis in (0, 1)]
        extent = max(maximum[0] - minimum[0], maximum[1] - minimum[1], 1.0e-6); scale = min(self.width(), self.height()) * 0.78 / extent
        def project(point):
            x = point[0] * cosine - point[2] * sine; y = point[1]
            return QPointF(self.width() * .5 + (x - (minimum[0] + maximum[0]) * .5) * scale,
                           self.height() * .5 - (y - (minimum[1] + maximum[1]) * .5) * scale)
        painter.setPen(QPen(QColor("#63d7c5"), 1.1))
        for mesh in self.meshes.values():
            vertices = [tuple(float(v) for v in point[:3]) for point in mesh.get("vertices") or ()]
            for face in mesh.get("faces") or ():
                polygon = [project(vertices[int(index)]) for index in face]
                for index, point in enumerate(polygon): painter.drawLine(point, polygon[(index + 1) % len(polygon)])


class ProceduralGeometryPreviewWidget(QWidget):
    def __init__(self, project_root: str | Path, database: AssetDatabase, asset_id: str, parent=None) -> None:
        super().__init__(parent); self.service = ProceduralGraphAssetService(project_root, database); self.asset_id = asset_id
        root = QVBoxLayout(self); toolbar = QHBoxLayout(); refresh = QPushButton("Cook Preview", self)
        self.angle = QSlider(Qt.Horizontal, self); self.angle.setRange(-180, 180); self.angle.setValue(35); self.summary = QLabel("", self)
        toolbar.addWidget(refresh); toolbar.addWidget(QLabel("Orbit")); toolbar.addWidget(self.angle, 1); toolbar.addWidget(self.summary)
        root.addLayout(toolbar); self.canvas = ProceduralGeometryPreviewCanvas(self); root.addWidget(self.canvas, 1)
        refresh.clicked.connect(self.refresh); self.angle.valueChanged.connect(lambda value: self.canvas.set_geometry(self.canvas.meshes, value)); self.refresh()

    def refresh(self) -> None:
        try:
            result = self.service.cooker.cook(self.service.graph(self.asset_id)); self.canvas.set_geometry(result.payload.meshes, self.angle.value())
            vertices = sum(len(mesh.get("vertices") or ()) for mesh in result.payload.meshes.values()); faces = sum(len(mesh.get("faces") or ()) for mesh in result.payload.meshes.values())
            self.summary.setText(f"{len(result.payload.meshes)} meshes • {vertices:,} vertices • {faces:,} faces • {len(result.payload.instances):,} instances")
        except Exception as exc:
            self.summary.setText(f"Preview failed: {exc}"); self.canvas.set_geometry({})


class ProceduralDiagnosticsWidget(QWidget):
    def __init__(self, project_root: str | Path, database: AssetDatabase, asset_id: str, parent=None) -> None:
        super().__init__(parent); self.service = ProceduralGraphAssetService(project_root, database); self.asset_id = asset_id
        root = QVBoxLayout(self); toolbar = QHBoxLayout(); refresh = QPushButton("Profile Graph", self); self.summary = QLabel("", self)
        toolbar.addWidget(refresh); toolbar.addWidget(self.summary, 1); root.addLayout(toolbar)
        self.table = QTableWidget(0, 7, self); self.table.setHorizontalHeaderLabels(("Node", "Operation", "Backend", "Time ms", "Cache", "Points", "Instances")); root.addWidget(self.table, 1)
        refresh.clicked.connect(self.refresh); self.refresh()

    def refresh(self) -> None:
        try:
            diagnostics = self.service.diagnostics(self.asset_id); plan = build_procedural_execution_plan(self.service.graph(self.asset_id))
            backends = {node_id: stage.backend for stage in plan.stages for node_id in stage.node_ids}; self.table.setRowCount(0)
            for row_data in diagnostics["nodes"]:
                row = self.table.rowCount(); self.table.insertRow(row)
                values = (row_data["node_id"], row_data["operation"], backends.get(row_data["node_id"], "cpu"), f"{float(row_data['elapsed_ms']):.3f}", "hit" if row_data["cache_hit"] else "miss", row_data["point_count"], row_data["instance_count"])
                for column, value in enumerate(values): self.table.setItem(row, column, QTableWidgetItem(str(value)))
            self.summary.setText(f"{diagnostics['total_ms']:.2f} ms • {diagnostics['cache_hits']}/{len(diagnostics['nodes'])} cached • {plan.transfer_count} CPU/GPU transfers")
        except Exception as exc:
            self.summary.setText(f"Profiling failed: {exc}")


class MeshInspectionCanvas(QWidget):
    """Lightweight mesh-analysis view with explicit diagnostic display modes."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.mode = "lit"
        self.setMinimumHeight(250)
        self.setAccessibleName("Mesh inspection preview")

    def set_mode(self, mode: str) -> None:
        self.mode = str(mode or "lit").casefold().replace(" ", "_")
        self.setAccessibleDescription(f"Mesh preview showing {self.mode.replace('_', ' ')} visualization")
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#071018"))
        width, height = float(self.width()), float(self.height())
        center = QPointF(width * 0.5, height * 0.52)
        scale = min(width, height) * 0.28
        if self.mode == "uv_checker":
            size = scale * 1.65
            left, top = center.x() - size * 0.5, center.y() - size * 0.5
            for y in range(8):
                for x in range(8):
                    color = QColor("#2b6380" if (x + y) % 2 else "#163247")
                    painter.fillRect(QRectF(left + x * size / 8, top + y * size / 8, size / 8, size / 8), color)
            painter.setPen(QPen(QColor("#75d7ff"), 2))
            painter.drawRect(QRectF(left, top, size, size))
            painter.drawLine(QPointF(left, top + size), QPointF(left + size * 0.5, top))
            painter.drawLine(QPointF(left + size * 0.5, top), QPointF(left + size, top + size))
        else:
            points = [QPointF(center.x() + x * scale, center.y() + y * scale) for x, y in ((-0.65,-0.45),(0.15,-0.72),(0.68,-0.25),(0.55,0.55),(-0.3,0.72),(-0.72,0.2))]
            painter.setBrush(QColor("#294b61" if self.mode != "collision" else "#2d413f"))
            painter.setPen(QPen(QColor("#78c9ef"), 2))
            painter.drawPolygon(QPolygonF(points))
            for first, second in ((0,2),(0,3),(0,4),(1,3),(1,5),(2,4),(2,5)):
                painter.drawLine(points[first], points[second])
            if self.mode == "normals":
                painter.setPen(QPen(QColor("#70efad"), 2))
                for point in points:
                    painter.drawLine(point, QPointF(point.x(), point.y() - scale * 0.22))
            elif self.mode == "collision":
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor("#ffbf69"), 3, Qt.DashLine))
                painter.drawEllipse(QRectF(center.x() - scale * 0.9, center.y() - scale * 0.82, scale * 1.8, scale * 1.64))
            elif self.mode == "wireframe":
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor("#8ad8ff"), 1))
                painter.drawPolygon(QPolygonF(points))
        painter.setPen(QColor("#9fb7c8"))
        painter.drawText(QRectF(12, 10, width - 24, 24), Qt.AlignLeft, self.mode.replace("_", " ").title())


class MeshInspectionEditorWidget(QWidget):
    """Mesh viewport diagnostics, source statistics, and platform cost estimates."""

    changed = Signal()
    PLATFORM_BUDGETS = {
        "desktop": (1_000_000, 128 * 1024 * 1024),
        "mobile": (250_000, 32 * 1024 * 1024),
        "web": (500_000, 64 * 1024 * 1024),
    }

    def __init__(self, source_path: str | Path, asset_type: str, parent=None, *, database: AssetDatabase | None = None) -> None:
        super().__init__(parent)
        self.source_path = Path(source_path)
        self.asset_type = str(asset_type)
        self.database = database
        self._values: dict[str, Any] = {}
        self._statistics: dict[str, Any] = {}
        self._loading = False
        root = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.mode = QComboBox(self)
        for label, value in (("Lit", "lit"), ("Wireframe", "wireframe"), ("UV Checker", "uv_checker"), ("Vertex Normals", "normals"), ("Collision", "collision")):
            self.mode.addItem(label, value)
        self.lod = QComboBox(self)
        self.platform = QComboBox(self)
        self.platform.addItems(["desktop", "mobile", "web"])
        controls.addWidget(QLabel("Visualization")); controls.addWidget(self.mode)
        controls.addWidget(QLabel("LOD")); controls.addWidget(self.lod)
        controls.addWidget(QLabel("Budget")); controls.addWidget(self.platform)
        controls.addStretch(1); root.addLayout(controls)
        self.canvas = SkeletonViewportWidget(self); root.addWidget(self.canvas, 2)
        self.summary = QLabel(self); self.summary.setWordWrap(True); self.summary.setAccessibleName("Mesh performance summary"); root.addWidget(self.summary)
        self.metrics = QTableWidget(0, 3, self)
        self.metrics.setHorizontalHeaderLabels(["Metric", "Value", "Meaning"])
        self.metrics.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.metrics.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.metrics, 1)
        self.mode.currentIndexChanged.connect(self._changed)
        self.lod.currentIndexChanged.connect(self._changed)
        self.platform.currentTextChanged.connect(self._changed)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._values = dict(values or {})
        preview = dict(self._values.get("mesh_preview") or {})
        self._statistics = self._inspect_source(self._values)
        geometry = self._values.get("source_geometry") or self._values.get("source_path") or self.source_path
        geometry_path = Path(str(geometry))
        if not geometry_path.is_absolute():
            geometry_path = self.source_path.parent / geometry_path
        vertices, faces, status = load_obj_preview(geometry_path)
        self.canvas.set_mesh(vertices, faces, status)
        if vertices:
            self._statistics.update({
                "vertices": len(vertices),
                "triangles": len(faces),
                "source_bytes": geometry_path.stat().st_size,
                "bounds": {
                    "minimum": [min(vertex[axis] for vertex in vertices) for axis in range(3)],
                    "maximum": [max(vertex[axis] for vertex in vertices) for axis in range(3)],
                },
            })
        skeleton_id = str(self._values.get("skeleton_id") or "")
        skeleton = self.database.asset(skeleton_id) if self.database and skeleton_id else None
        if skeleton is not None:
            try:
                payload = json.loads(skeleton.source_path.read_text(encoding="utf-8"))
                self.canvas.set_bones(list(dict(payload.get("properties") or {}).get("bones") or []))
            except (OSError, ValueError, TypeError):
                self.canvas.set_bones([])
        else:
            self.canvas.set_bones([])
        self._loading = True
        mode_index = self.mode.findData(str(preview.get("visualization") or "lit"))
        self.mode.setCurrentIndex(max(0, mode_index))
        self.platform.setCurrentText(str(preview.get("platform") or "desktop"))
        self.lod.clear()
        lods = list(self._values.get("lods") or ())
        self.lod.addItem("LOD 0 · 100%", 100.0)
        authored = lods[1:] if lods and float(dict(lods[0]).get("triangle_percent", 100.0)) == 100.0 else lods
        for index, item in enumerate(authored, 1):
            percent = float(dict(item).get("triangle_percent", 100.0))
            self.lod.addItem(f"LOD {index} · {percent:g}%", percent)
        requested = int(preview.get("lod", 0))
        self.lod.setCurrentIndex(max(0, min(requested, self.lod.count() - 1)))
        self._loading = False
        self._refresh_report()

    def settings(self) -> dict[str, Any]:
        return {"mesh_preview": {"visualization": str(self.mode.currentData() or "lit"), "lod": self.lod.currentIndex(), "platform": self.platform.currentText()}}

    def update_related_settings(self, values: dict[str, Any]) -> None:
        """Refresh LOD and slot costs without reparsing a potentially large source mesh."""
        selected = self.lod.currentIndex(); self._values.update(deepcopy(dict(values or {})))
        if "material_slots" in values or "materials" in values:
            self._statistics["material_slots"] = len(values.get("material_slots") or values.get("materials") or ())
        self._loading = True; self.lod.clear(); lods = list(self._values.get("lods") or ())
        self.lod.addItem("LOD 0 · 100%", 100.0)
        authored = lods[1:] if lods and float(dict(lods[0]).get("triangle_percent", 100.0)) == 100.0 else lods
        for index, item in enumerate(authored, 1):
            percent = float(dict(item).get("triangle_percent", 100.0)); self.lod.addItem(f"LOD {index} · {percent:g}%", percent)
        self.lod.setCurrentIndex(max(0, min(selected, self.lod.count() - 1))); self._loading = False; self._refresh_report()

    def report(self) -> dict[str, Any]:
        source_triangles = int(self._statistics.get("triangles") or 0)
        ratio = float(self.lod.currentData() or 100.0) / 100.0
        triangles = max(0, round(source_triangles * ratio))
        vertices = int(self._statistics.get("vertices") or 0)
        uv_channels = max(0, int(self._statistics.get("uv_channels") or 0))
        stride = 12 + 12 + 16 + uv_channels * 8 + (16 if self.asset_type == "tc.skeletal_mesh" else 0)
        gpu_bytes = vertices * stride + triangles * 3 * (2 if vertices < 65536 else 4)
        slots = max(1, int(self._statistics.get("material_slots") or 0))
        triangle_budget, memory_budget = self.PLATFORM_BUDGETS.get(self.platform.currentText(), self.PLATFORM_BUDGETS["desktop"])
        return {**self._statistics, "lod": self.lod.currentIndex(), "triangle_percent": ratio * 100.0,
                "visible_triangles": triangles, "estimated_gpu_bytes": gpu_bytes, "estimated_draw_calls": slots,
                "triangle_budget": triangle_budget, "memory_budget": memory_budget,
                "over_budget": triangles > triangle_budget or gpu_bytes > memory_budget}

    def validation_issues(self) -> list[str]:
        return []

    def _changed(self, *_args) -> None:
        if not self._loading:
            self._refresh_report(); self.changed.emit()

    def _refresh_report(self) -> None:
        self.canvas.set_mode(str(self.mode.currentData() or "lit"))
        report = self.report(); self.metrics.setRowCount(0)
        bounds = report.get("bounds") or {}; minimum, maximum = bounds.get("minimum", []), bounds.get("maximum", [])
        rows = (
            ("Source vertices", f"{int(report.get('vertices') or 0):,}", "Imported vertex count"),
            ("Visible triangles", f"{int(report['visible_triangles']):,}", f"LOD {report['lod']} at {report['triangle_percent']:g}%"),
            ("UV channels", str(int(report.get("uv_channels") or 0)), "Texture coordinate sets"),
            ("Normals", "Present" if report.get("has_normals") else "Missing", "Imported vertex-normal data"),
            ("Material slots / draws", f"{int(report.get('material_slots') or 0)} / {report['estimated_draw_calls']}", "Estimated draw submissions"),
            ("GPU geometry", self._format_bytes(report["estimated_gpu_bytes"]), "Vertex and index buffers"),
            ("Source file", self._format_bytes(int(report.get("source_bytes") or 0)), self.source_path.name),
            ("Bounds minimum", self._vector(minimum), "Local-space XYZ"),
            ("Bounds maximum", self._vector(maximum), "Local-space XYZ"),
        )
        for values in rows:
            row = self.metrics.rowCount(); self.metrics.insertRow(row)
            for column, value in enumerate(values): self.metrics.setItem(row, column, QTableWidgetItem(str(value)))
        status = "OVER BUDGET" if report["over_budget"] else "Within budget"
        self.summary.setText(f"{status} for {self.platform.currentText()} • {report['visible_triangles']:,} / {report['triangle_budget']:,} triangles • {self._format_bytes(report['estimated_gpu_bytes'])} / {self._format_bytes(report['memory_budget'])} geometry memory")
        self.summary.setStyleSheet("color:#ef8793; font-weight:700;" if report["over_budget"] else "color:#72d9ca;")

    def _inspect_source(self, values: dict[str, Any]) -> dict[str, Any]:
        supplied = dict(values.get("mesh_statistics") or values.get("statistics") or {})
        result = {
            "vertices": int(supplied.get("vertices") or supplied.get("vertex_count") or 0),
            "triangles": int(supplied.get("triangles") or supplied.get("triangle_count") or 0),
            "uv_channels": int(supplied.get("uv_channels") or 0),
            "has_normals": bool(supplied.get("has_normals", False)),
            "material_slots": len(values.get("material_slots") or values.get("materials") or ()),
            "bounds": dict(supplied.get("bounds") or values.get("bounds") or {}),
            "source_bytes": self.source_path.stat().st_size if self.source_path.is_file() else 0,
        }
        if self.source_path.suffix.casefold() != ".obj" or not self.source_path.is_file():
            return result
        vertices: list[tuple[float, float, float]] = []; triangles = texture_coordinates = normals = 0; materials: set[str] = set()
        try:
            with self.source_path.open("r", encoding="utf-8", errors="ignore") as stream:
                for line in stream:
                    if line.startswith("v "):
                        parts = line.split()
                        if len(parts) >= 4: vertices.append((float(parts[1]), float(parts[2]), float(parts[3])))
                    elif line.startswith("vt "): texture_coordinates += 1
                    elif line.startswith("vn "): normals += 1
                    elif line.startswith("f "): triangles += max(0, len(line.split()) - 3)
                    elif line.startswith("usemtl "): materials.add(line[7:].strip())
        except (OSError, ValueError):
            return result
        result.update({"vertices": len(vertices), "triangles": triangles, "uv_channels": 1 if texture_coordinates else 0,
                       "has_normals": bool(normals), "material_slots": len(materials) or result["material_slots"]})
        if vertices:
            result["bounds"] = {"minimum": [min(value[index] for value in vertices) for index in range(3)],
                                "maximum": [max(value[index] for value in vertices) for index in range(3)]}
        return result

    @staticmethod
    def _vector(values: Any) -> str:
        return ", ".join(f"{float(value):g}" for value in values) if values else "Unavailable"

    @staticmethod
    def _format_bytes(value: int) -> str:
        size = float(max(0, int(value)))
        for unit in ("B", "KiB", "MiB", "GiB"):
            if size < 1024.0 or unit == "GiB": return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
            size /= 1024.0
        return f"{size:.1f} GiB"


class MeshGeometryEditorWidget(QWidget):
    """Import-safe geometry processing controls for static and skeletal meshes."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); form = QFormLayout()
        self.normals = QComboBox(self); self.normals.addItems(["preserve", "recompute_if_missing", "recompute"])
        self.tangents = QComboBox(self); self.tangents.addItems(["preserve", "mikktspace", "recompute"])
        self.lightmap = QCheckBox("Generate non-overlapping lightmap UVs")
        self.lightmap_channel = QSpinBox(self); self.lightmap_channel.setRange(0, 15)
        self.weld = QDoubleSpinBox(self); self.weld.setRange(0.0, 10.0); self.weld.setDecimals(6)
        self.degenerate = QCheckBox("Remove degenerate triangles")
        self.cpu_access = QCheckBox("Allow CPU access")
        self.streaming = QCheckBox("Enable geometry streaming")
        form.addRow("Normals", self.normals); form.addRow("Tangents", self.tangents)
        form.addRow("Lightmap UVs", self.lightmap); form.addRow("Lightmap Channel", self.lightmap_channel)
        form.addRow("Weld Threshold", self.weld); form.addRow("Cleanup", self.degenerate)
        form.addRow("Runtime Access", self.cpu_access); form.addRow("Streaming", self.streaming)
        root.addLayout(form); root.addStretch(1); self._loading = False
        for widget in (self.normals, self.tangents): widget.currentTextChanged.connect(self._edited)
        for widget in (self.lightmap, self.degenerate, self.cpu_access, self.streaming): widget.toggled.connect(self._edited)
        for widget in (self.lightmap_channel, self.weld): widget.valueChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        settings = dict(values.get("geometry") or values.get("geometry_settings") or {})
        self._loading = True; self.normals.setCurrentText(str(settings.get("normals") or "preserve")); self.tangents.setCurrentText(str(settings.get("tangents") or "mikktspace"))
        self.lightmap.setChecked(bool(settings.get("generate_lightmap_uvs", True))); self.lightmap_channel.setValue(int(settings.get("lightmap_uv_channel", 1)))
        self.weld.setValue(float(settings.get("weld_threshold", 0.0001))); self.degenerate.setChecked(bool(settings.get("remove_degenerates", True)))
        self.cpu_access.setChecked(bool(settings.get("allow_cpu_access", False))); self.streaming.setChecked(bool(settings.get("streaming", True))); self._loading = False

    def settings(self) -> dict[str, Any]:
        return {"geometry": {"normals": self.normals.currentText(), "tangents": self.tangents.currentText(), "generate_lightmap_uvs": self.lightmap.isChecked(), "lightmap_uv_channel": self.lightmap_channel.value(), "weld_threshold": self.weld.value(), "remove_degenerates": self.degenerate.isChecked(), "allow_cpu_access": self.cpu_access.isChecked(), "streaming": self.streaming.isChecked()}}

    def validation_issues(self) -> list[str]:
        return ["Lightmap UV channel must differ from the primary texture UV channel 0."] if self.lightmap.isChecked() and self.lightmap_channel.value() == 0 else []

    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class MeshMaterialSlotsEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self)
        self.table = QTableWidget(0, 4, self); self.table.setHorizontalHeaderLabels(["Slot", "Material Asset ID", "Section", "Cast Shadow"]); self.table.setSelectionBehavior(QAbstractItemView.SelectRows); root.addWidget(self.table, 1)
        controls = QHBoxLayout(); add = QPushButton("+ Slot"); remove = QPushButton("Delete"); controls.addWidget(add); controls.addWidget(remove); controls.addStretch(1); root.addLayout(controls)
        self._loading = False; add.clicked.connect(self._add); remove.clicked.connect(self._remove); self.table.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self.table.setRowCount(0)
        for index, value in enumerate(values.get("material_slots") or values.get("materials") or []):
            row = dict(value) if isinstance(value, dict) else {"material_asset_id": value}
            self._append(str(row.get("name") or f"Slot {index}"), str(row.get("material_asset_id") or row.get("asset_id") or ""), int(row.get("section", index)), bool(row.get("cast_shadow", True)))
        self._loading = False

    def settings(self) -> dict[str, Any]:
        return {"material_slots": [{"name": _table_text(self.table, row, 0), "material_asset_id": _table_text(self.table, row, 1), "section": _safe_int(_table_text(self.table, row, 2), row), "cast_shadow": _table_text(self.table, row, 3).casefold() in {"yes", "true", "1", "on"}} for row in range(self.table.rowCount())]}

    def validation_issues(self) -> list[str]:
        return [
            f"Material slot row {row + 1} needs a whole-number section index."
            for row in range(self.table.rowCount())
            if not _is_int(_table_text(self.table, row, 2))
        ]

    def _append(self, name: str, asset_id: str, section: int, shadow: bool) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((name, asset_id, section, "Yes" if shadow else "No")): self.table.setItem(row, column, QTableWidgetItem(str(value)))

    def _add(self) -> None: self._append(f"Slot {self.table.rowCount()}", "", self.table.rowCount(), True); self.changed.emit()
    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self.changed.emit()
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()
