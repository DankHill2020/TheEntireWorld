"""Gameplay systems are editable, deterministic, dependency-aware runtime products."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.asset_production_service import AssetProductionService
from tech_connector.game_engine.assets.asset_schema_service import asset_property_schema
from tech_connector.game_engine.assets.asset_type_registry import builtin_asset_type_registry
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.gameplay_system_asset_service import GAMEPLAY_SYSTEM_TYPES, GameplaySystemAssetService
from tech_connector.ui.game_engine.asset_editor_workspace import EDITOR_PAGES


class GameplaySystemFoundationAssetTests(unittest.TestCase):
    def test_complete_wave_has_schema_editor_api_and_ux(self) -> None:
        with TemporaryDirectory() as directory:
            api = TCEditorAPI(Path(directory)); registry = builtin_asset_type_registry()
            self.assertEqual(len(registry.all()), 265)
            self.assertEqual(len(registry.all(family="Gameplay")), 32)
            self.assertEqual(len(GAMEPLAY_SYSTEM_TYPES), 20)
            for index, type_id in enumerate(sorted(GAMEPLAY_SYSTEM_TYPES)):
                descriptor = registry.require(type_id)
                self.assertEqual(descriptor.family, "Gameplay")
                self.assertTrue(asset_property_schema(type_id), type_id)
                self.assertIn(type_id, EDITOR_PAGES)
                self.assertEqual(api.create_gameplay_system_asset(type_id, f"Gameplay{index}").type_id, type_id)
            self.assertIn("preview_gameplay_system_asset", api.capability_contract()["gameplay_system_operations"])

    def test_behavior_dependencies_preview_and_deterministic_cook(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = GameplaySystemAssetService(root, database)
            blackboard = service.create("tc.blackboard", "GuardMemory", properties={
                "keys": [{"name": "Target", "type": "object", "default": None}],
            })
            tree = service.create("tc.behavior_tree", "GuardBrain", properties={
                "root_node_id": "root", "nodes": [{"id": "root", "kind": "sequence", "children": []}],
                "blackboard_asset_id": blackboard.asset_id,
            })
            self.assertFalse([item for item in service.validate(tree.asset_id) if item.severity == "error"])
            self.assertIn((blackboard.asset_id, "blackboard"), database.dependency_edges(tree.asset_id))
            self.assertEqual(service.preview(tree.asset_id)["entry_id"], "root")
            first, second = service.cook(tree.asset_id), service.cook(tree.asset_id)
            self.assertEqual(first.content_hash, second.content_hash)
            self.assertIn(blackboard.asset_id, json.loads(first.path.read_text(encoding="utf-8"))["dependency_closure"])
            manifest = AssetProductionService(root, database).cook_manifest([tree.asset_id])
            payload = json.loads(manifest.artifact.path.read_text(encoding="utf-8"))
            self.assertIn("gameplay_system_runtime", {item["kind"] for item in payload["assets"][0]["derived_outputs"]})

    def test_runtime_previews_cover_ability_loot_damage_and_localization(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = GameplaySystemAssetService(root, database)
            ability = service.create("tc.gameplay_ability", "Dash", properties={"activation_tags": ["state.grounded"], "events": [{"kind": "impulse"}]})
            self.assertTrue(service.preview(ability.asset_id, context={"tags": ["state.grounded"]})["can_activate"])
            loot = service.create("tc.loot_table", "Chest", properties={"entries": [{"item": "potion", "weight": 1.0}, {"item": "coin", "weight": 3.0}], "rolls": 3})
            self.assertEqual(service.preview(loot.asset_id, context={"seed": 7})["drops"], service.preview(loot.asset_id, context={"seed": 7})["drops"])
            damage = service.create("tc.damage_type", "Fire", properties={"multiplier": 1.5})
            self.assertEqual(service.preview(damage.asset_id, context={"base_damage": 10, "resistance": 0.5})["damage"], 7.5)
            strings = service.create("tc.localization_data_table", "Strings", properties={"source_locale": "en", "locales": ["en", "fr"], "entries": {"hello": {"en": "Hello", "fr": "Bonjour"}}})
            self.assertEqual(service.preview(strings.asset_id, context={"key": "hello", "locale": "fr"})["text"], "Bonjour")

    def test_hot_edit_does_not_walk_dependency_closure(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = GameplaySystemAssetService(root, database)
            item = service.create("tc.item_definition", "Potion", properties={"item_id": "potion", "max_stack": 10})
            original = database.dependency_closure
            database.dependency_closure = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("closure during hot edit"))
            started = time.perf_counter(); service.update(item.asset_id, {"max_stack": 20})
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            database.dependency_closure = original
            self.assertLess(elapsed_ms, 100.0)


if __name__ == "__main__":
    unittest.main()
