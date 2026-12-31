"""Compile portable wheel definitions into physical rigs and driven mesh bindings."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from .player_record_values import _encode, _flag, _real
from .tc_vehicle_dynamics_service import normalize_vehicle_rig


def read_vehicle_asset(path: Path, asset_id: str, *, expected_hash: str = "") -> tuple[dict, str]:
    """Read the registered definition. A moved or replaced asset must be rebound."""
    from ..assets.asset_metadata_service import read_asset_metadata

    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if expected_hash and digest != expected_hash:
        raise ValueError("The vehicle rig changed on disk. Refresh the asset before binding.")
    identity = read_asset_metadata(path)
    payload = json.loads(data)
    if (not identity or identity.get("asset_id") != asset_id or identity.get("type_id") != "tc.vehicle_rig"
            or not isinstance(payload, dict) or payload.get("type_id") != "tc.vehicle_rig"):
        raise ValueError(f"Vehicle rig identity changed. Rebind {path.name}.")
    return normalize_vehicle_rig(payload.get("properties")), digest


def vehicle_asset_root(scene: Path) -> Path:
    for parent in scene.parents:
        if parent.name.casefold() == "assets":
            return parent
    raise ValueError("Save the level under the project's Assets folder before linking a rig.")


def _load_link(scene: Path, link: Mapping[str, Any], runtime: dict) -> dict:
    root = vehicle_asset_root(scene)
    relative = Path(link["path"])
    source = (root / relative).resolve()
    if (relative.is_absolute() or root not in source.parents
            or not source.name.casefold().endswith(".vehicle.tcasset")):
        raise ValueError("Expected a Vehicle Rig inside the level's Assets folder.")
    rig, digest = read_vehicle_asset(source, link["asset_id"])
    # Retain the dependency for PIE cache invalidation. The player consumes
    # compiled wheel records and never reads back the authoring JSON.
    runtime["assets"] = [*runtime.get("assets", ()), {
        "type": "vehicle_rig", "source": str(source), "content_hash": digest,
    }]
    return rig


def _wheel_mesh(chassis: str, wheel: dict, chassis_mesh: str = "") -> dict:
    x, y, z = wheel["mount_position"]
    from ..assets.material_asset_service import HARD_SURFACE_PRESETS, material_finish

    diameter = wheel["radius"] * 2
    # The starter wheel's tread spans +/-0.202142857 along the axle.
    # Its protruding hub cap is outside the tire section.
    width_scale = wheel["tire_width"] / .404285714 if "tire_width" in wheel else diameter
    side = "left" if x < 0 else "right"
    art = Path(__file__).resolve().parents[1] / "assets" / "starter_template_art"
    mesh = art / f"summit_wheel_{side}_v1.obj"
    body = Path(chassis_mesh).name
    legacy = body in {"summit_chassis_v1.obj", "summit_pixel_chassis_v1.obj"}
    if body == "summit_chassis_v2.obj" or (not legacy and wheel.get("radial_stiffness")):
        candidate = art / f"summit_wheel_{side}_v2.obj"
        if candidate.is_file():
            mesh = candidate
    if body == "summit_hauler_paint_v1.obj":
        candidate = art / f"summit_hauler_wheel_{side}_v1.obj"
        if candidate.is_file():
            mesh = candidate
    wheel["mesh_binding"] = f"{chassis}.{wheel['wheel_id']}"
    return {
        "name": wheel["mesh_binding"], "role": "vehicle_wheel",
        "transform": {"position": [x, y - wheel["suspension_rest_length"], z], "scale": [width_scale, diameter, diameter]},
        "render": {
            "mesh": str(mesh), "base_color": [1., 1., 1.],
            "base_color_texture": str(art / "summit_albedo_v1.png"),
            "metallic_texture": str(art / "summit_metal_v1.png"),
            "roughness_texture": str(art / "summit_rough_v1.png"),
            "metallic": 1., "roughness": 1.,
            **material_finish(HARD_SURFACE_PRESETS["tire_rubber"], preserve_maps=True),
        },
    }


def _claim_actor(target, owner, names, claimed):
    mesh = names.get(target)
    if (target in claimed or not mesh or not mesh.get("render")
            or any(mesh.get(key) for key in ("rigid_body", "attachment", "collider", "character_controller"))):
        raise ValueError(f"{owner} requires its own unparented render actor, got {target!r}.")
    claimed.add(target)


def _bind_links(name, rig, create, entities, names, claimed):
    """Resolve artist meshes or make pivot-centred, unit-length linkage parts."""
    from .vehicle_linkage import solve_wheel_linkage

    from ..assets.material_asset_service import HARD_SURFACE_PRESETS, material_finish

    aluminum = material_finish(HARD_SURFACE_PRESETS["brushed_aluminum"])
    bindings = rig["linkage"]["bindings"]
    art = Path(__file__).resolve().parents[1] / "assets" / "starter_template_art"
    for wheel in rig["wheels"]:
        wid = wheel["wheel_id"]
        assigned = bindings.setdefault(wid, {})
        links = solve_wheel_linkage(rig, wheel)["links"]
        for role, pose in links.items():
            target = assigned.get(role)
            if not target and create:
                target = f"{name}.{wid}.{role}"
                if target in names:
                    raise ValueError(f"Bind {target} explicitly or rename that actor.")
                assigned[role] = target
                part = "wishbone" if role.endswith("_arm") else role
                color = {"wishbone": [.35, .40, .48], "tie_rod": [.86, .55, .18],
                         "halfshaft": [.24, .28, .33]}[part]
                mesh = {
                    "name": target, "role": "vehicle_link",
                    "transform": {"position": list(pose["position"]), "scale": [pose["length"], 1., 1.]},
                    "render": {"mesh": str(art / f"vehicle_{part}_v1.obj"),
                               **aluminum, "base_color": color},
                }
                entities.append(mesh)
                names[target] = mesh
            if target:
                _claim_actor(target, f"{name}.{wid}.{role}", names, claimed)


def prepare_vehicle_rigs(scene: Path, runtime: dict, entities: list[dict], graphs: list) -> None:
    """Resolve each rig once per compile, before collecting linked render assets."""
    from .player_graph_arguments import _graph_arguments

    owners = [e for e in entities if "vehicle_rig" in e or "vehicle_rig_source" in e]
    if not owners:
        return
    if (runtime.get("simulation") or {}).get("meters_per_world_unit", 1.) != 1.:
        raise ValueError("Physical vehicle rigs require one metre per world unit.")
    names = {e.get("name") or e.get("id"): e for e in entities}
    if len(names) != len(entities) or not all(names):
        raise ValueError("Vehicle levels require unique, nonempty actor names.")
    claimed = set()
    drives = []
    for phase, op in graphs:
        if phase == "tick" and op.get("operation") == "vehicle.drive":
            args = _graph_arguments("vehicle.drive", op)
            if len(args) >= 7:
                drives.append(args[0])
    for actor in owners:
        name = actor.get("name")
        if not name or drives.count(name) != 1:
            raise ValueError(f"{name} requires exactly one vehicle.drive tick operation.")
        if "vehicle_rig_source" in actor:
            if "vehicle_rig" in actor:
                raise ValueError(f"{name} has both a linked and inline vehicle rig.")
            rig = _load_link(scene, actor["vehicle_rig_source"], runtime)
        else:
            rig = normalize_vehicle_rig(actor["vehicle_rig"])
        body = actor.get("rigid_body")
        if not body or body.get("kinematic") or not body.get("dynamic", True) or actor.get("attachment"):
            raise ValueError(f"{name} must have a dynamic rigid body.")
        if any(abs(v - 1.) > 1e-6 for v in actor.get("transform", {}).get("scale", (1.,) * 3)):
            raise ValueError(f"Apply {name}'s scale before binding a rig. Wheel dimensions are in metres.")
        actor["rigid_body"] = dict(body, mass=rig["mass"])
        # A saved chassis label can refer to a DCC namespace. Resolve only this instance.
        if rig["chassis_binding"]:
            rig["chassis_binding"] = name
        actor["vehicle_rig"] = rig
        overrides = actor.get("vehicle_wheel_bindings", {})
        if not isinstance(overrides, Mapping) or set(overrides) - {w["wheel_id"] for w in rig["wheels"]}:
            raise ValueError(f"Check wheel binding IDs on {name}.")
        for w in rig["wheels"]:
            wid = w["wheel_id"]
            target = overrides.get(wid, w["mesh_binding"])
            if not isinstance(target, str) or target.strip() != target:
                raise ValueError(f"Invalid wheel actor for {wid}.")
            w["mesh_binding"] = target
            mask = w["collision_mask"]
            if mask not in ("world_static", "all") and not mask.isdecimal():
                raise ValueError(f"{wid} needs world_static, all or a numeric collision mask in Garden.")
            if not target and actor.get("create_wheel_meshes"):
                mesh = _wheel_mesh(name, w, str((actor.get("render") or {}).get("mesh", "")))
                target = mesh["name"]
                if target in names:
                    raise ValueError(f"{target} already exists. Bind the existing wheel explicitly.")
                entities.append(mesh)
                names[target] = mesh
            if not target:
                continue
            _claim_actor(target, f"{name}.{wid}", names, claimed)
        if "linkage" in rig:
            _bind_links(name, rig, actor.get("create_wheel_meshes"), entities, names, claimed)


def vehicle_records(name: str, rig: Mapping[str, Any]) -> list[str]:
    """Emit a single chassis and its wheels in authored order, keyed by stable ID."""
    chassis = _encode(name)
    records = ["\t".join(("VEHICLERIG", chassis, str(rig["version"]),
                          *(_real(rig[key]) for key in ("mass", "maximum_steer_angle", "engine_force",
                                                       "rolling_resistance", "aerodynamic_drag", "anti_roll_stiffness")),
                          *map(_real, rig["center_of_mass_offset"])))]
    if "drivetrain" in rig:
        from .vehicle_drivetrain import DRIVETRAIN_FIELDS

        drive = rig["drivetrain"]
        gears, curve = drive["forward_gears"], drive["torque_curve"]
        records.append("\t".join(("VEHICLEDRIVE", chassis, *(_real(drive[key]) for key in DRIVETRAIN_FIELDS),
                                  str(len(gears)), *map(_real, gears), str(len(curve)),
                                  *(_real(value) for pair in curve for value in pair))))
    fields = ("slip_limit", "slip_restore", "min_speed", "release_rate", "apply_rate")
    for key, record in (("abs", "VEHICLEABS"), ("traction_control", "VEHICLETCS")):
        if key in rig:
            records.append("\t".join((record, chassis, *(_real(rig[key][k]) for k in fields))))
    if "torque_split" in rig:
        split = rig["torque_split"]
        locked = split.get("center_locked") or any(axle.get("locked") for axle in split["axles"])
        row = ["VEHICLELOCKS" if locked else "VEHICLESPLIT", chassis, _real(split["center_lock"])]
        if locked:
            row.append(_flag(split.get("center_locked", False)))
        for axle in split["axles"]:
            row.extend((_encode(axle["axle"]), _real(axle["share"]), _real(axle["lock"])))
            if locked:
                row.append(_flag(axle.get("locked", False)))
        records.append("\t".join(row))
    geometry = rig.get("linkage")
    if geometry:
        from .vehicle_linkage import LINKAGE_FIELDS

        records.append("\t".join(("VEHICLELINKAGE", chassis, *(_real(geometry[key]) for key in LINKAGE_FIELDS))))
    for wheel in rig["wheels"]:
        records.append("\t".join((
            "VEHICLEWHEEL", chassis, _encode(wheel["wheel_id"]), *map(_real, wheel["mount_position"]),
            *(_real(wheel[key]) for key in ("radius", "suspension_rest_length", "suspension_travel",
                                           "spring_stiffness", "spring_damping")),
            _flag(wheel["steerable"]), _flag(wheel["driven"]), _real(wheel["brake_torque"]),
            _encode(wheel["axle"]), _encode(wheel["collision_mask"]), _encode(wheel["mesh_binding"]),
            *([_real(wheel["radial_stiffness"])] if wheel.get("radial_stiffness") else []),
            *([_real(wheel[key]) for key in ("tire_width", "pressure_kpa", "reference_pressure_kpa")]
              if wheel.get("pressure_kpa") else []),
        )))
    if geometry:
        for wheel in rig["wheels"]:
            wid = wheel["wheel_id"]
            for role, target in sorted(geometry["bindings"].get(wid, {}).items()):
                records.append("\t".join(("VEHICLELINK", chassis, _encode(wid), role, _encode(target))))
    return records
