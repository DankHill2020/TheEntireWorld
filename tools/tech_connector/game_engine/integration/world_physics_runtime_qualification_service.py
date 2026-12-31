"""Executable TC-native qualification for reusable world and physics products."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import time
from typing import Any

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.physics_product_service import PHYSICS_PRODUCT_TYPES
from tech_connector.game_engine.runtime.tc_buoyancy_runtime_service import BuoyancyPontoon, evaluate_buoyancy
from tech_connector.game_engine.runtime.tc_ocean_surface_service import create_ocean_surface
from tech_connector.game_engine.runtime.tc_simulation_service import create_breakable_solid_from_geometry
from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import (
    VehicleControlInput, VehicleDynamicsRuntime, vehicle_rig_preset,
)
from tech_connector.game_engine.runtime.world_streaming_runtime_service import (
    StreamingCellState, StreamingSource, WorldStreamingRuntime,
)


WORLD_PHYSICS_RUNTIME_QUALIFICATION_SCHEMA = "tech_connector.world_physics_runtime_qualification.v1"


def _test_glass_impacts():
    """Measure separation across a welded edge under a light and a strong strike."""
    vertices = ((-1., .5, -1.), (1., .5, -1.), (0., .5, 1.), (0., 2., 0.))
    faces = ((0, 1, 2), (0, 3, 1), (1, 3, 2), (2, 3, 0))
    observations = {}
    for case, speed in (("light", .1), ("strong", 50.)):
        glass = create_breakable_solid_from_geometry(vertices, faces, material="glass")
        bonds = [row for row in glass.constraints if row.constraint_type == "fracture_bond"]
        impacted = glass.surface_faces[0]
        other = glass.surface_faces[1]
        for index in impacted:
            glass.particles[index].velocity = (speed, 0., 0.)
        for _ in range(4):
            glass.step(1. / 60.)
        observations[case] = {
            "initial_speed": speed, "bonds": len(bonds), "broken": sum(not row.enabled for row in bonds),
            "gap": math.dist(glass.particles[impacted[0]].position, glass.particles[other[0]].position),
            "piece_count": len(glass.surface_faces),
            "finite": all(math.isfinite(x) for p in glass.particles for x in (*p.position, *p.velocity)),
        }
    light, strong = observations["light"], observations["strong"]
    return {
        "fracture_bonds": light["bonds"] == strong["bonds"] > 0,
        "piece_topology": light["piece_count"] == strong["piece_count"] == len(faces),
        "solver_finite": light["finite"] and strong["finite"],
        "light_impact_intact": light["broken"] == 0 and light["gap"] < .001,
        "strong_impact_broke_bonds": 0 < strong["broken"] < strong["bonds"],
        "shard_separated": strong["gap"] > .1,
    }, observations


def qualify_world_physics_runtime(
    source_root: str | Path, output_root: str | Path, *, maximum_total_seconds: float = 15.0,
    include_native_player: bool = True,
) -> dict[str, Any]:
    source = Path(source_root).expanduser().resolve()
    output = Path(output_root).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    workspace = output / "workspace"; api = TCEditorAPI(workspace); started = time.perf_counter()
    mesh = api.create_asset("tc.data", "QualificationMesh", folder="Assets/Qualification")
    texture = api.create_asset("tc.data", "QualificationMask", folder="Assets/Qualification")
    physical = api.create_asset("tc.physical_material", "QualificationRubber", folder="Assets/Qualification")
    spline = api.create_world_asset("tc.spline_asset", "QualificationShore", properties={
        "points": [{"position": [-10, 0, 0]}, {"position": [10, 0, 0]}],
    })
    water = api.create_world_asset("tc.water_body", "QualificationWater", properties={
        "shape": "lake", "spline_asset_id": spline.asset_id, "depth": 200.0,
    })
    products = [
        api.create_physics_product("tc.collision_profile", "Collision", properties={"default_response": "block", "channel_responses": {"Camera": "ignore"}}),
        api.create_physics_product("tc.collision_channel_set", "Channels", properties={"channels": [{"name": "World"}, {"name": "Pawn"}]}),
        api.create_physics_product("tc.physical_material_mask", "SurfaceMask", properties={"texture_asset_id": texture.asset_id, "materials": [{"index": 0, "physical_material_asset_id": physical.asset_id}]}),
        api.create_physics_product("tc.joint_profile", "SuspensionJoint", properties={"joint_type": "six_dof", "limits": {"linear_y": [-0.2, 0.2]}}),
    ]
    fracture = api.create_physics_product("tc.fracture_collection", "Fracture", properties={
        "source_mesh_asset_id": mesh.asset_id,
        "pieces": [
            {"id": "base", "position": [0., 0., 0.], "anchored": True, "neighbors": ["pier", "side"]},
            {"id": "pier", "position": [0., 1., 0.], "neighbors": ["cap"]},
            {"id": "cap", "position": [0., 2., 0.]},
            {"id": "side", "position": [2., 1., 0.]},
        ],
        "clusters": [{"id": "root", "children": ["base", "pier", "cap", "side"]}],
    }); products.append(fracture)
    wall = api.create_physics_product("tc.destructible_asset", "Destructible", properties={
        "source_mesh_asset_id": mesh.asset_id, "fracture_collection_asset_id": fracture.asset_id,
        "damage": {"threshold": 10.0},
    })
    field = api.create_physics_product("tc.physics_field", "ImpactField", properties={
        "field_type": "strain", "shape": {"type": "sphere", "origin": [0., 1., 0.], "radius": .75},
        "parameters": {"magnitude": 12.},
    })
    products.extend([wall, field])
    tire = api.create_physics_product("tc.vehicle_tire", "RoadTire", properties={
        "radius": 0.34, "width": 0.22, "friction_curve": [[0.0, 1.0], [1.0, 0.9]],
    }); products.append(tire)
    products.append(api.create_physics_product("tc.vehicle_drive_profile", "RoadDrive", properties={
        "tire_asset_ids": [tire.asset_id], "engine": {"maximum_rpm": 7000, "peak_torque": 480},
        "transmission": {"ratios": [3.2, 2.1, 1.4, 1.0]}, "differential": {"layout": "rear"},
    }))
    products.append(api.create_physics_product("tc.buoyancy_profile", "Boat", properties={
        "density": 1.0, "pontoons": [{"id": "left", "position": [-0.8, 0, 0], "radius": 0.5},
                                       {"id": "right", "position": [0.8, 0, 0], "radius": 0.5}],
        "linear_drag": 1.2, "angular_drag": 0.8, "water_body_asset_id": water.asset_id,
    }))

    rows: list[dict[str, Any]] = []
    for product in products:
        record = api.database.asset(product.asset_id); assert record is not None
        issues = api.validate_physics_product(product.asset_id)
        first = api.cook_physics_product(product.asset_id).path.read_bytes()
        second = api.cook_physics_product(product.asset_id).path.read_bytes()
        checks = {"validation": not any(row.get("severity") == "error" for row in issues),
                  "deterministic_cook": first == second}
        rows.append({"asset_id": product.asset_id, "type_id": record.asset_type,
                     "status": "passed" if all(checks.values()) else "blocked", "checks": checks,
                     "cook_sha256": hashlib.sha256(first).hexdigest()})

    ocean = create_ocean_surface("open_ocean", seed=17, wave_count=8)
    before = ocean.sample(0.0, 0.0); ocean.add_wake((0.0, 0.0), (2.0, 0.0), radius=1.5, strength=0.6)
    ocean.step(1.0 / 30.0); after = ocean.sample(0.0, 0.0); patch = ocean.mesh_patch(rows=8, columns=8)
    pontoons = (BuoyancyPontoon("left", (-0.8, 0.0, 0.0), 0.5), BuoyancyPontoon("right", (0.8, 0.0, 0.0), 0.5))
    buoyancy = evaluate_buoyancy(pontoons, body_position=(0.0, -0.25, 0.0), center_of_mass=(0.0, 0.0, 0.0),
                                 linear_velocity=(0.0, 0.0, 0.0), angular_velocity=(0.0, 0.0, 0.0),
                                 water_sampler=ocean.sample, density=1.0, linear_drag=1.2, angular_drag=0.8)
    water_checks = {"surface_changes": before.position != after.position, "wake_retained": len(ocean.wakes) == 1,
                    "patch_geometry": len(patch["vertices"]) == 64 and len(patch["triangles"]) == 98,
                    "buoyancy_force": buoyancy.total_force[1] > 0.0 and all(row.submerged_fraction > 0.0 for row in buoyancy.samples)}

    def ground(origin, _direction, maximum_distance, _mask):
        if not 0 <= origin[1] <= maximum_distance:
            return None
        return {"distance": origin[1], "collider": "ground"}

    vehicle_checks = {}
    for axle_count in (2, 3):
        definition = vehicle_rig_preset(axle_count)
        vehicle = VehicleDynamicsRuntime.from_definition(definition).step_definition(
            (0.0, 0.0, 0.0), (0.0, 0.0, 4.0), VehicleControlInput(throttle=1.0, steering=0.4),
            ground, delta_time=1.0 / 60.0,
        )
        steering = [wheel.steering_angle for wheel in vehicle.wheels if wheel.steering_angle]
        prefix = "" if axle_count == 2 else "six_wheel_"
        vehicle_checks.update({
            prefix + "all_wheels_grounded": vehicle.grounded_wheels == 2 * axle_count,
            prefix + "drive_force": sum(row.drive_force for row in vehicle.wheels) > 0.0,
            prefix + "steering": len(steering) == 2 and max(steering) > min(steering) > 0.0
            and vehicle.total_torque[1] > 0.0,
            prefix + "animation": all(
                abs(row.center_world[1] - wheel["radius"]) < 1e-6 and row.spin_angle > 0
                for row, wheel in zip(vehicle.wheels, definition["wheels"])
            ),
            prefix + "finite": all(math.isfinite(value) for value in (*vehicle.total_force, *vehicle.total_torque)),
        })

    destruction_checks, glass = _test_glass_impacts()
    tap = api.execute_physics_product(wall.asset_id, context={"damage": 2., "piece_id": "pier"})
    strike = api.execute_physics_product(wall.asset_id, context={
        "field_asset_id": field.asset_id, "fracture_state": tap["fracture_state"],
    })
    after = api.execute_physics_product(wall.asset_id, context={"fracture_state": strike["fracture_state"]})
    destruction_checks.update(
        below_threshold=not tap["broken"], localized_release=strike["released_piece_ids"] == ["cap", "pier"],
        support_loss={e["piece_id"]: e["reason"] for e in strike["break_events"]} ==
                     {"cap": "lost_support", "pier": "threshold"},
        no_duplicate_events=not after["break_events"] and after["fracture_state"] == strike["fracture_state"],
    )

    cells = [StreamingCellState(f"cell_{index}", (index * 100.0, 0.0, index * 100.0 + 90.0, 90.0), 4.0)
             for index in range(4)]
    streaming = WorldStreamingRuntime(cells, maximum_loaded_cells=2, memory_mb=8.0, maximum_requests=1, unload_hysteresis_frames=1)
    first_stream = streaming.tick([StreamingSource("player", (0.0, 0.0), 500.0, priority=100)])
    second_stream = streaming.tick([StreamingSource("player", (0.0, 0.0), 500.0, priority=100)])
    streaming.tick([]); final_stream = streaming.tick([])
    streaming_checks = {"request_budget": len(first_stream.loaded) == 1 and len(second_stream.loaded) == 1,
                        "cell_budget": len(second_stream.resident) <= 2, "memory_budget": second_stream.memory_mb <= 8.0,
                        "unloads": bool(final_stream.unloaded)}

    runtime_checks = {"vehicle": vehicle_checks, "destruction": destruction_checks, "water_buoyancy": water_checks,
                      "streaming": streaming_checks}
    native_physics: dict[str, Any]
    if include_native_player:
        try:
            from tech_connector.game_engine.runtime.tc_physics_stress_service import qualify_physics_stress_scenarios
            native_physics = qualify_physics_stress_scenarios(
                count=128, frames=45, warmup_frames=5, target_frame_ms=16.6667,
                maximum_joint_position_error=5.0,
            )
        except Exception as exc:
            native_physics = {"qualified": False, "error": str(exc)}
    else:
        native_physics = {"qualified": None, "status": "not_run"}
    elapsed = time.perf_counter() - started
    passed = (len(rows) == len(PHYSICS_PRODUCT_TYPES) and all(row["status"] == "passed" for row in rows)
              and all(all(group.values()) for group in runtime_checks.values())
              and (not include_native_player or bool(native_physics.get("qualified")))
              and elapsed <= float(maximum_total_seconds))
    receipt = {"schema": WORLD_PHYSICS_RUNTIME_QUALIFICATION_SCHEMA, "status": "passed" if passed else "blocked",
               "verified_at": datetime.now(timezone.utc).isoformat(), "source_root": str(source),
               "elapsed_seconds": round(elapsed, 6), "maximum_total_seconds": float(maximum_total_seconds),
               "physics_products": rows, "runtime_checks": runtime_checks, "native_physics": native_physics,
               "destruction_evidence": {"backend": "tc_runtime_python", "native_fracture_verified": False,
                                        "glass_impacts": glass, "collection_events": strike["break_events"]},
               "qualified_runtimes": ["tc_runtime_python"] + (["tc_player_windows"] if native_physics.get("qualified") else []),
               "external_targets": {
                   target: {"status": "not_run", "reason": "Requires the target runtime and adapter in this qualification environment."}
                   for target in ("unreal", "unity", "godot", "blender", "maya", "houdini")
               }}
    report = output / "world_physics_runtime_qualification.json"; temporary = report.with_suffix(".tmp")
    temporary.write_text(json.dumps(receipt, indent=2, sort_keys=True), encoding="utf-8"); temporary.replace(report)
    return receipt | {"report": str(report)}


__all__ = ["WORLD_PHYSICS_RUNTIME_QUALIFICATION_SCHEMA", "qualify_world_physics_runtime"]
