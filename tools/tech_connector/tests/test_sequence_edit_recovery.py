"""Exercise real saved timeline edits, interrupted submissions and competing authors."""
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets import sequence_asset_service as timeline
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.submission_recovery import prepare_submission, reconcile


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path / "history")
    project = open_editor_api(tmp_path / "scene")
    project.film = project.create_level_sequence("Tracking").asset_id
    track = project.add_sequence_track(project.film, "transform", name="Dolly")
    section = project.add_sequence_section(project.film, track["id"], "Long shot", 3, 41)
    project.target = dict(track_id=track["id"], section_id=section["id"])
    project.add_sequence_key(project.film, **project.target, channel_name="translation.z", frame=8, value=22)
    return project


def arguments(api, operation):
    if operation == "duplicate_sequence_section":
        return {**api.target, "frame_offset": 57, "row_offset": 3}
    if operation == "split_sequence_section":
        return {**api.target, "frame": 23}
    if operation == "add_sequence_binding":
        return {"name": "Focus", "object_id": "hero", "component_path": "Eyes"}
    if operation == "author_sequence_camera_cuts":
        camera = api.create_asset("tc.cinematic_camera", "Close").asset_id
        return {"cameras": [{"name": "Wide", "duration_frames": 24, "object_id": "Establish",
                             "transform_keys": [{"channel": "translation.x", "frame": 5, "value": -15.25}]},
                            {"name": "Near", "camera_asset_id": camera, "end_frame": 360}]}
    raise AssertionError(operation)


def submit(api, operation, params):
    root = str(api.project_root)
    action = {"type": "execute_dcc", "id": "edit", "args": {
        "host": "tech_connector", "operation": "editor." + operation,
        "params": {"asset_id": api.film, **params}}}
    plan = {"host_session_snapshot": {"host": "tech_connector", "project_dir": root}, "actions": [action]}
    prepared = prepare_submission(plan, project_root=root)
    assert prepared["ready"], prepared
    assert "state:garden.edit.v1" in prepared["readers"]["edit"]

    def context():
        return engine.ExecutionContext(project_root=root, approved=True, policy=prepared["policy"])

    def recover():
        report = reconcile(engine.ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        return report["status"]

    result = engine.ActionExecutionEngine().execute_plan(prepared["graph"], context())
    return result, recover


@pytest.mark.parametrize("operation", ["duplicate_sequence_section", "split_sequence_section",
                                       "add_sequence_binding", "author_sequence_camera_cuts"])
@pytest.mark.parametrize("interrupted", [False, True])
def test_sequence_edits_need_the_exact_reserved_rows(project, monkeypatch, operation, interrupted):
    params = arguments(project, operation)
    before = project.get_level_sequence(project.film)
    execute = engine._handle_execute_dcc
    calls = []

    def dispatch(action, context, **options):
        result = execute(action, context, **options)
        if action["id"] == "edit":
            calls.append(action["id"])
            if interrupted:
                raise ConnectionError("Editor closed after saving")
        return result

    monkeypatch.setattr(engine, "_handle_execute_dcc", dispatch)
    result, recover = submit(project, operation, params)
    assert calls == ["edit"], result.get("action_statuses")
    assert result["acceptance"]["verified"] == (not interrupted), result.get("action_statuses")
    assert recover() == "postconditions_observed"
    changed = project.get_level_sequence(project.film)
    sections = changed["tracks"][0]["sections"]
    if operation == "split_sequence_section":
        assert [(clip["start_frame"], clip["end_frame"]) for clip in sections] == [(3, 23), (23, 41)]
        assert sections[1]["source_offset"] == 20.0 and sections[1]["channels"] == sections[0]["channels"]
        created = sections[1]
    elif operation == "duplicate_sequence_section":
        assert sections[0] == before["tracks"][0]["sections"][0]
        assert sections[1]["row"] == 3 and sections[1]["start_frame"] == 60 and sections[1]["end_frame"] == 98
        created = sections[1]
    elif operation == "add_sequence_binding":
        created = changed["bindings"][-1]
        assert created["object_id"] == "hero" and created["component_path"] == "Eyes"
    else:
        assert changed["playback_range"]["end"] == 360
        assert [track["type"] for track in changed["tracks"][1:]] == ["transform", "camera", "camera_cut"]
        assert changed["tracks"][1]["sections"][0]["channels"][0]["keys"][0]["value"] == -15.25
        cuts = changed["tracks"][-1]["sections"]
        assert [row["asset_id"] for row in cuts] == [item["id"] for item in changed["bindings"]]
        assert project.database.dependency_edges(project.film) == (
            (params["cameras"][1]["camera_asset_id"], "sequence_reference"),)
        created = cuts[1]
    created["id"] += "_other"
    project.update_level_sequence(project.film, changed)
    assert recover() != "postconditions_observed"
    assert calls == ["edit"]


@pytest.mark.parametrize("failure", ["noop", "wrong_offset", "extra_id", "protected", "source", "sidecar"])
def test_competing_or_incomplete_edit_never_clobbers_the_source(project, monkeypatch, failure):
    original = timeline.SequenceAssetService.update
    asset = project.database.asset(project.film)
    saved = asset.source_path.read_bytes()
    sidecar = Path(str(asset.source_path) + ".tcmeta")
    other = saved + b" "
    metadata = json.loads(sidecar.read_bytes())

    def modified(service, key, values):
        if failure == "noop":
            return asset
        if failure == "wrong_offset":
            values["tracks"][0]["sections"][-1]["start_frame"] += 1
        elif failure == "extra_id":
            timeline.new_binding("Unrequested")
        elif failure == "protected":
            values["render_settings"]["burn_in"] = True
        elif failure == "source":
            asset.source_path.write_bytes(other)
        elif failure == "sidecar":
            sidecar.write_text(json.dumps({**metadata, "external": "keep"}))
        return original(service, key, values)

    monkeypatch.setattr(timeline.SequenceAssetService, "update", modified)
    operation = "duplicate_sequence_section"
    result, recover = submit(project, operation, arguments(project, operation))
    assert not result["acceptance"]["verified"]
    assert recover() != "postconditions_observed"
    assert asset.source_path.read_bytes() == (other if failure == "source" else saved)
    if failure == "sidecar":
        assert json.loads(sidecar.read_bytes())["external"] == "keep"


@pytest.mark.parametrize("mode", ["interrupt", "substitute"])
def test_registration_failure_never_undoes_a_competing_edit(project, monkeypatch, mode):
    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase

    asset = project.database.asset(project.film)
    register = AssetDatabase.register_asset
    observed = []

    def race(database, path, *args, **kwargs):
        if Path(path) == asset.source_path:
            if mode == "interrupt":
                observed.append(asset.source_path.read_bytes())
                raise InterruptedError("Lost registration after publishing the timeline")
            data = json.loads(asset.source_path.read_bytes())
            data["properties"]["tracks"][0]["name"] = "External version"
            foreign = json.dumps(data).encode()
            asset.source_path.write_bytes(foreign)
            observed.append(foreign)
        return register(database, path, *args, **kwargs)

    monkeypatch.setattr(AssetDatabase, "register_asset", race)
    operation = "split_sequence_section"
    result, recover = submit(project, operation, arguments(project, operation))
    assert not result["acceptance"]["verified"]
    assert recover() != "postconditions_observed"
    assert observed == [asset.source_path.read_bytes()]


def test_concurrent_camera_revision_invalidates_saved_cut_evidence(project):
    operation = "author_sequence_camera_cuts"
    params = arguments(project, operation)
    result, recover = submit(project, operation, params)
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    camera = project.database.asset(params["cameras"][1]["camera_asset_id"])
    old = camera.source_path.read_bytes()
    camera.source_path.write_bytes(old + b" ")
    project.database.register_asset(camera.source_path, camera.asset_type, asset_id=camera.asset_id)
    assert recover() != "postconditions_observed"
    camera.source_path.write_bytes(old)
    project.database.register_asset(camera.source_path, camera.asset_type, asset_id=camera.asset_id)
    assert recover() != "postconditions_observed"


def test_reviewed_camera_removed_before_write_preserves_timeline(project, monkeypatch):
    operation = "author_sequence_camera_cuts"
    params = arguments(project, operation)
    camera = project.database.asset(params["cameras"][1]["camera_asset_id"])
    original = timeline.SequenceAssetService.update
    before = project.get_level_sequence(project.film)

    def remove_camera(service, key, values):
        camera.source_path.unlink()
        return original(service, key, values)

    monkeypatch.setattr(timeline.SequenceAssetService, "update", remove_camera)
    result, recover = submit(project, operation, params)
    assert not camera.source_path.exists()
    assert not result["acceptance"]["verified"] and recover() != "postconditions_observed"
    assert project.get_level_sequence(project.film) == before
