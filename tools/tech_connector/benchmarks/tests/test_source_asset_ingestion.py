"""First-class DCC source ownership and deterministic derivation checks."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tech_connector.game_engine.assets import (
    AssetDatabase, AssetOperationsService, SourceAssetService, builtin_asset_type_registry,
    infer_source_provider, infer_source_type,
)


class SourceAssetIngestionTests(unittest.TestCase):
    def test_registry_adds_source_assets_without_stealing_ambiguous_mesh_formats(self) -> None:
        registry = builtin_asset_type_registry()
        self.assertEqual(len(registry.all()), 265)
        self.assertEqual(registry.require("tc.dcc_scene").family, "Source")
        self.assertEqual(registry.infer("character.ma").type_id, "tc.dcc_scene")
        self.assertEqual(registry.infer("character.fbx").type_id, "tc.static_mesh")
        self.assertEqual(infer_source_type("simulation.abc"), "tc.geometry_cache")
        self.assertEqual(infer_source_type("explosion.vdb"), "tc.volume_cache")
        self.assertEqual(infer_source_provider("character.blend"), "blender")
        self.assertEqual(infer_source_type("lookdev.mtlx"), "tc.material_exchange_package")

    def test_variant_and_publish_packages_preserve_dependency_intent(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            scene = root / "Hero.ma"
            scene.write_text("// Maya source\n", encoding="utf-8")
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = SourceAssetService(root, database)
            source = service.ingest(scene)
            variant = service.create_variant_set(
                "HeroLooks", source.asset_id,
                [{"name": "default", "asset_id": source.asset_id}, {"name": "night", "overrides": {"exposure": -1}}],
            )
            publish = service.create_publish_package("HeroPublish", [variant.asset_id])
            self.assertFalse(service.validate(variant.asset_id))
            self.assertFalse(service.validate(publish.asset_id))
            self.assertIn((source.asset_id, "variant_source"), database.dependency_edges(variant.asset_id))
            self.assertIn((variant.asset_id, "publish_root"), database.dependency_edges(publish.asset_id))
            self.assertEqual(service.cook_manifest(publish.asset_id).path.suffix, ".tcsource")

    def test_dcc_scene_ingest_reference_refresh_and_manifest_are_deterministic(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            incoming = root / "Incoming"
            incoming.mkdir()
            scene = incoming / "Hero.ma"
            scene.write_text("//Maya ASCII 2026 scene\ncreateNode transform -n \"root\";\n", encoding="utf-8")
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = SourceAssetService(root, database)

            progress: list[tuple[int, int]] = []
            receipt = service.ingest(scene, progress_callback=lambda copied, total: progress.append((copied, total)))
            self.assertEqual(receipt.type_id, "tc.dcc_scene")
            self.assertEqual(receipt.provider, "maya")
            self.assertTrue(Path(receipt.managed_source_path).is_file())
            self.assertTrue(Path(receipt.wrapper_path).is_file())
            self.assertEqual(progress[-1][0], progress[-1][1])

            properties = service.properties(receipt.asset_id)
            self.assertEqual(properties["source_hash"], receipt.source_hash)
            self.assertEqual(properties["provider"], "maya")
            self.assertFalse(service.validate(receipt.asset_id, deep_hash=True))

            reference = service.create_reference("HeroReference", receipt.asset_id, namespace="hero")
            self.assertEqual(database.dependency_edges(reference.asset_id), ((receipt.asset_id, "source_reference"),))

            manifest = service.create_dependency_manifest("HeroPublish", [reference.asset_id])
            manifest_properties = service.properties(manifest.asset_id)
            manifest_ids = {row["asset_id"] for row in manifest_properties["entries"]}
            self.assertEqual(manifest_ids, {receipt.asset_id, reference.asset_id})

            first = service.cook_manifest(manifest.asset_id)
            first_payload = first.path.read_bytes()
            second = service.cook_manifest(manifest.asset_id)
            self.assertEqual(first.content_hash, second.content_hash)
            self.assertEqual(first_payload, second.path.read_bytes())
            decoded = json.loads(first_payload.decode("utf-8"))
            self.assertEqual(decoded["schema"], "tech_connector.source_manifest.v1")

            managed = Path(receipt.managed_source_path)
            managed.write_text(managed.read_text(encoding="utf-8") + "// changed\n", encoding="utf-8")
            self.assertIn("source_changed", {issue.code for issue in service.validate(receipt.asset_id)})
            service.refresh_source(receipt.asset_id)
            self.assertFalse(service.validate(receipt.asset_id, deep_hash=True))

    def test_normal_import_api_routes_native_dcc_files_through_source_ownership(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            scene = root / "Incoming.blend"
            scene.write_bytes(b"BLENDER-v000-source")
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            receipt = AssetOperationsService(root, database).import_asset(
                scene, folder="Assets/Imported", conflict_policy="rename",
            )
            self.assertEqual(receipt.operation, "ingest_source")
            record = database.asset(receipt.asset_id)
            self.assertIsNotNone(record)
            self.assertEqual(record.asset_type, "tc.dcc_scene")
            properties = SourceAssetService(root, database).properties(receipt.asset_id)
            self.assertEqual(properties["provider"], "blender")
            self.assertTrue((root / properties["managed_source_path"]).is_file())


if __name__ == "__main__":
    unittest.main()
