"""Audio production products are reusable, previewable, and deterministically cooked."""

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
from tech_connector.game_engine.assets.audio_production_asset_service import AUDIO_PRODUCTION_TYPES, AudioProductionAssetService
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.ui.game_engine.asset_editor_workspace import EDITOR_PAGES


class AudioProductionFoundationAssetTests(unittest.TestCase):
    def test_complete_wave_has_schema_editor_api_and_ux(self) -> None:
        with TemporaryDirectory() as directory:
            api = TCEditorAPI(Path(directory)); registry = builtin_asset_type_registry()
            self.assertEqual(len(registry.all()), 267)
            self.assertEqual(len(registry.all(family="Audio")), 17)
            self.assertEqual(len(AUDIO_PRODUCTION_TYPES), 12)
            for index, type_id in enumerate(sorted(AUDIO_PRODUCTION_TYPES)):
                self.assertTrue(asset_property_schema(type_id), type_id)
                self.assertIn(type_id, EDITOR_PAGES)
                self.assertEqual(api.create_audio_production_asset(type_id, f"AudioProduct{index}").type_id, type_id)
            self.assertIn("preview_audio_production_asset", api.capability_contract()["audio_production_operations"])

    def test_routing_dependencies_and_deterministic_production_cook(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = AudioProductionAssetService(root, database)
            chain = service.create("tc.dsp_effect_chain", "MasterFX", properties={"effects": [{"kind": "limiter", "ceiling_db": -1.0}]})
            submix = service.create("tc.audio_submix", "Master", properties={"effect_chain_asset_id": chain.asset_id, "sends": [{"target": "output", "level_db": 0.0}]})
            self.assertFalse([item for item in service.validate(submix.asset_id) if item.severity == "error"])
            self.assertIn((chain.asset_id, "effect_chain"), database.dependency_edges(submix.asset_id))
            first, second = service.cook(submix.asset_id), service.cook(submix.asset_id)
            self.assertEqual(first.content_hash, second.content_hash)
            cooked = json.loads(first.path.read_text(encoding="utf-8")); self.assertFalse(cooked["native_backend_qualified"])
            manifest = AssetProductionService(root, database).cook_manifest([submix.asset_id])
            payload = json.loads(manifest.artifact.path.read_text(encoding="utf-8"))
            self.assertIn("audio_production_runtime", {row["kind"] for row in payload["assets"][0]["derived_outputs"]})

    def test_concurrency_music_and_dialogue_previews(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = AudioProductionAssetService(root, database)
            concurrency = service.create("tc.audio_concurrency_profile", "Weapons", properties={"max_voices": 4})
            preview = service.preview(concurrency.asset_id, context={"requested_voices": 10})
            self.assertEqual((preview["active_voices"], preview["voices_resolved"]), (4, 6))
            music = service.create("tc.music_sequence", "Battle", properties={"tempo": 120.0, "sections": [{"name": "loop"}]})
            self.assertEqual(service.preview(music.asset_id, context={"time": 2.0})["beat"], 4.0)
            speaker = service.create("tc.voice_profile", "Hero", properties={"speaker_id": "hero", "language": "en"})
            dialogue = service.create("tc.dialogue_wave", "Greeting", properties={"speaker_asset_id": speaker.asset_id, "text_key": "hero.greeting", "takes": [{"locale": "en", "audio": "hello_en"}, {"locale": "es", "audio": "hello_es"}]})
            self.assertEqual(service.preview(dialogue.asset_id, context={"locale": "es"})["take"]["audio"], "hello_es")

    def test_hot_edit_skips_dependency_closure(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = AudioProductionAssetService(root, database)
            asset = service.create("tc.audio_concurrency_profile", "Fast", properties={"max_voices": 8})
            original = database.dependency_closure
            database.dependency_closure = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("closure during hot edit"))
            started = time.perf_counter(); service.update(asset.asset_id, {"max_voices": 12})
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            database.dependency_closure = original
            self.assertLess(elapsed_ms, 100.0)


if __name__ == "__main__":
    unittest.main()
