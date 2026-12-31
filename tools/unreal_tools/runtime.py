"""PIE lifecycle, public-input injection, and runtime observation helpers."""

from __future__ import annotations

import json
import re
import sys

from unreal_tools.assets import load_asset, load_blueprint_class


def _is_commandlet(unreal):
    """Read the engine launch mode before calling anything in LevelEditor."""
    command_line = getattr(getattr(unreal, "SystemLibrary", None), "get_command_line", None)
    # Embedded Python's sys.argv may contain just the script path. Prefer the
    # original Unreal command line, keeping quoted switch values together.
    if callable(command_line):
        arguments = re.findall(r'(?:[^"\s]|"[^"]*")+', command_line())
    else:
        arguments = sys.argv
    for raw in arguments:
        token = raw.strip('"').casefold()
        if token.startswith(("-run=", "/run=")):
            return True
        if token.endswith("commandlet") and token.isidentifier():
            return True
    return False


def _require_play_support(unreal):
    # A commandlet can expose LevelEditorSubsystem without an editor instance.
    # Even is_in_play_in_editor() then dereferences a null native editor.
    if _is_commandlet(unreal):
        raise RuntimeError(
            "Play in Editor (PIE) is unavailable in an Unreal commandlet. "
            "Connect to a running Unreal Editor session for play and level-state operations."
        )


def _level_editor(unreal):
    _require_play_support(unreal)
    subsystem = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    if not subsystem:
        raise RuntimeError("LevelEditorSubsystem is unavailable")
    return subsystem


def _bridge_library(unreal):
    _require_play_support(unreal)
    library = getattr(unreal, "AIStudioBridgeLibrary", None)
    if not library:
        raise RuntimeError("AIStudioBridgeLibrary is unavailable; install and compile AIStudioBridge")
    return library


def _blueprint_class(unreal, asset_path):
    value = load_blueprint_class(unreal, asset_path)
    if not value:
        raise ValueError(f"Blueprint class could not be loaded: {asset_path}")
    return value


def _key(unreal, key_name):
    value = unreal.Key()
    value.set_editor_property("key_name", str(key_name or "").strip())
    if not value.export_text():
        raise ValueError(f"Unreal did not recognize input key: {key_name}")
    return value


def _json_result(value):
    parsed = json.loads(str(value or "{}"))
    if not isinstance(parsed, dict):
        raise RuntimeError("AIStudioBridge returned a non-object JSON result")
    return parsed


def _asset_exists(unreal, asset_path):
    """Resolve newly created assets even before every registry view has refreshed."""

    value = str(asset_path or "").strip()
    if not value:
        return False
    try:
        if unreal.EditorAssetLibrary.does_asset_exist(value):
            return True
    except Exception:
        pass
    return bool(load_asset(unreal, value))


def _find_pie_actor(unreal, actor_class):
    try:
        worlds = unreal.EditorLevelLibrary.get_pie_worlds(False) or []
    except Exception:
        worlds = []
    for world in worlds:
        actors = unreal.GameplayStatics.get_all_actors_of_class(world, actor_class) or []
        if actors:
            return actors[0]
    return None


def _controlled_pawn(controller):
    """Read actual possession through the binding exposed by the running editor."""
    if controller is None:
        return None
    for name in ("get_controlled_pawn", "get_pawn"):
        getter = getattr(controller, name, None)
        if callable(getter):
            return getter()
    raise RuntimeError("The editor's player controller does not expose a pawn query.")


def inspect_actor_state(actor_name, property_names=None, component_name=""):
    """Read an exact live PIE actor or component, without writing state."""
    import unreal

    actor_name = str(actor_name).strip()
    names = list(property_names or ())
    if (not actor_name or len(names) > 24 or
            any(not isinstance(name, str) or not name.isidentifier() for name in names)):
        raise ValueError("Use an exact actor name and at most 24 declared property names.")
    if not _level_editor(unreal).is_in_play_in_editor():
        raise RuntimeError("Start the target level in Play in Editor before inspecting gameplay.")
    editor = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
    world = editor.get_game_world() if editor else None
    if world is None or "/UEDPIE_" not in world.get_path_name():
        raise RuntimeError("Could not resolve the live PIE world.")
    matches = []
    for actor in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.Actor):
        if actor_name in (actor.get_name(), actor.get_actor_label()):
            matches.append(actor)
    if len(matches) != 1:
        raise ValueError(f"PIE actor {actor_name!r} resolved {len(matches)} matches. Use a unique exact name.")
    actor = matches[0]
    target = actor
    if component_name:
        components = [component for component in actor.get_components_by_class(unreal.ActorComponent)
                      if component.get_name() == component_name]
        if len(components) != 1:
            raise ValueError(f"PIE component {component_name!r} resolved {len(components)} matches.")
        target = components[0]
    observed = {}
    for name in names:
        try:
            value = target.get_editor_property(name)
        except (AttributeError, TypeError) as exc:
            raise ValueError(f"PIE property {name!r} is not readable on the requested object.") from exc
        if type(value) not in (str, bool, int, float) and value is not None:
            raise ValueError(f"PIE property {name!r} is not scalar; request a declared gameplay value.")
        observed[name] = value
    point = actor.get_actor_location()
    controller = unreal.GameplayStatics.get_player_controller(world, 0)
    pawn = _controlled_pawn(controller)
    view_target = controller.get_view_target() if controller else None
    return json.dumps({"ok": True, "world": world.get_path_name(), "actor": actor.get_path_name(),
                       "target": target.get_path_name(), "position": [point.x, point.y, point.z],
                       "possessed_by_local_player_zero": pawn == actor,
                       "is_local_player_zero_view_target": view_target == actor,
                       "properties": observed}, allow_nan=False)


def begin_pie(simulate=False):
    import unreal

    subsystem = _level_editor(unreal)
    before = bool(subsystem.is_in_play_in_editor())
    if not before:
        if simulate:
            subsystem.editor_play_simulate()
        else:
            subsystem.editor_request_begin_play()
    return json.dumps(
        {
            "ok": True,
            "requested": not before,
            "already_active": before,
            "simulate": bool(simulate),
            "active_immediately_after_request": bool(subsystem.is_in_play_in_editor()),
            "postconditions": {"pie_start_requested_or_already_active": True},
        },
        indent=2,
    )


def _play_state(unreal):
    """An unavailable subsystem or world inventory cannot prove that play stopped."""
    subsystem = _level_editor(unreal)
    active = subsystem.is_in_play_in_editor()
    if type(active) is not bool:
        raise RuntimeError("The editor did not report a play state.")

    def paths(include_dedicated):
        worlds = unreal.EditorLevelLibrary.get_pie_worlds(include_dedicated)
        if not isinstance(worlds, (list, tuple, getattr(unreal, "Array", list))):
            raise RuntimeError("Unreal did not return a PIE world inventory.")
        return [str(world.get_path_name()) for world in worlds]

    worlds = paths(False)
    inclusive = paths(True)
    if subsystem.is_in_play_in_editor() is not active:
        raise RuntimeError("Play state changed during inspection.")
    return active, worlds, inclusive


def pie_status():
    import unreal

    active, worlds, inclusive = _play_state(unreal)
    return json.dumps(
        {
            "ok": True,
            "active": active,
            "pie_worlds": worlds,
            "all_pie_worlds": inclusive,
            "postconditions": {"pie_state_observed": True},
        },
        indent=2,
    )


def end_pie():
    import unreal

    subsystem = _level_editor(unreal)
    before = subsystem.is_in_play_in_editor()
    if type(before) is not bool:
        raise RuntimeError("Cannot request shutdown with unknown play state.")
    if before:
        subsystem.editor_request_end_play()
    return json.dumps(
        {
            "ok": True,
            "requested": before,
            "was_active": before,
            "postconditions": {"pie_end_requested_or_already_stopped": True},
        },
        indent=2,
    )


def inject_key(key_name, pressed=True):
    import unreal

    library = _bridge_library(unreal)
    if not hasattr(library, "inject_key_in_pie"):
        raise RuntimeError("Installed AIStudioBridge does not expose inject_key_in_pie")
    result = _json_result(library.inject_key_in_pie(_key(unreal, key_name), bool(pressed)))
    if not result.get("ok"):
        raise RuntimeError(str(result.get("error") or "PIE key injection failed"))
    return json.dumps(result, indent=2)


def inspect_character(
    character_blueprint_path,
    expected_anim_class_contains="",
    property_names=None,
):
    import unreal

    library = _bridge_library(unreal)
    character_class = _blueprint_class(unreal, character_blueprint_path)
    result = _json_result(
        library.inspect_character_in_pie(
            character_class,
            str(expected_anim_class_contains or ""),
            [str(value) for value in property_names or []],
        )
    )
    if not result.get("ok"):
        raise RuntimeError(str(result.get("error") or "PIE character inspection failed"))
    actor = _find_pie_actor(unreal, character_class)
    montage = actor.get_current_montage() if actor else None
    result["active_montage"] = montage.get_path_name() if montage else ""
    result["runtime_actor_resolved"] = bool(actor)
    return json.dumps(result, indent=2)


def validate_character_montages(
    character_blueprint_path,
    montage_paths,
    expected_anim_class_contains="",
):
    import unreal

    library = _bridge_library(unreal)
    montages = []
    for path in montage_paths or []:
        asset = load_asset(unreal, path)
        if not asset:
            raise ValueError(f"Montage could not be loaded: {path}")
        montages.append(asset)
    result = _json_result(
        library.validate_character_montages_in_pie(
            _blueprint_class(unreal, character_blueprint_path),
            montages,
            str(expected_anim_class_contains or ""),
        )
    )
    if not result.get("ok"):
        raise RuntimeError(str(result.get("error") or "PIE montage validation failed"))
    return json.dumps(result, indent=2)


def pie_validate(target_assets=None, expected=None, start_pie=False):
    """Evaluate structured PIE preconditions without treating compile success as gameplay proof."""
    import unreal

    expected = dict(expected or {})
    target_assets = [str(value) for value in target_assets or []]
    subsystem = _level_editor(unreal)
    was_active = bool(subsystem.is_in_play_in_editor())
    if start_pie and not was_active:
        subsystem.editor_request_begin_play()
    active = bool(subsystem.is_in_play_in_editor())
    assets = {path: _asset_exists(unreal, path) for path in target_assets}
    assertions = {
        "pie_active": active,
        "target_assets_exist": bool(assets) and all(assets.values()),
    }
    evidence = {"assets": assets, "expected": expected}

    character_path = str(expected.get("character_blueprint_path") or "")
    if character_path and active:
        character = json.loads(
            inspect_character(
                character_path,
                str(expected.get("anim_class_contains") or ""),
                list((expected.get("properties") or {}).keys()),
            )
        )
        evidence["character"] = character
        assertions["runtime_character_resolved"] = bool(character.get("runtime_actor_resolved"))
        if expected.get("anim_class_contains"):
            assertions["anim_class_matches"] = bool(character.get("anim_class_matches"))
        observed_properties = dict(character.get("properties") or {})
        for name, required_value in dict(expected.get("properties") or {}).items():
            assertions[f"property:{name}"] = observed_properties.get(name) == required_value
    elif character_path:
        assertions["runtime_character_resolved"] = False

    if expected.get("active_montage"):
        observed = str((evidence.get("character") or {}).get("active_montage") or "")
        assertions["active_montage_matches"] = observed == str(expected["active_montage"])

    ok = bool(assertions) and all(assertions.values())
    return json.dumps(
        {
            "ok": ok,
            "operation": "runtime.pie_validate",
            "requested_pie_start": bool(start_pie and not was_active),
            "assertions": assertions,
            "evidence": evidence,
            "errors": [] if ok else [key for key, passed in assertions.items() if not passed],
            "parity_checks": {
                "PIE behavior": ok,
                "asset registry readback": bool(assertions.get("target_assets_exist")),
            },
        },
        indent=2,
    )


def multiplayer_pie_validate(
    target_assets=None,
    expected=None,
    client_count=2,
    start_pie=True,
):
    """Configure a multi-client PIE session and return structured launch/readback proof."""
    import unreal

    expected = dict(expected or {})
    requested_clients = max(2, int(client_count or 2))
    subsystem = _level_editor(unreal)
    settings_class = getattr(unreal, "LevelEditorPlaySettings", None)
    settings = unreal.get_default_object(settings_class) if settings_class else None
    configured = False
    settings_error = ""
    if settings:
        try:
            settings.set_editor_property("play_number_of_clients", requested_clients)
            configured = int(settings.get_editor_property("play_number_of_clients")) == requested_clients
            settings.save_config()
        except Exception as exc:
            settings_error = str(exc)

    was_active = bool(subsystem.is_in_play_in_editor())
    if start_pie and not was_active:
        subsystem.editor_request_begin_play()
    active = bool(subsystem.is_in_play_in_editor())
    try:
        worlds = [
            str(world.get_path_name())
            for world in unreal.EditorLevelLibrary.get_pie_worlds(False) or []
        ]
    except Exception:
        worlds = []
    assets = {
        str(path): bool(unreal.EditorAssetLibrary.does_asset_exist(str(path)))
        for path in target_assets or []
    }
    assertions = {
        "two_or_more_clients_configured": configured,
        "pie_start_requested_or_active": bool(active or (start_pie and not was_active)),
        "target_assets_exist": all(assets.values()) if assets else True,
    }
    if expected.get("minimum_pie_worlds") is not None:
        assertions["minimum_pie_worlds_observed"] = len(worlds) >= int(
            expected["minimum_pie_worlds"]
        )
    ok = all(assertions.values())
    return json.dumps(
        {
            "ok": ok,
            "operation": "runtime.multiplayer_pie_validate",
            "requested_clients": requested_clients,
            "configured": configured,
            "pie_active": active,
            "pie_worlds": worlds,
            "assets": assets,
            "expected": expected,
            "assertions": assertions,
            "errors": [
                *([settings_error] if settings_error else []),
                *[name for name, passed in assertions.items() if not passed],
            ],
        },
        indent=2,
    )
