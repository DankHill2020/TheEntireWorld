"""Real project conversion coverage and loss-preservation tests."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.engine_asset_conversion_service import SCHEMA


class EngineAssetConversionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.api=TCEditorAPI(self.root)
    def tearDown(self):self.temp.cleanup()
    def batch(self,provider,sections):return {"schema":SCHEMA,"provider":provider,"sections":sections}

    def test_coverage_accounts_for_every_registered_asset_type(self):
        for provider in ("unreal","unity","godot","custom"):
            result=self.api.engine_conversion_coverage(provider)
            self.assertEqual({d.type_id for d in self.api.registry.all()},{r["type_id"] for r in result["asset_types"]})
            self.assertFalse(result["all_types_convertible"])
            self.assertTrue(result["adapter_required"])
            self.assertTrue(all(not r["runtime_verified"] for r in result["asset_types"]))

    def test_unreal_mixed_sections_create_actual_tc_assets_and_archive_unknowns(self):
        sections=[{"id":"anim","domain":"animation","payload":{"animation_sequences":[{"name":"Walk","object_path":"/Game/Walk","duration":1.2}]}},
                  {"id":"audio","domain":"audio","payload":{"submixes":[{"name":"Master","object_path":"/Game/Master"}]}},
                  {"id":"data","domain":"data","payload":{"data_assets":[{"name":"Weapon","object_path":"/Game/Weapon","values":{"damage":23}}]}},
                  {"id":"fx","domain":"effects","payload":{"niagara_systems":[{"name":"Smoke","emitters":[]}]}},
                  {"id":"plugin","domain":"plugin","payload":{"custom_bytecode":[1,2,3]}}]
        document=self.batch("unreal",sections);result=self.api.convert_engine_asset_batch(document)
        self.assertEqual(document,json.loads(Path(result["source_archive"]).read_text(encoding="utf-8")))
        self.assertEqual("adapter_required",result["sections"][-1]["status"])
        for row in result["sections"][:4]:
            self.assertTrue(row["asset_ids"],row)
            for asset_id in row["asset_ids"]:self.assertTrue(self.api.database.asset(asset_id).source_path.is_file())
        self.assertFalse(result["standalone_runtime_ready"])
        types={r.asset_type for r in self.api.database.list_assets()}
        self.assertTrue({"tc.animation_clip","tc.audio_mixer","tc.data","tc.effect_system"}.issubset(types))

    def test_unity_animation_audio_and_data_use_official_translators(self):
        result=self.api.convert_engine_asset_batch(self.batch("unity",[
            {"domain":"animation","payload":{"animation_clips":[{"name":"Idle","guid":"clip","length":2}]}},
            {"domain":"audio","payload":{"audio_mixers":[{"name":"Music","guid":"mix"}]}},
            {"domain":"data","payload":{"scriptable_objects":[{"name":"Stats","guid":"stats","fields":{"health":100}}]}}]))
        self.assertTrue(all(r["asset_ids"] for r in result["sections"]))
        self.assertTrue(all(r["source_to_asset"] for r in result["sections"]))

    def test_godot_custom_resource_is_preserved_without_fake_conversion(self):
        document=self.batch("godot",[{"domain":"animation","payload":{"resource_type":"AnimationTree","unknown":{"script":"res://custom.gd"}}}])
        result=self.api.convert_engine_asset_batch(document)
        self.assertEqual("adapter_required",result["sections"][0]["status"])
        self.assertEqual([],result["sections"][0]["asset_ids"])
        self.assertEqual(document,json.loads(Path(result["source_archive"]).read_text(encoding="utf-8")))

    def test_empty_or_unrecognized_payload_is_not_reported_as_converted(self):
        result=self.api.convert_engine_asset_batch(self.batch("unity",[{"domain":"animation","payload":{"brand_new_kind":[{"name":"Unknown"}]}}]))
        self.assertEqual("no_output",result["sections"][0]["status"])

    def test_invalid_batch_and_path_escape_write_nothing(self):
        for document in ({},self.batch("unreal",[{"payload":[]}]),self.batch("unreal",[{"id":"same","payload":{}},{"id":"same","payload":{}}])):
            with self.assertRaises(ValueError):self.api.convert_engine_asset_batch(document)
        with self.assertRaises(ValueError):self.api.convert_engine_asset_batch(self.batch("unreal",[]),folder="../outside")
        self.assertFalse((self.root/"Assets").exists())

    def test_animation_only_conversion_retains_unsupported_raw_payload(self):
        document={"schema":"tech_connector.animation_interchange.v1","provider":"unity","assets":[{"source_id":"opaque","type_id":"unity.custom_animation","properties":{"bytes":[9,8,7]}}]}
        result=self.api.animation.import_interchange(document).to_dict()
        self.assertEqual([],result["asset_ids"])
        self.assertEqual(document,json.loads(Path(result["source_archive"]).read_text(encoding="utf-8")))
        self.assertEqual("unsupported_asset_type",result["diagnostics"][0]["code"])

    def test_failure_keeps_archive_and_partial_asset_receipts(self):
        def fail(service,payload,folder):
            service.operations.create_asset("tc.animation_clip","Partial",folder=folder)
            raise RuntimeError("Deliberate adapter failure")
        document=self.batch("unreal",[{"domain":"animation","payload":{}}])
        with patch("tech_connector.game_engine.assets.animation_asset_service.AnimationAssetService.convert_unreal",fail):
            result=self.api.convert_engine_asset_batch(document)
        self.assertEqual("failed",result["sections"][0]["status"])
        self.assertEqual(1,len(result["sections"][0]["asset_ids"]))
        self.assertTrue(Path(result["source_archive"]).is_file())
        self.assertTrue(Path(result["source_archive"]).with_name("report.json").is_file())

    def test_repeated_imports_do_not_overwrite_source_or_assets(self):
        document=self.batch("unity",[{"domain":"data","payload":{"scriptable_objects":[{"name":"Stats","fields":{"health":100}}]}}])
        first=self.api.convert_engine_asset_batch(document);second=self.api.convert_engine_asset_batch(document)
        self.assertNotEqual(first["source_archive"],second["source_archive"])
        self.assertTrue(set(first["sections"][0]["asset_ids"]).isdisjoint(second["sections"][0]["asset_ids"]))

    def test_cinematics_convert_with_existing_sequence_translators(self):
        for provider,key,values in (("unreal","level_sequences",{"name":"Intro","playback_end":144,"display_rate":24}),
                                     ("unity","timelines",{"name":"Intro","duration":6,"frame_rate":24})):
            result=self.api.convert_engine_asset_batch(self.batch(provider,[{"domain":"cinematics","payload":{key:[values]}}]))
            section=result["sections"][0]
            self.assertEqual("needs_review",section["status"])
            record=self.api.database.asset(section["asset_ids"][0]);self.assertEqual("tc.level_sequence",record.asset_type)
            properties=json.loads(record.source_path.read_text(encoding="utf-8"))["properties"]
            self.assertEqual(144,properties["playback_range"]["end"])
