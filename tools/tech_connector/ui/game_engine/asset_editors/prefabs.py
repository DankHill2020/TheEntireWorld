"""Edit the prefab hierarchy and component overrides."""

from __future__ import annotations
import json
from pathlib import Path
from typing import Any
from tech_connector.game_engine.assets import AssetDatabase, PrefabService
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)


class PrefabHierarchyEditorWidget(QWidget):
    """Prefab Mode hierarchy with visible inheritance and override state."""

    changed = Signal()

    def __init__(self, project_root: str | Path, database: AssetDatabase, asset_id: str, parent=None) -> None:
        super().__init__(parent)
        self.prefabs = PrefabService(project_root, database)
        self.asset_id = str(asset_id)
        self._settings: dict[str, Any] = {}
        self._loading = False
        root = QVBoxLayout(self)

        summary = QHBoxLayout()
        self.mode = QLabel("PREFAB", self)
        self.mode.setStyleSheet("font-weight:700; color:#72d9ca;")
        self.parent_link = QLabel("No parent Prefab", self)
        self.parent_link.setStyleSheet("color:#91aaba;")
        summary.addWidget(self.mode)
        summary.addWidget(self.parent_link)
        summary.addStretch(1)
        root.addLayout(summary)

        self.hierarchy = QTreeWidget(self)
        self.hierarchy.setHeaderLabels(["Entity / Component", "Stable ID", "State", "Source"])
        self.hierarchy.setSelectionMode(QAbstractItemView.SingleSelection)
        root.addWidget(self.hierarchy, 2)

        actions = QHBoxLayout()
        add_entity = QPushButton("Add Entity", self)
        remove_entity = QPushButton("Remove", self)
        restore_entity = QPushButton("Restore Inherited", self)
        add_entity.clicked.connect(self._add_entity)
        remove_entity.clicked.connect(self._remove_selected)
        restore_entity.clicked.connect(self._restore_selected)
        actions.addWidget(add_entity)
        actions.addWidget(remove_entity)
        actions.addWidget(restore_entity)
        actions.addStretch(1)
        root.addLayout(actions)

        override_title = QLabel("Variant / Instance Override Layer", self)
        override_title.setStyleSheet("font-weight:700; color:#d7e8f2;")
        root.addWidget(override_title)
        self.overrides = QTableWidget(0, 3, self)
        self.overrides.setHorizontalHeaderLabels(["Property Path", "Value", "State"])
        root.addWidget(self.overrides, 1)
        override_actions = QHBoxLayout()
        add_override = QPushButton("Add Override", self)
        remove_override = QPushButton("Revert Selected", self)
        add_override.clicked.connect(self._add_override)
        remove_override.clicked.connect(self._remove_override)
        override_actions.addWidget(add_override)
        override_actions.addWidget(remove_override)
        override_actions.addStretch(1)
        root.addLayout(override_actions)
        self.status = QLabel(
            "Inherited values remain linked to the parent. Overrides are explicit and can be reverted independently.", self
        )
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.overrides.itemChanged.connect(self._table_changed)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True
        self._settings = dict(values or {})
        base_id = str(self._settings.get("base_prefab_id") or "")
        self.mode.setText("PREFAB VARIANT" if base_id else "PREFAB")
        self.parent_link.setText(f"Parent: {base_id}" if base_id else "No parent Prefab")
        self._refresh_hierarchy()
        self.overrides.setRowCount(0)
        for path, value in sorted(dict(self._settings.get("variant_overrides") or {}).items()):
            row = self.overrides.rowCount()
            self.overrides.insertRow(row)
            self.overrides.setItem(row, 0, QTableWidgetItem(str(path)))
            self.overrides.setItem(row, 1, QTableWidgetItem(self._render(value)))
            state = QTableWidgetItem("Overridden")
            state.setFlags(state.flags() & ~Qt.ItemIsEditable)
            self.overrides.setItem(row, 2, state)
        self._loading = False

    def settings(self) -> dict[str, Any]:
        result = dict(self._settings)
        layer: dict[str, Any] = {}
        for row in range(self.overrides.rowCount()):
            path_item = self.overrides.item(row, 0)
            value_item = self.overrides.item(row, 1)
            path = str(path_item.text() if path_item else "").strip()
            if path:
                layer[path] = self._parse(value_item.text() if value_item else "")
        result["variant_overrides"] = layer
        return result

    def validation_issues(self) -> list[str]:
        return [item.message for item in self.prefabs.validate(self.asset_id) if item.severity == "error"]

    def _refresh_hierarchy(self) -> None:
        self.hierarchy.clear()
        base_id = str(self._settings.get("base_prefab_id") or "")
        removed = {str(value) for value in self._settings.get("removed_entity_ids") or ()}
        added_ids = {str(item.get("entity_id") or "") for item in self._settings.get("added_entities") or ()}
        try:
            entities = list(self.prefabs.resolve(self.asset_id).entities) if base_id else list(self._settings.get("entities") or ())
            if base_id:
                base_entities = list(self.prefabs.resolve(base_id).entities)
                existing = {str(item.get("entity_id") or "") for item in entities}
                entities.extend(item for item in base_entities if str(item.get("entity_id") or "") in removed and str(item.get("entity_id") or "") not in existing)
        except (KeyError, ValueError):
            entities = [*(self._settings.get("entities") or ()), *(self._settings.get("added_entities") or ())]
        for entity in entities:
            entity_id = str(entity.get("entity_id") or "")
            state = "Removed" if entity_id in removed else ("Added" if entity_id in added_ids else ("Inherited" if base_id else "Local"))
            source = str(entity.get("prefab_asset_id") or entity.get("source_asset_id") or (base_id if state == "Inherited" else self.asset_id))
            item = QTreeWidgetItem([str(entity.get("name") or "Entity"), entity_id, state, source])
            item.setData(0, Qt.UserRole, entity_id)
            if state == "Removed":
                item.setForeground(2, QColor("#ef8793"))
            elif state == "Inherited":
                item.setForeground(2, QColor("#91aaba"))
            else:
                item.setForeground(2, QColor("#72d9ca"))
            self.hierarchy.addTopLevelItem(item)
            components = entity.get("components")
            if isinstance(components, dict):
                for component_name in sorted(components):
                    child = QTreeWidgetItem([str(component_name), "", state, "Component"])
                    child.setFlags(child.flags() & ~Qt.ItemIsSelectable)
                    item.addChild(child)
            nested_id = str(entity.get("prefab_asset_id") or entity.get("source_asset_id") or "")
            if nested_id:
                self._append_nested_prefab(item, nested_id, entity, ancestors=(self.asset_id,))
        self.hierarchy.expandAll()
        for column in range(4):
            self.hierarchy.resizeColumnToContents(column)

    def _append_nested_prefab(
        self,
        parent: QTreeWidgetItem,
        asset_id: str,
        reference: dict[str, Any],
        *,
        ancestors: tuple[str, ...],
    ) -> None:
        """Expose linked Prefab contents without making them editable in this stage."""
        link = QTreeWidgetItem(["Nested Prefab", "", "Linked", asset_id])
        link.setFlags(link.flags() & ~Qt.ItemIsSelectable)
        link.setForeground(2, QColor("#7dc4ff"))
        parent.addChild(link)
        if asset_id in ancestors:
            error = QTreeWidgetItem(["Cycle detected", "", "Error", asset_id])
            error.setFlags(error.flags() & ~Qt.ItemIsSelectable)
            error.setForeground(2, QColor("#ef8793"))
            link.addChild(error)
            return
        try:
            resolved = self.prefabs.resolve(asset_id, expand_nested=True)
            nested_entities = list(resolved.entities)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            error = QTreeWidgetItem([str(exc), "", "Unavailable", asset_id])
            error.setFlags(error.flags() & ~Qt.ItemIsSelectable)
            error.setForeground(2, QColor("#ef8793"))
            link.addChild(error)
            return
        overrides = dict(reference.get("prefab_overrides") or {})
        for nested in nested_entities:
            entity_id = str(nested.get("entity_id") or "")
            overridden = any(path == entity_id or path.startswith(entity_id + ".") for path in overrides)
            state = "Overridden" if overridden else "Inherited"
            child = QTreeWidgetItem([str(nested.get("name") or "Entity"), entity_id, state, asset_id])
            child.setFlags(child.flags() & ~Qt.ItemIsSelectable)
            child.setForeground(2, QColor("#72d9ca" if overridden else "#91aaba"))
            link.addChild(child)
            components = nested.get("components")
            names = sorted(components) if isinstance(components, dict) else [str(value.get("type") or "Component") for value in components or () if isinstance(value, dict)]
            for component_name in names:
                component = QTreeWidgetItem([str(component_name), "", state, "Component"])
                component.setFlags(component.flags() & ~Qt.ItemIsSelectable)
                child.addChild(component)
            child_nested_id = str(nested.get("prefab_asset_id") or nested.get("source_asset_id") or "")
            if child_nested_id:
                self._append_nested_prefab(child, child_nested_id, nested, ancestors=(*ancestors, asset_id))

    def _add_entity(self) -> None:
        key = "added_entities" if self._settings.get("base_prefab_id") else "entities"
        entities = list(self._settings.get(key) or ())
        suffix = len(entities) + 1
        existing = {str(item.get("entity_id") or "") for item in entities}
        entity_id = f"Entity_{suffix}"
        while entity_id in existing:
            suffix += 1
            entity_id = f"Entity_{suffix}"
        entities.append({"entity_id": entity_id, "name": f"Entity {suffix}", "transform": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]}, "components": {}})
        self._settings[key] = entities
        self._refresh_hierarchy()
        self.changed.emit()

    def _remove_selected(self) -> None:
        item = self.hierarchy.currentItem()
        entity_id = str(item.data(0, Qt.UserRole) or "") if item else ""
        if not entity_id:
            return
        if self._settings.get("base_prefab_id"):
            added = list(self._settings.get("added_entities") or ())
            if any(str(entity.get("entity_id") or "") == entity_id for entity in added):
                self._settings["added_entities"] = [entity for entity in added if str(entity.get("entity_id") or "") != entity_id]
            else:
                removed = set(str(value) for value in self._settings.get("removed_entity_ids") or ())
                removed.add(entity_id)
                self._settings["removed_entity_ids"] = sorted(removed)
        else:
            self._settings["entities"] = [entity for entity in self._settings.get("entities") or () if str(entity.get("entity_id") or "") != entity_id]
        self._refresh_hierarchy()
        self.changed.emit()

    def _restore_selected(self) -> None:
        item = self.hierarchy.currentItem()
        entity_id = str(item.data(0, Qt.UserRole) or "") if item else ""
        removed = set(str(value) for value in self._settings.get("removed_entity_ids") or ())
        if entity_id in removed:
            removed.remove(entity_id)
            self._settings["removed_entity_ids"] = sorted(removed)
            self._refresh_hierarchy()
            self.changed.emit()

    def _add_override(self) -> None:
        row = self.overrides.rowCount()
        self.overrides.insertRow(row)
        selected = self.hierarchy.currentItem()
        entity_id = str(selected.data(0, Qt.UserRole) or "Entity_0") if selected else "Entity_0"
        self.overrides.setItem(row, 0, QTableWidgetItem(f"{entity_id}.transform.scale"))
        self.overrides.setItem(row, 1, QTableWidgetItem("[1,1,1]"))
        state = QTableWidgetItem("Overridden")
        state.setFlags(state.flags() & ~Qt.ItemIsEditable)
        self.overrides.setItem(row, 2, state)
        self.changed.emit()

    def _remove_override(self) -> None:
        row = self.overrides.currentRow()
        if row >= 0:
            self.overrides.removeRow(row)
            self.changed.emit()

    def _table_changed(self, _item: QTableWidgetItem) -> None:
        if not self._loading:
            self.changed.emit()

    @staticmethod
    def _render(value: Any) -> str:
        if isinstance(value, (dict, list, bool)) or value is None:
            import json
            return json.dumps(value, separators=(",", ":"))
        return str(value)

    @staticmethod
    def _parse(value: str) -> Any:
        import json
        try:
            return json.loads(str(value))
        except json.JSONDecodeError:
            return str(value)
