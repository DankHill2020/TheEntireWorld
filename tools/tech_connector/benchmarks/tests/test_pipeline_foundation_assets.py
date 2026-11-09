"""Build/pipeline assets remain deterministic, dependency-aware, and API-complete."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tech_connector.game_engine.assets import AssetDatabase, PIPELINE_ASSET_TYPES, PipelineAssetService, TCEditorAPI


class PipelineFoundationAssetTests(unittest.TestCase):
    def test_every_pipeline_type_has_defaults_and_an_editor_api_path(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = PipelineAssetService(root, database)
            required_overrides = {
                "tc.asset_bundle": {"root_asset_ids": []},
                "tc.cook_manifest": {"root_asset_ids": []},
                "tc.packaging_manifest": {"cook_manifest_asset_id": ""},
            }
            for index, type_id in enumerate(sorted(PIPELINE_ASSET_TYPES)):
                receipt = service.create(type_id, f"Pipeline{index}", properties=required_overrides.get(type_id))
                self.assertEqual(database.asset(receipt.asset_id).asset_type, type_id)
                self.assertTrue(service.properties(receipt.asset_id))
            contract = TCEditorAPI(root, database=database).capability_contract()
            self.assertIn("create_pipeline_asset", contract["pipeline_operations"])
            self.assertIn("ingest_source_asset", contract["source_operations"])

    def test_dependency_closed_pipeline_cook_is_deterministic(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = PipelineAssetService(root, database)
            budget = service.create("tc.performance_budget", "DesktopBudget")
            bundle = service.create("tc.asset_bundle", "Core", properties={"root_asset_ids": [budget.asset_id]})
            cook = service.create("tc.cook_manifest", "DesktopCook", properties={"root_asset_ids": [bundle.asset_id]})
            self.assertFalse(service.validate(cook.asset_id))
            self.assertEqual(database.dependency_edges(cook.asset_id), ((bundle.asset_id, "pipeline_root"),))
            first = service.cook(cook.asset_id, platform="windows", quality="high")
            second = service.cook(cook.asset_id, platform="windows", quality="high")
            self.assertEqual(first.content_hash, second.content_hash)
            payload = json.loads(first.path.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema"], "tech_connector.pipeline_manifest.v1")
            self.assertEqual(payload["dependency_closure"], list(database.dependency_closure((cook.asset_id,))))

    def test_invalid_required_fields_explain_the_next_action(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = PipelineAssetService(root, database)
            patch = service.create("tc.patch_definition", "EmptyPatch", properties={"base_version": "", "target_version": ""})
            issues = service.validate(patch.asset_id)
            self.assertEqual({item.subject for item in issues}, {"base_version", "target_version"})
            with self.assertRaisesRegex(ValueError, "base_version is required"):
                service.cook(patch.asset_id)

    def test_property_edit_stays_off_the_dependency_closure_path(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            api = TCEditorAPI(root, database=database)
            receipt = api.create_pipeline_asset("tc.quality_profile", "DemoQuality")
            with patch.object(database, "dependency_closure", side_effect=AssertionError("closure belongs to cook")):
                updated = api.update_pipeline_asset(receipt.asset_id, {"rendering": {"shadow_quality": 2}})
            self.assertEqual(updated["rendering"]["shadow_quality"], 2)
            self.assertFalse(api.validate_pipeline_asset(receipt.asset_id))
            self.assertEqual(api.cook_pipeline_asset(receipt.asset_id).path.suffix, ".tcpipeline")


if __name__ == "__main__":
    unittest.main()
