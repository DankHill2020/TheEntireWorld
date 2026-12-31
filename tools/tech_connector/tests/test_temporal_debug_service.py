import json

from tech_connector import api
from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.runtime.graph_debugger_service import GraphDebugSession
from tech_connector.game_engine.runtime.graph_execution_service import (
    NATIVE_GRAPH_ABI,
    NATIVE_GRAPH_MANIFEST_SCHEMA,
)
from tech_connector.game_engine.runtime.tc_fighting_rollback_service import (
    FighterInput,
    FightingRollbackSession,
)
from tech_connector.game_engine.runtime.tc_multiplayer_session_service import MultiplayerSession
from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
    SCHEMA,
    TemporalDebugRecorder,
    qualify_temporal_debug_runtime,
)
from tech_connector.game_engine.integration.native_editor_operation_service import (
    native_editor_operation,
    native_editor_operation_from_text,
)


def test_temporal_recorder_queries_rewinds_explains_and_exports(tmp_path):
    recorder = TemporalDebugRecorder(maximum_events=100, maximum_checkpoints=2)
    recorder.checkpoint(0, {"player": {"health": 100}})
    recorder.record(
        frame=1,
        subsystem="input",
        event_type="action",
        name="Attack",
        entity_id="PlayerOne",
        correlation_id="fight-1",
        payload={"value": 1.0},
    )
    recorder.record(
        frame=2,
        subsystem="gameplay",
        event_type="damage",
        name="ApplyDamage",
        entity_id="PlayerTwo",
        correlation_id="fight-1",
        changes={"player.health": {"before": 100, "after": 85}},
    )
    recorder.checkpoint(2, {"player": {"health": 85}})

    rows = recorder.query(subsystems=("gameplay",), correlation_id="fight-1")
    assert [row["name"] for row in rows] == ["ApplyDamage"]
    assert recorder.why("player.health")["change"] == {"before": 100, "after": 85}
    rewind = recorder.rewind(2)
    assert rewind["restorable"] is True
    assert rewind["checkpoint_frame"] == 2
    assert rewind["checkpoint_state"]["player"]["health"] == 85

    output = tmp_path / "captures" / "timeline.json"
    exported = recorder.export(output)
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert exported["schema"] == SCHEMA
    assert payload["event_count"] == 2
    assert payload["subsystem_counts"] == {"gameplay": 1, "input": 1}


def test_graph_debug_session_records_input_execution_state_and_failures():
    recorder = TemporalDebugRecorder()
    manifest = {
        "schema": NATIVE_GRAPH_MANIFEST_SCHEMA,
        "abi": NATIVE_GRAPH_ABI,
        "valid": True,
        "program_id": "temporal_graph",
        "execution_order": ["emit_ready"],
        "nodes": [
            {
                "node_id": "emit_ready",
                "operation": "event.emit",
                "inputs": {
                    "event": {"mode": "literal", "literal": "Ready"},
                    "payload": {"mode": "literal", "literal": {"source": "test"}},
                },
            }
        ],
        "operation_contracts": {},
    }
    session = GraphDebugSession(
        "debug-1", "preview-1", manifest, {"actors": {"Player": {}}},
        selected_entity_id="Player", temporal_recorder=recorder,
    )

    session.inject_input("Jump", 1.0)
    snapshot = session.start()

    assert snapshot.status == "complete"
    assert recorder.capture()["subsystem_counts"] == {"gameplay_graph": 1, "input": 1}
    assert recorder.why("input_actions.Jump")["found"] is True
    output_change = recorder.why("outputs.emit_ready")
    assert output_change["found"] is True
    assert output_change["change"] == {"after": None}
    rewind = recorder.rewind(1)
    assert rewind["restorable"] is True
    assert rewind["checkpoint_state"]["events"][-1]["event"] == "Ready"

    broken = dict(manifest)
    broken["program_id"] = "broken_graph"
    broken["nodes"] = [{"node_id": "emit_ready", "operation": "missing.operation", "inputs": {}}]
    failed_recorder = TemporalDebugRecorder()
    failed = GraphDebugSession(
        "debug-2", "preview-2", broken, {}, temporal_recorder=failed_recorder,
    ).start()
    assert failed.status == "failed"
    failure_events = failed_recorder.query(subsystems=("gameplay_graph",))
    assert failure_events[-1]["event_type"] == "execution_failed"


def test_temporal_debug_qualification_and_prompt_surface(tmp_path):
    receipt = qualify_temporal_debug_runtime(output_dir=tmp_path)

    assert receipt["qualified"] is True
    assert receipt["blockers"] == []
    assert receipt["event_count"] == 100
    assert receipt["checkpoint_count"] == 3
    assert (tmp_path / "temporal_debug_capture.json").is_file()
    assert (tmp_path / "temporal_debug_qualification.json").is_file()
    assert native_editor_operation_from_text("show the runtime timeline") == "native.temporal_debug_capture"
    assert native_editor_operation_from_text("rewind gameplay to frame 95") == "native.temporal_debug_rewind"
    assert native_editor_operation_from_text("why did this change") == "native.temporal_debug_why"
    assert native_editor_operation_from_text("show the replication inspector") == "native.inspect_network_replication"
    assert native_editor_operation_from_text("show memory allocations") == "native.temporal_debug_memory"
    assert native_editor_operation_from_text("inspect frame 95") == "native.temporal_debug_frame"
    assert native_editor_operation_from_text("qualify temporal debug") == "native.qualify_temporal_debug_runtime"
    assert native_editor_operation("native.temporal_debug_capture").mutates_project is False
    assert native_editor_operation("native.clear_temporal_debug_capture").mutates_project is False


def test_public_and_editor_temporal_debug_apis_share_one_recorder(tmp_path):
    api.clear_temporal_debug_capture()
    # Public producers use the runtime accessor; consumers can use either API surface.
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import default_temporal_debug_recorder

    default_temporal_debug_recorder().record(
        frame=7, subsystem="animation", event_type="state", name="JumpLoop",
        changes={"animation.state": {"before": "JumpStart", "after": "JumpLoop"}},
    )
    assert api.temporal_debug_capture()["event_count"] == 1
    assert api.temporal_debug_why("animation.state")["found"] is True

    editor = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))
    assert editor.temporal_debug_query(subsystems=("animation",))[0]["name"] == "JumpLoop"
    exported = editor.export_temporal_debug_capture(tmp_path / "editor_timeline.json")
    assert exported["event_count"] == 1
    assert editor.clear_temporal_debug_capture()["removed_event_count"] == 1
    assert api.temporal_debug_capture()["event_count"] == 0


def test_runtime_networking_producers_feed_replication_inspector_and_frame_summary():
    recorder = TemporalDebugRecorder(maximum_checkpoints=20)
    fight = FightingRollbackSession(
        history_frames=20, temporal_recorder=recorder, correlation_id="match-7",
    )
    for frame in range(1, 7):
        fight.advance(FighterInput(move=1), FighterInput(move=-1))
    fight.correct_input(3, 2, FighterInput(move=-1, attack=True))

    session = MultiplayerSession(
        "lobby-7", session_secret=b"a-secure-test-secret-value",
        temporal_recorder=recorder, correlation_id="lobby-7",
    )
    session.join("PlayerOne")
    session.join("PlayerTwo")
    session.assign_owner("FighterOne", "PlayerOne")
    session.travel("ArenaTwo", seamless=True)
    session.disconnect("PlayerOne")

    fight_inspector = recorder.network_replication_inspector(correlation_id="match-7")
    assert fight_inspector["corrections"] == 1
    assert fight_inspector["replayed_frames"] == 4
    assert fight_inspector["event_type_counts"]["fighting_frame"] == 6
    lobby_inspector = recorder.network_replication_inspector(correlation_id="lobby-7")
    assert lobby_inspector["event_type_counts"]["ownership_assigned"] == 1
    assert lobby_inspector["event_type_counts"]["seamless_travel"] == 1
    assert lobby_inspector["event_type_counts"]["host_migrated"] == 1
    assert recorder.frame_summary(4)["subsystem_counts"]["network"] >= 1


def test_frame_thread_and_memory_inspectors_are_bounded_data_views():
    recorder = TemporalDebugRecorder()
    recorder.record(
        frame=12, subsystem="physics", event_type="contact", name="FloorContact",
        payload={"duration_ms": 0.35, "thread": "PhysicsWorker"},
    )
    recorder.record(
        frame=12, subsystem="animation", event_type="transition", name="RunToStop",
        payload={"duration_ms": 0.2, "thread": "GameThread"},
    )
    recorder.record(
        frame=12, subsystem="memory", event_type="allocation", name="PoseBuffer",
        correlation_id="play-1", payload={"allocation_id": "pose", "bytes": 4096},
    )
    recorder.record(
        frame=13, subsystem="memory", event_type="allocation", name="FrameScratch",
        correlation_id="play-1", payload={"allocation_id": "scratch", "bytes": 1024},
    )
    recorder.record(
        frame=14, subsystem="memory", event_type="free", name="FrameScratch",
        correlation_id="play-1", payload={"allocation_id": "scratch"},
    )

    frame = recorder.frame_summary(12)
    assert frame["duration_ms_by_subsystem"] == {"animation": 0.2, "physics": 0.35}
    assert frame["thread_event_counts"] == {"GameThread": 1, "PhysicsWorker": 1}
    memory = recorder.memory_summary(correlation_id="play-1")
    assert memory["outstanding_allocation_count"] == 1
    assert memory["outstanding_bytes"] == 4096
    assert memory["peak_bytes"] == 5120


def test_debug_timelines_do_not_merge_equal_indices_or_session_restarts():
    recorder = TemporalDebugRecorder()
    def attach(name):
        manifest = {
            "schema": NATIVE_GRAPH_MANIFEST_SCHEMA, "abi": NATIVE_GRAPH_ABI, "valid": True,
            "program_id": "shared", "execution_order": ["emit"],
            "nodes": [{"node_id": "emit", "operation": "event.emit",
                       "inputs": {"event": {"mode": "literal", "literal": name},
                                  "payload": {"mode": "literal", "literal": {}}}}],
            "operation_contracts": {},
        }
        session = GraphDebugSession(name, "one", manifest, {}, temporal_recorder=recorder)
        assert session.start().status == "complete"
        return session

    first = attach("alpha")
    original = first.timeline_id
    second = attach("beta")
    assert not recorder.rewind(1)["restorable"]
    assert recorder.rewind(1)["reason"] == "select_timeline"
    first.start()
    assert first.timeline_id != original
    assert len(recorder.capture()["checkpoints"]) == 6
    for run, name in ((original, "alpha"), (second.timeline_id, "beta"), (first.timeline_id, "alpha")):
        replay = recorder.rewind(1, timeline_id=run)
        assert replay["restorable"]
        assert replay["checkpoint_state"]["events"][-1]["event"] == name
        assert {e["correlation_id"] for e in replay["events"]} == {name}
        assert all(e["timeline_id"] == run for e in recorder.query(timeline_id=run))
    assert not recorder.rewind(1, timeline_id="unknown")["restorable"]


def test_rewind_discloses_incomplete_history_without_poisoning_another_run():
    recorder = TemporalDebugRecorder(maximum_events=100)
    recorder.checkpoint(0, {"items": list(range(201))}, timeline_id="a")
    assert recorder.rewind(0, timeline_id="a")["reason"] == "incomplete_checkpoint"
    recorder.checkpoint(1, {}, timeline_id="a")
    recorder.checkpoint(1, {}, timeline_id="b")
    for i in range(101):
        recorder.record(frame=i+2, subsystem="animation", event_type="pose",
                        name="Move", timeline_id="a")
    assert recorder.rewind(102, timeline_id="a")["reason"] == "events_evicted"
    assert recorder.rewind(102, timeline_id="b")["restorable"]
    recorder.checkpoint(102, {}, timeline_id="a")
    recorder.record(frame=103, subsystem="animation", event_type="pose", name="Move",
                    timeline_id="a", changes={"stream": "x" * 5000})
    assert recorder.rewind(103, timeline_id="a")["reason"] == "incomplete_event"


def test_debug_inspectors_select_the_same_run_on_both_public_surfaces(tmp_path):
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import default_temporal_debug_recorder

    recorder = default_temporal_debug_recorder()
    recorder.clear()
    editor = TCEditorAPI(tmp_path)
    try:
        for run, size in [("first", 9), ("second", 28)]:
            recorder.checkpoint(0, {"bytes": size}, timeline_id=run)
            recorder.record(frame=1, subsystem="memory", event_type="allocation", name="Test",
                            timeline_id=run, payload={"allocation_id": "pool", "bytes": size})
            recorder.record(frame=1, subsystem="network", event_type="update", name="Test",
                            timeline_id=run, changes={"size": size})
        for access in (api, editor):
            assert access.temporal_debug_memory()["outstanding_bytes"] == 37
            assert access.temporal_debug_memory(timeline_id="first")["outstanding_bytes"] == 9
            assert access.temporal_debug_frame(1, timeline_id="first")["event_count"] == 2
            assert access.inspect_network_replication(timeline_id="first")["event_count"] == 1
            assert access.temporal_debug_why("size", timeline_id="first")["change"] == 9
            assert access.temporal_debug_rewind(1, timeline_id="first")["checkpoint_state"]["bytes"] == 9
            assert len(access.temporal_debug_query(timeline_id="first")) == 2
    finally:
        recorder.clear()
