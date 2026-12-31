"""Find components and set references to their classes, assets and parents."""

from __future__ import annotations

from unreal_tools.assets import load_asset


def _blueprint_component_rows(unreal, blueprint, *, strict=False):
    subsystem = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    if subsystem is None:
        raise RuntimeError("SubobjectDataSubsystem is unavailable")
    library = unreal.SubobjectDataBlueprintFunctionLibrary
    rows = []
    seen = set()
    for handle in subsystem.k2_gather_subobject_data_for_blueprint(blueprint) or []:
        try:
            data = library.get_data(handle)
            if not library.is_component(data):
                continue
            component = library.get_object_for_blueprint(data, blueprint)
            row = {
                "handle": handle,
                "component": component,
                "variable_name": str(library.get_variable_name(data)),
                "display_name": str(library.get_display_name(data)),
                "class_path": str(component.get_class().get_path_name()) if component else "",
                "object_path": str(component.get_path_name()) if component else "",
            }
            identity = (row["variable_name"], row["object_path"])
            if identity in seen:
                continue
            seen.add(identity)
            rows.append(row)
        except Exception as exc:
            if strict:
                raise RuntimeError("Could not inspect the complete Blueprint component hierarchy") from exc
            continue
    return rows


def _component_attachment(unreal, blueprint, component_name, parent_component):
    """Reacquire both handles together. Compilation may replace component templates."""
    library = unreal.SubobjectDataBlueprintFunctionLibrary
    if not callable(getattr(library, "get_parent_handle", None)):
        raise RuntimeError("Unreal cannot inspect Blueprint component parent handles")
    rows = _blueprint_component_rows(unreal, blueprint, strict=True)

    def find(name):
        matches = [row for row in rows if row["variable_name"].casefold() == name.casefold()]
        if not matches:
            return None
        if len(matches) != 1 or matches[0]["variable_name"] != name:
            raise ValueError("Expected one exact Blueprint component variable: " + name)
        row = matches[0]
        if (not row["object_path"] or not library.is_handle_valid(row["handle"])
                or not library.is_scene_component(library.get_data(row["handle"]))):
            raise ValueError("Expected a valid scene component: " + name)
        return row

    parent = find(parent_component)
    if parent is None:
        raise ValueError("Blueprint parent scene component not found: " + parent_component)
    child = find(component_name)
    if child is not None:
        # Read the authored attachment from SubobjectData rather than a transient
        # runtime attach_parent or the requested parent argument.
        actual = library.get_parent_handle(library.get_data(child["handle"]))
        if not library.is_handle_valid(actual):
            raise RuntimeError("Blueprint component has no verifiable parent: " + component_name)
        data = library.get_data(actual)
        obj = library.get_object_for_blueprint(data, blueprint) if library.is_scene_component(data) else None
        if not obj:
            raise RuntimeError("Blueprint component parent is not a scene component: " + component_name)
        child["parent_component"] = str(library.get_variable_name(data))
        if (child["parent_component"] != parent_component
                or str(obj.get_path_name()) != parent["object_path"]):
            raise RuntimeError(f"Blueprint component {component_name} is not attached to {parent_component}")
    return child, parent


def _resolve_component_class(unreal, component_class):
    if not isinstance(component_class, str):
        return component_class
    value = str(component_class or "").strip()
    resolved = None
    if value:
        try:
            resolved = unreal.load_class(None, value)
        except Exception:
            pass
    if resolved is None:
        resolved = getattr(unreal, value.rsplit(".", 1)[-1], None)
    if resolved is None:
        raise ValueError("Unreal component class was not found: " + value)
    return resolved


def _unreal_class_path(unreal_class):
    """
    Gets the canonical Unreal class path for a Python class proxy or UClass.

    :param unreal_class: Unreal Python class proxy or reflected UClass
    :return: canonical Unreal class path
    """
    try:
        return str(unreal_class.get_path_name())
    except TypeError:
        pass
    static_class = getattr(unreal_class, "static_class", None)
    if callable(static_class):
        reflected_class = static_class()
        if reflected_class is not None:
            return str(reflected_class.get_path_name())
    raise ValueError("Could not resolve an Unreal class path from: " + repr(unreal_class))


def _set_component_reference(component, unreal, asset_path):
    asset = load_asset(unreal, asset_path)
    if asset is None:
        raise ValueError("Component asset was not found: " + str(asset_path))
    for property_name in ("static_mesh", "skeletal_mesh", "sprite", "material"):
        try:
            if hasattr(component, "has_editor_property") and not component.has_editor_property(property_name):
                continue
            component.set_editor_property(property_name, asset)
            readback = component.get_editor_property(property_name)
            if readback is asset or str(getattr(readback, "get_path_name", lambda: "")()) == str(asset.get_path_name()):
                return property_name
        except Exception:
            continue
    raise RuntimeError("The component exposes no supported asset-reference property")
