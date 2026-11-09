"""Media production products are reusable, calibrated, and deterministically cooked."""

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
from tech_connector.game_engine.assets.media_production_asset_service import MEDIA_PRODUCTION_TYPES, MediaProductionAssetService
from tech_connector.ui.game_engine.asset_editor_workspace import EDITOR_PAGES


class MediaProductionFoundationAssetTests(unittest.TestCase):
    def test_complete_wave_has_schema_editor_api_and_ux(self) -> None:
        with TemporaryDirectory() as directory:
            api = TCEditorAPI(Path(directory)); registry = builtin_asset_type_registry()
            self.assertEqual(len(registry.all()), 265)
            self.assertEqual(len(registry.all(family="Media")), 11)
            self.assertEqual(len(MEDIA_PRODUCTION_TYPES), 10)
            for index, type_id in enumerate(sorted(MEDIA_PRODUCTION_TYPES)):
                self.assertTrue(asset_property_schema(type_id), type_id)
                self.assertIn(type_id, EDITOR_PAGES)
                self.assertEqual(api.create_media_production_asset(type_id, f"MediaProduct{index}").type_id, type_id)
            self.assertIn("preview_media_production_asset", api.capability_contract()["media_production_operations"])

    def test_proxy_dependencies_and_deterministic_production_cook(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = MediaProductionAssetService(root, database)
            source = service.create("tc.media_source", "Master", properties={"uri": "media/master.mov", "frame_rate": [24, 1]})
            proxy = service.create("tc.media_proxy_set", "MasterProxies", properties={"source_asset_id": source.asset_id, "proxies": [{"tier": "preview", "uri": "media/proxy.mp4"}]})
            self.assertFalse([item for item in service.validate(proxy.asset_id) if item.severity == "error"])
            self.assertIn((source.asset_id, "source"), database.dependency_edges(proxy.asset_id))
            first, second = service.cook(proxy.asset_id), service.cook(proxy.asset_id)
            self.assertEqual(first.content_hash, second.content_hash)
            self.assertFalse(json.loads(first.path.read_text(encoding="utf-8"))["native_backend_qualified"])
            manifest = AssetProductionService(root, database).cook_manifest([proxy.asset_id])
            payload = json.loads(manifest.artifact.path.read_text(encoding="utf-8"))
            self.assertIn("media_production_runtime", {row["kind"] for row in payload["assets"][0]["derived_outputs"]})

    def test_caption_sequence_lens_and_color_previews(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = MediaProductionAssetService(root, database)
            captions = service.create("tc.subtitle_track", "English", properties={"cues": [{"start": 0.0, "end": 2.0, "text": "Hello"}]})
            self.assertEqual(service.preview(captions.asset_id, context={"time": 1.0})["cues"][0]["text"], "Hello")
            sequence = service.create("tc.image_sequence", "Frames", properties={"pattern": "shot.%04d.exr", "first_frame": 1001, "last_frame": 1010, "frame_rate": [24, 1]})
            self.assertEqual(service.preview(sequence.asset_id, context={"time": 0.125})["frame"], 1004)
            lens = service.create("tc.lens_distortion_profile", "Lens", properties={"coefficients": {"k1": 0.1}})
            self.assertNotEqual(service.preview(lens.asset_id, context={"point": [1.0, 1.0]})["point"], [1.0, 1.0])
            color = service.create("tc.color_transform", "Identity")
            self.assertEqual(service.preview(color.asset_id, context={"rgb": [0.1, 0.2, 0.3]})["rgb"], [0.1, 0.2, 0.3])

    def test_hot_edit_skips_dependency_closure(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = MediaProductionAssetService(root, database)
            asset = service.create("tc.capture_profile", "FastCapture")
            original = database.dependency_closure
            database.dependency_closure = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("closure during hot edit"))
            started = time.perf_counter(); service.update(asset.asset_id, {"codec": "prores"})
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            database.dependency_closure = original
            self.assertLess(elapsed_ms, 100.0)


if __name__ == "__main__":
    unittest.main()
