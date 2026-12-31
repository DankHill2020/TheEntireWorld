"""Offline authoring-to-player regressions. Runtime save checks live in tc_character_contact_tests."""

import pytest

from tech_connector.game_engine.authoring.engine_graph_program_service import (
    EngineGraphNode, EngineGraphProgram, GraphInputBinding, attach_engine_graph_program,
)
from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument


def _compile(tmp_path, scene):
    receipt = compile_tcscene_for_runtime(tmp_path / "sample.tcscene", _document=scene)
    assert not receipt.warnings
    return [row.split("\t") for row in receipt.runtime_manifest.read_text(encoding="utf-8").splitlines()]


def _award(scene, event):
    award = EngineGraphNode("advance", "variable.add", inputs={
        "name": GraphInputBinding(literal="progress"), "amount": GraphInputBinding(literal=1.0),
    })
    return attach_engine_graph_program(
        scene, EngineGraphProgram("trial", "Trial", entry_event=event, nodes=[award])
    )


@pytest.mark.parametrize("event,phase", [
    ("On Begin Play", "begin"), ("While Playing", "tick"), ("Update", "tick"),
    ("Tick", "tick"), ("On Interact", "interact"),
])
def test_player_preserves_event_and_honors_live_disable(tmp_path, event, phase):
    scene = FederatedSceneDocument()
    stored = _award(scene, event)
    rows = _compile(tmp_path, scene)
    assert [r[1:4] for r in rows if r[0] == "GRAPH"] == [[phase, "advance", "variable.add"]]
    stored["program"]["nodes"][0]["enabled"] = False
    assert not any(r[0] == "GRAPH" for r in _compile(tmp_path, scene))


def test_unhandled_entry_or_operation_never_becomes_a_partial_manifest(tmp_path):
    scene = FederatedSceneDocument()
    _award(scene, "On Lantern Lit")
    with pytest.raises(ValueError, match="trial.*On Lantern Lit"):
        _compile(tmp_path, scene)
    scene = FederatedSceneDocument(metadata={"runtime_world": {
        "tick": [{"node_id": "signal", "operation": "project.signal", "arguments": ["test"]}],
    }})
    with pytest.raises(ValueError, match="signal.*project.signal"):
        _compile(tmp_path, scene)
    assert not (tmp_path / "sample.tcruntime").exists()
    scene.metadata["runtime_world"]["tick"][0]["enabled"] = False
    assert not any(r[0] == "GRAPH" for r in _compile(tmp_path, scene))


def test_both_attack_bindings_and_pointer_defaults_are_preserved(tmp_path):
    bindings = {"attack": "J", "player2_attack": "U", "fire": "F"}
    scene = FederatedSceneDocument(metadata={"runtime_world": {"input_bindings": bindings}})
    def exported():
        return {r[1]: int(r[2]) for r in _compile(tmp_path, scene) if r[0] == "INPUTBIND"}
    assert exported() == {"attack": 74, "player2_attack": 85, "fire": 70}
    bindings.update(attack="MOUSE_LEFT", fire="MOUSE_LEFT", aim="MOUSE_POSITION")
    assert exported() == {"player2_attack": 85}
    bindings["typo"] = "X"
    with pytest.raises(ValueError, match="typo"):
        exported()
