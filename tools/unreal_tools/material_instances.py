"""Create-only Unreal material instances with native, independent readback."""

from __future__ import annotations

import math
import re

from unreal_tools.assets import object_path


_KINDS = ("scalar", "vector", "texture", "static_switch")


def _package(value, *, destination=False):
    pattern = r"/Game(?:/[A-Za-z0-9_]+)+" if destination else r"/(?:Game|Engine)(?:/[A-Za-z0-9_]+)+"
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(f"Expected a canonical material asset package path, got {value!r}")
    return value


def _load(unreal, path, cls):
    value = unreal.EditorAssetLibrary.load_asset(_package(path))
    if not isinstance(value, cls) or value.get_path_name() != object_path(path):
        raise ValueError(f"Missing, redirected, or wrong asset class at {path}")
    return value


def _number(value):
    if type(value) not in (int, float) or not -3.40282346e38 <= value <= 3.40282346e38:
        raise ValueError("Expected a finite float32 value")
    return float(value)


def _convert(kind, value):
    if kind == "scalar":
        return _number(value)
    if kind == "vector":
        if not isinstance(value, (list, tuple)) or len(value) not in (3, 4):
            raise ValueError("Expected a linear RGB or RGBA array")
        return [_number(x) for x in value] + ([1.0] if len(value) == 3 else [])
    if kind == "texture":
        return _package(value)
    if type(value) is not bool:
        raise ValueError("Expected a Boolean static switch")
    return value


def _names(library, parent):
    # Parameter association/index is not part of these getters. Never resolve
    # ambiguous names by picking the first type or layer that happens to match.
    result, seen = {}, set()
    for kind in _KINDS:
        result[kind] = []
        for name in getattr(library, f"get_{kind}_parameter_names")(parent):
            name = str(name)
            if name.casefold() in seen:
                raise ValueError(f"Ambiguous material parameter {name!r}")
            seen.add(name.casefold())
            result[kind].append(name)
    return result


def _normalize(overrides, names):
    if overrides is None:
        return {}
    if not isinstance(overrides, dict) or overrides.keys() - names.keys():
        raise ValueError("Expected overrides grouped by scalar, vector, texture or static_switch")
    result = {}
    for kind, values in overrides.items():
        if not isinstance(values, dict):
            raise ValueError(f"{kind} overrides must be a parameter name to value mapping")
        for name, value in values.items():
            if name not in names[kind]:
                raise ValueError(f"No exact {kind} parameter {name!r} on the parent")
            result.setdefault(kind, {})[name] = _convert(kind, value)
    return result


def _read_value(kind, value):
    if kind == "vector":
        return [_number(getattr(value, c)) for c in "rgba"]
    if kind == "texture":
        return value.get_path_name().split(".", 1)[0] if value else None
    return _convert(kind, value)


def _equal(actual, expected):
    if isinstance(expected, dict):
        return (actual.keys() == expected.keys()
                and all(_equal(actual[key], value) for key, value in expected.items()))
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(_equal(a, b) for a, b in zip(actual, expected))
    if type(expected) is float:
        return math.isclose(actual, expected, rel_tol=1e-6)
    return actual == expected


def _read(unreal, instance, expected):
    library = unreal.MaterialEditingLibrary
    parent = instance.get_editor_property("parent")
    if not isinstance(parent, (unreal.Material, unreal.MaterialInstanceConstant)):
        raise RuntimeError("Material instance has no valid parent")
    names = _names(library, parent)
    parameters, overrides = {}, {}
    for kind, keys in names.items():
        if not keys:
            continue
        getter = getattr(library, f"get_material_instance_{kind}_parameter_value")
        for name in keys:
            value = _read_value(kind, getter(instance, name))
            parameters.setdefault(kind, {})[name] = value
            if library.is_material_instance_parameter_overridden(instance, name):
                overrides.setdefault(kind, {})[name] = value
    matches = None if expected is None else _equal(overrides, _normalize(expected, names))
    return {
        "ok": matches is not False, "asset_path": instance.get_path_name().split(".", 1)[0],
        "parent_path": parent.get_path_name().split(".", 1)[0],
        "parameters": parameters, "overrides": overrides,
        "matches_expected": matches,
        **({"error": "Material instance overrides differ from the requested set"} if matches is False else {}),
    }


def inspect_material_instance(asset_path, expected_overrides=None):
    """Read effective global parameters and explicit overrides. Optionally compare exact override sets."""
    import unreal

    instance = _load(unreal, asset_path, unreal.MaterialInstanceConstant)
    return _read(unreal, instance, expected_overrides)


def _native_values(unreal, parent, expected):
    library = unreal.MaterialEditingLibrary
    for kind, values in expected.items():
        setter = getattr(library, f"set_material_instance_{kind}_parameter_value")
        for name, value in values.items():
            if kind == "vector":
                value = unreal.LinearColor(*value)
            elif kind == "texture":
                value = _load(unreal, value, unreal.Texture)
                getter = (library.get_material_default_texture_parameter_value
                          if isinstance(parent, unreal.Material)
                          else library.get_material_instance_texture_parameter_value)
                existing = getter(parent, name)
                if not existing or existing.get_class() != value.get_class():
                    raise ValueError(f"Cannot confirm a compatible texture class for {name!r}")
            yield setter, kind, name, value


def create_material_instance(asset_path, parent_path, overrides=None):
    """Create and save one new MaterialInstanceConstant. Never edit an existing asset."""
    import unreal

    _package(asset_path, destination=True)
    assets = unreal.EditorAssetLibrary
    if assets.does_asset_exist(asset_path):
        raise ValueError(f"Asset already exists at {asset_path}")
    parent = _load(unreal, parent_path, (unreal.Material, unreal.MaterialInstanceConstant))
    library = unreal.MaterialEditingLibrary
    names = _names(library, parent)
    expected = _normalize(overrides, names)
    values = list(_native_values(unreal, parent, expected))
    # Preflight optional host-version support before creating a package.
    required = ["set_material_instance_parent", "update_material_instance",
                "is_material_instance_parameter_overridden"]
    required.extend(f"get_material_instance_{kind}_parameter_value" for kind in names if names[kind])
    for method in required:
        if not callable(getattr(library, method, None)):
            raise RuntimeError(f"This Unreal version lacks MaterialEditingLibrary.{method}")
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    folder, name = asset_path.rsplit("/", 1)
    if tuple(tools.create_unique_asset_name(asset_path, "")) != (asset_path, name):
        raise ValueError(f"Destination package is unavailable at {asset_path}")
    instance = tools.create_asset(name, folder, unreal.MaterialInstanceConstant,
                                  unreal.MaterialInstanceConstantFactoryNew(), overwrite_existing=False)
    if not isinstance(instance, unreal.MaterialInstanceConstant) or instance.get_path_name() != object_path(asset_path):
        raise RuntimeError(f"Unexpected creation result. Inspect {asset_path} before retrying")
    try:
        library.set_material_instance_parent(instance, parent)
        if instance.get_editor_property("parent") != parent:
            raise RuntimeError("Parent assignment failed")
        for setter, kind, parameter, value in values:
            # Batch static switches into the single update after all overrides.
            options = {"update_material_instance": False} if kind == "static_switch" else {}
            if not setter(instance, parameter, value, **options):
                raise RuntimeError(f"Failed to set {kind} parameter {parameter!r}")
        library.update_material_instance(instance)
        before = _read(unreal, instance, expected)
        if before["parent_path"] != parent_path or not before["matches_expected"]:
            raise RuntimeError("Parent or parameter readback failed before save")
        if not assets.save_loaded_asset(instance, False) or not assets.does_asset_exist(asset_path):
            raise RuntimeError("Save or registry lookup failed")
        actual = inspect_material_instance(asset_path, expected)
        if actual["parent_path"] != parent_path or not actual["matches_expected"]:
            raise RuntimeError("Saved instance does not match the requested parent and overrides")
        return {**actual, "saved": True}
    except Exception as exc:
        # Force-delete also touches references and the editor undo history.
        raise RuntimeError(f"Partial creation at {asset_path}. Inspect it before retrying. {exc}") from exc
