"""Import proof uses the original source, project files, sidecars and persistent registrations."""
import json
import os
from pathlib import Path
from threading import Event

import pytest

from tech_connector.game_engine.assets.asset_metadata_service import asset_metadata_path
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.project_edit import publication
from tech_connector.services.submission_recovery import prepare_submission
from tech_connector.tests.test_asset_batch_recovery import dispatch, plan


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path / "history")
    return open_editor_api(tmp_path / "Project")


def review(api, source, method="import_asset", **options):
    request = plan(api, method)
    request["actions"][0]["args"]["params"] = {"source_path": str(source), **options}
    return prepare_submission(request, project_root=str(api.project_root))


def make_source(project, extension):
    source = project.project_root.parent / ("Twilight." + extension)
    source.write_bytes(b"offline source fixture")
    return source


def replace_identical(path):
    original = path.stat()
    peer = path.with_name("peer")
    peer.write_bytes(path.read_bytes())
    os.utime(peer, ns=(original.st_atime_ns, original.st_mtime_ns))
    peer.replace(path)
    assert path.stat().st_ino != original.st_ino


@pytest.mark.parametrize("lost", [False, True])
@pytest.mark.parametrize("method,extension", [
    ("import_asset", "png"), ("import_asset", "ma"), ("ingest_source_asset", "blend"),
    ("ingest_source_asset", "vdb"), ("ingest_source_asset", "mtlx"),
])
def test_interrupted_reply_requires_original_and_registered_product(project, monkeypatch, lost, method, extension):
    source = make_source(project, extension)
    approved = review(project, source, method)
    assert approved["ready"], approved
    original = engine._handle_execute_dcc
    calls = []

    def lose_reply(action, context, **options):
        calls.append(action["id"])
        response = original(action, context, **options)
        if lost:
            raise ConnectionError("Reply lost after commit")
        return response

    monkeypatch.setattr(engine, "_handle_execute_dcc", lose_reply)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (not lost), result.get("error")
    row, = project.database.list_assets()
    assert recover() == "postconditions_observed"
    output = row.source_path
    if extension != "png":
        assert output.suffix == ".tcasset"
        props = json.loads(output.read_bytes())["properties"]
        output = project.project_root / props["managed_source_path"]
        assert output.stat().st_mtime_ns == props["source_modified_ns"]
    assert output.read_bytes() == source.read_bytes()
    replace_identical(output)
    assert recover() != "postconditions_observed"
    assert calls == ["create"] and output.read_bytes() == source.read_bytes()


@pytest.mark.parametrize("extension", ["ma", "png"])
@pytest.mark.parametrize("field", ["origin", "output", "metadata"])
def test_stale_import_review_cannot_write(project, extension, field):
    source = make_source(project, extension)
    approved = review(project, source)
    assert approved["ready"]
    target = project.project_root / "Assets" / ("Twilight.dccscene.tcasset" if extension == "ma" else source.name)
    if field == "origin":
        replace_identical(source)
    else:
        if field == "metadata":
            target = asset_metadata_path(target)
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(b"peer")
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"] and recover() != "postconditions_observed"
    assert not project.database.asset_ids() and not project.database.pending_asset_sets()
    assert not list((project.project_root / "SourceContent").rglob("*.ma"))
    if field != "origin":
        assert target.read_bytes() == b"peer"


@pytest.mark.parametrize("properties", [{"source_hash": "not evidence"}, {"references": ["tc.asset.missing"]}])
def test_wrapper_provenance_and_missing_references_rejected_before_publication(project, properties):
    source = make_source(project, "ma")
    assert not review(project, source, "ingest_source_asset", properties=properties)["ready"]
    with pytest.raises(ValueError):
        project.ingest_source_asset(source, properties=properties)
    assert not project.database.asset_ids() and not list((project.project_root / "SourceContent").rglob("*.ma"))


@pytest.mark.parametrize("extension", ["png", "ma"])
@pytest.mark.parametrize("conflict", ["none", "edit", "replace"])
def test_recovery_of_staged_import_checks_every_file_before_moving_any(project, monkeypatch, extension, conflict):
    source = make_source(project, extension)
    paths = []
    publish = publication._publish_if_vacant
    root = project.project_root

    def interrupt(stage, target):
        publish(stage, target)
        if any(target.is_relative_to(root / parent) for parent in ("Assets", "SourceContent")):
            paths.append(target)
            if len(paths) == (3 if extension == "ma" else 2):
                raise KeyboardInterrupt("Publication interrupted after final move")

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(publication, "_publish_if_vacant", interrupt)
        project.assets.import_asset(source)
    assert paths and not project.database.asset_ids()
    if conflict == "edit":
        paths[-1].write_bytes(b"late edit")
    elif conflict == "replace":
        replace_identical(paths[0])
    before = {path: path.read_bytes() for path in paths}
    for index in range(2):
        api = open_editor_api(root)
        assert not api.database.asset_ids()
        if conflict == "none":
            statuses = [entry["status"] for entry in api.assets.creation_recovery]
            assert statuses == (["restored"] if not index else [])
            assert not any(path.exists() for path in paths)
        else:
            assert api.assets.creation_recovery[0]["status"] == "inspection_required"
            assert {path: path.read_bytes() for path in paths} == before
    assert source.read_bytes() == b"offline source fixture"


def ingest(project, source, name):
    result = execute_native_editor_operation(
        str(project.project_root), project.database, "native.ingest_source_asset",
        {"source_path": str(source), "name": name},
    )
    assert result["verified"] and result["undo_available"]
    return result["undo_token"], Path(result["result"]["managed_source_path"])


def test_reused_source_survives_undo_and_owner_cannot_remove_shared_source(project):
    source = make_source(project, "ma")
    first, managed = ingest(project, source, "First")
    stamp = managed.stat()
    second, reused = ingest(project, source, "Second")
    assert reused == managed and managed.stat().st_ino == stamp.st_ino
    history = NativeEditorUndoJournal(project.project_root, project.database)
    with pytest.raises(RuntimeError):
        history.undo(first)
    assert len(project.database.asset_ids()) == 2
    history.undo(second)
    assert managed.exists() and managed.stat().st_ino == stamp.st_ino
    history.undo(first)
    assert not managed.exists()
    history.redo(first)
    assert managed.read_bytes() == source.read_bytes() and managed.stat().st_mtime_ns == stamp.st_mtime_ns
    history.undo(first)
    assert source.is_file() and not managed.exists()


@pytest.mark.parametrize("extension", ["ma", "png"])
def test_cancellation_during_copy_leaves_no_public_files(project, extension):
    source = make_source(project, extension)
    stop = Event()
    with pytest.raises((InterruptedError, RuntimeError)):
        project.assets.import_asset(source, cancellation_event=stop, progress_callback=lambda *_: stop.set())
    assert stop.is_set() and not project.database.asset_ids() and not project.database.pending_asset_sets()
    assert not [path for sub in ("Assets", "SourceContent")
                for path in (project.project_root / sub).rglob("*") if path.is_file()]


@pytest.mark.parametrize("mode", ["raw", "managed", "reuse", "reuse_replaced"])
def test_direct_import_rechecks_inputs_after_last_public_move(project, monkeypatch, mode):
    source = make_source(project, "png" if mode == "raw" else "ma")
    victim = source
    if mode.startswith("reuse"):
        managed = project.project_root / "SourceContent" / "maya" / source.name
        managed.parent.mkdir(parents=True, exist_ok=True)
        managed.write_bytes(source.read_bytes())
        if mode == "reuse_replaced":
            victim = managed
    publish = publication._publish_if_vacant
    changes = []

    def race(stage, target):
        publish(stage, target)
        if target.is_relative_to(project.project_root / "Assets") and target.suffix == ".tcmeta":
            replace_identical(victim)
            changes.append(victim.stat().st_ino)

    with monkeypatch.context() as patch, pytest.raises(OSError, match="input changed"):
        patch.setattr(publication, "_publish_if_vacant", race)
        project.assets.import_asset(source)
    assert changes and not project.database.asset_ids()
    reopened = open_editor_api(project.project_root)
    assert reopened.assets.creation_recovery[0]["status"] == "restored"
    assert victim.stat().st_ino == changes[0] and not reopened.database.asset_ids()
    if mode.startswith("reuse"):
        assert managed.read_bytes() == source.read_bytes()
