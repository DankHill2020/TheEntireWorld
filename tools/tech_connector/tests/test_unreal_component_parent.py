"""Exercise authored scene hierarchy with fresh handles for every inspection."""
import inspect
import json
import sys
from types import SimpleNamespace

import pytest

from tech_connector.services.unreal import blueprint as facade
from tech_connector.services.unreal.unreal_operation_service import unreal_operation_payload
from unreal_tools import blueprint


class _Scene:
    def __init__(self, name):
        self.name = name

    def get_class(self):
        return SimpleNamespace(get_path_name=lambda: "/Script/Engine.SceneComponent")

    def get_path_name(self):
        return "/Game/Demo." + self.name

    def set_editor_property(self, name, value):
        setattr(self, name, value)

    def get_editor_property(self, name):
        return getattr(self, name)


@pytest.fixture
def scene(monkeypatch):
    state = SimpleNamespace(parents={"Base": None}, handles={}, writes=[], scene=True,
                            requested=[], fail=None, compiled=False)

    def gather(bp):
        state.handles = {name: object() for name in ["Root", *state.parents]}
        return list(state.handles.values())

    def name_for(handle):
        return next(name for name, ref in state.handles.items() if ref is handle)

    def create(params):
        parent = name_for(params.parent_handle)
        state.requested.append(parent)
        state.writes.append("add")
        state.parents["temporary"] = "Root" if state.fail == "add" else parent
        return "temporary", ""

    def rename(handle, name):
        state.parents[name] = state.parents.pop(handle)
        return True

    def compile_bp(bp):
        state.writes.append("compile")
        if state.fail == "compile":
            state.parents["Sensor"] = "Root"
        return True

    def save(bp, dirty):
        state.writes.append("save")
        if state.fail == "save":
            state.parents["Sensor"] = "Root"
        return True

    state.lib = SimpleNamespace(
        get_data=name_for, is_component=lambda name: name != "Root",
        is_scene_component=lambda name: name != "Root" and state.scene,
        get_object_for_blueprint=lambda name, bp: _Scene(name),
        get_variable_name=str, get_display_name=str, is_handle_valid=lambda handle: handle is not None,
        get_parent_handle=lambda name: state.handles.get(state.parents[name]))
    subsystem = SimpleNamespace(k2_gather_subobject_data_for_blueprint=gather, add_new_subobject=create,
                                rename_subobject=rename)
    unreal = SimpleNamespace(
        SceneComponent=_Scene, get_default_object=lambda cls: _Scene("Default"),
        load_class=lambda _, name: _Scene("Class").get_class(), SubobjectDataSubsystem=object(),
        get_engine_subsystem=lambda cls: subsystem, SubobjectDataBlueprintFunctionLibrary=state.lib,
        AddNewSubobjectParams=lambda: _Scene("Params"),
        BlueprintEditorLibrary=SimpleNamespace(compile_blueprint=compile_bp),
        EditorAssetLibrary=SimpleNamespace(save_loaded_asset=save))
    state.unreal = unreal
    monkeypatch.setitem(sys.modules, "unreal", unreal)
    monkeypatch.setattr(blueprint, "_load_blueprint", lambda u, bp: object())
    return state


def _add(name="Base", **kwargs):
    return json.loads(blueprint.add_component("/Game/Demo", "SceneComponent", "Sensor",
                                              parent_component=name, **kwargs))


def test_parent_is_authored_and_compiled_without_duplicate_on_replay(scene):
    first = _add()
    assert scene.requested == ["Base"]
    assert scene.writes == ["add", "compile", "save"]
    assert first["component"]["parent_component"] == "Base"
    assert first["postconditions"]["parent_component_match"]
    assert first["socket_property"] == ""
    assert not _add(save=False)["created"]
    assert scene.writes == ["add", "compile", "save", "compile"]


@pytest.mark.parametrize("name", ["Sensor", "sensor", "base", "Missing", None, " "])
def test_bad_parent_is_rejected_before_creation(scene, name):
    with pytest.raises(ValueError):
        _add(name)
    assert not scene.writes


@pytest.mark.parametrize("reason", ["duplicate", "wrong_parent", "parent_class", "child_class", "reader"])
def test_ambiguous_or_unsupported_hierarchy_stays_untouched(scene, reason):
    if reason == "duplicate":
        scene.parents["BASE"] = None
    if reason == "wrong_parent":
        scene.parents["Sensor"] = "Root"
    if reason == "parent_class":
        scene.scene = False
    if reason == "child_class":
        scene.unreal.get_default_object = lambda cls: object()
    if reason == "reader":
        del scene.lib.get_parent_handle
    with pytest.raises((RuntimeError, ValueError)):
        _add()
    assert not scene.writes


@pytest.mark.parametrize("stage", ["add", "compile", "save"])
def test_unexpected_parent_detected_after_each_boundary(scene, stage):
    scene.fail = stage
    with pytest.raises(RuntimeError, match="parent"):
        _add()
    assert scene.writes[-1] == stage


def test_legacy_positional_arguments_still_set_a_socket(scene):
    args = ("/Game/Demo", "SceneComponent", "Sensor", "", "joint", "", False)
    legacy = json.loads(blueprint.add_component(*args))
    assert scene.requested == ["Root"]
    assert scene.writes == ["add", "compile"]
    assert legacy["socket_property"] == "attach_socket_name"
    assert "parent_component" not in facade.add_component(*args)["params"]


def test_api_and_router_preserve_parent_independently_of_optional_asset():
    from tech_connector.router.command_router import CommandRouter
    request = facade.add_component("/Game/Demo", "SceneComponent", "Sensor", parent_component="Base")
    payload = unreal_operation_payload(request["operation"], request["params"])
    inspect.signature(blueprint.add_component).bind(**payload["kwargs"])
    calls = []

    def call(fn, **kwargs):
        calls.append((fn, kwargs))
        return True, '{"ok":true}'

    router = SimpleNamespace(unreal=SimpleNamespace(call=call))
    _, ok, _ = CommandRouter._execute_unreal_operation_impl(router, request["operation"], request["params"])
    assert ok and len(calls) == 1
    fn, params = calls[0]
    assert fn == "unreal_tools.blueprint.add_component" and params["retry_safe"] is False
    assert params["kwargs"]["parent_component"] == "Base"
    assert params["kwargs"]["asset_path"] == params["kwargs"]["attach_bone"] == ""
