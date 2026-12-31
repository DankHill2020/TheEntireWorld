"""Offline review, interruption and undo coverage for whole exported engine batches."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets import asset_batch_readback as batch
from tech_connector.game_engine.assets import engine_batch_publication as publication
from tech_connector.game_engine.assets.asset_database_service import _RecoveryBatch
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.project_edit import publication as file_publication
from tech_connector.services.submission_recovery import prepare_submission, reconcile


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path / "history")
    return open_editor_api(tmp_path / "project")


def request(provider="unity"):
    if provider == "unity":
        audio = {"audio_sources": [{"guid": "echo", "name": "Echo", "spatialBlend": 0.75, "volume": 0.625}]}
        effects = {"visual_effect_graphs": [{"guid": "mist", "name": "Mist", "duration": 13}]}
        data = {"scriptable_objects": [{"guid": "stats", "name": "Stats", "fields": {"xp": 7, "armor": 1}}]}
        animation = {"animation_clips": [{"name": "Idle", "guid": "idle", "length": 2}]}
    else:
        audio = {"attenuation_settings": [{"object_path": "room", "name": "Room", "inner_radius": 7}],
                 "sound_cues": [{"object_path": "echo", "name": "Echo", "attenuation": "room"}]}
        effects = {"niagara_systems": [{"object_path": "mist", "name": "Mist", "duration": 13}]}
        data = {"data_assets": [{"object_path": "stats", "name": "Stats", "values": {"xp": 7, "armor": 1}}]}
        animation = {"animation_sequences": [{"name": "Idle", "object_path": "idle", "duration": 2}]}
    return {"folder": "Art/Import", "exported_data": {
        "schema": "tech_connector.engine_asset_batch.v1", "provider": provider,
        "sections": [{"domain": "audio", "id": "sfx", "payload": audio},
                     {"domain": "data", "payload": data},
                     {"domain": "effects", "payload": effects},
                     {"domain": "animation", "payload": animation}]}}


def prepare(project, params):
    graph = {"host_session_snapshot": {"host": "tech_connector", "project_dir": str(project.project_root)},
             "actions": [{"id": "batch", "type": "execute_dcc",
                          "args": {"host": "tech_connector", "operation": "editor.convert_engine_asset_batch",
                                   "params": params}}]}
    return prepare_submission(graph, project_root=str(project.project_root))


def dispatch(project, approved):
    assert approved["ready"], approved
    assert "state:garden.creation.v1" in approved["readers"]["batch"]

    def context():
        return engine.ExecutionContext(project_root=str(project.project_root), approved=True, policy=approved["policy"])

    def recover():
        result = reconcile(engine.ActionExecutionEngine(), approved["graph"], context(), approved["submission_id"])
        assert not result["writes_dispatched"] and not result["replay_authorized"]
        return result["status"]

    return engine.ActionExecutionEngine().execute_plan(approved["graph"], context()), recover


def native(project, params):
    return execute_native_editor_operation(str(project.project_root), project.database,
                                           "native.convert_engine_asset_batch", params)


def inventory(project):
    return {path: path.read_bytes() for path in (project.project_root / "Art").rglob("*") if path.is_file()}


def check_complete(project, params):
    files = inventory(project)
    records = project.database.list_assets()
    assert len(records) == 6 and all(row.revision == 1 for row in records)
    assert len(files) == 2 * len(records) + 3
    source, = [path for path in files if path.name == "source.json"]
    report = json.loads(files[source.parent / "report.json"])
    assert json.loads(files[source]) == params["exported_data"]
    assert report["source_archive"] == str(source)
    assert not report["standalone_runtime_ready"] and report["requires_runtime_validation"]
    assert [row["id"] for row in report["sections"]] == ["sfx", "1", "2", "3"]
    assert [len(row["asset_ids"]) for row in report["sections"]] == [2, 2, 1, 1]
    assert {key for row in report["sections"] for key in row["asset_ids"]} == set(project.database.asset_ids())
    audio, data, effects, animation = report["sections"]
    assert json.loads(files[Path(animation["source_archive"])]) == params["exported_data"]["sections"][3]["payload"]
    for record in records:
        proof = record.metadata["engine_batch"]
        assert proof == json.loads(files[record.source_path])["engine_batch"]
        if proof["source_id"] is not None:
            assert report["sections"][proof["section"]]["source_to_asset"][proof["source_id"]] == record.asset_id
    assert not project.database.pending_asset_sets()

    def properties(row, ref):
        record = project.database.asset(row["source_to_asset"][ref])
        return json.loads(files[record.source_path])["properties"]

    cue = properties(audio, "echo")
    stats = properties(data, "stats")
    assert project.database.dependency_edges(audio["source_to_asset"]["echo"]) == (
        (cue["attenuation_asset_id"], "audio_attenuation"),)
    assert stats["values"] == {"xp": 7, "armor": 1}
    assert project.database.dependency_edges(data["source_to_asset"]["stats"]) == ((stats["schema_asset_id"], "hard"),)
    assert properties(effects, "mist")["duration"] == 13
    assert properties(animation, "idle")["duration_seconds"] == 2
    return report


@pytest.mark.parametrize("provider", ["unity", "unreal"])
def test_native_batch_is_a_single_undoable_publication(project, provider):
    params = request(provider)
    original = deepcopy(params)
    result = native(project, params)
    assert result["verified"] and result["effect_inspection"]["reader"] == "garden.creation.v1"
    assert result["result"] == check_complete(project, original)
    assert len(result["created_sources"]) == 3 and params == original
    files, keys = inventory(project), project.database.asset_ids()
    journal = NativeEditorUndoJournal(project.project_root, project.database)
    assert journal.undo(result["undo_token"])["verified"]
    assert not inventory(project) and not project.database.asset_ids()
    assert journal.redo(result["undo_token"])["verified"]
    assert inventory(project) == files and project.database.asset_ids() == keys


@pytest.mark.parametrize("provider", ["unity", "unreal"])
@pytest.mark.parametrize("lost_reply", [False, True])
def test_complete_review_reconciles_without_replaying_sections(project, provider, lost_reply, monkeypatch):
    params = request(provider)
    approved = prepare(project, params)
    execute = engine._handle_execute_dcc
    calls = []

    def launch(action, context, **options):
        calls.append(action["id"])
        result = execute(action, context, **options)
        if lost_reply:
            raise ConnectionError("Reply lost after the complete batch committed.")
        return result

    monkeypatch.setattr(engine, "_handle_execute_dcc", launch)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (not lost_reply), result.get("error")
    report = check_complete(project, params)
    files = inventory(project)
    assert recover() == recover() == "postconditions_observed"
    assert files == inventory(project)
    original = Path(report["source_archive"])
    if lost_reply:
        original = original.parent / "report.json"
    replacement = original.with_suffix(".new")
    replacement.write_bytes(original.read_bytes())
    replacement.replace(original)
    assert recover() != "postconditions_observed"
    assert calls == ["batch"] and inventory(project) == files


@pytest.mark.parametrize("fault", ["missing_adapter", "empty", "duplicate_id", "ambiguous_name", "aliases",
                                    "missing_animation_link", "duplicate_source", "missing_project_link",
                                    "ambiguous_data", "cross_section"])
def test_incomplete_section_never_commits_an_earlier_one(project, fault):
    params = request()
    sections = params["exported_data"]["sections"]
    if fault == "missing_adapter":
        sections[1]["domain"] = "plugin"
    elif fault == "empty":
        sections[2]["payload"] = {}
    elif fault == "duplicate_id":
        sections[2]["id"] = sections[0]["id"]
    elif fault == "ambiguous_name":
        sections.append(deepcopy(sections[2]))
        sections[-1]["payload"]["visual_effect_graphs"][0]["guid"] = "other"
    elif fault == "aliases":
        sections[-1]["payload"]["clips"] = [{"name": "Omitted", "guid": "hidden"}]
    elif fault == "missing_animation_link":
        sections[-1]["payload"]["animator_controllers"] = [{"name": "Control", "guid": "controller",
                                                           "layers": [{"mask": "absent"}]}]
    elif fault == "missing_project_link":
        sections[0]["payload"]["audio_sources"][0]["clip"] = "tc.asset.missing"
    elif fault == "cross_section":
        sections[0]["payload"]["audio_sources"][0]["clip"] = "mist"
    elif fault == "ambiguous_data":
        sections[1]["payload"]["scriptable_objects"][0]["values"] = {"lost": 3}
    else:
        sections[2]["payload"]["visual_effect_graphs"].append({"name": "Duplicate", "guid": "mist"})
    assert not prepare(project, params)["ready"]
    with pytest.raises(ValueError):
        native(project, params)
    assert not inventory(project) and not project.database.asset_ids() and not project.database.pending_asset_sets()


def test_direct_api_preserves_partial_receipt_when_an_adapter_is_missing(project):
    params = request()
    params["exported_data"]["sections"][1]["domain"] = "plugin"
    report = project.convert_engine_asset_batch(**params)
    assert report["sections"][1]["status"] == "adapter_required"
    assert report["sections"][0]["asset_ids"] and report["sections"][2]["asset_ids"]
    assert json.loads(Path(report["source_archive"]).read_bytes()) == params["exported_data"]


def test_project_dependency_change_invalidates_the_whole_batch(project):
    params = request()
    ref = "tc.asset.6ed8e148e83942dd8df22a1a19037c88"
    params["exported_data"]["sections"][0]["payload"]["audio_sources"][0]["clip"] = ref
    source = project.project_root / "new.wav"
    source.write_bytes(b"old clip")
    project.database.register_asset(source, "tc.audio_clip", asset_id=ref)
    approved = prepare(project, params)
    source.write_bytes(b"new clip")
    original = project.database.register_asset(source, "tc.audio_clip", asset_id=ref)
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"] and recover() != "postconditions_observed"
    assert project.database.list_assets() == [original] and not inventory(project)


def test_host_only_reference_retained_with_diagnostic_and_no_local_edge(project):
    params = request()
    params["exported_data"]["sections"][0]["payload"]["audio_sources"][0]["clip"] = "unity-clip-guid"
    result = native(project, params)
    assert result["verified"]
    section = result["result"]["sections"][0]
    assert section["status"] == "needs_review"
    assert section["diagnostics"][-1]["source_ids"] == ["unity-clip-guid"]
    key = section["source_to_asset"]["echo"]
    doc = json.loads(project.database.asset(key).source_path.read_bytes())
    assert doc["properties"]["graph"]["nodes"][0]["parameters"]["clip_asset_id"] == "unity-clip-guid"
    assert project.database.dependency_edges(key) == ((section["source_to_asset"]["echo:attenuation"],
                                                       "audio_attenuation"),)


@pytest.mark.parametrize("failure", ["translator", "drift", "different_source", "occupied"])
def test_execution_cannot_reuse_approval_for_different_section_state(project, monkeypatch, failure):
    from tech_connector.game_engine.assets import gameplay_foundation_service as gameplay

    params = request()
    review = publication.review_publication(project.project_root, publication.METHOD, params)
    translate = gameplay._plan_conversion
    observed = []

    def convert(section, payload):
        observed.append(section.folder.name)
        if failure == "translator":
            raise ValueError("Data conversion interrupted after audio planning")
        result = translate(section, payload)
        if failure == "drift":
            path = section.sources["stats"]
            section.documents[path][0]["properties"]["values"]["xp"] = 10000
        return result

    monkeypatch.setattr(gameplay, "_plan_conversion", convert)
    before = {}
    with pytest.raises((FileExistsError, ValueError)), review.guard():
        if failure == "different_source":
            params["exported_data"]["sections"][0]["payload"]["extra"] = "changed"
        elif failure == "occupied":
            path = next(p for p in review.documents if p.parent.name == "3")
            path.parent.mkdir(parents=True)
            path.write_bytes(b"artist animation")
            before[path] = b"artist animation"
        project.convert_engine_asset_batch(**params)
    assert observed == ["1"]
    assert inventory(project) == before and not project.database.asset_ids() and not project.database.pending_asset_sets()


@pytest.mark.parametrize("cut", ["source", "section", "seal", "peer"])
def test_interrupted_sections_reopen_as_one_reservation(project, monkeypatch, cut):
    params = request()
    approved = prepare(project, params)
    write = file_publication.write_reviewed_file
    record = _RecoveryBatch._record_asset
    seal = _RecoveryBatch.record_publication
    stopped = []
    rows = []

    def stop():
        stopped.append(cut)
        raise InterruptedError("Interrupted engine conversion")

    def save(path, before, after):
        write(path, before, after)
        if cut == "source" and path.name == "source.json":
            stop()

    def register(database, *args, **kwargs):
        row = record(database, *args, **kwargs)
        rows.append(row)
        if len(rows) == 2 and cut in {"section", "peer"}:
            if cut == "peer":
                Path(row.metadata["engine_batch"]["report"]).write_bytes(b"another writer")
            stop()
        return row

    def finish(database, marker, revision):
        seal(database, marker, revision)
        if cut == "seal":
            stop()

    monkeypatch.setattr(file_publication, "write_reviewed_file", save)
    monkeypatch.setattr(_RecoveryBatch, "_record_asset", register)
    monkeypatch.setattr(_RecoveryBatch, "record_publication", finish)
    result, recover = dispatch(project, approved)
    assert stopped == [cut] and not result["acceptance"]["verified"]
    assert len(rows) == {"source": 0, "section": 2, "peer": 2, "seal": 6}[cut]
    assert not project.database.asset_ids()
    reserved = project.database.pending_asset_sets()
    assert len(reserved) == 1
    before = inventory(project)
    if cut == "peer":
        assert b"another writer" in before.values()
    for _ in range(2):
        fresh = open_editor_api(project.project_root)
        assert not fresh.database.asset_ids() and recover() != "postconditions_observed"
        if cut == "peer":
            assert fresh.database.pending_asset_sets() == reserved and inventory(fresh) == before
            assert fresh.assets.creation_recovery[0]["status"] == "inspection_required"
        else:
            assert not fresh.database.pending_asset_sets() and not inventory(fresh)


@pytest.mark.parametrize("change", ["source", "missing", "wrong_mapping", "wrong_section", "runtime_claim"])
def test_archive_ownership_requires_the_whole_matching_report(project, change):
    params = request()
    review = publication.review_publication(project.project_root, publication.METHOD, params)
    keys = batch._publication_keys(review.publication, review.documents)
    files = {**review.sources, **{path: batch._bytes(doc) for path, (doc, _, _) in review.documents.items()}}
    source = Path(review.conversion["source_archive"])
    report = source.parent / "report.json"
    assert publication.validate_archives(review.publication, keys, files.__getitem__) == {source, report}
    if change == "source":
        files[source] = batch._bytes(request("unreal")["exported_data"])
    elif change == "missing":
        del keys[next(iter(keys))]
    else:
        # A matching digest alone cannot prove the report's ownership claims.
        saved = json.loads(files[report])
        audio, data = saved["sections"][:2]
        if change == "wrong_mapping":
            audio["source_to_asset"]["echo"] = data["source_to_asset"]["stats"]
        elif change == "wrong_section":
            audio["asset_ids"], data["asset_ids"] = data["asset_ids"], audio["asset_ids"]
        else:
            saved["standalone_runtime_ready"] = True
        files[report] = batch._bytes(saved)
        for path in keys:
            doc = json.loads(files[path])
            doc["engine_batch"]["report_sha256"] = batch._hash(files[report])
            files[path] = batch._bytes(doc)
    with pytest.raises(ValueError):
        publication.validate_archives(review.publication, keys, files.__getitem__)
    assert not inventory(project) and not project.database.asset_ids()


@pytest.mark.parametrize("peer", ["loose", "registration_only"])
def test_reconciliation_does_not_claim_an_unknown_write_in_the_import_folder(project, peer):
    result, recover = dispatch(project, prepare(project, request()))
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    source, = [path for path in inventory(project) if path.name == "source.json"]
    path = source.parent / "additional.png"
    path.write_bytes(b"another adapter's output")
    if peer == "registration_only":
        project.database.register_asset(path, "tc.texture")
        for item in (path, batch.asset_metadata_path(path)):
            item.replace(project.project_root / item.name)
    before = inventory(project), project.database.list_assets()
    assert recover() != "postconditions_observed"
    assert (inventory(project), project.database.list_assets()) == before


@pytest.mark.parametrize("archive", ["source", "report"])
def test_undo_refuses_when_a_peer_now_depends_on_either_batch_archive(project, archive):
    outcome = native(project, request())
    source = Path(outcome["result"]["source_archive"])
    peer = project.project_root / "peer.wav"
    peer.write_bytes(b"another source")
    metadata = {"engine_batch": {archive: str(source.parent / (archive + ".json"))}}
    project.database.register_asset(peer, "tc.audio_clip", metadata=metadata)
    original = inventory(project), project.database.list_assets()
    journal = NativeEditorUndoJournal(project.project_root, project.database)
    with pytest.raises(RuntimeError):
        journal.undo(outcome["undo_token"])
    assert original == (inventory(project), project.database.list_assets())
