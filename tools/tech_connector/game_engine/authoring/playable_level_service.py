"""Editable prototype worlds and native input observations for the editor and prompt planner."""

from __future__ import annotations

import copy
import json
import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal, Mapping, Sequence

from ..runtime.player_renderer import DEFAULT_RENDERER, player_renderer

REPLAY_BUTTONS = (
    "jump", "interact", "sprint", "attack", "restart", "reload", "aim", "guard", "throw",
    "melee", "walk", "flashlight", "target_lock", "dodge", "dash", "drop_through",
    "handbrake", "headlights", "reset_vehicle", "reverse", "teleport", "grab", "place_object",
    "reset_ar_session", "assign", "secondary",
)
REPLAY_AXES = ("x", "y", "aim_x", "aim_y")
MAX_REPLAY_FRAMES = 21600  # Five minutes at 60 Hz plus a minute for setup/restart.
LEVEL_FIELDS = {"entities", "transforms", "hud_text", "input_bindings", "simulation", "begin_play", "tick",
                "fracture_collections"}
ENTITY_FIELDS = {"name", "role", "transform", "render", "rigid_body", "collider", "light", "camera",
                 "mesh_deformers", "navigation_obstacle"}
PROTOTYPE_GRAPH_SIGNATURES = {
    "variable.set": "name value", "variable.add": "name amount",
    "branch.greater": "name threshold event", "logic.boolean_gate": "expression", "event.emit": "event",
    "event.impact": "event source target surface material x y z normal_x normal_y normal_z impulse",
    "presentation.event_fx": "event_prefix empty_audio effect_asset_id target red green blue duration size",
    "component.get_position": "actor variable_prefix", "component.set_position": "actor x y z",
    "input.move": "actor speed",
    "character.move": "actor speed acceleration deceleration air_control mode [step_height snap_distance max_slope facing]",
    "character.jump": "actor impulse coyote_seconds buffer_seconds",
    "gameplay.collect_pickups": "actor radius", "gameplay.interact_nearby": "actor radius",
    "camera.follow": "camera actor offset_x offset_y offset_z look_height look_ahead smoothing [mode]",
    "input.read_axis": "output", "movement.calculate_velocity": "input_prefix speed acceleration actor",
    "actor.set_velocity": "actor velocity_prefix", "time.accumulate": "variable", "ui.set_text": "text",
}
SAFE_GRAPH_OPERATIONS = frozenset(PROTOTYPE_GRAPH_SIGNATURES)
ACTOR_ARGUMENTS = {
    "component.get_position": (0,), "component.set_position": (0,), "input.move": (0,),
    "character.move": (0,), "character.jump": (0,), "presentation.event_fx": (3,), "gameplay.collect_pickups": (0,),
    "gameplay.interact_nearby": (0,), "camera.follow": (0, 1),
    "movement.calculate_velocity": (3,), "actor.set_velocity": (0,),
}


def gameplay_gate(name: str, expression: str, inputs: Mapping[str, Any], *, latch: bool = False):
    """Build an ordered native predicate from observed variables, with an optional sticky result."""
    import re
    from tech_connector.services.boolean_expression_service import parse_boolean_expression

    _, members, _ = parse_boolean_expression(expression)
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,39}", name) or set(members) != set(inputs):
        raise ValueError("Provide a public function name and exactly one binding per expression member.")
    if type(latch) is not bool:
        raise ValueError("latch must be Boolean.")
    rows = []
    def assign(key, target, value, condition=None):
        row = {"operation": "variable.set", "node_id": name + "_" + key, "arguments": [target, value]}
        if condition is not None:
            row["guards"] = [dict(condition)]
        rows.append(row)

    # Use private, per-function state so compiling one expression cannot overwrite another.
    aliases = {}
    for i, member in enumerate(members):
        test = inputs[member]
        if (not isinstance(test, Mapping) or set(test) != {"variable", "comparison", "value"}
                or not isinstance(test["variable"], str) or not test["variable"].strip()
                or test["comparison"] not in ("eq", "ne", "le", "lt", "gt", "ge")
                or type(test["value"]) not in (int, float) or not math.isfinite(test["value"])):
            raise ValueError(f"Expected a finite comparison for {member}.")
        alias = aliases[member] = f"gate_{name}_{i}"
        assign(f"clear_{i}", alias, 0)
        assign(f"read_{i}", alias, 1, test)
    program = re.sub(r"\b\w+\b", lambda token: aliases.get(token[0], token[0]), expression)
    rows.append({"node_id": name, "operation": "logic.boolean_gate", "arguments": [program]})
    if not latch:
        assign("reset", name, 0)
    assign("accept", name, 1, {"variable": f"@graph:{name}:result", "comparison": "eq", "value": 1})
    return rows


def playable_patch_schema():
    """Describe the editable subset of the native world and graph records."""
    from tech_connector.game_engine.runtime.ground_response import ground_response_schema
    from tech_connector.game_engine.runtime.player_actor_records import water_schema
    from tech_connector.game_engine.runtime.player_deformer_records import deformer_schema
    from tech_connector.game_engine.runtime.player_fracture_records import collection_schema
    from tech_connector.game_engine.runtime.player_input_contract import KEYBOARD_ACTIONS, keyboard_key_schema

    number = {"type": "number"}
    flag = {"type": "boolean"}
    integer = {"type": "integer"}
    text = {"type": "string"}
    identifier = {"type": "string", "pattern": r"^[A-Za-z_][A-Za-z0-9_]{0,63}$"}
    vector = {"type": "array", "items": number, "minItems": 3, "maxItems": 3}

    def fields(keys, spec):
        return dict.fromkeys(keys.split(), spec)

    def record(properties, *required):
        schema = {"type": "object", "properties": properties, "additionalProperties": False}
        if required:
            schema["required"] = list(required)
        return schema

    entity = record({
        "name": identifier,
        "role": {"type": "string", "description": (
            "A role tag alone does not define custom behavior. Native player and player_vehicle "
            "use their initial transform as spawn. A reset_volume trigger returns an overlapping "
            "player there and emits CharacterReset:<name>.")},
        "transform": record(fields("position rotation scale", vector)),
        "mesh_deformers": deformer_schema(),
        "navigation_obstacle": {"type": "boolean", "description": (
            "Block a level's enabled XZ navigation grid with this actor's solid collider. "
            "Choose pieces at ground level. The footprint follows the actor after a break.")},
        "render": record({"mesh": {"type": "string", "pattern": "^builtin:[a-z0-9_]+$"},
                          "surface_role": {"enum": ["metric_grid"]},
                          "base_color": vector, "metallic": number, "roughness": number, "visible": flag}, "mesh"),
        "collider": record({"shape": text, "half_extents": vector, "center_offset": vector,
                            "trigger": flag, "world_up": flag, "layer": integer, "mask": integer,
                            "collision_asset": text, **fields("radius half_height friction restitution", number),
                            "ground_response": ground_response_schema(),
                            "water": water_schema(),
                            "terrain_wave": record({
                                **fields("amplitude wavelength period", {"type": "number", "exclusiveMinimum": 0}),
                                "direction": {"type": "array", "items": number, "minItems": 2, "maxItems": 2,
                                              "description": "Propagation direction in the local XZ plane."},
                                "phase": {"type": "number", "description": "Starting phase in degrees."},
                                "surface_grid": {"type": "boolean", "description": (
                                    "Normalize sheet UVs and smooth generated geometry. Requires builtin:cube "
                                    "with a matching cooked grid. Omit for imported terrain.")},
                            }, "amplitude", "wavelength", "period")}),
        "rigid_body": record({**fields("velocity angular_velocity inertia_diagonal", vector),
                              **fields("mass restitution linear_damping angular_damping gravity_scale", number),
                              **fields("dynamic kinematic continuous_collision allow_sleep start_sleeping", flag)}),
        "camera": record({"active": flag, "look_at": vector, **fields("field_of_view near_plane far_plane", number)}),
        "light": record({"type": {"enum": ["directional", "point", "spot"]}, "color": vector,
                         "direction": vector, **fields("intensity range outer_cone_degrees cone_degrees inner_cone_degrees", number)}),
    }, "name")
    for component in ("camera", "collider", "rigid_body", "light"):
        entity["properties"][component]["minProperties"] = 1
    simulation = record({
        "domain": text, "gravity_meters_per_second_squared": vector, "floor_enabled": flag,
        **fields("meters_per_world_unit time_scale fixed_timestep_seconds render_origin_threshold_world_units "
                 "gravity_softening_meters temperature_kelvin medium_viscosity_pascal_seconds relative_permittivity "
                 "long_range_approximation_theta sleep_linear_threshold sleep_angular_threshold sleep_delay_seconds "
                 "shock_propagation_factor", number),
        **fields("maximum_substeps random_seed joint_solver_iterations contact_solver_iterations", integer),
    })
    bindings = {"type": "object", "propertyNames": {"enum": list(KEYBOARD_ACTIONS)},
                "additionalProperties": keyboard_key_schema(),
                "description": "Optional complete replacement. Omit to preserve existing controls. "
                               "Supply only when replacing controls is requested."}
    guard = record({"variable": text, "value": number, "comparison": {"enum": ["eq","ne","lt","le","gt","ge"]}},
                   "variable", "comparison", "value")
    # Keep the opcode and its operands in the same decoder branch. An
    # independent opcode enum and free argument array admit invalid programs.
    arities = {}
    for op, signature in PROTOTYPE_GRAPH_SIGNATURES.items():
        required, _, optional = signature.partition(" [")
        minimum = len(required.split())
        arities.setdefault((minimum, minimum + len(optional.split())), []).append(op)
    variants = [record({
        "operation": {"type": "string", "enum": sorted(ops)}, "node_id": identifier,
        "arguments": {"type": "array", "minItems": low, "maxItems": high,
                      "items": {"type": ["string", "number", "boolean"]}},
        "guards": {"type": "array", "maxItems": 8, "items": guard},
    }, "operation", "node_id", "arguments") for (low, high), ops in arities.items()]
    graph = {"type": "array", "minItems": 1, "maxItems": 100, "items": {"oneOf": variants},
             "description": "; ".join(f"{op}({args})" for op, args in PROTOTYPE_GRAPH_SIGNATURES.items())}
    transform = record({"name":{"type":"string","minLength":1}, **fields("position rotation scale", vector)}, "name")
    transform["minProperties"] = 2
    return {**record({"transforms":{"type":"array", "minItems":1, "maxItems":100, "items":transform,
                                   "description":"Existing actors only. Supply the exact name and changed absolute position, rotation or scale. Other properties stay intact."},
                      "entities": {"type": "array", "minItems": 1, "maxItems": 100, "items": entity,
                                   "description":"New unique actors only. Never append an existing actor."},
                      "fracture_collections": collection_schema(identifier, record),
                      "hud_text": text, "begin_play": graph, "tick": graph, "simulation": simulation,
                      "input_bindings": bindings}),
            "minProperties": 1, "description": (
                "Use transforms to reposition existing actors, entities to add new ones. Graph nodes append. "
                "Positions in metres [X,Y,Z], Y up, Z depth. Built-in geometry uses render.mesh "
                "(e.g. builtin:cube). Simulation, HUD and bindings replace existing values if supplied.")}


def validate_playable_patch(patch):
    """Check literal structure and cross-row constraints before any project write."""
    from jsonschema import Draft202012Validator
    from tech_connector.game_engine.runtime.player_input_contract import keyboard_code

    if not isinstance(patch, Mapping) or len(json.dumps(patch, allow_nan=False)) > 100_000:
        raise ValueError("Supply a bounded playable-world part using only declared fields.")
    # Show several distinct problems in one repair, even if repeated entities
    # all have the same malformed field.
    issues = {}
    for finding in Draft202012Validator(playable_patch_schema()).iter_errors(patch):
        key = (tuple(finding.schema_path), finding.validator)
        issues.setdefault(key, f"{finding.json_path}: {finding.message[:140]}")
        if len(issues) == 6:
            break
    if issues:
        raise ValueError("Invalid playable-world part. " + " | ".join(issues.values()))
    from tech_connector.game_engine.runtime.ground_response import normalize_ground_response, require_ground_collider
    if "fracture_collections" in patch:
        from tech_connector.game_engine.runtime.player_fracture_records import fracture_records
        fracture_records(patch["fracture_collections"], patch.get("entities", ()), partial=True)
    for entity in patch.get("entities", ()):
        if entity.get("navigation_obstacle") and (not entity.get("collider") or entity["collider"].get("trigger")):
            raise ValueError(f"{entity['name']} needs a solid collider to block navigation.")
        if "mesh_deformers" in entity:
            from tech_connector.game_engine.runtime.player_deformer_records import deformer_record
            deformer_record(entity)
        if "water" in entity.get("collider", {}):
            from tech_connector.game_engine.runtime.player_actor_records import water_record
            water_record(entity)
        if "ground_response" in entity.get("collider", {}):
            normalize_ground_response(require_ground_collider(entity)["ground_response"])
    for action, key in patch.get("input_bindings", {}).items():
        keyboard_code(action, key)
    names = [entity["name"].casefold() for group in ("entities","transforms") for entity in patch.get(group, ())]
    if len(names) != len(set(names)):
        raise ValueError("Duplicate actor names in the same part.")
    ids = set()
    for phase in ("begin_play", "tick"):
        for row in patch.get(phase, ()):
            node, operation, args = row["node_id"], row["operation"], row["arguments"]
            if node in ids:
                raise ValueError(f"Duplicate graph node ID {node!r}.")
            ids.add(node)
            required, _, optional = PROTOTYPE_GRAPH_SIGNATURES[operation].partition(" [")
            minimum = len(required.split())
            if not minimum <= len(args) <= minimum + len(optional.split()):
                raise ValueError(f"{node}: {operation} requires {PROTOTYPE_GRAPH_SIGNATURES[operation]}.")
            if operation == "camera.follow" and len(args) == 9:
                if args[8] not in ("first_person", "fixed", "orbit"):
                    raise ValueError(f"{node}: camera mode must be first_person, fixed or orbit.")
                if args[8] == "first_person" and float(args[6]) <= 0.0:
                    raise ValueError(f"{node}: first-person look distance must be positive.")


def _check_compiled_world(product, message):
    """Only explicit display approximations can accompany a runnable level."""
    effects = (getattr(product, "validation", None) or {}).get("effects", {})
    blocking = [w for w in product.warnings if w not in effects.get("fallbacks", ())]
    if blocking:
        raise ValueError(message + "; ".join(blocking[:12]))
    return effects


def apply_playable_world_part(api, level_asset_id: str, patch: Mapping[str, Any]) -> dict[str, Any]:
    from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
    from .level_actor_authoring_service import _new_id

    validate_playable_patch(patch)
    record, document, blobs, world = api.level_authoring._load(level_asset_id, editing=True)
    if not Path(record.source_path).resolve().is_relative_to(Path(api.project_root).resolve()):
        raise ValueError("The Level must be owned by the active project.")
    staged = copy.deepcopy(world)
    for update in patch.get("transforms", ()):
        target = update["name"]
        matches = [row for row in staged.get("entities", ()) if row.get("name") == target]
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one existing Level actor named {target!r}.")
        if matches[0].get("editor_locked"):
            raise ValueError(f"Cannot transform a locked actor: {target!r}.")
        transform = matches[0].setdefault("transform", {})
        transform.update({key:list(value) for key,value in update.items() if key != "name"})
    for key in ("hud_text", "input_bindings", "simulation"):
        if key in patch:
            staged[key] = copy.deepcopy(patch[key])
    if "entities" in patch:
        entities = staged.setdefault("entities", [])
        existing = {str(item.get("name", "")).casefold() for item in entities}
        actor_ids = {item.get("entity_id") for item in entities}
        for row in patch["entities"]:
            name = row["name"]
            if name.casefold() in existing:
                raise ValueError(f"Duplicate actor {name!r} in the current Level.")
            actor_id = _new_id("actor", default="prototype_" + name)
            if actor_id in actor_ids:
                raise ValueError(f"Actor identity {actor_id!r} already exists in this Level.")
            actor_ids.add(actor_id)
            entities.append({"entity_id": actor_id, **copy.deepcopy(row)})
            existing.add(name.casefold())
    entities = {str(row.get("name", "")): row for row in staged.get("entities", ())}
    if any(item.get("navigation_obstacle") for item in patch.get("entities", ())):
        if not (staged.get("navigation") or {}).get("enabled"):
            raise ValueError("Enable level navigation before adding obstacles.")
    if "fracture_collections" in patch:
        from tech_connector.game_engine.runtime.player_fracture_records import fracture_records
        fracture_records(patch["fracture_collections"], staged.get("entities", ()))
        staged.setdefault("fracture_collections", []).extend(copy.deepcopy(patch["fracture_collections"]))
    ids = {str(row.get("node_id", "")) for phase in ("begin_play", "tick")
           for row in staged.get(phase, ())}
    for phase in ("begin_play", "tick"):
        if phase not in patch:
            continue
        rows = patch[phase]
        for row in rows:
            node, operation, args = row["node_id"], row["operation"], row["arguments"]
            if node in ids:
                raise ValueError(f"Duplicate graph node ID {node!r} in the current Level.")
            if operation == "presentation.event_fx":
                # Enforce project ownership before accepting an asset ID from a prompt.
                effect = api.database.asset(args[2]) if isinstance(args[2], str) else None
                if (args[1] != "" or not effect or effect.asset_type != "tc.effect_system"
                        or not effect.source_path.resolve().is_relative_to(Path(api.project_root).resolve())
                        or not isinstance(args[0], str) or not args[0].strip()
                        or any(type(v) not in (float, int) or not math.isfinite(v) or v < 0 for v in args[4:])
                        or min(args[7:]) <= 0):
                    raise ValueError(f"{node}: supply an event prefix, empty audio, project effect ID, "
                                     "target, RGB tint and positive duration and width.")
            for index in ACTOR_ARGUMENTS.get(operation, ()):
                if not isinstance(args[index], str) or args[index] not in entities:
                    raise ValueError(f"{node}: unknown Level actor {args[index]!r}.")
            ids.add(node)
        staged.setdefault(phase, []).extend(copy.deepcopy(rows))
    document.metadata["runtime_world"] = staged
    with TemporaryDirectory(prefix="tc_world_compile_", dir=api.project_root) as temporary:
        product = compile_tcscene_for_runtime(record.source_path, Path(temporary) / "validation.tcruntime",
                                             _document=document, _blobs=blobs)
        fx = _check_compiled_world(product, "Prototype world did not compile cleanly: ")
    api.level_authoring._save(record, document, blobs)
    return {"level_asset_id": record.asset_id, "path": str(record.source_path),
            "entity_count": product.entities, "instruction_count": product.graph_operations,
            **({"effects": fx} if fx else {})}


def place_mesh_effect(api, level_asset_id, mesh_asset_id, name, stages, *, position, scale, color):
    """Create an independent centered mesh and matching collider from a project asset."""
    import hashlib

    from ..assets.tc_collision_cook_service import cook_collision_asset
    from ..runtime.mesh_targets import assert_current, resolve
    from ..runtime.player_deformer_records import deformer_record
    from ..runtime.tc_player_build_service import compile_tcscene_for_runtime
    from .level_actor_authoring_service import _new_id

    record, document, blobs, world = api.level_authoring._load(level_asset_id, editing=True)
    if not record.source_path.resolve().is_relative_to(Path(api.project_root).resolve()):
        raise ValueError("Select a level in this project.")
    if (not isinstance(name, str) or not name.strip() or any(c in name for c in "\r\n\t\0")
            or any(e.get("name", "").casefold() == name.strip().casefold() for e in world["entities"])):
        raise ValueError("Give the effect a unique actor name.")
    if (not all(isinstance(v, (list, tuple)) and len(v) == 3 for v in (position, color))
            or any(type(x) not in (int, float) or not math.isfinite(x) for x in (*position, *color, scale))
            or min(color) < 0 or max(color) > 1 or scale <= 0):
        raise ValueError("Use XYZ position, positive uniform scale and RGB values from 0 to 1.")
    source = api.database.asset(mesh_asset_id)
    if not source or source.asset_type != "tc.static_mesh":
        raise ValueError("Select an imported static mesh for a local-space deformation.")
    mesh = resolve(api, mesh_asset_id)
    vertices = mesh["vertices"]
    coordinates = list(zip(*vertices))
    center = [(max(v)+min(v))*.5 for v in coordinates]
    # Bake uniform scaling once so physics and rendering agree in local space.
    points = [[(x-c)*scale for x, c in zip(vertex, center)] for vertex in vertices]
    with TemporaryDirectory(prefix="tc_mesh_", dir=api.project_root) as temp:
        path = Path(temp)/"rest.tccollider"
        cook_collision_asset(path, kind="triangle_mesh", vertices=points, triangles=mesh["triangles"])
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        key = f"simulation/mesh-{digest}.tccollider"
        blobs[key] = data
        entity = dict(entity_id=_new_id("actor"), name=name.strip(), transform={"position": list(position)},
                      render=dict(mesh="builtin:cube", base_color=list(color)),
                      collider=dict(shape="triangle_mesh", collision_asset="blobs/"+key,
                                    half_extents=[max(1.e-5, (max(v)-min(v))*.5*scale) for v in coordinates]),
                      mesh_deformers=copy.deepcopy(stages), source_mesh_asset_id=source.asset_id)
        deformer_record(entity)
        world["entities"].append(entity)
        document.metadata["runtime_world"] = world
        compile_tcscene_for_runtime(record.source_path, Path(temp)/"scene.tcruntime",
                                    _document=document, _blobs=blobs)
    assert_current(api, mesh)
    api.level_authoring._save(record, document, blobs)
    return dict(level_asset_id=level_asset_id, actor_id=entity["entity_id"], name=entity["name"],
                path=str(record.source_path), triangles=len(mesh["triangles"]), sha256=digest)


def bake_scientific_volume(api, level_asset_id, simulation_asset_id, *, result=None, sample=-1,
                           channel="temperature", value_range=None, temperature_range=None,
                           center=(0., 1.5, 2.), size=None, extinction=3., replace_existing=False, playback_seconds=0.,
                           target_mesh_asset_id="", target_clip="", target_time_s=0., form_seconds=0.,
                           transfer_layers=None, visible=True):
    """Place a verified snapshot in an owned level, validating the staged archive before publishing."""
    from ..runtime import scientific_simulation as science
    from ..runtime.tc_player_build_service import compile_tcscene_for_runtime
    from ..runtime.volume_playback import BLOB, bake

    record, document, blobs, world = api.level_authoring._load(level_asset_id, editing=True)
    if not Path(record.source_path).resolve().is_relative_to(Path(api.project_root).resolve()):
        raise ValueError("The Level must be owned by the active project.")
    present = "scientific_volume" in world
    if present and replace_existing is not True:
        raise ValueError("A volume already exists in this Level. Confirm replacement first.")
    if simulation_asset_id:
        source = api.database.asset(simulation_asset_id)
        experiment = api.inspect_scientific_simulation(simulation_asset_id)
        if experiment["domain"] != "volume_3d":
            raise ValueError("Select a 3D simulation graph.")
        if result is None:
            result = science.simulate(experiment["spec"])
        if result["experiment"] != experiment["experiment"]:
            raise ValueError("The simulation changed. Run the saved definition again.")
        target = None
        if target_mesh_asset_id:
            from ..runtime.mesh_targets import assert_current, resolve
            target = resolve(api, target_mesh_asset_id, clip=target_clip, time_s=target_time_s)
        elif target_clip or target_time_s:
            raise ValueError("Select a skinned target before choosing a pose.")
        metadata, blob = bake(result, sample=sample, channel=channel, value_range=value_range,
                              temperature_range=temperature_range, center=center, size=size,
                              extinction=extinction, playback_seconds=playback_seconds,
                              target=target, form_seconds=form_seconds, transfer_layers=transfer_layers, visible=visible)
        metadata["simulation_asset_id"] = simulation_asset_id
        blobs[BLOB] = blob
        world["scientific_volume"] = metadata
    else:
        if not present:
            raise ValueError("No volume to remove.")
        world.pop("scientific_volume")
        blobs.pop(BLOB, None)
        metadata = {"removed": True}
    document.metadata["runtime_world"] = world
    with TemporaryDirectory(prefix="tc_volume_", dir=api.project_root) as temp:
        compile_tcscene_for_runtime(record.source_path, Path(temp) / "volume.tcruntime",
                                    _document=document, _blobs=blobs)
    if simulation_asset_id and api.database.asset(simulation_asset_id) != source:
        raise ValueError("The simulation changed while baking.")
    if simulation_asset_id and target_mesh_asset_id:
        assert_current(api, target)
    api.level_authoring._save(record, document, blobs)
    return {"level_asset_id": record.asset_id, "path": str(record.source_path), **metadata}


def set_volume_appearance(api, level_asset_id, *, transfer_layers=None, visible=None):
    """Restyle the embedded field while retaining its simulation samples and placement."""
    from ..runtime.tc_player_build_service import compile_tcscene_for_runtime
    from ..runtime.volume_playback import BLOB, volume_appearance

    record, document, blobs, world = api.level_authoring._load(level_asset_id, editing=True)
    if not Path(record.source_path).resolve().is_relative_to(Path(api.project_root).resolve()):
        raise ValueError("Select a level owned by the active project.")
    volume = world.get("scientific_volume")
    if not volume or BLOB not in blobs:
        raise ValueError("Bake a 3D simulation into this level first.")
    appearance = volume_appearance(
        transfer_layers=volume.get("transfer_layers") if transfer_layers is None else transfer_layers,
        visible=volume.get("visible", True) if visible is None else visible,
    )
    volume.update(appearance)
    document.metadata["runtime_world"] = world
    with TemporaryDirectory(prefix="tc_volume_", dir=api.project_root) as temp:
        compile_tcscene_for_runtime(record.source_path, Path(temp) / "volume.tcruntime",
                                    _document=document, _blobs=blobs)
    api.level_authoring._save(record, document, blobs)
    _, _, persisted, saved = api.level_authoring._load(level_asset_id)
    if persisted.get(BLOB) != blobs[BLOB] or saved.get("scientific_volume") != volume:
        raise RuntimeError("The stored volume differs from the staged field. Refresh the level.")
    return {"level_asset_id": record.asset_id, "verified": True, "verification": "saved_volume", **appearance}


def _event_trace(path):
    """Expose bounded native observations, never infer success from an event name."""
    events = []
    with path.open("rb") as stream:
        for line in stream:
            if not line.startswith(b"TC_EVENT "):
                continue
            if len(events) >= 256 or len(line) > 512:
                return {"events": events, "events_truncated": True}
            events.append(line[9:].rstrip(b"\r\n").decode("utf-8", errors="replace"))
    return {"events": events, "events_truncated": False}


def inspect_level_runtime(api, level_asset_id: str, segments: Sequence[Mapping[str, Any]], *,
                          trace_events: bool = False, review_render: bool = False,
                          mesh_contacts: bool | Literal["all"] = False, capture_every: int | None = None,
                          renderer: str | None = None) -> dict[str, Any]:
    from tech_connector.game_engine.runtime.tc_player_build_service import (
        _resolve_player_executable, compile_tcscene_for_runtime,
    )

    if renderer is not None:
        renderer = player_renderer(renderer)
        review_render = True
    record, document, blobs, _world = api.level_authoring._load(level_asset_id)
    lines, frames = encode_replay_inputs(segments)
    with TemporaryDirectory(prefix="tc_world_replay_", dir=api.project_root) as temporary:
        scratch = Path(temporary)
        product = compile_tcscene_for_runtime(record.source_path, scratch / "scene.tcruntime",
                                             _document=document, _blobs=blobs)
        fx = _check_compiled_world(product, "Replay requires a clean compile: ")
        result = run_native_replay(_resolve_player_executable(None), product.runtime_manifest, scratch,
                                 lines, frames, trace_events=trace_events, level_asset_id=record.asset_id,
                                 render_evidence=scratch / "render" if review_render or mesh_contacts else None,
                                 capture_every=capture_every, mesh_contacts=mesh_contacts, renderer=renderer)
        # The qualification-only branch of run_native_replay has a different shape.
        # Keep the public editor result explicit and require a complete replay.
        return {**result, "level_asset_id": result["level_asset_id"], "frames": result["frames"],
                "state": result["state"], "profile": result["profile"],
                **({"effects": fx} if fx else {})}


def encode_replay_inputs(segments):
    """Validate held controls before launching a player or writing a recording."""
    if not 1 <= len(segments) <= 512:
        raise ValueError("Provide 1–512 input segments.")
    lines, frames = [], 0
    for segment in segments:
        if not isinstance(segment, Mapping) or set(segment) - {"frames", "group", *REPLAY_AXES, *REPLAY_BUTTONS}:
            raise ValueError("Input segments describe player controls, not state edits.")
        count = segment.get("frames")
        axes = [segment.get(axis, 0) for axis in REPLAY_AXES]
        buttons = {key: segment.get(key, False) for key in REPLAY_BUTTONS}
        group = segment.get("group", 0)
        if (type(count) is not int or not 1 <= count <= MAX_REPLAY_FRAMES - frames or
                type(group) is not int or not 0 <= group <= 9 or
                (buttons["restart"] and buttons["reload"]) or
                any(type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1 for value in axes)
                or any(type(value) is not bool for value in buttons.values())):
            raise ValueError("Invalid input segment. Check controls and total duration (21,600 frames).")
        # Legacy recordings have five fixed columns. Optional held actions
        # follow as names, keeping existing recordings byte-for-byte stable.
        controls = f"{count} {axes[0]} {axes[1]} {int(buttons['jump'])} {int(buttons['interact'])}"
        options = [key for key in REPLAY_BUTTONS[2:] if buttons[key]]
        options.extend(f"{key}={segment[key]}" for key in REPLAY_AXES[2:] if segment.get(key))
        if group:
            options.append(f"group={group}")
        lines.append(" ".join([controls, *options]))
        frames += count
    if sum(len(line) + 2 for line in lines) > 65536:
        raise ValueError("Recording exceeds 64 KiB. Merge adjacent identical controls.")
    return lines, frames


def _check_replay_log(path, frames):
    """Check long matches in sequence without retaining every successful graph operation."""
    seen = 0
    with path.open(encoding="utf-8") as source:
        for line in source:
            if not line.strip() or line.startswith("OK "):
                continue
            if not line.startswith("{"):
                raise RuntimeError(f"Native graph error on replay: {line[:300]}")
            if json.loads(line).get("type") == "frame":
                seen += 1
    if seen != frames:
        raise RuntimeError(f"Expected {frames} replay frame profiles, received {seen}")


def run_native_replay(player, manifest, scratch, lines, frames, *, trace_events, level_asset_id,
                      qualification=False, render_evidence=None, capture_every=None, mesh_contacts=False,
                      vehicle_trace=None, renderer=None):
    """Run one clean input history. Optional render evidence uses the same simulation and inputs."""
    if type(mesh_contacts) is not bool and mesh_contacts != "all":
        raise ValueError('Set mesh_contacts to True, False or "all".')
    if renderer is not None and render_evidence is None:
        raise ValueError("Choosing a renderer requires a render evidence directory.")
    if render_evidence is None and (mesh_contacts or capture_every is not None):
        raise ValueError("Mesh measurements and frame intervals require a rendered replay.")
    if render_evidence is not None:
        renderer = player_renderer(DEFAULT_RENDERER if renderer is None else renderer)
        if capture_every is None:
            capture_every = max(1, (frames + 5) // 6)
        if type(capture_every) is not int or capture_every <= 0:
            raise ValueError("Expected a positive capture interval.")
        if Path(render_evidence).exists():
            raise FileExistsError(render_evidence)
    from tech_connector.game_engine.runtime.tc_player_build_service import summarize_player_profile

    with TemporaryDirectory(prefix="play_", dir=scratch) as work:
        scratch = Path(work)
        inputs, snapshot, log = (scratch / filename for filename in ("inputs.txt", "state.json", "profile.jsonl"))
        inputs.write_text("\n".join(lines) + "\n", encoding="ascii")
        command = [str(player), "--scene", str(manifest), "--headless",
                   "--input-replay", str(inputs), "--debug-snapshot", str(snapshot), "--log", str(log)]
        if vehicle_trace is not None:
            command.extend(["--vehicle-trace", str(Path(vehicle_trace).resolve())])
        if trace_events or render_evidence is not None:
            command.append("--trace-graph")
        timeout = max(30, frames / 120)
        if render_evidence is not None:
            command.extend(["--capture-dir", str(scratch.resolve()), "--capture-every", str(capture_every),
                            "--renderer", renderer, "--require-renderer"])
            if mesh_contacts:
                command.append("--mesh-contacts-all" if mesh_contacts == "all" else "--mesh-contacts")
            timeout = max(60, frames / 5)
        output = scratch / "replay-output.log"
        with output.open("wb") as stream:
            completed = subprocess.run(command, stdout=stream, stderr=subprocess.PIPE, text=True,
                                       errors="replace", timeout=timeout, cwd=scratch,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) |
                                       getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        state = json.loads(snapshot.read_text(encoding="utf-8")) if snapshot.is_file() else {}
        if completed.returncode or state.get("frame") != frames:
            with output.open("rb") as stream:
                stream.seek(max(0, output.stat().st_size - 900))
                detail = completed.stderr or stream.read(900).decode("utf-8", errors="replace")
            raise RuntimeError("Native runtime did not complete the requested replay. " + detail[-900:])
        review = None
        if qualification or render_evidence is not None or vehicle_trace is not None:
            _check_replay_log(log, frames)
        if qualification or render_evidence is not None:
            with output.open(encoding="utf-8", errors="replace") as stream:
                events = [line[9:].rstrip() for line in stream if line.startswith("TC_EVENT ")]
            if render_evidence is not None:
                from ..integration.gameplay_render_review import save_render_review

                review = save_render_review(
                    Path(render_evidence), log, state, events, capture_every, Path(player), Path(manifest), inputs,
                    mesh_contacts=mesh_contacts, renderer=renderer,
                )
            if qualification:
                return {"state": state, "events": events, **({"review": review} if review else {})}
            # Keep the public response useful after its temporary files expire.
            for sample in review["images"]:
                sample.pop("file")
            if not trace_events:
                state.pop("replay", None)
                # Match the untraced state contract. The render pass needed
                # tracing internally to establish the trajectories above.
                review["operation_counts"] = state.get("operation_counts", {})
                state["operation_counts"] = {}
        profile = summarize_player_profile(log)
        if profile.get("frames") != frames:
            raise RuntimeError("Native runtime replay did not produce a complete frame profile.")
        if profile.get("diagnostics"):
            raise RuntimeError("Native runtime graph reported errors: " + str(profile["diagnostics"][:5]))
        return {"level_asset_id": level_asset_id, "frames": frames, "state": state,
                **(_event_trace(output) if trace_events else {}),
                **({"render_review": review} if review else {}),
                "profile": {key: profile[key] for key in ("frame", "graph", "physics") if key in profile}}
