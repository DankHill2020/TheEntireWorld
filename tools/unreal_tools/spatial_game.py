"""Create an editable Unreal arena and observe it through an active editor bridge."""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

from unreal_tools import level, runtime


_FOLDER = "/Game/TechConnector/SpatialGames"
_TINT_MATERIAL = "/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial"
_PLAYER_FIELDS = {
    "title": "game_title", "objective": "objective", "speed": "run_speed",
    "width": "arena_width", "length": "arena_length", "duration": "time_limit",
    "on_timeout": "clock_rule", "on_target": "target_rule", "target_score": "score_target",
    "restart": "restart_button",
}
_MARKER_FIELDS = {
    "name": "marker_name", "shape": "shape_name", "color": "color_name",
    "radius": "contact_radius", "effect": "effect", "activation": "activation", "points": "points",
}
_ENVIRONMENT_FIELDS = {"palette": "arena_palette", "border": "arena_border"}


def _destination(title):
    token = re.sub(r"[^A-Za-z0-9_]+", "_", title).strip("_")[:64]
    if not token:
        token = hashlib.sha256(title.encode("utf-8")).hexdigest()[:12]
    return f"{_FOLDER}/L_{token}"


def _point(unreal, coordinates, height):
    x, z = coordinates
    if not all(type(value) in (int, float) and math.isfinite(value) for value in (x, z)):
        raise ValueError("Positions require two finite coordinates.")
    return unreal.Vector(z * 100.0, x * 100.0, height)


def _metres(actor):
    location = actor.get_actor_location()
    return [round(location.y / 100.0, 10), round(location.x / 100.0, 10)]


def _map_file(unreal, package):
    prefix = "/Game/"
    if not re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+", package):
        raise ValueError("Expected a project-owned map package.")
    content = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir()))
    return (content / package[len(prefix):]).with_suffix(".umap")


def _preflight(unreal, package):
    editor = runtime._level_editor(unreal)
    if editor.is_in_play_in_editor() or unreal.EditorLevelLibrary.get_pie_worlds(True):
        raise RuntimeError("Stop play before creating a map.")
    if unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages():
        raise RuntimeError("Save the open level before switching maps.")
    path = _map_file(unreal, package)
    if (path.exists() or path.with_suffix(".uasset").exists()
            or unreal.EditorAssetLibrary.does_asset_exist(package)):
        raise FileExistsError(f"An asset already exists at {package}. No changes made.")
    for name in ("TCSpatialPawn", "TCSpatialMarker", "TCSpatialGameMode", "TCSpatialHUD"):
        if not getattr(unreal, name, None):
            raise RuntimeError(f"Enable and build the TCSpatialGame runtime plugin. Missing {name}.")
    # Stock engine meshes can use DefaultMaterial or WorldGridMaterial, neither
    # of which exposes the vector parameter the runtime uses to tint objects.
    material = unreal.EditorAssetLibrary.load_asset(_TINT_MATERIAL)
    if not material or "Color" not in map(str, unreal.MaterialEditingLibrary.get_vector_parameter_names(material)):
        raise RuntimeError("The engine's basic shape material does not expose Color.")
    return material


def _read_fields(actor, fields):
    return {key: actor.get_editor_property(field) for key, field in fields.items()}


def _spawn(actors, actor_type, label, location, rotation, fields=None, row=None):
    actor = actors.spawn_actor_from_class(actor_type, location, rotation)
    if not actor:
        raise RuntimeError(f"Could not place {label}.")
    actor.set_actor_label(label)
    for key, field in (fields or {}).items():
        actor.set_editor_property(field, row[key])
    return actor


def _arena(unreal, world):
    players = list(unreal.GameplayStatics.get_all_actors_of_class(world, unreal.TCSpatialPawn))
    if len(players) != 1:
        raise ValueError(f"Expected one spatial player, found {len(players)}.")
    player = players[0]
    objects = list(player.get_editor_property("markers"))
    placed = unreal.GameplayStatics.get_all_actors_of_class(world, unreal.TCSpatialMarker)
    if (len(objects) != len(placed) or any(not marker for marker in objects)
            or {item.get_path_name() for item in objects} != {item.get_path_name() for item in placed}):
        raise RuntimeError("The player has missing, duplicate or unbound marker references.")
    return player, objects


def _place_surfaces(unreal, actors, rows, material):
    for row in rows:
        x, height, z = row["position"]
        width, thickness, length = row["size"]
        surface = _spawn(actors, unreal.TCSpatialSurface, row["name"],
                         _point(unreal, (x, z), height * 100), unreal.Rotator())
        surface.set_editor_property("surface_name", row["name"])
        surface.set_editor_property("surface_color", unreal.LinearColor(*row["color"], 1.0))
        surface.get_editor_property("visual").set_material(0, material)
        surface.set_actor_scale3d(unreal.Vector(length, width, thickness))


def _inspect_surfaces(unreal, world, player, design, *, playing=False):
    """Compare the editable boxes or their actual PIE material colors against the shared layout."""
    from tech_connector.services.spatial_game_service import arena_surfaces

    if not hasattr(unreal, "TCSpatialSurface"):
        return 0  # Previous plugin versions only supported a plain static floor.
    style = _read_fields(player, _ENVIRONMENT_FIELDS)
    surfaces = unreal.GameplayStatics.get_all_actors_of_class(world, unreal.TCSpatialSurface)
    if not any(style.values()) and not surfaces:
        return 0
    if not all(style.values()):
        raise RuntimeError("Missing palette or border on the arena player.")
    design["environment"] = style
    rows = {row["name"]: row for row in arena_surfaces(design)}
    for surface in surfaces:
        name = surface.get_editor_property("surface_name")
        expected = rows.pop(name, None)
        if not expected:
            raise RuntimeError(f"Unexpected or duplicate arena surface {name!r}.")
        visual = surface.get_editor_property("visual")
        mesh = visual.get_editor_property("static_mesh")
        if not mesh or mesh.get_path_name() != "/Engine/BasicShapes/Cube.Cube":
            raise RuntimeError(f"{name} is missing the box mesh.")
        if visual.get_collision_enabled() != unreal.CollisionEnabled.NO_COLLISION:
            raise RuntimeError(f"{name} blocks the arena.")
        position = surface.get_actor_location()
        scale = surface.get_actor_scale3d()
        rotation = surface.get_actor_rotation()
        material = visual.get_material(0)
        if playing:
            if not isinstance(material, unreal.MaterialInstanceDynamic):
                raise RuntimeError(f"Missing live material on {name}.")
            color = material.get_vector_parameter_value("Color")
        else:
            if not material or material.get_path_name() != _TINT_MATERIAL:
                raise RuntimeError(f"Missing tint material on {name}.")
            color = surface.get_editor_property("surface_color")
        checks = (
            ("position", (position.y / 100, position.z / 100, position.x / 100), expected["position"]),
            ("size", (scale.y, scale.z, scale.x), expected["size"]),
            ("rotation", (rotation.pitch, rotation.yaw, rotation.roll), (0, 0, 0)),
            ("color", (color.r, color.g, color.b), expected["color"]),
        )
        for field, actual, wanted in checks:
            if not all(math.isclose(a, b, abs_tol=1e-5) for a, b in zip(actual, wanted)):
                raise RuntimeError(f"{name} {field} differs. Expected {wanted}, observed {actual}.")
    if rows:
        raise RuntimeError(f"Missing {len(rows)} arena surfaces, including {next(iter(rows))}.")
    return len(surfaces)


def _read_design(unreal, world):
    player, markers = _arena(unreal, world)
    for actor in (player, *markers):
        material = actor.get_editor_property("visual").get_material(0)
        if not material or material.get_path_name() != _TINT_MATERIAL:
            raise RuntimeError(f"Missing tint material on {actor.get_actor_label()}.")
    settings = world.get_world_settings()
    if settings.get_editor_property("default_game_mode") != unreal.TCSpatialGameMode.static_class():
        raise RuntimeError("The map's GameMode is not bound to the spatial runtime.")
    if player.get_editor_property("auto_possess_player") != unreal.AutoReceiveInput.PLAYER0:
        raise RuntimeError("The pawn is not bound to player zero.")
    design = _read_fields(player, _PLAYER_FIELDS)
    _inspect_surfaces(unreal, world, player, design)
    design["spawn"] = _metres(player)
    design["objects"] = []
    for marker in markers:
        item = _read_fields(marker, _MARKER_FIELDS)
        item["at"] = _metres(marker)
        mesh = marker.get_editor_property("visual").get_editor_property("static_mesh")
        if not mesh or mesh.get_name().casefold() != item["shape"]:
            raise RuntimeError(f"Marker geometry does not match {item['name']}.")
        design["objects"].append(item)
    return design


def inspect_game():
    """Read the current saved arena from live world settings, actor transforms and properties."""
    import unreal

    runtime._require_play_support(unreal)
    world = level._editor_world(unreal)
    package = world.get_outermost().get_path_name()
    design = _read_design(unreal, world)
    saved = _map_file(unreal, package).is_file() and not any(
        item.get_path_name() == package for item in unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages())
    return {"ok": bool(saved), "saved": bool(saved), "level_asset_id": package, "design": design}


def create_game(design: dict):
    """Author one new editable arena, auto-possessed pawn, HUD and triggers. Never overwrite."""
    import unreal
    from tech_connector.services.spatial_game_service import arena_surfaces, validate_game_design

    validate_game_design(design)
    package = _destination(design["title"])
    material = _preflight(unreal, package)
    surfaces = arena_surfaces(design) if "environment" in design else []
    if surfaces and not hasattr(unreal, "TCSpatialSurface"):
        raise RuntimeError("Rebuild the TCSpatialGame plugin before authoring arena scenery.")
    floor = {
        "label": "Arena floor", "location": [0, 0, -10],
        "class_path": "/Script/Engine.StaticMeshActor", "mesh_path": "/Engine/BasicShapes/Cube.Cube",
        "scale": [design["length"], design["width"], 0.2],
    }
    new_map = json.loads(level.create_validation_map(package, [] if surfaces else [floor],
                                                      save=False, create_only=True))
    if not new_map.get("ok"):
        raise RuntimeError(new_map.get("error") or "The map could not be created.")
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    sun = _spawn(actors, unreal.DirectionalLight, "Arena daylight", unreal.Vector(0, 0, 600),
                 unreal.Rotator(roll=0, pitch=-57, yaw=25))
    sun.get_component_by_class(unreal.DirectionalLightComponent).set_intensity(4.0)
    rotation = unreal.Rotator()
    player = _spawn(actors, unreal.TCSpatialPawn, "Player", _point(unreal, design["spawn"], 40),
                    rotation, _PLAYER_FIELDS, design)
    if surfaces:
        for key, field in _ENVIRONMENT_FIELDS.items():
            player.set_editor_property(field, design["environment"][key])
        _place_surfaces(unreal, actors, surfaces, material)
    player.get_editor_property("visual").set_material(0, material)
    player.set_actor_scale3d(unreal.Vector(0.8, 0.8, 0.8))
    if not player.assign_game_mode():
        raise RuntimeError("Could not bind the map's GameMode.")
    markers = []
    for item in design["objects"]:
        diameter = min(1.25, max(0.15, 1.25 * item["radius"]))
        marker = _spawn(actors, unreal.TCSpatialMarker, item["name"], _point(unreal, item["at"], diameter * 50),
                        rotation, _MARKER_FIELDS, item)
        marker.refresh_appearance()
        marker.get_editor_property("visual").set_material(0, material)
        marker.set_actor_scale3d(unreal.Vector(diameter, diameter, diameter))
        markers.append(marker)
    player.set_editor_property("markers", markers)
    if _read_design(unreal, level._editor_world(unreal)) != design:
        raise RuntimeError(f"Actor settings changed during construction. Inspect the unsaved map {package}.")
    saved = json.loads(level.save_current_level(package))
    if not saved.get("ok"):
        raise RuntimeError(saved.get("error") or "Unreal did not confirm the map save.")
    result = inspect_game()
    if not result["ok"] or result["level_asset_id"] != package or result["design"] != design:
        raise RuntimeError("The saved spatial arena did not match the requested design.")
    return result


def play_state():
    """Inspect the single client PIE world, without changing inputs, positions or rule state."""
    import unreal

    if not runtime._level_editor(unreal).is_in_play_in_editor():
        raise RuntimeError("Start Play in Editor before observing the game.")
    worlds = unreal.EditorLevelLibrary.get_pie_worlds(False)
    if len(worlds) != 1 or "/UEDPIE_" not in worlds[0].get_path_name():
        raise RuntimeError("Expected exactly one live client PIE world.")
    world = worlds[0]
    player, markers = _arena(unreal, world)
    surface_count = _inspect_surfaces(unreal, world, player, _read_fields(player, _PLAYER_FIELDS),
                                      playing=True)
    controller = unreal.GameplayStatics.get_player_controller(world, 0)
    possessed = runtime._controlled_pawn(controller) == player
    camera = bool(controller and controller.get_view_target() == player)
    hud = bool(controller and isinstance(controller.get_hud(), unreal.TCSpatialHUD))
    live = _read_fields(player, {"phase": "phase", "score": "score", "round": "round_number",
                                 "remaining": "remaining", "action": "nearby_action"})
    active = [m.get_editor_property("marker_name") for m in markers if not m.get_editor_property("consumed")]
    tints = {}
    for actor in (player, *markers):
        material = actor.get_editor_property("visual").get_material(0)
        if not isinstance(material, unreal.MaterialInstanceDynamic):
            raise RuntimeError(f"No active tint material on {actor.get_name()}.")
        color = material.get_vector_parameter_value("Color")
        name = "Player" if actor == player else actor.get_editor_property("marker_name")
        tints[name] = [round(value, 5) for value in (color.r, color.g, color.b)]
    return {
        "ok": possessed and camera and hud and live["round"] > 0,
        "surface_count": surface_count, "surfaces_verified": surface_count > 0,
        "tints": tints,
        "world": world.get_path_name(), "possessed": possessed, "camera": camera, "hud": hud,
        "time": unreal.GameplayStatics.get_time_seconds(world), "player": _metres(player), "active": active,
        **live,
    }
