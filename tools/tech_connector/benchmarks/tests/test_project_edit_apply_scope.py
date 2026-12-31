"""No write beyond a reviewed manifest, even during a concurrent create."""
import json

import pytest

from tech_connector.services import change_history_service as history
from tech_connector.services.project_edit import apply
from tech_connector.services.project_edit_truth_service import verify_edit


@pytest.fixture(autouse=True)
def _isolated_history(monkeypatch, tmp_path):
    monkeypatch.setattr(history, "HISTORY_DIR", tmp_path / "history")
    monkeypatch.setattr(history, "ACTIVE_SESSION_PATH", tmp_path / "history" / "active.json")


def _proposal():
    return json.dumps({"changes": [
        {"action": "modify", "path": "first.py", "original_content": "N = 1\n",
         "new_content": "N = 2\n"},
        {"action": "create", "path": "second.py", "new_content": "M = 3\n"},
    ]})


@pytest.mark.parametrize("approved", [False, True])
def test_approved_set_controls_entire_transaction(tmp_path, approved):
    first = tmp_path / "first.py"
    second = tmp_path / "second.py"
    first.write_text("N = 1\n", encoding="utf-8")
    plan = {"files": [{"path": "first.py"}]}
    if approved:
        plan["files"].append({"absolute_path": str(second), "path": "second.py"})
    result = apply.apply_project_edit_agent_response(
        _proposal(), project_root=str(tmp_path), implementation_plan=plan,
    )
    if approved:
        assert result.ok and result.status == "applied"
        assert first.read_text() == "N = 2\n"
        assert second.read_text() == "M = 3\n"
    else:
        assert not result.ok and "second.py" in " ".join(result.errors)
        assert first.read_text() == "N = 1\n"
        assert not second.exists()
        assert not history.HISTORY_DIR.exists()


def test_late_create_preserves_other_writer_and_rolls_back_first_change(tmp_path, monkeypatch):
    first = tmp_path / "first.py"
    second = tmp_path / "second.py"
    first.write_text("N = 1\n", encoding="utf-8")
    prepare = apply.tempfile.mkstemp

    def race(*args, **kwargs):
        result = prepare(*args, **kwargs)
        if kwargs.get("prefix", "").startswith(".second.py."):
            second.write_text("M = 99\n", encoding="utf-8")
        return result

    monkeypatch.setattr(apply.tempfile, "mkstemp", race)
    result = apply.apply_project_edit_agent_response(_proposal(), project_root=str(tmp_path))
    assert not result.ok and result.status == "write_failed_rolled_back"
    assert first.read_text() == "N = 1\n"
    assert second.read_text() == "M = 99\n"
    assert not list(tmp_path.glob("*.tmp"))
    assert history.load_change_session() is None


def test_unlisted_already_applied_file_is_not_a_verified_plan(tmp_path):
    changes = []
    for name in ("left.py", "right.py"):
        path = tmp_path / name
        path.write_text("N = 3\n", encoding="utf-8")
        changes.append(dict(path=str(path), before="N = 2\n", after="N = 3\n", action="modify"))
    proof = verify_edit(changes, [], applied=True, project_root=tmp_path,
                        plan={"files": [{"path": "left.py"}]})
    assert proof.errors and "right.py" in " ".join(proof.errors)


def test_late_edit_is_preserved_when_the_staged_file_is_ready(tmp_path, monkeypatch):
    first = tmp_path / "first.py"
    first.write_text("N = 1\n", encoding="utf-8")
    prepare = apply.tempfile.mkstemp

    def race(*args, **kwargs):
        result = prepare(*args, **kwargs)
        if kwargs.get("prefix", "").startswith(".first.py."):
            first.write_text("N = 91\n", encoding="utf-8")
        return result

    monkeypatch.setattr(apply.tempfile, "mkstemp", race)
    result = apply.apply_project_edit_agent_response(_proposal(), project_root=str(tmp_path))
    assert not result.ok and result.status == "write_failed_rolled_back"
    assert first.read_text() == "N = 91\n"
    assert not (tmp_path / "second.py").exists()
    assert not list(tmp_path.glob("*.tmp"))
    assert history.load_change_session() is None


@pytest.mark.parametrize("partial", [
    {"blocked_reason": "Missing dependency"},
    {"report": {"remaining_gaps": ["Missing dependency"]}},
])
def test_model_reported_partial_failure_cannot_apply_a_valid_subset(tmp_path, partial):
    first = tmp_path / "first.py"
    first.write_text("N = 1\n", encoding="utf-8")
    candidate = json.loads(_proposal())
    candidate.update(partial)
    result = apply.apply_project_edit_agent_response(
        json.dumps(candidate), project_root=str(tmp_path),
    )
    assert not result.ok and "Missing dependency" in " ".join(result.errors)
    assert first.read_text() == "N = 1\n"
    assert not (tmp_path / "second.py").exists()
    assert not history.HISTORY_DIR.exists()


def test_file_changed_before_staging_cannot_become_the_new_baseline(tmp_path, monkeypatch):
    first = tmp_path / "first.py"
    first.write_text("N = 1\n", encoding="utf-8")
    write = apply._write_text_atomically

    def race(path, *args):
        if path == first:
            first.write_text("N = 42\n", encoding="utf-8")
        return write(path, *args)

    monkeypatch.setattr(apply, "_write_text_atomically", race)
    result = apply.apply_project_edit_agent_response(_proposal(), project_root=str(tmp_path))
    assert not result.ok and result.status == "write_failed_rolled_back"
    assert first.read_text() == "N = 42\n"
    assert not (tmp_path / "second.py").exists()


def test_conflicting_manifest_paths_fail_before_candidate_validation(tmp_path, monkeypatch):
    from tech_connector.services.project_edit.validation import candidate

    def unexpected(*args, **kwargs):
        pytest.fail("An unapproved candidate reached validation")

    monkeypatch.setattr(candidate, "_validate_candidate_changes", unexpected)
    first = tmp_path / "first.py"
    second = tmp_path / "second.py"
    first.write_text("N = 1\n", encoding="utf-8")
    result = apply.apply_project_edit_agent_response(
        _proposal(), project_root=str(tmp_path), implementation_plan={"files": [
            {"path": "first.py"}, {"path": "other.py", "absolute_path": str(second)},
        ]},
    )
    assert not result.ok and "other.py" in " ".join(result.errors)
    assert first.read_text() == "N = 1\n" and not second.exists()
    assert not history.HISTORY_DIR.exists()


def _independent_save(path, content):
    """A separate editor saves by replacing a name, without using our file guard."""
    import subprocess
    import sys

    subprocess.run([
        sys.executable, "-I", "-B", "-c",
        "import os,sys,pathlib; p=pathlib.Path(sys.argv[1]); t=p.with_suffix('.writer'); "
        "t.write_text(sys.argv[2], encoding='utf-8'); "
        "p.rename(p.with_suffix('.old')) if p.exists() else None; t.rename(p)",
        str(path), content,
    ], check=True, timeout=10)


@pytest.mark.parametrize("operation", ["apply", "undo", "remove"])
def test_second_process_replaces_target_after_comparison(tmp_path, monkeypatch, operation):
    from tech_connector.services.project_edit import publication

    path = tmp_path / "asset.py"
    path.write_text("first\n", encoding="utf-8")
    old_rename = publication.os.rename
    other = "another editor\n"
    raced = []

    def late_save(source, destination):
        if source == path and not raced:
            _independent_save(path, other)
            raced.append(True)
        return old_rename(source, destination)

    monkeypatch.setattr(publication.os, "rename", late_save)
    if operation == "apply":
        with pytest.raises(OSError):
            apply._write_text_atomically(path, {"before": "first\n", "after": "our edit\n", "action": "modify"})
    else:
        snapshot = history.FileSnapshot(str(path), "create" if operation == "remove" else "modify", "old\n", "first\n")
        ok, _, changed = history.undo_change_session(history.ChangeSession("one", "", "", [snapshot]))
        assert not ok and not changed
    assert raced and path.read_text(encoding="utf-8") == other
    assert path.with_suffix(".old").read_text() == "first\n"
    assert not list(tmp_path.glob(".*.tc-recovery-*"))


def test_publish_race_keeps_newer_writer_and_exposes_recovery_file(tmp_path, monkeypatch):
    from tech_connector.services.project_edit import publication

    path = tmp_path / "asset.py"
    path.write_text("first\n", encoding="utf-8")
    publish = publication._publish_if_vacant

    def compete(source, target):
        if source.suffix == ".tmp":
            _independent_save(target, "another editor\n")
        publish(source, target)

    monkeypatch.setattr(publication, "_publish_if_vacant", compete)
    with pytest.raises(OSError) as failure:
        publication.write_reviewed_file(path, "first\n", "our edit\n")
    assert path.read_text() == "another editor\n"
    captured, = tmp_path.glob(".asset.py.tc-recovery-*/original")
    assert captured.read_text() == "first\n" and str(captured) in str(failure.value)


def test_secondary_rollback_does_not_overwrite_newer_edit(tmp_path, monkeypatch):
    changed, untouched = tmp_path / "first", tmp_path / "second"
    for path in (changed, untouched):
        path.write_text("edited")
    session = history.ChangeSession("one", "", "", [
        history.FileSnapshot(str(path), "modify", "before", "edited") for path in (untouched, changed)
    ])
    original = history._write_text_atomically

    def disk_failure(path, content):
        if path == untouched:
            changed.write_text("someone else")
            raise OSError("publication refused")
        original(path, content)

    monkeypatch.setattr(history, "_write_text_atomically", disk_failure)
    ok, message, _ = history.undo_change_session(session)
    assert not ok and "rollback was incomplete" in message
    assert changed.read_text() == "someone else" and untouched.read_text() == "edited"


def test_empty_reviewed_text_is_an_explicit_version(tmp_path):
    path = tmp_path / "empty"
    path.write_text("later")
    snapshot = history.create_change_session({str(path): {
        "original_content": "", "new_content": "earlier", "current": "",
    }}).files[0]
    assert snapshot.before == snapshot.after == ""


@pytest.mark.parametrize("action", ["modify", "create"])
def test_chat_undo_refuses_new_content_and_retains_evidence(tmp_path, monkeypatch, action):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from tech_connector.app import main_window_chat_runtime as chat

    messages = Mock()
    monkeypatch.setattr(chat, "QMessageBox", messages)
    path = tmp_path / "notes.txt"
    path.write_text("newer")
    backup = {str(path): {"content": "original", "after": "approved", "action": action}}
    window = SimpleNamespace(last_applied_backup=backup, append=Mock(), build_index=Mock(),
                             refresh_project_tree_fast=Mock(), _pending_source_verification="saved")
    chat.MainWindowChatRuntimeMixin.undo_last_applied_changes(window)
    assert path.read_text() == "newer" and window.last_applied_backup == backup
    assert window._pending_source_verification == "saved"
    messages.information.assert_not_called()
    path.write_text("approved")
    chat.MainWindowChatRuntimeMixin.undo_last_applied_changes(window)
    assert window.last_applied_backup == {}
    assert (path.read_text() == "original") if action == "modify" else not path.exists()
    messages.information.assert_called_once()


@pytest.mark.parametrize("editing", [False, True])
def test_diff_refresh_preserves_typing_during_publication(tmp_path, editing):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from tech_connector.app.main_window_chat_runtime import MainWindowChatRuntimeMixin

    path = str(tmp_path / "subject.py")
    editor = Mock()
    editor.document().isModified.return_value = editing
    window = SimpleNamespace(open_editors={path: editor}, append=Mock(), open_code_file=Mock(),
                             update_cursor_status=Mock(), service=Mock())
    window.service.read_file.return_value = True, "changed"
    MainWindowChatRuntimeMixin.refresh_open_editors_after_diff(window, [path])
    if editing:
        editor.setPlainText.assert_not_called()
        editor.document().setModified.assert_not_called()
        window.open_code_file.assert_not_called()
    else:
        editor.setPlainText.assert_called_once_with("changed")
        editor.document().setModified.assert_called_once_with(False)
        window.open_code_file.assert_called_once_with(path)


def test_consecutive_failed_edits_keep_original_undo_target():
    original = history.create_change_session({})
    history.save_change_session(original)
    for _ in range(2):
        failed = history.create_change_session({})
        history.save_change_session(failed)
        history.deactivate_change_session(failed)
        assert history.load_change_session() == original


@pytest.mark.parametrize("previous", [True, False])
def test_deactivating_older_edit_preserves_a_newer_undo_target(previous):
    original = history.create_change_session({}) if previous else None
    if original:
        history.save_change_session(original)
    failed, newer = history.create_change_session({}), history.create_change_session({})
    saved = history.save_change_session(failed)
    history.save_change_session(newer)
    history.deactivate_change_session(failed)
    assert history.load_change_session() == newer
    history.deactivate_change_session(newer)
    assert history.load_change_session() == original
    assert history.load_change_session(saved) == failed


def test_undo_record_failure_does_not_claim_clean_rollback(monkeypatch):
    def failed_history_update(session):
        raise OSError("record changed")

    monkeypatch.setattr(history, "deactivate_change_session", failed_history_update)
    ok, message, paths = apply._rollback_written_changes(history.create_change_session({}), [])
    assert not ok and "record changed" in message and paths == []


def test_undo_reports_original_retained_for_review_on_publish_conflict(tmp_path, monkeypatch):
    from tech_connector.services.project_edit import publication

    path = tmp_path / "notes.txt"
    path.write_text("edited", encoding="utf-8")
    snapshot = history.FileSnapshot(str(path), "modify", "original", "edited")
    publish = publication._publish_if_vacant

    def compete(source, target):
        if source.suffix == ".tmp":
            _independent_save(target, "new text")
        publish(source, target)

    monkeypatch.setattr(publication, "_publish_if_vacant", compete)
    ok, message, _ = history.undo_change_session(history.ChangeSession("one", "", "", [snapshot]))
    captured, = tmp_path.glob(".notes.txt.tc-recovery-*/original")
    assert not ok and "rolled back" not in message and str(captured) in message
    assert captured.read_text() == "edited" and path.read_text() == "new text"


@pytest.mark.parametrize("initial", [b"", b"\xff\x00\n\r\n", b"x" * (1 << 20) + b"1"])
def test_guarded_native_asset_bytes(tmp_path, initial):
    from tech_connector.services.project_edit.publication import write_reviewed_file

    path = tmp_path / "level.bin"
    write_reviewed_file(path, None, initial)
    assert path.read_bytes() == initial
    changed = initial[:-1] + b"2"
    with pytest.raises(OSError):
        write_reviewed_file(path, changed, b"other")
    with pytest.raises(TypeError):
        write_reviewed_file(path, initial, "text")
    assert path.read_bytes() == initial
    write_reviewed_file(path, initial, changed)
    assert path.read_bytes() == changed
    write_reviewed_file(path, changed, None)
    assert not path.exists()


def test_binary_undo_does_not_normalize_line_endings(tmp_path):
    from tech_connector.services.project_edit.publication import write_reviewed_file

    path = tmp_path / "level.tcscene"
    path.write_bytes(b"{}\r\n")
    with pytest.raises(OSError):
        write_reviewed_file(path, b"{}\n", None)
    assert path.read_bytes() == b"{}\r\n"
