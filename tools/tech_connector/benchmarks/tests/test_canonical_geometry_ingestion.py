"""Canonical geometry authoring, DCC ingestion, dependency, and cook checks."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tech_connector.game_engine.assets import AssetDatabase, CanonicalGeometryService, SourceAssetService, builtin_asset_type_registry
from tech_connector.game_engine.authoring.tc_mesh_modeling_service import MeshTopology


class CanonicalGeometryIngestionTests(unittest.TestCase):
    def test_registry_exposes_geometry_authoring_types(self) -> None:
        registry = builtin_asset_type_registry()
        self.assertEqual(len(registry.all()), 265)
        for type_id in (
            "tc.editable_mesh", "tc.curve", "tc.nurbs_surface", "tc.morph_target_set",
            "tc.vertex_attribute_set", "tc.uv_layout", "tc.mesh_lod_set", "tc.instancer_set",
            "tc.mesh_deformer_stack",
            "tc.mesh_collection", "tc.subdivision_surface", "tc.point_cloud", "tc.volume_geometry",
            "tc.heightfield", "tc.cad_model", "tc.photogrammetry_source", "tc.sculpt_layer_stack",
            "tc.procedural_modeling_graph",
        ):
            descriptor = registry.require(type_id)
            self.assertEqual(descriptor.family, "Geometry")
            self.assertTrue(descriptor.creatable)

    def test_dcc_geometry_becomes_linked_editable_assets_and_cooks_deterministically(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source_file = root / "Character.ma"
            source_file.write_text("//Maya ASCII geometry fixture\n", encoding="utf-8")
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            source = SourceAssetService(root, database).ingest(source_file)
            service = CanonicalGeometryService(root, database)
            document = {
                "meshes": [{
                    "source_id": "maya:bodyShape", "name": "Body",
                    "vertices": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
                    "faces": [[0, 1, 2, 3]],
                    "uv_sets": [{"name": "map1", "coordinates": [[0, 0], [1, 0], [1, 1], [0, 1]], "face_vertex_indices": [0, 1, 2, 3]}],
                    "attributes": [{"name": "color", "domain": "point", "data_type": "float4", "values": [[1, 1, 1, 1]] * 4}],
                    "morph_targets": [{"name": "Smile", "deltas": [{"index": 2, "position_delta": [0, 0.1, 0]}]}],
                    "deformers": [{"type": "blend_shape", "enabled": True}, {"type": "maya_custom_wrap", "enabled": True}],
                    "lods": [{"screen_size": 1.0, "reduction": 0.0}, {"screen_size": 0.35, "reduction": 0.5}],
                }],
                "curves": [{"source_id": "maya:path1", "name": "Path", "basis": "bezier", "degree": 1, "form": "open", "control_points": [[0, 0, 0, 1], [2, 0, 0, 1]]}],
                "surfaces": [{"source_id": "maya:patch1", "name": "Patch", "u_degree": 1, "v_degree": 1, "u_count": 2, "v_count": 2, "control_points": [[0, 0, 0, 1], [1, 0, 0, 1], [0, 1, 0, 1], [1, 1, 0, 1]]}],
                "instancers": [{"source_id": "maya:scatter1", "name": "Scatter", "prototypes": ["maya:bodyShape"], "instances": [{"prototype_index": 0, "transform": {"translation": [0, 0, 0]}}]}],
            }
            receipt = service.ingest_dcc_geometry(source.asset_id, document)
            self.assertEqual(len(receipt.asset_ids), 9)
            self.assertIn("maya:bodyShape", receipt.source_to_asset)
            self.assertTrue(any("maya_custom_wrap" in warning for warning in receipt.warnings))

            mesh_id = receipt.source_to_asset["maya:bodyShape"]
            mesh = service.properties(mesh_id)
            self.assertEqual(len(mesh["topology"]["vertices"]), 4)
            for key in ("uv_layout_asset_id", "attribute_set_asset_id", "morph_target_set_asset_id", "deformer_stack_asset_id", "lod_set_asset_id"):
                self.assertTrue(mesh[key])
            dependency_ids = {asset_id for asset_id, _kind in database.dependency_edges(mesh_id)}
            self.assertIn(source.asset_id, dependency_ids)
            self.assertTrue({mesh[key] for key in ("uv_layout_asset_id", "attribute_set_asset_id", "morph_target_set_asset_id", "deformer_stack_asset_id", "lod_set_asset_id")}.issubset(dependency_ids))

            topology = MeshTopology.from_data(mesh["topology"]["vertices"], mesh["topology"]["faces"])
            service.replace_mesh_topology(mesh_id, topology, operation="modeling.noop_fixture")
            self.assertEqual(service.properties(mesh_id)["history"][-1]["operation"], "modeling.noop_fixture")

            first = service.cook(mesh_id)
            second = service.cook(mesh_id)
            self.assertEqual(first.content_hash, second.content_hash)
            payload = json.loads(first.path.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema"], "tech_connector.canonical_geometry_runtime.v1")

    def test_invalid_curve_is_rejected_before_asset_creation(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = CanonicalGeometryService(root, database)
            with self.assertRaisesRegex(ValueError, "degree"):
                service.create("tc.curve", "Broken", properties={"degree": 3, "control_points": [[0, 0, 0, 1]]})

    def test_specialist_geometry_graph_and_collection_cook(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            service = CanonicalGeometryService(root, database)
            graph = service.create("tc.procedural_modeling_graph", "Generator")
            collection = service.create("tc.mesh_collection", "GeneratedSet", properties={"mesh_asset_ids": [graph.asset_id]})
            self.assertIn((graph.asset_id, "mesh"), database.dependency_edges(collection.asset_id))
            first, second = service.cook(collection.asset_id), service.cook(collection.asset_id)
            self.assertEqual(first.content_hash, second.content_hash)


if __name__ == "__main__":
    unittest.main()
