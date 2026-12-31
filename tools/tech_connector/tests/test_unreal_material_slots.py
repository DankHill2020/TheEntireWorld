"""Offline tests for one-slot overrides, transactional recovery and controller verification."""

import sys
from types import SimpleNamespace

import pytest

from tech_connector.game_engine.integration.dcc_operation_service import (
    registered_dcc_operation,
    validate_dcc_operation_arguments,
)
from unreal_tools.material_slots import assign_material_slot, inspect_material_slot


PACKAGE = "/Game/Surfaces/Bronze"


class Material:
    def __init__(self, path):
        self.path = path

    def get_path_name(self):
        return self.path + "." + self.path.rsplit("/", 1)[-1]


class Mesh:
    def __init__(self, owner, name="Hull"):
        self.owner = owner
        self.name = name
        self.defaults = [Material("/Engine/Surface"), Material("/Game/Skin")]
        self.overrides = [Material("/Game/Stamp")]
        self.modify_count = 0

    def get_name(self):
        return self.name

    def get_path_name(self):
        return self.owner.path + "." + self.name

    def get_owner(self):
        return self.owner

    def modify(self):
        self.modify_count += 1
        return True

    def get_num_materials(self):
        return len(self.defaults)

    def get_material(self, slot):
        return (self.overrides[slot] if slot < len(self.overrides) else None) or self.defaults[slot]

    def get_editor_property(self, key):
        assert key == "override_materials"
        return tuple(self.overrides)

    def set_material(self, slot, material):
        while len(self.overrides) <= slot:
            self.overrides.append(None)
        self.overrides[slot] = material


class Actor:
    def __init__(self, name):
        self.name = name
        self.path = "/Game/Hangar.Hangar:PersistentLevel." + name
        self.meshes = [Mesh(self)]
        self.modify_count = 0

    def get_actor_label(self, create):
        assert create is False
        return "Glider"

    def get_name(self):
        return self.name

    def get_path_name(self):
        return self.path

    def get_components_by_class(self, cls):
        assert cls is Mesh
        return self.meshes

    def is_editable(self):
        return True

    def modify(self):
        self.modify_count += 1
        return True


@pytest.fixture
def host(monkeypatch):
    actor = Actor("Aircraft_4")
    actors = [actor]
    material = Material(PACKAGE)
    transactions = []
    world = SimpleNamespace(get_path_name=lambda: "/Game/Hangar.Hangar")
    level = SimpleNamespace(is_in_play_in_editor=lambda: False)
    assets = {PACKAGE: material}

    class Transaction:
        def __init__(self, description):
            self.cancelled = False

        def __enter__(self):
            transactions.append(self)
            return self

        def __exit__(self, *args):
            self.exited = True

        def cancel(self):
            self.cancelled = True

    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace(
        ScopedEditorTransaction=Transaction, MeshComponent=Mesh, MaterialInterface=Material,
        LevelEditorSubsystem=level, UnrealEditorSubsystem=SimpleNamespace(get_editor_world=lambda: world),
        EditorActorSubsystem=SimpleNamespace(get_all_level_actors=lambda: actors),
        get_editor_subsystem=lambda cls: cls,
        EditorAssetLibrary=SimpleNamespace(does_asset_exist=assets.__contains__, load_asset=assets.get),
    ))
    return SimpleNamespace(actor=actor, mesh=actor.meshes[0], actors=actors, level=level,
                           transactions=transactions, assets=assets, material=material)


def test_one_override_reusable_noop_and_independent_observation(host):
    mesh = host.mesh
    previous = mesh.get_material(0)
    assert inspect_material_slot("Glider", 1)["override_path"] is None
    result = assign_material_slot("Glider", 1, PACKAGE)
    assert result["changed"] and not result["saved"] and result["previous_material_path"] == "/Game/Skin"
    assert mesh.get_material(0) is previous and mesh.get_material(1) is host.material
    assert mesh.modify_count == host.actor.modify_count == 1
    assert not host.transactions[0].cancelled and host.transactions[0].exited
    assert not assign_material_slot(host.actor.path, 1, PACKAGE, "Hull")["changed"]
    assert len(host.transactions) == 1
    mesh.set_material(1, None)
    host.assets.clear()
    assert inspect_material_slot(host.actor.name, 1)["material_path"] == "/Game/Skin"


def test_disambiguate_labels_and_components(host):
    host.actors.append(Actor("GliderCopy"))
    with pytest.raises(ValueError, match="one exact actor"):
        assign_material_slot("Glider", 0, PACKAGE)
    host.actor.meshes.append(Mesh(host.actor, "Canopy"))
    with pytest.raises(ValueError, match="component"):
        assign_material_slot(host.actor.name, 0, PACKAGE)
    assert not host.transactions
    assert assign_material_slot(host.actor.path, 0, PACKAGE, "Canopy")["component_name"] == "Canopy"
    assert host.mesh.modify_count == 0


@pytest.mark.parametrize("args", [
    ("Glid", 1, PACKAGE), ("Glider", 2, PACKAGE), ("Glider", -1, PACKAGE),
    ("Glider", True, PACKAGE), ("Glider", 0, PACKAGE, "hull"), ("Glider", 0, PACKAGE + ".Other"),
    ("Glider", 1, "/Other/Invalid"), ("Glider", 1, "/Game/Missing"),
])
def test_no_mutation_for_invalid_input(host, args):
    with pytest.raises(ValueError):
        assign_material_slot(*args)
    assert not host.transactions and not host.mesh.modify_count


def test_fail_closed_for_stale_or_wrong_assets_pie_and_locked_actor(host):
    for value in (Material("/Game/Redirect"), object()):
        host.assets[PACKAGE] = value
        with pytest.raises(ValueError):
            assign_material_slot("Glider", 1, PACKAGE)
    host.assets[PACKAGE] = host.material
    host.level.is_in_play_in_editor = lambda: True
    with pytest.raises(RuntimeError, match="Play"):
        assign_material_slot("Glider", 1, PACKAGE)
    host.level.is_in_play_in_editor = lambda: False
    host.actor.is_editable = lambda: False
    with pytest.raises(RuntimeError, match="editable"):
        assign_material_slot("Glider", 1, PACKAGE)
    assert not host.transactions


def test_report_no_effect_if_inherited_material_already_matches_but_setter_does_nothing(host):
    host.mesh.defaults[1] = host.material
    host.mesh.set_material = lambda *_: None
    with pytest.raises(RuntimeError, match="readback"):
        assign_material_slot("Glider", 1, PACKAGE)
    assert host.transactions[0].cancelled


def test_partial_write_restores_inheritance_and_adjacent_override(host):
    mesh = host.mesh
    previously = mesh.get_material(0)
    def broken(slot, value):
        Mesh.set_material(mesh, slot, value)
        if value is host.material:
            Mesh.set_material(mesh, 0, None)
    mesh.set_material = broken
    with pytest.raises(RuntimeError, match="adjacent"):
        assign_material_slot("Glider", 1, PACKAGE)
    assert mesh.get_material(0) is previously and mesh.overrides[1] is None
    assert host.transactions[0].cancelled


def test_failed_restoration_keeps_native_transaction_for_undo(host):
    def broken(slot, value):
        if value:
            Mesh.set_material(host.mesh, slot, value)
        raise RuntimeError("Simulated host failure")
    host.mesh.set_material = broken
    with pytest.raises(RuntimeError, match="Restoration incomplete"):
        assign_material_slot("Glider", 1, PACKAGE)
    assert host.transactions[0].exited and not host.transactions[0].cancelled


def test_target_replaced_during_assignment_never_writes_to_replacement(host):
    replacement = Mesh(host.actor)
    def reconstruct(slot, value):
        Mesh.set_material(host.mesh, slot, value)
        host.actor.meshes = [replacement]
    host.mesh.set_material = reconstruct
    with pytest.raises(RuntimeError, match="original editor target"):
        assign_material_slot("Glider", 0, PACKAGE)
    assert replacement.modify_count == 0
    assert replacement.get_material(0).path == "/Game/Stamp"
    assert not host.transactions[0].cancelled


def test_cannot_edit_without_native_undo(host):
    host.mesh.modify = lambda: False
    with pytest.raises(RuntimeError, match="register"):
        assign_material_slot("Glider", 0, PACKAGE)
    assert host.mesh.get_material(0).path == "/Game/Stamp"
    assert host.transactions[0].cancelled


def test_registered_schema_and_controller_readback(host):
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls

    op = registered_dcc_operation("unreal", "level.assign_material_slot")
    inspector = registered_dcc_operation("unreal", op.inspection["operation"])
    params = {"actor_query": "Glider", "slot_index": 1, "material_path": PACKAGE}
    assert op.mutates_project and not op.idempotent
    assert inspector.context_read_safe and not inspector.mutates_project
    assert not validate_dcc_operation_arguments("unreal", op.key, params)
    for bad in ({"slot_index": True}, {"slot_index": -1}, {"actor_query": " "}, {"save": True},
                {"component_name": []}, {"material_path": "/Game/../X"}):
        assert validate_dcc_operation_arguments("unreal", op.key, {**params, **bad})
    write = {"action_type": "execute_dcc", "arguments": {"host": "unreal", "operation": op.key,
                                                        "params": params}}
    _, read = _normalise_idempotent_dcc_calls({"function_calls": [write]})["function_calls"]
    assert read["action_type"] == "query_dcc" and read["arguments"]["operation"] == inspector.key
    args = read["arguments"]["params"]
    assert "material_path" not in args and not validate_dcc_operation_arguments("unreal", inspector.key, args)
    receipt = assign_material_slot(**params)
    observed = inspect_material_slot(**args)
    assert set(op.invocation_contract["result_fields"]) <= receipt.keys()
    assert set(inspector.invocation_contract["result_fields"]) <= observed.keys()
    checks = {row["path"]: row for row in read["expected_outcomes"]}
    for key in ("override_path", "material_path"):
        assert checks["result." + key]["equals"] == observed[key] == PACKAGE
    assert checks["result.has_override"]["equals"] is True
