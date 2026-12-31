"""Unreal rollback safety with independent package files and a fake editor registry."""

import json
import os
import re
import shutil
import sys
from types import SimpleNamespace

import pytest

from unreal_tools import rollback


_ORIGINAL = "/Game/Tests/A"
_BYTES = b"fixture static mesh"


class _Asset:
    def __init__(self, path, dirty=False, payload=_BYTES):
        self.payload = payload
        self.path = path
        self.dirty = dirty
        self.asset_class = "/Script/Engine.StaticMesh"

    def get_name(self):
        return self.path.rsplit("/", 1)[-1]

    def get_path_name(self):
        return self.path + "." + self.get_name()

    def get_outermost(self):
        return SimpleNamespace(is_dirty=lambda: self.dirty, get_name=lambda: self.path)

    def get_class(self):
        return SimpleNamespace(get_path_name=lambda: self.asset_class)


class _Editor:
    def __init__(self, project):
        self.project = project
        self.registry = {_ORIGINAL: _Asset(_ORIGINAL)}
        self.calls = []
        self.after_duplicate = None
        self.after_save = None
        path = self.file(_ORIGINAL)
        path.parent.mkdir(parents=True)
        path.write_bytes(_BYTES)

    def file(self, path):
        assert path.startswith("/Game/") and ".." not in path and "\\" not in path
        return self.project / "Content" / (path[len("/Game/"):] + ".uasset")

    @property
    def journal(self):
        return self.project / "Saved" / "AIStudioBridge" / "rollback_journal.jsonl"

    def rows(self):
        if not self.journal.exists():
            return []
        return [json.loads(line) for line in self.journal.read_text(encoding="utf8").splitlines()]

    def does_asset_exist(self, path):
        return path in self.registry

    def load_asset(self, path):
        self.calls.append(("load", path))
        return self.registry.get(path)

    def duplicate_asset(self, source, target):
        self.calls.append(("duplicate", target))
        assert source in self.registry
        assert target not in self.registry and not self.file(target).exists()
        duplicate = _Asset(target, dirty=True, payload=self.registry[source].payload)
        self.registry[target] = duplicate
        if self.after_duplicate:
            self.after_duplicate(source, target)
        return duplicate

    def save_asset(self, path, only_if_is_dirty=True):
        self.calls.append(("save", path))
        asset = self.registry[path]
        file = self.file(path)
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("xb") as handle:
            handle.write(asset.payload)
        asset.dirty = False
        if self.after_save:
            self.after_save(path)
        return True

    def delete_asset(self, path):
        self.calls.append(("delete", path))
        pytest.fail("Rollback tried to delete an asset")

    def record(self):
        response = json.loads(rollback.record_asset_snapshot(
            _ORIGINAL, reason="pre-edit", operation="test", metadata={"tag": "safe"}
        ))
        assert response["ok"] is True, response
        return response["entry"]

    def remove_original(self):
        self.file(_ORIGINAL).unlink()
        del self.registry[_ORIGINAL]
        self.calls.clear()

    def assert_no_writes(self):
        assert all(action == "load" for action, _ in self.calls)


@pytest.fixture
def editor(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    host = _Editor(tmp_path / "Fixture")
    paths = SimpleNamespace(
        project_saved_dir=lambda: str(host.project / "Saved"),
        project_content_dir=lambda: str(host.project / "Content"),
        project_dir=lambda: str(host.project),
    )
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace(Paths=paths, EditorAssetLibrary=host))
    return host


def _replace_identical(file):
    """New file incarnation with the old content, size and write time."""
    stamp = file.stat()
    original = file.with_suffix(".prior")
    file.rename(original)
    file.write_bytes(original.read_bytes())
    os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))


def _assert_read_after_save(editor, target):
    saved_at = editor.calls.index(("save", target))
    assert ("duplicate", target) in editor.calls[:saved_at]
    assert ("load", target) in editor.calls[saved_at + 1:]
    assert not editor.registry[target].dirty
    assert editor.file(target).read_bytes() == editor.registry[target].payload == _BYTES


def test_latest_is_read_only_on_a_fresh_project(editor):
    assert json.loads(rollback.latest())["ok"] is False
    assert not (editor.project / "Saved").exists()


def test_latest_exposes_unsealed_history_without_loading_assets(editor):
    entry = {"token": "rollback:20000101T000000Z:0123abcd", "kind": "asset_snapshot",
             "asset_path": _ORIGINAL, "snapshot_path": "/Game/AIStudio/Rollback/A_copy"}
    editor.journal.parent.mkdir(parents=True)
    editor.journal.write_text(json.dumps(entry) + "\n", encoding="utf8")
    before = editor.journal.read_bytes()
    latest = json.loads(rollback.latest())
    assert latest["ok"] is True
    assert latest["committed"] is False
    assert latest["entry"] == entry
    assert editor.calls == []
    assert json.loads(rollback.restore_asset_snapshot(entry["token"]))["ok"] is False
    assert editor.calls == []
    assert editor.journal.read_bytes() == before


def test_snapshot_retry_reuses_only_the_same_saved_copy(editor):
    entry = editor.record()
    editor.calls.clear()
    assert editor.record() == entry
    editor.assert_no_writes()
    _replace_identical(editor.file(entry["snapshot_path"]))
    result = rollback.record_asset_snapshot(
        _ORIGINAL, reason="pre-edit", operation="test", metadata={"tag": "safe"}
    )
    assert json.loads(result)["ok"] is False
    assert editor.rows() == [entry]
    editor.assert_no_writes()


def test_round_trip_verifies_saved_packages_and_consumes_token_once(editor):
    entry = editor.record()
    token, snapshot = entry["token"], entry["snapshot_path"]
    assert re.fullmatch(r"rollback:\d{8}T\d{6}Z:[a-f0-9]{8}", token)
    assert entry["asset_path"] == _ORIGINAL
    assert (entry["reason"], entry["operation"], entry["metadata"]) == ("pre-edit", "test", {"tag": "safe"})
    assert editor.rows() == [entry]
    latest = json.loads(rollback.latest())
    assert latest["entry"] == entry
    assert latest["committed"] is True
    _assert_read_after_save(editor, snapshot)
    assert editor.file(_ORIGINAL).read_bytes() == _BYTES
    editor.remove_original()
    result = json.loads(rollback.restore_asset_snapshot(token))
    assert result["ok"] is True, result
    _assert_read_after_save(editor, _ORIGINAL)
    assert editor.file(snapshot).read_bytes() == _BYTES
    assert editor.rows() == [entry, result["restore_entry"]]
    assert result["restore_entry"]["restored_from_token"] == token
    journal = editor.journal.read_bytes()
    editor.calls.clear()
    retry = json.loads(rollback.restore_asset_snapshot(token))
    assert retry["ok"] is True, retry
    assert retry["status"] == "asset_snapshot_already_restored"
    assert retry["replayed"] is False
    editor.assert_no_writes()
    assert editor.journal.read_bytes() == journal

    _replace_identical(editor.file(_ORIGINAL))
    assert json.loads(rollback.restore_asset_snapshot(token))["ok"] is False
    editor.assert_no_writes()
    assert editor.journal.read_bytes() == journal
    editor.remove_original()
    for used in (token, result["restore_entry"]["token"]):
        assert json.loads(rollback.restore_asset_snapshot(used))["ok"] is False
    editor.assert_no_writes()


@pytest.mark.parametrize("token", ["", "  ", None, "rollback:20000101T000000Z:00000000"])
def test_restore_requires_explicit_matching_token(editor, token):
    entry = editor.record()
    editor.remove_original()
    assert json.loads(rollback.restore_asset_snapshot(token))["ok"] is False
    assert editor.rows() == [entry]
    editor.assert_no_writes()


@pytest.mark.parametrize("existing", ["dirty", "disk_only", "registry_only", "clean"])
def test_restore_never_replaces_existing_work(editor, existing):
    entry = editor.record()
    original = editor.registry[_ORIGINAL]
    file = editor.file(_ORIGINAL)
    if existing == "dirty":
        original.dirty = True
    elif existing == "disk_only":
        del editor.registry[_ORIGINAL]
        file.write_bytes(b"peer edit")
    elif existing == "registry_only":
        file.unlink()
    before = file.read_bytes() if file.exists() else None
    editor.calls.clear()
    assert json.loads(rollback.restore_asset_snapshot(entry["token"]))["ok"] is False
    editor.assert_no_writes()
    assert (file.read_bytes() if file.exists() else None) == before
    if existing != "disk_only":
        assert editor.registry[_ORIGINAL] is original
    assert editor.rows() == [entry]


@pytest.mark.parametrize("restore", [False, True])
@pytest.mark.parametrize("defect", ["no_file", "no_asset", "dirty", "redirect", "empty", "sidecar"])
def test_requires_clean_saved_source_at_exact_path(editor, restore, defect):
    if restore:
        entry = editor.record()
        editor.remove_original()
        source = entry["snapshot_path"]
    else:
        source = _ORIGINAL
    if defect == "no_file":
        editor.file(source).unlink()
    elif defect == "no_asset":
        del editor.registry[source]
    elif defect == "dirty":
        editor.registry[source].dirty = True
    elif defect == "redirect":
        editor.registry[source].path = "/Game/Tests/Other"
    elif defect == "sidecar":
        editor.file(source).with_suffix(".ubulk").write_bytes(b"external bulk data")
    else:
        editor.file(source).write_bytes(b"")
    result = rollback.restore_asset_snapshot(entry["token"]) if restore else rollback.record_asset_snapshot(source)
    assert json.loads(result)["ok"] is False
    editor.assert_no_writes()
    assert editor.rows() == ([entry] if restore else [])


@pytest.mark.parametrize("defect", ["content", "replacement", "class", "journal", "project"])
def test_restore_rejects_stale_or_redirected_snapshot_even_with_a_valid_token(editor, defect):
    entry = editor.record()
    editor.remove_original()
    snapshot = entry["snapshot_path"]
    file = editor.file(snapshot)
    if defect == "content":
        stamp = file.stat()
        file.write_bytes(b"x" * len(_BYTES))
        os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    elif defect == "replacement":
        _replace_identical(file)
    elif defect == "class":
        editor.registry[snapshot].asset_class = "/Script/Engine.Texture2D"
    elif defect == "journal":
        altered = dict(entry, asset_path="/Game/Tests/Peer")
        editor.journal.write_text(json.dumps(altered) + "\n", encoding="utf8")
    else:
        editor.project = shutil.copytree(editor.project, editor.project.with_name("OtherProject"))
    before = editor.journal.read_bytes()
    assert json.loads(rollback.restore_asset_snapshot(entry["token"]))["ok"] is False
    editor.assert_no_writes()
    assert editor.journal.read_bytes() == before


@pytest.mark.parametrize("restore", [False, True])
@pytest.mark.parametrize("defect", [
    "duplicate_false", "wrong_class", "source_replaced", "duplicate_replaced", "peer_file",
    "save_false", "save_without_file", "dirty_after_save", "vanished", "source_changed",
])
def test_recheck_source_and_target_even_if_editor_reports_success(editor, restore, defect):
    if restore:
        entry = editor.record()
        editor.remove_original()
        source = entry["snapshot_path"]
    else:
        source = _ORIGINAL

    def change_during_duplicate(origin, target):
        if defect == "wrong_class":
            editor.registry[target].asset_class = "/Script/Engine.Texture2D"
        elif defect == "source_replaced":
            _replace_identical(editor.file(origin))
        elif defect == "duplicate_replaced":
            editor.registry[target] = _Asset(target, dirty=True)
        elif defect == "peer_file":
            file = editor.file(target)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"peer edit")

    def change_after_save(target):
        if defect == "dirty_after_save":
            editor.registry[target].dirty = True
        elif defect == "vanished":
            del editor.registry[target]
        elif defect == "source_changed":
            editor.file(source).write_bytes(b"external modification")

    editor.after_duplicate = change_during_duplicate
    editor.after_save = change_after_save
    if defect == "duplicate_false":
        editor.duplicate_asset = lambda *args, **kwargs: None
    elif defect == "save_false":
        editor.save_asset = lambda *args, **kwargs: False
    elif defect == "save_without_file":
        def skip_save(path, **kwargs):
            editor.registry[path].dirty = False
            return True

        editor.save_asset = skip_save

    result = rollback.restore_asset_snapshot(entry["token"]) if restore else rollback.record_asset_snapshot(source)
    assert json.loads(result)["ok"] is False, result
    assert editor.rows() == ([entry] if restore else [])
    if defect == "peer_file":
        target = next(path for action, path in editor.calls if action == "duplicate")
        assert editor.file(target).read_bytes() == b"peer edit"
    if defect in {"duplicate_replaced", "source_replaced", "wrong_class", "peer_file"}:
        assert all(action != "save" for action, _ in editor.calls)
    if defect == "source_changed":
        assert editor.file(source).read_bytes() == b"external modification"


@pytest.mark.parametrize("phase", ["after_duplicate", "after_save"])
def test_interrupted_restore_cannot_duplicate_twice_even_if_output_disappears(editor, phase):
    entry = editor.record()
    editor.remove_original()

    def interrupt(*args):
        raise KeyboardInterrupt()

    setattr(editor, phase, interrupt)
    with pytest.raises(KeyboardInterrupt):
        rollback.restore_asset_snapshot(entry["token"])
    assert editor.rows() == [entry]
    if phase == "after_save":
        editor.remove_original()
    else:
        assert not editor.file(_ORIGINAL).exists()
        del editor.registry[_ORIGINAL]
    setattr(editor, phase, None)
    editor.calls.clear()
    assert json.loads(rollback.restore_asset_snapshot(entry["token"]))["ok"] is False
    editor.assert_no_writes()
    assert editor.rows() == [entry]


def test_snapshot_interrupted_after_save_cannot_authorize_replay(editor):
    def interrupt(path):
        raise KeyboardInterrupt()

    editor.after_save = interrupt
    with pytest.raises(KeyboardInterrupt):
        editor.record()
    assert not editor.rows()
    editor.after_save = None
    editor.calls.clear()
    retry = rollback.record_asset_snapshot(
        _ORIGINAL, reason="pre-edit", operation="test", metadata={"tag": "safe"}
    )
    assert json.loads(retry)["ok"] is False
    editor.assert_no_writes()
    assert not editor.rows()


def test_concurrent_restore_can_only_start_one_writer(editor):
    entry = editor.record()
    editor.remove_original()
    duplicate = editor.duplicate_asset
    concurrent = []

    def overlap(source, target):
        # Simulate re-entry before the native API has made the destination visible.
        editor.duplicate_asset = duplicate
        concurrent.append(json.loads(rollback.restore_asset_snapshot(entry["token"]))["ok"])
        return duplicate(source, target)

    editor.duplicate_asset = overlap
    assert json.loads(rollback.restore_asset_snapshot(entry["token"]))["ok"] is True
    assert concurrent == [False]
    assert editor.calls.count(("duplicate", _ORIGINAL)) == 1
    assert editor.calls.count(("save", _ORIGINAL)) == 1
    assert len(editor.rows()) == 2
