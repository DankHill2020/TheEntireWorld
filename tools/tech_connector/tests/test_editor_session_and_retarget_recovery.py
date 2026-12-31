"""Verify owned cleanup and recovery on real editor sessions and a temporary asset registry."""

from pathlib import Path

import pytest

from tech_connector.game_engine.assets import _editor_animation_import, asset_batch_recovery
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal
from tech_connector.game_engine.runtime.graph_debugger_service import GraphDebugSessionManager
from tech_connector.services.project_edit import publication


@pytest.fixture
def editor(tmp_path):
    api = TCEditorAPI(tmp_path)
    api.gameplay_debug_sessions = GraphDebugSessionManager()
    return api


def test_failed_peer_stop_cannot_pass_or_disturb_an_open_session(editor, monkeypatch):
    actor = editor.create_gameplay_class("Avatar", class_kind="character")
    original = f"multiplayer:{actor.asset_id}:server:0"
    editor.begin_native_play_session(actor.asset_id, session_id=original)
    external = editor.gameplay_debug_sessions.session(original)
    end = editor.end_native_play_session
    attempted = []

    def skip_client(session_id):
        attempted.append(session_id)
        if session_id.endswith(":client:1"):
            return {"status": "stopped"}
        return end(session_id)

    with monkeypatch.context() as patch:
        patch.setattr(editor, "end_native_play_session", skip_client)
        with pytest.raises(RuntimeError, match="did not stop and detach") as failed:
            editor.validate_native_multiplayer_play(actor.asset_id, client_count=2)
    assert len(attempted) == 3
    assert list(failed.value.validation_cleanup) == [attempted[1]]
    assert failed.value.retry_validation_cleanup() == {}
    assert editor.gameplay_debug_sessions.session(original) is external
    end(original)
    assert not editor.native_play_status()


def test_peer_startup_error_survives_cleanup_error_after_attach(editor, monkeypatch, caplog):
    actor = editor.create_gameplay_class("Avatar", class_kind="character")
    begin, end = editor.begin_native_play_session, editor.end_native_play_session
    primary = ValueError("peer initialization failed")

    def attach_then_fail(*args, **kwargs):
        result = begin(*args, **kwargs)
        if kwargs["session_id"].endswith(":client:1"):
            raise primary
        return result

    def fail_server(session_id):
        if session_id.endswith(":server:0"):
            raise OSError("teardown failed")
        return end(session_id)

    with monkeypatch.context() as patch:
        patch.setattr(editor, "begin_native_play_session", attach_then_fail)
        patch.setattr(editor, "end_native_play_session", fail_server)
        with pytest.raises(ValueError) as failed:
            editor.validate_native_multiplayer_play(actor.asset_id)
    assert failed.value is primary
    assert "teardown failed" in caplog.text
    assert len(editor.native_play_status()) == 1
    assert primary.retry_validation_cleanup() == {}
    assert not editor.native_play_status()


def test_replaced_session_is_preserved_even_on_retry(editor, monkeypatch):
    actor = editor.create_gameplay_class("Avatar", class_kind="character")
    begin = editor.begin_native_play_session
    replacements = {}

    def replace_server(*args, **kwargs):
        result = begin(*args, **kwargs)
        key = kwargs["session_id"]
        if key.endswith(":server:0"):
            begin(actor.asset_id, session_id=key, context={"authority": "other"})
            replacements[key] = editor.gameplay_debug_sessions.session(key)
        return result

    monkeypatch.setattr(editor, "begin_native_play_session", replace_server)
    with pytest.raises(RuntimeError, match="ownership changed") as failed:
        editor.validate_native_multiplayer_play(actor.asset_id, client_count=1)
    assert failed.value.retry_validation_cleanup() == failed.value.validation_cleanup
    key, = replacements
    assert editor.gameplay_debug_sessions.session(key) is replacements[key]
    editor.end_native_play_session(key)


def test_retry_finishes_a_stop_that_failed_after_registry_detach(editor, monkeypatch):
    actor = editor.create_gameplay_class("Avatar", class_kind="character")
    end = editor.end_native_play_session
    detached = []

    def fail_stop(session_id):
        if session_id.endswith(":server:0"):
            peer = editor.gameplay_debug_sessions.session(session_id)
            detached.append(peer)

            def interrupted(**kwargs):
                raise OSError("stop interrupted")

            monkeypatch.setattr(peer, "stop", interrupted)
        return end(session_id)

    monkeypatch.setattr(editor, "end_native_play_session", fail_stop)
    with pytest.raises(RuntimeError, match="stop interrupted") as failed:
        editor.validate_native_multiplayer_play(actor.asset_id, client_count=1)
    assert not editor.native_play_status()
    assert failed.value.retry_validation_cleanup() == failed.value.validation_cleanup
    monkeypatch.undo()
    assert failed.value.retry_validation_cleanup() == {}
    assert detached[0].status == "stopped"


@pytest.fixture
def report(editor):
    source = editor.create_skeleton("Source", bones=[{"name": "root"}])
    target = editor.create_skeleton("Target", bones=[{"name": "root"}])
    clips = [editor.create_animation_clip(name, skeleton_id=source.asset_id, duration_seconds=1.5)
             for name in ("Walk", "Run")]
    return editor.inspect_imported_animation_pipeline(
        [clip.asset_id for clip in clips], target_skeleton_id=target.asset_id,
    )


def _interrupt_second_clip(monkeypatch, primary, *, replace_first=False):
    write = publication.write_reviewed_file
    first = None

    def interrupt(path, *args, **kwargs):
        nonlocal first
        if Path(path).name.casefold().startswith("walk_retargeted") and first is None:
            first = Path(path)
        if Path(path).name.casefold().startswith("run_retargeted"):
            assert first is not None and first.is_file()
            if replace_first:
                first.write_bytes(b"artist edit")
            raise primary
        return write(path, *args, **kwargs)

    monkeypatch.setattr(publication, "write_reviewed_file", interrupt)


def test_partial_retarget_restores_only_reserved_outputs_and_retries_once(editor, report, monkeypatch):
    before = {r.source_path: r.source_path.read_bytes() for r in editor.database.list_assets()}
    primary = OSError("second clip interrupted")
    with monkeypatch.context() as patch:
        _interrupt_second_clip(patch, primary)
        with pytest.raises(OSError) as failed:
            editor.retarget_imported_animations_if_needed(report)
    assert failed.value is primary
    recovery = primary.retarget_recovery
    assert recovery["status"] == "restored"
    assert not any(Path(path).exists() for path in recovery["paths"])
    assert not list(editor.database.pending_asset_sets())
    assert before == {r.source_path: r.source_path.read_bytes() for r in editor.database.list_assets()}
    saved = editor.retarget_imported_animations_if_needed(report)
    created = saved["created_asset_ids"]
    assert len(created) == 2
    for key in created:
        assert editor.animation_properties(key)["skeleton_id"] == report["target_skeleton_id"]
    with pytest.raises((FileExistsError, ValueError)):
        editor.retarget_imported_animations_if_needed(report)
    editor.animation.operations.undo_last()
    assert before == {r.source_path: r.source_path.read_bytes() for r in editor.database.list_assets()}
    NativeEditorUndoJournal(editor.project_root, editor.database).redo()
    assert all(editor.database.asset(key) is not None for key in created)


def test_commit_without_reply_is_identified_without_deleting_finished_assets(editor, report, monkeypatch):
    publish = _editor_animation_import.publish

    def lose_reply(*args):
        publish(*args)
        raise OSError("response lost")

    with monkeypatch.context() as patch:
        patch.setattr(_editor_animation_import, "publish", lose_reply)
        with pytest.raises(OSError, match="response lost") as failed:
            editor.retarget_imported_animations_if_needed(report)
    details = failed.value.retarget_recovery
    assert details["status"] == "committed"
    assert not list(editor.database.pending_asset_sets())
    with pytest.raises((FileExistsError, ValueError)):
        editor.retarget_imported_animations_if_needed(report)
    assert all(editor.database.asset(key).source_path.is_file() for key in details["asset_ids"])


def test_retarget_undo_preserves_whole_set_after_same_content_replacement(editor, report):
    saved = editor.retarget_imported_animations_if_needed(report)
    targets = [editor.database.asset(key).source_path for key in saved["created_asset_ids"]]
    replacement = targets[1].with_suffix(".new")
    replacement.write_bytes(targets[1].read_bytes())
    replacement.replace(targets[1])
    with pytest.raises(ValueError, match="replaced"):
        editor.animation.operations.undo_last()
    assert all(path.is_file() for path in targets)
    assert all(editor.database.asset(key) for key in saved["created_asset_ids"])


@pytest.mark.parametrize("concurrent_edit", [True, False])
def test_interrupted_retarget_surfaces_unfinished_cleanup_and_respects_edits(
    editor, report, monkeypatch, caplog, concurrent_edit,
):
    primary = OSError("second clip interrupted")

    def fail_cleanup(*args, **kwargs):
        raise OSError("recovery unavailable")

    with monkeypatch.context() as patch:
        _interrupt_second_clip(patch, primary, replace_first=concurrent_edit)
        if not concurrent_edit:
            patch.setattr(asset_batch_recovery, "_restore_unregistered", fail_cleanup)
        with pytest.raises(OSError) as failed:
            editor.retarget_imported_animations_if_needed(report)
    assert failed.value is primary
    recovery = primary.retarget_recovery
    assert recovery["status"] == "inspection_required"
    assert recovery["error"] in caplog.text
    assert recovery["publication"] in dict(editor.database.pending_asset_sets())
    first = Path(recovery["paths"][0])
    results = asset_batch_recovery.recover_interrupted_creations(editor.project_root, editor.database)
    if concurrent_edit:
        assert results[0]["status"] == "inspection_required"
        assert first.read_bytes() == b"artist edit"
        assert recovery["publication"] in dict(editor.database.pending_asset_sets())
    else:
        assert results[0]["status"] == "restored"
        assert not first.exists()
        assert not list(editor.database.pending_asset_sets())
        assert len(editor.retarget_imported_animations_if_needed(report)["created_asset_ids"]) == 2
