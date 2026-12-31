"""Reopen real Garden levels to prove prompt edits and interrupted write recovery."""
from __future__ import annotations

import copy
import gzip
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.submission_recovery import prepare_submission, reconcile


def _review(project, level, patch):
    root = str(project.project_root)
    action = {"type": "execute_dcc", "id": "author", "args": {
        "host": "tech_connector", "operation": "editor.apply_playable_world_part",
        "params": {"level_asset_id": level, "patch": patch}}}
    graph = {"host_session_snapshot": {"host": "tech_connector", "project_dir": root}, "actions": [action]}
    ready = prepare_submission(graph, project_root=root)
    assert ready["ready"], ready["errors"]
    return ready, engine.ExecutionContext(project_root=root, approved=True, policy=ready["policy"])


def test_template_follow_up_survives_a_lost_reply_and_detects_unrelated_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    root = tmp_path / "project"
    api = open_editor_api(root)
    project = api.create_game_project_from_template(template_id="third_person", project_name="Ridge")
    level = project["level_asset_id"]
    before = api.inspect_level_change(level, "actor_inventory")
    placement = {"position": [7.0, 1.0, 12.0]}
    actor = {"name": "SurveyPost", "transform": placement, "render": {"mesh": "builtin:cube"}}
    patch = {"entities": [actor], "transforms": [{"name": "Ramp", "position": [1, 0, 11]}],
             "hud_text": "Locate the survey post", "begin_play": [
                 {"node_id": "survey_start", "operation": "event.emit", "arguments": ["SurveyStarted"]}]}
    ready, context = _review(api, level, patch)
    dispatch = engine._handle_execute_dcc
    writes = []

    def lose_reply(action, context, **kwargs):
        receipt = dispatch(action, context, **kwargs)
        if action["type"] == "execute_dcc":
            writes.append(action["id"])
            raise ConnectionError("Lost reply after saving")
        return receipt

    monkeypatch.setattr(engine, "_handle_execute_dcc", lose_reply)
    report = engine.ActionExecutionEngine().execute_plan(ready["graph"], context)
    assert not report["acceptance"]["verified"]
    assert writes == ["author"], str(report.get("action_statuses"))[:1700]
    reopened = open_editor_api(root)
    after = reopened.inspect_level_change(level, "actor_inventory")
    assert after["protected_hash"] == before["protected_hash"]
    expected = copy.deepcopy(before["world"])
    ramp = next(row for row in expected["entities"] if row["name"] == "Ramp")
    ramp["transform"]["position"] = [1, 0, 11]
    expected["entities"].append(dict(actor, entity_id=after["world"]["entities"][-1]["entity_id"]))
    expected["hud_text"] = patch["hud_text"]
    expected.setdefault("begin_play", []).extend(patch["begin_play"])
    assert after["world"] == expected
    record = reopened.database.asset(level)
    assert hashlib.sha256(record.source_path.read_bytes()).hexdigest() == record.content_hash

    def recover():
        return reconcile(engine.ActionExecutionEngine(), ready["graph"], context, ready["submission_id"])

    result = recover()
    assert result["status"] == "postconditions_observed", result
    assert result["writes_dispatched"] == 0
    reopened.apply_playable_world_part(level, {"entities": [{"name": "SeparateWork"}]})
    result = recover()
    assert result["status"] == "reconciliation_required"
    assert result["writes_dispatched"] == 0 and writes == ["author"]


@pytest.mark.parametrize("case", ["stored", "ignored", "collateral"])
def test_verified_patch_needs_exact_persisted_changes(tmp_path, monkeypatch, case):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    api = open_editor_api(tmp_path / "Project")
    level = api.create_validation_world(name="Arena")["level_asset_id"]
    change = {"hud_text": "Follow the signal", "input_bindings": {"jump": "SPACE"},
              "entities": [{"name": "Marker", "role": "landmark"}]}
    ready, context = _review(api, level, change)
    publish = type(api.level_authoring)._save

    def save(self, record, document, blobs, **kwargs):
        if case == "ignored":
            return  # A writer receipt alone cannot prove the edit took effect.
        if case == "collateral":
            document.metadata["runtime_world"]["simulation"] = {"time_scale": 0.25}
        publish(self, record, document, blobs, **kwargs)

    monkeypatch.setattr(type(api.level_authoring), "_save", save)
    report = engine.ActionExecutionEngine().execute_plan(ready["graph"], context)
    assert report["acceptance"]["verified"] is (case == "stored"), report["status"]
    result = reconcile(engine.ActionExecutionEngine(), ready["graph"], context, ready["submission_id"])
    assert (result["status"] == "postconditions_observed") is (case == "stored"), result
    assert not result["writes_dispatched"]


def test_compilation_cannot_overwrite_a_concurrent_level_save(tmp_path, monkeypatch):
    from tech_connector.game_engine.runtime import tc_player_build_service

    api = open_editor_api(tmp_path)
    level = api.create_validation_world(name="Arena")["level_asset_id"]
    compile_scene = tc_player_build_service.compile_tcscene_for_runtime
    saved = []

    def compile_while_editing(*args, **kwargs):
        receipt = compile_scene(*args, **kwargs)
        other = open_editor_api(tmp_path)
        other.create_level_actor(level, actor_type="cube", name="Sculpture")
        saved.append(other.inspect_level_change(level, "actor_inventory"))
        return receipt

    monkeypatch.setattr(tc_player_build_service, "compile_tcscene_for_runtime", compile_while_editing)
    with pytest.raises(ValueError, match="registration changed"):
        api.apply_playable_world_part(level, {"entities": [{"name": "Stale"}]})
    assert saved == [api.inspect_level_change(level, "actor_inventory")]


def test_locked_transform_is_atomic_and_legacy_world_does_not_gain_ids_on_read(tmp_path):
    from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene, save_federated_scene

    api = open_editor_api(tmp_path)
    level = api.create_validation_world(name="Arena")["level_asset_id"]
    record = api.database.asset(level)
    scene, blobs = load_federated_scene(record.source_path)
    actor = {"name": "Locked", "editor_locked": True}
    scene.metadata["runtime_world"] = {"entities": [actor]}
    save_federated_scene(record.source_path, scene, blobs=blobs)
    api.database.register_asset(record.source_path, record.asset_type, asset_id=level, metadata=record.metadata)
    before = api.inspect_level_change(level, "actor_inventory")
    assert before["world"]["entities"] == [actor]
    with pytest.raises(ValueError, match="locked"):
        api.apply_playable_world_part(level, {"hud_text": "Blocked",
                                              "transforms": [{"name": "Locked", "position": [2, 3, 4]}]})
    assert api.inspect_level_change(level, "actor_inventory") == before
    with pytest.raises(ValueError, match="persistent"):
        api.inspect_level_change(level, "transforms", actor_ids=["Locked"])


@pytest.mark.parametrize("tamper", [False, True])
def test_direct_native_command_checks_the_saved_level(tmp_path, monkeypatch, tamper):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation

    api = open_editor_api(tmp_path)
    level = api.create_validation_world(name="Stage")["level_asset_id"]
    before = api.inspect_level_change(level, "actor_inventory")
    params = {"level_asset_id": level, "patch": {"entities": [{"name": "LightStand"}]}}
    publish = type(api.level_authoring)._save

    def collateral(self, record, document, blobs, **kwargs):
        document.metadata["runtime_world"]["hud_text"] = "Unrequested"
        publish(self, record, document, blobs, **kwargs)

    def edit():
        return execute_native_editor_operation(str(tmp_path), api.database, "native.apply_playable_world_part", params)

    if tamper:
        monkeypatch.setattr(type(api.level_authoring), "_save", collateral)
        with pytest.raises(ValueError, match="conflict"):
            edit()
        assert api.inspect_level_change(level, "actor_inventory") == before
    else:
        receipt = edit()
        assert receipt["effect_inspection"] == {"reader": "garden.actors.v1", "passed": True}
        assert api.inspect_playable_world(level)["entity_names"] == ["LightStand"]


def test_replay_button_schema_and_runtime_record_agree(tmp_path, monkeypatch):
    from tech_connector.game_engine.authoring import playable_level_service as playable
    from tech_connector.game_engine.runtime import tc_player_build_service
    from tech_connector.services.engine_editor_operation_service import editor_operation_registry

    api = open_editor_api(tmp_path)
    level = api.create_validation_world(name="Exercise")["level_asset_id"]
    op = "editor.inspect_level_runtime_replay"
    schema = editor_operation_registry(only=op)[op].input_schema["properties"]["segments"]
    buttons = {
        "jump", "interact", "sprint", "attack", "restart", "reload", "aim", "guard", "throw",
        "melee", "walk", "flashlight", "target_lock", "dodge", "dash", "drop_through",
        "handbrake", "headlights", "reset_vehicle", "reverse", "teleport", "grab", "place_object",
        "reset_ar_session", "assign", "secondary",
    }
    axes = {"x", "y", "aim_x", "aim_y"}
    fields = schema["items"]["properties"]
    assert set(fields) == {"frames", "group", *axes, *buttons}
    assert schema["items"]["required"] == ["frames"] and not schema["items"]["additionalProperties"]
    assert (schema["minItems"], schema["maxItems"]) == (1, 512)
    assert fields["frames"] == {"type": "integer", "minimum": 1, "maximum": 21600}
    assert fields["group"] == {"type": "integer", "minimum": 0, "maximum": 9}
    assert schema["x-tc-run-length"]["total"] == 21600
    defaults = schema["x-tc-run-length"]["defaults"]
    for key in axes:
        assert fields[key] == {"type": "number", "minimum": -1, "maximum": 1}
        assert defaults[key] == 0
    for key in buttons:
        assert fields[key] == {"type": "boolean"}
        assert defaults[key] is False
        with pytest.raises(ValueError, match="Invalid input segment"):
            playable.encode_replay_inputs([{"frames": 1, key: 1}])
    with pytest.raises(ValueError, match="Invalid input segment"):
        api.inspect_level_runtime_replay(level, [{"frames": 1, "restart": True, "reload": True}])

    captured = []

    def stop_before_launch(command, **kwargs):
        captured.append(Path(command[command.index("--input-replay") + 1]).read_text(encoding="ascii"))
        raise InterruptedError("recorded input")

    monkeypatch.setattr(playable.subprocess, "run", stop_before_launch)
    monkeypatch.setattr(tc_player_build_service, "_resolve_player_executable", lambda _: "unused")
    with pytest.raises(InterruptedError, match="recorded input"):
        api.inspect_level_runtime_replay(level, [
            {"frames": 2}, {"frames": 7, "y": 1, "jump": True, "sprint": True},
            {"frames": 3, "attack": True, "interact": True}, {"frames": 6, "sprint": True, "attack": True},
            {"frames": 1, "restart": True}])
    assert captured == ["2 0 0 0 0\n7 0 1 1 0 sprint\n3 0 0 0 1 attack\n6 0 0 0 0 sprint attack\n1 0 0 0 0 restart\n"]
    with pytest.raises(InterruptedError, match="recorded input"):
        api.inspect_level_runtime_replay(level, [
            {"frames": 2, "x": -1, "aim_x": -0.25, "aim_y": 1, "secondary": True},
            {"frames": 1, "assign": True, "group": 9}, {"frames": 4},
            {"frames": 1, "group": 9}, {"frames": 7, "headlights": True, "handbrake": True},
            {"frames": 1, "teleport": True, "grab": True},
            {"frames": 1, "dash": True, "drop_through": True}, {"frames": 1, "reload": True},
            {"frames": 5, "reverse": True},
        ])
    assert captured[1].splitlines() == [
        "2 -1 0 0 0 secondary aim_x=-0.25 aim_y=1", "1 0 0 0 0 assign group=9", "4 0 0 0 0",
        "1 0 0 0 0 group=9", "7 0 0 0 0 handbrake headlights", "1 0 0 0 0 teleport grab",
        "1 0 0 0 0 dash drop_through", "1 0 0 0 0 reload", "5 0 0 0 0 reverse",
    ]


@pytest.mark.parametrize("change", [
    {"frames": True}, {"frames": 0}, {"group": True}, {"group": -1}, {"group": 10},
    {"aim_x": float("nan")}, {"aim_y": -1.01}, {"x": True}, {"y": float("inf")},
    {"position": [1, 2, 3]}, {"health": 100}, {"restart": True, "reload": True},
])
def test_replay_rejects_invalid_controls_and_state_injection(change):
    from tech_connector.game_engine.authoring.playable_level_service import encode_replay_inputs

    with pytest.raises(ValueError):
        encode_replay_inputs([{"frames": 1, **change}])


def test_replay_duration_and_size_are_independent_limits():
    from tech_connector.game_engine.authoring.playable_level_service import REPLAY_BUTTONS, encode_replay_inputs

    boundary = [{"frames": 18000, "attack": True}, {"frames": 3600}]
    assert encode_replay_inputs(boundary) == (["18000 0 0 0 0 attack", "3600 0 0 0 0"], 21600)
    with pytest.raises(ValueError, match="21,600"):
        encode_replay_inputs([*boundary, {"frames": 1}])
    assert encode_replay_inputs([{"frames": 1}] * 512)[1] == 512
    with pytest.raises(ValueError, match="512"):
        encode_replay_inputs([{"frames": 1}] * 513)
    dense = {button: True for button in REPLAY_BUTTONS if button != "restart"}
    with pytest.raises(ValueError, match="64 KiB"):
        encode_replay_inputs([{"frames": 1, **dense}] * 512)


@pytest.mark.parametrize("qualification", [False, True])
@pytest.mark.parametrize("fault", ["none", "short_snapshot", "missing_profile", "graph_error"])
def test_replay_requires_complete_native_observations(tmp_path, monkeypatch, qualification, fault):
    from tech_connector.game_engine.authoring import playable_level_service as playable

    def record_player(command, **kwargs):
        def path(flag):
            return Path(command[command.index(flag) + 1])

        assert "--headless" in command and "--trace-graph" in command
        path("--debug-snapshot").write_text(json.dumps({"frame": 1 if fault == "short_snapshot" else 2}))
        graph = "ERROR missing input" if fault == "graph_error" else "OK node event.emit"
        frames = 1 if fault == "missing_profile" else 2
        path("--log").write_text(graph + "\n" + '{"type":"frame"}\n' * frames)
        kwargs["stdout"].write(b"TC_EVENT Action\n" * 256 + b"TC_EVENT Landed\n")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(playable.subprocess, "run", record_player)

    def replay():
        return playable.run_native_replay("player", "level", tmp_path, ["2 0 0 0 0"], 2,
                                          trace_events=True, level_asset_id="test", qualification=qualification)

    if fault != "none":
        with pytest.raises(RuntimeError, match="replay|graph"):
            replay()
    else:
        result = replay()
        if qualification:
            assert result["events"] == ["Action"] * 256 + ["Landed"]
        else:
            assert result["events"] == ["Action"] * 256 and result["events_truncated"]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("counts", [[0, 8192, 8193], [0, 8192, 4097], [0, 8192, 8192], [0, 8193]])
def test_full_replay_requires_every_event_across_log_compaction(monkeypatch, counts):
    from tech_connector.game_engine.integration import template_loop_qualification_service as loops

    def observe(*args, **kwargs):
        return {"events": ["event"] * 8192 + ["finish"],
                "state": {"replay": {"complete": True, "event_counts": counts}}}

    monkeypatch.setattr(loops, "run_native_replay", observe)
    if counts == [0, 8192, 8193]:
        assert loops._observe(None, None, None, ["2 0 0 0 0"])["events"][-1] == "finish"
    else:
        with pytest.raises(RuntimeError, match="event delivery"):
            loops._observe(None, None, None, ["2 0 0 0 0"])


def test_loop_check_retains_cumulative_recording_and_failed_state(tmp_path, monkeypatch):
    from tech_connector.game_engine.integration import template_loop_qualification_service as loops

    def observe(player, manifest, work, inputs):
        return {"frame": sum(int(row.split()[0]) for row in inputs), "objective": False}

    monkeypatch.setattr(loops, "_observe", observe)
    checks = []
    check = loops._checkpoints("player", "manifest", tmp_path, tmp_path, checks)
    check("move", ["30 0 1 0 0"], lambda state: state["frame"] == 30)
    with pytest.raises(AssertionError, match="goal"):
        check("goal", ["2 0 0 0 1"], lambda state: state["objective"])
    assert checks == [{"check": "move", "frame": 30}]
    assert (tmp_path / "goal.txt").read_text().splitlines() == ["30 0 1 0 0", "2 0 0 0 1"]
    with gzip.open(tmp_path / "goal.json.gz", "rt") as stream:
        assert json.load(stream) == {"frame": 32, "objective": False}

