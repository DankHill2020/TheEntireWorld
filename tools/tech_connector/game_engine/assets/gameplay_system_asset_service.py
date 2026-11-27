"""First-class gameplay, AI, inventory, dialogue, and persistence assets."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import random
from typing import Any, Mapping

from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties
from tech_connector.game_engine.runtime.gameplay_system_runtime_service import (
    execute_gameplay_system, validate_gameplay_system_document,
)


GAMEPLAY_SYSTEM_SCHEMA = "tech_connector.gameplay_system.v1"
GAMEPLAY_SYSTEM_RUNTIME_SCHEMA = "tech_connector.gameplay_system.runtime.v1"
GAMEPLAY_SYSTEM_TYPES = frozenset({
    "tc.behavior_tree", "tc.blackboard", "tc.state_tree", "tc.environment_query",
    "tc.ai_perception_profile", "tc.gameplay_ability", "tc.gameplay_effect",
    "tc.attribute_set", "tc.gameplay_tag_dictionary", "tc.dialogue", "tc.quest",
    "tc.inventory_definition", "tc.item_definition", "tc.loot_table",
    "tc.save_game_schema", "tc.difficulty_profile", "tc.camera_mode",
    "tc.interaction_definition", "tc.damage_type", "tc.localization_data_table",
})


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
        receipt = self.operations.create_asset(resolved, name, folder=folder, properties=values)
        self.rebuild_dependencies(receipt.asset_id)
        return receipt

    def properties(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id)
        revision = record.source_path.stat().st_mtime_ns
        cached = self._property_cache.get(record.asset_id)
        if cached is not None and cached[0] == revision:
            return deepcopy(cached[1])
        payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        values = default_asset_properties(record.asset_type)
        values.update(deepcopy(dict(payload.get("properties") or {})))
        self._property_cache[record.asset_id] = (revision, deepcopy(values))
        return deepcopy(values)

    def update(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        record = self._require(asset_id)
        properties = self.properties(asset_id)
        properties.update(deepcopy(dict(values or {})))
        payload = {"schema": GAMEPLAY_SYSTEM_SCHEMA, "type_id": record.asset_type,
                   "name": record.source_path.name.split(".", 1)[0], "properties": properties}
        temporary = record.source_path.with_name(f".{record.source_path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, record.source_path)
        self._property_cache.pop(record.asset_id, None)
        self._register_dependencies(record, properties)
        return properties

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
            "tc.damage_type": ("multiplier",), "tc.localization_data_table": ("source_locale", "locales", "entries"),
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
        if record.asset_type == "tc.loot_table":
            if any(float(row.get("weight", 0.0)) <= 0.0 for row in values.get("entries") or () if isinstance(row, Mapping)):
                issues.append(GameplaySystemIssue("error", "loot_weight", "Loot weights must be positive.", "entries"))
        if record.asset_type == "tc.camera_mode" and not 1.0 <= float(values.get("field_of_view", 0.0)) <= 179.0:
            issues.append(GameplaySystemIssue("error", "field_of_view", "Field of view must be between 1 and 179 degrees."))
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
