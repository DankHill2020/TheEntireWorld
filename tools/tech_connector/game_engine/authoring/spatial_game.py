"""Compile a reviewed spatial game to a normal Garden level and read back its playable state."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4, uuid5

from tech_connector.services.spatial_game_service import arena_surfaces, validate_game_design
from tech_connector.services.state_inspection import _project_target
from ..assets.asset_batch_readback import _publication_keys, _publish
from ..assets.asset_operations_service import _safe_asset_name
from ..assets.default_character_service import prepare_default_character, publish_character_files
from ..assets.starter_character_service import StarterCharacterService
from ..rendering.lighting_profile_service import resolve_lighting_settings
from ..runtime.tc_player_build_service import compile_tcscene_for_runtime
from ..scene.federated_scene_service import FederatedSceneDocument, load_federated_scene, save_federated_scene
from .game_template_service import preview_template_world
from .procedural_mesh_service import create_cylinder_mesh, create_uv_sphere_mesh

_COLORS = {
    "cyan": [0.05, 0.84, 1.0], "red": [1.0, 0.045, 0.025], "gold": [1.0, 0.60, 0.025],
    "green": [0.06, 0.94, 0.28], "purple": [0.65, 0.16, 1.0], "white": [0.96, 0.96, 0.96],
}
_SHAPES = {"sphere": create_uv_sphere_mesh, "cylinder": create_cylinder_mesh}


_CONTROLS = {"move_right": "D", "move_left": "A", "move_forward": "W",
             "move_backward": "S", "jump": "SPACE", "interact": "E", "reload": "R"}


def _unit_obj(shape):
    # The procedural primitives are Y-up. Face their exterior toward OBJ's front.
    mesh = _SHAPES[shape]()
    lines = ["v {} {} {}".format(*v) for v in mesh.vertices]
    lines.extend("f " + " ".join(str(n + 1) for n in reversed(face)) for face in mesh.faces)
    return ("\n".join(lines) + "\n").encode("ascii")


def _hud(design):
    def panel(key, text, x, y, width, **fields):
        return {"id": key, "type": "panel", "parent_id": "", "text": text,
                "accessible_name": key.replace("_", " ").title(), "anchor": [0, 0],
                "pivot": [0, 0], "offset": [x, y], "size": [width, 38], **fields}

    goal = design["target_score"]
    widgets = [
        panel("game_objective", design["objective"], 12, 8, 1216),
        panel("game_score", "Score 0", 12, 52, 270, binding="game.score", prefix="Score ",
              suffix=f" / {goal}" if goal else ""),
        panel("game_status", "WASD to move", 12, 624, 480),
    ]
    if design["duration"]:
        widgets.append(panel("game_time", "", 1020, 52, 208, binding="game.time",
                             prefix="Time ", value_format="clock"))
    return {"canvas": {"size": [1280, 720], "safe_area": [24, 24, 24, 24]}, "widgets": widgets}


def _arena(design, rendering, sun):
    """Build decoration outside the play area. Physics keeps the single level floor plane."""
    if "environment" not in design:
        return [{"name": "Floor", "role": "walkable_surface",
                 "transform": {"position": [0, -0.1, 0], "scale": [design["width"], 0.2, design["length"]]},
                 "render": {"mesh": "builtin:cube", "base_color": [0.12, 0.19, 0.28],
                            "surface_role": "metric_grid", "roughness": 0.78}}]

    surfaces = arena_surfaces(design)
    base = next(row["color"] for row in surfaces if row["name"] == "Floor")
    # Low-luminance floors need a subdued sky, with a nearly white key so
    # coloured gameplay markers retain their identity in shadow and sunlight.
    luminance = sum(c * w for c, w in zip(base, (0.2126, 0.7152, 0.0722)))
    dark = luminance < 0.10
    profile, light = resolve_lighting_settings({"lighting_profile": "moonlight" if dark else "studio_neutral"})
    rendering.update(profile)
    rendering.update(atmosphere_enabled=False, realistic_sky=False, exposure=0.95 if dark else 1.0,
                     sky_color=[c * 0.15 for c in base], ground_color=[c * 0.4 for c in base],
                     horizon_color=base.copy(), cloud_coverage=0)
    light.update(color=[0.86, 0.94, 1.0] if dark else [1.0] * 3,
                 direction=[-0.38, -1.0, 0.33], intensity=2.35 if dark else 3.1)
    sun["light"] = light
    return [
        {"name": part["name"], "role": "walkable_surface" if part["name"] == "Floor" else "arena_scenery",
         "transform": {"position": part["position"], "scale": part["size"]},
         "render": {"mesh": "builtin:cube", "base_color": part["color"], "roughness": 0.78}}
        for part in surfaces
    ]


def _check_arena(design, actors):
    """Read back actual sizes, positions, colours and collision ownership."""
    expected = {row["name"]: row for row in arena_surfaces(design)}
    observed = {name for name, actor in actors.items()
                if actor.get("role") in {"walkable_surface", "arena_scenery"}}
    if observed != set(expected):
        raise ValueError("The saved arena has missing or extra scenery.")
    for name, part in expected.items():
        actor = actors[name]
        transform, render = actor["transform"], actor["render"]
        if (transform["position"] != part["position"] or transform["scale"] != part["size"]
                or any(transform.get("rotation", ())) or render["mesh"] != "builtin:cube"
                or render["base_color"] != part["color"] or actor.get("collider") or actor.get("rigid_body")):
            raise ValueError(f"The saved surface {name} differs from the arena layout.")


def _world(design, meshes, marker):
    base = preview_template_world("third_person", "none")
    actors = {row["name"]: row for row in base["entities"]}
    player, camera = actors["Player"], actors["RuntimeCamera"]
    player["transform"]["position"] = [design["spawn"][0], 0, design["spawn"][1]]
    player["rigid_body"].update(linear_damping=0, allow_sleep=False)
    width, length = design["width"], design["length"]
    arena = _arena(design, base["rendering"], actors["Sun"])
    span = max(width + 3.5, length + 3.5, 10) if len(arena) > 1 else max(width, length, 10)
    camera["transform"]["position"] = [0, 1.25 * span, -0.46 * span]
    camera["camera"].update(look_at=[0, 0, 0], mode="top_down", field_of_view=56)
    entities = [player, *arena, actors["Sun"], camera]
    args = ["Player", width, length, design["duration"], design["on_timeout"],
            design["restart"], design["target_score"], design["on_target"]]
    for obj in design["objects"]:
        name, (x, z), radius = obj["name"], obj["at"], obj["radius"]
        args.extend([name, radius, obj["activation"], obj["effect"], obj["points"]])
        height = radius * (0.15 if obj["shape"] == "cylinder" else 2)
        entities.append({
            "name": name, "role": "spatial_target",
            "transform": {"position": [x, height / 2, z], "scale": [radius * 2, height, radius * 2]},
            "render": {"mesh": str(meshes[obj["shape"]]), "base_color": _COLORS[obj["color"]],
                       "preserve_source_units": True, "roughness": 0.4, "metallic": 0.12},
        })
    for actor in entities:
        actor["entity_id"] = "actor_" + uuid5(marker, actor["name"]).hex
    animation = next(row for row in base["tick"] if row["operation"] == "animation.locomotion")
    return {
        "entities": entities, "hud_text": design["title"], "ui_document": _hud(design),
        "rendering": base["rendering"],
        **({"environment": deepcopy(design["environment"])} if "environment" in design else {}),
        "input_bindings": dict(_CONTROLS),
        "simulation": {**base["simulation"], "gravity_meters_per_second_squared": [0, 0, 0],
                       "floor_enabled": True, "sleep_delay_seconds": 0},
        "begin_play": [row for row in base["begin_play"] if row["operation"] == "animation.play"],
        "tick": [{"node_id": "travel", "operation": "input.move", "arguments": ["Player", design["speed"]]},
                 {"node_id": "rules", "operation": "gameplay.spatial_match", "arguments": args},
                 animation],
    }


def _editor(root, api):
    if api is None:
        from ..assets.editor_python_api import open_editor_api
        return open_editor_api(root)
    if api.project_root != root:
        raise ValueError("Editor and requested project roots differ.")
    return api


def create_game(project_root, design, *, api=None):
    """Publish a fresh scene, the shared character and editable target geometry."""
    design = deepcopy(design)
    validate_game_design(design)
    root = Path(project_root).resolve()
    api = _editor(root, api)
    marker = uuid4()
    stem = _safe_asset_name("L_" + design["title"].replace(" ", "_"))
    level = _project_target(root, str(root / "Assets" / "Levels" / (stem + ".tcscene")))
    if level.exists() or api.database.asset_for_path(level):
        raise FileExistsError(level)
    documents = {}
    meshes = {"cube": "builtin:cube"}
    for shape in sorted({obj["shape"] for obj in design["objects"]} - {"cube"}):
        path = _project_target(root, str(level.with_name(f"{stem}_{shape}.obj")))
        documents[path] = ({"type_id": "tc.static_mesh", "source_bytes": _unit_obj(shape)}, {"importer_settings": {}}, [])
        meshes[shape] = path
    keys = _publication_keys(marker.hex, [*documents, level])
    links = [(keys[path], "spatial_mesh") for path in documents]
    world = _world(design, meshes, marker)
    camera = next(row for row in world["entities"] if row["name"] == "RuntimeCamera")
    document = FederatedSceneDocument(
        name=design["title"], scene_id=str(marker), metadata={"runtime_world": world},
        viewport={"display_source": "compiled", "coordinate_system": "maya",
                  "camera": {"eye": camera["transform"]["position"], "target": [0, 0, 0],
                             "up": [0, 1, 0], "fov_degrees": 56, "aspect_ratio": 16 / 9,
                             "near_clip": 0.1, "far_clip": 100000}},
    )
    with TemporaryDirectory(prefix=".spatial-", dir=root) as folder:
        scratch = Path(folder)
        stage = scratch / "character"
        StarterCharacterService(root, api.database).attach_to_level(document)
        character = prepare_default_character(document, root, stage, quality="high", platform="desktop")
        with publish_character_files(root, stage, document, api.database) as created_sources:
            archive = save_federated_scene(scratch / "world.tcscene", document, blobs=character["blobs"])
            documents[level] = ({"type_id": "tc.level", "source_bytes": archive.read_bytes()}, {}, links)
            # Resolve compiled geometry against the same bytes as the pending batch.
            for path in documents:
                if path != level:
                    (scratch / path.name).write_bytes(documents[path][0]["source_bytes"])
            for actor in document.metadata["runtime_world"]["entities"]:
                render = actor.get("render", {})
                if actor.get("role") == "spatial_target" and render["mesh"] != "builtin:cube":
                    render["mesh"] = str(scratch / Path(render["mesh"]).name)
            product = compile_tcscene_for_runtime(archive, scratch / "check.tcruntime",
                                                  _document=document, _blobs=character["blobs"])
            if product.warnings:
                raise ValueError("Could not compile the level: " + "; ".join(product.warnings[:6]))
            _publish(api.database, documents, marker.hex)
            tracking = getattr(api.database._capture, "assets", None)
            if tracking is not None:
                tracking.created_sources.update(created_sources)
    return {"ok": True, "level_asset_id": keys[level], "design": design, "path": str(level)}


def inspect_game(project_root, level_asset_id, *, api=None):
    """Recover the design from actual actor, mesh, graph and HUD records."""
    root = Path(project_root).resolve()
    api = _editor(root, api)
    record = api.database.asset(level_asset_id)
    if not record or record.asset_type != "tc.level":
        raise ValueError("Select an existing Garden level.")
    path = _project_target(root, str(record.source_path)).resolve()
    document, _blobs = load_federated_scene(path, expected_sha256=record.content_hash)
    try:
        design = _read_design(root, document.metadata["runtime_world"])
    except (IndexError, KeyError, TypeError) as error:
        raise ValueError(f"Incomplete or invalid spatial game record: {error}") from error
    return {"ok": True, "level_asset_id": level_asset_id, "design": design, "path": str(path)}


def _read_design(root, world):
    actors = {row["name"]: row for row in world["entities"]}
    if len(actors) != len(world["entities"]):
        raise ValueError("Actor names must be unique.")
    if any(world["input_bindings"].get(k) != v for k, v in _CONTROLS.items()):
        raise ValueError("The saved controls no longer match the game.")
    if not actors["RuntimeCamera"]["camera"].get("active", True):
        raise ValueError("The gameplay camera is disabled.")
    move, match, animation = world["tick"]
    if [row["operation"] for row in (move, match, animation)] != [
            "input.move", "gameplay.spatial_match", "animation.locomotion"]:
        raise ValueError("The level does not contain a complete spatial match.")
    args = match["arguments"]
    if len(args) < 13 or (len(args) - 8) % 5 or move["arguments"][0] != args[0]:
        raise ValueError("The match is not bound to the moving player.")
    actor, width, length, duration, timeout, restart, score, on_target = args[:8]
    if actors[actor].get("role") != "player" or not actors[actor].get("rigid_body"):
        raise ValueError("No controllable player is bound to the match.")
    if actors["Floor"]["transform"]["scale"] != [width, 0.2, length]:
        raise ValueError("The floor and match bounds differ.")
    items = []
    colors = {tuple(rgb): name for name, rgb in _COLORS.items()}
    meshes = {"builtin:cube": "cube"}
    for i in range(8, len(args), 5):
        name, radius, activation, effect, points = args[i:i+5]
        target = actors[name]
        render = target["render"]
        source = render["mesh"]
        if source not in meshes:
            mesh_path = _project_target(root, source)
            # These are small unit primitives. Reject replacements without loading arbitrary files.
            if mesh_path.stat().st_size > 1024 * 1024:
                raise ValueError(f"Oversize geometry on {name}")
            content = mesh_path.read_bytes()
            shapes = [key for key in _SHAPES if _unit_obj(key) == content]
            if len(shapes) != 1:
                raise ValueError(f"Unknown geometry on {name}")
            meshes[source] = shapes[0]
        transform = target["transform"]
        height = radius * (0.15 if meshes[source] == "cylinder" else 2)
        if (transform["scale"] != [2 * radius, height, 2 * radius]
                or transform["position"][1] != height / 2):
            raise ValueError(f"Contact area does not match the visible size of {name}")
        items.append(dict(name=name, radius=radius, points=points, effect=effect, activation=activation,
                          shape=meshes[source], at=transform["position"][::2], color=colors[tuple(render["base_color"])]))
    widgets = {row["id"]: row for row in world["ui_document"]["widgets"]}
    design = dict(title=world["hud_text"], objective=widgets["game_objective"]["text"],
                  width=width, length=length, spawn=actors[actor]["transform"]["position"][::2],
                  speed=move["arguments"][1], duration=duration, on_timeout=timeout, restart=restart,
                  target_score=score, on_target=on_target, objects=items)
    if ("game_status" not in widgets or widgets["game_score"]["binding"] != "game.score"
            or (duration and widgets["game_time"]["binding"] != "game.time")):
        raise ValueError("The match HUD no longer displays the game state.")
    if "environment" in world:
        design["environment"] = deepcopy(world["environment"])
    validate_game_design(design)
    if "environment" in design:
        if world["simulation"].get("floor_enabled") is not True:
            raise ValueError("The arena no longer has a floor.")
        _check_arena(design, actors)
    return design

