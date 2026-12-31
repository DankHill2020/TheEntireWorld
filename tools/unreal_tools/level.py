"""Loaded-level scan helpers for AI Studio Unreal operations."""

from __future__ import annotations

import json
import re


def _editor_world(unreal):
    try:
        subsystem = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
        if subsystem:
            return subsystem.get_editor_world()
    except Exception:
        pass
    return unreal.EditorLevelLibrary.get_editor_world()


def _save_editor_level(unreal, expected_package=""):
    """Name the actual editor world explicitly, and never count a false result as a save."""
    world = _editor_world(unreal)
    world_path = str(world.get_path_name()) if world else ""
    package = world.get_outermost() if world else None
    package_path = str(package.get_path_name()) if package else ""
    if not package_path or (expected_package and package_path != expected_package):
        return {"ok": False, "saved": False, "world_path": world_path,
                "error": "The loaded editor world is not the expected level."}
    was_dirty = bool(package.is_dirty()) if package and hasattr(package, "is_dirty") else None
    errors = []
    saved = False
    utility = unreal.EditorLoadingAndSavingUtils
    # save_current_level can return false for a world opened through editor
    # scripting. Explicitly save the verified world to its own package.
    for method, args in (("save_map", (world, package_path)), ("save_current_level", ())):
        try:
            if getattr(utility, method)(*args):
                saved = True
                break
            errors.append(f"{method} returned false")
        except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
            errors.append(f"{method}: {exc}")
    is_dirty = bool(package.is_dirty()) if package and hasattr(package, "is_dirty") else None
    saved = saved and is_dirty is not True
    return {
        "ok": saved,
        "status": "level_saved" if saved else "level_not_saved",
        "world_path": world_path,
        "was_dirty": was_dirty,
        "is_dirty": is_dirty,
        "saved": saved,
        **({"error": "; ".join(errors) or "The level package is still dirty after saving."} if not saved else {}),
    }


def save_current_level(expected_package=""):
    """Save the loaded editor level and return explicit readback."""
    import unreal

    return json.dumps(_save_editor_level(unreal, expected_package), indent=2, default=str)


def _component_summary(component):
    try:
        row = {
            "name": component.get_name(),
            "class": component.get_class().get_name(),
            "path": component.get_path_name(),
            "tags": [str(tag) for tag in getattr(component, "component_tags", [])],
        }
        row['native_access']={'lookup':{'path':'unreal.find_object','args':[None,row['path']]}}
        try:
            row['native_identity_hash']=str(hash(component))
        except TypeError:
            pass
        try:
            import unreal
            if isinstance(component, getattr(unreal, "LightComponentBase", ())):
                try:
                    intensity = float(component.get_editor_property("intensity"))
                    visible, active = bool(component.is_visible()), bool(component.is_active())
                    row["light"] = {"intensity":intensity, "visible":visible, "active":active,
                                    "inactive":not active, "disabled_or_dark":not visible or intensity <= 0}
                except Exception as exc:
                    row["light_inspection_error"] = str(exc)[:200]
            if isinstance(component, unreal.PrimitiveComponent):
                visibility = component.get_collision_response_to_channel(unreal.CollisionChannel.ECC_VISIBILITY)
                camera = component.get_collision_response_to_channel(unreal.CollisionChannel.ECC_CAMERA)
                row['collision']={
                    'enabled':str(component.get_collision_enabled()),
                    'profile':str(component.get_collision_profile_name()),
                    'visibility_response':str(visibility),
                    'camera_response':str(camera),
                    'blocks_visibility_trace':visibility == unreal.CollisionResponseType.ECR_BLOCK,
                    'blocks_camera_trace':camera == unreal.CollisionResponseType.ECR_BLOCK}
        except (AttributeError, RuntimeError, TypeError) as exc:
            row['collision_inspection_error']=str(exc)[:200]
        return row
    except Exception as exc:
        return {"error": str(exc)}


def _actor_summary(unreal, actor):
    components = []
    component_count = None
    component_error = None
    try:
        native_components = actor.get_components_by_class(unreal.ActorComponent)
        component_count = len(native_components)
        components = [_component_summary(c) for c in native_components[:64]]
    except Exception as exc:
        component_error = str(exc)[:200]

    try:
        bounds_origin, bounds_extent = actor.get_actor_bounds(False)
        bounds = {
            "origin": [bounds_origin.x, bounds_origin.y, bounds_origin.z],
            "extent": [bounds_extent.x, bounds_extent.y, bounds_extent.z],
        }
    except Exception:
        bounds = {}

    result = {
        "name": actor.get_name(),
        "label": actor.get_actor_label(),
        "class": actor.get_class().get_name(),
        "path": actor.get_path_name(),
        "tags": [str(tag) for tag in getattr(actor, "tags", [])],
        "folder_path": str(actor.get_folder_path()) if hasattr(actor, "get_folder_path") else "",
        "hidden": bool(actor.is_hidden_ed()) if hasattr(actor, "is_hidden_ed") else False,
        "components": components,
        'component_count':component_count, 'components_complete':component_count is not None and component_count <= 64,
        **({'component_inspection_error':component_error} if component_error else {}),
        "bounds": bounds,
    }
    result['native_access']={'lookup':{'path':'unreal.find_object','args':[None,result['path']]}}
    try:
        result['actor_guid']=actor.get_editor_property('actor_guid').export_text()
    except (AttributeError, RuntimeError, TypeError):
        pass
    return result


def _level_inventory(unreal, world, actors, complete):
    """Summarize the observed editor world. Never load a referenced package."""
    folders, by_name, by_label = {}, {}, {}
    incomplete = []
    streaming = []
    streaming_complete = False
    try:
        if world is None:
            raise RuntimeError("No current editor world")
        for level in unreal.ObjectIterator(unreal.LevelStreaming):
            if level.get_outer() != world:
                continue
            streaming.append({"package": str(level.get_world_asset_package_f_name()),
                              "loaded": bool(level.is_level_loaded()),
                              "visible": bool(level.is_level_visible()),
                              "pending": bool(level.is_streaming_state_pending())})
        streaming_complete = True
    except Exception as exc:
        incomplete.append("Streaming inspection failed: " + str(exc)[:200])
    for actor in actors:
        folder = actor["folder_path"]
        group = folders.setdefault(folder, {"actors": 0, "lights": [], "duplicate_names": [], "duplicate_labels": []})
        group["actors"] += 1
        for key, lookup in (("name", by_name), ("label", by_label)):
            lookup.setdefault(actor[key].casefold(), []).append(actor)
        if not actor["components_complete"]:
            incomplete.append(actor["path"])
        for c in actor["components"]:
            if c.get("error") or c.get("light_inspection_error"):
                incomplete.append(c.get("path", actor["path"]))
            if "light" in c:
                group["lights"].append({"actor":actor["path"], "component":c["path"],
                                        "hidden_in_editor": actor["hidden"], **c["light"]})
    for key, lookup in (("name", by_name), ("label", by_label)):
        for matches in lookup.values():
            if len(matches) > 1:
                for actor in matches:
                    folders[actor["folder_path"]]["duplicate_" + key + "s"].append(
                        {key:actor[key], "path":actor["path"], "count":len(matches)})
    return {"folders":folders, "streaming_levels":streaming,
            "streaming_scope":"Current world's LevelStreaming objects only, excluding World Partition cells and unloaded external maps.",
            "streaming_complete":streaming_complete, "inventory_complete":bool(complete and not incomplete),
            "inspection_gaps":incomplete[:32], "inspection_gap_count":len(incomplete)}


def scan_loaded_level(include_components=True, max_actors=2000):
    """Return JSON-serializable facts about the currently loaded editor level."""
    import unreal

    editor_subsystem = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
    world = editor_subsystem.get_editor_world() if editor_subsystem else None
    level_name = world.get_name() if world else ""
    level_path = world.get_outer().get_path_name() if world and world.get_outer() else ""

    actors = []
    class_counts = {}
    component_class_counts = {}
    selected = []

    actor_error = None
    try:
        subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem) if hasattr(unreal, "EditorActorSubsystem") else None
        all_actors = (subsystem or unreal.EditorLevelLibrary).get_all_level_actors()
    except Exception as exc:
        all_actors = []
        actor_error = str(exc)[:200] or "Actor enumeration failed"

    for actor in all_actors[: int(max_actors or 2000)]:
        item = _actor_summary(unreal, actor) if include_components else {
            "name": actor.get_name(),
            "label": actor.get_actor_label(),
            "class": actor.get_class().get_name(),
            "path": actor.get_path_name(),
            "tags": [str(tag) for tag in getattr(actor, "tags", [])],
        }
        actors.append(item)
        class_counts[item["class"]] = class_counts.get(item["class"], 0) + 1
        for component in item.get("components", []):
            cclass = component.get("class")
            if cclass:
                component_class_counts[cclass] = component_class_counts.get(cclass, 0) + 1

    try:
        selected = [actor.get_path_name() for actor in unreal.EditorLevelLibrary.get_selected_level_actors()]
    except Exception:
        selected = []

    result = {
        "current_level": level_path,
        "level_name": level_name,
        "actor_count": len(all_actors),
        "returned_actor_count": len(actors),
        "selected_actors": selected,
        "class_counts": class_counts,
        "component_class_counts": component_class_counts,
        "actors": actors,
        "warnings": [],
    }
    if actor_error:
        result["warnings"].append(actor_error)
    if include_components:
        result.update(_level_inventory(unreal, world, actors, not actor_error and len(actors) == len(all_actors)))
        if not result["inventory_complete"]:
            result["warnings"].append("Incomplete inventory. Do not infer absence from this scan.")
    if len(all_actors) > len(actors):
        result["warnings"].append(f"Actor list truncated at {len(actors)} of {len(all_actors)}.")
    return json.dumps(result, indent=2, default=str)


def _all_level_actors(unreal):
    try:
        subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        if subsystem and hasattr(subsystem, "get_all_level_actors"):
            return list(subsystem.get_all_level_actors() or [])
    except Exception:
        pass
    try:
        return list(unreal.EditorLevelLibrary.get_all_level_actors() or [])
    except Exception:
        return []


def resolve_actor(query="selected", allow_asset_lookup=True):
    """Resolve a name/label/path/tag/Blueprint or mesh asset name to level actors."""
    import json
    import unreal

    text = str(query or "selected").strip()
    q = text.lower()
    result = {"query": text, "matches": [], "warnings": []}

    def actor_handle(actor, source=""):
        try:
            handle = {**_actor_summary(unreal, actor), 'source':source}
            # A mesh pivot need not be the bounds center. Report the measured
            # transform on targeted reads only, keeping full level scans cheap.
            try:
                position, scale = actor.get_actor_location(), actor.get_actor_scale3d()
                handle["location"] = [position.x, position.y, position.z]
                handle["scale"] = [scale.x, scale.y, scale.z]
            except (AttributeError, RuntimeError, TypeError) as exc:
                handle["transform_inspection_error"] = str(exc)[:200]
            return handle
        except Exception as exc:
            return {"error": str(exc), "source": source}

    if q in {"", "selected", "selection", "current", "same", "that", "it"}:
        try:
            subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
            actors = list(subsystem.get_selected_level_actors() or []) if subsystem else []
        except Exception:
            actors = list(unreal.EditorLevelLibrary.get_selected_level_actors() or [])
        result["matches"] = [actor_handle(a, "selected") for a in actors]
        return json.dumps(result, indent=2, default=str)

    actors = _all_level_actors(unreal)
    scored = []
    for actor in actors:
        try:
            hay = " ".join(
                [
                    actor.get_name(),
                    actor.get_actor_label(),
                    actor.get_path_name(),
                    actor.get_class().get_name(),
                    " ".join(str(t) for t in getattr(actor, "tags", [])),
                ]
            ).lower()
            score = 0
            if q in {actor.get_name().lower(), actor.get_actor_label().lower(), actor.get_path_name().lower()}:
                score += 100
            if q in hay:
                score += 25
            if q.replace("_", "") in hay.replace("_", ""):
                score += 10
            if score:
                scored.append((score, actor))
        except Exception:
            pass

    if allow_asset_lookup and not scored:
        try:
            from unreal_tools.assets import find_asset_path_by_name
            asset_path = find_asset_path_by_name(text)
            asset = unreal.EditorAssetLibrary.load_asset(asset_path) if asset_path else None
        except Exception:
            asset = None
        if asset:
            for actor in actors:
                try:
                    generated = asset.generated_class() if hasattr(asset, "generated_class") else None
                    if generated and actor.get_class().is_child_of(generated):
                        scored.append((90, actor))
                        continue
                except Exception:
                    pass
                try:
                    asset_pkg = asset.get_path_name().split(".", 1)[0].lower()
                    for comp in actor.get_components_by_class(unreal.ActorComponent) or []:
                        for prop in ("skeletal_mesh", "static_mesh", "mesh", "animation", "niagara_system"):
                            try:
                                value = comp.get_editor_property(prop)
                                if value and hasattr(value, "get_path_name") and value.get_path_name().split(".", 1)[0].lower() == asset_pkg:
                                    scored.append((80, actor))
                                    raise StopIteration
                            except StopIteration:
                                raise
                            except Exception:
                                pass
                except StopIteration:
                    pass
                except Exception:
                    pass

    scored.sort(key=lambda item: item[0], reverse=True)
    seen = set()
    for score, actor in scored[:20]:
        handle = actor_handle(actor, "level_resolver")
        if handle.get("path") in seen:
            continue
        seen.add(handle.get("path"))
        handle["score"] = score
        result["matches"].append(handle)
    return json.dumps(result, indent=2, default=str)


def inspect_actor(query='selected'):
    """Inspect current level actors only; never search/load project assets."""
    import os
    import unreal
    result = json.loads(resolve_actor(query, allow_asset_lookup=False))
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    result.update(ok=True, read_only=True, world_identity={'pid':os.getpid(), 'path':world.get_path_name() if world else None},
                  selected_actor_paths=[a.get_path_name() for a in unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_selected_level_actors()])
    return result


def select_actors_by_query(query):
    """Resolve actor query/queries to real Actor objects and select them in-editor."""
    import json
    import unreal

    queries = query if isinstance(query, list) else [query]
    all_actors = _all_level_actors(unreal)
    path_to_actor = {a.get_path_name(): a for a in all_actors if hasattr(a, "get_path_name")}
    selected = []
    resolved = []
    for item in queries:
        data = json.loads(resolve_actor(item))
        if not data.get("matches"):
            continue
        handle = data["matches"][0]
        actor = path_to_actor.get(handle.get("path"))
        if actor and actor not in selected:
            selected.append(actor)
            resolved.append(handle)
    subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    if subsystem:
        subsystem.set_selected_level_actors(selected)
    else:
        unreal.EditorLevelLibrary.set_selected_level_actors(selected)
    return json.dumps({"ok": True, "selected_count": len(selected), "selected_actors": resolved}, indent=2, default=str)


def get_selected_actors():
    import unreal

    try:
        subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        actors = list(subsystem.get_selected_level_actors() or []) if subsystem else []
    except Exception:
        actors = list(unreal.EditorLevelLibrary.get_selected_level_actors() or [])
    return json.dumps({
        "ok": True,
        "selected_actors": [_actor_summary(unreal, actor) for actor in actors],
        "count": len(actors),
    }, indent=2, default=str)


def place_player_pawn(map_path, blueprint_path, label, location):
    """Place one existing pawn for local player zero in the explicitly loaded map."""
    import math
    import unreal

    if (not re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+", map_path)
            or not re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+", blueprint_path)
            or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_ -]{0,63}", label)
            or len(location) != 3 or not all(type(value) in (int, float)
                and math.isfinite(value) and abs(value) <= 1e7 for value in location)):
        raise ValueError("Use exact /Game/ package names, a unique label and finite coordinates.")
    from unreal_tools.runtime import _level_editor

    editor = _level_editor(unreal)
    world = _editor_world(unreal)
    if not world or world.get_outermost().get_path_name() != map_path or editor.is_in_play_in_editor():
        raise RuntimeError("Load the exact destination map and stop Play in Editor before placing a player.")
    actor_subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    player_zero = unreal.AutoReceiveInput.PLAYER0
    for actor in actor_subsystem.get_all_level_actors():
        if actor.get_actor_label().casefold() == label.casefold():
            raise ValueError("The player label is already in use; inspect the existing actor before retrying.")
        if isinstance(actor, unreal.Pawn) and actor.get_editor_property("auto_possess_player") == player_zero:
            raise ValueError("A placed pawn already auto-possesses player zero in this level.")
    asset = unreal.EditorAssetLibrary.load_asset(blueprint_path)
    pawn_class = asset.generated_class() if isinstance(asset, unreal.Blueprint) else None
    if not pawn_class or not isinstance(unreal.get_default_object(pawn_class), unreal.Pawn):
        raise ValueError("The Blueprint must have a compiled Pawn or Character class.")
    with unreal.ScopedEditorTransaction("Place local player pawn"):
        actor = actor_subsystem.spawn_actor_from_class(pawn_class, unreal.Vector(*map(float, location)))
        if not actor:
            raise RuntimeError("Unreal could not place the requested Pawn Blueprint.")
        try:
            actor.set_actor_label(label)
            actor.set_editor_property("auto_possess_player", player_zero)
            if actor.get_editor_property("auto_possess_player") != player_zero:
                raise RuntimeError("Unreal did not retain player-zero auto-possession.")
        except Exception:
            actor_subsystem.destroy_actor(actor)
            raise
    persistence = _save_editor_level(unreal, map_path)
    return {**persistence, "actor_path": actor.get_path_name(), "label": label,
            "map_path": map_path, "blueprint_path": blueprint_path}


def create_validation_map(map_path="/Game/Developers/AI_Validation/Disposable_TestMap", spawn_actors=None, test_steps=None, save=True, create_only=False):
    """Create/open a disposable validation map and return editor readback evidence."""
    import unreal

    spawn_actors = list(spawn_actors or [])
    test_steps = list(test_steps or [])
    normalized = str(map_path or "/Game/Developers/AI_Validation/Disposable_TestMap").split(".", 1)[0]
    if create_only and not re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+", normalized):
        return json.dumps({"ok": False, "map_path": normalized, "error": "Choose a new package path under /Game."})
    if create_only and unreal.EditorAssetLibrary.does_asset_exist(normalized):
        return json.dumps({"ok": False, "map_path": normalized, "error": "The isolated destination already exists."})
    warnings = []
    created_or_loaded = False
    try:
        if unreal.EditorAssetLibrary.does_asset_exist(normalized):
            loaded = unreal.EditorLevelLibrary.load_level(normalized)
            created_or_loaded = bool(loaded)
        elif hasattr(unreal.EditorLevelLibrary, "new_level"):
            created_or_loaded = bool(unreal.EditorLevelLibrary.new_level(normalized))
        else:
            return json.dumps(
                {
                    "ok": False,
                    "status": "level_creation_api_unavailable",
                    "map_path": normalized,
                    "required_api": "EditorLevelLibrary.new_level",
                },
                indent=2,
            )
    except Exception as exc:
        return json.dumps({"ok": False, "status": "map_create_or_load_failed", "map_path": normalized, "error": str(exc)}, indent=2)
    world = _editor_world(unreal) if created_or_loaded else None
    if not world or world.get_outermost().get_path_name() != normalized:
        return json.dumps({"ok": False, "status": "map_create_or_load_failed", "map_path": normalized,
                           "error": "Unreal did not load the requested level; no actors were spawned."})

    spawned = []
    created_actors = []
    for actor_spec in spawn_actors:
        if isinstance(actor_spec, str):
            actor_spec = {"class_path": actor_spec}
        class_path = str(actor_spec.get("class_path") or actor_spec.get("class") or "")
        location = actor_spec.get("location") or [0.0, 0.0, 0.0]
        if not class_path:
            continue
        try:
            cls = unreal.load_class(None, class_path)
            if not cls:
                warnings.append(f"actor class not found: {class_path}")
                continue
            actor = unreal.EditorLevelLibrary.spawn_actor_from_class(
                cls,
                unreal.Vector(float(location[0]), float(location[1]), float(location[2])),
            )
            if actor:
                created_actors.append(actor)
                if actor_spec.get("label"):
                    actor.set_actor_label(str(actor_spec["label"]))
                if actor_spec.get("scale"):
                    actor.set_actor_scale3d(unreal.Vector(*(float(value) for value in actor_spec["scale"])))
                if actor_spec.get("mesh_path"):
                    mesh = unreal.EditorAssetLibrary.load_asset(str(actor_spec["mesh_path"]))
                    component = actor.get_component_by_class(unreal.StaticMeshComponent)
                    if not mesh or not isinstance(mesh, unreal.StaticMesh) or not component:
                        raise ValueError("mesh_path must resolve to a StaticMesh and the actor must have a StaticMeshComponent")
                    component.set_static_mesh(mesh)
                    if component.get_editor_property("static_mesh") != mesh:
                        raise RuntimeError("Static Mesh assignment did not read back")
                spawned.append(actor.get_path_name())
            elif create_only:
                warnings.append(f"actor was not spawned: {class_path}")
        except Exception as exc:
            warnings.append(f"spawn failed for {class_path}: {exc}")
    if not created_or_loaded or warnings or len(spawned) != len(spawn_actors):
        for actor in reversed(created_actors):
            unreal.EditorLevelLibrary.destroy_actor(actor)
        return json.dumps({"ok": False, "map_path": normalized, "warnings": warnings,
                           "error": "The isolated map failed actor verification. Newly spawned actors were removed."})
    saved = False
    if save:
        try:
            persistence = _save_editor_level(unreal, normalized)
            saved = persistence["saved"]
            if not saved and create_only and not spawned:
                # Some Unreal versions create an already-saved empty map and
                # report false when asked to save again with nothing dirty.
                from pathlib import Path
                content = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir()))
                saved = (persistence.get("world_path", "").split(".", 1)[0] == normalized
                         and persistence.get("is_dirty") is not True
                         and (content / (normalized.removeprefix("/Game/") + ".umap")).is_file())
            if not saved:
                warnings.append(persistence.get("error") or "Unreal did not confirm the map save.")
        except Exception as exc:
            warnings.append(f"save_current_level warning: {exc}")
    return json.dumps(
        {
            "ok": bool(created_or_loaded and (not save or saved)),
            "status": "level_save_failed" if save and not saved else "validation_map_ready",
            "map_path": normalized,
            **({"error": "Unreal did not confirm the level was saved. Do not treat in-memory actors as persisted."}
               if save and not saved else {}),
            "spawned_actors": spawned,
            "test_steps": test_steps,
            "saved": saved,
            "warnings": warnings,
        },
        indent=2,
        default=str,
    )


def delete_actor(actor_query, dry_run=False):
    import unreal

    from unreal_tools.change_inspection import _exact_actor

    if not isinstance(actor_query, str) or type(dry_run) is not bool:
        raise ValueError("Supply a named actor and a boolean dry_run flag.")
    query = actor_query.strip()
    if query.casefold() in {"", "selected", "selection", "current", "same", "that", "it"}:
        return json.dumps({"ok": False, "error": "Use an exact actor label, name or path.", "actor_query": query})
    from unreal_tools.runtime import _level_editor

    editor = _level_editor(unreal)
    subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    world = _editor_world(unreal)

    def inventory():
        if not world or not subsystem or not editor or editor.is_in_play_in_editor() or _editor_world(unreal) != world:
            raise ValueError("The active Unreal editor world could not be confirmed")
        actors = list(subsystem.get_all_level_actors())
        indexed = {actor.get_path_name(): actor for actor in actors}
        if len(actors) != len(indexed):
            raise ValueError("The loaded actor list contains ambiguous object paths")
        return indexed

    # Never use the discovery resolver here. It ranks substrings, tags and
    # template matches and truncates the results before disambiguation.
    attempted = False
    try:
        before = inventory()
        actor = _exact_actor(before.values(), query)
        target_path = actor.get_path_name()
        guid = actor.get_editor_property("actor_guid").export_text()
        if not target_path or not guid:
            raise ValueError("Actor identity unavailable")
        if not dry_run:
            current = inventory()
            if (before != current or _exact_actor(current.values(), query) != actor
                    or actor.get_editor_property("actor_guid").export_text() != guid):
                raise ValueError("The target actor or loaded scene changed before deletion")
            attempted = True
            if subsystem.destroy_actor(actor) is not True:
                raise ValueError("Unreal did not confirm actor deletion")
            del before[target_path]
            if inventory() != before:
                raise ValueError("Unexpected loaded actors after deletion")
    except (AttributeError, KeyError, TypeError, ValueError, RuntimeError) as exc:
        return json.dumps({"ok": False, "actor_query": query, "error": str(exc),
                           "status": "outcome_unknown" if attempted else "rejected"})
    return json.dumps({"ok": True, "actor_query": query, "actor_path": target_path,
                       "deleted": not dry_run, "dry_run": dry_run}, indent=2)


def place_mesh_actors(mesh, actors, scale=(1, 1, 1), folder=""):
    """Create exact named placements in the loaded level and read them back."""
    import math
    import unreal

    def vector(values):
        if (not isinstance(values, (list, tuple)) or len(values) != 3
                or not all(type(v) in (int, float) and math.isfinite(v) for v in values)):
            raise ValueError("Expected three finite coordinates")
        return unreal.Vector(*values)

    if not isinstance(actors, list) or not 1 <= len(actors) <= 512:
        raise ValueError("Provide between 1 and 512 labeled placements")
    if not isinstance(mesh, str) or not isinstance(folder, str):
        raise ValueError("Mesh and folder must be strings")
    primitives = {s.lower(): "/Engine/BasicShapes/" + s for s in ("Cube", "Sphere", "Cylinder", "Cone", "Plane")}
    path = primitives.get(mesh.lower(), mesh)
    if not path.startswith("/") or "\\" in path or ".." in path:
        raise ValueError("Use a mounted mesh path or a supported primitive")
    asset = unreal.load_asset(path)
    if not isinstance(asset, unreal.StaticMesh):
        raise ValueError("Static mesh could not be loaded: " + path)
    if folder and any(part in ("", ".", "..") for part in folder.split("/")):
        raise ValueError("Invalid Outliner folder")
    expected_scale = vector(scale)
    subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    existing = {}
    for actor in subsystem.get_all_level_actors():
        existing.setdefault(actor.get_actor_label().casefold(), []).append(actor)

    def matches(actor, label, location):
        actual_folder = str(actor.get_folder_path())
        return (isinstance(actor, unreal.StaticMeshActor) and actor.get_actor_label() == label
                and actor.static_mesh_component.static_mesh == asset
                and actual_folder == (folder or "None")
                and all(abs(getattr(actual, axis) - getattr(expected, axis)) < .001
                        for actual, expected in ((actor.get_actor_location(), location),
                                                 (actor.get_actor_scale3d(), expected_scale))
                        for axis in ("x", "y", "z")))

    placements = []
    labels = set()
    for spec in actors:
        if not isinstance(spec, dict) or set(spec) != {"label", "location"}:
            raise ValueError("Each placement needs a label and location")
        label = spec["label"]
        if not isinstance(label, str) or not label.strip() or label != label.strip() or label.casefold() in labels:
            raise ValueError("Provide distinct, non-empty actor labels")
        labels.add(label.casefold())
        location = vector(spec["location"])
        found = existing.get(label.casefold(), [])
        if found and (len(found) != 1 or not matches(found[0], label, location)):
            raise ValueError("Existing actor conflicts with requested placement: " + label)
        placements.append((label, location, found[0] if found else None))

    created, receipts = [], []
    with unreal.ScopedEditorTransaction("Place static mesh actors"):
        try:
            for label, location, actor in placements:
                if actor is None:
                    actor = subsystem.spawn_actor_from_object(asset, location)
                    if actor is None:
                        raise RuntimeError("Could not place " + label)
                    created.append(actor)
                    actor.set_actor_label(label)
                    actor.set_actor_scale3d(expected_scale)
                    if folder:
                        actor.set_folder_path(folder)
                if not matches(actor, label, location):
                    raise RuntimeError("Placement readback failed: " + label)
                center, extent = actor.get_actor_bounds(False)
                receipts.append({"label": actor.get_actor_label(), "path": actor.get_path_name(),
                                 "folder": str(actor.get_folder_path()),
                                 "location": list(actor.get_actor_location().to_tuple()),
                                 "scale": list(actor.get_actor_scale3d().to_tuple()),
                                 "bounds_center": list(center.to_tuple()),
                                 "bounds_extent": list(extent.to_tuple())})
        except Exception:
            for actor in reversed(created):
                subsystem.destroy_actor(actor)
            raise
    return json.dumps({"ok": True, "actors": receipts, "created": len(created)})


def organize_actors(actor_specs, save=True):
    """
        Organizes existing actors with labels, Outliner folders, tags, and visibility.

    :param actor_specs: actor queries and requested organization properties
    :param save: whether to save the current level
    :return: JSON mutation and exact actor readback receipt
    """
    import unreal

    specs = list(actor_specs or [])
    if not specs:
        raise ValueError("At least one actor organization specification is required")
    actors_by_path = {
        actor.get_path_name(): actor
        for actor in _all_level_actors(unreal)
        if actor is not None
    }
    resolved = []
    targeted_paths = set()
    for index, raw_spec in enumerate(specs):
        if not isinstance(raw_spec, dict):
            raise ValueError("Actor organization specifications must be objects")
        query = str(raw_spec.get("query") or raw_spec.get("actor") or "").strip()
        if not query:
            raise ValueError(f"Actor organization specification {index} requires query")
        if not {"folder", "folder_path", "label", "add_tags", "remove_tags", "hidden"}.intersection(raw_spec):
            raise ValueError(f"Actor organization specification {index} requires an edit")
        label = str(raw_spec.get("label") or "").strip()
        if "label" in raw_spec and not label:
            raise ValueError("Actor labels cannot be blank")
        matches = json.loads(resolve_actor(query, allow_asset_lookup=False)).get("matches") or []
        if not matches:
            raise ValueError("Actor query did not resolve: " + query)
        exact_matches = [
            match for match in matches
            if query.casefold() in {
                str(match.get("name") or "").casefold(),
                str(match.get("label") or "").casefold(),
                str(match.get("path") or "").casefold(),
            }
        ]
        # The resolver also returns substring matches for discovery. Only an
        # exact identity or the explicitly requested selection can be edited.
        chosen_matches = exact_matches or [match for match in matches if match.get("source") == "selected"]
        if not chosen_matches:
            raise ValueError("No exact actor match for query: " + query)
        if len(chosen_matches) != 1:
            labels = ", ".join(str(match.get("label") or match.get("name")) for match in chosen_matches[:5])
            raise ValueError(f"Actor query is ambiguous: {query} ({labels})")
        actor_path = str(chosen_matches[0].get("path") or "")
        actor = actors_by_path.get(actor_path)
        if actor is None:
            raise ValueError("Resolved actor object is unavailable: " + actor_path)
        if actor_path in targeted_paths:
            raise ValueError("Actor is targeted more than once: " + actor_path)
        targeted_paths.add(actor_path)
        folder = str(raw_spec.get("folder") or raw_spec.get("folder_path") or "").strip()
        add_tags = [str(value).strip() for value in list(raw_spec.get("add_tags") or []) if str(value).strip()]
        remove_tags = {str(value).strip().casefold() for value in list(raw_spec.get("remove_tags") or []) if str(value).strip()}
        resolved.append({
            "query": query,
            "actor": actor,
            "actor_path": actor_path,
            "folder": folder,
            "set_folder": "folder" in raw_spec or "folder_path" in raw_spec,
            "label": label,
            "set_label": "label" in raw_spec,
            "add_tags": add_tags,
            "remove_tags": remove_tags,
            "hidden": bool(raw_spec.get("hidden")) if "hidden" in raw_spec else None,
        })

    receipts = []
    with unreal.ScopedEditorTransaction("Tech Connector: Organize Level Actors"):
        for item in resolved:
            actor = item["actor"]
            actor.modify()
            if item["set_label"]:
                actor.set_actor_label(item["label"], True)
            if item["set_folder"]:
                actor.set_folder_path(unreal.Name(item["folder"]))
            if item["add_tags"] or item["remove_tags"]:
                current_tags = [str(value) for value in actor.get_editor_property("tags") or []]
                next_tags = [value for value in current_tags if value.casefold() not in item["remove_tags"]]
                existing_folded = {value.casefold() for value in next_tags}
                for value in item["add_tags"]:
                    if value.casefold() not in existing_folded:
                        next_tags.append(value)
                        existing_folded.add(value.casefold())
                actor.set_editor_property("tags", [unreal.Name(value) for value in next_tags])
                item["expected_tags"] = next_tags
            if item["hidden"] is not None:
                actor.set_is_temporarily_hidden_in_editor(item["hidden"])

    # Read all actors after the last edit, before persisting partial changes.
    mismatches = []
    for item in resolved:
        actor = item["actor"]
        receipt = {
            "query": item["query"],
            "actor_path": item["actor_path"],
            "label": str(actor.get_actor_label()),
            "folder_path": str(actor.get_folder_path()),
            "tags": [str(value) for value in list(actor.get_editor_property("tags") or [])],
            "hidden": bool(actor.is_hidden_ed()),
        }
        receipts.append(receipt)
        expected = {}
        if item["set_label"]:
            expected["label"] = item["label"]
        if item["set_folder"]:
            expected["folder_path"] = item["folder"] or "None"
        if item["hidden"] is not None:
            expected["hidden"] = item["hidden"]
        if "expected_tags" in item:
            expected["tags"] = item["expected_tags"]
        for field, value in expected.items():
            actual = receipt[field]
            if field == "tags" and [tag.casefold() for tag in actual] == [tag.casefold() for tag in value]:
                continue
            if actual != value:
                mismatches.append({"actor_path": item["actor_path"], "field": field,
                                   "expected": value, "actual": actual})

    result = {"actor_count": len(receipts), "actors": receipts, "saved": False}
    if mismatches:
        return json.dumps({
            **result, "ok": False, "status": "actor_readback_failed", "mismatches": mismatches,
            "error": "Actor edits did not read back. Inspect the partial changes before retrying.",
        }, indent=2, default=str)
    if save and not unreal.EditorLoadingAndSavingUtils.save_current_level():
        return json.dumps({
            **result, "ok": False, "status": "level_save_failed",
            "error": "The actors were organized in memory but Unreal did not confirm the level save.",
        }, indent=2, default=str)
    return json.dumps({
        **result, "ok": True, "saved": bool(save),
        "status": "actors_organized_and_level_saved" if save else "actors_organized",
    }, indent=2, default=str)
