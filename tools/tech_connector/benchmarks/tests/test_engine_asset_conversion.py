"""Real project conversion coverage and loss-preservation tests."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.engine_asset_conversion_service import EngineAssetConversionService, SCHEMA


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
        state = self.inspector().inspect_conversion(Path(result["source_archive"]).parent.name)
        self.assertEqual(state["status"], "report_observed", state)
        self.assertEqual([r["asset_ids"] for r in state["recorded_sections"]],
                         [r["asset_ids"] for r in result["sections"]])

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

    def test_concurrent_creation_in_same_directory_is_never_claimed(self):
        peer = TCEditorAPI(self.root)
        for mode in ("success", "failure", "forged", "changed"):
            with self.subTest(mode=mode):
                observed = {}

                def convert(service, payload, *, folder):
                    other = peer.create_asset("tc.material", "Artist", folder=folder)
                    observed["peer"] = other.asset_id
                    if mode == "forged":
                        return {"asset_ids": [other.asset_id], "source_to_asset": {"one": other.asset_id}}
                    owned = service.operations.create_asset("tc.animation_clip", "Clip", folder=folder)
                    observed["own"] = owned.asset_id
                    if mode == "failure":
                        raise RuntimeError("interrupted translator")
                    if mode == "changed":
                        Path(owned.destination_path).write_bytes(b"other editor")
                    return {"asset_ids": [owned.asset_id], "source_to_asset": {"one": owned.asset_id}}

                document = self.batch("unreal", [{"domain": "animation", "payload": {}}])
                with self.api.database.track_registrations() as outer, patch(
                    "tech_connector.game_engine.assets.animation_asset_service.AnimationAssetService.convert_unreal",
                    convert,
                ):
                    report = self.api.convert_engine_asset_batch(document)
                section, = report["sections"]
                saved = Path(report["source_archive"]).with_name("report.json")
                self.assertEqual(json.loads(saved.read_bytes())["sections"], [section])
                self.assertNotIn(observed["peer"], outer)
                self.assertNotIn(observed["peer"], section["source_to_asset"].values())
                self.assertEqual(set(outer), {observed["own"]} if mode != "forged" else set())
                self.assertEqual(section["asset_ids"], [observed["own"]] if mode in ("success", "failure") else [])
                self.assertEqual(section["status"], {
                    "success": "converted_needs_validation", "failure": "failed",
                    "forged": "needs_review", "changed": "needs_review",
                }[mode])

    def test_report_never_overwrites_a_peer_or_confirms_a_replaced_archive(self):
        for target in ("source.json", "report.json"):
            with self.subTest(target=target):
                changes = []

                def replace(service, payload, *, folder):
                    path = folder.parent / target
                    other = path.with_name("peer.json")
                    other.write_bytes(b"peer report" if target == "report.json" else path.read_bytes())
                    other.replace(path)
                    changes.append((path, path.stat().st_ino, path.read_bytes()))
                    return {"asset_ids": []}

                with patch("tech_connector.game_engine.assets.animation_asset_service.AnimationAssetService.convert_unreal", replace):
                    with self.assertRaises(OSError):
                        self.api.convert_engine_asset_batch(self.batch("unreal", [{"domain": "animation", "payload": {}}]))
                (path, identity, data), = changes
                self.assertEqual((identity, data), (path.stat().st_ino, path.read_bytes()))
                if target == "source.json":
                    self.assertFalse(path.with_name("report.json").exists())

    def test_late_change_to_earlier_section_is_reported_before_return(self):
        paths = []

        def convert(service, payload, *, folder):
            if paths:
                paths[0].write_bytes(b"external changes")
            receipt = service.operations.create_asset("tc.animation_clip", "Clip", folder=folder)
            paths.append(Path(receipt.destination_path))
            return {"asset_ids": [receipt.asset_id], "source_to_asset": {"clip": receipt.asset_id}}

        with patch("tech_connector.game_engine.assets.animation_asset_service.AnimationAssetService.convert_unreal", convert):
            report = self.api.convert_engine_asset_batch(self.batch("unreal", [{"domain": "animation", "payload": {}}] * 2))
        first, second = report["sections"]
        self.assertEqual(first["status"], "needs_review")
        self.assertEqual(first["asset_ids"], [])
        self.assertEqual(first["source_to_asset"], {})
        self.assertEqual(paths[0].read_bytes(), b"external changes")
        self.assertEqual(second["status"], "converted_needs_validation")
        self.assertEqual(len(second["asset_ids"]), 1)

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
            state = self.inspector().inspect_conversion(Path(result["source_archive"]).parent.name)
            self.assertEqual(state["status"], "report_observed", state)
            self.assertEqual(state["recorded_sections"][0]["asset_ids"], section["asset_ids"])

    def interrupted_batch(self):
        source = self.batch("unreal", [
            {"id": key, "domain": "animation", "payload": {"animation_sequences": [
                {"name": "Idle", "object_path": "/Game/Idle", "duration": 1.5}]}}
            for key in ("one", "two")])
        original = EngineAssetConversionService._convert_section
        calls = []

        def stop(*args, **kwargs):
            result = original(*args, **kwargs)
            calls.append(result)
            raise InterruptedError("Lost the process after a returned section.")

        with self.api.database.track_registrations() as outer, patch.object(
            EngineAssetConversionService, "_convert_section", stop
        ), self.assertRaises(InterruptedError):
            self.api.convert_engine_asset_batch(source, folder="Assets/Imports")
        (changes, existing, data, failure), = calls
        self.assertIsNone(failure)
        self.assertFalse(existing)
        self.assertEqual(outer, changes)
        self.assertEqual(outer.created_sources, changes.created_sources)
        self.assertEqual(len(outer), 1)
        self.assertEqual(len(outer.created_sources), 1)
        archive = Path(data["source_archive"]).parents[2] / "source.json"
        self.assertEqual(json.loads(archive.read_bytes()), source)
        self.assertFalse(archive.with_name("report.json").exists())
        return archive.parent, next(iter(changes)), Path(data["source_archive"])

    def inspector(self):
        return EngineAssetConversionService(self.root, self.api.database)

    def inventory(self, run):
        log = self.root / ".tech_connector" / "engine_conversions" / run.name
        return {p: (p.stat().st_ino, p.read_bytes()) for directory in (run, log)
                for p in directory.rglob("*") if p.is_file()}

    def test_interrupted_batch_records_the_returned_section_and_never_replays(self):
        run, asset, loose = self.interrupted_batch()
        before = self.inventory(run)
        with patch.object(EngineAssetConversionService, "_convert_section", side_effect=AssertionError("replay")):
            for _ in range(2):
                fresh = TCEditorAPI(self.root)
                service = EngineAssetConversionService(self.root, fresh.database)
                state = service.inspect_conversion(run.name)
                self.assertEqual(service.inspect_pending_conversions(), [state])
                self.assertEqual(state["status"], "incomplete", state)
                self.assertEqual(state["unconfirmed_sections"], ["two"])
                self.assertEqual(state["recorded_sections"], [{"id": "one", "domain": "animation",
                                 "outcome": "returned", "asset_ids": [asset], "sources": [str(loose)]}])
                self.assertFalse(state["writes_dispatched"] or state["replay_authorized"])
                self.assertEqual(fresh.database.asset_ids(), (asset,))
                self.assertEqual(self.inventory(run), before)

    def test_interrupted_batch_rejects_changed_or_unattributed_work(self):
        for mode in ("archive", "sidecar", "asset", "loose", "untracked", "peer", "edges", "checkpoint", "gap", "report"):
            with self.subTest(mode=mode):
                run, key, loose = self.interrupted_batch()
                path = self.api.database.asset(key).source_path
                log = self.root / ".tech_connector" / "engine_conversions" / run.name
                if mode in ("archive", "asset", "loose", "sidecar"):
                    changed = {"archive": run / "source.json", "asset": path, "loose": loose,
                               "sidecar": path.with_name(path.name + ".tcmeta")}[mode]
                    other = run / "replacement"
                    other.write_bytes(changed.read_bytes())
                    other.replace(changed)
                elif mode == "untracked":
                    (run / "hand-authored.txt").write_bytes(b"outside the captured registrations")
                elif mode == "peer":
                    TCEditorAPI(self.root).create_asset("tc.material", "Artist", folder=run / "0")
                elif mode == "edges":
                    target = self.api.create_asset("tc.material", "External")
                    self.api.database.set_dependencies(key, [(target.asset_id, "hard")])
                elif mode == "checkpoint":
                    sorted(log.iterdir())[-1].write_bytes(b"{}")
                elif mode == "gap":
                    sorted(log.iterdir())[0].unlink()
                else:
                    (run / "report.json").write_bytes(b"unowned report")
                before = self.inventory(run)
                assets = self.api.database.list_assets()
                state = self.inspector().inspect_conversion(run.name)
                self.assertEqual(state["status"], "inspection_required", state)
                self.assertNotIn("recorded_sections", state)
                self.assertFalse(state["writes_dispatched"] or state["replay_authorized"])
                self.assertEqual(before, self.inventory(run))
                self.assertEqual(assets, self.api.database.list_assets())

    def test_mid_section_uncheckpointed_work_is_never_claimed(self):
        def stop(service, payload, *, folder):
            service.operations.create_asset("tc.animation_clip", "New", folder=folder)
            raise KeyboardInterrupt()

        document = self.batch("unity", [{"domain": "animation", "payload": {}}])
        with patch("tech_connector.game_engine.assets.animation_asset_service.AnimationAssetService.convert_unity", stop):
            with self.api.database.track_registrations() as outer, self.assertRaises(KeyboardInterrupt):
                self.api.convert_engine_asset_batch(document)
        self.assertEqual(len(outer), 1)
        run = self.api.database.asset(next(iter(outer))).source_path.parents[1]
        before = self.inventory(run)
        state = self.inspector().inspect_conversion(run.name)
        self.assertEqual(state["status"], "inspection_required", state)
        self.assertNotIn("recorded_sections", state)
        self.assertFalse(state["writes_dispatched"] or state["replay_authorized"])
        self.assertEqual(before, self.inventory(run))

    def test_sealed_partial_report_remains_partial(self):
        def fail(service, payload, *, folder):
            service.operations.create_asset("tc.animation_clip", "Unfinished", folder=folder)
            raise ValueError("Unsupported tail")

        document = self.batch("unity", [{"domain": "plugin", "payload": {}},
                                       {"domain": "animation", "payload": {}},
                                       {"domain": "audio", "payload": {}}])
        with patch("tech_connector.game_engine.assets.animation_asset_service.AnimationAssetService.convert_unity", fail):
            report = self.api.convert_engine_asset_batch(document)
        run = Path(report["source_archive"]).parent
        saved = self.inventory(run)
        self.assertEqual([r["status"] for r in report["sections"]], ["adapter_required", "failed", "no_output"])
        state = self.inspector().inspect_conversion(run.name)
        self.assertEqual(state["status"], "report_observed", state)
        self.assertEqual([r["outcome"] for r in state["recorded_sections"]], ["adapter_required", "error", "returned"])
        self.assertEqual(state["recorded_sections"][1]["asset_ids"], report["sections"][1]["asset_ids"])
        self.assertFalse(state["unconfirmed_sections"] or state["replay_authorized"] or state["writes_dispatched"])
        self.assertEqual(self.inventory(run), saved)
        (run / "report.json").write_bytes(b"artist annotation")
        self.assertEqual(self.inspector().inspect_conversion(run.name)["status"], "inspection_required")

    def test_checkpoint_inspection_cannot_escape_or_create_a_missing_run(self):
        for name in ("../outside", "import_" + "0" * 32, "import_" + "f" * 32 + "/other"):
            state = self.inspector().inspect_conversion(name)
            self.assertEqual(state["status"], "inspection_required")
            self.assertFalse(state["writes_dispatched"] or state["replay_authorized"])
        self.assertFalse(self.inspector().inspect_pending_conversions())
        self.assertFalse((self.root / ".tech_connector" / "engine_conversions").exists())

    def test_pending_inspection_finds_custom_folders_and_skips_completed_reports(self):
        first, *_ = self.interrupted_batch()
        complete = self.api.convert_engine_asset_batch(self.batch("unreal", [
            {"domain": "audio", "payload": {"submixes": [{"name": "Master", "object_path": "/Game/Master"}]}},
            {"domain": "data", "payload": {"data_assets": [{"name": "Weapon", "values": {"damage": 23}}]}}]))
        sealed = Path(complete["source_archive"]).parent
        current = self.inspector().inspect_conversion(sealed.name)
        self.assertEqual(current["status"], "report_observed", current)
        second, _, loose = self.interrupted_batch()
        loose.write_bytes(b"edited")
        pending = self.inspector().inspect_pending_conversions()
        self.assertEqual({row["run_id"]: row["status"] for row in pending},
                         {first.name: "incomplete", second.name: "inspection_required"})
        self.assertEqual(loose.read_bytes(), b"edited")

    def test_publication_interruption_does_not_inherit_ownership_of_an_unsealed_archive_or_report(self):
        from tech_connector.services.project_edit import publication

        original = publication.write_reviewed_file
        for name in ("source.json", "report.json"):
            with self.subTest(name=name):
                written = []

                def stop(path, before, after):
                    original(path, before, after)
                    if path.name == name:
                        written.append(path)
                        raise InterruptedError("No acknowledgement from publisher")

                with patch.object(publication, "write_reviewed_file", stop), self.assertRaises(InterruptedError):
                    self.api.convert_engine_asset_batch(self.batch("unity", []))
                path, = written
                initial = self.inventory(path.parent)
                pending = self.inspector().inspect_pending_conversions()
                result, = [row for row in pending if row["run_id"] == path.parent.name]
                self.assertEqual(result["status"], "inspection_required", result)
                self.assertFalse(result["writes_dispatched"] or result["replay_authorized"])
                self.assertEqual(self.inventory(path.parent), initial)

    def test_checkpoint_replacement_between_sections_stops_the_next_adapter(self):
        original = EngineAssetConversionService._convert_section
        calls = []

        def replace_after(*args, **kwargs):
            result = original(*args, **kwargs)
            log = self.root / ".tech_connector" / "engine_conversions" / args[4].parent.name
            last = sorted(log.iterdir())[-1]
            last.write_bytes(b"foreign content")
            calls.append(last)
            return result

        sections = [{"domain": "audio", "payload": {"submixes": [{"name": name}]}} for name in ("First", "Last")]
        with patch.object(EngineAssetConversionService, "_convert_section", replace_after), self.assertRaises(OSError):
            self.api.convert_engine_asset_batch(self.batch("unreal", sections))
        path, = calls
        self.assertEqual(path.read_bytes(), b"foreign content")
        pending, = self.inspector().inspect_pending_conversions()
        self.assertEqual(pending["status"], "inspection_required")
        self.assertEqual(len(self.api.database.asset_ids()), 1)

    def test_batch_rejects_private_destinations_before_publishing(self):
        for folder in (".tech_connector/engine_conversions", ".git/objects"):
            with self.assertRaises(ValueError):
                self.api.convert_engine_asset_batch(self.batch("unreal", []), folder=folder)
            self.assertFalse((self.root / folder).exists())

    def test_final_checkpoint_cannot_conceal_a_concurrent_report_change(self):
        from tech_connector.services.project_edit import publication

        write = publication.write_reviewed_file
        reports = []

        def edit(path, before, after):
            write(path, before, after)
            if path.name == "report.json":
                reports.append(path)
            elif reports:
                reports[0].write_bytes(b"peer change")

        with patch.object(publication, "write_reviewed_file", edit), self.assertRaises(OSError):
            self.api.convert_engine_asset_batch(self.batch("unity", []))
        path, = reports
        self.assertEqual(self.inspector().inspect_conversion(path.parent.name)["status"], "inspection_required")
        self.assertEqual(path.read_bytes(), b"peer change")
