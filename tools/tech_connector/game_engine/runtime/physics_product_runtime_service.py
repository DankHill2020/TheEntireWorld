"""Deterministic runtime semantics for reusable physics products."""

from __future__ import annotations

from copy import deepcopy
import math
from typing import Any, Mapping

from .fracture_collection import evaluate_fracture, sample_field, damage_threshold


def execute_physics_product(type_id: str, properties: Mapping[str, Any], context: Mapping[str, Any] | None = None,
                            *, collection: Mapping[str, Any] | None = None) -> dict[str, Any]:
    values = deepcopy(dict(properties or {})); runtime = deepcopy(dict(context or {})); resolved = str(type_id).casefold()
    handlers = {"tc.collision_profile": _collision, "tc.collision_channel_set": _channels,
                "tc.physical_material_mask": _material_mask, "tc.joint_profile": _joint,
                "tc.destructible_asset": _destructible, "tc.fracture_collection": evaluate_fracture,
                "tc.physics_field": sample_field, "tc.vehicle_tire": _tire,
                "tc.vehicle_drive_profile": _drive, "tc.buoyancy_profile": _buoyancy}
    handler = handlers.get(resolved)
    if handler is None: raise ValueError(f"No portable physics runtime is registered for {type_id}.")
    outcome = handler(values, runtime, collection) if handler is _destructible else handler(values, runtime)
    return {"schema": "tech_connector.physics_product_execution.v1", "type_id": resolved,
            "status": "succeeded", "runtime_state": runtime, "execution_scope": "property_evaluation",
            "scene_modified": False, **outcome}


def _vec3(value: Any) -> list[float]:
    row = list(value or (0, 0, 0)); row += [0.0] * (3 - len(row)); return [float(v) for v in row[:3]]


def _collision(values, runtime):
    channel = str(runtime.get("channel") or "default"); response = str(dict(values.get("channel_responses") or {}).get(channel, values.get("default_response") or "block"))
    return {"channel": channel, "response": response, "query_enabled": bool(values.get("query")), "simulation_enabled": bool(values.get("simulation"))}


def _channels(values, runtime):
    rows = {str(row.get("name")): deepcopy(dict(row)) for row in values.get("channels") or () if isinstance(row, Mapping)}; name = str(runtime.get("channel") or "")
    return {"channels": rows, "channel": rows.get(name), "presets": deepcopy(list(values.get("presets") or ()))}


def _material_mask(values, runtime):
    index = int(runtime.get("mask_index", 0)); materials = [dict(row) for row in values.get("materials") or () if isinstance(row, Mapping)]; match = next((row for row in materials if int(row.get("index", -1)) == index), None)
    return {"mask_index": index, "material": deepcopy(match), "uv_channel": int(values.get("uv_channel") or 0)}


def _joint(values, runtime):
    drive = dict(values.get("drive") or {}); current = float(runtime.get("position", 0.0)); target = float(runtime.get("target", drive.get("target", 0.0))); force = (target - current) * float(drive.get("strength", 0.0)) - float(runtime.get("velocity", 0.0)) * float(drive.get("damping", 0.0)); limit = abs(float(drive.get("force_limit", force)))
    return {"joint_type": str(values.get("joint_type") or "six_dof"), "drive_force": max(-limit, min(limit, force)), "limits": deepcopy(dict(values.get("limits") or {})), "break_thresholds": deepcopy(dict(values.get("break_thresholds") or {}))}


def _destructible(values, runtime, collection):
    if collection is None:
        raise ValueError("Resolve the fracture collection through the physics product service before execution.")
    threshold = damage_threshold(values)
    outcome = evaluate_fracture(collection, runtime, threshold_floor=threshold)
    return {**outcome, "damage": max(outcome["fracture_state"]["damage_by_piece"].values()),
            "threshold": threshold, "fracture_collection_asset_id": values["fracture_collection_asset_id"]}


def _tire(values, runtime):
    slip = max(0.0, float(runtime.get("slip", 0.0))); curve = sorted((float(row[0]), float(row[1])) for row in values.get("friction_curve") or () if isinstance(row, (list, tuple)) and len(row) >= 2)
    coefficient = curve[-1][1] if curve else 0.0
    for (x0, y0), (x1, y1) in zip(curve, curve[1:]):
        if x0 <= slip <= x1: coefficient = y0 if x1 == x0 else y0 + (y1 - y0) * (slip - x0) / (x1 - x0); break
    load = max(0.0, float(runtime.get("normal_load", 1.0))); return {"friction": coefficient * load ** float(values.get("load_sensitivity") or 1.0), "radius": float(values.get("radius") or 0), "width": float(values.get("width") or 0)}


def _drive(values, runtime):
    engine = dict(values.get("engine") or {}); transmission = dict(values.get("transmission") or {}); rpm = max(0.0, float(runtime.get("rpm", engine.get("idle_rpm", 800.0)))); throttle = max(0.0, min(1.0, float(runtime.get("throttle", 0.0)))); torque = float(engine.get("torque", engine.get("maximum_torque", 400.0))) * throttle; gear = int(runtime.get("gear", 1)); ratios = list(transmission.get("ratios") or (1.0,)); ratio = float(ratios[max(0, min(len(ratios) - 1, gear - 1))]) if ratios else 1.0
    return {"rpm": rpm, "gear": gear, "engine_torque": torque, "wheel_torque": torque * ratio * float(transmission.get("final_drive", 1.0)), "tire_asset_ids": list(map(str, values.get("tire_asset_ids") or ()))}


def _buoyancy(values, runtime):
    water = float(runtime.get("water_height", 0.0)); position = _vec3(runtime.get("position")); density = float(values.get("density") or 1.0); force = 0.0; submerged = 0
    for row in values.get("pontoons") or ():
        if not isinstance(row, Mapping): continue
        offset = _vec3(row.get("position")); radius = max(0.0, float(row.get("radius", 1.0))); depth = water - (position[1] + offset[1]); fraction = max(0.0, min(1.0, depth / max(radius * 2, 1e-9) + 0.5)); submerged += int(fraction > 0); force += fraction * float(row.get("coefficient", 1.0)) * density * 9.81
    return {"buoyant_force": force, "submerged_pontoons": submerged, "linear_drag": float(values.get("linear_drag") or 0), "angular_drag": float(values.get("angular_drag") or 0)}


__all__ = ["execute_physics_product"]
