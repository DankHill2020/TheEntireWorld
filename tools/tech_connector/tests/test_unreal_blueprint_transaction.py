from __future__ import annotations

import json
import sys
import types

import pytest

from unreal_tools import blueprint


def test_external_variable_graph_selector_can_only_read_and_tracks_its_class():
    a = {"id": "state", "variable_get": "State", "variable_owner_class": "/Game/BP_A.BP_A_C"}
    b = {**a, "variable_owner_class": "/Game/BP_B.BP_B_C"}
    assert blueprint._validate_graph_spec({"nodes": [a]})[0] == [a]
    assert blueprint._graph_node_signature(a) != blueprint._graph_node_signature(b)
    with pytest.raises(ValueError, match="variable getter"):
        blueprint._validate_graph_spec({"nodes": [{"id": "state", "variable_set": "State",
                                                   "variable_owner_class": a["variable_owner_class"]}]})


class _Transaction:
    instances = []

    def __init__(self, name):
        self.name = name
        self.cancelled = False
        type(self).instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def cancel(self):
        self.cancelled = True


def _install_unreal(monkeypatch):
    _Transaction.instances.clear()
    monkeypatch.setitem(
        sys.modules,
        "unreal",
        types.SimpleNamespace(ScopedEditorTransaction=_Transaction),
    )
    monkeypatch.setattr(blueprint, "_snapshot_graph_edit_state", lambda *args: {})
    monkeypatch.setattr(blueprint, "_restore_graph_edit_state", lambda *args: None)


def test_complete_blueprint_graph_edit_returns_transaction_and_readback_proof(monkeypatch):
    _install_unreal(monkeypatch)
    monkeypatch.setattr(
        blueprint,
        "_apply_graph_spec_impl",
        lambda *_args, **_kwargs: json.dumps({
            "ok": True,
            "postconditions": {
                "all_nodes_read_back": True,
                "all_values_accepted": True,
                "all_links_schema_accepted": True,
                "compiled": True,
                "saved": True,
            },
        }),
    )

    result = json.loads(blueprint.apply_graph_spec("/Game/BP_Demo", "EventGraph", {}))

    assert result["ok"] is True
    assert result["postconditions"]["all_nodes_read_back"] is True
    assert result["transaction"] == {
        "name": "Tech Connector: Apply Blueprint Graph Spec",
        "undoable": True,
        "single_host_call": True,
    }
    assert _Transaction.instances[0].cancelled is False


def test_complete_blueprint_graph_edit_cancels_transaction_on_any_failure(monkeypatch):
    _install_unreal(monkeypatch)

    def fail(*_args, **_kwargs):
        raise RuntimeError("compile failed")

    monkeypatch.setattr(blueprint, "_apply_graph_spec_impl", fail)

    with pytest.raises(RuntimeError, match="compile failed"):
        blueprint.apply_graph_spec("/Game/BP_Demo", "EventGraph", {})

    assert _Transaction.instances[0].cancelled is True


def test_graph_edit_reports_incomplete_restoration_instead_of_implying_undo(monkeypatch):
    _install_unreal(monkeypatch)
    def fail(*args, **kwargs):
        raise RuntimeError("compile failed")
    def unrestored(*args):
        raise RuntimeError("original link could not be restored")
    monkeypatch.setattr(blueprint, "_apply_graph_spec_impl", fail)
    monkeypatch.setattr(blueprint, "_restore_graph_edit_state", unrestored)
    with pytest.raises(RuntimeError, match="restoration is incomplete"):
        blueprint.apply_graph_spec("/Game/BP_Demo", "EventGraph", {}, save=False)
    assert _Transaction.instances[0].cancelled


def test_add_function_uses_ue58_graph_parameter_api(monkeypatch):
    calls = []
    graph_reads = iter(([], ["ApplyDamage"]))

    class _Editor:
        def add_graph_input_parameter(self, name, pin_type):
            calls.append(("input", name, pin_type))

        def add_graph_output_parameter(self, name, pin_type):
            calls.append(("output", name, pin_type))

    editor = _Editor()
    unreal = types.SimpleNamespace(
        BlueprintGraphEditor=types.SimpleNamespace(
            create_and_edit_function_graph=lambda *_args: editor,
        ),
        BlueprintEditorLibrary=types.SimpleNamespace(
            list_graph_names=lambda _blueprint: next(graph_reads),
            get_basic_type_by_name=lambda name: f"pin:{name}",
            compile_blueprint=lambda _blueprint: True,
        ),
        EditorAssetLibrary=types.SimpleNamespace(
            save_loaded_asset=lambda *_args: True,
        ),
    )
    monkeypatch.setitem(sys.modules, "unreal", unreal)
    monkeypatch.setattr(blueprint, "_load_blueprint", lambda *_args: object())

    result = json.loads(blueprint.add_function(
        "/Game/BP_Demo",
        "ApplyDamage",
        inputs=[{"name": "Amount", "type": "real"}],
        outputs=[{"name": "RemainingHealth", "type": "real"}],
    ))

    assert result["postconditions"]["graph_exists"] is True
    assert calls == [
        ("input", "Amount", "pin:real"),
        ("output", "RemainingHealth", "pin:real"),
    ]


def test_repeated_function_creation_preserves_existing_parameter_signature(monkeypatch):
    pin_in, pin_out = object(), object()
    nodes = [types.SimpleNamespace(get_name=lambda:"K2Node_FunctionEntry_0"),
             types.SimpleNamespace(get_name=lambda:"K2Node_FunctionResult_0")]
    editor = types.SimpleNamespace(list_all_nodes=lambda:nodes,
        add_graph_input_parameter=lambda *args:pytest.fail("Duplicate input was added"),
        add_graph_output_parameter=lambda *args:pytest.fail("Duplicate output was added"))
    unreal = types.SimpleNamespace(
        BlueprintEditorLibrary=types.SimpleNamespace(list_graph_names=lambda bp:["ApplyDamage"],
            list_all_pins=lambda node:[pin_in] if node is nodes[0] else [pin_out],
            get_basic_type_by_name=lambda name:name, compile_blueprint=lambda bp:True),
        BlueprintGraphPinLibrary=types.SimpleNamespace(get_pin_name=lambda pin:"Amount" if pin is pin_in else "RemainingHealth",
            get_pin_type=lambda pin:"real"),
        EditorAssetLibrary=types.SimpleNamespace(save_loaded_asset=lambda *args:True))
    monkeypatch.setitem(sys.modules,"unreal",unreal)
    monkeypatch.setattr(blueprint,"_load_blueprint",lambda *args:object())
    monkeypatch.setattr(blueprint,"_graph_editor",lambda *args:editor)
    monkeypatch.setattr(blueprint,"_pin_type_summary",lambda kind:{"type":kind})
    result=json.loads(blueprint.add_function('/Game/Damage','ApplyDamage',
        inputs=[{"name":"Amount","type":"real"}],outputs=[{"name":"RemainingHealth","type":"real"}]))
    assert result['created'] is False
    with pytest.raises(ValueError,match="different type"):
        blueprint.add_function('/Game/Damage','ApplyDamage',inputs=[{"name":"Amount","type":"bool"}])
