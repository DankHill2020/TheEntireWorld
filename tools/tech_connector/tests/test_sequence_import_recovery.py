"""Verify complete saved Level Sequence sets across interruption, retry and competing saves."""
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.assets.sequence_asset_service import new_section
from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.project_edit import publication
from tech_connector.services.submission_recovery import prepare_submission
from tech_connector.tests.test_asset_batch_recovery import dispatch, plan
from tech_connector.tests.test_source_import_recovery import replace_identical


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path / "history")
    return open_editor_api(tmp_path / "Project")


CREATE = "import_level_sequence_interchange"
RETRY = "retry_failed_level_sequence_interchange"


def request(method):
    master = {
        "id": "intro", "name": "Opening", "display_rate": 24, "playback_end": 132, "playback_start": 12,
        "tracks": [{"type": "sub_sequence", "sections": [new_section("Take", 12, 84, asset_id="shot")]}],
    }
    child = {
        "id": "shot", "name": "Wide", "display_rate": 30, "playback_end": 176,
        "bindings": [{"name": "Actor"}, {"name": "Camera", "id": "cam01", "object_path": "/Game/Camera"}],
        "tracks": [{"type": "camera_cut", "binding_id": "cam01",
                    "sections": [new_section("Wide", 0, 30, asset_id="cam01")]}],
    }
    result = {"document": {"level_sequences": [master, child]}}
    if method == RETRY:
        result["document"]["level_sequences"].append({"id": "untouched", "name": "Keep", "display_rate": 0})
        result["previous_result"] = {"failed": [{"id": "intro"}, {"id": "shot"}]}
    return result


def review(api, method, params):
    graph = plan(api, method)
    graph["actions"][0]["args"]["params"] = params
    return prepare_submission(graph, project_root=str(api.project_root))


@pytest.mark.parametrize("method", [CREATE, RETRY])
@pytest.mark.parametrize("lost", [False, True])
def test_reconcile_saved_timeline_graph_without_replaying(project, method, lost, monkeypatch):
    params = request(method)
    approved = review(project, method, params)
    assert approved["ready"], approved
    execute = engine._handle_execute_dcc
    calls = []

    def writer(action, context, **options):
        calls.append(action["id"])
        result = execute(action, context, **options)
        if lost:
            raise ConnectionError("Saved without a reply")
        return result

    monkeypatch.setattr(engine, "_handle_execute_dcc", writer)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (not lost), result.get("error")
    rows = {r.source_path.name.casefold(): r for r in project.database.list_assets()}
    assert set(rows) == {"opening.sequence.tcasset", "wide.sequence.tcasset"}
    master, child = rows["opening.sequence.tcasset"], rows["wide.sequence.tcasset"]
    assert master.revision == child.revision == 1
    assert project.database.dependencies(master.asset_id) == (child.asset_id,)
    assert not project.database.dependencies(child.asset_id)
    values = project.get_level_sequence(master.asset_id)
    assert values["playback_range"] == {"start": 12, "end": 132}
    assert values["display_rate"]["numerator"] == 24
    assert values["tracks"][0]["sections"][0]["asset_id"] == child.asset_id
    assert values["source_extensions"][0]["payload"] == params["document"]["level_sequences"][0]
    camera = project.get_level_sequence(child.asset_id)
    assert camera["bindings"][1]["id"] == camera["tracks"][0]["sections"][0]["asset_id"] == "cam01"
    assert all(not project.validate_level_sequence(r.asset_id) for r in rows.values())
    assert recover() == recover() == "postconditions_observed"
    replace_identical(child.source_path)
    assert recover() != "postconditions_observed"
    assert calls == ["create"]


@pytest.mark.parametrize("kind", ["camera", "duplicate", "cycle", "alias", "invalid", "external", "wrong_type", "empty"])
def test_invalid_batch_is_rejected_before_the_first_default_asset(project, kind):
    params = request(CREATE)
    rows = params["document"]["level_sequences"]
    master, child = rows
    if kind == "duplicate":
        child["id"] = "intro"
    elif kind == "camera":
        child["bindings"].pop()
    elif kind == "cycle":
        child["tracks"] = [{"type": "sub_sequence", "sections": [new_section("Back", 1, 10, asset_id="intro")]}]
    elif kind == "alias":
        master["name"], child["name"] = "Take A", "take_A"
    elif kind == "invalid":
        child["playback_end"] = 0
    elif kind in ("external", "wrong_type"):
        key = "tc.asset.absent" if kind == "external" else project.create_asset("tc.material", "Surface").asset_id
        master["tracks"][0]["sections"][0]["asset_id"] = key
    else:
        rows.clear()
    before = project.database.list_assets()
    assert not review(project, CREATE, params)["ready"]
    with pytest.raises(ValueError):
        project.import_level_sequence_interchange(**params)
    assert not list(project.project_root.rglob("*.sequence.tcasset"))
    assert project.database.list_assets() == before and not project.database.pending_asset_sets()


@pytest.mark.parametrize("ids", [("missing",), ("shot", "ambiguous")])
def test_retry_only_accepts_each_selected_source_once(project, ids):
    params = request(RETRY)
    params["previous_result"] = {"failed": [{"id": key} for key in ids]}
    params["document"]["level_sequences"].extend([{"id": "ambiguous", "name": name} for name in ("A", "B")])
    assert not review(project, RETRY, params)["ready"]
    with pytest.raises(ValueError):
        project.retry_failed_level_sequence_interchange(**params)
    assert not project.database.asset_ids()


def test_empty_retry_keeps_ordinary_skip_semantics(project):
    params = request(RETRY)
    params["previous_result"] = {"failed": [{"id": "master_sequence"}]}
    assert not review(project, RETRY, params)["ready"]
    assert project.retry_failed_level_sequence_interchange(**params)["status"] == "skipped"
    assert not project.database.asset_ids()


@pytest.mark.parametrize("change", ["source", "sidecar", "target", "after"])
def test_review_pins_existing_sub_sequence_and_destinations(project, change):
    seed = project.import_level_sequence_interchange({"name": "Earlier", "playback_end": 200})
    linked = project.database.asset(seed["asset_ids"][0])
    params = request(CREATE)
    params["document"]["level_sequences"][0]["tracks"][0]["sections"][0]["asset_id"] = linked.asset_id
    approved = review(project, CREATE, params)
    assert approved["ready"]
    if change == "after":
        result, recover = dispatch(project, approved)
        assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
        replace_identical(linked.source_path)
        assert recover() != "postconditions_observed"
        return
    if change == "target":
        other = linked.source_path.with_name("Opening.sequence.tcasset")
        other.write_bytes(b"peer")
    else:
        replace_identical(linked.source_path if change == "source" else Path(str(linked.source_path) + ".tcmeta"))
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"] and recover() != "postconditions_observed"
    assert project.database.list_assets() == [linked]
    assert not linked.source_path.with_name("Wide.sequence.tcasset").exists()
    if change == "target":
        assert other.read_bytes() == b"peer"


@pytest.mark.parametrize("index", [1, 2, 3, 4])
@pytest.mark.parametrize("conflict", [False, True])
def test_reopen_checks_complete_reservation_before_reclaiming_partial_files(project, index, conflict, monkeypatch):
    publish = publication._publish_if_vacant
    moved = []

    def stop(stage, destination):
        publish(stage, destination)
        if destination.is_relative_to(project.project_root / "Assets"):
            moved.append(destination)
            if len(moved) == index:
                raise KeyboardInterrupt("Connection interrupted during publication")

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(publication, "_publish_if_vacant", stop)
        project.import_level_sequence_interchange(**request(CREATE))
    assert len(moved) == index and not project.database.list_assets()
    assert json.loads(moved[0].read_bytes())["properties"]["tracks"][0]["binding_id"] == "cam01"
    if conflict:
        replace_identical(moved[-1])
    before = [(p.stat().st_ino, p.read_bytes()) for p in moved]
    for attempt in range(2):
        api = open_editor_api(project.project_root)
        statuses = [r["status"] for r in api.assets.creation_recovery]
        assert not api.database.list_assets()
        if conflict:
            assert statuses == ["inspection_required"]
            assert before == [(p.stat().st_ino, p.read_bytes()) for p in moved]
        else:
            assert statuses == ([] if attempt else ["restored"])
            assert not any(p.exists() for p in moved)


@pytest.mark.parametrize("method", [CREATE, RETRY])
def test_native_undo_redo_preserves_order_ids_and_references(project, method):
    args = request(method)
    result = execute_native_editor_operation(str(project.project_root), project.database, "native." + method, args)
    assert result["verified"] and result["undo_available"]
    master, child = result["result"]["asset_ids"]
    history = NativeEditorUndoJournal(project.project_root, project.database)
    history.undo(result["undo_token"])
    assert not project.database.asset_ids()
    history.redo(result["undo_token"])
    assert project.database.dependencies(master) == (child,)
    assert project.get_level_sequence(master)["tracks"][0]["sections"][0]["asset_id"] == child


def test_retry_by_name_does_not_select_an_unrelated_matching_id(project):
    params = {"document": {"level_sequences": [
        {"id": "Wide", "name": "Opening", "tracks": []},
        {"id": "s2", "name": "Wide", "tracks": []},
    ]}, "previous_result": {"failed": [{"name": "Wide"}]}}
    approved = review(project, RETRY, params)
    assert approved["ready"]
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    only, = project.database.list_assets()
    assert only.source_path.name.casefold() == "wide.sequence.tcasset"
    assert json.loads(only.source_path.read_bytes())["properties"]["source_extensions"][0]["payload"]["id"] == "s2"


@pytest.mark.parametrize("bad", [None, {}, {"name": "Wide"}, {"id": "missing"}])
def test_no_partial_retry_when_the_failure_list_is_ambiguous(project, bad):
    params = request(RETRY)
    params["previous_result"] = {"failed": [{"id": "shot"}, bad]}
    assert not review(project, RETRY, params)["ready"]
    assert not project.database.list_assets()


def test_interchange_preserves_the_timing_and_every_canonical_track_type(project):
    from tech_connector.game_engine.assets.sequence_asset_service import (
        TRACK_DEFINITIONS, native_to_unreal_level_sequence, unreal_level_sequence_to_native,
    )

    values = {"display_rate": {"numerator": 24000, "denominator": 1001}, "tick_resolution": 48000,
              "playback_range": {"start": 2, "end": 242},
              "tracks": [{"type": key} for key in TRACK_DEFINITIONS]}
    source = native_to_unreal_level_sequence(values)
    timeline = unreal_level_sequence_to_native(source)
    assert [row["type"] for row in timeline["tracks"]] == list(TRACK_DEFINITIONS)
    assert timeline["display_rate"] == values["display_rate"] and timeline["tick_resolution"] == 48000
    approved = review(project, CREATE, {"document": source})
    assert approved["ready"]
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    only, = project.database.list_assets()
    saved = json.loads(only.source_path.read_bytes())["properties"]
    assert saved["display_rate"] == values["display_rate"] and saved["tick_resolution"] == 48000
    assert saved["playback_range"] == values["playback_range"]
    assert [row["type"] for row in saved["tracks"]] == list(TRACK_DEFINITIONS)


@pytest.mark.parametrize("document", [
    {}, {"timelines": []}, {"tracks": [], "tick_resolution": -1},
    {"display_rate": "1/0"}, {"display_rate": {"numerator": -1, "denominator": -2}},
    {"bindings": [{"id": "a", "parent_binding_id": "b"}, {"id": "b", "parent_binding_id": "a"}]},
    {"tracks": [{"type": "camera_cut", "sections": [new_section("Unbound", 0, 10)]}]},
])
def test_unresolved_timeline_does_not_create_a_placeholder(project, document):
    assert not review(project, CREATE, {"document": document})["ready"]
    assert not project.database.list_assets()


@pytest.mark.parametrize("kind", ["level_visibility", "MovieSceneLevelVisibilityTrack"])
def test_level_visibility_requires_a_level_not_a_material(project, kind):
    key = project.create_asset("tc.material", "Surface").asset_id
    document = {"tracks": [{"type": kind, "sections": [new_section("Wrong", 0, 1, asset_id=key)]}]}
    assert not review(project, CREATE, {"document": document})["ready"]

def test_camera_cut_can_inherit_track_camera_without_altering_the_source(project):
    from tech_connector.game_engine.assets.sequence_asset_service import build_render_jobs

    row = request(CREATE)["document"]["level_sequences"][1]
    row["tracks"][0]["sections"][0].pop("asset_id")
    approved = review(project, CREATE, {"document": row})
    assert approved["ready"]
    result, _ = dispatch(project, approved)
    assert result["acceptance"]["verified"]
    only, = project.database.list_assets()
    values = json.loads(only.source_path.read_bytes())["properties"]
    assert build_render_jobs(values)[0]["camera_binding_id"] == "cam01"
    assert "asset_id" not in values["source_extensions"][0]["payload"]["tracks"][0]["sections"][0]
