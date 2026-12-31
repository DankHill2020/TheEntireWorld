"""Offline exported-data conversion, publication, and interrupted submission recovery."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets import asset_batch_readback as batches
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.project_edit import publication
from tech_connector.services.submission_recovery import prepare_submission, reconcile


CASES = {
    "convert_unity_audio": {"unity_version": "2023", "audio_sources": [
        {"guid": "echo", "name": "Echo", "spatialBlend": 0.75, "maxDistance": 93, "volume": 0.625}]},
    "convert_unreal_audio": {"engine_version": "5.4", "attenuation_settings": [
        {"object_path": "/Game/Room", "name": "Room", "inner_radius": 7}],
        "sound_cues": [{"object_path": "/Game/Door", "name": "Door", "attenuation": "/Game/Room"}]},
    "convert_unity_scriptable_objects": {"unity_version": "2023", "scriptable_objects": [
        {"guid": "item", "name": "Stool", "type": "Furniture", "fields": {"mass": 3.5, "solid": True}}]},
    "convert_unreal_data_assets": {"engine_version": "5.4", "data_assets": [
        {"object_path": "/Game/Blade", "name": "Blade", "properties": {"damage": 16, "traits": ["rare"]}}]},
    "convert_unity_effects": {"unity_version": "2023", "visual_effect_graphs": [
        {"guid": "mist", "name": "Mist", "duration": 11}, {"guid": "fog", "name": "Fog", "duration": 13}]},
    "convert_unreal_effects": {"engine_version": "5.4", "niagara_systems": [
        {"object_path": "/Game/Ash", "name": "Ash", "duration": 11},
        {"object_path": "/Game/Dust", "name": "Dust", "duration": 13}]},
}


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path / "history")
    return open_editor_api(tmp_path / "project")


def prepare(api, method, payload=None, **kwargs):
    params = {"exported_data": deepcopy(CASES[method] if payload is None else payload), **kwargs}
    return prepare_request(api, method, params)


def prepare_request(api, method, params):
    graph = {"host_session_snapshot": {"host": "tech_connector", "project_dir": str(api.project_root)},
             "actions": [{"id": "convert", "type": "execute_dcc",
                          "args": {"host": "tech_connector", "operation": "editor." + method, "params": params}}]}
    return prepare_submission(graph, project_root=str(api.project_root))


def dispatch(api, reviewed):
    assert reviewed["ready"], reviewed
    assert "state:garden.creation.v1" in reviewed["readers"]["convert"]

    def context():
        return engine.ExecutionContext(project_root=str(api.project_root), approved=True, policy=reviewed["policy"])

    result = engine.ActionExecutionEngine().execute_plan(reviewed["graph"], context())

    def recover():
        report = reconcile(engine.ActionExecutionEngine(), reviewed["graph"], context(), reviewed["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        return report["status"]

    return result, recover


@pytest.mark.parametrize("method", CASES)
@pytest.mark.parametrize("lost_ack", [False, True])
def test_recover_each_complete_conversion_once(project, method, lost_ack, monkeypatch):
    reviewed = prepare(project, method)
    execute = engine._handle_execute_dcc
    calls = []

    def run(action, context, **options):
        calls.append(action["id"])
        result = execute(action, context, **options)
        if lost_ack:
            raise ConnectionError("Reply lost after publication.")
        return result

    monkeypatch.setattr(engine, "_handle_execute_dcc", run)
    result, recover = dispatch(project, reviewed)
    assert result["acceptance"]["verified"] == (not lost_ack), (result.get("error"), result.get("action_statuses"))
    records = project.database.list_assets()
    assert len(records) == 2 and all(row.revision == 1 for row in records), result.get("error")
    assert recover() == "postconditions_observed"
    docs = {r.asset_type: json.loads(r.source_path.read_bytes()) for r in records}
    ids = {r.asset_type: r.asset_id for r in records}
    if method.endswith("_audio"):
        cue = docs["tc.sound_cue"]["properties"]
        attenuation = docs["tc.audio_attenuation"]["properties"]
        assert cue["attenuation_asset_id"] == ids["tc.audio_attenuation"]
        assert project.database.dependency_edges(ids["tc.sound_cue"]) == ((ids["tc.audio_attenuation"], "audio_attenuation"),)
        if "unity" in method:
            assert (cue["volume"], attenuation["maximum_distance"], attenuation["spatial_blend"]) == (0.625, 93, 0.75)
        else:
            assert attenuation["minimum_distance"] == 7
    elif method.endswith("_effects"):
        assert {json.loads(r.source_path.read_bytes())["properties"]["duration"] for r in records} == {11, 13}
        assert all(r.asset_type == "tc.effect_system" for r in records)
    else:
        data, schema = docs["tc.data"]["properties"], docs["tc.data_schema"]
        assert data["schema_asset_id"] == ids["tc.data_schema"]
        assert project.database.dependency_edges(ids["tc.data"]) == ((ids["tc.data_schema"], "hard"),)
        fields = {field["name"]: field["type"] for field in schema["properties"]["fields"]}
        if "unity" in method:
            assert schema["name"] == "FurnitureSchema"
            assert fields == {"mass": "float", "solid": "bool"} and data["values"] == {"mass": 3.5, "solid": True}
        else:
            assert fields == {"damage": "int", "traits": "array"} and data["values"] == {"damage": 16, "traits": ["rare"]}
    path = records[0].source_path
    path.write_bytes(b"artist revision")
    assert recover() != "postconditions_observed"
    assert calls == ["convert"] and path.read_bytes() == b"artist revision"


@pytest.mark.parametrize("method", CASES)
def test_empty_editor_translation_is_not_a_reviewed_write(project, method):
    assert getattr(project, method)({})["asset_ids"] == []
    assert not prepare(project, method, {})["ready"]
    assert not project.database.asset_ids()


@pytest.mark.parametrize("method,key", [
    ("convert_unity_audio", "audio_sources"),
    ("convert_unreal_data_assets", "data_assets"),
    ("convert_unity_effects", "visual_effect_graphs"),
])
def test_duplicate_source_key_is_rejected_before_any_writes(project, method, key):
    payload = deepcopy(CASES[method])
    payload[key].append({**payload[key][0], "name": "Alternate"})
    assert not prepare(project, method, payload)["ready"]
    with pytest.raises(ValueError, match="distinct source"):
        getattr(project, method)(payload)
    assert not project.database.asset_ids()
    assert not list((project.project_root / "Assets").rglob("*.tcmeta"))


@pytest.mark.parametrize("method", ["convert_unity_audio", "convert_unreal_data_assets", "convert_unity_effects"])
@pytest.mark.parametrize("failure", ["interrupted", "late_sidecar", "replacement"])
def test_partial_outputs_are_preserved_without_registration_or_replay(project, method, failure, monkeypatch):
    reviewed = prepare(project, method)
    real = publication.write_reviewed_file
    written = []

    def interrupt(path, before, after):
        if len(written) == 3:
            if failure == "interrupted":
                raise ConnectionError("Publication interrupted")
            if failure == "late_sidecar":
                path.write_bytes(b"artist sidecar")
            if failure == "replacement":
                written[0].write_bytes(b"artist document")
        real(path, before, after)
        written.append(path)

    monkeypatch.setattr(publication, "write_reviewed_file", interrupt)
    result, recover = dispatch(project, reviewed)
    assert not result["acceptance"]["verified"] and not project.database.asset_ids()

    def observed():
        return {p: p.read_bytes() for p in (project.project_root / "Assets").rglob("*") if p.is_file()}

    saved = observed()
    assert len(written) >= 3
    if failure == "late_sidecar":
        assert b"artist sidecar" in saved.values()
    if failure == "replacement":
        assert b"artist document" in saved.values()
    assert recover() != "postconditions_observed"
    assert saved == observed() and not project.database.asset_ids()


@pytest.mark.parametrize("change", ["sidecar", "edge", "identical_replacement"])
def test_observation_verifies_files_and_references_even_after_lost_reply(project, change, monkeypatch):
    execute = engine._handle_execute_dcc

    def lose_reply(*args, **kwargs):
        execute(*args, **kwargs)
        raise ConnectionError("Reply lost")

    monkeypatch.setattr(engine, "_handle_execute_dcc", lose_reply)
    _, recover = dispatch(project, prepare(project, "convert_unity_audio"))
    cue = next(r for r in project.database.list_assets() if r.asset_type == "tc.sound_cue")
    if change == "sidecar":
        batches.asset_metadata_path(cue.source_path).write_bytes(b"{}")
    elif change == "edge":
        project.database.set_dependencies(cue.asset_id, [])
    else:
        original = batches.asset_metadata_path(cue.source_path)
        replacement = original.with_suffix(".new")
        replacement.write_bytes(original.read_bytes())
        replacement.replace(original)
    assert recover() != "postconditions_observed"


def test_recovery_keeps_preexisting_names_and_in_batch_suffixes(project):
    folder = project.project_root / "Assets" / "Converted"
    folder.mkdir(parents=True)
    path = folder / "Rain.tcfx"
    path.write_bytes(b"artist file")
    payload = {"graphs": [{"guid": "a", "name": "Rain"}, {"guid": "b", "name": "Rain"}]}
    result, recover = dispatch(project, prepare(project, "convert_unity_effects", payload, folder="Assets/Converted"))
    assert result["acceptance"]["verified"], result.get("error")
    assert recover() == "postconditions_observed" and path.read_bytes() == b"artist file"
    assert {r.source_path.name.lower() for r in project.database.list_assets()} == {"rain_2.tcfx", "rain_3.tcfx"}


def test_an_occupied_destination_after_review_cannot_redirect_publication(project):
    reviewed = prepare(project, "convert_unity_effects")
    folder = project.project_root / "Assets/Effects/Converted/Unity"
    folder.mkdir(parents=True)
    path = folder / "Fog.tcfx"
    path.write_bytes(b"new asset")
    result, recover = dispatch(project, reviewed)
    assert not result["acceptance"]["verified"] and not project.database.asset_ids()
    assert recover() != "postconditions_observed"
    assert list(folder.iterdir()) == [path] and path.read_bytes() == b"new asset"


@pytest.mark.parametrize("direction", ["forward", "cycle"])
def test_audio_references_are_resolved_before_writing(project, direction):
    rows = [{"name": "First", "nodes": [{"type": "sub_cue", "parameters": {"cue_asset_id": "Second"}}]},
            {"name": "Second"}]
    if direction == "cycle":
        rows[1]["nodes"] = [{"type": "sub_cue", "parameters": {"cue_asset_id": "First"}}]
    reviewed = prepare(project, "convert_unreal_audio", {"sound_cues": rows})
    if direction == "cycle":
        assert not reviewed["ready"] and not project.database.asset_ids()
        return
    result, recover = dispatch(project, reviewed)
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    ids = {json.loads(r.source_path.read_bytes())["name"]: r.asset_id for r in project.database.list_assets()}
    assert project.database.dependency_edges(ids["First"]) == ((ids["Second"], "audio_source"),)


@pytest.mark.parametrize("phase", ["after_review", "after_publication"])
def test_external_binary_clip_is_pinned_across_review_and_recovery(project, phase):
    clip = project.project_root / "Assets" / "ExistingClip.wav"
    clip.parent.mkdir(parents=True, exist_ok=True)
    clip.write_bytes(b"original binary sample")
    record = project.database.register_asset(clip, "tc.audio_clip")
    payload = {"audio_sources": [{"guid": "a", "name": "Speaker", "clip": record.asset_id}]}
    reviewed = prepare(project, "convert_unity_audio", payload)
    if phase == "after_review":
        clip.write_bytes(b"later version")
    result, recover = dispatch(project, reviewed)
    if phase == "after_publication":
        assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
        cue = next(r for r in project.database.list_assets() if r.asset_id != record.asset_id)
        assert project.database.dependency_edges(cue.asset_id) == ((record.asset_id, "audio_source"),)
        clip.write_bytes(b"later version")
    else:
        assert not result["acceptance"]["verified"] and project.database.asset_ids() == (record.asset_id,)
    assert recover() != "postconditions_observed" and clip.read_bytes() == b"later version"


@pytest.mark.parametrize("method", CASES)
def test_native_undo_and_redo_restore_the_whole_output_set(project, method):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
    from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal

    outcome = execute_native_editor_operation(str(project.project_root), project.database, "native." + method,
                                              {"exported_data": deepcopy(CASES[method])})
    assert outcome["verified"]
    receipt = outcome["result"]
    assert set(receipt["asset_ids"]) == set(project.database.asset_ids())
    journal = NativeEditorUndoJournal(project.project_root, project.database)

    def inventory():
        return {r.asset_id: (r.source_path.read_bytes(), batches.asset_metadata_path(r.source_path).read_bytes(),
                             project.database.dependency_edges(r.asset_id)) for r in project.database.list_assets()}

    original = inventory()
    assert journal.undo(outcome["undo_token"])["verified"] and not inventory()
    assert journal.redo(outcome["undo_token"])["verified"] and inventory() == original


def test_receipt_cannot_swap_sources(project, monkeypatch):
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        NativeRollbackIncomplete, execute_native_editor_operation,
    )
    method = "convert_unity_effects"
    original = getattr(type(project), method)

    def swapped(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        mapping = result["source_to_asset"]
        mapping["mist"], mapping["fog"] = mapping["fog"], mapping["mist"]
        return result

    monkeypatch.setattr(type(project), method, swapped)
    with pytest.raises(NativeRollbackIncomplete, match="returned asset references"):
        execute_native_editor_operation(str(project.project_root), project.database, "native." + method,
                                        {"exported_data": deepcopy(CASES[method])})
    assert len(project.database.asset_ids()) == 2


def test_same_class_instances_have_distinct_schema_defaults_and_bindings(project):
    payload = {"scriptable_objects": [
        {"guid": "first", "name": "Bark", "type": "Item", "fields": {"price": 2}},
        {"guid": "next", "name": "Stone", "type": "Item", "fields": {"price": 8}},
    ]}
    result, recover = dispatch(project, prepare(project, "convert_unity_scriptable_objects", payload))
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    assets = {r.asset_id: json.loads(r.source_path.read_bytes()) for r in project.database.list_assets()}
    assert len(assets) == 4
    bound = {row["name"]: row["properties"]["schema_asset_id"] for row in assets.values() if row["type_id"] == "tc.data"}
    defaults = {name: assets[key]["properties"]["fields"][0]["default"] for name, key in bound.items()}
    assert defaults == {"Bark": 2, "Stone": 8}


@pytest.mark.parametrize("method,left,right", [
    ("convert_unity_audio", "audio_sources", "random_containers"),
    ("convert_unreal_audio", "sound_cues", "metasounds"),
    ("convert_unity_effects", "visual_effect_graphs", "graphs"),
    ("convert_unreal_effects", "niagara_systems", "systems"),
])
def test_review_rejects_alternative_inputs_if_one_would_be_silently_skipped(project, method, left, right):
    payload = {left: [{"name": "A"}], right: [{"name": "B"}]}
    assert not prepare(project, method, payload)["ready"]
    assert not project.database.asset_ids()


def test_a_translator_omitting_an_exported_row_cannot_define_the_expected_inventory(project, monkeypatch):
    from tech_connector.game_engine.assets import effect_asset_service as effects

    translate = effects._convert_unity_effects

    def omit(data, diagnostics):
        rows, version = translate(data, diagnostics)
        return rows[:-1], version

    monkeypatch.setattr(effects, "_convert_unity_effects", omit)
    assert not prepare(project, "convert_unity_effects")["ready"]
    assert not project.database.asset_ids()


def test_changed_translation_after_review_is_rejected_without_opening_destination(project, monkeypatch):
    from tech_connector.game_engine.assets import audio_asset_service as audio

    reviewed = prepare(project, "convert_unity_audio")
    translate = audio._convert_unity_audio

    def altered(data, diagnostics):
        rows, version = translate(data, diagnostics)
        rows[0]["properties"]["volume"] = 1.75
        return rows, version

    monkeypatch.setattr(audio, "_convert_unity_audio", altered)
    result, _ = dispatch(project, reviewed)
    assert not result["acceptance"]["verified"] and not project.database.asset_ids()
    assert not list((project.project_root / "Assets").rglob("*.tcmeta"))


def test_unsupported_audio_nodes_keep_diagnostics_and_source_representation(project):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation

    node = {"id": "noise", "type": "CustomAmbience", "parameters": {"mask": "wind"}}
    params = {"exported_data": {"sound_cues": [{"name": "Trees", "nodes": [node]}]}}
    result = execute_native_editor_operation(str(project.project_root), project.database,
                                             "native.convert_unreal_audio", params)
    assert result["verified"]
    assert result["result"]["diagnostics"][0]["code"] == "unsupported_unreal_audio_node"
    record = project.database.asset(result["result"]["source_to_asset"]["Trees"])
    saved = json.loads(record.source_path.read_bytes())
    assert saved["properties"]["graph"]["nodes"][0]["source_extension"] == node


def test_direct_conversion_preserves_editor_undo_group(project):
    operations = project.gameplay.operations
    with operations.undo_group("Import data"):
        receipt = project.convert_unreal_data_assets(CASES["convert_unreal_data_assets"])
    assert len(receipt["asset_ids"]) == 2 and operations.can_undo
    operations.undo_last()
    assert not project.database.asset_ids()


def test_existing_schema_blocks_data_creation_instead_of_allocating_a_suffix(project):
    method = "convert_unity_scriptable_objects"
    schema = project.project_root / "Assets/Data/Converted/Unity/Schemas/FurnitureSchema.schema.tcasset"
    schema.parent.mkdir(parents=True, exist_ok=True)
    schema.write_bytes(b"artist schema")
    assert not prepare(project, method)["ready"]
    with pytest.raises(FileExistsError):
        getattr(project, method)(CASES[method])
    assert not project.database.asset_ids() and schema.read_bytes() == b"artist schema"
    assert list(schema.parent.iterdir()) == [schema]


def test_unlinked_export_reference_cannot_silently_acquire_a_local_dependency(project):
    reference = "tc.asset.1f7083c9f65440e88021a5c95cabd05a"
    payload = {"audio_sources": [{"guid": "voice", "name": "Voice", "clip": reference}]}
    reviewed = prepare(project, "convert_unity_audio", payload)
    clip = project.project_root / "Assets" / "New.wav"
    clip.parent.mkdir(exist_ok=True)
    clip.write_bytes(b"new clip")
    record = project.database.register_asset(clip, "tc.audio_clip", asset_id=reference)
    result, recover = dispatch(project, reviewed)
    assert not result["acceptance"]["verified"] and recover() != "postconditions_observed"
    assert project.database.list_assets() == [record] and clip.read_bytes() == b"new clip"


ANIMATION = ("convert_unity_animation", "convert_unreal_animation",
             "import_animation_interchange", "convert_animation_export_file")


def animation_args(method, tmp_path):
    from tech_connector.game_engine.assets.animation_asset_service import ANIMATION_INTERCHANGE_SCHEMA

    if method == "convert_unreal_animation":
        return {"exported_data": {"engine_version": "5.6",
            "animation_sequences": [{"object_path": "step", "name": "Walk", "duration": 2.25}],
            "blend_spaces": [{"object_path": "pace", "name": "Pace", "dimensions": 1,
                              "samples": [{"animation": "step", "position": [1]}]}],
            "animation_blueprints": [{"object_path": "agent", "name": "Explorer",
                                      "state_machines": [{"states": [{"name": "Go", "blend_space": "pace"}]}]}]}}
    if method == "convert_unity_animation":
        return {"exported_data": {"unity_version": "2021.3",
            "clips": [{"name": "Walk", "guid": "step", "length": 2.25}],
            "avatar_masks": [{"name": "Torso", "guid": "spine", "weights": {"spine": 0.75}}],
            "animator_controllers": [{"guid": "agent", "name": "Explorer", "layers": [
                {"mask": "spine", "stateMachine": {"states": [{"name": "Go", "motion": {
                    "type": "BlendTree", "name": "Pace", "children": [{"motion": "step", "threshold": 0.5}]}}]}}]}]}}
    payload = {"schema": ANIMATION_INTERCHANGE_SCHEMA, "provider": "portable", "provider_version": "2",
               "assets": [
                   {"type_id": "tc.blend_space", "name": "Pace", "source_id": "pace",
                    "properties": {"dimensions": 1, "samples": [{"clip_asset_id": "step", "position": [1]}]}},
                   {"type_id": "tc.animation_clip", "name": "Walk", "source_id": "step",
                    "properties": {"duration_seconds": 2.25, "source": {"asset_id": "step", "tag": "piedé"}}}]}
    if method == "import_animation_interchange":
        return {"payload": payload}
    source = tmp_path / "motion.json"
    source.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf8")
    return {"provider": "portable", "source_path": str(source)}


def animation_payload(params):
    if "source_path" in params:
        return json.loads(Path(params["source_path"]).read_bytes())
    return params.get("payload", params.get("exported_data"))


@pytest.mark.parametrize("method", ANIMATION)
@pytest.mark.parametrize("lost_reply", [False, True])
def test_animation_recovery_proves_archive_documents_and_links(project, tmp_path, method, lost_reply, monkeypatch):
    params = animation_args(method, tmp_path)
    original = animation_payload(params)
    reviewed = prepare_request(project, method, params)
    handler = engine._handle_execute_dcc
    calls = []

    def act(*args, **kwargs):
        calls.append(1)
        reply = handler(*args, **kwargs)
        if lost_reply:
            raise ConnectionError("Reply lost")
        return reply

    monkeypatch.setattr(engine, "_handle_execute_dcc", act)
    result, recover = dispatch(project, reviewed)
    assert result["acceptance"]["verified"] == (not lost_reply), (result.get("error"), result.get("action_statuses"))
    assert recover() == "postconditions_observed"
    assets = {r.asset_type: r for r in project.database.list_assets()}
    assert len(assets) == {"convert_unity_animation": 4, "convert_unreal_animation": 3}.get(method, 2)
    records = {kind: json.loads(row.source_path.read_bytes())["properties"] for kind, row in assets.items()}
    assert records["tc.animation_clip"]["duration_seconds"] == 2.25
    sample = records["tc.blend_space"]["samples"][0]
    clip = assets["tc.animation_clip"].asset_id
    assert sample["clip_asset_id"] == clip
    assert project.database.dependency_edges(assets["tc.blend_space"].asset_id) == ((clip, "animation_sample"),)
    if "tc.animation_controller" in records:
        layer = records["tc.animation_controller"]["layers"][0]
        motion = layer["state_machine"]["states"][0]["motion"]
        assert motion == {"type": "blend_space", "asset_id": assets["tc.blend_space"].asset_id}
        if "unity" in method:
            assert layer["mask_asset_id"] == assets["tc.animation_mask"].asset_id
    else:
        assert records["tc.animation_clip"]["source"] == {"asset_id": "step", "tag": "piedé"}
    marker = reviewed["graph"]["reviewed_document_versions"]["convert"]["publication_id"]
    archive = assets["tc.animation_clip"].source_path.parent / "Source" / (marker + ".json")
    assert json.loads(archive.read_bytes()) == original
    for row in assets.values():
        assert row.revision == 1 and Path(row.metadata["animation_source_archive"]) == archive
        assert row.metadata["animation_source_sha256"] == batches._hash(archive.read_bytes())
    replacement = archive.with_suffix(".replaced")
    replacement.write_bytes(archive.read_bytes())
    replacement.replace(archive)
    assert recover() != "postconditions_observed" and calls == [1]


@pytest.mark.parametrize("method", ANIMATION)
def test_animation_undo_redo_covers_archive_without_owning_input_export(project, tmp_path, method):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
    from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal

    params = animation_args(method, tmp_path)
    original = deepcopy(animation_payload(params))
    outcome = execute_native_editor_operation(str(project.project_root), project.database, "native." + method, params)
    assert outcome["verified"], outcome
    archive = Path(outcome["result"]["source_archive"])
    assert set(outcome["created_sources"]) == {str(archive)}
    assert json.loads(archive.read_bytes()) == original
    token = outcome["undo_token"]
    journal = NativeEditorUndoJournal(project.project_root, project.database)

    def inventory():
        return {p: p.read_bytes() for p in (project.project_root / "Assets").rglob("*") if p.is_file()}

    before = inventory()
    keys = project.database.asset_ids()
    assert len(before) == len(keys) * 2 + 1
    assert journal.undo(token)["verified"] and not inventory() and not project.database.asset_ids()
    assert animation_payload(params) == original
    assert journal.redo(token)["verified"] and inventory() == before and project.database.asset_ids() == keys
    assert animation_payload(params) == original


@pytest.mark.parametrize("method", ANIMATION)
@pytest.mark.parametrize("problem", ["duplicate", "unresolved", "wrong_type", "ambiguous"])
def test_animation_bad_graph_is_rejected_before_archiving(project, tmp_path, method, problem):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation

    params = animation_args(method, tmp_path)
    payload = animation_payload(params)
    if method == "convert_unity_animation":
        controller = payload["animator_controllers"][0]
        if problem == "duplicate":
            controller["guid"] = "step"
        elif problem == "unresolved":
            controller["layers"][0]["mask"] = "absent"
        elif problem == "wrong_type":
            controller["layers"][0]["mask"] = "step"
        else:
            payload["animation_clips"] = [{"name": "Hidden", "guid": "hidden"}]
    elif method == "convert_unreal_animation":
        if problem == "duplicate":
            payload["blend_spaces"][0]["object_path"] = "step"
        elif problem == "unresolved":
            payload["blend_spaces"][0]["samples"][0]["animation"] = "absent"
        elif problem == "wrong_type":
            payload["animation_blueprints"][0]["state_machines"][0]["states"][0]["blend_space"] = "step"
        else:
            payload["controllers"] = [{"name": "Other", "object_path": "other"}]
    else:
        if problem == "duplicate":
            payload["assets"][0]["source_id"] = "step"
        elif problem == "unresolved":
            payload["assets"][1]["properties"]["skeleton_id"] = "absent"
        elif problem == "wrong_type":
            payload["assets"][1]["properties"]["additive"] = {"base_clip_id": "pace"}
        else:
            payload["clips"] = [{"name": "Other", "id": "elsewhere"}]
        if "source_path" in params:
            Path(params["source_path"]).write_text(json.dumps(payload), encoding="utf8")
    assert not prepare_request(project, method, params)["ready"]
    with pytest.raises(ValueError):
        execute_native_editor_operation(str(project.project_root), project.database, "native." + method, params)
    assert not project.database.asset_ids() and animation_payload(params) == payload
    assert not [p for p in (project.project_root / "Assets").rglob("*") if p.is_file()]


@pytest.mark.parametrize("provider", ["unity", "unreal"])
@pytest.mark.parametrize("from_file", [False, True])
def test_animation_host_skeleton_is_preserved_without_fabricating_a_garden_link(project, tmp_path, provider, from_file):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation

    key = "avatar" if provider == "unity" else "skeleton"
    host = "humanoid-guid" if provider == "unity" else "/Game/People/Skeleton"
    payload = {"clips": [{"name": "Leap", "id": "leap", key: host}]}
    if from_file:
        source = tmp_path / "source.json"
        source.write_text(json.dumps(payload), encoding="utf8")
        method, params = "convert_animation_export_file", {"source_path": str(source), "provider": provider}
    else:
        method, params = f"convert_{provider}_animation", {"exported_data": payload}
    result = execute_native_editor_operation(str(project.project_root), project.database, "native." + method, params)
    assert result["verified"] and result["result"]["diagnostics"][0]["code"] == "host_skeleton_preserved"
    record = project.database.asset(result["result"]["source_to_asset"]["leap"])
    values = json.loads(record.source_path.read_bytes())["properties"]
    assert values["source"]["skeleton"] == host and not values["skeleton_id"]
    assert not project.database.dependency_edges(record.asset_id)
    assert json.loads(Path(result["result"]["source_archive"]).read_bytes()) == payload


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("identical", [False, True])
def test_animation_export_replacement_invalidates_review(project, tmp_path, when, identical):
    method = "convert_animation_export_file"
    params = animation_args(method, tmp_path)
    source = Path(params["source_path"])
    replacement = source.with_suffix(".changed")
    changed = source.read_bytes() + (b"" if identical else b"\n")
    replacement.write_bytes(changed)
    reviewed = prepare_request(project, method, params)
    if when == "before":
        replacement.replace(source)
    result, recover = dispatch(project, reviewed)
    if when == "after":
        assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
        replacement.replace(source)
    else:
        assert not result["acceptance"]["verified"] and not project.database.asset_ids()
        assert not list((project.project_root / "Assets").rglob("*.json"))
    assert recover() != "postconditions_observed" and source.read_bytes() == changed


@pytest.mark.parametrize("kind", ["unrelated", "invalid", "existing", "missing"])
def test_animation_requires_pinned_native_skeleton_and_type(project, kind):
    skeleton = (project.create_skeleton("Explorer", bones=[{"name": "root"}])
                if kind != "invalid" else project.create_animation_clip("Other"))
    ref = "tc.asset.unknown" if kind == "missing" else skeleton.asset_id
    params = {"exported_data": {"clips": [{"name": "Sprint", "skeleton": ref}]}}
    reviewed = prepare_request(project, "convert_unreal_animation", params)
    if kind in ("invalid", "missing"):
        assert not reviewed["ready"] and project.database.asset_ids() == (skeleton.asset_id,)
        return
    if kind == "unrelated":
        project.database.asset(ref).source_path.write_bytes(b"outside edit")
    result, recover = dispatch(project, reviewed)
    if kind == "unrelated":
        assert not result["acceptance"]["verified"] and project.database.asset(ref).source_path.read_bytes() == b"outside edit"
        assert project.database.asset_ids() == (ref,)
    else:
        assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
        clip = next(row for row in project.database.list_assets() if row.asset_type == "tc.animation_clip")
        assert project.database.dependency_edges(clip.asset_id) == ((ref, "skeleton"),)


@pytest.mark.parametrize("change", ["modified", "shared", "sidecar"])
def test_animation_undo_keeps_archive_that_is_edited_or_reused(project, tmp_path, change):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
    from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal

    method = "import_animation_interchange"
    result = execute_native_editor_operation(str(project.project_root), project.database, "native." + method,
                                             animation_args(method, tmp_path))
    archive = Path(result["result"]["source_archive"])
    if change == "modified":
        archive.write_bytes(b"edited archive")
    elif change == "sidecar":
        batches.asset_metadata_path(archive).write_bytes(b"another registration")
    else:
        other = project.create_animation_clip("Outside")
        row = project.database.asset(other.asset_id)
        project.database.register_asset(row.source_path, row.asset_type, asset_id=row.asset_id,
                                        metadata={**row.metadata, "import_source": str(archive)})
    before = project.database.list_assets()
    saved = archive.read_bytes()
    with pytest.raises(RuntimeError):
        NativeEditorUndoJournal(project.project_root, project.database).undo(result["undo_token"])
    assert archive.read_bytes() == saved and project.database.list_assets() == before


def test_animation_direct_editor_roundtrip_remaps_local_ids_and_keeps_metadata(project):
    clip = project.create_animation_clip("Base")
    space = project.create_blend_space("Travel", samples=[{"clip_asset_id": clip.asset_id, "position": [0, 1]}])
    data = project.export_animation_interchange([space.asset_id, clip.asset_id])
    original = deepcopy(data)
    receipt = project.import_animation_interchange(data)
    assert receipt["succeeded"] and data == original and json.loads(Path(receipt["source_archive"]).read_bytes()) == data
    imported = receipt["source_to_asset"]
    assert project.database.dependency_edges(imported[space.asset_id]) == ((imported[clip.asset_id], "animation_sample"),)
    assert imported[clip.asset_id] != clip.asset_id


@pytest.mark.parametrize("failure", ["archive", "document", "sidecar", "edit", "foreign"])
def test_animation_interruption_never_replays_or_claims_partial_archives(project, tmp_path, failure, monkeypatch):
    method = "convert_unity_animation"
    params = animation_args(method, tmp_path)
    reviewed = prepare_request(project, method, params)
    real = publication.write_reviewed_file
    written = []

    def interrupt(path, before, after):
        real(path, before, after)
        written.append(path)
        if len(written) == {"archive": 1, "document": 2, "sidecar": 3}.get(failure):
            raise ConnectionError("Interrupted conversion")
        if len(written) == 4 and failure == "edit":
            written[0].write_bytes(b"modified source")
        if len(written) == 4 and failure == "foreign":
            batches.asset_metadata_path(written[0]).write_bytes(b"other owner")

    monkeypatch.setattr(publication, "write_reviewed_file", interrupt)
    result, recover = dispatch(project, reviewed)
    assert written and written[0].parent.name == "Source"
    assert not project.database.asset_ids() and not result["acceptance"]["verified"]
    saved = {path: path.read_bytes() for path in written if path.is_file()}
    assert recover() != "postconditions_observed" and not project.database.asset_ids()
    assert all(p.read_bytes() == data for p, data in saved.items())
    if failure == "edit":
        assert written[0].read_bytes() == b"modified source"
    if failure == "foreign":
        assert batches.asset_metadata_path(written[0]).read_bytes() == b"other owner"


@pytest.mark.parametrize("suffix,contents", [
    (".json", '{"clips":[{"name":"Jog"}],"clips":[{"name":"Halt"}]}'),
    (".json", '{"clips":[{"name":"Jog","length":NaN}]}'),
    (".anim", '{"clips":[{"name":"Jog"}]}'),
    (".uasset", '{"clips":[{"name":"Jog"}]}'),
])
def test_animation_review_rejects_ambiguous_and_private_export_files(project, tmp_path, suffix, contents):
    path = tmp_path / ("engine" + suffix)
    path.write_text(contents, encoding="utf8")
    params = {"provider": "unity", "source_path": str(path)}
    assert not prepare_request(project, "convert_animation_export_file", params)["ready"]
    with pytest.raises(ValueError):
        project.convert_animation_export_file(**params)
    assert path.read_text(encoding="utf8") == contents and not project.database.asset_ids()
    assert not list((project.project_root / "Assets").rglob("*.json"))


def test_animation_review_inventories_nested_unity_trees_independently(project, tmp_path, monkeypatch):
    from tech_connector.game_engine.assets import animation_asset_service as animation

    translator = animation._normalize_unity

    def drop_generated_tree(payload, diagnostics):
        document = translator(payload, diagnostics)
        document["assets"] = [r for r in document["assets"] if r["type_id"] != "tc.blend_space"]
        controller = next(r for r in document["assets"] if r["type_id"] == "tc.animation_controller")
        controller["properties"]["layers"][0]["state_machine"]["states"][0]["motion"] = None
        return document

    monkeypatch.setattr(animation, "_normalize_unity", drop_generated_tree)
    method = "convert_unity_animation"
    assert not prepare_request(project, method, animation_args(method, tmp_path))["ready"]
    assert not project.database.asset_ids()


def test_animation_direct_unsupported_rows_are_preserved_but_not_verified(project):
    from tech_connector.game_engine.assets.animation_asset_service import ANIMATION_INTERCHANGE_SCHEMA

    payload = {"schema": ANIMATION_INTERCHANGE_SCHEMA, "assets": [
        {"name": "Custom", "type_id": "host.vendor.node", "source_id": "external", "properties": {"n": 5}}]}
    assert not prepare_request(project, "import_animation_interchange", {"payload": payload})["ready"]
    receipt = project.import_animation_interchange(payload)
    assert not receipt["asset_ids"] and receipt["diagnostics"][0]["code"] == "unsupported_asset_type"
    assert json.loads(Path(receipt["source_archive"]).read_bytes()) == payload


@pytest.mark.parametrize("provider", ["unity", "unreal"])
@pytest.mark.parametrize("valid", [False, True])
def test_animation_motion_objects_bind_only_resolved_clip_ids(project, provider, valid):
    key = "guid" if provider == "unity" else "object_path"
    field = "layers" if provider == "unity" else "state_machines"
    state = {"name": "Standing", "motion": {key: "wait" if valid else "unknown"}}
    payload = {"clips": [{"name": "Wait", key: "wait"}],
               "controllers": [{"name": "Scout", key: "scout", field: [{"states": [state]}]}]}
    reviewed = prepare_request(project, f"convert_{provider}_animation", {"exported_data": payload})
    if not valid:
        assert not reviewed["ready"] and not project.database.asset_ids()
        return
    result, recover = dispatch(project, reviewed)
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    ids = {row.asset_type: row.asset_id for row in project.database.list_assets()}
    assert project.database.dependency_edges(ids["tc.animation_controller"]) == ((ids["tc.animation_clip"], "clip"),)


@pytest.fixture
def simulation(project, tmp_path):
    original = tmp_path / "Weather.ma"
    original.write_bytes(b"// generated weather fixture")
    source = project.ingest_source_asset(original, type_id="tc.dcc_scene", provider="maya")
    params = {"provider": "maya", "source_asset_id": source.asset_id, "products": [
        {"name": "Water", "source_id": "flow", "type_id": "tc.simulation_cache",
         "properties": {"frame_range": [1, 72], "channels": ["height"]}},
        {"name": "Splash", "source_id": "spray", "type_id": "tc.cloth_cache",
         "source_extensions": [{"vendor": "maya", "asset_id": "host-only"}]}]}
    return params, source


@pytest.mark.parametrize("lost_reply", [True, False])
@pytest.mark.parametrize("fallback", [False, True])
def test_simulation_recovery_proves_every_product_and_dependency(project, simulation, monkeypatch, lost_reply, fallback):
    params, source = simulation
    linked = [project.create_simulation_asset("tc.emitter", name).asset_id for name in ("A", "B", "C")]
    params["products"][0]["properties"].update(
        emitter_asset_ids=linked[:1], inputs=[{"asset_id": linked[1]}], renderers=[{"material_asset_id": linked[2]}])
    if fallback:
        params["products"][0]["type_id"] = "unavailable_solver"
    reviewed = prepare_request(project, "ingest_simulation_products", params)
    execute = engine._handle_execute_dcc
    calls = []

    def run(action, context, **options):
        calls.append(action["id"])
        result = execute(action, context, **options)
        if lost_reply:
            raise ConnectionError("Reply lost after simulation ingestion.")
        return result

    monkeypatch.setattr(engine, "_handle_execute_dcc", run)
    result, recover = dispatch(project, reviewed)
    assert result["acceptance"]["verified"] == (not lost_reply), result.get("error")
    assert recover() == "postconditions_observed", result.get("error")
    products = {row.asset_type: row for row in project.database.list_assets()
                if row.asset_id not in {source.asset_id, *linked}}
    assert set(products) == {"tc.simulation_cache", "tc.cloth_cache"}
    cache = products["tc.simulation_cache"]
    cloth = products["tc.cloth_cache"]
    assert cache.revision == cloth.revision == 1
    assert set(project.database.dependency_edges(cache.asset_id)) == {
        (source.asset_id, "source"), (linked[0], "emitter"), (linked[1], "input"), (linked[2], "renderer")}
    assert project.database.dependency_edges(cloth.asset_id) == ((source.asset_id, "source"),)
    props = json.loads(cache.source_path.read_bytes())["properties"]
    assert (props["source_asset_id"], props["source_id"], props["source_provider"]) == (source.asset_id, "flow", "maya")
    assert (props["frame_range"], props["channels"]) == ([1, 72], ["height"])
    assert json.loads(cloth.source_path.read_bytes())["properties"]["source_extensions"] == params["products"][1]["source_extensions"]
    project.database.set_dependencies(cache.asset_id, [(source.asset_id, "source")])
    assert recover() != "postconditions_observed" and calls == ["convert"]


@pytest.mark.parametrize("problem", ["duplicate", "collision", "direct", "nested", "multiple", "owner", "empty"])
def test_simulation_rejects_bad_set_before_creating_any_files(project, simulation, problem):
    params, source = simulation
    first, last = params["products"]
    if problem == "duplicate":
        last["source_id"] = first["source_id"]
    elif problem == "collision":
        last.update(name=first["name"], type_id=first["type_id"])
    elif problem == "direct":
        last["properties"] = {"mesh_asset_id": "tc.asset.absent"}
    elif problem == "nested":
        last["properties"] = {"inputs": [{"asset_id": "tc.asset.absent"}]}
    elif problem == "multiple":
        last["properties"] = {"agent_asset_ids": [source.asset_id, "tc.asset.absent"]}
    elif problem == "owner":
        last["properties"] = {"source_asset_id": "tc.asset.absent"}
    else:
        params["products"] = []
    assert not prepare_request(project, "ingest_simulation_products", params)["ready"]
    if problem == "empty":
        assert not project.ingest_simulation_products(**params).asset_ids
    else:
        with pytest.raises(ValueError):
            project.ingest_simulation_products(**params)
    assert set(project.database.asset_ids()) == {source.asset_id}
    assert not (project.project_root / "Assets/Simulation/Converted").exists()


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("part", ["managed", "wrapper", "sidecar", "linked"])
def test_simulation_requires_stable_source_and_dependencies(project, simulation, when, part):
    params, source = simulation
    linked = project.create_simulation_asset("tc.emitter", "Original")
    params["products"][1]["properties"] = {"modules": [{"module_asset_id": linked.asset_id}]}
    path = {"managed": Path(source.managed_source_path), "wrapper": Path(source.wrapper_path),
            "sidecar": batches.asset_metadata_path(Path(source.wrapper_path)),
            "linked": project.database.asset(linked.asset_id).source_path}[part]
    reviewed = prepare_request(project, "ingest_simulation_products", params)
    replacement = path.with_suffix(".changed")
    changed = path.read_bytes() + (b"new revision" if part == "managed" else b"")
    replacement.write_bytes(changed)
    if when == "before":
        replacement.replace(path)
    result, recover = dispatch(project, reviewed)
    if when == "before":
        assert not result["acceptance"]["verified"]
        assert set(project.database.asset_ids()) == {source.asset_id, linked.asset_id}
    else:
        assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
        replacement.replace(path)
    assert recover() != "postconditions_observed" and path.read_bytes() == changed


def test_simulation_undo_and_redo_keep_the_registered_source(project, simulation):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
    from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal

    params, source = simulation
    params["products"][1].update(type_id="solver.custom", fallback_type_id="tc.groom_cache")
    protected = [Path(source.wrapper_path), Path(source.managed_source_path),
                 batches.asset_metadata_path(Path(source.wrapper_path))]
    original = {path: (path.stat().st_ino, path.read_bytes()) for path in protected}
    outcome = execute_native_editor_operation(str(project.project_root), project.database,
                                              "native.ingest_simulation_products", params)
    assert outcome["verified"], outcome
    result = outcome["result"]
    mapping = result["source_to_asset"]
    assert list(result["asset_ids"]) == [mapping["flow"], mapping["spray"]]
    assert list(result["warnings"]) == ["Splash: unsupported solver.custom preserved as tc.groom_cache."]
    assert project.database.asset(mapping["spray"]).asset_type == "tc.groom_cache"
    journal = NativeEditorUndoJournal(project.project_root, project.database)
    assert journal.undo(outcome["undo_token"])["verified"]
    assert set(project.database.asset_ids()) == {source.asset_id}
    assert journal.redo(outcome["undo_token"])["verified"]
    assert set(project.database.asset_ids()) == {source.asset_id, *mapping.values()}
    assert all(project.database.dependency_edges(key) == ((source.asset_id, "source"),) for key in mapping.values())
    assert {path: (path.stat().st_ino, path.read_bytes()) for path in protected} == original


@pytest.mark.parametrize("valid", [False, True])
def test_simulation_deep_graph_links_and_source_extensions(project, simulation, valid):
    params, source = simulation
    linked = project.create_simulation_asset("tc.emitter", "Wind").asset_id
    key = linked if valid else "tc.asset.unresolved"
    params["products"][1].update(type_id="tc.procedural_simulation_graph",
                                 properties={"graph": {"nodes": [{"bindings": [{"emitter_asset_ids": [key]}]}]}})
    reviewed = prepare_request(project, "ingest_simulation_products", params)
    if not valid:
        assert not reviewed["ready"]
        with pytest.raises(ValueError):
            project.ingest_simulation_products(**params)
        assert set(project.database.asset_ids()) == {source.asset_id, linked}
        return
    result, recover = dispatch(project, reviewed)
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    graph = next(row for row in project.database.list_assets() if row.asset_type == "tc.procedural_simulation_graph")
    assert set(project.database.dependency_edges(graph.asset_id)) == {(linked, "graph"), (source.asset_id, "source")}


def test_simulation_dependency_check_is_independent_of_writer(project, simulation, monkeypatch):
    from tech_connector.game_engine.assets.simulation_asset_service import SimulationAssetService

    params, source = simulation
    linked = project.create_simulation_asset("tc.emitter", "Wind").asset_id
    params["products"][0]["properties"]["inputs"] = [{"asset_id": linked}]
    monkeypatch.setattr(SimulationAssetService, "_dependency_edges", staticmethod(lambda _: [(source.asset_id, "source")]))
    assert not prepare_request(project, "ingest_simulation_products", params)["ready"]
    with pytest.raises(ValueError, match="properties or links"):
        project.ingest_simulation_products(**params)
    assert set(project.database.asset_ids()) == {source.asset_id, linked}


@pytest.mark.parametrize("failure", ["document", "sidecar", "source", "conflict"])
def test_simulation_interruption_before_registry_commit(project, simulation, monkeypatch, failure):
    params, source = simulation
    reviewed = prepare_request(project, "ingest_simulation_products", params)
    managed = Path(source.managed_source_path)
    original = managed.read_bytes()
    write = publication.write_reviewed_file
    saved = []

    def interrupt(path, before, after):
        write(path, before, after)
        saved.append(path)
        if len(saved) == {"document": 1, "sidecar": 2}.get(failure):
            raise ConnectionError("Simulated lost writer")
        if len(saved) == 3 and failure == "source":
            managed.write_bytes(b"artist change")
        if len(saved) == 3 and failure == "conflict":
            saved[0].write_bytes(b"new owner")

    monkeypatch.setattr(publication, "write_reviewed_file", interrupt)
    result, recover = dispatch(project, reviewed)
    assert saved and not result["acceptance"]["verified"]
    assert set(project.database.asset_ids()) == {source.asset_id}
    assert managed.read_bytes() == (b"artist change" if failure == "source" else original)
    assert recover() != "postconditions_observed"
    # Reconciliation only observes. A writable reopen can reclaim the proven files.
    reopened = open_editor_api(project.project_root)
    assert set(reopened.database.asset_ids()) == {source.asset_id}
    if failure == "conflict":
        assert saved[0].read_bytes() == b"new owner" and reopened.database.creation_recovery_pending
    else:
        assert not reopened.database.creation_recovery_pending
        assert not any(path.exists() for path in saved)


def test_simulation_direct_existing_scene_and_fallback_have_original_receipt_contract(project):
    source = project.create_asset("tc.dcc_scene", "Storm")
    receipt = project.ingest_simulation_products("houdini", source.asset_id, [
        {"name": "Rain", "type_id": "tc.emitter"},
        {"source_id": "storm/foam", "type_id": "custom", "fallback_type_id": "also_unknown"}])
    assert receipt.asset_ids == (receipt.source_to_asset["Rain"], receipt.source_to_asset["storm/foam"])
    assert receipt.warnings == ("1: unsupported custom preserved as tc.simulation_cache.",)
    assert all(project.database.dependency_edges(key) == ((source.asset_id, "source"),) for key in receipt.asset_ids)
    assert project.database.asset(receipt.asset_ids[-1]).asset_type == "tc.simulation_cache"


@pytest.mark.parametrize("part", ["document", "sidecar", "registered"])
def test_simulation_preserves_occupied_destination_of_last_product(project, simulation, part):
    params, source = simulation
    params["folder"] = "Assets/FX/Weather"
    if part == "registered":
        project.create_simulation_asset("tc.cloth_cache", "Splash", folder=params["folder"])
    else:
        plan = batches.Review(project.project_root, "ingest_simulation_products", params)
        path = list(plan.documents)[-1]
        assert path.parent == project.project_root / params["folder"]
        path.parent.mkdir(parents=True)
        if part == "sidecar":
            path = batches.asset_metadata_path(path)
        path.write_bytes(b"existing artist work")

    def inventory():
        return {p: (p.stat().st_ino, p.read_bytes()) for folder in ("Assets", "SourceContent")
                for p in (project.project_root / folder).rglob("*") if p.is_file()}

    trusted, originals = set(project.database.asset_ids()), inventory()
    assert source.asset_id in trusted
    assert not prepare_request(project, "ingest_simulation_products", params)["ready"]
    with pytest.raises((FileExistsError, ValueError)):
        project.ingest_simulation_products(**params)
    assert set(project.database.asset_ids()) == trusted and inventory() == originals


@pytest.mark.parametrize("replace_before_review", [False, True])
def test_simulation_managed_input_cannot_be_substituted(project, simulation, replace_before_review):
    import os

    params, source = simulation
    path = Path(source.managed_source_path)
    original = path.stat()
    replacement = path.with_suffix(".substitute")
    if replace_before_review:
        replacement.write_bytes(b"x" * original.st_size)
    else:
        reviewed = prepare_request(project, "ingest_simulation_products", params)
        replacement.write_bytes(path.read_bytes())
    os.utime(replacement, ns=(original.st_atime_ns, original.st_mtime_ns))
    replacement.replace(path)
    assert path.stat().st_ino != original.st_ino and path.stat().st_mtime_ns == original.st_mtime_ns
    if replace_before_review:
        assert not prepare_request(project, "ingest_simulation_products", params)["ready"]
        with pytest.raises(ValueError, match="managed simulation source"):
            project.ingest_simulation_products(**params)
    else:
        result, recover = dispatch(project, reviewed)
        assert not result["acceptance"]["verified"] and recover() != "postconditions_observed"
    assert set(project.database.asset_ids()) == {source.asset_id}


def test_simulation_provenance_retains_managed_source_after_external_export_removed(project, simulation):
    params, source = simulation
    reviewed = prepare_request(project, "ingest_simulation_products", params)
    Path(source.source_path).unlink()
    result, recover = dispatch(project, reviewed)
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    assert Path(source.managed_source_path).read_bytes() == b"// generated weather fixture"
