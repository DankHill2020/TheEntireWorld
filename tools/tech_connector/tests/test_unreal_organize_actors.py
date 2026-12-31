"""Offline regression tests for the Unreal Outliner wrapper and its MCP contract."""
import json
import sys
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tech_connector.services.host_mcp_facade_service import HostMcpFacade, MUTATION_ENV
from unreal_tools import level


class Actor:
    def __init__(self, label):
        self.label = label
        self.name = "Mesh_" + label
        self.folder = "Old"
        self.tags = ["Original"]
        self.hidden = False
        self.modify = Mock()

    def get_name(self):
        return self.name

    def get_class(self):
        return SimpleNamespace(get_name=lambda: "StaticMeshActor")

    def get_path_name(self):
        return "/Game/Fixture:PersistentLevel." + self.name

    def get_actor_label(self):
        return self.label

    def set_actor_label(self, label, dirty):
        self.label = label

    def get_editor_property(self, key):
        return getattr(self, key)

    def set_editor_property(self, key, value):
        setattr(self, key, value)

    def get_folder_path(self):
        return self.folder or "None"

    def set_folder_path(self, folder):
        self.folder = folder

    def is_hidden_ed(self):
        return self.hidden

    def set_is_temporarily_hidden_in_editor(self, hidden):
        self.hidden = hidden


@pytest.fixture
def editor(monkeypatch):
    actors = [Actor("Cube_" + suffix) for suffix in "ABC"]
    save = Mock(return_value=True)
    subsystem = SimpleNamespace(get_all_level_actors=lambda: actors, get_selected_level_actors=lambda: actors[:1])
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace(
        Name=str, EditorActorSubsystem=object, get_editor_subsystem=lambda cls: subsystem,
        ScopedEditorTransaction=nullcontext, EditorLoadingAndSavingUtils=SimpleNamespace(save_current_level=save),
    ))

    def safe_call(fn, kwargs, **options):
        assert fn == "unreal_tools.level.organize_actors"
        return {"ok": True, "result": level.organize_actors(**kwargs)}

    facade = HostMcpFacade("unreal", bridge=SimpleNamespace(safe_call=safe_call), environment={MUTATION_ENV: "1"})
    return actors, save, facade


@pytest.mark.parametrize("persist", [False, True])
def test_silent_folder_failure_in_middle_returns_partial_state_before_saving(editor, persist):
    actors, save, facade = editor
    actors[1].set_folder_path = lambda value: None
    specs = [{"query": actor.label, "folder": "Set/Props"} for actor in actors]
    receipt = facade.run_operation("level.organize_actors", {"actor_specs": specs, "save": persist}, approved=True)
    assert [actor.folder for actor in actors] == ["Set/Props", "Old", "Set/Props"]
    assert not receipt["ok"] and receipt["requires_reconciliation"]
    failure = receipt["failure_payload"]
    assert [row["folder_path"] for row in failure["actors"]] == ["Set/Props", "Old", "Set/Props"]
    assert failure["mismatches"] == [{"actor_path": actors[1].get_path_name(), "field": "folder_path",
                                     "expected": "Set/Props", "actual": "Old"}]
    save.assert_not_called()
    del actors[1].set_folder_path
    retry = json.loads(level.organize_actors([specs[1]], save=persist))
    assert retry["ok"] and retry["saved"] is persist
    assert [actor.folder for actor in actors] == ["Set/Props"] * 3
    assert [actor.modify.call_count for actor in actors] == [1, 2, 1]


@pytest.mark.parametrize("field,method,edits", [
    ("label", "set_actor_label", {"label": "Renamed"}),
    ("tags", "set_editor_property", {"add_tags": ["Blue"], "remove_tags": ["Original"]}),
    ("hidden", "set_is_temporarily_hidden_in_editor", {"hidden": True}),
])
def test_ignored_changes_fail_readback(editor, field, method, edits):
    actors, save, _ = editor
    setattr(actors[0], method, lambda *args: None)
    result = json.loads(level.organize_actors([{"query": "Cube_A", **edits}]))
    assert not result["ok"] and result["mismatches"][0]["field"] == field
    save.assert_not_called()


@pytest.mark.parametrize("bad", [
    {"query": "Cube_B", "label": " "},
    {"query": "Cube_B"},
    {"query": "ube_B", "folder": "Wrong"},
    {"query": "Cube_A", "folder": "Duplicate"},
    {"query": "Cube", "folder": "Ambiguous"},
])
def test_invalid_second_spec_leaves_first_actor_untouched(editor, bad):
    actors, save, _ = editor
    with pytest.raises(ValueError):
        level.organize_actors([{"query": "Cube_A", "folder": "New"}, bad])
    assert all(not actor.modify.called and actor.folder == "Old" for actor in actors)
    save.assert_not_called()


@pytest.mark.parametrize("spec", [
    {"query": "Cube_A"}, {"query": "Cube_B", "label": " "},
    {"query": "Cube_B", "folder": 3}, {"query": "Cube_B", "unknown": "New"},
])
def test_contract_rejects_invalid_edits_before_dispatch(editor, spec):
    _, _, facade = editor
    validation = facade.validate_operation("level.organize_actors", {"actor_specs": [spec]})
    assert not validation["ok"] and validation["errors"]


def test_exact_targets_root_folder_and_other_fields(editor):
    actors, save, facade = editor
    specs = [
        {"query": "selected", "folder": ""},
        {"actor": actors[1].get_path_name(), "folder_path": "Set", "label": "Renamed", "hidden": True},
        {"query": actors[2].name, "add_tags": ["New"], "remove_tags": ["original"]},
    ]
    receipt = facade.run_operation("level.organize_actors", {"actor_specs": specs}, approved=True)
    assert receipt["ok"] and receipt["result"]["saved"]
    assert actors[0].get_folder_path() == "None"
    assert actors[1].label == "Renamed" and actors[1].folder == "Set" and actors[1].hidden
    assert actors[2].tags == ["New"]
    save.assert_called_once()


def test_failed_save_reports_in_memory_state_separately(editor):
    actors, save, _ = editor
    save.return_value = False
    result = json.loads(level.organize_actors([{"query": "Cube_A", "folder": "Changed"}]))
    assert not result["ok"] and not result["saved"]
    assert result["status"] == "level_save_failed" and result["error"]
    assert result["actors"][0]["folder_path"] == actors[0].folder == "Changed"
