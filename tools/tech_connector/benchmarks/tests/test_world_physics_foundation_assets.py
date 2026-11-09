"""World and physics products are reusable, editor-visible, and deterministically cooked."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.asset_operations_service import AssetOperationsService
from tech_connector.game_engine.assets.asset_production_service import AssetProductionService
from tech_connector.game_engine.assets.asset_schema_service import asset_property_schema
from tech_connector.game_engine.assets.asset_type_registry import builtin_asset_type_registry
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.physics_product_service import PHYSICS_PRODUCT_TYPES, PhysicsProductService
from tech_connector.game_engine.assets.sequence_asset_service import TRACK_DEFINITIONS
from tech_connector.game_engine.assets.world_asset_service import WORLD_PRODUCT_TYPES, WorldAssetService
from tech_connector.ui.game_engine.asset_editor_workspace import EDITOR_PAGES
from tech_connector.game_engine.integration.world_physics_runtime_qualification_service import qualify_world_physics_runtime
from tech_connector.game_engine.runtime.tc_buoyancy_runtime_service import BuoyancyPontoon, evaluate_buoyancy


class WorldPhysicsFoundationAssetTests(unittest.TestCase):
    def test_complete_wave_has_schema_editor_and_api_path(self) -> None:
        with TemporaryDirectory() as directory:
            api = TCEditorAPI(Path(directory)); registry = builtin_asset_type_registry()
            self.assertEqual(len(registry.all()), 265)
            self.assertEqual(len(registry.all(family="World")), 24)
            self.assertEqual(len(registry.all(family="Physics")), 16)
            self.assertEqual(len(WORLD_PRODUCT_TYPES), 13)
            self.assertEqual(len(PHYSICS_PRODUCT_TYPES), 10)
            for index, type_id in enumerate(sorted(WORLD_PRODUCT_TYPES)):
                descriptor = registry.require(type_id)
                self.assertEqual(descriptor.family, "World")
                self.assertTrue(asset_property_schema(type_id), type_id)
                self.assertIn(type_id, EDITOR_PAGES)
                self.assertEqual(api.create_world_asset(type_id, f"WorldProduct{index}").type_id, type_id)
            for index, type_id in enumerate(sorted(PHYSICS_PRODUCT_TYPES)):
                descriptor = registry.require(type_id)
                self.assertEqual(descriptor.family, "Physics")
                self.assertTrue(asset_property_schema(type_id), type_id)
                self.assertIn(type_id, EDITOR_PAGES)
                self.assertEqual(api.create_physics_product(type_id, f"PhysicsProduct{index}").type_id, type_id)
            self.assertIn("cook_physics_product", api.capability_contract()["physics_product_operations"])

    def test_level_instance_and_collision_policy_cook_into_project(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            level = AssetOperationsService(root, database).create_asset("tc.level", "Arena", folder="Assets/World")
            world = WorldAssetService(root, database)
            instance = world.create("tc.level_instance", "ArenaInstance", properties={"level_asset_id": level.asset_id})
            self.assertFalse([item for item in world.validate(instance.asset_id) if item.severity == "error"])
            self.assertIn((level.asset_id, "world_reference"), database.dependency_edges(instance.asset_id))
            first = world.compile(instance.asset_id); second = world.compile(instance.asset_id)
            self.assertEqual(first.content_hash, second.content_hash)
            physics = PhysicsProductService(root, database)
            profile = physics.create("tc.collision_profile", "CharacterCollision", properties={
                "default_response": "block", "channel_responses": {"Camera": "ignore", "Pawn": "block"},
            })
            self.assertFalse([item for item in physics.validate(profile.asset_id) if item.severity == "error"])
            artifact = physics.cook(profile.asset_id)
            self.assertEqual(json.loads(artifact.path.read_text(encoding="utf-8"))["schema"],
                             "tech_connector.physics_product.runtime.v1")
            production = AssetProductionService(root, database).cook_manifest([instance.asset_id, profile.asset_id])
            manifest = json.loads(production.artifact.path.read_text(encoding="utf-8"))
            kinds = {row["asset_id"]: {item["kind"] for item in row["derived_outputs"]} for row in manifest["assets"]}
            self.assertIn("level_instance_runtime", kinds[instance.asset_id])
            self.assertIn("physics_product_runtime", kinds[profile.asset_id])

    def test_hot_edit_skips_dependency_closure_and_sequence_accepts_products(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = PhysicsProductService(root, database)
            profile = service.create("tc.collision_profile", "FastProfile")
            original = database.dependency_closure
            database.dependency_closure = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("closure during hot edit"))
            started = time.perf_counter(); service.update(profile.asset_id, {"channel_responses": {"Pawn": "overlap"}})
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            database.dependency_closure = original
            self.assertLess(elapsed_ms, 100.0)
            self.assertIn("tc.spawn_set", TRACK_DEFINITIONS["spawn"]["asset_types"])
            self.assertIn("tc.level_instance", TRACK_DEFINITIONS["level_blend"]["asset_types"])

    def test_buoyancy_and_combined_runtime_qualification(self) -> None:
        frame = evaluate_buoyancy(
            (BuoyancyPontoon("center", (0.0, 0.0, 0.0), 0.5),),
            body_position=(0.0, -0.25, 0.0), center_of_mass=(0.0, 0.0, 0.0),
            linear_velocity=(1.0, 0.0, 0.0), angular_velocity=(0.0, 0.0, 0.0),
            water_sampler=lambda x, z: {"position": (x, 0.0, z), "velocity": (0.0, 0.0, 0.0)},
        )
        self.assertGreater(frame.total_force[1], 0.0)
        self.assertLess(frame.total_force[0], 0.0)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            receipt = qualify_world_physics_runtime(root, root / "qualification", include_native_player=False)
            self.assertEqual(receipt["status"], "passed", receipt)
            self.assertEqual(len(receipt["physics_products"]), len(PHYSICS_PRODUCT_TYPES))
            self.assertIn("tc_runtime_python", receipt["qualified_runtimes"])
            self.assertTrue(all(group and all(group.values()) for group in receipt["runtime_checks"].values()))


if __name__ == "__main__":
    unittest.main()
