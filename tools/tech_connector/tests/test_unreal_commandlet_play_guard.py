"""Reject interactive editor work before a commandlet touches Unreal's native PIE state."""

import json
import sys
from types import ModuleType, SimpleNamespace

import pytest

from unreal_tools import change_inspection, level, material_slots, procedural_mesh_persistence, runtime


@pytest.fixture
def commandlet(monkeypatch):
    class Commandlet(ModuleType):
        SystemLibrary = SimpleNamespace(
            get_command_line=lambda: '"C:/Temp/Project With Spaces/Game.uproject" -run=pythonscript -unattended'
        )

        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            pytest.fail(f"Commandlet touched the editor or changed settings via {name}")

    host = Commandlet("unreal")
    monkeypatch.setitem(sys.modules, "unreal", host)
    return host


@pytest.mark.parametrize("operation, args", [
    (runtime.pie_status, ()),
    (runtime.begin_pie, (False,)),
    (runtime.begin_pie, (True,)),
    (runtime.end_pie, ()),
    (runtime.inspect_actor_state, ("Gate",)),
    (runtime.inject_key, ("E",)),
    (runtime.inspect_character, ("/Game/Hero",)),
    (runtime.validate_character_montages, ("/Game/Hero", ["/Game/Jump"])),
    (runtime.pie_validate, ()),
    (runtime.multiplayer_pie_validate, ()),
    (change_inspection.inspect_effect, ("pie_stopped", "current_editor")),
    (change_inspection.inspect_effect, ("level", "/Game/Valley")),
    (level.place_player_pawn, ("/Game/Valley", "/Game/Hero", "PlayerOne", [1, 2, 3])),
    (level.delete_actor, ("Crate", True)),
    (material_slots.inspect_material_slot, ("Wall", 0)),
    (procedural_mesh_persistence._capture, ("/Game/Valley", "Lamp", "Shade")),
])
def test_commandlet_rejected_before_subsystem_lookup_or_settings_write(commandlet, operation, args):
    with pytest.raises(RuntimeError, match="PIE.*commandlet"):
        operation(*args)


@pytest.mark.parametrize("launch", ["-RUN=Cook", "MapBuildCommandlet -nop4", '"-run=ResavePackages"'])
def test_other_commandlets_are_detected(launch):
    host = SimpleNamespace(SystemLibrary=SimpleNamespace(get_command_line=lambda: launch))
    assert runtime._is_commandlet(host)


def test_unattended_editor_can_still_report_real_play_state(monkeypatch):
    editor = SimpleNamespace(is_in_play_in_editor=lambda: True)
    world = SimpleNamespace(get_path_name=lambda: "/Game/UEDPIE_0_Test.Test")
    host = SimpleNamespace(
        SystemLibrary=SimpleNamespace(
            get_command_line=lambda: '-unattended -nullrhi -ExecutePythonScript="C:/jobs/test -run=example.py"'
        ),
        LevelEditorSubsystem=object(),
        get_editor_subsystem=lambda _kind: editor,
        EditorLevelLibrary=SimpleNamespace(get_pie_worlds=lambda _all: [world]),
    )
    monkeypatch.setitem(sys.modules, "unreal", host)
    observed = json.loads(runtime.pie_status())
    assert observed["active"] is True
    assert observed["pie_worlds"] == [world.get_path_name()]
