"""Edit equipment, damage and hit volumes."""

from __future__ import annotations
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict
import json
from typing import Any
from tech_connector.game_engine.assets import AssetDatabase
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from tech_connector.ui.game_engine.skeleton_viewport import SkeletonViewportWidget


class InventoryLoadoutEditorWidget(QWidget):
    """A compact, non-JSON editor for held items, quick slots, and abilities."""

    changed = Signal()

    def __init__(self, database: AssetDatabase, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        self._values: dict[str, Any] = {}
        self._loading = False
        root = QVBoxLayout(self)
        hint = QLabel(
            "Build the player loadout here. Quick slots are cycled with the mouse wheel or controller D-pad; "
            "equipment and abilities can be reassigned without changing their source assets.", self,
        )
        hint.setWordWrap(True)
        root.addWidget(hint)
        self.table = QTableWidget(0, 6, self)
        self.table.setHorizontalHeaderLabels(["Group", "Slot ID", "Label", "Accepts", "Assigned Asset", "Quantity"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        root.addWidget(self.table, 1)
        actions = QHBoxLayout()
        for label, group in (("+ Equipment", "slots"), ("+ Quick Slot", "quick_slots"), ("+ Ability Slot", "ability_slots")):
            button = QPushButton(label, self)
            button.clicked.connect(lambda _checked=False, value=group: self._add_slot(value))
            actions.addWidget(button)
        swap = QPushButton("Swap Selected", self)
        swap.setToolTip("Select exactly two rows and swap their assigned item or ability")
        swap.clicked.connect(self._swap_selected)
        actions.addWidget(swap)
        remove = QPushButton("Remove Slot", self)
        remove.clicked.connect(self._remove_selected)
        actions.addWidget(remove)
        actions.addStretch(1)
        root.addLayout(actions)
        self.status = QLabel("", self)
        root.addWidget(self.status)
        self.table.itemChanged.connect(lambda *_: self._emit_changed())

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True
        self._values = deepcopy(dict(values or {}))
        assignments = {
            str(row.get("slot_id") or ""): dict(row)
            for row in self._values.get("assignments") or () if isinstance(row, Mapping)
        }
        self.table.setRowCount(0)
        for group in ("slots", "quick_slots", "ability_slots"):
            for slot in self._values.get(group) or ():
                if isinstance(slot, Mapping):
                    self._append_row(group, dict(slot), assignments.get(str(slot.get("id") or ""), {}))
        self._loading = False
        self._update_status()

    def settings(self) -> dict[str, Any]:
        values = deepcopy(self._values)
        groups: dict[str, list[dict[str, Any]]] = {"slots": [], "quick_slots": [], "ability_slots": []}
        assignments: list[dict[str, Any]] = []
        for row in range(self.table.rowCount()):
            group = self._text(row, 0)
            if group not in groups:
                continue
            slot_id = self._text(row, 1).strip()
            accepts = [part.strip() for part in self._text(row, 3).split(",") if part.strip()]
            groups[group].append({"id": slot_id, "label": self._text(row, 2).strip(), "accepts": accepts})
            picker = self.table.cellWidget(row, 4)
            quantity = self.table.cellWidget(row, 5)
            asset_id = str(picker.currentData() or "") if isinstance(picker, QComboBox) else ""
            if slot_id and asset_id:
                record = self.database.asset(asset_id)
                assignments.append({
                    "slot_id": slot_id, "asset_id": asset_id,
                    "kind": "ability" if record and record.asset_type == "tc.gameplay_ability" else "item",
                    "quantity": quantity.value() if isinstance(quantity, QSpinBox) else 1,
                })
        values.update(groups)
        values["assignments"] = assignments
        return values

    def validation_issues(self) -> list[str]:
        ids = [self._text(row, 1).strip() for row in range(self.table.rowCount())]
        issues = []
        if any(not value for value in ids):
            issues.append("Every inventory/loadout slot needs an ID.")
        if len(ids) != len(set(ids)):
            issues.append("Inventory/loadout slot IDs must be unique.")
        return issues

    def _append_row(self, group: str, slot: dict[str, Any], assignment: dict[str, Any]) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        group_item = QTableWidgetItem(group)
        group_item.setFlags(group_item.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(row, 0, group_item)
        self.table.setItem(row, 1, QTableWidgetItem(str(slot.get("id") or "")))
        self.table.setItem(row, 2, QTableWidgetItem(str(slot.get("label") or "")))
        self.table.setItem(row, 3, QTableWidgetItem(", ".join(map(str, slot.get("accepts") or ()))))
        picker = QComboBox(self.table)
        picker.addItem("— Empty —", "")
        accepted = {str(value).casefold() for value in slot.get("accepts") or ()}
        selected = str(assignment.get("asset_id") or "")
        for record in self.database.list_assets():
            kind = "ability" if record.asset_type == "tc.gameplay_ability" else "item"
            if record.asset_type not in {"tc.item_definition", "tc.gameplay_ability"}:
                continue
            if accepted and kind not in accepted and "any" not in accepted:
                if kind == "ability":
                    continue
                try:
                    payload = json.loads(record.source_path.read_text(encoding="utf-8"))
                    category = str((payload.get("properties") or {}).get("category") or "item").casefold()
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    category = "item"
                if category not in accepted:
                    continue
            picker.addItem(record.source_path.name.split(".", 1)[0], record.asset_id)
        if selected and picker.findData(selected) < 0:
            picker.addItem(f"Missing asset ({selected})", selected)
        picker.setCurrentIndex(max(0, picker.findData(selected)))
        picker.currentIndexChanged.connect(lambda *_: self._emit_changed())
        self.table.setCellWidget(row, 4, picker)
        quantity = QSpinBox(self.table)
        quantity.setRange(1, 999)
        quantity.setValue(max(1, int(assignment.get("quantity", 1) or 1)))
        quantity.valueChanged.connect(lambda *_: self._emit_changed())
        self.table.setCellWidget(row, 5, quantity)

    def _add_slot(self, group: str) -> None:
        prefix = {"slots": "equipment", "quick_slots": "quick", "ability_slots": "ability"}[group]
        existing = {self._text(row, 1) for row in range(self.table.rowCount())}
        index = 1
        while f"{prefix}_{index}" in existing:
            index += 1
        accepts = ["ability"] if group == "ability_slots" else (["item", "ability"] if group == "quick_slots" else ["item"])
        self._append_row(group, {"id": f"{prefix}_{index}", "label": f"{prefix.title()} {index}", "accepts": accepts}, {})
        self._emit_changed()

    def _remove_selected(self) -> None:
        for row in sorted({index.row() for index in self.table.selectionModel().selectedRows()}, reverse=True):
            self.table.removeRow(row)
        self._emit_changed()

    def _swap_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        if len(rows) != 2:
            self.status.setText("Select exactly two loadout rows to swap their assignments.")
            return
        first, second = rows
        first_picker, second_picker = self.table.cellWidget(first, 4), self.table.cellWidget(second, 4)
        first_quantity, second_quantity = self.table.cellWidget(first, 5), self.table.cellWidget(second, 5)
        if not isinstance(first_picker, QComboBox) or not isinstance(second_picker, QComboBox):
            return
        first_asset, second_asset = first_picker.currentData(), second_picker.currentData()
        first_value = first_quantity.value() if isinstance(first_quantity, QSpinBox) else 1
        second_value = second_quantity.value() if isinstance(second_quantity, QSpinBox) else 1
        if first_picker.findData(second_asset) < 0 or second_picker.findData(first_asset) < 0:
            self.status.setText("Those slots do not accept each other's assigned asset.")
            return
        first_picker.setCurrentIndex(first_picker.findData(second_asset))
        second_picker.setCurrentIndex(second_picker.findData(first_asset))
        if isinstance(first_quantity, QSpinBox): first_quantity.setValue(second_value)
        if isinstance(second_quantity, QSpinBox): second_quantity.setValue(first_value)
        self.status.setText("Assignments swapped. Save to keep the new loadout.")
        self._emit_changed()

    def _text(self, row: int, column: int) -> str:
        item = self.table.item(row, column)
        return item.text() if item is not None else ""

    def _emit_changed(self) -> None:
        if not self._loading:
            self._update_status()
            self.changed.emit()

    def _update_status(self) -> None:
        assigned = sum(
            1 for row in range(self.table.rowCount())
            if isinstance(self.table.cellWidget(row, 4), QComboBox) and self.table.cellWidget(row, 4).currentData()
        )
        self.status.setText(f"{self.table.rowCount()} slots • {assigned} assigned • changes are previewed until Save")


class CombatDamageProfileEditorWidget(QWidget):
    """Focused non-JSON editor for damage zones, reactions, gore, and bounded presentation."""

    changed = Signal()
    ZONE_COLUMNS = (
        "Zone ID", "Bone Patterns", "Damage ×", "Armor", "Critical",
        "Severable", "Sever At", "Detached Mesh", "Wound Cap", "Impact / Blood Decals",
    )

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._values: dict[str, Any] = {}
        self._loading = False
        root = QVBoxLayout(self)
        summary = QFormLayout()
        self.profile_id = QLineEdit(self)
        self.maximum_health = QDoubleSpinBox(self); self.maximum_health.setRange(1.0, 1_000_000.0)
        self.default_zone = QLineEdit(self)
        self.gore_mode = QComboBox(self); self.gore_mode.addItems(["none", "reduced", "full"])
        summary.addRow("Profile ID", self.profile_id)
        summary.addRow("Maximum Health", self.maximum_health)
        summary.addRow("Fallback Zone", self.default_zone)
        summary.addRow("Gore Presentation", self.gore_mode)
        root.addLayout(summary)

        self.zones = QTableWidget(0, len(self.ZONE_COLUMNS), self)
        self.zones.setHorizontalHeaderLabels(list(self.ZONE_COLUMNS))
        self.zones.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.zones.setSelectionMode(QAbstractItemView.ExtendedSelection)
        root.addWidget(self.zones, 2)
        zone_actions = QHBoxLayout()
        add_zone = QPushButton("+ Body Zone", self); add_zone.clicked.connect(self._add_zone)
        remove_zone = QPushButton("Remove Selected", self); remove_zone.clicked.connect(self._remove_zones)
        zone_actions.addWidget(add_zone); zone_actions.addWidget(remove_zone); zone_actions.addStretch(1)
        root.addLayout(zone_actions)

        reaction_label = QLabel("Directional reactions (for example: head.back.knockdown)", self)
        reaction_label.setStyleSheet("font-weight:600; color:#d7eafa;")
        root.addWidget(reaction_label)
        self.reactions = QTableWidget(0, 2, self)
        self.reactions.setHorizontalHeaderLabels(["Fallback Key", "Animation Asset ID"])
        self.reactions.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.reactions, 1)
        reaction_actions = QHBoxLayout()
        add_reaction = QPushButton("+ Reaction", self); add_reaction.clicked.connect(self._add_reaction)
        remove_reaction = QPushButton("Remove Reaction", self); remove_reaction.clicked.connect(self._remove_reactions)
        reaction_actions.addWidget(add_reaction); reaction_actions.addWidget(remove_reaction); reaction_actions.addStretch(1)
        root.addLayout(reaction_actions)

        budgets = QFormLayout()
        self.reaction_blend = QDoubleSpinBox(self); self.reaction_blend.setRange(0.0, 10.0); self.reaction_blend.setDecimals(3)
        self.reaction_cooldown = QDoubleSpinBox(self); self.reaction_cooldown.setRange(0.0, 10.0); self.reaction_cooldown.setDecimals(3)
        self.maximum_parts = QSpinBox(self); self.maximum_parts.setRange(1, 512)
        self.maximum_marks = QSpinBox(self); self.maximum_marks.setRange(1, 8192)
        self.part_lifetime = QDoubleSpinBox(self); self.part_lifetime.setRange(0.05, 300.0)
        self.mark_lifetime = QDoubleSpinBox(self); self.mark_lifetime.setRange(0.05, 300.0)
        budgets.addRow("Reaction Blend (seconds)", self.reaction_blend)
        budgets.addRow("Reaction Cooldown (seconds)", self.reaction_cooldown)
        budgets.addRow("Maximum Detached Parts", self.maximum_parts)
        budgets.addRow("Detached Part Lifetime", self.part_lifetime)
        budgets.addRow("Maximum Surface Marks", self.maximum_marks)
        budgets.addRow("Surface Mark Lifetime", self.mark_lifetime)
        root.addLayout(budgets)
        self.status = QLabel("", self); self.status.setWordWrap(True); root.addWidget(self.status)

        for control in (
            self.profile_id, self.default_zone,
        ):
            control.textChanged.connect(self._emit_changed)
        for control in (
            self.maximum_health, self.gore_mode, self.reaction_blend, self.reaction_cooldown,
            self.maximum_parts, self.maximum_marks, self.part_lifetime, self.mark_lifetime,
        ):
            signal = control.currentIndexChanged if isinstance(control, QComboBox) else control.valueChanged
            signal.connect(self._emit_changed)
        self.zones.itemChanged.connect(self._emit_changed)
        self.reactions.itemChanged.connect(self._emit_changed)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True
        self._values = deepcopy(dict(values or {}))
        self.profile_id.setText(str(self._values.get("profile_id") or "combatant"))
        self.maximum_health.setValue(float(self._values.get("maximum_health", 100.0)))
        self.default_zone.setText(str(self._values.get("default_zone") or "torso"))
        self.gore_mode.setCurrentText(str(self._values.get("gore_mode") or "none"))
        self.reaction_blend.setValue(float(self._values.get("reaction_blend_seconds", 0.08)))
        self.reaction_cooldown.setValue(float(self._values.get("reaction_cooldown_seconds", 0.12)))
        self.maximum_parts.setValue(int(self._values.get("maximum_detached_parts", 12)))
        self.maximum_marks.setValue(int(self._values.get("maximum_surface_marks", 128)))
        self.part_lifetime.setValue(float(self._values.get("detached_part_lifetime", 20.0)))
        self.mark_lifetime.setValue(float(self._values.get("surface_mark_lifetime", 45.0)))
        self.zones.setRowCount(0)
        for zone in self._values.get("body_zones") or ():
            if isinstance(zone, Mapping): self._append_zone(dict(zone))
        self.reactions.setRowCount(0)
        for key, clip in sorted(dict(self._values.get("reaction_clips") or {}).items()):
            self._append_reaction(str(key), str(clip))
        self._loading = False
        self._update_status()

    def settings(self) -> dict[str, Any]:
        values = deepcopy(self._values)
        zones = []
        existing_by_id = {
            str(zone.get("zone_id") or ""): dict(zone)
            for zone in self._values.get("body_zones") or () if isinstance(zone, Mapping)
        }
        for row in range(self.zones.rowCount()):
            existing = existing_by_id.get(self._text(self.zones, row, 0).strip(), {})
            existing.update({
                "zone_id": self._text(self.zones, row, 0).strip(),
                "bone_patterns": [part.strip() for part in self._text(self.zones, row, 1).split(",") if part.strip()],
                "damage_multiplier": self._spin_value(row, 2), "armor": self._spin_value(row, 3),
                "critical": self._check_value(row, 4), "severable": self._check_value(row, 5),
                "sever_threshold": self._spin_value(row, 6),
                "detached_mesh_asset_id": self._text(self.zones, row, 7).strip(),
                "wound_cap_asset_id": self._text(self.zones, row, 8).strip(),
            })
            decals = [part.strip() for part in self._text(self.zones, row, 9).split(",")]
            existing["impact_decal_asset_id"] = decals[0] if decals else ""
            existing["blood_decal_asset_id"] = decals[1] if len(decals) > 1 else ""
            zones.append(existing)
        values.update({
            "profile_id": self.profile_id.text().strip(), "maximum_health": self.maximum_health.value(),
            "default_zone": self.default_zone.text().strip(), "gore_mode": self.gore_mode.currentText(),
            "body_zones": zones,
            "reaction_clips": {
                self._text(self.reactions, row, 0).strip(): self._text(self.reactions, row, 1).strip()
                for row in range(self.reactions.rowCount()) if self._text(self.reactions, row, 0).strip()
            },
            "reaction_blend_seconds": self.reaction_blend.value(),
            "reaction_cooldown_seconds": self.reaction_cooldown.value(),
            "maximum_detached_parts": self.maximum_parts.value(),
            "maximum_surface_marks": self.maximum_marks.value(),
            "detached_part_lifetime": self.part_lifetime.value(),
            "surface_mark_lifetime": self.mark_lifetime.value(),
        })
        return values

    def validation_issues(self) -> list[str]:
        values = self.settings(); zones = values["body_zones"]
        issues = []
        zone_ids = [str(zone.get("zone_id") or "") for zone in zones]
        if any(not zone_id for zone_id in zone_ids): issues.append("Every body zone needs an ID.")
        if len(zone_ids) != len(set(zone_ids)): issues.append("Body-zone IDs must be unique.")
        if values["default_zone"] not in zone_ids: issues.append("Fallback Zone must name an existing body zone.")
        for zone in zones:
            if zone.get("severable") and not (zone.get("detached_mesh_asset_id") and zone.get("wound_cap_asset_id")):
                issues.append(f"{zone.get('zone_id') or 'A severable zone'} needs both a detached mesh and wound cap.")
        return issues

    def _append_zone(self, zone: dict[str, Any]) -> None:
        row = self.zones.rowCount(); self.zones.insertRow(row)
        values = [
            str(zone.get("zone_id") or "zone"), ", ".join(map(str, zone.get("bone_patterns") or ())),
            None, None, None, None, None, str(zone.get("detached_mesh_asset_id") or ""),
            str(zone.get("wound_cap_asset_id") or ""),
            ", ".join(filter(None, (str(zone.get("impact_decal_asset_id") or ""), str(zone.get("blood_decal_asset_id") or "")))),
        ]
        for column, value in enumerate(values):
            if value is not None: self.zones.setItem(row, column, QTableWidgetItem(value))
        for column, value, maximum in ((2, zone.get("damage_multiplier", 1.0), 100.0), (3, zone.get("armor", 0.0), 1_000_000.0), (6, zone.get("sever_threshold", 100.0), 1_000_000.0)):
            spin = QDoubleSpinBox(self.zones); spin.setRange(0.0, maximum); spin.setValue(float(value)); spin.valueChanged.connect(self._emit_changed); self.zones.setCellWidget(row, column, spin)
        for column, value in ((4, zone.get("critical", False)), (5, zone.get("severable", False))):
            check = QCheckBox(self.zones); check.setChecked(bool(value)); check.toggled.connect(self._emit_changed); self.zones.setCellWidget(row, column, check)

    def _append_reaction(self, key: str, clip: str) -> None:
        row = self.reactions.rowCount(); self.reactions.insertRow(row)
        self.reactions.setItem(row, 0, QTableWidgetItem(key)); self.reactions.setItem(row, 1, QTableWidgetItem(clip))

    def _add_zone(self) -> None:
        self._append_zone({"zone_id": f"zone_{self.zones.rowCount() + 1}", "bone_patterns": [], "damage_multiplier": 1.0})
        self._emit_changed()

    def _remove_zones(self) -> None:
        for row in sorted({index.row() for index in self.zones.selectionModel().selectedRows()}, reverse=True): self.zones.removeRow(row)
        self._emit_changed()

    def _add_reaction(self) -> None:
        self._append_reaction("default.front.light", ""); self._emit_changed()

    def _remove_reactions(self) -> None:
        for row in sorted({index.row() for index in self.reactions.selectionModel().selectedRows()}, reverse=True): self.reactions.removeRow(row)
        self._emit_changed()

    @staticmethod
    def _text(table: QTableWidget, row: int, column: int) -> str:
        item = table.item(row, column); return item.text() if item is not None else ""

    def _spin_value(self, row: int, column: int) -> float:
        widget = self.zones.cellWidget(row, column); return widget.value() if isinstance(widget, QDoubleSpinBox) else 0.0

    def _check_value(self, row: int, column: int) -> bool:
        widget = self.zones.cellWidget(row, column); return widget.isChecked() if isinstance(widget, QCheckBox) else False

    def _emit_changed(self, *_args) -> None:
        if not self._loading: self._update_status(); self.changed.emit()

    def _update_status(self) -> None:
        issues = self.validation_issues()
        self.status.setText(("Ready to preview and validate." if not issues else " • ".join(issues)) +
                            f"  {self.zones.rowCount()} zones • {self.reactions.rowCount()} reaction bindings")


class CombatHitVolumeEditorWidget(QWidget):
    """Editable skeletal hit primitives with an actual reference-pose overlay."""

    changed = Signal()

    def __init__(self, database: AssetDatabase, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        self._values: dict[str, Any] = {}
        self._bones: list[dict[str, Any]] = []
        self._loading = False
        root = QVBoxLayout(self)
        split = QSplitter(Qt.Horizontal, self)
        self.viewport = SkeletonViewportWidget(split)
        self.table = QTableWidget(0, 7, split)
        self.table.setHorizontalHeaderLabels([
            "Volume ID", "Bone", "Zone", "Shape", "Radius", "Half Height", "Enabled",
        ])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        split.addWidget(self.viewport); split.addWidget(self.table); split.setSizes([520, 680])
        root.addWidget(split, 1)
        actions = QHBoxLayout()
        generate = QPushButton("Auto Generate From Linked Skeleton", self); generate.clicked.connect(self._generate)
        add = QPushButton("+ Hit Volume", self); add.clicked.connect(self._add)
        remove = QPushButton("Remove Selected", self); remove.clicked.connect(self._remove)
        actions.addWidget(generate); actions.addWidget(add); actions.addWidget(remove); actions.addStretch(1)
        root.addLayout(actions)
        self.status = QLabel("", self); self.status.setWordWrap(True); root.addWidget(self.status)
        self.table.itemChanged.connect(self._emit_changed)
        self.table.itemSelectionChanged.connect(self._select_current_bone)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True
        self._values = deepcopy(dict(values or {}))
        self._bones = self._load_linked_bones(str(self._values.get("skeleton_asset_id") or ""))
        self.viewport.set_bones(self._bones)
        self.table.setRowCount(0)
        for volume in self._values.get("hit_volumes") or ():
            if isinstance(volume, Mapping): self._append(dict(volume))
        self._loading = False
        self._refresh_preview()

    def settings(self) -> dict[str, Any]:
        values = deepcopy(self._values)
        volumes = []
        for row in range(self.table.rowCount()):
            shape = self._combo(row, 3)
            radius = self._spin(row, 4)
            half_height = self._spin(row, 5)
            enabled = self._check(row, 6)
            volumes.append({
                "volume_id": self._text(row, 0).strip(), "bone_id": self._text(row, 1).strip(),
                "zone_id": self._text(row, 2).strip(), "shape": shape,
                "center_offset": [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0],
                "half_extents": [radius, half_height, radius], "radius": radius,
                "half_height": half_height, "enabled": enabled, "collision_layer": 1,
            })
        values["hit_volumes"] = volumes
        return values

    def validation_issues(self) -> list[str]:
        volumes = self.settings()["hit_volumes"]
        issues = []
        ids = [row["volume_id"] for row in volumes]
        if any(not value for value in ids): issues.append("Every hit volume needs an ID.")
        if len(ids) != len(set(ids)): issues.append("Hit-volume IDs must be unique.")
        known = {str(bone.get("name") or bone.get("id") or "") for bone in self._bones}
        missing = sorted({row["bone_id"] for row in volumes if known and row["bone_id"] not in known})
        if missing: issues.append("Unknown skeleton bones: " + ", ".join(missing[:6]))
        return issues

    def _load_linked_bones(self, asset_id: str) -> list[dict[str, Any]]:
        record = self.database.asset(asset_id) if asset_id else None
        if record is None: return []
        try:
            payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return []
        properties = dict(payload.get("properties") or {})
        return [dict(row) for row in properties.get("bones") or properties.get("hierarchy") or () if isinstance(row, Mapping)]

    def _append(self, volume: dict[str, Any]) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, key in enumerate(("volume_id", "bone_id", "zone_id")):
            self.table.setItem(row, column, QTableWidgetItem(str(volume.get(key) or "")))
        shape = QComboBox(self.table); shape.addItems(["capsule", "sphere", "box"]); shape.setCurrentText(str(volume.get("shape") or "capsule")); shape.currentIndexChanged.connect(self._emit_changed); self.table.setCellWidget(row, 3, shape)
        for column, key, fallback in ((4, "radius", 0.15), (5, "half_height", 0.25)):
            spin = QDoubleSpinBox(self.table); spin.setRange(0.001, 100.0); spin.setDecimals(3); spin.setValue(float(volume.get(key, fallback))); spin.valueChanged.connect(self._emit_changed); self.table.setCellWidget(row, column, spin)
        enabled = QCheckBox(self.table); enabled.setChecked(bool(volume.get("enabled", True))); enabled.toggled.connect(self._emit_changed); self.table.setCellWidget(row, 6, enabled)

    def _generate(self) -> None:
        if not self._bones:
            self.status.setText("Link a skeleton asset before generating hit volumes.")
            return
        from tech_connector.game_engine.runtime.tc_combat_damage_service import damage_profile_from_mapping
        from tech_connector.game_engine.runtime.tc_combat_hit_volume_service import automatic_combat_hit_volumes
        generated = [asdict(row) for row in automatic_combat_hit_volumes(
            damage_profile_from_mapping(self._values), self._bones,
        )]
        self.table.setRowCount(0)
        for volume in generated: self._append(volume)
        self._emit_changed()

    def _add(self) -> None:
        bone = str((self._bones[0] if self._bones else {}).get("name") or "")
        self._append({"volume_id": f"hit_{self.table.rowCount() + 1}", "bone_id": bone,
                      "zone_id": str(self._values.get("default_zone") or "torso")})
        self._emit_changed()

    def _remove(self) -> None:
        for row in sorted({index.row() for index in self.table.selectionModel().selectedRows()}, reverse=True): self.table.removeRow(row)
        self._emit_changed()

    def _refresh_preview(self) -> None:
        from tech_connector.game_engine.runtime.tc_combat_damage_service import damage_profile_from_mapping
        from tech_connector.game_engine.runtime.tc_combat_hit_volume_service import combat_hit_volume_preview
        try:
            preview = combat_hit_volume_preview(damage_profile_from_mapping(self.settings()))
            self.viewport.set_hit_volumes(list(preview["primitives"]))
            issues = [*preview.get("issues", ()), *self.validation_issues()]
        except (TypeError, ValueError) as exc:
            self.viewport.set_hit_volumes([]); issues = [str(exc)]
        self.status.setText(("Preview ready." if not issues else " • ".join(dict.fromkeys(issues))) +
                            f"  {self.table.rowCount()} volumes")

    def _select_current_bone(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        self.viewport.set_selected_bone(self._text(rows[0].row(), 1) if rows else "")

    def _emit_changed(self, *_args) -> None:
        if not self._loading: self._refresh_preview(); self.changed.emit()

    def _text(self, row: int, column: int) -> str:
        item = self.table.item(row, column); return item.text() if item is not None else ""
    def _combo(self, row: int, column: int) -> str:
        widget = self.table.cellWidget(row, column); return widget.currentText() if isinstance(widget, QComboBox) else "capsule"
    def _spin(self, row: int, column: int) -> float:
        widget = self.table.cellWidget(row, column); return widget.value() if isinstance(widget, QDoubleSpinBox) else 0.1
    def _check(self, row: int, column: int) -> bool:
        widget = self.table.cellWidget(row, column); return widget.isChecked() if isinstance(widget, QCheckBox) else False
