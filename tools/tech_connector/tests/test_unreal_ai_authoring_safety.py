"""Regression coverage for failures reproduced in the live Unreal editor."""
from __future__ import annotations

import json
import stat
import sys
from types import SimpleNamespace

import pytest

from unreal_tools import assets, behavior_tree, blackboard, blueprint


@pytest.mark.parametrize("enabled,connected,route", [
    (True, False, "local"),
    (True, True, "editor"),
    (False, False, "editor"),
])
def test_blueprint_save_uses_noninteractive_writer_only_when_disconnected(tmp_path, enabled, connected, route):
    package = tmp_path / "Scratch" / "BP_Test.uasset"
    package.parent.mkdir()
    package.write_bytes(b"previous contents")
    bp = SimpleNamespace(get_path_name=lambda: "/Game/Scratch/BP_Test.BP_Test",
                         get_editor_property=lambda name: "BS_UpToDate")
    calls = []
    unreal = SimpleNamespace(
        SourceControl=SimpleNamespace(is_enabled=lambda: enabled, is_available=lambda: connected),
        Paths=SimpleNamespace(convert_relative_path_to_full=lambda path: path, project_content_dir=lambda: str(tmp_path)),
        AIStudioBridgeLibrary=SimpleNamespace(save_writable_blueprint_package=lambda asset: calls.append(("local", asset)) or True),
        BlueprintEditorLibrary=SimpleNamespace(compile_blueprint=lambda asset: calls.append(("compile", asset)) or True),
        EditorAssetLibrary=SimpleNamespace(save_loaded_asset=lambda asset, dirty: calls.append(("editor", asset)) or True),
    )
    assert blueprint._compile_and_save(unreal, bp, True)["saved"] is True
    assert calls == [("compile", bp), (route, bp)]
    if route == "local":
        package.chmod(stat.S_IREAD)
        try:
            calls.clear()
            with pytest.raises(RuntimeError, match="read-only"):
                blueprint._compile_and_save(unreal, bp, True)
            assert not calls
        finally:
            package.chmod(stat.S_IREAD | stat.S_IWRITE)
        del unreal.AIStudioBridgeLibrary
        with pytest.raises(RuntimeError, match="no non-interactive local save path"):
            blueprint._compile_and_save(unreal, bp, True)
        assert not calls
        assert blueprint._compile_and_save(unreal, bp, False)["saved"] is False


class ReflectedClass:
    def __init__(self, path):
        self.path = path

    def get_path_name(self):
        return self.path


class Properties:
    def __init__(self, **values):
        self.values = values

    def get_editor_property(self, name):
        return self.values[name]

    def set_editor_property(self, name, value):
        self.values[name] = value


@pytest.fixture
def unreal(monkeypatch):
    class Blackboard(Properties):
        def modify(self):
            return True

    class KeyType(Properties):
        def __init__(self, reflected):
            super().__init__()
            self.reflected = reflected

        def get_class(self):
            return self.reflected

    class Transaction:
        cancelled = False

        def __init__(self, name):
            pass

        def cancel(self):
            Transaction.cancelled = True

    asset = Blackboard(keys=[])
    calls = []

    def new_object(reflected, **kwargs):
        calls.append(("new_object", kwargs))
        # Reflect the UE 5.8 base-wrapper behavior: only BaseClass is valid.
        return KeyType(reflected)

    def graph(*args):
        calls.append(("graph", args))
        return '{"ok":true}'

    module = SimpleNamespace(
        BlackboardData=Blackboard,
        BlackboardEntry=Properties,
        ScopedEditorTransaction=Transaction,
        EditorAssetLibrary=SimpleNamespace(load_asset=lambda path: asset, save_loaded_asset=lambda *args: True),
        load_class=lambda outer, path: ReflectedClass(path),
        new_object=new_object,
        AIStudioBridgeLibrary=SimpleNamespace(author_behavior_tree_task_graph=graph),
        Actor=SimpleNamespace(static_class=lambda: ReflectedClass("/Script/Engine.Actor")),
        MathLibrary=SimpleNamespace(class_is_child_of=lambda child, parent: child.path == parent.path),
        asset=asset, calls=calls, Transaction=Transaction,
    )
    monkeypatch.setitem(sys.modules, "unreal", module)
    return module


def test_blackboard_actor_key_repeats_without_allocating_new_subobjects(unreal):
    schema = [{"name": "Enemy", "type": "object", "base_class": "/Script/Engine.Actor"}]
    first = json.loads(blackboard.set_schema("BB_Test", schema))
    allocation_count = len(unreal.calls)
    second = json.loads(blackboard.set_schema("BB_Test", schema))
    assert first["ok"] and second["ok"]
    assert second["status"] == "already_satisfied"
    assert second["inspection"]["keys"][0]["base_class"] == "/Script/Engine.Actor"
    assert len(unreal.calls) == allocation_count


def test_invalid_later_key_is_rejected_before_any_native_allocation(unreal):
    with pytest.raises(ValueError, match="Unsupported Blackboard key type"):
        blackboard.set_schema("BB_Test", [{"name":"Good", "type":"vector"}, {"name":"Bad", "type":"unknown"}])
    assert unreal.calls == []
    assert unreal.asset.values["keys"] == []


def test_failed_save_restores_previous_blackboard(unreal):
    blackboard.set_schema("BB_Test", [{"name":"Old", "type":"vector"}])
    previous = unreal.asset.values["keys"]
    unreal.EditorAssetLibrary.save_loaded_asset = lambda *args: False
    with pytest.raises(RuntimeError, match="could not be saved"):
        blackboard.set_schema("BB_Test", [{"name":"New", "type":"bool"}])
    assert unreal.asset.values["keys"] == previous
    assert unreal.Transaction.cancelled


def test_move_to_rejects_unconstrained_objects_before_graph_mutation(unreal):
    blackboard.set_schema("BB_Test", [{"name":"Enemy", "type":"object"}])
    with pytest.raises(ValueError, match="requires Vector or Object"):
        behavior_tree.author_task_graph("BT_Test", "BB_Test", [{"type":"move_to", "blackboard_key":"Enemy"}])
    assert not any(name == "graph" for name, args in unreal.calls)


def test_move_to_accepts_actor_and_vector_keys_with_base_python_wrappers(unreal):
    blackboard.set_schema("BB_Test", [
        {"name":"Enemy", "type":"object", "base_class":"/Script/Engine.Actor"},
        {"name":"Destination", "type":"vector"},
    ])
    result = json.loads(behavior_tree.author_task_graph("BT_Test", "BB_Test", [
        {"type":"move_to", "blackboard_key":"Enemy"},
        {"type":"move_to", "blackboard_key":"Destination"},
    ]))
    assert result["ok"]
    assert any(name == "graph" for name, args in unreal.calls)


@pytest.mark.parametrize("requested,properties,expected_ok", [
    ("/Script/AIModule.BlackboardData", {}, True),
    ("/Script/AIModule.BehaviorTree", {}, False),
    ("/Script/AIModule.BlackboardData", {"keys": []}, False),
])
def test_existing_assets_are_not_recreated(monkeypatch, requested, properties, expected_ok):
    def forbidden(*args):
        pytest.fail("Existing assets must not reach native NewObject creation")

    existing = SimpleNamespace(get_class=lambda: ReflectedClass("/Script/AIModule.BlackboardData"))
    module = SimpleNamespace(
        EditorAssetLibrary=SimpleNamespace(does_asset_exist=lambda path: True, load_asset=lambda path: existing),
        load_class=lambda outer, path: ReflectedClass(path),
        AIStudioBridgeLibrary=SimpleNamespace(create_known_asset_by_class_path=forbidden),
    )
    monkeypatch.setitem(sys.modules, "unreal", module)
    result = json.loads(assets.create_by_class_path("/Game/Test", requested, properties))
    assert result["ok"] is expected_ok
    assert result["created"] is False
