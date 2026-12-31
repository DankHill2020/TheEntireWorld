"""Saved rig graphs must retain the whole capture and survive lost responses."""
from pathlib import Path

import pytest

from tech_connector.benchmarks.tests.test_rig_asset_ingestion import _rig_document, _source
from tech_connector.game_engine.assets import rig_import_service
from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal
from tech_connector.services import action_execution_engine as engine
from tech_connector.tests.test_sequence_import_recovery import dispatch, project, replace_identical, review

METHOD = "ingest_dcc_rig"


def request(api):
    document = _rig_document()
    document["joints"].append({"name": "head", "parent": "spine1"})
    return {"source_asset_id": _source(api.project_root, api.database), "document": document}


def inventory(api):
    return {
        p: (p.stat().st_ino, p.read_bytes()) for p in (api.project_root / "Assets").rglob("*") if p.is_file()
    }, api.database.list_assets()


@pytest.mark.parametrize("lost", [False, True])
def test_verify_saved_companions_without_replaying(project, lost, monkeypatch):
    params = request(project)
    approved = review(project, METHOD, params)
    assert approved["ready"], approved
    execute = engine._handle_execute_dcc
    calls = []

    def save(action, context, **options):
        calls.append(action["id"])
        result = execute(action, context, **options)
        if lost:
            raise ConnectionError("Lost the response")
        return result

    monkeypatch.setattr(engine, "_handle_execute_dcc", save)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (not lost), result.get("error")
    parts = {r.asset_type: r for r in project.database.list_assets() if r.asset_id != params["source_asset_id"]}
    assert len(parts) == 10
    key = parts["tc.rig_definition"].asset_id
    restored = project.export_rig_document(key)
    for field in ("mapping", "measurements", "axis_conventions"):
        assert restored[field] == params["document"][field]
    for field in ("constraints", "deformers"):
        original = params["document"][field]
        assert len(restored[field]) == len(original)
        for expected, saved in zip(original, restored[field]):
            assert expected.items() <= saved.items()
        assert restored[field][-1]["source_owned"] is True
    assert recover() == recover() == "postconditions_observed"
    replace_identical(parts["tc.corrective_shape_set"].source_path)
    changed = inventory(project)
    assert recover() != "postconditions_observed"
    assert inventory(project) == changed and calls == ["create"]


@pytest.mark.parametrize("problem", [
    "target", "mesh", "malformed", "duplicate", "mapping", "module", "incomplete", "unknown", "specialist",
    "neutral", "wrong_skeleton", "conflicting_counts", "missing_shapes",
])
def test_bad_capture_cannot_leave_a_partial_rig(project, problem):
    params = request(project)
    doc = params["document"]
    if problem == "target":
        doc["controls"][0]["target"] = "absent"
    elif problem == "mesh":
        doc["base_mesh_asset_id"] = "tc.asset.missing"
    elif problem == "neutral":
        doc["neutral_pose"]["absent"] = {}
    elif problem == "wrong_skeleton":
        doc["modules"][0]["skeleton_asset_id"] = params["source_asset_id"]
    elif problem == "conflicting_counts":
        doc.update(blend_shapes=[{"name": "smile"}], vertex_count=6, base_mesh_vertex_count=4)
    elif problem == "missing_shapes":
        doc["blend_shape_evaluation_order"] = ["smile"]
    elif problem == "malformed":
        doc["controls"].append("not a record")
    elif problem == "duplicate":
        doc["modules"].append(dict(doc["modules"][0]))
    elif problem == "mapping":
        doc["mapping"]["head"] = "not captured"
    elif problem == "module":
        doc["modules"][0]["nodes"].append("absent")
    elif problem == "incomplete":
        doc["capture_metadata"] = {"truncated": True}
    elif problem == "unknown":
        doc["extra_solvers"] = [{"enabled": True}]
    else:
        doc["specialist_assets"] = [{"type_id": "tc.facial_rig", "properties": None}]
    before = inventory(project)
    assert not review(project, METHOD, params)["ready"]
    assert inventory(project) == before and not project.database.pending_asset_sets()


def test_converter_cannot_omit_the_requested_control(project, monkeypatch):
    params = request(project)
    project_before = inventory(project)
    convert = rig_import_service._describe_rig

    def omit_control(source, document, *args, **kwargs):
        return convert(source, dict(document, controls=document["controls"][:1]), *args, **kwargs)

    monkeypatch.setattr(rig_import_service, "_describe_rig", omit_control)
    assert not review(project, METHOD, params)["ready"]
    assert inventory(project) == project_before


@pytest.mark.parametrize("raw", [False, True])
def test_review_pins_source_and_managed_file(project, raw):
    params = request(project)
    approved = review(project, METHOD, params)
    assert approved["ready"]
    path = project.database.asset(params["source_asset_id"]).source_path
    if raw:
        path, = (p for p in (project.project_root / "SourceContent").rglob("*.ma") if p.is_file())
    replace_identical(Path(path))
    changed = inventory(project)
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"]
    assert recover() != "postconditions_observed" and inventory(project) == changed


def test_native_undo_redo_preserves_references_and_source(project):
    params = request(project)
    before = inventory(project)
    outcome = execute_native_editor_operation(str(project.project_root), project.database, "native." + METHOD, params)
    assert outcome["verified"] and outcome["undo_available"], outcome
    keys = outcome["result"]["asset_ids"]
    assert len(set(keys)) == 10
    graph = {key: project.database.dependency_edges(key) for key in keys}
    journal = NativeEditorUndoJournal(project.project_root, project.database)
    assert journal.undo(outcome["undo_token"])["verified"]
    assert inventory(project) == before
    assert journal.redo(outcome["undo_token"])["verified"]
    assert graph == {key: project.database.dependency_edges(key) for key in keys}


@pytest.mark.parametrize("conflict", [False, True])
def test_direct_undo_checks_all_members_before_removing_any(project, conflict):
    params = request(project)
    before = inventory(project)
    result = project.ingest_dcc_rig(**params)
    operations = project.rig_assets.operations
    assert operations.undo_label == "Import rig assets"
    if conflict:
        replace_identical(project.database.asset(result["asset_ids"][1]).source_path)
        changed = inventory(project)
        with pytest.raises(ValueError):
            operations.undo_last()
        assert inventory(project) == changed
    else:
        operations.undo_last()
        assert inventory(project) == before


@pytest.mark.parametrize("solver", ["facs", "FACS"])
def test_facial_controls_cannot_rename_later_rig_parts(project, solver):
    params = request(project)
    params["document"].update(
        facial_rig={"controls": [{"name": "jaw_ctrl"}], "solver": {"type": solver}},
        body_rig={"controls": [{"name": "cog_ctrl"}], "modules": [{"name": "spine"}]},
    )
    approved = review(project, METHOD, params)
    assert approved["ready"], approved
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"], result.get("error")
    records = {r.asset_type: r for r in project.database.list_assets()}
    for kind, suffix in (("tc.body_rig", "body"), ("tc.facial_rig", "face")):
        assert records[kind].source_path.name.lower().startswith("herorig_" + suffix + ".")
    restored = project.export_rig_document(records["tc.rig_definition"].asset_id)
    assert restored["facial_rig"]["controls"][0]["control_id"] == "jaw_ctrl"
    assert recover() == "postconditions_observed"
