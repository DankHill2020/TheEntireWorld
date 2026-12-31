"""Offline regressions for shared Garden editor documents and handoffs."""

import json
import os
from pathlib import Path

import pytest

from tech_connector.game_engine.assets import AssetDatabase, AssetOperationsService
from tech_connector.game_engine.assets.asset_metadata_service import asset_metadata_path
from tech_connector.ui.game_engine.asset_editor_session import AssetEditorSession


def _linked_assets(root):
    db = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
    operations = AssetOperationsService(root, db)
    materials = [operations.create_asset("tc.material", label).asset_id for label in ("Brass", "Clay")]
    owners = []
    for name in ("Door", "Desk"):
        owner = operations.create_asset(
            "tc.material_instance", name, properties={"parent_material_id": materials[0], "memo": "artist"},
        ).asset_id
        db.set_dependencies(owner, [(materials[0], "parent")])
        owners.append(owner)
    return db, operations, *materials, sorted(owners)


def _snapshot(db):
    return {r.asset_id: (r, r.source_path.read_bytes(), asset_metadata_path(r.source_path).read_bytes(),
                         db.dependency_edges(r.asset_id)) for r in db.list_assets()}


@pytest.mark.parametrize("delete", [False, True])
@pytest.mark.parametrize("conflict", ["registered", "sidecar", "unindexed", "edges", "missing", "none"])
def test_undo_relink_checks_all_owners_before_writing(tmp_path, delete, conflict):
    db, ops, old, new, owners = _linked_assets(tmp_path)
    original = _snapshot(db)
    if delete:
        receipt = ops.delete_asset(old, replacement_asset_id=new)
        assert db.asset(old) is None
    else:
        receipt = ops.replace_asset_references(old, new)
        assert receipt.authored_replacements == 2
    for owner in owners:
        assert db.dependency_edges(owner) == ((new, "parent"),)
        assert json.loads(db.asset(owner).source_path.read_bytes())["properties"]["parent_material_id"] == new
    if conflict == "none":
        ops.undo_last()
        restored = _snapshot(db)
        assert original.keys() == restored.keys()
        assert all(restored[k][1:] == original[k][1:] for k in original)
        return

    record = db.asset(owners[-1])
    path = record.source_path
    if conflict == "registered":
        props = json.loads(path.read_bytes())["properties"]
        db.write_properties(record, {**props, "memo": "another artist"})
        db.register_asset(path, record.asset_type, asset_id=record.asset_id, metadata=record.metadata,
                          dependencies=db.dependency_edges(record.asset_id))
    elif conflict == "sidecar":
        sidecar = asset_metadata_path(path)
        sidecar.write_bytes(sidecar.read_bytes() + b" ")
    elif conflict == "edges":
        db.set_dependencies(record.asset_id, [(new, "other")])
    elif conflict == "unindexed":
        path.write_bytes(path.read_bytes() + b" ")
    elif conflict == "missing":
        db.unregister_asset(record.asset_id)
    expected = _snapshot(db)
    label = ops.undo_label
    with pytest.raises((ValueError, OSError)):
        ops.undo_last()
    assert ops.undo_label == label and _snapshot(db) == expected
    if delete:
        assert Path(receipt.trash_path).is_file()


def test_undo_delete_never_overwrites_an_occupied_sidecar_and_can_retry(tmp_path):
    db, ops, old, new, _ = _linked_assets(tmp_path)
    receipt = ops.delete_asset(old, replacement_asset_id=new)
    sidecar = asset_metadata_path(receipt.original_path)
    sidecar.write_bytes(b"new owner")
    with pytest.raises(FileExistsError):
        ops.undo_last()
    assert sidecar.read_bytes() == b"new owner" and db.asset(old) is None
    sidecar.unlink()
    assert ops.undo_last().asset_id == old


@pytest.mark.parametrize("undo", [False, True])
def test_exception_mid_relink_restores_original_files_and_registry(tmp_path, monkeypatch, undo):
    from tech_connector.services.project_edit import publication

    db, ops, old, new, owners = _linked_assets(tmp_path)
    if undo:
        ops.delete_asset(old, replacement_asset_id=new)
    original = _snapshot(db)
    publish = publication._publish_if_vacant
    last = db.asset(owners[-1]).source_path
    failed = []

    def fail_once(source, destination):
        if destination == last and not failed:
            failed.append(True)
            raise OSError("simulated publication interruption")
        publish(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(publication, "_publish_if_vacant", fail_once)
        with pytest.raises(OSError, match="simulated publication"):
            ops.undo_last() if undo else ops.delete_asset(old, replacement_asset_id=new)
    assert failed and _snapshot(db) == original
    if undo:
        assert ops.undo_last().asset_id == old
    else:
        assert ops.delete_asset(old, replacement_asset_id=new).asset_id == old


def _write_draft(editor, number):
    value = {"brush": number}
    assert editor.record(value, "Set brush")
    return editor.write_recovery(value)


def test_two_writers_keep_separate_recovery_on_save_undo_and_redo(tmp_path):
    first, second = AssetEditorSession(tmp_path), AssetEditorSession(tmp_path)
    for editor in (first, second):
        assert editor.begin("brush", "rev1", {"brush": 0}) is None
    first_path = _write_draft(first, 11)
    second_path = _write_draft(second, 22)
    assert first_path != second_path
    assert first.read_recovery()["values"] == {"brush": 11}
    first.mark_saved({"brush": 11})
    assert not first_path.exists()
    assert second.dirty and second.read_recovery()["values"] == {"brush": 22}
    assert first.begin("brush", "rev1", {"brush": 0}) is None  # Still active in another window.
    second.write_recovery(second.undo())
    assert not second_path.exists()
    second_path = second.write_recovery(second.redo())
    second.begin("elsewhere", "other", {})  # Release this document as on close.
    assert first.begin("brush", "rev2", {"brush": 11}) is None
    assert second_path.is_file()
    assert first.begin("brush", "rev1", {"brush": 0}) == {"brush": 22}
    first.mark_saved({"brush": 22})
    assert not second_path.exists()
    assert second.begin("brush", "rev1", {"brush": 0}) is None


def test_recovery_center_choice_selects_one_of_two_abandoned_drafts(tmp_path):
    from tech_connector.ui.game_engine.asset_editor_session import selected_recovery

    a, b = AssetEditorSession(tmp_path), AssetEditorSession(tmp_path)
    for editor in (a, b):
        editor.begin("asset", "same", {})
    first, second = _write_draft(a, 100), _write_draft(b, 200)
    for editor in (a, b):
        editor.begin("elsewhere", "other", {})
    assert a.begin("asset", "same", {}) is None
    with selected_recovery(second) as choice:
        assert a.begin("asset", "same", {}) == {"brush": 200}
        assert choice["restored"]
    with selected_recovery(second) as choice:
        assert b.begin("asset", "same", {}) is None
        assert not choice["restored"]
    a.clear_recovery()
    assert first.exists() and not second.exists()
    assert b.begin("asset", "same", {}) == {"brush": 100}
    b.clear_recovery()


def test_legacy_draft_is_readable_without_claiming_a_mismatched_source(tmp_path):
    from tech_connector.ui.game_engine.asset_editor_session import RECOVERY_SCHEMA

    old = tmp_path / ".tech_connector" / "recovery" / "assets" / "lamp.json"
    old.parent.mkdir(parents=True)
    old.write_text(json.dumps({"schema": RECOVERY_SCHEMA, "asset_id": "lamp", "source_hash": "v1",
                                "values": {"brightness": 0.3}}), encoding="utf-8")
    session = AssetEditorSession(tmp_path)
    assert session.begin("lamp", "v2", {}) is None
    _write_draft(session, 4)
    session.clear_recovery()
    assert old.is_file()
    assert session.begin("lamp", "v1", {}) == {"brightness": 0.3}
    session.clear_recovery()
    assert not old.exists()


def test_navigation_claim_limit_counts_successes_and_preserves_damaged_entries(tmp_path):
    from tech_connector.game_engine.integration.editor_navigation_request_service import (
        EditorNavigationRequestService,
    )

    queue = EditorNavigationRequestService(tmp_path)
    queue.queue.mkdir(parents=True)
    damaged = [queue.queue / f"invalid-{i}.json" for i in range(22)]
    for path in damaged:
        path.write_bytes(b"{")
        os.utime(path, (100, 100))
    bad_payload = queue.enqueue("open_window", {"window_name": "Log"})
    invalid = queue.queue / (bad_payload["request_id"] + ".json")
    invalid.write_text(json.dumps({**bad_payload, "payload": 123}), encoding="utf-8")
    os.utime(invalid, (105, 105))
    requests = [queue.enqueue("open_window", {"window_name": name}) for name in ("Log", "Browser")]
    for i, request in enumerate(requests):
        os.utime(queue.queue / (request["request_id"] + ".json"), (110 + i, 110 + i))
    assert queue.claim(limit=0) == ()
    assert queue.claim(limit=1) == (requests[0],)
    assert queue.claim() == (requests[1],)
    assert queue.claim() == ()
    assert all(p.read_bytes() == b"{" for p in damaged) and invalid.exists()


@pytest.mark.parametrize("scene,pid", [("elsewhere.max", 12), ("requested.max", 13), ("", 12)])
def test_restoring_wrong_dcc_session_never_sends_camera_or_timeline(tmp_path, scene, pid):
    from types import SimpleNamespace
    from tech_connector.game_engine.integration import dcc_scene_restoration_service as dcc

    target = tmp_path / "requested.max"
    target.touch()
    launch = dcc.DccRestoreLaunch("3dsmax", str(target), "fake", SimpleNamespace(pid=12, poll=lambda: None), 0)
    bridge = {"provider": "3dsmax", "key": "bridge", "pid": pid,
              "scene": str(tmp_path / scene) if scene else ""}
    calls = []
    first = [True]

    def discover():
        if first:
            first.pop()
            return []
        return [bridge]

    report = dcc.restore_scene_sources(
        [{"provider": "3dsmax", "source_id": "shot", "source_path": str(target), "session_state": {}}],
        policy="automatic", discover_sessions=discover, launch_source=lambda _: launch,
        open_source=lambda *_: pytest.fail("unexpected open"), launch_timeout=0.1,
        apply_session_state=lambda *args: calls.append(args), capture_snapshot=lambda *args: calls.append(args),
    )
    assert not calls and not report["session_keys"]
    assert report["entries"][0]["status"] == "launch_timeout"
    assert not report["entries"][0]["restoration_complete"]


def test_ambiguous_dcc_session_is_never_chosen_by_enumeration_order(tmp_path):
    from tech_connector.game_engine.integration.dcc_scene_restoration_service import restore_scene_sources

    target = tmp_path / "shared.ma"
    target.touch()
    bridges = [{"provider": "maya", "key": name, "scene": str(target)} for name in ("A", "B")]
    report = restore_scene_sources(
        [{"provider": "maya", "source_path": str(target), "session_state": {}}],
        policy="automatic", discover_sessions=lambda: bridges,
        open_source=lambda *_: pytest.fail("unexpected open"),
        apply_session_state=lambda *_: pytest.fail("ambiguous host changed"),
    )
    assert report["entries"][0]["status"] == "scene_unconfirmed"
    assert not report["session_keys"]


def test_multiple_sources_do_not_overwrite_the_first_newly_opened_scene(tmp_path):
    from tech_connector.game_engine.integration.dcc_scene_restoration_service import restore_scene_sources

    files = [tmp_path / name for name in ("lamp.ma", "room.ma")]
    for path in files:
        path.touch()
    bridge = {"provider": "maya", "key": "A", "scene": "", "scene_modified": False}
    opens = []

    def open_scene(key, source_path):
        opens.append((key, source_path))
        bridge["scene"] = source_path
        return True, "opened"

    def unavailable(_):
        raise FileNotFoundError("No second Maya installation available.")

    report = restore_scene_sources(
        [{"provider": "maya", "source_path": str(path)} for path in files],
        policy="automatic", discover_sessions=lambda: [bridge], open_source=open_scene, launch_source=unavailable,
    )
    assert opens == [("A", str(files[0]))]
    assert [entry["status"] for entry in report["entries"]] == ["opened", "launch_failed"]


@pytest.mark.parametrize("capture", ["error", "exception", "other_session", "correct"])
def test_dcc_restore_accounts_for_requested_snapshot(tmp_path, capture):
    from tech_connector.game_engine.integration.dcc_scene_restoration_service import restore_scene_sources

    target = tmp_path / "a.ma"
    target.touch()

    def snapshot(key):
        if capture == "exception":
            raise OSError("bridge disconnected")
        if capture == "error":
            return False, "unavailable"
        return True, {"session_key": "unrelated" if capture == "other_session" else key}

    report = restore_scene_sources(
        [{"provider": "maya", "source_path": str(target)}], policy="automatic",
        discover_sessions=lambda: [{"provider": "maya", "key": "bridge", "scene": str(target)}],
        open_source=lambda *_: pytest.fail("unexpected open"), capture_snapshot=snapshot,
    )
    row = report["entries"][0]
    assert row["restoration_complete"] is (capture == "correct")
    assert bool(report["snapshots"]) is (capture == "correct")
    assert row["snapshot_status"] == ("captured" if capture == "correct" else "capture_failed")
    assert row["status"] == ("attached" if capture == "correct" else "capture_failed")


def test_idle_bridge_must_confirm_new_scene_before_state_is_sent(tmp_path):
    from tech_connector.game_engine.integration.dcc_scene_restoration_service import restore_scene_sources

    scene = tmp_path / "new.ma"
    scene.touch()
    calls = []
    report = restore_scene_sources(
        [{"provider": "maya", "source_path": str(scene), "session_state": {}}], policy="automatic",
        discover_sessions=lambda: [{"provider": "maya", "key": "bridge", "scene": "", "scene_modified": False}],
        open_source=lambda *_: (True, "opening"), apply_session_state=lambda *args: calls.append(args),
    )
    assert not calls and not report["session_keys"]
    assert report["entries"][0]["status"] == "scene_unconfirmed"
    assert not report["entries"][0]["restoration_complete"]
