"""Pure session projection regressions. No editor, model or execution service."""
from copy import deepcopy

import pytest

from tech_connector.services.unreal.scene_transitions import reviewed_scene_scope


def _graph(scene="Original"):
    return {
        "host_session_snapshot": {
            "host": "unreal", "scene": scene, "pid": 17, "port": 4700,
            "session_id": "reviewed", "project_dir": "Project",
        },
        "dcc_session_ports": {"unreal": 4700},
        # The dependency order deliberately differs from source order.
        "actions": [
            {"id": "load", "type": "execute_dcc", "depends_on": ["create"], "args": {
                "host": "unreal", "operation": "navigation.load_level",
                "params": {"level_path": "/Game/Maps/Forest"}}},
            {"id": "create", "type": "execute_dcc", "args": {
                "host": "unreal", "operation": "level.create_validation_map",
                "params": {"map_path": "/Game/Sandbox/Bridge.Bridge"}}},
            {"id": "read", "type": "query_dcc", "args": {
                "host": "unreal", "operation": "verification.inspect_effect",
                "params": {"kind": "loaded", "target": "/Game/Other"}}},
        ],
    }


@pytest.mark.parametrize("prior, middle, final", [
    ("Original", "Bridge", "Forest"),
    ("/Game/A/Original", "/Game/Sandbox/Bridge", "/Game/Maps/Forest"),
    ("/Game/A/Original.Original", "/Game/Sandbox/Bridge.Bridge", "/Game/Maps/Forest.Forest"),
])
def test_only_the_recorded_prefix_moves_the_scene_pin(prior, middle, final):
    graph = _graph(prior)
    original = deepcopy(graph)
    assert reviewed_scene_scope(graph, []) == original
    assert reviewed_scene_scope(graph, ["read"]) == original
    for prefix, expected in [(["create"], middle), (["create", "load", "read"], final)]:
        projected = reviewed_scene_scope(graph, iter(prefix))
        assert projected == {**original, "host_session_snapshot": {
            **original["host_session_snapshot"], "scene": expected}}
    assert graph == original


@pytest.mark.parametrize("path", [
    None, "", "Forest", "../Forest", "/Game/../Forest", "/Temp/Forest",
    "/Game/Forest.Other", " /Game/Forest", {"from_action": "plan", "result_path": "map"},
])
def test_no_invented_or_unreviewed_scene_transition(path):
    graph = _graph()
    graph["actions"][0]["args"]["params"]["level_path"] = path
    assert reviewed_scene_scope(graph, ["load"]) == graph


def test_create_uses_the_registered_default_and_no_host_or_port_can_cross():
    from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS

    graph = _graph()
    graph["actions"][1]["args"]["params"] = {}
    expected = UNREAL_OPERATIONS["level.create_validation_map"].optional["map_path"]
    assert reviewed_scene_scope(graph, ["create"])["host_session_snapshot"]["scene"] == expected.rsplit("/", 1)[1]
    graph["actions"][0]["args"]["session_port"] = 4701
    assert reviewed_scene_scope(graph, ["load"]) == graph
    graph["actions"][0]["args"]["session_port"] = 4700
    graph["actions"][0]["args"]["host"] = "blender"
    assert reviewed_scene_scope(graph, ["load"]) == graph
    graph["host_session_snapshot"]["host"] = "blender"
    assert reviewed_scene_scope(graph, ["create"]) == graph
