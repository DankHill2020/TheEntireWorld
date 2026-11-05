"""Read-only hierarchy and transform inspection for structured engine assets."""

from __future__ import annotations

import json
from typing import Any, Mapping

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QSplitter, QTextEdit, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from tech_connector.ui.game_engine.skeleton_viewport import SkeletonViewportWidget


COLLECTIONS = ("bones", "controls", "entities", "components", "sockets", "goals", "chains", "joints")
KINDS = {"bones": "bone", "controls": "control", "entities": "entity",
         "components": "component", "sockets": "socket", "goals": "goal",
         "chains": "chain", "joints": "joint"}


def has_structure(values: Mapping[str, Any]) -> bool:
    """Only add the viewer when the asset has authored structure or transforms."""
    if any(values.get(key) for key in COLLECTIONS):
        return True
    if isinstance(values.get("transform"), Mapping):
        return True
    return False


def _members(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [dict(item) for item in value if isinstance(item, Mapping)]
    if isinstance(value, Mapping):
        return [{"name": str(name), **dict(item)} for name, item in value.items()
                if isinstance(item, Mapping)]
    return []


def _transform(value: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(value.get("transform") or {}) if isinstance(value.get("transform"), Mapping) else {}
    pose = value.get("reference_pose")
    if not result and isinstance(pose, Mapping):
        result.update(pose)
    for name in ("position", "location", "translation", "rotation", "scale", "reference_translation"):
        if name in value and name not in result:
            result[name] = value[name]
    return result


def structure_rows(values: Mapping[str, Any], skeleton_bones: list[dict[str, Any]] | None = None,
                   limit: int = 500) -> tuple[list[dict[str, Any]], bool]:
    """Project authored rows without inventing transforms or expanding mesh data."""
    rows: list[dict[str, Any]] = []
    truncated = False

    def append(kind: str, raw: Mapping[str, Any], index: int, *, parent: str = "", group: str = "") -> None:
        nonlocal truncated
        if len(rows) >= limit:
            truncated = True
            return
        data = dict(raw)
        name = str(data.get("name") or data.get("id") or data.get("entity_id") or f"{kind}_{index}")
        identity = str(data.get("id") or data.get("entity_id") or name)
        key = f"{kind}:{identity}"
        if any(row["key"] == key for row in rows):
            key = f"{key}@{parent or group}:{index}"
        rows.append({"key": key, "name": name, "kind": kind,
                     "parent": parent or str(data.get("parent_id") or data.get("parent") or ""),
                     "group": group or kind.title() + "s", "transform": _transform(data), "raw": data})

    bones = _members(skeleton_bones) if skeleton_bones is not None else _members(values.get("bones"))
    for index, raw in enumerate(bones):
        append("bone", raw, index)
    for collection in COLLECTIONS:
        if collection == "bones":
            continue
        kind = KINDS[collection]
        for index, raw in enumerate(_members(values.get(collection))):
            parent = str(raw.get("parent_id") or raw.get("parent") or "")
            # A control's bound bone is a reference, not its hierarchy parent.
            append(kind, raw, index, parent=parent)
            if kind == "entity":
                entity_key = str(raw.get("id") or raw.get("entity_id") or raw.get("name") or f"entity_{index}")
                for child_index, child in enumerate(_members(raw.get("components"))):
                    append("component", child, child_index, parent=entity_key, group="Components")

    if isinstance(values.get("transform"), Mapping):
        append("transform", {"name": "Asset transform", "transform": dict(values["transform"])}, 0,
               group="Transforms")
    return rows, truncated


def _transform_text(value: Mapping[str, Any]) -> str:
    if not value:
        return "—"
    return ", ".join(f"{key}: {json.dumps(item, separators=(',', ':'))}" for key, item in value.items())[:180]


class ControlRigReferenceViewport(SkeletonViewportWidget):
    """Show authored control bindings at their reference joint positions."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(220, 200)
        self._controls: list[dict[str, Any]] = []
        self._selected_control = ""

    def set_controls(self, controls: list[dict[str, Any]]) -> None:
        self._controls = controls[:80]
        self.update()

    def set_selected_control(self, name: str) -> None:
        self._selected_control = name
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self._controls or not self._screen_positions:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        for control in self._controls:
            name = str(control.get("name") or "")
            point = self._screen_positions.get(str(control.get("bone") or ""))
            if point is None:
                continue
            selected = name == self._selected_control
            painter.setPen(QPen(QColor("#ffe29b" if selected else "#67e8bd"), 2 if selected else 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(point, 10 if selected else 7, 10 if selected else 7)
            if selected:
                painter.drawText(int(point.x() + 13), int(point.y() + 14), name)
        painter.end()


class AssetStructureViewerWidget(QWidget):
    """Inspect authored hierarchy, components, and transforms; never synthesizes a rig."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        self.summary = QLabel("", self)
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        splitter = QSplitter(Qt.Horizontal, self)
        self.tree = QTreeWidget(splitter)
        self.tree.setHeaderLabels(("Element", "Kind", "Parent", "Authored transform"))
        self.tree.setAlternatingRowColors(True)
        self.tree.setMinimumWidth(180)
        splitter.addWidget(self.tree)
        right = QWidget(splitter)
        right_layout = QVBoxLayout(right)
        self.viewport = ControlRigReferenceViewport(right)
        right_layout.addWidget(self.viewport, 2)
        self.no_viewport = QLabel("No reference skeleton is linked. Select an item to inspect its authored fields.", right)
        self.no_viewport.setWordWrap(True)
        right_layout.addWidget(self.no_viewport)
        self.details = QTextEdit(right)
        self.details.setReadOnly(True)
        self.details.setPlaceholderText("Select an element to view its source properties.")
        right_layout.addWidget(self.details, 1)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter, 1)
        self.tree.currentItemChanged.connect(self._selected)
        self.viewport.boneSelected.connect(self._select_bone)
        self._items: dict[str, QTreeWidgetItem] = {}

    def load_structure(self, values: Mapping[str, Any], skeleton_bones: list[dict[str, Any]] | None = None) -> None:
        rows, truncated = structure_rows(values, skeleton_bones)
        self.tree.clear()
        self._items = {}
        groups: dict[str, QTreeWidgetItem] = {}
        for row in rows:
            group = row["group"]
            if group not in groups:
                groups[group] = QTreeWidgetItem(self.tree, [group, "", "", ""])
                groups[group].setFlags(groups[group].flags() & ~Qt.ItemIsSelectable)
            item = QTreeWidgetItem([row["name"], row["kind"], row["parent"], _transform_text(row["transform"])])
            item.setData(0, Qt.UserRole, row)
            groups[group].addChild(item)
            self._items[row["key"]] = item
        for row in rows:
            if not row["parent"]:
                continue
            parent = self._items.get(f"{row['kind']}:{row['parent']}")
            if row["kind"] == "component":
                parent = self._items.get(f"entity:{row['parent']}") or parent
            item = self._items.get(row["key"])
            if parent is not None and item is not None and parent is not item:
                # Refuse cycles in malformed imported hierarchies.
                ancestor = parent
                while ancestor is not None and ancestor is not item:
                    ancestor = ancestor.parent()
                if ancestor is None:
                    old_parent = item.parent()
                    if old_parent is not None:
                        old_parent.removeChild(item)
                    parent.addChild(item)
        for group in groups.values():
            if group.childCount() == 0:
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(group))
        self.tree.expandToDepth(1)
        self.tree.resizeColumnToContents(0)
        self.summary.setText(f"{len(rows)} authored elements" + (" (first 500 shown)" if truncated else "") +
                             ". Select a row for its exact properties. Viewport uses the linked skeleton's reference pose.")
        bones = _members(skeleton_bones) if skeleton_bones is not None else _members(values.get("bones"))
        self.viewport.set_bones(bones)
        self.viewport.set_controls(_members(values.get("controls")))
        self.viewport.setVisible(bool(bones))
        self.no_viewport.setVisible(not bones)
        self.details.clear()

    def _selected(self, item: QTreeWidgetItem | None, _previous: QTreeWidgetItem | None) -> None:
        row = item.data(0, Qt.UserRole) if item is not None else None
        if not isinstance(row, dict):
            self.details.clear()
            return
        self.details.setPlainText(json.dumps(row["raw"], indent=2, default=str)[:12000])
        bone = row["name"] if row["kind"] == "bone" else str(row["raw"].get("bone") or "")
        self.viewport.set_selected_bone(bone)
        self.viewport.set_selected_control(row["name"] if row["kind"] == "control" else "")

    def _select_bone(self, name: str) -> None:
        item = self._items.get(f"bone:{name}")
        if item is not None:
            self.tree.setCurrentItem(item)
