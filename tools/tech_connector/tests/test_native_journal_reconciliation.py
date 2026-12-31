"""Guarded native journal recovery against changed and interrupted projects."""

import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration import native_editor_undo_service as undo
from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation


def project(root):
    database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
    return database, undo.NativeEditorUndoJournal(root, database)


def new_material(root, database):
    return execute_native_editor_operation(
        str(root), database, "native.create_material", {"name": "M_Keep", "preset": "unlit"},
    )


@pytest.mark.parametrize("edit", ["payload", "sidecar", "metadata", "dependency", "tampered_copy"])
def test_undo_checks_both_database_and_files_before_removing_creations(tmp_path, edit):
    database, journal = project(tmp_path)
    receipt = new_material(tmp_path, database)
    asset = receipt["affected_asset_id"]
    assert receipt["created_asset_ids"] == [asset]
    assert receipt["expected_states"][asset] == journal.expected_state(asset)
    source = database.asset(asset).source_path
    sidecar = source.with_name(source.name + ".tcmeta")
    token = receipt["undo_token"]
    if edit == "payload":
        source.write_bytes(b"newer source")
    elif edit == "sidecar":
        sidecar.write_bytes(b"newer sidecar")
    elif edit == "metadata":
        database.register_asset(source, "tc.material", asset_id=asset, metadata={"artist": "later"})
    elif edit == "dependency":
        dependency = TCEditorAPI(tmp_path, database=database).create_material("Other")
        database.set_dependencies(asset, [(dependency.asset_id, "parent")])
    else:
        next((journal.root / token / "assets").glob("after-*.bin")).write_bytes(b"tampered")
    state = (source.read_bytes(), sidecar.read_bytes(), database.asset(asset), database.dependency_edges(asset))
    with pytest.raises(RuntimeError):
        project(tmp_path)[1].undo(token)
    assert state == (source.read_bytes(), sidecar.read_bytes(), database.asset(asset),
                     database.dependency_edges(asset))
    assert journal.describe(token)["status"] == "committed"


def test_redo_does_not_overwrite_unregistered_replacement(tmp_path):
    database, journal = project(tmp_path)
    receipt = new_material(tmp_path, database)
    asset = receipt["affected_asset_id"]
    source = database.asset(asset).source_path
    assert journal.undo()["verified"]
    source.write_bytes(b"new document")
    with pytest.raises(RuntimeError, match="Concurrent edit"):
        project(tmp_path)[1].redo()
    assert source.read_bytes() == b"new document"
    assert database.asset(asset) is None


@pytest.mark.parametrize("conflict", [False, True])
def test_interrupt_between_content_and_sidecar_only_finishes_remaining_steps(tmp_path, monkeypatch, conflict):
    database, journal = project(tmp_path)
    receipt = new_material(tmp_path, database)
    token = receipt["undo_token"]
    asset = receipt["affected_asset_id"]
    path = database.asset(asset).source_path
    sidecar = path.with_name(path.name + ".tcmeta")
    before = (path.read_bytes(), sidecar.read_bytes())
    publish = undo.write_reviewed_file

    def interrupt_after_first_file(target, prior, wanted):
        publish(target, prior, wanted)
        raise InterruptedError("stop worker")

    with monkeypatch.context() as patch:
        patch.setattr(undo, "write_reviewed_file", interrupt_after_first_file)
        with pytest.raises(InterruptedError):
            journal.undo(token)
    assert not path.exists() and sidecar.exists() and database.asset(asset)
    later = project(tmp_path)[1]
    if conflict:
        path.write_bytes(b"other creator")
        with pytest.raises(RuntimeError):
            later.undo(token)
        assert path.read_bytes() == b"other creator" and sidecar.read_bytes() == before[1]
    else:
        assert later.undo(token)["verified"]
        assert database.asset(asset) is None and not sidecar.exists()
        assert later.redo(token)["verified"]
        assert (path.read_bytes(), sidecar.read_bytes()) == before


def test_rename_undo_is_scoped_and_preflights_whole_batch(tmp_path):
    database, journal = project(tmp_path)
    api = TCEditorAPI(tmp_path, database=database)
    variable = {"name": "StateReady", "type": "float", "default": 1.0, "replication": "local"}
    assets = [api.create_gameplay_class(label, variables=[dict(variable)]).asset_id
              for label in ("Pilot", "Engineer")]
    receipt = execute_native_editor_operation(str(tmp_path), database, "native.rename_project_symbol",
                                              {"old_name": "StateReady", "new_name": "IsWarm"})
    assert set(receipt["expected_states"]) == set(assets)
    assert not receipt["created_asset_ids"]
    paths = [database.asset(k).source_path for k in sorted(assets)]
    paths[-1].write_bytes(b"third party")
    with pytest.raises(RuntimeError):
        journal.undo()
    assert "IsWarm" in paths[0].read_text() and paths[-1].read_bytes() == b"third party"


def test_foreign_registration_cannot_become_our_creation(tmp_path):
    database, journal = project(tmp_path)
    token = journal.begin("native.operation_sequence", {})
    other, _ = project(tmp_path)
    with database.track_registrations() as tracked:
        created = TCEditorAPI(tmp_path, database=other).create_material("Elsewhere")
    assert not tracked
    with pytest.raises(RuntimeError, match="Unattributed"):
        journal.commit(token)
    assert database.asset(created.asset_id)


def test_automatic_rollback_cannot_be_replayed_as_redo(tmp_path):
    database, journal = project(tmp_path)
    receipt = new_material(tmp_path, database)
    result = journal.undo(receipt["undo_token"], rollback=True)
    assert result["status"] == "rolled_back" and journal.latest_undone() is None
    with pytest.raises(RuntimeError):
        journal.redo(receipt["undo_token"])


def test_interruption_after_commit_resumes_without_changing_revision(tmp_path, monkeypatch):
    database, journal = project(tmp_path)
    created = new_material(tmp_path, database)
    asset = created["affected_asset_id"]
    token = created["undo_token"]
    journal.undo(token)
    original = journal._write_manifest

    def interrupt_final_receipt(folder, manifest):
        if manifest["status"] == "committed":
            raise InterruptedError
        original(folder, manifest)

    monkeypatch.setattr(journal, "_write_manifest", interrupt_final_receipt)
    with pytest.raises(InterruptedError):
        journal.redo(token)
    record = database.asset(asset)
    assert record
    later = project(tmp_path)[1]
    assert later.redo(token)["verified"]
    assert database.asset(asset) == record
    assert json.loads(json.dumps(later.expected_state(asset))) == later.expected_state(asset)


def test_read_only_recovery_snapshot_never_creates_assets_or_journal(tmp_path):
    path = tmp_path / ".tech_connector" / "assets.sqlite3"
    with pytest.raises(FileNotFoundError):
        with AssetDatabase.read_only_snapshot(path):
            pytest.fail("A missing project must stay missing")
    assert not path.parent.exists()
    database, journal = project(tmp_path)
    api = TCEditorAPI(tmp_path)
    material = api.create_material("M_Keep")
    with AssetDatabase.read_only_snapshot(path) as snapshot:
        observed = undo.NativeEditorUndoJournal(tmp_path, snapshot)
        assert snapshot.asset_for_path(database.asset(material.asset_id).source_path).asset_id == material.asset_id
        assert observed.expected_state(material.asset_id) == journal.expected_state(material.asset_id)
        assert observed.expected_state("missing") is None
        assert observed.latest() is None and observed.latest_undone() is None
        assert not hasattr(snapshot, "register_asset")
    assert not journal.root.exists()


@pytest.mark.parametrize("edit", ["metadata", "dependencies"])
def test_registration_proof_rejects_foreign_changes_before_checkpoint(tmp_path, edit):
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        NativeRollbackIncomplete, _confirmed_assets,
    )

    database, journal = project(tmp_path)
    other = AssetDatabase(database.database_path)
    dependency = TCEditorAPI(tmp_path, database=database).create_material("Dependency").asset_id
    with database.track_registrations() as tracked:
        owner = TCEditorAPI(tmp_path, database=database).create_material("Owner").asset_id
        record = other.asset(owner)
        if edit == "metadata":
            other.register_asset(record.source_path, record.asset_type, asset_id=owner, metadata={"new": True})
        else:
            other.set_dependencies(owner, [dependency])
    with pytest.raises(NativeRollbackIncomplete):
        _confirmed_assets(journal, tracked, {dependency})
    assert database.asset(owner)


def test_concurrent_file_recreation_after_database_commit_is_preserved(tmp_path, monkeypatch):
    database, journal = project(tmp_path)
    created = new_material(tmp_path, database)
    asset = created["affected_asset_id"]
    source = database.asset(asset).source_path
    payload = source.read_bytes()
    save = journal._write_manifest

    def fail_receipt(folder, manifest):
        if manifest["status"] == "undone":
            raise InterruptedError()
        save(folder, manifest)

    monkeypatch.setattr(journal, "_write_manifest", fail_receipt)
    with pytest.raises(InterruptedError):
        journal.undo(created["undo_token"])
    assert database.asset(asset) is None
    source.write_bytes(payload)
    with pytest.raises(RuntimeError, match="Concurrent edit"):
        project(tmp_path)[1].undo(created["undo_token"])
    assert source.read_bytes() == payload


@pytest.mark.parametrize("conflict", ["asset_replacement", "sidecar"])
def test_unregistered_foreign_changes_are_preserved_on_failure(tmp_path, monkeypatch, conflict):
    from tech_connector.game_engine.integration.native_editor_operation_service import NativeRollbackIncomplete

    database, _ = project(tmp_path)
    created = new_material(tmp_path, database)
    asset = created["affected_asset_id"]
    source = database.asset(asset).source_path
    sidecar = source.with_name(source.name + ".tcmeta")
    original = source.read_bytes()

    def replacement(self, asset_id, preset):
        if conflict == "asset_replacement":
            made_elsewhere = source.with_suffix(".pending")
            made_elsewhere.write_bytes(b'{"workspace":"in-progress"}')
            made_elsewhere.replace(source)
        else:
            sidecar.write_bytes(b'{"workspace":"in-progress"}')
        raise RuntimeError("Interrupted before registration")

    monkeypatch.setattr(TCEditorAPI, "apply_material_preset", replacement)
    with pytest.raises(NativeRollbackIncomplete, match="replaced or its sidecar"):
        execute_native_editor_operation(str(tmp_path), database, "native.apply_material_preset",
                                        {"asset_id": asset, "preset": "glass"})
    if conflict == "asset_replacement":
        assert source.read_bytes() == b'{"workspace":"in-progress"}'
    else:
        assert sidecar.read_bytes() == b'{"workspace":"in-progress"}'
        assert source.read_bytes() == original


def test_direct_native_dispatch_recovers_from_plausible_but_wrong_effect(tmp_path, monkeypatch):
    database, _ = project(tmp_path)
    created = new_material(tmp_path, database)
    assert created["effect_inspection"]["reader"] == "editor.inspect_authored_asset"
    assert created["effect_inspection"]["passed"]
    asset = created["affected_asset_id"]
    source = database.asset(asset).source_path
    original = source.read_bytes()
    apply = TCEditorAPI.apply_material_preset

    def wrong_preset(self, asset_id, preset):
        apply(self, asset_id, "skin")
        return {"ok": True, "verified": True, "preset": preset}

    monkeypatch.setattr(TCEditorAPI, "apply_material_preset", wrong_preset)
    with pytest.raises(ValueError, match="Saved outcome differs"):
        execute_native_editor_operation(str(tmp_path), database, "native.apply_material_preset",
                                        {"asset_id": asset, "preset": "glass"})
    assert source.read_bytes() == original


def test_unobserved_success_message_does_not_prove_an_edit(tmp_path, monkeypatch):
    database, _ = project(tmp_path)
    editor = TCEditorAPI(tmp_path, database=database)
    character = editor.create_gameplay_class("Character", class_kind="character")
    component = editor.create_stamina_component("Stamina")

    def no_effect(self, **params):
        return {"verified": True, "asset_id": params["asset_id"], "status": "completed"}

    monkeypatch.setattr(TCEditorAPI, "integrate_stamina_character", no_effect)
    receipt = execute_native_editor_operation(
        str(tmp_path), database, "native.integrate_stamina_character",
        {"asset_id": character.asset_id, "component_asset_id": component.asset_id})
    assert not receipt["verified"] and receipt["requires_reconciliation"]
    assert not receipt["undo_available"]


def _dispatch_sequence(root, database, steps, *, active=""):
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.services.prompt.prompt_dispatch_service import NativeOperationSequenceRouteHandler

    context = RequestContext(text="", project_roots=(str(root),),
                             extras={"asset_database": database, "active_native_asset_id": active})
    rows = [{"operation": "native." + method, "keyword_args": params} for method, params in steps]
    return NativeOperationSequenceRouteHandler().execute(
        {"approved": True, "operations": rows}, context, lambda event: None,
    ).metadata


@pytest.mark.parametrize("creator", ["create_character_surface_materials", "create_starter_character"])
def test_asset_set_blocks_implicit_binding_before_any_write(tmp_path, creator):
    database, journal = project(tmp_path)
    selected = TCEditorAPI(tmp_path, database=database).create_material("Selected").asset_id
    result = _dispatch_sequence(tmp_path, database, [
        ("create_material", {"name": "Earlier"}),
        (creator, {"name": "Costume"}),
        ("validate_material", {}),
    ], active=selected)
    assert result["result_type"] == "native_sequence_missing_arguments"
    assert result["missing"] == ["asset_id"]
    assert database.asset_ids() == (selected,)
    assert not journal.root.exists()


def test_asset_set_accepts_explicit_consumer_without_claiming_an_earlier_asset(tmp_path):
    database, journal = project(tmp_path)
    existing = TCEditorAPI(tmp_path, database=database).create_material("Existing").asset_id
    result = _dispatch_sequence(tmp_path, database, [
        ("create_material", {"name": "Uniform"}),
        ("create_character_surface_materials", {"name": "Explorer"}),
        ("validate_material", {"asset_id": existing}),
    ])
    assert result["result_type"] == "native_sequence_completed"
    first, batch, consumer = result["completed_steps"]
    assert not result["affected_asset_id"] and consumer["arguments"]["asset_id"] == existing
    created = set(batch["result"]["materials"].values())
    assert len(created) > 1 and created == set(batch["created_asset_ids"])
    assert set(journal.undo(result["undo_token"])["removed_asset_ids"]) == created | {first["affected_asset_id"]}
    assert database.asset_ids() == (existing,)


@pytest.mark.parametrize("fail_later", [False, True])
def test_grouped_starter_source_follows_undo_redo_and_failure_rollback(tmp_path, fail_later):
    database, journal = project(tmp_path)
    steps = [
        ("create_starter_character", {"name": "Climber"}),
        ("create_material", {"name": "Jacket"}),
        ("validate_material", {}),
    ]
    if fail_later:
        steps.append(("create_material", {"name": "Jacket"}))
    result = _dispatch_sequence(tmp_path, database, steps)
    assert result["result_type"] == ("native_sequence_rolled_back" if fail_later else "native_sequence_completed")
    starter, material, consumer = result["completed_steps"]
    assert consumer["arguments"]["asset_id"] == material["affected_asset_id"]
    mesh = Path(starter["result"]["mesh_source_path"])
    assert set(starter["created_sources"]) == {str(mesh)}
    if fail_later:
        assert not database.asset_ids() and not mesh.exists()
        return
    original = mesh.read_bytes()
    token = result["undo_token"]
    instance = tmp_path / "Copy.skmesh.tcasset"
    instance.write_bytes(database.asset(starter["result"]["skeletal_mesh_asset_id"]).source_path.read_bytes())
    with pytest.raises(RuntimeError, match="Another scene or mesh"):
        journal.undo(token)
    assert mesh.read_bytes() == original
    instance.unlink()
    assert journal.undo(token)["verified"]
    assert not database.asset_ids() and not mesh.exists()
    assert project(tmp_path)[1].redo(token)["verified"]
    assert mesh.read_bytes() == original and database.asset(starter["result"]["skeletal_mesh_asset_id"])


@pytest.mark.parametrize("conflict", ["replaced", "duplicate"])
def test_sequence_rejects_changed_or_reclaimed_sources(tmp_path, monkeypatch, conflict):
    from tech_connector.game_engine.integration import native_editor_operation_service as native

    database, _ = project(tmp_path)
    finish = undo.NativeEditorUndoJournal.finish_sequence_step
    sources = {}
    calls = []

    def after_step(journal, token, number, **changes):
        finish(journal, token, number, **changes)
        if number == 1:
            sources.update(changes["created_sources"])
            if conflict == "replaced":
                Path(next(iter(sources))).write_bytes(b"independent edit")

    def execute(root, db, key, params, **options):
        calls.append(key)
        receipt = execute_native_editor_operation(root, db, key, params, **options)
        if conflict == "duplicate" and len(calls) == 2:
            receipt["created_sources"] = dict(sources)
        return receipt

    monkeypatch.setattr(undo.NativeEditorUndoJournal, "finish_sequence_step", after_step)
    monkeypatch.setattr(native, "execute_native_editor_operation", execute)
    result = _dispatch_sequence(tmp_path, database, [
        ("create_starter_character", {"name": "Scout"}),
        ("create_material", {"name": "Pack"}),
    ])
    assert result["result_type"] == "native_sequence_rollback_incomplete"
    assert result["requires_reconciliation"] and result["undo_token"]
    if conflict == "replaced":
        assert calls == ["native.create_starter_character"]
        assert Path(next(iter(sources))).read_bytes() == b"independent edit"
    else:
        assert len(calls) == 2 and "duplicate" in result["error"].lower()


def test_registered_level_alone_cannot_verify_a_multi_asset_project(tmp_path):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation

    project = open_editor_api(tmp_path / "Garden")
    reported = execute_native_editor_operation(
        str(project.project_root), project.database, "native.create_game_project_from_template",
        {"project_name": "Meadow"},
    )
    assert len(reported["created_asset_ids"]) > 1 and reported["created_sources"]
    assert reported["requires_reconciliation"] and not reported["verified"]
    assert reported["effect_inspection"]["passed"] is False
    assert reported["undo_scope"] == "tracked_assets_and_sources_only"
    journal = undo.NativeEditorUndoJournal(project.project_root, project.database)
    folder = project.project_root / "Assets" / "Characters" / "John"
    files = {path for path in folder.rglob("*") if path.is_file()}
    assert files and files <= set(map(Path, reported["created_sources"]))
    assert {path.suffix for path in files} == {".obj", ".bmp", ".f32"}
    token = reported["undo_token"]
    scene, = (project.project_root / "Assets").rglob("*.tcscene")
    copy = tmp_path / "Garden" / "Custom" / "Another.tcscene"
    copy.parent.mkdir()
    copy.write_bytes(scene.read_bytes())
    with pytest.raises(RuntimeError, match="Another scene"):
        journal.undo(token)
    assert all(path.is_file() for path in files)
    copy.unlink()
    protected = next(folder.rglob("*.bmp"))
    protected.write_bytes(b"independent texture change")
    with pytest.raises(RuntimeError, match="replaced or edited"):
        journal.undo(token)
    assert protected.read_bytes() == b"independent texture change"
    assert scene.is_file() and all(path.is_file() for path in files)


@pytest.mark.parametrize("sidecar", [False, True])
def test_identical_file_replacement_does_not_transfer_registration_ownership(tmp_path, sidecar):
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        NativeRollbackIncomplete, _confirmed_assets,
    )

    database, journal = project(tmp_path)
    with database.track_registrations() as tracked:
        key = TCEditorAPI(tmp_path, database=database).create_material("Paint").asset_id
    source = database.asset(key).source_path
    target = source.with_name(source.name + ".tcmeta") if sidecar else source
    other = tmp_path / "other"
    other.write_bytes(target.read_bytes())
    other.replace(target)
    with pytest.raises(NativeRollbackIncomplete):
        _confirmed_assets(journal, tracked, set())
    assert database.asset(key) and target.is_file()


@pytest.mark.parametrize("conflict", ["different", "owner", "concurrent", "interrupted", "reused"])
def test_character_source_publication_only_owns_its_new_files(tmp_path, monkeypatch, conflict):
    import hashlib
    from types import SimpleNamespace
    from tech_connector.game_engine.assets.default_character_service import publish_character_files
    from tech_connector.services.project_edit import publication

    stage = tmp_path / "staging"
    stage.mkdir()
    root = tmp_path / "Assets" / "Characters" / "John"
    root.mkdir(parents=True)
    first, second = root / "first.obj", root / "second.obj"
    outputs = {}
    for path in (first, second):
        data = path.name.encode()
        outputs[path.name] = hashlib.sha256(data).hexdigest()
        (stage / path.name).write_bytes(data)
    doc = SimpleNamespace(metadata={"default_character": {"runtime_sources": outputs}})
    if conflict == "different":
        second.write_bytes(b"other")
    elif conflict == "owner":
        second.with_suffix(".obj.tcmeta").write_bytes(b"owner")
    elif conflict == "concurrent":
        publish = publication._publish_if_vacant

        def competing(source, target):
            if target == second:
                target.write_bytes(b"other")
            publish(source, target)

        monkeypatch.setattr(publication, "_publish_if_vacant", competing)
    elif conflict == "reused":
        second.write_bytes(second.name.encode())
        version = second.stat().st_mtime_ns
        with publish_character_files(tmp_path, stage, doc) as created:
            assert set(created) == {str(first)}
        assert second.stat().st_mtime_ns == version
        return

    with pytest.raises((FileExistsError, RuntimeError, InterruptedError)):
        with publish_character_files(tmp_path, stage, doc):
            assert conflict == "interrupted"
            raise InterruptedError("failure before registration")
    assert not first.exists()
    if conflict in {"concurrent", "different"}:
        assert second.read_bytes() == b"other"
    else:
        assert not second.exists()
    if conflict == "owner":
        assert second.with_suffix(".obj.tcmeta").read_bytes() == b"owner"


@pytest.mark.parametrize("committed", [False, True])
def test_template_handles_interrupted_level_registration(tmp_path, monkeypatch, committed):
    from contextlib import contextmanager
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.game_engine.authoring.game_template_service import GameTemplateService

    project = open_editor_api(tmp_path / "Garden")
    service = GameTemplateService(project.project_root, project.database, project.registry)
    batch_context = project.database.recovery_batch
    hits = []

    @contextmanager
    def interrupt():
        with batch_context() as batch:
            yield batch
            captured = getattr(batch._capture, "assets", None)
            active = bool(captured and captured.created_sources and not hits)
            if active:
                hits.append(len(captured.created_sources))
                if not committed:
                    raise InterruptedError("transaction lost before commit")
        if active:
            raise InterruptedError("transaction response lost")

    monkeypatch.setattr(project.database, "recovery_batch", interrupt)
    with pytest.raises(InterruptedError):
        service.create_project(project_name="Cedar")
    assert len(hits) == 1 and hits[0] > 1
    assert not project.database.asset_ids()
    assert not [p for p in (project.project_root / "Assets").rglob("*") if p.is_file()]
