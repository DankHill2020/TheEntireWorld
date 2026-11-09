"""UI/2D products are reusable, accessible, previewable, and deterministic."""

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
from tech_connector.game_engine.assets.ui_2d_asset_service import UI_2D_ASSET_TYPES, UI2DAssetService
from tech_connector.ui.game_engine.asset_editor_workspace import EDITOR_PAGES


class UI2DFoundationAssetTests(unittest.TestCase):
    def test_complete_wave_has_schema_editor_api_and_ux(self) -> None:
        with TemporaryDirectory() as directory:
            api = TCEditorAPI(Path(directory)); registry = builtin_asset_type_registry()
            self.assertEqual(len(registry.all()), 265)
            self.assertEqual(len(registry.all(family="UI")), 19)
            self.assertEqual(len(UI_2D_ASSET_TYPES), 17)
            for index, type_id in enumerate(sorted(UI_2D_ASSET_TYPES)):
                self.assertTrue(asset_property_schema(type_id), type_id)
                self.assertIn(type_id, EDITOR_PAGES)
                self.assertEqual(api.create_ui_2d_asset(type_id, f"UIProduct{index}").type_id, type_id)
            self.assertIn("preview_ui_2d_asset", api.capability_contract()["ui_2d_asset_operations"])

    def test_theme_dependencies_and_deterministic_production_cook(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = UI2DAssetService(root, database)
            style = service.create("tc.ui_style", "PrimaryButton", properties={"selector": "button.primary", "properties": {"color": "#ffffff"}})
            theme = service.create("tc.ui_theme", "MainTheme", properties={"tokens": {"color.primary": "#40bfff"}, "style_asset_ids": [style.asset_id]})
            self.assertFalse([item for item in service.validate(theme.asset_id) if item.severity == "error"])
            self.assertIn((style.asset_id, "style"), database.dependency_edges(theme.asset_id))
            first, second = service.cook(theme.asset_id), service.cook(theme.asset_id)
            self.assertEqual(first.content_hash, second.content_hash)
            manifest = AssetProductionService(root, database).cook_manifest([theme.asset_id])
            payload = json.loads(manifest.artifact.path.read_text(encoding="utf-8"))
            self.assertIn("ui_2d_runtime", {row["kind"] for row in payload["assets"][0]["derived_outputs"]})

    def test_localization_animation_and_accessibility_previews(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = UI2DAssetService(root, database)
            table = service.create("tc.localization_table", "Strings", properties={"source_locale": "en", "locales": ["en", "es"], "entries": {"play": {"en": "Play", "es": "Jugar"}}})
            self.assertEqual(service.preview(table.asset_id, context={"key": "play", "locale": "es"})["text"], "Jugar")
            animation = service.create("tc.sprite_animation", "Pulse", properties={"frames": [{"sprite": "a", "duration": 0.1}, {"sprite": "b", "duration": 0.2}], "frames_per_second": 12.0})
            self.assertEqual(service.preview(animation.asset_id, context={"time": 0.15})["frame_index"], 1)
            accessibility = service.create("tc.accessibility_profile", "DefaultAccess")
            self.assertGreaterEqual(service.preview(accessibility.asset_id)["audit"]["contrast_ratio"], 4.5)

    def test_hot_edit_skips_dependency_closure(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = UI2DAssetService(root, database)
            asset = service.create("tc.accessibility_profile", "FastAccess")
            original = database.dependency_closure
            database.dependency_closure = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("closure during hot edit"))
            started = time.perf_counter(); service.update(asset.asset_id, {"text_scale": 1.25})
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            database.dependency_closure = original
            self.assertLess(elapsed_ms, 100.0)


if __name__ == "__main__":
    unittest.main()
