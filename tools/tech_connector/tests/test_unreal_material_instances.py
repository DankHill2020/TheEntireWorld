"""Offline contract and independent readback checks for Unreal material instances."""
import sys
from types import SimpleNamespace

import pytest

from tech_connector.game_engine.integration.dcc_operation_service import (
    registered_dcc_operation,
    validate_dcc_operation_arguments,
)
from tech_connector.services.unreal.unreal_api_index_service import load_cached_unreal_api_records
from unreal_tools.material_instances import create_material_instance, inspect_material_instance


BASE = "/Game/Finishes/Porcelain"
INSTANCE = "/Game/Finishes/Glazed"
MAP = "/Game/Textures/Clay"
PARAMETERS = {"scalar": {"Falloff": 0.32}, "vector": {"Glaze": [1.3, 0.22, 0.3]},
              "static_switch": {"Wet": True}, "texture": {"Detail": MAP}}


class Asset:
    def __init__(self, path):
        self.path = path

    def get_path_name(self):
        return self.path + "." + self.path.rsplit("/", 1)[1]

    def get_class(self):
        return type(self)


class Texture(Asset):
    pass


class Material(Asset):
    pass


class Instance(Asset):
    def get_editor_property(self, key):
        assert key == "parent"
        return self.parent


def color(*rgba):
    return SimpleNamespace(**dict(zip("rgba", rgba)))


@pytest.fixture
def host(monkeypatch):
    root = Material(BASE)
    root.values = {"Falloff": 0.8, "Glaze": color(0.8, 0.7, 0.5, 1),
                   "Wet": False, "Detail": Texture("/Game/Textures/Base")}
    entries = {BASE: root, MAP: Texture(MAP)}
    saved = []

    def create(name, folder, cls, factory, *, overwrite_existing):
        path = folder + "/" + name
        assert path not in entries and cls is Instance and overwrite_existing is False
        entries[path] = cls(path)
        return entries[path]

    def parent(obj, source):
        obj.parent = source
        obj.values = dict(source.values)
        obj.changed = set()

    def change(obj, key, value, **kwargs):
        assert kwargs == ({"update_material_instance": False} if key == "Wet" else {})
        obj.values[key] = value
        obj.changed.add(key)
        return True

    library = SimpleNamespace(
        set_material_instance_parent=parent,
        update_material_instance=lambda obj: None,
        is_material_instance_parameter_overridden=lambda obj, key: key in obj.changed,
        get_material_default_texture_parameter_value=lambda obj, key: obj.values[key],
    )
    for kind, names in PARAMETERS.items():
        setattr(library, f"get_{kind}_parameter_names", lambda obj, group=names: list(group))
        setattr(library, f"get_material_instance_{kind}_parameter_value", lambda obj, key: obj.values[key])
        setattr(library, f"set_material_instance_{kind}_parameter_value", change)
    tools = SimpleNamespace(create_asset=create,
                            create_unique_asset_name=lambda path, suffix: (path, path.rsplit("/", 1)[1]))
    assets = SimpleNamespace(does_asset_exist=entries.__contains__, load_asset=entries.get,
                             save_loaded_asset=lambda obj, dirty: saved.append(obj) is None)
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace(
        Material=Material, MaterialInstanceConstant=Instance, Texture=Texture, LinearColor=color,
        MaterialInstanceConstantFactoryNew=object, MaterialEditingLibrary=library,
        AssetToolsHelpers=SimpleNamespace(get_asset_tools=lambda: tools), EditorAssetLibrary=assets,
    ))
    return SimpleNamespace(entries=entries, library=library, tools=tools, assets=assets, saved=saved)


def test_saved_values_inheritance_and_independent_inspection(host):
    receipt = create_material_instance(INSTANCE, BASE, PARAMETERS)
    obj = host.entries[INSTANCE]
    assert receipt["saved"] and receipt["matches_expected"] and host.saved == [obj]
    assert receipt["parent_path"] == BASE
    assert receipt["overrides"] == {**PARAMETERS, "vector": {"Glaze": [1.3, 0.22, 0.3, 1.0]}}
    child = create_material_instance("/Game/Finishes/Child", INSTANCE)
    assert child["overrides"] == {} and child["parameters"] == receipt["parameters"]
    obj.values["Falloff"] = 0.7
    result = inspect_material_instance(INSTANCE, PARAMETERS)
    assert result["parameters"]["scalar"]["Falloff"] == 0.7
    assert result["matches_expected"] is False and not result["ok"]
    assert len(host.saved) == 2
    with pytest.raises(ValueError, match="exists"):
        create_material_instance(INSTANCE, BASE)
    assert host.entries[INSTANCE] is obj and obj.values["Falloff"] == 0.7


@pytest.mark.parametrize("bad", [
    {"scalar": {"Missing": 1}}, {"scalar": {"Glaze": 1}}, {"scalar": {"Falloff": True}},
    {"vector": {"Glaze": [0, 0]}}, {"vector": {"Glaze": [0, 0, float("nan")]}},
    {"texture": {"Detail": BASE}}, {"texture": {"Detail": "/Game/../Wrong"}},
    {"static_switch": {"Wet": 1}}, {"unknown": {}},
])
def test_bad_input_does_not_create_or_save(host, bad):
    with pytest.raises(ValueError):
        create_material_instance(INSTANCE, BASE, bad)
    assert set(host.entries) == {BASE, MAP} and not host.saved


def test_rejects_wrong_or_unsafe_targets_before_creation(host):
    for target, parent in (("/Engine/Bad", BASE), (INSTANCE, MAP), (INSTANCE, "/Game/Unknown"),
                           ("/Game/Bad.Bad", BASE), ("/Game/../Bad", BASE), (INSTANCE, "/Invalid/Root")):
        with pytest.raises(ValueError):
            create_material_instance(target, parent)
    host.tools.create_unique_asset_name = lambda *_: (INSTANCE + "1", "Glazed1")
    with pytest.raises(ValueError, match="unavailable"):
        create_material_instance(INSTANCE, BASE)
    assert set(host.entries) == {BASE, MAP} and not host.saved


def test_unchanged_inherited_parameter_is_not_an_override(host):
    host.library.set_material_instance_scalar_parameter_value = lambda *_: True
    with pytest.raises(RuntimeError, match="readback"):
        create_material_instance(INSTANCE, BASE, {"scalar": {"Falloff": 0.8}})
    assert not host.saved


def test_readback_support_required_before_authoring(host):
    del host.library.get_material_instance_texture_parameter_value
    with pytest.raises(RuntimeError, match="MaterialEditingLibrary"):
        create_material_instance(INSTANCE, BASE)
    assert INSTANCE not in host.entries


def test_rejected_save_does_not_retry_or_delete(host):
    host.assets.save_loaded_asset = lambda *_: False
    with pytest.raises(RuntimeError, match="Partial creation"):
        create_material_instance(INSTANCE, BASE, PARAMETERS)
    assert host.entries[INSTANCE].parent is host.entries[BASE]
    with pytest.raises(ValueError, match="exists"):
        create_material_instance(INSTANCE, BASE)


def test_checks_saved_asset_again(host):
    def save(obj, dirty):
        obj.changed.clear()
        return True
    host.assets.save_loaded_asset = save
    with pytest.raises(RuntimeError, match="Saved instance"):
        create_material_instance(INSTANCE, BASE, PARAMETERS)
    assert host.entries[BASE].values["Falloff"] == 0.8


def test_contract_and_inspection_binding(host):
    op = registered_dcc_operation("unreal", "material.create_instance")
    inspector = registered_dcc_operation("unreal", op.inspection["operation"])
    args = {"asset_path": INSTANCE, "parent_path": BASE, "overrides": PARAMETERS}
    assert not validate_dcc_operation_arguments("unreal", op.key, args)
    assert op.mutates_project and not op.idempotent
    assert inspector.context_read_safe and not inspector.mutates_project
    for bad in ({"asset_path": "/Game/../Wrong"}, {"overwrite": True},
                {"overrides": {"vector": {"Glaze": "purple"}}}, {"overrides": {"scalar": {"Falloff": False}}}):
        assert validate_dcc_operation_arguments("unreal", op.key, {**args, **bad})
    receipt = create_material_instance(**args)
    assert set(op.invocation_contract["result_fields"]) <= receipt.keys()
    read = {name: args[source] for name, source in op.inspection["params"].items()}
    assert not validate_dcc_operation_arguments("unreal", inspector.key, read)
    observed = inspect_material_instance(**read)
    assert all(observed[k] == args[v] for k, v in op.inspection["checks"].items())
    assert all(observed[k] == v["equals"] for k, v in op.inspection["assertions"].items())


def test_authoring_methods_are_in_the_local_unreal_api_index():
    index = load_cached_unreal_api_records()
    required = ["MaterialInstanceConstantFactoryNew", "MaterialInstanceConstant", "AssetTools.create_asset",
                "AssetTools.create_unique_asset_name", "AssetToolsHelpers.get_asset_tools",
                "EditorAssetLibrary.does_asset_exist", "EditorAssetLibrary.load_asset",
                "EditorAssetLibrary.save_loaded_asset"]
    methods = ["set_material_instance_parent", "update_material_instance",
               "is_material_instance_parameter_overridden", "get_material_default_texture_parameter_value"]
    for kind in PARAMETERS:
        methods += [f"get_{kind}_parameter_names", f"set_material_instance_{kind}_parameter_value",
                    f"get_material_instance_{kind}_parameter_value"]
    required += ["MaterialEditingLibrary." + key for key in methods]
    assert not [symbol for symbol in required if "unreal." + symbol not in index]
    assert "overwrite_existing" in index["unreal.AssetTools.create_asset"]["signature"]
    assert "update_material_instance" in index[
        "unreal.MaterialEditingLibrary.set_material_instance_static_switch_parameter_value"
    ]["signature"]
