"""Edit the joint hierarchy, sockets and retarget pose."""

from __future__ import annotations
from typing import Any
from tech_connector.game_engine.assets import validate_skeleton_properties
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from tech_connector.ui.game_engine.skeleton_viewport import SkeletonViewportWidget

from .table_values import (
    _parse_cell_value,
    _table_text,
    _cell_is_checked,
    _parse_vector,
    _json_text,
    _safe_float,
)


class SkeletonHierarchyEditorWidget(QWidget):
    changed = Signal()
    poseUpdateRequested = Signal()
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        self._loading = False
        split = QSplitter(Qt.Horizontal, self)
        self.table = QTableWidget(0, 6, split)
        self.table.setHorizontalHeaderLabels(["Bone", "Parent", "Role", "Importance", "Reference Pose JSON", "Always Evaluate"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.viewport = SkeletonViewportWidget(split)
        split.addWidget(self.table)
        split.addWidget(self.viewport)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)
        controls = QHBoxLayout(); add = QPushButton("+ Bone"); remove = QPushButton("Delete"); controls.addWidget(add); controls.addWidget(remove); controls.addStretch(1); root.addLayout(controls)
        self.update_pose_button = QPushButton("Update Pose from Asset…", self)
        controls.addWidget(self.update_pose_button)
        self.update_pose_button.clicked.connect(self.poseUpdateRequested.emit)
        add.clicked.connect(self._add); remove.clicked.connect(self._remove)
        self.table.itemChanged.connect(self._edited)
        self.table.currentCellChanged.connect(self._select_table_bone)
        self.viewport.boneSelected.connect(self._select_viewport_bone)
    def load_settings(self, values: dict[str, Any]) -> None:
        preserve = set(str(name) for name in values.get("preserve_bones") or ()); self._loading = True; self.table.setRowCount(0)
        for index, raw in enumerate(values.get("bones") or []):
            data = dict(raw); name = str(data.get("name") or data.get("id") or f"bone_{index}"); self._append(name, str(data.get("parent") or data.get("parent_id") or ""), str(data.get("role") or data.get("semantic_role") or ""), float(data.get("importance", 1.0)), data.get("reference_pose") or data.get("transform") or {}, name in preserve, data)
        self._loading = False
        self._refresh_viewport()
    def settings(self) -> dict[str, Any]:
        bones = []; preserve = []
        for row in range(self.table.rowCount()):
            name = _table_text(self.table, row, 0)
            source = self.table.item(row, 0).data(Qt.UserRole) or {}
            bone = dict(source)
            bone.update({"name": name, "parent": _table_text(self.table, row, 1), "role": _table_text(self.table, row, 2), "importance": _safe_float(_table_text(self.table, row, 3), 1.0), "reference_pose": _parse_cell_value(_table_text(self.table, row, 4)) or {}})
            bones.append(bone)
            if _cell_is_checked(self.table, row, 5): preserve.append(name)
        return {"bones": bones, "preserve_bones": preserve}
    def validation_issues(self) -> list[str]:
        return [item.message for item in validate_skeleton_properties(self.settings()) if item.severity == "error" and item.code not in {"missing_socket_bone", "unknown_retarget_bone"}]
    def _append(self, name: str, parent: str, role: str, importance: float, pose: Any, preserve: bool, source: dict[str, Any] | None = None) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((name, parent, role, importance, _json_text(pose), "Yes" if preserve else "No")): self.table.setItem(row, column, QTableWidgetItem(str(value)))
        self.table.item(row, 0).setData(Qt.UserRole, dict(source or {}))
    def _add(self) -> None:
        self._append(f"bone_{self.table.rowCount()}", "", "", 1.0, {}, False)
        self._refresh_viewport(); self.changed.emit()
    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self._refresh_viewport(); self.changed.emit()
    def _edited(self, *_args) -> None:
        if not self._loading:
            self._refresh_viewport(); self.changed.emit()

    def _refresh_viewport(self) -> None:
        self.viewport.set_bones(self.settings()["bones"])
        self._select_table_bone(self.table.currentRow())

    def _select_table_bone(self, row: int, *_args) -> None:
        self.viewport.set_selected_bone(_table_text(self.table, row, 0) if row >= 0 else "")

    def _select_viewport_bone(self, name: str) -> None:
        for row in range(self.table.rowCount()):
            if _table_text(self.table, row, 0) == name:
                self.table.setCurrentCell(row, 0)
                self.table.selectRow(row)
                self.table.scrollToItem(self.table.item(row, 0))
                break


class SkeletonSocketsEditorWidget(QWidget):
    changed = Signal()
    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); self._loading = False
        self.table = QTableWidget(0, 5, self); self.table.setHorizontalHeaderLabels(["Socket", "Bone", "Translation", "Rotation", "Scale"]); root.addWidget(self.table, 1); controls = QHBoxLayout(); add = QPushButton("+ Socket"); remove = QPushButton("Delete"); controls.addWidget(add); controls.addWidget(remove); controls.addStretch(1); root.addLayout(controls); add.clicked.connect(self._add); remove.clicked.connect(self._remove); self.table.itemChanged.connect(self._edited)
    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self.table.setRowCount(0)
        for raw in values.get("sockets") or []:
            data = dict(raw); transform = dict(data.get("transform") or {}); self._append(str(data.get("name") or "Socket"), str(data.get("bone") or data.get("parent_bone") or ""), transform.get("translation", [0, 0, 0]), transform.get("rotation", [0, 0, 0]), transform.get("scale", [1, 1, 1]))
        self._loading = False
    def settings(self) -> dict[str, Any]:
        return {"sockets": [{"name": _table_text(self.table, row, 0), "bone": _table_text(self.table, row, 1), "transform": {"translation": _parse_vector(_table_text(self.table, row, 2), (0, 0, 0)), "rotation": _parse_vector(_table_text(self.table, row, 3), (0, 0, 0)), "scale": _parse_vector(_table_text(self.table, row, 4), (1, 1, 1))}} for row in range(self.table.rowCount())]}
    def validation_issues(self) -> list[str]:
        names = [_table_text(self.table, row, 0).casefold() for row in range(self.table.rowCount())]
        return ["Skeleton socket names must be present and unique."] if any(not name for name in names) or len(names) != len(set(names)) else []
    def _append(self, name: str, bone: str, translation: Any, rotation: Any, scale: Any) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((name, bone, ",".join(map(str, translation)), ",".join(map(str, rotation)), ",".join(map(str, scale)))): self.table.setItem(row, column, QTableWidgetItem(str(value)))
    def _add(self) -> None: self._append(f"Socket{self.table.rowCount() + 1}", "", (0, 0, 0), (0, 0, 0), (1, 1, 1)); self.changed.emit()
    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self.changed.emit()
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class SkeletonRetargetPoseEditorWidget(QWidget):
    changed = Signal()
    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); self._loading = False; self.table = QTableWidget(0, 3, self); self.table.setHorizontalHeaderLabels(["Bone", "Translation Offset", "Rotation Offset"]); root.addWidget(self.table, 1); controls = QHBoxLayout(); add = QPushButton("+ Pose Offset"); remove = QPushButton("Delete"); controls.addWidget(add); controls.addWidget(remove); controls.addStretch(1); root.addLayout(controls); add.clicked.connect(self._add); remove.clicked.connect(self._remove); self.table.itemChanged.connect(self._edited)
    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self.table.setRowCount(0)
        for bone, raw in dict(values.get("retarget_pose") or {}).items():
            data = dict(raw); self._append(str(bone), data.get("translation", [0, 0, 0]), data.get("rotation", [0, 0, 0]))
        self._loading = False
    def settings(self) -> dict[str, Any]:
        return {"retarget_pose": {_table_text(self.table, row, 0): {"translation": _parse_vector(_table_text(self.table, row, 1), (0, 0, 0)), "rotation": _parse_vector(_table_text(self.table, row, 2), (0, 0, 0))} for row in range(self.table.rowCount()) if _table_text(self.table, row, 0)}}
    def _append(self, bone: str, translation: Any, rotation: Any) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((bone, ",".join(map(str, translation)), ",".join(map(str, rotation)))): self.table.setItem(row, column, QTableWidgetItem(str(value)))
    def _add(self) -> None: self._append("root", (0, 0, 0), (0, 0, 0)); self.changed.emit()
    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self.changed.emit()
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()
