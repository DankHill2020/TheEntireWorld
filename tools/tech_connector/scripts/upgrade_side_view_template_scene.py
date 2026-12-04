"""Upgrade an existing generated side-view template without replacing user assets."""

from __future__ import annotations

import argparse
from pathlib import Path

from tech_connector.game_engine.scene.federated_scene_service import (
    load_federated_scene,
    save_federated_scene,
)


def upgrade_side_view_template_scene(scene_path: str | Path) -> Path:
    path = Path(scene_path).expanduser().resolve()
    document, blobs = load_federated_scene(path)
    world = dict(document.metadata.get("runtime_world") or {})
    contract = dict(world.get("template_contract") or {})
    if contract.get("template_id") not in {"side_scroller", "pixel_platformer", "third_person"}:
        raise ValueError(f"Scene is not a supported side-view template: {path}")
    if dict(contract.get("default_state") or {}).get("camera", {}).get("mode") != "side":
        raise ValueError(f"Scene does not declare a side-view camera: {path}")

    rendering = world.setdefault("rendering", {})
    rendering["exposure"] = 0.92
    entities = [
        entity for entity in world.get("entities") or ()
        if entity.get("name") not in {"Ramp", "PhysicsCube"}
    ]
    world["entities"] = entities
    by_name = {str(entity.get("name") or ""): entity for entity in entities}

    player = by_name.get("Player")
    if player:
        player.setdefault("transform", {})["rotation"] = [-90.0, 90.0, 0.0]
    ground = by_name.get("Ground")
    if ground:
        ground["transform"] = {"position": [7.0, -0.5, 0.0], "scale": [36.0, 1.0, 6.0]}
        ground_render = ground.setdefault("render", {})
        ground_render.pop("base_color_texture", None)
        ground_render.update({
            "base_color": [0.12, 0.19, 0.13], "roughness": 0.86,
            "metallic": 0.0, "material_source": "starter_template_art",
        })
    camera = by_name.get("RuntimeCamera")
    if camera:
        camera.setdefault("transform", {})["position"] = [0.0, 2.6, -8.5]
        camera.setdefault("camera", {})["field_of_view"] = 50.0
    sun = by_name.get("Sun")
    if sun:
        sun.setdefault("light", {})["intensity"] = 2.6

    for name, entity in by_name.items():
        if not name.startswith("Coin"):
            continue
        position = list(dict(entity.get("transform") or {}).get("position") or (0.0, 1.0, 0.0))
        entity["transform"] = {"position": position, "scale": [0.28, 0.28, 0.28]}
        entity["render"] = {
            "mesh": "builtin:sphere", "base_color": [1.0, 0.72, 0.06],
            "roughness": 0.24, "metallic": 0.55,
        }
        entity["collider"] = {"shape": "sphere", "radius": 0.28, "trigger": True, "layer": 8}

    platform_shapes = {
        "Platform1": ([2.5, 0.35, 0.0], [3.2, 0.7, 2.0]),
        "Platform2": ([5.0, 1.15, 0.0], [2.2, 0.45, 2.0]),
        "Platform3": ([9.5, 2.05, 0.0], [2.8, 0.45, 2.0]),
        "Platform4": ([13.0, 0.75, 0.0], [3.0, 1.5, 2.0]),
        "DropPlatform": ([7.0, 2.25, 0.0], [2.8, 0.3, 2.0]),
    }
    for name, (position, scale) in platform_shapes.items():
        entity = by_name.get(name)
        if entity:
            entity["transform"] = {"position": position, "scale": scale}
            render = entity.setdefault("render", {})
            render.pop("base_color_texture", None)
            render.update({
                "base_color": [0.16, 0.42, 0.2], "roughness": 0.72,
                "metallic": 0.0, "material_source": "starter_template_art",
            })

    item_specs = (
        (
            "HealthPickup", "pickup", [6.0, 2.15, 0.0], [0.34, 0.46, 0.34],
            [0.9, 0.08, 0.2],
            {"item_id": "health_potion", "kind": "health", "amount": 25, "auto_equip": False},
        ),
        (
            "ThrowingOrbPickup", "item_pickup", [10.5, 3.1, 0.0], [0.38, 0.38, 0.38],
            [0.3, 0.65, 1.0],
            {"item_id": "throwing_orb", "kind": "throwable", "amount": 3, "auto_equip": True},
        ),
    )
    for name, role, position, scale, color, item in item_specs:
        entity = by_name.get(name)
        if entity is None:
            entity = {"name": name}
            entities.append(entity)
            by_name[name] = entity
        entity.update({
            "role": role,
            "transform": {"position": position, "scale": scale},
            "render": {
                "mesh": "builtin:sphere", "base_color": color,
                "roughness": 0.34, "metallic": 0.08,
            },
            "collider": {"shape": "sphere", "radius": 0.42, "trigger": True, "layer": 8},
            "item": item,
        })

    world.setdefault("input_bindings", {}).update({"interact": "E", "attack": "MOUSE_LEFT"})
    obsolete_item_nodes = {
        "pickup_health_potion", "pickup_throwing_orb", "side_scroller_equipped_items",
    }
    tick = [
        row for row in world.setdefault("tick", [])
        if str(row.get("node_id") or "") not in obsolete_item_nodes
    ]
    world["tick"] = tick

    for row in tick:
        operation = row.get("operation")
        arguments = row.setdefault("arguments", [])
        if operation == "character.move":
            while len(arguments) < 9:
                arguments.append(0.0)
            arguments[6:9] = [0.12, 0.3, 45.0]
            if len(arguments) < 10:
                arguments.append("face_travel")
            else:
                arguments[9] = "face_travel"
        elif operation == "animation.locomotion":
            if len(arguments) < 47:
                arguments.append("face_travel")
            else:
                arguments[46] = "face_travel"
        elif operation == "camera.follow" and len(arguments) >= 8:
            arguments[2:5] = [0.0, 1.6, -8.5]

    document.metadata["runtime_world"] = world
    document.viewport = {
        **dict(document.viewport or {}),
        "display_source": "compiled",
        "coordinate_system": "maya",
        "camera": {
            "eye": [7.0, 4.2, 18.0],
            "target": [7.0, 1.6, 0.0],
            "up": [0.0, 1.0, 0.0],
            "fov_degrees": 50.0,
            "aspect_ratio": 16.0 / 9.0,
            "near_clip": 0.1,
            "far_clip": 100000.0,
        },
    }
    save_federated_scene(path, document, blobs=blobs)
    return path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("scene")
    args = parser.parse_args()
    print(upgrade_side_view_template_scene(args.scene))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
