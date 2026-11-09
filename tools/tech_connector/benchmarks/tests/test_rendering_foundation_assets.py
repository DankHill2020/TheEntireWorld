"""Rendering asset splits preserve editability, deterministic cooking, and API parity."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tech_connector.game_engine.assets import (
    AssetDatabase, AssetProductionService, MaterialService, RENDERING_ASSET_TYPES, RenderingAssetService, TCEditorAPI,
)


class RenderingFoundationAssetTests(unittest.TestCase):
    def test_all_rendering_types_have_schema_editor_and_api_creation(self) -> None:
        from tech_connector.game_engine.assets.asset_schema_service import asset_property_schema
        from tech_connector.ui.game_engine.asset_editor_workspace import EDITOR_PAGES

        with TemporaryDirectory() as directory:
            root = Path(directory)
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            api = TCEditorAPI(root, database=database)
            for index, type_id in enumerate(sorted(RENDERING_ASSET_TYPES)):
                self.assertTrue(asset_property_schema(type_id), type_id)
                self.assertIn(type_id, EDITOR_PAGES)
                receipt = api.create_rendering_asset(type_id, f"Rendering{index}")
                self.assertEqual(database.asset(receipt.asset_id).asset_type, type_id)
            self.assertIn("cook_rendering_asset", api.capability_contract()["rendering_operations"])

    def test_texture_dependencies_material_binding_and_cook_are_deterministic(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = RenderingAssetService(root, database)
            texture = service.create("tc.texture_2d", "Albedo", properties={"dimensions": [1024, 1024]})
            cube = service.create("tc.texture_cube", "Sky", properties={"source_asset_id": texture.asset_id})
            atlas = service.create("tc.texture_atlas", "UIAtlas", properties={"entries": [{"name": "albedo", "asset_id": texture.asset_id}]})
            self.assertFalse([item for item in service.validate(cube.asset_id) if item.severity == "error"])
            self.assertIn((texture.asset_id, "render_source"), database.dependency_edges(cube.asset_id))
            self.assertIn((texture.asset_id, "atlas_entry"), database.dependency_edges(atlas.asset_id))

            material_service = MaterialService(root, database)
            material = material_service.create_material("Hero")
            resolved = material_service.assign_texture(material.asset_id, "base_color", texture.asset_id)
            self.assertEqual(resolved.properties["texture_bindings"]["base_color"]["asset_id"], texture.asset_id)

            first = service.cook(cube.asset_id, platform="desktop", quality="high")
            second = service.cook(cube.asset_id, platform="desktop", quality="high")
            self.assertEqual(first.content_hash, second.content_hash)
            payload = json.loads(first.path.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema"], "tech_connector.rendering_runtime.v1")
            production = AssetProductionService(root, database).cook_manifest([cube.asset_id])
            manifest = json.loads(production.artifact.path.read_text(encoding="utf-8"))
            cube_row = next(row for row in manifest["assets"] if row["asset_id"] == cube.asset_id)
            self.assertIn("rendering_runtime", {row["kind"] for row in cube_row["derived_outputs"]})

    def test_validation_is_actionable_and_property_edits_do_not_walk_closure(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            api = TCEditorAPI(root, database=database)
            render_target = api.create_rendering_asset("tc.render_target", "SceneColor")
            with patch.object(database, "dependency_closure", side_effect=AssertionError("closure belongs to cook")):
                api.update_rendering_asset(render_target.asset_id, {"dimensions": [1280, 720]})
            self.assertFalse(api.validate_rendering_asset(render_target.asset_id))

            channel_pack = api.create_rendering_asset("tc.channel_pack", "ORM")
            issues = api.validate_rendering_asset(channel_pack.asset_id)
            self.assertEqual(issues[0]["subject"], "channels")
            self.assertIn("Assign R, G, B, or A", issues[0]["fix"])


if __name__ == "__main__":
    unittest.main()
