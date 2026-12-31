"""Approval, publication and recovery of complete Garden validation scenes."""
from copy import deepcopy
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from tech_connector.game_engine.assets import validation_world_service as worlds
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.assets.validation_world_service import METHOD, WorldReview
from tech_connector.game_engine.authoring.level_actor_authoring_service import LevelActorAuthoringService
from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.project_edit import publication
from tech_connector.tests.test_asset_batch_recovery import dispatch
from tech_connector.tests.test_sequence_import_recovery import review
from tech_connector.tests.test_source_import_recovery import replace_identical


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path / "history")
    return open_editor_api(tmp_path / "Project")


def request():
    return {"name": "Studio", "folder": "Assets/Tests", "spawn_actors": [
        {"name": "North", "type": "empty", "location": [1, 2, 3], "select_created": True},
        {"name": "North", "actor_type": "cube", "location": [5, 5, 5],
         "rotation": [15, -30, 22.5], "scale": [0, 1.5, 2]},
        {"type": "Point Light"}, {"type": "directional_light"}, {"actor_type": "camera"},
        {"type": "player_start", "select_created": True}, {"type": "trigger"},
    ], "test_steps": ["Inspect framing", {"instruction": "Inspect scale", "expected": "twice as tall"}]}


def scene(path):
    with ZipFile(path) as archive:
        assert archive.namelist() == ["manifest.json"]
        return json.loads(archive.read("manifest.json"))


def check_world(project, record):
    assert (record.asset_type, record.revision) == ("tc.level", 1)
    assert record.source_path == project.project_root / "Assets/Tests/Studio.tcscene"
    assert not project.database.dependency_edges(record.asset_id)
    saved = scene(record.source_path)
    world = saved["metadata"]["runtime_world"]
    actors = world["entities"]
    assert saved["name"] == "Studio" and saved["scene_id"]
    assert tuple(actors) == project.level_actors(record.asset_id)
    assert [actor["name"] for actor in actors] == [
        "North", "North_2", "PointLight", "DirectionalLight", "CameraActor", "PlayerStart", "TriggerVolume"]
    ids = [row["entity_id"] for row in actors]
    components = [component["component_id"] for actor in actors for component in actor["components"]]
    assert len(set(ids)) == 7 and len(set(components)) == 14
    assert all(key.startswith("actor-") for key in ids)
    assert all(key.startswith("component-") for key in components)
    assert world["editor_selected_actor_ids"] == [ids[5]]
    assert tuple(project.selected_level_actors(record.asset_id)) == (actors[5],)
    assert actors[0]["transform"]["position"] == [1.0, 2.0, 3.0]
    assert actors[1]["transform"] == {"position": [5.0] * 3, "rotation": [15.0, -30.0, 22.5],
                                      "scale": [0.001, 1.5, 2.0]}
    assert actors[1]["render"] == {"mesh": "builtin:cube", "base_color": [0.5] * 3, "roughness": 0.65}
    assert actors[1]["collider"] == {"shape": "box", "half_extents": [0.5] * 3, "layer": 2}
    assert [actor["light"]["intensity"] for actor in actors[2:4]] == [1000.0, 10.0]
    assert actors[4]["camera"] == {"near_clip": 10.0, "far_clip": 100000.0, "fov_degrees": 60.0}
    assert actors[5]["spawn_point"] == {"enabled": True, "player_index": 0}
    assert actors[6]["collision"] == {"shape": "box", "is_trigger": True, "size": [100.0] * 3}
    assert set(saved["metadata"]) == {"runtime_world"}
    return actors


@pytest.mark.parametrize("lost", [False, True])
def test_full_world_survives_restart_and_missing_reply(project, monkeypatch, lost):
    approved = review(project, METHOD, request())
    assert approved["ready"], approved
    assert "state:garden.creation.v1" in approved["readers"]["create"]
    assert not project.database.asset_ids() and not (project.project_root / "Assets/Tests").exists()
    execute = engine._handle_execute_dcc
    calls = []

    def run(action, context, **options):
        calls.append(action["id"])
        value = execute(action, context, **options)
        if lost:
            raise ConnectionError("World committed without acknowledgement.")
        return value

    monkeypatch.setattr(engine, "_handle_execute_dcc", run)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (not lost), result.get("error")
    row, = project.database.list_assets()
    actors = check_world(project, row)
    for _ in range(2):
        reopened = open_editor_api(project.project_root)
        assert check_world(reopened, reopened.database.asset(row.asset_id)) == actors
        assert recover() == "postconditions_observed"
    assert calls == ["create"]


def test_native_receipt_and_undo_redo_cover_all_actors_and_selection(project):
    params = request()
    original = deepcopy(params)
    outcome = execute_native_editor_operation(str(project.project_root), project.database, "native." + METHOD, params)
    assert outcome["verified"] and outcome["undo_available"], outcome
    assert params == original
    result = outcome["result"]
    row, = project.database.list_assets()
    actors = check_world(project, row)
    assert result["status"] == "created" and result["level_asset_id"] == row.asset_id
    assert result["actors"] == actors
    assert result["test_steps"] == [{"instruction": "Inspect framing"}, original["test_steps"][1]]
    for index, creation in enumerate(result["creation_results"]):
        assert creation["actor"] == actors[index]
        assert creation["actor_ids"] == [actors[index]["entity_id"]]
        assert creation["level_asset_id"] == row.asset_id and creation["changed_count"] == 1
        assert creation["selected"] == (index in (0, 5))
    journal = NativeEditorUndoJournal(project.project_root, project.database)
    path = row.source_path
    initial = path.read_bytes()
    assert journal.undo(outcome["undo_token"])["verified"]
    assert not path.exists() and not Path(str(path) + ".tcmeta").exists() and not project.database.asset_ids()
    assert journal.redo(outcome["undo_token"])["verified"]
    assert path.read_bytes() == initial and project.level_actors(row.asset_id) == tuple(actors)


def test_empty_world_keeps_defaults_and_direct_undo(project):
    result = project.create_validation_world()
    assert result["actors"] == result["test_steps"] == result["creation_results"] == []
    path = Path(result["path"])
    assert path == project.project_root / "Assets/Developers/AI_Validation/Disposable_TestMap.tcscene"
    assert scene(path)["metadata"] == {}
    assert project.assets.undo_label == "Create Validation World"
    project.assets.undo_last()
    assert not path.exists() and not project.database.list_assets() and not project.assets.can_undo


@pytest.mark.parametrize("spec", [
    {"type": "unavailable"}, {"type": "cube", "actor_type": "camera"}, {"type": "cube", "material": "Gold"},
    {"entity_id": "foreign"}, {"location": [1, 2]}, {"rotation": "123"}, {"scale": [1, True, 2]},
    {"select_created": "false"}, {"name": 9}, "cube",
])
def test_bad_late_actor_is_rejected_before_creating_the_level(project, spec):
    params = request()
    params["spawn_actors"].append(spec)
    assert not review(project, METHOD, params)["ready"]
    with pytest.raises(ValueError):
        project.create_validation_world(**params)
    assert not project.database.list_assets() and not project.assets.can_undo
    assert not (project.project_root / "Assets/Tests").exists()


@pytest.mark.parametrize("field,value", [
    ("folder", "../Other"), ("folder", ".tech_connector/other"), ("folder", ".git/objects"),
    ("name", ""), ("spawn_actors", {}), ("test_steps", "Run"), ("test_steps", [5]), ("unknown", True),
])
def test_unsupported_request_is_not_reviewed_as_an_empty_level(project, field, value):
    params = {field: value}
    assert not review(project, METHOD, params)["ready"]
    with pytest.raises((TypeError, ValueError)):
        project.create_validation_world(**params)
    assert not project.database.asset_ids()


def test_wrong_actor_from_placement_service_never_reaches_disk(project, monkeypatch):
    params = request()
    approved = review(project, METHOD, params)
    assert approved["ready"]
    create = LevelActorAuthoringService.create_actor

    def wrong(service, *args, **options):
        options["location"] = [999.0, 0.0, 0.0]
        return create(service, *args, **options)

    monkeypatch.setattr(LevelActorAuthoringService, "create_actor", wrong)
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"] and recover() != "postconditions_observed"
    assert not project.database.asset_ids() and not (project.project_root / "Assets/Tests").exists()


def test_rebuilt_approval_pins_scene_ids_and_separates_test_instructions(project):
    first = WorldReview(project.project_root, METHOD, request())
    replay = WorldReview(project.project_root, METHOD, request(), first.publication)
    assert replay.expected() == first.expected() and replay.matches_result(first.conversion)
    assert replay.identities == first.identities and replay.documents == first.documents
    changed = request()
    changed["test_steps"] = ["A different instruction"]
    other = WorldReview(project.project_root, METHOD, changed, first.publication)
    assert first.expected() != other.expected() and not first.matches_result(other.conversion)
    assert first.documents == other.documents
    assert not project.database.asset_ids()


@pytest.mark.parametrize("cut", ["level", "sidecar"])
@pytest.mark.parametrize("peer", [False, True])
def test_interrupted_publication_never_registers_a_partial_level(project, monkeypatch, cut, peer):
    approved = review(project, METHOD, request())
    assert approved["ready"]
    write = publication.write_reviewed_file
    saved = []

    def stop(path, before, after):
        write(path, before, after)
        saved.append(path)
        if len(saved) == 1:
            assert len(scene(path)["metadata"]["runtime_world"]["entities"]) == 7
        if len(saved) == (1 if cut == "level" else 2):
            if peer:
                saved[0].write_bytes(b"artist revision")
            raise InterruptedError("Stopped before registry commit")

    monkeypatch.setattr(publication, "write_reviewed_file", stop)
    result, recover = dispatch(project, approved)
    assert len(saved) == (1 if cut == "level" else 2)
    assert not result["acceptance"]["verified"] and not project.database.asset_ids()
    assert recover() != "postconditions_observed"
    for _ in range(2):
        fresh = open_editor_api(project.project_root)
        assert not fresh.database.asset_ids()
        if peer:
            assert fresh.database.creation_recovery_pending and saved[0].read_bytes() == b"artist revision"
        else:
            assert not any(p.exists() for p in saved) and not fresh.database.creation_recovery_pending


@pytest.mark.parametrize("part", ["level", "sidecar"])
@pytest.mark.parametrize("when", ["before", "after"])
def test_foreign_level_or_sidecar_is_never_claimed(project, part, when):
    params = request()
    approved = review(project, METHOD, params)
    assert approved["ready"]
    target = project.project_root / "Assets/Tests/Studio.tcscene"
    path = target if part == "level" else Path(str(target) + ".tcmeta")
    if when == "before":
        path.parent.mkdir(parents=True)
        path.write_bytes(b"peer")
    result, recover = dispatch(project, approved)
    if when == "before":
        assert not result["acceptance"]["verified"] and not project.database.asset_ids()
        assert path.read_bytes() == b"peer"
    else:
        assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
        replace_identical(path)
    before = path.stat().st_ino, path.read_bytes()
    assert recover() != "postconditions_observed"
    assert (path.stat().st_ino, path.read_bytes()) == before


@pytest.mark.parametrize("failure", ["invalid", "placeholder", "selection", "name", "in_place"])
def test_incomplete_serializer_cannot_define_its_own_success(project, failure, monkeypatch):
    archive = worlds._archive

    def broken(document):
        if failure == "invalid":
            return b"not a level"
        if failure == "in_place":
            document.metadata["runtime_world"]["entities"][0]["transform"]["position"][1] = -9.0
            return archive(document)
        altered = deepcopy(document)
        if failure == "placeholder":
            altered.metadata.clear()
        elif failure == "selection":
            altered.metadata["runtime_world"]["editor_selected_actor_ids"] = []
        else:
            altered.name = "Wrong level"
        return archive(altered)

    monkeypatch.setattr(worlds, "_archive", broken)
    assert not review(project, METHOD, request())["ready"]
    with pytest.raises(ValueError):
        project.create_validation_world(**request())
    assert not project.database.asset_ids() and not (project.project_root / "Assets/Tests").exists()


@pytest.mark.parametrize("changed", ["instructions", "actor", "selection"])
def test_changed_request_cannot_inherit_approval(project, changed):
    approved = WorldReview(project.project_root, METHOD, request())
    params = request()
    if changed == "instructions":
        params["test_steps"] = ["Check a different feature"]
    elif changed == "actor":
        params["spawn_actors"][-1]["name"] = "Replacement"
    else:
        params["spawn_actors"][-1]["select_created"] = True
    with pytest.raises(ValueError), approved.guard():
        project.create_validation_world(**params)
    assert not project.database.asset_ids() and not (project.project_root / "Assets/Tests").exists()


@pytest.mark.parametrize("change", ["world", "level", "sidecar"])
def test_direct_undo_preserves_changes_from_another_editor(project, change):
    receipt = project.create_validation_world(**request())
    key = receipt["level_asset_id"]
    path = Path(receipt["path"])
    sidecar = Path(str(path) + ".tcmeta")
    if change == "world":
        open_editor_api(project.project_root).create_level_actor(key, "empty", name="Newer actor")
    else:
        replace_identical(path if change == "level" else sidecar)
    record = project.database.asset(key)
    initial = [(p.stat().st_ino, p.read_bytes()) for p in (path, sidecar)]
    with pytest.raises(RuntimeError):
        project.assets.undo_last()
    assert project.database.asset(key) == record
    assert [(p.stat().st_ino, p.read_bytes()) for p in (path, sidecar)] == initial


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_instructions_or_transforms_fail_before_writing(project, bad):
    with pytest.raises(ValueError):
        project.create_validation_world(test_steps=[{"threshold": bad}])
    with pytest.raises(ValueError):
        project.create_validation_world(spawn_actors=[{"type": "cube", "scale": [1, 1, bad]}])
    assert not project.database.asset_ids()


def test_unselected_actors_use_default_names_and_their_ids_remain_distinct(project):
    specs = [{"type": "empty"}, {"actor_type": "empty"}, {"name": "EmptyActor"}]
    first = project.create_validation_world("Test Map", spawn_actors=specs)
    second = project.create_validation_world("Test Map", folder="Assets/Other", spawn_actors=specs)
    assert first["level_asset_id"] != second["level_asset_id"]
    assert scene(first["path"])["scene_id"] != scene(second["path"])["scene_id"]
    assert not project.selected_level_actors(first["level_asset_id"])
    assert [actor["name"] for actor in first["actors"]] == ["EmptyActor", "EmptyActor_2", "EmptyActor_3"]
    for result in (first, second):
        for actor, placement in zip(result["actors"], result["creation_results"]):
            assert placement["actor_ids"] == (actor["entity_id"],) and not placement["selected"]
    assert len({row["entity_id"] for receipt in (first, second) for row in receipt["actors"]}) == 6
    project.assets.undo_last()
    assert project.database.asset_ids() == (first["level_asset_id"],)
    assert Path(first["path"]).exists() and not Path(second["path"]).exists()


def test_nonstring_instruction_keys_cannot_change_the_serialized_receipt(project):
    with pytest.raises(ValueError, match="string names"):
        project.create_validation_world(test_steps=[{"instruction": "Inspect", "expected": {1: "ready"}}])
    assert not project.database.asset_ids()


@pytest.mark.parametrize("conflict", [False, True])
def test_failure_after_registration_before_commit_is_recoverable(project, monkeypatch, conflict):
    from tech_connector.game_engine.assets.asset_database_service import _RecoveryBatch

    approved = review(project, METHOD, request())
    assert approved["ready"]
    record_publication = _RecoveryBatch.record_publication
    observed = []

    def fail(batch, marker, revision):
        record_publication(batch, marker, revision)
        row, = batch.list_assets()
        observed.append((row.source_path, len(scene(row.source_path)["metadata"]["runtime_world"]["entities"])))
        if conflict:
            Path(str(row.source_path) + ".tcmeta").write_bytes(b"peer metadata")
        raise InterruptedError("Lost the publisher before the registry transaction committed")

    monkeypatch.setattr(_RecoveryBatch, "record_publication", fail)
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"] and not project.database.asset_ids()
    (path, count), = observed
    assert count == 7 and recover() != "postconditions_observed"
    assert project.database.pending_asset_sets()
    fresh = open_editor_api(project.project_root)
    assert not fresh.database.asset_ids()
    sidecar = Path(str(path) + ".tcmeta")
    if conflict:
        assert sidecar.read_bytes() == b"peer metadata" and path.exists()
        assert fresh.database.creation_recovery_pending
    else:
        assert not path.exists() and not sidecar.exists()
        assert not fresh.database.pending_asset_sets()
