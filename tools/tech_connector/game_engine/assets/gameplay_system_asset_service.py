"""First-class gameplay, AI, inventory, dialogue, and persistence assets."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import random
from typing import Any, Mapping

from .asset_family_types import GAMEPLAY_SYSTEM_TYPES
from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties
from tech_connector.game_engine.runtime.gameplay_system_runtime_service import (
    execute_gameplay_system, validate_gameplay_system_document,
)


GAMEPLAY_SYSTEM_SCHEMA = "tech_connector.gameplay_system.v1"
GAMEPLAY_SYSTEM_RUNTIME_SCHEMA = "tech_connector.gameplay_system.runtime.v1"


@dataclass(frozen=True)
class GameplaySystemIssue:
    severity: str
    code: str
    message: str
    subject: str = ""
    fix: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class GameplaySystemAssetService:
    """Keeps hot authoring edits local and resolves dependency closure only at cook."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.operations = AssetOperationsService(self.project_root, database)
        self._property_cache: dict[str, tuple[int, dict[str, Any]]] = {}
        self._record_cache: dict[str, Any] = {}

    def create(self, type_id: str, name: str, *, folder: str | Path = "Assets/Gameplay",
               properties: Mapping[str, Any] | None = None):
        resolved = str(type_id).casefold()
        if resolved not in GAMEPLAY_SYSTEM_TYPES:
            raise ValueError(f"{type_id} is not a gameplay system asset type.")
        values = default_asset_properties(resolved)
        values.update(deepcopy(dict(properties or {})))
        if resolved in {'tc.inventory_definition','tc.item_definition'}:
            errors = validate_gameplay_system_document(resolved, values)
            if errors:
                raise ValueError('; '.join(row['message'] for row in errors))
        if resolved == "tc.inventory_definition":
            self._check_initial_storage(values)
        receipt = self.operations.create_asset(resolved, name, folder=folder, properties=values)
        self.rebuild_dependencies(receipt.asset_id)
        return receipt

    def properties(self, asset_id: str, *, refresh: bool = False) -> dict[str, Any]:
        record = self._require(asset_id)
        revision = record.source_path.stat().st_mtime_ns
        cached = None if refresh else self._property_cache.get(record.asset_id)
        if cached is not None and cached[0] == revision:
            return deepcopy(cached[1])
        payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        values = default_asset_properties(record.asset_type)
        values.update(deepcopy(dict(payload.get("properties") or {})))
        self._property_cache[record.asset_id] = (revision, deepcopy(values))
        return deepcopy(values)

    def update(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        self._record_cache.pop(str(asset_id), None)
        self._property_cache.pop(str(asset_id), None)
        record = self._require(asset_id)
        properties = self.properties(asset_id)
        properties.update(deepcopy(dict(values or {})))
        if record.asset_type in {'tc.inventory_definition','tc.item_definition'}:
            errors = validate_gameplay_system_document(record.asset_type, properties)
            if errors:
                raise ValueError('; '.join(row['message'] for row in errors))
        if record.asset_type == "tc.inventory_definition":
            self._check_initial_storage(properties)
        self.database.write_properties(record, properties)
        self._property_cache.pop(record.asset_id, None)
        self._register_dependencies(record, properties)
        return properties

    def _check_initial_storage(self, values):
        if "initial_storage" not in values:
            return
        def resolve(item_id):
            record = self.database.asset(item_id)
            if record is None or record.asset_type != "tc.item_definition":
                return None
            return record.asset_type, self.properties(record.asset_id)

        # Exercise the same stack, instance state and item constraints as play
        # before registration or replacement of a persisted inventory.
        execute_gameplay_system("tc.inventory_definition", values, {}, resolve_asset=resolve)

    def assign_loadout_slot(
        self, asset_id: str, slot_id: str, content_asset_id: str, *, quantity: int = 1,
    ) -> dict[str, Any]:
        """Assign an item or ability to a named inventory/loadout slot."""

        record = self._require(asset_id)
        if record.asset_type != "tc.inventory_definition":
            raise ValueError(f"Loadout assignments require an inventory definition: {asset_id}")
        content = self._require(content_asset_id)
        if content.asset_type not in {"tc.item_definition", "tc.gameplay_ability"}:
            raise ValueError("Inventory slots accept item definitions or gameplay abilities.")
        values = self.properties(asset_id)
        slot = self._loadout_slots(values).get(str(slot_id))
        if slot is None:
            raise ValueError(f"Inventory slot does not exist: {slot_id}")
        content_kind = self._validate_loadout_content(slot, content)
        assignments = [
            dict(row) for row in values.get("assignments") or ()
            if isinstance(row, Mapping) and str(row.get("slot_id") or "") != str(slot_id)
        ]
        assignments.append({
            "slot_id": str(slot_id), "asset_id": content.asset_id,
            "kind": content_kind, "quantity": max(1, int(quantity)),
        })
        return self.update(asset_id, {"assignments": assignments})

    def clear_loadout_slot(self, asset_id: str, slot_id: str) -> dict[str, Any]:
        values = self.properties(asset_id)
        if str(slot_id) not in self._loadout_slots(values):
            raise ValueError(f"Inventory slot does not exist: {slot_id}")
        assignments = [
            dict(row) for row in values.get("assignments") or ()
            if isinstance(row, Mapping) and str(row.get("slot_id") or "") != str(slot_id)
        ]
        return self.update(asset_id, {"assignments": assignments})

    def swap_loadout_slots(self, asset_id: str, first_slot_id: str, second_slot_id: str) -> dict[str, Any]:
        """Swap two assignments without changing the item or ability assets."""

        values = self.properties(asset_id)
        slots = self._loadout_slots(values)
        first, second = str(first_slot_id), str(second_slot_id)
        if first not in slots or second not in slots:
            missing = first if first not in slots else second
            raise ValueError(f"Inventory slot does not exist: {missing}")
        assignments = [dict(row) for row in values.get("assignments") or () if isinstance(row, Mapping)]
        by_slot = {str(row.get("slot_id") or ""): row for row in assignments}
        for source, destination in ((first, second), (second, first)):
            row = by_slot.get(source)
            if row is None:
                continue
            content = self._require(str(row.get("asset_id") or ""))
            self._validate_loadout_content(slots[destination], content)
        for row in assignments:
            current = str(row.get("slot_id") or "")
            if current == first:
                row["slot_id"] = second
            elif current == second:
                row["slot_id"] = first
        return self.update(asset_id, {"assignments": assignments})

    @staticmethod
    def _loadout_slots(values: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for key in ("slots", "quick_slots", "ability_slots"):
            for row in values.get(key) or ():
                if isinstance(row, Mapping) and str(row.get("id") or ""):
                    result[str(row["id"])] = dict(row)
        return result

    def _validate_loadout_content(self, slot: Mapping[str, Any], content) -> str:
        if content.asset_type not in {"tc.item_definition", "tc.gameplay_ability"}:
            raise ValueError("Inventory slots accept item definitions or gameplay abilities.")
        content_kind = "ability" if content.asset_type == "tc.gameplay_ability" else "item"
        category = content_kind
        if content_kind == "item":
            category = str(self.properties(content.asset_id).get("category") or "item").casefold()
        accepts = {str(value).casefold() for value in slot.get("accepts") or ()}
        if accepts and content_kind not in accepts and category not in accepts and "any" not in accepts:
            raise ValueError(f"{slot.get('id', 'slot')} does not accept {category} assets.")
        return content_kind

    def validate(self, asset_id: str) -> list[GameplaySystemIssue]:
        record = self._require(asset_id)
        values = self.properties(asset_id)
        issues: list[GameplaySystemIssue] = []
        for dependency, kind in self._dependency_edges(values):
            if self.database.asset(dependency) is None:
                issues.append(GameplaySystemIssue("error", "missing_dependency", f"Missing {kind}: {dependency}", dependency,
                                                  "Choose a registered project asset."))
        required = {
            "tc.behavior_tree": ("root_node_id", "nodes"), "tc.blackboard": ("keys",),
            "tc.state_tree": ("initial_state_id", "states"), "tc.environment_query": ("result_mode",),
            "tc.ai_perception_profile": ("senses",), "tc.gameplay_ability": ("events",),
            "tc.gameplay_effect": ("duration_policy",), "tc.attribute_set": ("attributes",),
            "tc.gameplay_tag_dictionary": ("tags",), "tc.dialogue": ("entry_node_id", "nodes"),
            "tc.quest": ("initial_stage_id", "stages"), "tc.inventory_definition": ("capacity",),
            "tc.item_definition": ("item_id", "max_stack"), "tc.loot_table": ("entries", "rolls"),
            "tc.save_game_schema": ("version", "fields"), "tc.difficulty_profile": ("scalar",),
            "tc.camera_mode": ("projection", "field_of_view"), "tc.interaction_definition": ("prompt",),
            "tc.damage_type": ("multiplier",), "tc.combat_damage_profile": ("profile_id", "maximum_health", "body_zones"),
            "tc.localization_data_table": ("source_locale", "locales", "entries"),
        }[record.asset_type]
        for key in required:
            if values.get(key) in (None, "", [], {}):
                issues.append(GameplaySystemIssue("error", "required_value", f"{key} is required.", key))
        id_collection = {
            "tc.behavior_tree": ("root_node_id", "nodes"), "tc.state_tree": ("initial_state_id", "states"),
            "tc.dialogue": ("entry_node_id", "nodes"), "tc.quest": ("initial_stage_id", "stages"),
        }.get(record.asset_type)
        if id_collection:
            root_key, rows_key = id_collection
            identifiers = [str(row.get("id") or "") for row in values.get(rows_key) or () if isinstance(row, Mapping)]
            if any(not item for item in identifiers) or len(identifiers) != len(set(identifiers)):
                issues.append(GameplaySystemIssue("error", "node_ids", f"{rows_key} IDs must be unique and non-empty.", rows_key))
            if str(values.get(root_key) or "") not in identifiers:
                issues.append(GameplaySystemIssue("error", "entry_missing", f"{root_key} must reference an existing {rows_key} entry.", root_key))
        for key in ("keys", "attributes", "tags", "fields"):
            rows = values.get(key)
            if isinstance(rows, list):
                names = [str(row.get("name") or row.get("tag") or "") if isinstance(row, Mapping) else str(row) for row in rows]
                if any(not name for name in names) or len(names) != len(set(names)):
                    issues.append(GameplaySystemIssue("error", "unique_names", f"{key} values must be unique and non-empty.", key))
        if record.asset_type == "tc.gameplay_effect" and str(values.get("duration_policy")) not in {"instant", "duration", "infinite"}:
            issues.append(GameplaySystemIssue("error", "duration_policy", "Duration policy must be instant, duration, or infinite."))
        if record.asset_type in {"tc.inventory_definition", "tc.item_definition", "tc.loot_table"}:
            numeric_key = {"tc.inventory_definition": "capacity", "tc.item_definition": "max_stack", "tc.loot_table": "rolls"}[record.asset_type]
            if int(values.get(numeric_key, 0)) < 1:
                issues.append(GameplaySystemIssue("error", "positive_count", f"{numeric_key} must be at least 1.", numeric_key))
        if record.asset_type == "tc.inventory_definition":
            slots = self._loadout_slots(values)
            slot_rows = [
                row for key in ("slots", "quick_slots", "ability_slots")
                for row in values.get(key) or () if isinstance(row, Mapping)
            ]
            slot_ids = [str(row.get("id") or "") for row in slot_rows]
            if any(not value for value in slot_ids) or len(slot_ids) != len(set(slot_ids)):
                issues.append(GameplaySystemIssue(
                    "error", "inventory_slot_ids", "Inventory slot IDs must be unique and non-empty.", "slots",
                ))
            assigned_slots: set[str] = set()
            for row in values.get("assignments") or ():
                if not isinstance(row, Mapping):
                    issues.append(GameplaySystemIssue("error", "inventory_assignment", "Loadout assignments must be objects.", "assignments"))
                    continue
                slot_id = str(row.get("slot_id") or "")
                if slot_id not in slots:
                    issues.append(GameplaySystemIssue("error", "inventory_assignment_slot", f"Unknown loadout slot: {slot_id}", slot_id))
                elif slot_id in assigned_slots:
                    issues.append(GameplaySystemIssue("error", "inventory_assignment_duplicate", f"Slot is assigned more than once: {slot_id}", slot_id))
                assigned_slots.add(slot_id)
                content = self.database.asset(str(row.get("asset_id") or ""))
                if content is not None and slot_id in slots:
                    try:
                        self._validate_loadout_content(slots[slot_id], content)
                    except ValueError as exc:
                        issues.append(GameplaySystemIssue("error", "inventory_assignment_type", str(exc), slot_id))
                if int(row.get("quantity", 1) or 0) < 1:
                    issues.append(GameplaySystemIssue("error", "inventory_assignment_quantity", "Loadout quantity must be at least 1.", slot_id))
            active = str(values.get("active_quick_slot") or "")
            quick_ids = {str(row.get("id") or "") for row in values.get("quick_slots") or () if isinstance(row, Mapping)}
            if active and active not in quick_ids:
                issues.append(GameplaySystemIssue("error", "active_quick_slot", f"Unknown active quick slot: {active}", active))
        if record.asset_type == "tc.item_definition":
            if str(values.get("pickup_mode") or "interact") not in {"interact", "automatic"}:
                issues.append(GameplaySystemIssue(
                    "error", "pickup_mode", "pickup_mode must be interact or automatic.", "pickup_mode",
                ))
            reduction = float(values.get("damage_reduction", 0.0) or 0.0)
            if not 0.0 <= reduction <= 0.95:
                issues.append(GameplaySystemIssue(
                    "error", "damage_reduction", "damage_reduction must be between 0 and 0.95.",
                    "damage_reduction",
                ))
        if record.asset_type == "tc.loot_table":
            if any(float(row.get("weight", 0.0)) <= 0.0 for row in values.get("entries") or () if isinstance(row, Mapping)):
                issues.append(GameplaySystemIssue("error", "loot_weight", "Loot weights must be positive.", "entries"))
        if record.asset_type == "tc.camera_mode" and not 1.0 <= float(values.get("field_of_view", 0.0)) <= 179.0:
            issues.append(GameplaySystemIssue("error", "field_of_view", "Field of view must be between 1 and 179 degrees."))
        if record.asset_type == "tc.combat_damage_profile":
            from tech_connector.game_engine.runtime.tc_combat_damage_service import (
                damage_profile_from_mapping, validate_damage_profile,
            )
            issues.extend(GameplaySystemIssue(
                "error", "combat_damage_profile", message, "body_zones",
                "Assign unique bone patterns and complete sever mesh/cap assets.",
            ) for message in validate_damage_profile(values))
            if values.get("hit_volumes"):
                from tech_connector.game_engine.runtime.tc_combat_hit_volume_service import (
                    validate_combat_hit_volumes,
                )
                try:
                    volume_messages = validate_combat_hit_volumes(damage_profile_from_mapping(values))
                except ValueError:
                    volume_messages = ()  # The profile parser error is already reported above.
                issues.extend(GameplaySystemIssue(
                    "error", "combat_hit_volumes", message, "hit_volumes",
                    "Regenerate the skeleton volumes or resolve duplicate/uncovered mappings.",
                ) for message in volume_messages)
        issues.extend(GameplaySystemIssue(**row) for row in validate_gameplay_system_document(record.asset_type, values))
        return issues

    def preview(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        record = self._require(asset_id)
        values = self.properties(asset_id)
        context = dict(context or {})
        result: dict[str, Any] = {"asset_id": asset_id, "type_id": record.asset_type, "enabled": bool(values.get("enabled", True))}
        if record.asset_type in {"tc.behavior_tree", "tc.state_tree", "tc.dialogue", "tc.quest"}:
            root_key, rows_key = {
                "tc.behavior_tree": ("root_node_id", "nodes"), "tc.state_tree": ("initial_state_id", "states"),
                "tc.dialogue": ("entry_node_id", "nodes"), "tc.quest": ("initial_stage_id", "stages"),
            }[record.asset_type]
            result.update({"entry_id": values.get(root_key), "entry_count": len(values.get(rows_key) or ())})
        elif record.asset_type in {"tc.blackboard", "tc.attribute_set", "tc.save_game_schema"}:
            key = {"tc.blackboard": "keys", "tc.attribute_set": "attributes", "tc.save_game_schema": "fields"}[record.asset_type]
            result["defaults"] = {str(row.get("name")): deepcopy(row.get("default")) for row in values.get(key) or () if isinstance(row, Mapping) and row.get("name")}
        elif record.asset_type == "tc.gameplay_ability":
            owned = set(map(str, context.get("tags") or ()))
            result["can_activate"] = set(map(str, values.get("activation_tags") or ())).issubset(owned) and not owned.intersection(map(str, values.get("blocked_tags") or ()))
            result["events"] = deepcopy(values.get("events") or [])
        elif record.asset_type == "tc.loot_table":
            entries = [row for row in values.get("entries") or () if isinstance(row, Mapping) and float(row.get("weight", 0.0)) > 0.0]
            rng = random.Random(int(context.get("seed", 0)))
            result["drops"] = rng.choices(entries, weights=[float(row["weight"]) for row in entries], k=int(values.get("rolls", 1))) if entries else []
        elif record.asset_type == "tc.localization_data_table":
            locale, key = str(context.get("locale") or values.get("source_locale") or "en"), str(context.get("key") or "")
            row = dict((values.get("entries") or {}).get(key) or {})
            result.update({"locale": locale, "key": key, "text": row.get(locale, row.get(str(values.get("source_locale") or "en"), key))})
        elif record.asset_type == "tc.damage_type":
            base, resistance = float(context.get("base_damage", 0.0)), float(context.get("resistance", 1.0))
            result["damage"] = base * float(values.get("multiplier", 1.0)) * resistance
        elif record.asset_type == "tc.combat_damage_profile":
            from tech_connector.game_engine.runtime.tc_combat_damage_service import (
                CombatHitResult, CombatantDamageState, damage_profile_from_mapping, resolve_combat_damage,
            )
            profile = damage_profile_from_mapping(values)
            raw_hit = dict(context.get("hit") or {})
            raw_hit.pop("schema", None)
            raw_hit.setdefault("attacker_id", "PreviewAttacker"); raw_hit.setdefault("target_id", "PreviewTarget")
            raw_hit.setdefault("point", (0.0, 1.0, 0.0)); raw_hit.setdefault("normal", (0.0, 1.0, 0.0))
            raw_hit.setdefault("direction", (0.0, -1.0, 0.0))
            state = CombatantDamageState.fresh(profile)
            state.health = float(context.get("health", profile.maximum_health))
            from tech_connector.game_engine.runtime.tc_combat_presentation_service import (
                build_combat_presentation_plan,
            )
            receipt = resolve_combat_damage(
                profile, state, CombatHitResult(**raw_hit),
                float(context.get("base_damage", 10.0)),
                resistance=float(context.get("resistance", 1.0)),
                gore_mode=str(context.get("gore_mode") or profile.gore_mode),
            )
            result["receipt"] = receipt.to_dict()
            result["presentation_plan"] = build_combat_presentation_plan(
                profile, receipt,
                gore_mode=str(context.get("gore_mode") or profile.gore_mode),
                active_detached_parts=int(context.get("active_detached_parts", 0)),
            )
            from tech_connector.game_engine.runtime.tc_combat_hit_volume_service import combat_hit_volume_preview
            result["hit_volume_preview"] = combat_hit_volume_preview(profile)
        elif record.asset_type == "tc.environment_query":
            candidates = list(context.get("candidates") or ())
            result["result"] = candidates[:1] if str(values.get("result_mode")) == "best" else candidates
        else:
            result["properties"] = deepcopy(values)
        return result

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None,
                max_steps: int = 512) -> dict[str, Any]:
        """Execute AI/gameplay assets through the same document used by authoring and cook."""
        record = self._require(asset_id)

        def resolve(dependency_id: str) -> tuple[str, Mapping[str, Any]] | None:
            dependency = self.database.asset(str(dependency_id))
            if dependency is None or dependency.asset_type not in GAMEPLAY_SYSTEM_TYPES:
                return None
            return dependency.asset_type, self.properties(dependency.asset_id)

        runtime_context = deepcopy(dict(context or {}))
        runtime_context["source_asset_id"] = record.asset_id
        return execute_gameplay_system(
            record.asset_type, self.properties(asset_id), runtime_context,
            resolve_asset=resolve, max_steps=max_steps,
        )

    def cook(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self._require(asset_id)
        issues = self.validate(asset_id)
        errors = [issue.message for issue in issues if issue.severity == "error"]
        if errors:
            raise ValueError("Gameplay system asset is not cookable: " + " ".join(errors))
        payload = {"schema": GAMEPLAY_SYSTEM_RUNTIME_SCHEMA, "asset_id": asset_id, "type_id": record.asset_type,
                   "platform": str(platform), "quality": str(quality), "properties": self.properties(asset_id),
                   "dependency_closure": list(self.database.dependency_closure((asset_id,))),
                   "warnings": [issue.to_dict() for issue in issues if issue.severity == "warning"]}
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(asset_id, f"gameplay_system:{platform}:{quality}", encoded,
                                           metadata={"type_id": record.asset_type, "platform": platform, "quality": quality},
                                           extension=".tcgameplay")

    def rebuild_dependencies(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        record = self._require(asset_id)
        return self._register_dependencies(record, self.properties(asset_id))

    def _register_dependencies(self, record: Any, values: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
        edges = [edge for edge in self._dependency_edges(values) if self.database.asset(edge[0]) is not None]
        self.database.register_asset(record.source_path, record.asset_type, asset_id=record.asset_id,
                                     metadata=record.metadata, dependencies=edges)
        return tuple(edges)

    @staticmethod
    def _dependency_edges(values: Mapping[str, Any]) -> list[tuple[str, str]]:
        result: list[tuple[str, str]] = []
        seen: set[str] = set()

        def visit(value: Any, relation: str = "gameplay_reference") -> None:
            if isinstance(value, Mapping):
                for key, nested in value.items():
                    label = str(key)
                    if label.endswith("_asset_id"):
                        dependency = str(nested or "")
                        if dependency and dependency not in seen:
                            seen.add(dependency); result.append((dependency, label.removesuffix("_asset_id")))
                    elif label.endswith("_asset_ids"):
                        for item in nested or ():
                            dependency = str(item or "")
                            if dependency and dependency not in seen:
                                seen.add(dependency); result.append((dependency, label.removesuffix("_asset_ids")))
                    else:
                        visit(nested, relation)
            elif isinstance(value, (list, tuple)):
                for item in value: visit(item, relation)

        visit(values)
        return result

    def _require(self, asset_id: str):
        key = str(asset_id)
        record = self._record_cache.get(key)
        if record is None or not record.source_path.is_file():
            record = self.database.asset(key)
        if record is None:
            raise KeyError(asset_id)
        if record.asset_type not in GAMEPLAY_SYSTEM_TYPES:
            raise ValueError(f"{record.asset_type} is not a gameplay system asset type.")
        self._record_cache[key] = record
        return record


__all__ = ["GAMEPLAY_SYSTEM_SCHEMA", "GAMEPLAY_SYSTEM_RUNTIME_SCHEMA", "GAMEPLAY_SYSTEM_TYPES",
           "GameplaySystemIssue", "GameplaySystemAssetService"]
