"""Character conversion through the official project API with real source files."""
import json
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.character_asset_service import compile_skeleton_payload,compile_skin_binding_payload


def fixture():
    return {"schema":"tech_connector.character_export.v1","coordinate_system":"tc","characters":[{"source_id":"hero","name":"Hero","bones":[{"name":"root","parent_index":-1,"reference_pose":{"translation":[0,0,0]}},{"name":"hips","parent_index":0,"reference_pose":{"translation":[0,1,0]}}],"vertices":[[0,0,0],[1,0,0],[0,1,0]],"triangles":[[0,1,2]],"vertex_weights":[{"vertex_index":0,"weights":{"root":1}},{"vertex_index":1,"weights":{"root":.25,"hips":.75}},{"vertex_index":2,"weights":{"hips":1}}],"inverse_bind_matrices":{"root":[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]},"unknown_plugin":{"custom":7}}]}


class CharacterConversionTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.api=TCEditorAPI(self.root)
    def tearDown(self):self.temp.cleanup()
    def convert(self,payload,provider="unreal"):
        return self.api.convert_engine_asset_batch({"schema":"tech_connector.engine_asset_batch.v1","provider":provider,"sections":[{"domain":"characters","payload":payload}]})
    def test_both_providers_create_linked_assets_and_preserve_weights(self):
        for provider in ["unreal","unity"]:
            document=fixture();before=deepcopy(document);result=self.convert(document,provider);section=result["sections"][0]
            self.assertEqual("needs_review",section["status"]);self.assertEqual(3,len(section["asset_ids"]))
            records={self.api.database.asset(i).asset_type:self.api.database.asset(i) for i in section["asset_ids"]}
            skeleton=self.api.properties(records["tc.skeleton"].asset_id);mesh=self.api.properties(records["tc.skeletal_mesh"].asset_id);skin=self.api.properties(records["tc.skin_binding"].asset_id)
            self.assertEqual("root",skeleton["bones"][1]["parent"])
            self.assertEqual(document["characters"][0]["vertex_weights"],skin["vertex_weights"])
            self.assertEqual(records["tc.skeleton"].asset_id,skin["skeleton_id"])
            self.assertEqual(records["tc.skin_binding"].asset_id,mesh["skin_binding_id"])
            self.assertIn((records["tc.skin_binding"].asset_id,"skin_binding"),self.api.database.dependency_edges(records["tc.skeletal_mesh"].asset_id))
            self.assertEqual([records["tc.skeleton"].asset_id],list(self.api.database.dependencies(records["tc.skin_binding"].asset_id)))
            self.assertTrue(Path(mesh["source_geometry"]).is_file())
            self.assertIn("f 1 2 3",Path(mesh["source_geometry"]).read_text())
            self.assertEqual(before,document)
            self.assertEqual(document,json.loads(Path(result["source_archive"]).read_text())["sections"][0]["payload"])
            cooked=json.loads(compile_skeleton_payload(skeleton));self.assertEqual(0,cooked["bones"][1]["parent_index"])
            self.assertTrue(compile_skin_binding_payload(skin))
            self.assertIn("inverse_bind_matrix",skin["influences"][0])
    def test_invalid_hierarchy_weights_and_geometry_create_no_assets(self):
        mutations=[lambda r:r["bones"][0].update(parent_index=1),lambda r:r["vertex_weights"].pop(),lambda r:r["triangles"].append([0,1,99]),lambda r:r["vertex_weights"][0].update(weights={"unknown":1}),lambda r:r["bones"][1].update(parent_index=99),lambda r:r["inverse_bind_matrices"].update(root=[1,2])]
        for mutate in mutations:
            payload=fixture();mutate(payload["characters"][0]);result=self.convert(payload)
            self.assertEqual("failed",result["sections"][0]["status"])
            self.assertEqual([],result["sections"][0]["asset_ids"])
            self.assertTrue(Path(result["source_archive"]).is_file())
    def test_unknown_coordinate_system_is_not_guessed(self):
        for coords in [None,"unreal_cm_z_up","unity"]:
            payload=fixture();payload["coordinate_system"]=coords;result=self.convert(payload)
            self.assertEqual("failed",result["sections"][0]["status"])
            self.assertEqual([],result["sections"][0]["asset_ids"])
    def test_character_ids_unique_and_preflight_covers_all_characters(self):
        payload=fixture();payload["characters"].append(deepcopy(payload["characters"][0]));result=self.convert(payload)
        self.assertEqual("failed",result["sections"][0]["status"]);self.assertEqual([],result["sections"][0]["asset_ids"])
        payload["characters"][1]["source_id"]="bad";payload["characters"][1]["triangles"]=[[0,1,999]];result=self.convert(payload)
        self.assertEqual([],result["sections"][0]["asset_ids"])
    def test_character_types_are_now_accounted_for_in_batch_coverage(self):
        rows={r["type_id"]:r for r in self.api.engine_conversion_coverage("unreal")["asset_types"]}
        for type_id in ["tc.skeleton","tc.skin_binding","tc.skeletal_mesh"]:
            self.assertEqual(["characters"],rows[type_id]["domains"]);self.assertFalse(rows[type_id]["runtime_verified"])

    def test_normals_uvs_and_vertex_order_survive_obj_export(self):
        payload=fixture();row=payload["characters"][0]
        row["normals"]=[[0,0,1]]*3;row["uv0"]=[[0,0],[1,0],[0,1]]
        result=self.convert(payload);section=result["sections"][0]
        mesh=next(self.api.database.asset(i) for i in section["asset_ids"] if self.api.database.asset(i).asset_type=="tc.skeletal_mesh")
        obj=Path(self.api.properties(mesh.asset_id)["source_geometry"]).read_text()
        self.assertIn("f 1/1/1 2/2/2 3/3/3",obj)
        self.assertEqual(3,len([line for line in obj.splitlines() if line.startswith("vt ")]))
        self.assertEqual(3,len([line for line in obj.splitlines() if line.startswith("vn ")]))

    def test_vertex_channel_mismatch_is_rejected_before_assets_exist(self):
        payload=fixture();payload["characters"][0]["uv0"]=[[0,0]]
        result=self.convert(payload)
        self.assertEqual("failed",result["sections"][0]["status"])
        self.assertEqual([],result["sections"][0]["asset_ids"])
