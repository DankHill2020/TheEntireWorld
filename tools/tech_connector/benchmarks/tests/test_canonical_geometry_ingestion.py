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
        self.assertEqual(len(registry.all()), 267)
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


    def test_round_trip_rehydrates_edited_children_and_preserves_untranslated_data(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            db = AssetDatabase(root / "assets.sqlite3")
            source_path = root / "props.obj"
            source_path.write_text("# test", encoding="utf8")
            source = SourceAssetService(root, db).ingest(source_path)
            service = CanonicalGeometryService(root, db)
            item = {
                "source_id": "mesh:1", "name": "Plate",
                "vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "faces": [[0, 1, 2]],
                "uv_sets": [{"name": "uv", "coordinates": [[0, 0], [1, 0], [0, 1]],
                             "face_vertex_indices": [0, 1, 2]}],
                "units": "cm", "host_data": {"driver": "source_only"},
                "collision": {"mode": "box"}, "material_asset_ids": ["unresolved"],
                "face_material_indices": [0],
            }
            receipt = service.ingest_dcc_geometry(source.asset_id, {"meshes": [item]})
            self.assertTrue(any("host_data" in w for w in receipt.warnings))
            mesh_id = receipt.source_to_asset["mesh:1"]
            uv_id = service.properties(mesh_id)["uv_layout_asset_id"]
            item["uv_sets"][0]["coordinates"][1] = [0.75, 0]
            service.update(uv_id, {"sets": item["uv_sets"]})
            service = CanonicalGeometryService(root, db)
            result = service.export_mesh_document([mesh_id])
            self.assertTrue(any("unresolved" in w for w in result["warnings"]))
            for key, value in item.items():
                self.assertEqual(result["meshes"][0][key], value)
            second = service.ingest_dcc_geometry(source.asset_id, result, folder="Assets/Other")
            self.assertEqual(service.export_mesh_document([second.source_to_asset["mesh:1"]]), result)

    def test_preflight_rejects_bad_corner_maps_and_duplicate_ids_before_any_writes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            db = AssetDatabase(root / "assets.sqlite3")
            source_path = root / "assembly.obj"
            source_path.write_text("# test", encoding="utf8")
            source = SourceAssetService(root, db).ingest(source_path)
            service = CanonicalGeometryService(root, db)
            item = {"source_id": "panel", "name": "Panel", "faces": [[0, 1, 2]],
                    "vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0]]}
            for bad in (item, dict(item, source_id="b", uv_sets=[{
                "name": "uv", "coordinates": [[0, 1]], "face_vertex_indices": [0, 0, 8]
            }]), dict(item, source_id="c", face_material_indices=[3])):
                with self.assertRaises(ValueError):
                    service.ingest_dcc_geometry(source.asset_id, {"meshes": [item, bad]})
                self.assertFalse(list(root.rglob("*.editmesh.tcasset")))
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                service.ingest_dcc_geometry(source.asset_id, {
                    "meshes": [item], "curves": [{"source_id": "panel", "degree": 1,
                                                   "control_points": [[0, 0, 0], [1, 0, 0]]}]
                })
            self.assertFalse(list(root.rglob("*.editmesh.tcasset")))


    def test_packed_uv_graph_preserves_material_slots_and_corner_data_through_round_trip(self):
        from tech_connector.game_engine.authoring.procedural_generation_service import ProceduralPayload
        from tech_connector.game_engine.authoring.procedural_geometry_advanced_service import evaluate_advanced_geometry_node
        from tech_connector.game_engine.authoring.procedural_mesh_service import create_cube_mesh, mesh_to_data

        with TemporaryDirectory() as directory:
            root = Path(directory)
            db = AssetDatabase(root / "assets.sqlite3")
            source_path = root / "part.obj"
            source_path.write_text("# test", encoding="utf8")
            source = SourceAssetService(root, db).ingest(source_path)
            service = CanonicalGeometryService(root, db)
            box = mesh_to_data(create_cube_mesh((2, 6, 8)))
            box["face_material_indices"] = [0, 0, 1, 1, 0, 1]
            box["material_asset_ids"] = ["a", "b"]
            value = evaluate_advanced_geometry_node(
                "mesh_generate_uv", "project", {"projection": "packed", "padding": 0.05},
                [ProceduralPayload(meshes={"box": box})]
            ).meshes["box"]
            uv = value["uv_sets"][0]
            self.assertEqual(len(uv["coordinates"]), 24)
            self.assertEqual(uv["face_vertex_indices"], list(range(24)))
            self.assertTrue(all(0 < min(pt) <= max(pt) < 1 for pt in uv["coordinates"]))
            cells = {(int(u * 3), int(v * 3)) for u, v in uv["coordinates"]}
            self.assertEqual(len(cells), 6)
            self.assertNotIn("uv_sets", box)
            receipt = service.ingest_dcc_geometry(source.asset_id, {"meshes": [value]})
            exported = service.export_mesh_document([receipt.asset_ids[0]])["meshes"][0]
            self.assertEqual(exported["uv_sets"], [uv])
            self.assertEqual(exported["face_material_indices"], box["face_material_indices"])
            self.assertEqual(exported["attributes"][0]["domain"], "corner")
            self.assertEqual(exported["attributes"][0]["values"], uv["coordinates"])
            self.assertEqual(value["vertices"], box["vertices"])


if __name__ == "__main__":
    unittest.main()
