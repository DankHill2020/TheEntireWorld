"""Simulation/FX assets preserve DCC intent and deterministic cache fallbacks."""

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
from tech_connector.game_engine.assets.effect_asset_service import effect_system_defaults, effect_world_from_properties
from tech_connector.game_engine.assets.simulation_asset_service import SIMULATION_ASSET_TYPES, SimulationAssetService
from tech_connector.game_engine.runtime.tc_simulation_runtime_service import SimulationRuntimeInstance
from tech_connector.ui.game_engine.asset_editor_workspace import EDITOR_PAGES


class SimulationFoundationAssetTests(unittest.TestCase):
    def test_authored_effect_asset_builds_the_garden_runtime_world(self) -> None:
        properties = effect_system_defaults(preset="sparks", quality="high", seed=7)
        properties["emitters"][0]["spawn_rate"] = 42.0
        world = effect_world_from_properties(properties, system_id="asset.fx", name="Asset FX")
        system = world.effect_system
        self.assertIsNotNone(system)
        self.assertEqual(system.system_id, "asset.fx")
        self.assertEqual(system.name, "Asset FX")
        self.assertEqual(system.emitters[0].spawn_rate, 42.0)
        self.assertEqual(system.emitters[0].modules[0].phase, "spawn")
        self.assertEqual(
            system.renderer_metadata[system.emitters[0].emitter_id]["type"],
            properties["emitters"][0]["renderers"][0]["type"],
        )

    def test_garden_runtime_step_skips_duplicate_particle_transport(self) -> None:
        world = effect_world_from_properties(effect_system_defaults(preset="sparks"))
        runtime = SimulationRuntimeInstance(world)
        runtime.state_hash = lambda: (_ for _ in ()).throw(AssertionError("full state hash during Garden step"))
        packet = runtime.advance(
            1.0 / 60.0,
            materialize_streams=False,
            include_state_hash=False,
        )
        self.assertEqual(packet.streams, {})
        self.assertFalse(packet.diagnostics["streams_materialized"])
        self.assertEqual(packet.diagnostics["state_hash"], "")
        self.assertGreater(len(runtime.world.particles), 0)

    def test_every_simulation_product_has_schema_editor_and_api_path(self) -> None:
        with TemporaryDirectory() as directory:
            api = TCEditorAPI(Path(directory)); registry = builtin_asset_type_registry()
            self.assertEqual(len(registry.all()), 265)
            self.assertEqual(len(SIMULATION_ASSET_TYPES), 20)
            for index, type_id in enumerate(SIMULATION_ASSET_TYPES):
                descriptor = registry.require(type_id)
                self.assertEqual(descriptor.family, "FX")
                self.assertEqual(descriptor.maturity, "authoring_preview")
                self.assertTrue(asset_property_schema(type_id), type_id)
                self.assertIn(type_id, EDITOR_PAGES)
                self.assertEqual(api.create_simulation_asset(type_id, f"Simulation{index}").type_id, type_id)
            self.assertIn("ingest_simulation_products", api.capability_contract()["simulation_asset_operations"])

    def test_dcc_ingestion_preserves_native_and_explicit_cache_fallbacks(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            source = AssetOperationsService(root, database).create_asset("tc.dcc_scene", "HoudiniFX", folder="Assets/Source")
            service = SimulationAssetService(root, database)
            receipt = service.ingest_products("houdini", source.asset_id, [
                {"source_id": "/obj/sparks", "name": "Sparks", "type_id": "tc.emitter", "properties": {"modules": [{"type": "spawn_rate"}], "renderers": [{"type": "sprite"}]}},
                {"source_id": "/obj/custom_solver", "name": "CustomSolver", "type_id": "houdini.custom_solver", "properties": {"frame_range": [1, 48], "channels": ["P"]}},
            ])
            self.assertEqual(len(receipt.asset_ids), 2)
            self.assertTrue(receipt.warnings)
            fallback = database.asset(receipt.source_to_asset["/obj/custom_solver"])
            self.assertEqual(fallback.asset_type, "tc.simulation_cache")
            self.assertIn((source.asset_id, "source"), database.dependency_edges(fallback.asset_id))
            values = service.properties(fallback.asset_id)
            self.assertEqual(values["source_provider"], "houdini")
            self.assertEqual(values["fallback_policy"], "bake")

    def test_cache_cook_is_deterministic_and_hot_edits_skip_closure(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = SimulationAssetService(root, database)
            cache = service.create("tc.simulation_cache", "Explosion", properties={"frame_range": [1, 72], "sample_rate": 24.0, "channels": ["position", "velocity"]})
            original = database.dependency_closure
            database.dependency_closure = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("closure during hot edit"))
            started = time.perf_counter(); service.update(cache.asset_id, {"streaming": False}); elapsed_ms = (time.perf_counter() - started) * 1000.0
            database.dependency_closure = original
            self.assertLess(elapsed_ms, 100.0)
            first = service.cook(cache.asset_id); second = service.cook(cache.asset_id)
            self.assertEqual(first.content_hash, second.content_hash)
            payload = json.loads(first.path.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema"], "tech_connector.simulation_asset.runtime.v1")
            production = AssetProductionService(root, database).cook_manifest([cache.asset_id])
            manifest = json.loads(production.artifact.path.read_text(encoding="utf-8"))
            cache_row = next(row for row in manifest["assets"] if row["asset_id"] == cache.asset_id)
            self.assertIn("simulation_asset_runtime", {row["kind"] for row in cache_row["derived_outputs"]})


if __name__ == "__main__":
    unittest.main()
