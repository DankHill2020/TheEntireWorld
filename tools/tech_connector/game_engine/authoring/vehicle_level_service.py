"""Bind saved Vehicle Rig assets to Garden levels and capture actual player motion."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Mapping

from ..runtime.player_record_values import _encode
from ..runtime.player_vehicle_records import prepare_vehicle_rigs, read_vehicle_asset, vehicle_asset_root
from ..runtime.tc_player_build_service import (
    _graph_arguments, _resolve_player_executable, _runtime_graphs, compile_tcscene_for_runtime,
)
from .playable_level_service import encode_replay_inputs, run_native_replay


def _chassis(world, name):
    matches = [row for row in world["entities"] if row.get("name") == name]
    if len(matches) != 1:
        raise ValueError(f"Choose a single chassis actor, found {len(matches)} named {name!r}.")
    return matches[0]


def get_vehicle_rig(api, asset_id):
    record = api.database.asset(asset_id)
    if not record or record.asset_type != "tc.vehicle_rig":
        raise KeyError(f"Expected a saved Vehicle Rig, got {asset_id!r}.")
    definition, _ = read_vehicle_asset(record.source_path, record.asset_id, expected_hash=record.content_hash)
    return definition


def _fit_cargo_body(world, chassis, definition):
    """Change only the standard modern vehicle assembly, inside the staged level."""
    wheels = definition["wheels"]
    if len(wheels) != 6 or any(
        abs(w["mount_position"][0] - x) > .16 or abs(w["mount_position"][2] - z) > .14
        or abs(w["radius"] - .6715) > .08
        or abs(w["mount_position"][1] - w["suspension_rest_length"] - .5165) > .10
        for w, (z, x) in zip(sorted(wheels, key=lambda w: (-w["mount_position"][2], w["mount_position"][0])),
                             [(z, x) for z in (2.3365, -1.5365, -3.1365) for x in (-1.026, 1.026)])
    ):
        raise ValueError("These wheel mounts do not fit the cargo body. Use the six-wheel MTVR reference "
                         "or keep your current body.")
    name = chassis["name"]
    if chassis.get("role") != "player_vehicle" or (chassis.get("collider") or {}).get("shape") != "box":
        raise ValueError("Use the modern Vehicle starter with its box collider to fit the cargo body.")
    art = Path(__file__).resolve().parents[1] / "assets" / "starter_template_art"
    for part, previous, actor in (
        ("paint", "chassis", chassis),
        ("trim", "trim", _chassis(world, name + ".Trim")),
        ("glass", "glass", _chassis(world, name + ".Glass")),
    ):
        render = actor.get("render") or {}
        if actor is not chassis and (actor.get("editor_locked") or actor.get("role") != "vehicle_surface"
                                     or (actor.get("attachment") or {}).get("parent") != name):
            raise ValueError(f"Check the attachment and lock on {actor['name']}.")
        path = art / f"summit_hauler_{part}_v1.obj"
        if Path(render.get("mesh") or "").name not in {f"summit_{previous}_v2.obj", path.name}:
            raise ValueError("Fit cargo body works on the modern Vehicle starter only. "
                             "Uncheck it to keep the existing meshes.")
        if not path.is_file():
            raise ValueError(f"Missing starter body mesh {path.name}.")
        render["mesh"] = str(path)
        if not any(asset.get("source") == str(path) for asset in world.get("assets", [])):
            world.setdefault("assets", []).append({"type": "mesh", "source": str(path)})
    # The box clears the road at normal suspension sag. Keep layer and filters.
    chassis["collider"].update(half_extents=[1.235, 1.27, 3.98], center_offset=[0., 1.95, 0.])
    mass = definition["mass"]
    chassis["rigid_body"].update(mass=mass, inertia_diagonal=[mass * factor for factor in (4.6, 4.9, 1.5)])
    if "vehicle_controller" in chassis:
        chassis["vehicle_controller"].update(mass=mass, drive_type="six_wheel",
                                              max_steer_degrees=definition["maximum_steer_angle"])
    for node in world.get("tick", []):
        args = node.get("arguments")
        if (node.get("operation") == "camera.follow" and isinstance(args, list)
                and args[1:6] == [name, 0., 3., -8., 1.]):
            args[2:6] = [0., 5.1, -12., 1.65]


def bind_level_vehicle_rig(api, level_asset_id: str, actor_name: str, rig_asset_id: str, *,
                           wheel_bindings: Mapping[str, str] | None, create_wheel_meshes: bool,
                           fit_cargo_body: bool = False) -> dict[str, Any]:
    """Link by asset identity and validate the entire staged scene before publication."""
    if type(create_wheel_meshes) is not bool:
        raise ValueError("create_wheel_meshes must be a boolean.")
    record, document, blobs, world = api.level_authoring._load(level_asset_id, editing=True)
    actor = _chassis(world, actor_name)
    if actor.get("editor_locked") or actor.get("attachment") or actor.get("character_controller"):
        raise ValueError("Choose an unlocked, independent rigid body with no character controller.")
    rig = api.database.asset(rig_asset_id)
    if not rig or rig.asset_type != "tc.vehicle_rig":
        raise KeyError(f"Expected a saved Vehicle Rig, got {rig_asset_id!r}.")
    definition, _ = read_vehicle_asset(rig.source_path, rig.asset_id, expected_hash=rig.content_hash)
    path = rig.source_path.resolve().relative_to(vehicle_asset_root(record.source_path.resolve()))
    if type(fit_cargo_body) is not bool:
        raise ValueError("fit_cargo_body must be a boolean.")
    if fit_cargo_body:
        _fit_cargo_body(world, actor, definition)
    actor.pop("vehicle_rig", None)
    actor["vehicle_rig_source"] = {"asset_id": rig.asset_id, "path": path.as_posix()}
    actor["create_wheel_meshes"] = create_wheel_meshes
    if wheel_bindings is not None:
        actor["vehicle_wheel_bindings"] = dict(wheel_bindings)
    assigned = actor.get("vehicle_wheel_bindings", {})
    for wheel in definition["wheels"]:
        target = assigned.get(wheel["wheel_id"], wheel["mesh_binding"])
        if target and _chassis(world, target).get("editor_locked"):
            raise ValueError(f"Wheel actor {target!r} is locked.")
    for targets in definition.get("linkage", {}).get("bindings", {}).values():
        for target in targets.values():
            if _chassis(world, target).get("editor_locked"):
                raise ValueError(f"Mechanical link actor {target!r} is locked.")
    # Honor explicit graph settings, including optional finish triggers.
    graphs = _runtime_graphs(document.metadata, world)
    if not any(phase == "tick" and node.get("operation") == "vehicle.drive"
               and _graph_arguments("vehicle.drive", node)[:1] == [actor_name] for phase, node in graphs):
        world.setdefault("tick", []).append({
            "node_id": f"drive_{actor.get('entity_id') or actor_name}", "operation": "vehicle.drive",
            "arguments": [actor_name, 32., 14., 22., 85., 1.2, 40.],
        })
    world.setdefault("input_bindings", {}).setdefault("reverse", "R")
    document.metadata["runtime_world"] = world
    with TemporaryDirectory(dir=api.project_root) as work:
        product = compile_tcscene_for_runtime(record.source_path, Path(work) / "rig.tcruntime",
                                             _document=document, _blobs=blobs)
        if product.warnings:
            raise ValueError("Vehicle level did not compile cleanly. " + "; ".join(product.warnings[:6]))
        if not any(line.startswith("VEHICLERIG\t" + _encode(actor_name) + "\t")
                   for line in product.runtime_manifest.read_text(encoding="utf8").splitlines()):
            raise ValueError("The chassis is excluded from runtime. Enable participation in Play.")
    api.level_authoring._save(record, document, blobs, mesh=rig, mesh_slot=f"vehicle_rig:{actor_name}")
    return {"level_asset_id": record.asset_id, "actor_name": actor_name, "rig_asset_id": rig.asset_id,
            "wheel_ids": [wheel["wheel_id"] for wheel in definition["wheels"]], "path": str(record.source_path)}


def capture_vehicle_motion(api, level_asset_id, actor_name, segments, **checks):
    """Return a 60 Hz local wheel take, the effective definition and independent checks."""
    from ..integration.vehicle_motion_review import review_vehicle_motion

    record, document, blobs, world = api.level_authoring._load(level_asset_id)
    lines, ticks = encode_replay_inputs(segments)
    staged = copy.deepcopy(world)
    prepare_vehicle_rigs(record.source_path, staged, staged["entities"], _runtime_graphs(document.metadata, staged))
    definition = _chassis(staged, actor_name).get("vehicle_rig")
    if not definition:
        raise ValueError(f"{actor_name} has no Vehicle Rig.")
    with TemporaryDirectory(dir=api.project_root) as work:
        folder = Path(work)
        trace = folder / "vehicle.jsonl"
        product = compile_tcscene_for_runtime(record.source_path, folder / "take.tcruntime",
                                             _document=document, _blobs=blobs)
        if product.warnings:
            raise ValueError("; ".join(product.warnings[:6]))
        result = run_native_replay(_resolve_player_executable(None), product.runtime_manifest, folder,
                                   lines, ticks, trace_events=False, level_asset_id=level_asset_id,
                                   vehicle_trace=trace)
        with trace.open(encoding="utf-8") as stream:
            frames = [row for row in map(json.loads, stream) if row["chassis"] == actor_name]
    if len(frames) != ticks or any(row["frame"] != i for i, row in enumerate(frames, start=1)):
        raise RuntimeError("Vehicle take is incomplete or out of order.")
    # Derive grip from the level independently of what the player reported.
    colliders = {actor["name"]: actor["collider"].get("ground_response")
                 for actor in staged["entities"] if isinstance(actor.get("collider"), dict)}
    checks["ground_responses"] = colliders
    review = review_vehicle_motion(definition, frames, **checks)
    return {"definition": definition, "frames": frames, "review": review, "profile": result["profile"]}
