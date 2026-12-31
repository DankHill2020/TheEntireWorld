"""Exact, undoable component material overrides in the current Unreal editor world."""

from __future__ import annotations

import re

from unreal_tools.assets import object_path


def _resolve(unreal, actor_query, component_name, slot_index):
    if (not isinstance(actor_query, str) or not actor_query or actor_query != actor_query.strip()
            or not isinstance(component_name, str) or component_name != component_name.strip()
            or any(c in actor_query + component_name for c in "\r\n\0")):
        raise ValueError("Provide an exact actor identifier and optional exact component name")
    if type(slot_index) is not int or not 0 <= slot_index <= 2147483647:
        raise ValueError("slot_index must be a nonnegative integer")
    from unreal_tools.runtime import _level_editor

    level = _level_editor(unreal)
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    if not world or level.is_in_play_in_editor():
        raise RuntimeError("Material slots require the editor world outside Play in Editor")
    # Resolve loaded actors only. Passing False avoids generating a label as a side effect of inspection.
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()
    if actor_query.startswith("/"):
        matches = [a for a in actors if actor_query == a.get_path_name()]
    else:
        matches = [a for a in actors if actor_query in (a.get_name(), a.get_actor_label(False))]
    if len(matches) != 1:
        raise ValueError(f"Expected one exact actor for {actor_query!r}, found {len(matches)}")
    actor = matches[0]
    meshes = list(actor.get_components_by_class(unreal.MeshComponent))
    candidates = [m for m in meshes if not component_name or m.get_name() == component_name]
    if len(candidates) != 1:
        names = [m.get_name() for m in meshes]
        raise ValueError(f"Specify one exact mesh component name. Available components: {names}")
    component = candidates[0]
    if component.get_owner() != actor:
        raise RuntimeError("The resolved mesh component belongs to a different actor")
    return world, actor, component


def _state(component, slot_index):
    count = component.get_num_materials()
    if not 0 <= slot_index < count:
        raise ValueError(f"Material slot {slot_index} is outside the component's {count} slots")
    effective = [component.get_material(i) for i in range(count)]
    # The override array can be shorter than the mesh's slots. A null override
    # inherits the mesh default, which must stay inherited after compensation.
    overrides = list(component.get_editor_property("override_materials"))
    if any(x is not None for x in overrides[count:]):
        raise RuntimeError("Mesh has stale material overrides beyond its current slot count")
    return effective, (overrides[:count] + [None] * max(0, count - len(overrides)))


def _path(material):
    return material.get_path_name().split(".", 1)[0] if material else None


def _receipt(target, state, index):
    world, actor, component = target
    effective, overrides = state
    return {
        "ok": True, "world_path": world.get_path_name(), "actor_path": actor.get_path_name(),
        "actor_label": actor.get_actor_label(False), "component_path": component.get_path_name(),
        "component_name": component.get_name(), "slot_index": index, "slot_count": len(effective),
        "material_path": _path(effective[index]), "override_path": _path(overrides[index]),
        "has_override": overrides[index] is not None,
    }


def inspect_material_slot(actor_query, slot_index, component_name=""):
    """Read both the effective material and explicit component override without loading assets."""
    import unreal

    target = _resolve(unreal, actor_query, component_name, slot_index)
    return _receipt(target, _state(target[2], slot_index), slot_index)


def _restore(component, index, before):
    _, previous = before
    _, current = _state(component, index)
    if len(current) != len(previous):
        raise RuntimeError("The mesh slot count changed during assignment")
    # UE forbids writing OverrideMaterials directly. Restore through SetMaterial
    # even for a null override so the render thread observes the correct state.
    for slot, material in enumerate(previous):
        if material != current[slot]:
            component.set_material(slot, material)
    if _state(component, index) != before:
        raise RuntimeError("Material rollback could not be verified")


def assign_material_slot(actor_query, slot_index, material_path, component_name=""):
    """Assign an existing material to one placed mesh component without editing or saving its assets."""
    import unreal

    if not isinstance(material_path, str) or not re.fullmatch(r"/(Game|Engine)(/[A-Za-z0-9_]+)+", material_path):
        raise ValueError("Expected a canonical /Game or /Engine material package path")
    assets = unreal.EditorAssetLibrary
    material = assets.load_asset(material_path) if assets.does_asset_exist(material_path) else None
    if not isinstance(material, unreal.MaterialInterface) or material.get_path_name() != object_path(material_path):
        raise ValueError(f"Missing, redirected or invalid material at {material_path}")
    # Resolve after asset loading, which may have triggered editor callbacks.
    target = _resolve(unreal, actor_query, component_name, slot_index)
    _, actor, component = target
    if not actor.is_editable():
        raise RuntimeError("The target actor is not editable")
    before = _state(component, slot_index)
    previous = _receipt(target, before, slot_index)
    audit = {"previous_material_path": previous["material_path"],
             "previous_override_path": previous["override_path"], "saved": False}
    if all(values[slot_index] == material for values in before):
        return {**previous, **audit, "changed": False}

    expected = tuple(values.copy() for values in before)
    for values in expected:
        values[slot_index] = material
    rollback_error = None
    with unreal.ScopedEditorTransaction("Assign component material slot") as transaction:
        try:
            if actor.modify() is False or component.modify() is False:
                raise RuntimeError("Unable to register this actor and mesh for Undo")
            component.set_material(slot_index, material)
            if _resolve(unreal, actor_query, component_name, slot_index) != target:
                raise RuntimeError("Material target changed during assignment")
            after = _state(component, slot_index)
            if after != expected:
                raise RuntimeError("Material or adjacent slot readback failed")
            result = _receipt(target, after, slot_index)
        except Exception as error:
            try:
                if _resolve(unreal, actor_query, component_name, slot_index) != target:
                    raise RuntimeError("The original editor target is no longer uniquely identifiable")
                _restore(component, slot_index, before)
            except Exception as failure:
                # Keep the native transaction available for Undo on uncertain rollback.
                rollback_error = RuntimeError(f"Assignment failed ({error}). Restoration incomplete ({failure}). "
                                              "Inspect the component and use Undo before retrying.")
            else:
                transaction.cancel()
                raise
    if rollback_error:
        raise rollback_error
    return {**result, **audit, "changed": True}
