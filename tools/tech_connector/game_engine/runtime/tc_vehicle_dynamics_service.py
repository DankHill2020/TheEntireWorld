"""Raycast-wheel vehicle rig with deterministic suspension and control forces."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field, fields, replace
import math
from typing import Any, Callable, Mapping, Optional, Sequence

from .ground_response import normalize_ground_response
from .vehicle_drivetrain import (
    TractionControlSettings, normalize_traction_control, traction_slip, traction_multiplier, lock_torque,
    AbsSettings, TorqueSplitSettings, abs_pressure, axle_torque, normalize_abs, normalize_torque_split,
    DrivetrainSettings, DrivetrainState, TireState, evaluate, normalize_drivetrain, shift, wheel_torque,
)
from .vehicle_linkage import contact_offset, hub_axes, normalize_linkage, steering_from_rack, wheel_offset


Vector3 = tuple[float, float, float]
# Keep this runtime-evaluated type alias compatible with Maya 2023's Python 3.9.
VehicleGroundQuery = Callable[[Vector3, Vector3, float, str], Optional[Mapping[str, Any]]]


@dataclass(frozen=True)
class WheelRigSettings:
    wheel_id: str
    mount_position: Vector3
    radius: float = 0.34
    suspension_rest_length: float = 0.32
    suspension_travel: float = 0.18
    spring_stiffness: float = 32_000.0
    spring_damping: float = 4_200.0
    steerable: bool = False
    driven: bool = True
    brake_torque: float = 1_800.0
    axle: str = "rear"
    collision_mask: str = "world_static"
    mesh_binding: str = ""
    radial_stiffness: float = 0.
    tire_width: float = 0.
    pressure_kpa: float = 0.
    reference_pressure_kpa: float = 0.


@dataclass(frozen=True)
class VehicleRigSettings:
    mass: float = 1_350.0
    maximum_steer_angle: float = 32.0
    engine_force: float = 8_500.0
    rolling_resistance: float = 0.015
    aerodynamic_drag: float = 0.34
    anti_roll_stiffness: float = 7_500.0
    center_of_mass_offset: Vector3 = (0.0, -0.35, 0.0)


@dataclass(frozen=True)
class VehicleControlInput:
    throttle: float = 0.0
    steering: float = 0.0
    brake: float = 0.0
    handbrake: float = 0.0


@dataclass(frozen=True)
class WheelDynamicsResult:
    wheel_id: str
    grounded: bool
    contact_point: Vector3
    contact_normal: Vector3
    suspension_length: float
    compression: float
    suspension_force: float
    drive_force: float
    brake_force: float
    steering_angle: float
    angular_velocity: float
    collider: str = ""
    mount_world: Vector3 = (0.0, 0.0, 0.0)
    center_world: Vector3 = (0.0, 0.0, 0.0)
    spin_angle: float = 0.0
    mesh_binding: str = ""
    rack_offset: float = 0.
    camber: float = 0.
    tire: TireState | None = None
    deflection: float = 0.
    force_radius: float = 0.
    abs_pressure: float = 1.
    abs_input_pressure: float = 1.
    pressure_kpa: float = 0.
    patch_hits: int = 0
    force_patch_hits: int = 0
    force_load_n: float = 0.
    patch_width_m: float = 0.
    patch_length_m: float = 0.
    patch_area_m2: float = 0.
    ground_grip: float = 1.
    force_surface: str = ""


@dataclass(frozen=True)
class VehicleDynamicsFrame:
    wheels: tuple[WheelDynamicsResult, ...]
    total_force: Vector3
    total_torque: Vector3
    grounded_wheels: int
    speed: float
    gearbox: DrivetrainState | None = None
    step_seconds: float = 0.
    brake: float = 0.
    handbrake: float = 0.

    def to_dict(self) -> dict[str, Any]:
        wheels = [asdict(wheel) for wheel in self.wheels]
        if self.gearbox is None:
            for wheel in wheels:
                del wheel["tire"]
        result = {
            "wheels": wheels,
            "total_force": self.total_force,
            "total_torque": self.total_torque,
            "grounded_wheels": self.grounded_wheels,
            "speed": self.speed,
        }
        if self.gearbox is not None:
            result.update(gearbox=asdict(self.gearbox), step_seconds=self.step_seconds,
                          brake=self.brake, handbrake=self.handbrake)
        return result


@dataclass
class VehicleDynamicsRuntime:
    settings: VehicleRigSettings = field(default_factory=VehicleRigSettings)
    _previous_lengths: dict[str, float] = field(default_factory=dict)
    _wheel_angular_velocity: dict[str, float] = field(default_factory=dict)
    _spin: dict[str, float] = field(default_factory=dict)
    wheels: tuple[WheelRigSettings, ...] = ()
    linkage: Mapping[str, Any] | None = None
    drivetrain: DrivetrainSettings | None = None
    gearbox: DrivetrainState = field(default_factory=DrivetrainState)
    _scrub_watts: float = 0.
    abs: AbsSettings | None = None
    torque_split: TorqueSplitSettings | None = None
    _pressures: dict[str, float] = field(default_factory=dict)
    traction_control: TractionControlSettings | None = None

    @classmethod
    def from_definition(cls, properties: Mapping[str, Any]) -> VehicleDynamicsRuntime:
        rig = normalize_vehicle_rig(properties)
        settings = {item.name: rig[item.name] for item in fields(VehicleRigSettings)}
        settings["center_of_mass_offset"] = tuple(settings["center_of_mass_offset"])
        return cls(
            settings=VehicleRigSettings(**settings),
            wheels=tuple(_wheel_settings(row) for row in rig["wheels"]),
            linkage=rig.get("linkage"),
            abs=AbsSettings(**rig["abs"]) if "abs" in rig else None,
            traction_control=TractionControlSettings(**rig["traction_control"]) if "traction_control" in rig else None,
            torque_split=TorqueSplitSettings(**rig["torque_split"]) if "torque_split" in rig else None,
            drivetrain=DrivetrainSettings(**rig["drivetrain"]) if "drivetrain" in rig else None,
        )

    def step_definition(
        self,
        chassis_position: Vector3,
        chassis_velocity: Vector3,
        controls: VehicleControlInput,
        ground_query: VehicleGroundQuery,
        *,
        delta_time: float,
        forward: Vector3 = (0.0, 0.0, 1.0),
        up: Vector3 = (0.0, 1.0, 0.0),
        angular_velocity: Vector3 = (0.0, 0.0, 0.0),
    ) -> VehicleDynamicsFrame:
        """Evaluate the loaded definition, preserving suspension and spin across frames."""
        if not self.wheels:
            raise ValueError("Load a vehicle with VehicleDynamicsRuntime.from_definition first.")
        return self.step(
            self.wheels, chassis_position, chassis_velocity, controls, ground_query,
            delta_time=delta_time, forward=forward, up=up, angular_velocity=angular_velocity,
        )

    def step(
        self,
        wheels: Sequence[WheelRigSettings],
        chassis_position: Vector3,
        chassis_velocity: Vector3,
        controls: VehicleControlInput,
        ground_query: VehicleGroundQuery,
        *,
        delta_time: float,
        forward: Vector3 = (0.0, 0.0, 1.0),
        up: Vector3 = (0.0, 1.0, 0.0),
        angular_velocity: Vector3 = (0.0, 0.0, 0.0),
    ) -> VehicleDynamicsFrame:
        """Resolve contact forces and animation in world space. Angles use radians.

        For moving grounds, return surface_velocity at the hit point, in m/s.
        """
        dt = _number(delta_time, "delta_time")
        if dt <= 0:
            raise ValueError("delta_time must be greater than zero.")
        _check_settings(self.settings)
        _check_wheels(wheels)
        position = _vec(chassis_position)
        velocity = _vec(chassis_velocity)
        angular_velocity = _vec(angular_velocity)
        up = _normalize(_vec(up), (0.0, 0.0, 0.0))
        right = _normalize(_cross(up, _vec(forward)), (0.0, 0.0, 0.0))
        if _length(right) < 0.5:
            raise ValueError("Chassis up and forward must be nonzero, nonparallel vectors.")
        forward = _cross(right, up)
        down = _scale(up, -1.0)

        def world_position(offset: Vector3) -> Vector3:
            return _add(position, _add(_scale(right, offset[0]), _add(_scale(up, offset[1]), _scale(forward, offset[2]))))

        com = world_position(self.settings.center_of_mass_offset)
        throttle = _clamp(_number(controls.throttle, "throttle"), -1.0, 1.0)
        steering = _clamp(_number(controls.steering, "steering"), -1.0, 1.0)
        brake = _clamp(_number(controls.brake, "brake"), 0.0, 1.0)
        handbrake = _clamp(_number(controls.handbrake, "handbrake"), 0.0, 1.0)
        driven_count = sum(1 for wheel in wheels if wheel.driven)
        gearbox = None
        if self.traction_control and not self.drivetrain:
            raise ValueError("Traction control requires a drivetrain.")
        if (self.torque_split or self.abs) and not self.drivetrain:
            raise ValueError("ABS and torque split require a drivetrain.")
        fixed = [wheel.mount_position[2] for wheel in wheels if not wheel.steerable]
        axle_z = sum(fixed) / len(fixed) if fixed else None
        steer = math.radians(min(89.0, self.settings.maximum_steer_angle)) * steering
        share = self.settings.mass / max(1, len(wheels))
        results: list[WheelDynamicsResult] = []
        axles: dict[str, list[int]] = {}
        surfaces: list[Vector3] = []
        total_force = (0.0, 0.0, 0.0)
        total_torque = (0.0, 0.0, 0.0)
        for wheel in wheels:
            mount = world_position(wheel.mount_position)
            side = 1 if wheel.mount_position[0] > 0. else -1
            rack = -steering * self.linkage["rack_travel"] if self.linkage and wheel.steerable else 0.
            free_angle = _steer_angle(wheel, steer, axle_z)
            raw, hit, point, normal, length, offset, deflection, hits = _cast_wheel(
                wheel, ground_query, mount, right, up, down, self.linkage, side,
                self._previous_lengths.get(wheel.wheel_id), dt, forward, free_angle, rack, share * 9.81,
            )
            center = _add(_add(mount, _scale(right, offset)), _scale(down, length))
            compression = wheel.suspension_rest_length - length
            previous = self._previous_lengths.get(wheel.wheel_id, length)
            spring = (_radial_rate(wheel, hits) * deflection if wheel.radial_stiffness else
                      wheel.spring_stiffness * compression + wheel.spring_damping * (previous - length) / dt)
            angle = (steering_from_rack(self.linkage, side, compression, rack)
                     if self.linkage and wheel.steerable else free_angle)
            grip = normalize_ground_response(raw["ground_response"])["grip"] if hit and "ground_response" in raw else 1.
            surfaces.append(_vec(raw["surface_velocity"]) if hit and "surface_velocity" in raw else (0., 0., 0.))
            axles.setdefault(wheel.axle.casefold(), []).append(len(results))
            results.append(WheelDynamicsResult(
                wheel.wheel_id, hit, point, normal, length, compression, max(0.0, spring) if hit else 0.0,
                0., 0., angle, 0., str(raw.get("collider") or "") if hit else "",
                mount, center, 0., wheel.mesh_binding, rack,
                deflection=deflection, force_radius=wheel.radius - deflection,
                pressure_kpa=wheel.pressure_kpa, patch_hits=hits, force_patch_hits=hits,
                ground_grip=grip, force_surface=str(raw.get("collider") or "") if hit else "",
            ))

        # An anti-roll bar transfers existing load. It cannot pull an unsupported tire down.
        for pair in axles.values():
            if len(pair) != 2:
                continue
            i, j = pair
            a, b = results[i], results[j]
            if not a.grounded or not b.grounded:
                continue
            transfer = self.settings.anti_roll_stiffness * (a.compression - b.compression)
            transfer = _clamp(transfer, -a.suspension_force, b.suspension_force)
            if transfer:
                results[i] = replace(a, suspension_force=a.suspension_force + transfer)
                results[j] = replace(b, suspension_force=b.suspension_force - transfer)
        grounded = 0
        use_spindle = self.drivetrain is not None or (self.linkage and (
            self.linkage.get("caster") or self.linkage.get("static_camber")
            or self.linkage.get("upper_arm_length") != self.linkage["arm_length"]
        ))
        if self.drivetrain:
            if not driven_count:
                raise ValueError("A drivetrain requires at least one driven wheel.")
            along = _dot(velocity, forward)
            if not brake and abs(along) > .25 and throttle * along < 0.:
                brake, throttle = abs(throttle), 0.
            # Sample every shaft before any wheel advances. Center coupling
            # conserves torque even with unequal axle ratios and wheel counts.
            counts, sums = {}, {}
            for wheel in wheels:
                if wheel.driven:
                    axle = wheel.axle
                    counts[axle] = counts.get(axle, 0) + 1
                    sums[axle] = sums.get(axle, 0.) + self._wheel_angular_velocity.get(wheel.wheel_id, 0.)
            driven_mean = sum(sums.values()) / driven_count
            if self.torque_split:
                splits = {split.axle: split for split in self.torque_split.axles}
                if counts.keys() != splits.keys():
                    raise ValueError("Differential layout must match the driven axles.")
                weights = {key: splits[key].share / count for key, count in counts.items()}
            else:
                weights = dict.fromkeys(counts, 1. / driven_count)
            mean_omega = sum(weights[key] * total for key, total in sums.items())
            road_omega = sum(weights[w.axle] * along / row.force_radius
                             for w, row in zip(wheels, results) if w.driven)
            rolling_force = self.settings.mass * 9.81 * self.settings.rolling_resistance
            drag_force = self.settings.aerodynamic_drag * along * along
            resistance_watts = max(0., along) * (rolling_force + drag_force) + self._scrub_watts
            gearbox = replace(self.gearbox)
            shift(self.drivetrain, gearbox, mean_omega, throttle, dt, road_omega, resistance_watts)
        contacts = []
        worst_slip = available_torque = 0.
        for i, row in enumerate(results):
            wheel = wheels[i]
            angle = row.steering_angle
            camber = 0.
            if self.linkage:
                side = 1 if wheel.mount_position[0] > 0. else -1
                x, y, z = hub_axes(self.linkage, side, row.compression, angle)[0]
                camber = -side * math.asin(_clamp(y, -1., 1.))
                spindle = _add(_scale(right, x), _add(_scale(up, y), _scale(forward, z)))
            else:
                spindle = _subtract(_scale(right, math.cos(angle)), _scale(forward, math.sin(angle)))
            normal = row.contact_normal
            heading = (_cross(spindle, normal) if use_spindle else
                       _add(_scale(forward, math.cos(angle)), _scale(right, math.sin(angle))))
            tire_right = _normalize(_cross(normal, heading), right)
            tire_forward = _cross(tire_right, normal)
            lever = _subtract(row.contact_point, com)
            relative = _subtract(_add(velocity, _cross(angular_velocity, lever)), surfaces[i])
            longitudinal = _dot(relative, tire_forward)
            lateral = _dot(relative, tire_right)
            angular = self._wheel_angular_velocity.get(row.wheel_id, 0.)
            contacts.append((lever, tire_right, tire_forward, spindle, camber, longitudinal, lateral, angular))
            if self.traction_control and wheel.driven and row.grounded:
                available_torque += self.drivetrain.friction * row.ground_grip * row.suspension_force * row.force_radius
                worst_slip = max(worst_slip, traction_slip(
                    self.traction_control, gearbox.raw_output_torque, angular, row.force_radius,
                    longitudinal, row.suspension_force,
                ))
        if self.traction_control:
            gearbox.traction_before = gearbox.traction_multiplier
            gearbox.traction_slip = worst_slip
            gearbox.traction_multiplier = traction_multiplier(
                self.traction_control, gearbox.traction_before, gearbox.raw_output_torque, worst_slip, dt,
            )
            if 0. < available_torque < abs(gearbox.raw_output_torque):
                gearbox.traction_multiplier = min(gearbox.traction_multiplier,
                                                  available_torque / abs(gearbox.raw_output_torque))
            gearbox.output_torque = gearbox.raw_output_torque * gearbox.traction_multiplier

        scrub_watts = 0.
        for i, row in enumerate(results):
            wheel = wheels[i]
            lever, tire_right, tire_forward, spindle, camber, longitudinal, lateral, angular = contacts[i]
            normal = row.contact_normal
            parking = handbrake if wheel.axle.casefold() == "rear" else 0.
            previous_pressure = self._pressures.get(row.wheel_id, 1.)
            pressure = 1.
            pedal = max(brake, parking)
            drive_force, brake_force = 0., 0.
            tire = None
            if self.drivetrain:
                torque = 0.
                if self.torque_split and wheel.driven:
                    split = splits[wheel.axle]
                    count = counts[wheel.axle]
                    torque = axle_torque(self.drivetrain, gearbox, angular, driven_count,
                                         sums[wheel.axle] / count, count, driven_mean,
                                         split.share, split.lock, self.torque_split.center_lock, dt)
                elif wheel.driven:
                    torque = wheel_torque(self.drivetrain, gearbox, angular, driven_count, dt)
                if self.abs:
                    pressure = abs_pressure(self.abs, previous_pressure, brake, angular,
                                            row.force_radius, longitudinal, row.suspension_force, dt)
                    pedal = max(parking, brake * pressure)
                tire = evaluate(
                    self.drivetrain, angular, torque, pedal * wheel.brake_torque, row.force_radius,
                    row.suspension_force, longitudinal, lateral, share, dt,
                    -math.asin(_clamp(_dot(spindle, normal), -1., 1.)), ground_grip=row.ground_grip,
                )
                angular = tire.omega
                if row.grounded:
                    drive_force = torque / row.force_radius
                    brake_force = tire.brake_torque / row.force_radius
                fx, fy = tire.longitudinal_force, tire.lateral_force
                scrub_watts += max(0., -fy * lateral)
            elif row.grounded:
                drive_force = throttle * self.settings.engine_force / driven_count if wheel.driven else 0.
                brake_limit = min(pedal * wheel.brake_torque / row.force_radius, abs(longitudinal) * share / dt)
                brake_force = -math.copysign(brake_limit, longitudinal)
                fx, fy = drive_force + brake_force, -lateral * share * min(10., 1. / dt)
                if row.ground_grip != 1.:
                    limit = row.ground_grip * row.suspension_force
                    demand = math.hypot(fx, fy)
                    if demand > limit:
                        fx, fy = fx * limit / demand, fy * limit / demand
                angular = longitudinal / row.force_radius
            else:
                angular *= max(0., 1. - pedal * dt * 8.)
            width, length, area = _footprint(wheel, row.suspension_force, row.force_patch_hits)
            results[i] = replace(
                row, patch_width_m=width, patch_length_m=length, patch_area_m2=area,
                force_load_n=row.suspension_force, drive_force=drive_force, brake_force=brake_force, angular_velocity=angular,
                spin_angle=self._spin.get(row.wheel_id, 0.) + angular * dt, camber=camber, tire=tire,
                abs_pressure=pressure, abs_input_pressure=previous_pressure,
            )
            if row.grounded:
                grounded += 1
                force = _add(_scale(normal, row.suspension_force),
                             _add(_scale(tire_forward, fx), _scale(tire_right, fy)))
                total_force = _add(total_force, force)
                total_torque = _add(total_torque, _cross(lever, force))

        if self.torque_split and (self.torque_split.center_locked or any(s.locked for s in splits.values())):
            free = dict.fromkeys(counts, 0.)
            for wheel, row in zip(wheels, results):
                if wheel.driven:
                    free[wheel.axle] += row.tire.free_omega
            mean = sum(free.values()) / driven_count
            for i, (wheel, row) in enumerate(zip(wheels, results)):
                if not wheel.driven:
                    continue
                torque = lock_torque(
                    self.drivetrain, row.tire.free_omega, free[wheel.axle] / counts[wheel.axle], mean,
                    splits[wheel.axle].locked, self.torque_split.center_locked, dt,
                )
                angular = row.tire.free_omega + dt * torque / self.drivetrain.wheel_inertia
                results[i] = replace(
                    row, tire=replace(row.tire, omega=angular, lock_torque=torque), angular_velocity=angular,
                    spin_angle=self._spin.get(row.wheel_id, 0.) + angular * dt,
                )

        speed = _length(velocity)
        total_force = _add(total_force, _scale(velocity, -self.settings.aerodynamic_drag * speed))
        if grounded:
            flat = (velocity[0], 0.0, velocity[2])
            resistance = min(self.settings.rolling_resistance * 9.81, _length(flat) / dt)
            total_force = _add(total_force, _scale(_normalize(flat, (0, 0, 0)), -self.settings.mass * resistance))
        # Commit only after all queries succeed. A failed ray query can be retried as the same frame.
        self._previous_lengths = {row.wheel_id: row.suspension_length for row in results}
        self._wheel_angular_velocity = {row.wheel_id: row.angular_velocity for row in results}
        self._pressures = {row.wheel_id: row.abs_pressure for row in results} if self.abs else {}
        self._spin = {row.wheel_id: row.spin_angle for row in results}
        if gearbox is not None:
            self.gearbox = replace(gearbox)
            self._scrub_watts = scrub_watts
        return VehicleDynamicsFrame(tuple(results), total_force, total_torque, grounded, speed, gearbox, dt, brake, handbrake)


def _radial_rate(wheel, hits=5):
    if not wheel.pressure_kpa:
        return wheel.radial_stiffness
    ratio = wheel.pressure_kpa / wheel.reference_pressure_kpa
    return wheel.radial_stiffness * (1. + .55 * (ratio - 1.)) * (hits / 5.)


def _footprint(wheel, load, hits=5):
    if not hits or load <= 0. or not wheel.pressure_kpa:
        return 0., 0., 0.
    squash = min(.25 * wheel.radius, load / _radial_rate(wheel, hits))
    chord = 2. * math.sqrt(squash * (2. * wheel.radius - squash))
    width = .85 * wheel.tire_width * (hits / 5.)
    length = min(chord, 4. * load / (math.pi * width * wheel.pressure_kpa * 1000.))
    return width, length, math.pi * width * length / 4.


def tire_footprint(wheel: Mapping, normal_load: float) -> dict[str, float]:
    """Estimate a loaded tire's flat-road contact ellipse in metres and square metres."""
    settings = _wheel_settings(wheel)
    _check_wheels([settings])
    width, length, area = _footprint(settings, _number(normal_load, "normal_load"))
    return {"width_m": width, "length_m": length, "area_m2": area}


def _tire_deflection(wheel, stroke, previous_length, dt, hits=5):
    """Solve the radial spring and damped suspension in series, including the bump stop."""
    if not wheel.radial_stiffness:
        return 0.
    rest = wheel.suspension_rest_length
    rate = wheel.spring_damping / dt if previous_length is not None else 0.
    previous = rest - previous_length if previous_length is not None else 0.
    load = wheel.spring_stiffness * stroke + rate * (stroke - previous)
    displacement = load / (_radial_rate(wheel, hits) + wheel.spring_stiffness + rate)
    maximum = _clamp(stroke + wheel.suspension_travel, 0., .25 * wheel.radius)
    return _clamp(max(stroke - min(rest, wheel.suspension_travel), displacement), 0., maximum)


def _surface_ray(wheel, query, origin, up, down, reach):
    raw = query(origin, down, reach, wheel.collision_mask)
    point = _add(origin, _scale(down, reach))
    normal, distance, hit = up, reach, False
    if raw and raw.get("hit", True):
        if "distance" not in raw and "point" not in raw:
            raise ValueError(f"Wheel {wheel.wheel_id} requires a hit distance or contact point.")
        if "point" in raw:
            point = _vec(raw["point"])
        distance = _number(raw.get("distance", _dot(_subtract(point, origin), down)), "ground distance")
        expected_point = _add(origin, _scale(down, distance))
        if "point" not in raw:
            point = expected_point
        normal = _normalize(_vec(raw.get("normal", up)), (0.0, 0.0, 0.0))
        hit = (0.0 <= distance <= reach and _dot(normal, up) > 0.0
               and _length(_subtract(point, expected_point)) <= 1e-5 * max(1.0, reach))
    if not hit:
        point = _add(origin, _scale(down, reach))
        normal = up
    return raw, hit, point, normal, distance


def _sample_patch(wheel, query, origin, right, forward, up, down, reach, center, angle, load):
    # Average the support plane only. At a road edge, include the offset
    # of the remaining contact area in the tire force's lever arm.
    width, length, area = _footprint(wheel, load)
    if not area:
        return center, 5 if center[1] else 0
    x = _scale(_subtract(_scale(right, math.cos(angle)), _scale(forward, math.sin(angle))), .25 * width)
    z = _scale(_add(_scale(forward, math.cos(angle)), _scale(right, math.sin(angle))), .25 * length)
    hits = [center] if center[1] else []
    for offset in (x, _scale(x, -1.), z, _scale(z, -1.)):
        sample = _surface_ray(wheel, query, _add(origin, offset), up, down, reach)
        if sample[1]:
            hits.append(sample)
    if not hits:
        return center, 0
    top = min(hits, key=lambda ray: ray[4])
    kept = [ray for ray in hits if abs(_dot(_subtract(ray[2], top[2]), top[3])) <= .1 * wheel.radius]
    count = len(kept)
    distance = sum(ray[4] for ray in kept) / count
    if count == 5 and abs(distance - center[4]) <= 1.e-8:
        return center, count
    point = tuple(sum(ray[2][k] for ray in kept) / count for k in range(3))
    normal = _normalize(tuple(sum(ray[3][k] for ray in kept) for k in range(3)), top[3])
    return (top[0], True, point, normal, distance), count


def _cast_wheel(wheel, query, mount, right, up, down, geometry, side, previous_length, dt,
                forward, free_angle, rack, static_load):
    """Resolve the tire ray on the suspension arc, including tilted ground.

    Intersect the arc with the local support plane, then cast again at the
    inferred offset. Only accept contacts supported by real geometry there.
    """
    limit = wheel.suspension_rest_length + wheel.suspension_travel
    reach = limit + wheel.radius
    lateral = 0.
    probes = 8 if wheel.radial_stiffness else 3
    for attempt in range(probes):
        origin = _add(mount, _scale(right, lateral))
        surface = _surface_ray(wheel, query, origin, up, down, reach)
        hits = 0
        if wheel.pressure_kpa:
            rest, travel = wheel.suspension_rest_length, wheel.suspension_travel
            center = rest + wheel.radius - surface[4] if surface[1] else 0.
            squash = _tire_deflection(wheel, center, previous_length, dt)
            load = squash * _radial_rate(wheel) if surface[1] and squash > 0. else static_load
            angle = free_angle
            if geometry and wheel.steerable:
                angle = steering_from_rack(geometry, side, _clamp(center - squash, -travel, min(rest, travel)), rack)
            surface, hits = _sample_patch(wheel, query, origin, right, forward, up, down, reach, surface, angle, load)
        raw, hit, point, normal, distance = surface
        minimum = max(0.0, wheel.suspension_rest_length - wheel.suspension_travel)
        stroke = wheel.suspension_rest_length + wheel.radius - distance
        deflection = _tire_deflection(wheel, stroke, previous_length, dt, hits) if hit else 0.
        length = _clamp(distance - wheel.radius + deflection, minimum, limit) if hit else limit
        if not geometry:
            return raw, hit, point, normal, length, 0., deflection, hits
        travel = wheel.suspension_travel
        compression = wheel.suspension_rest_length - length
        offset = wheel_offset(geometry, side, compression)
        if abs(offset - lateral) <= 1.e-8:
            return raw, hit, point, normal, length, offset, deflection, hits
        if attempt + 1 < probes:
            previous, lateral = lateral, offset
            if hit:
                rest = wheel.suspension_rest_length
                lateral = contact_offset(geometry, travel, rest, side, stroke - deflection,
                                         previous, _dot(normal, right) / _dot(normal, up))
    if abs(offset - lateral) > 1.e-5:
        # No consistent intersection at a ledge. Release the wheel.
        offset = wheel_offset(geometry, side, -travel)
        point = _add(_add(mount, _scale(right, offset)), _scale(down, reach))
        return None, False, point, up, limit, offset, 0., 0
    return raw, hit, point, normal, length, offset, deflection, hits


def _steer_angle(wheel: WheelRigSettings, angle: float, axle_z: Optional[float]) -> float:
    if not wheel.steerable:
        return 0.0
    x, _, z = wheel.mount_position
    if axle_z is None or abs(z - axle_z) < 1e-8:
        return angle
    span = abs(z - axle_z)
    tangent = math.tan(angle)
    inner = math.atan2(span * tangent, span - x * tangent)
    return _clamp(inner, -math.radians(89.0), math.radians(89.0))


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int, str)):
        raise ValueError(f"{label} must be a number.")
    try:
        number = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError(f"{label} must be a number.") from exc
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite.")
    return number


def _label(value: Any, field_name: str, *, optional: bool = False) -> str:
    if not isinstance(value, str) or any(ord(c) < 32 for c in value):
        raise ValueError(f"{field_name} must be a single line of text.")
    if not optional and not value.strip():
        raise ValueError(f"{field_name} is required.")
    return value.strip()


def _switch(value: Any, label: str) -> bool:
    if isinstance(value, (bool, int, str)):
        token = str(value).strip().casefold()
        if token in ("true", "on", "yes", "1"):
            return True
        if token in ("false", "off", "no", "0"):
            return False
    raise ValueError(f"{label} must be true or false.")


def _mask_name(value: Any) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    mask = _label(value, "collision_mask")
    if mask.isdecimal():
        if not (1 <= int(mask) <= 0xFFFFFFFF):
            raise ValueError("Numeric collision_mask must be between 1 and 4294967295.")
        return str(int(mask))
    if mask.lstrip("+-").isdecimal():
        raise ValueError("Use an unsigned decimal collision_mask.")
    return mask


def _check_settings(settings: VehicleRigSettings) -> None:
    if not math.isfinite(settings.mass) or settings.mass <= 0:
        raise ValueError("Vehicle mass must be greater than zero.")
    if not 0 <= settings.maximum_steer_angle < 90:
        raise ValueError("Maximum steering angle must be at least 0 and less than 90 degrees.")
    for key in ("engine_force", "rolling_resistance", "aerodynamic_drag", "anti_roll_stiffness"):
        value = getattr(settings, key)
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{key} must be finite and non-negative.")
    _vec(settings.center_of_mass_offset)


def _check_wheels(wheels: Sequence[WheelRigSettings], chassis: str = "") -> None:
    ids = set()
    bindings = {chassis} if chassis else set()
    for wheel in wheels:
        name = _label(wheel.wheel_id, "Wheel ID")
        if name in ids:
            raise ValueError(f"Wheel IDs must be unique. Duplicate ID {name!r}.")
        ids.add(name)
        mesh = _label(wheel.mesh_binding, "mesh_binding", optional=True)
        if mesh:
            if mesh in bindings:
                raise ValueError(f"Wheel {name} cannot drive {mesh!r} because it is already bound.")
            bindings.add(mesh)
        _vec(wheel.mount_position)
        _mask_name(wheel.collision_mask)
        _label(wheel.axle, "axle")
        if not isinstance(wheel.steerable, bool) or not isinstance(wheel.driven, bool):
            raise ValueError(f"{name} steering and drive switches must be booleans.")
        if not math.isfinite(wheel.radius) or wheel.radius <= 0:
            raise ValueError(f"{name} requires a radius greater than zero.")
        if wheel.pressure_kpa or wheel.reference_pressure_kpa:
            if not (1. <= wheel.pressure_kpa <= 3000. and 1. <= wheel.reference_pressure_kpa <= 3000.):
                raise ValueError(f"{name} tire pressure and reference pressure must both be between 1 and 3000 kPa.")
            if not (math.isfinite(wheel.tire_width) and wheel.tire_width > 0. and wheel.radial_stiffness > 0.):
                raise ValueError(f"{name} pressure simulation requires positive tire width (tire_width) and radial stiffness (radial_stiffness).")
        for key in ("suspension_rest_length", "suspension_travel", "spring_stiffness", "spring_damping", "brake_torque", "radial_stiffness"):
            value = getattr(wheel, key)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} {key} must be finite and non-negative.")


def wheel_properties(source: Mapping[str, Any]) -> dict[str, Any]:
    """Upgrade legacy keys without discarding additional artist or host data."""
    if not isinstance(source, Mapping):
        raise ValueError("Each wheel must be an object.")
    item = deepcopy(dict(source))
    for alias, key in (("name", "wheel_id"), ("mount", "mount_position")):
        if alias in item:
            if key in item and item[key] != item[alias]:
                raise ValueError(f"Wheel has conflicting {key} and {alias}.")
            item[key] = item.pop(alias)
    for key in ("driven", "steerable"):
        if key in item:
            item[key] = _switch(item[key], key)
    return item


def _wheel_settings(item: Mapping[str, Any]) -> WheelRigSettings:
    keys = {key.name: item[key.name] for key in fields(WheelRigSettings) if key.name in item}
    keys["mount_position"] = tuple(keys["mount_position"])
    return WheelRigSettings(**keys)


def normalize_vehicle_rig(properties: Mapping[str, Any], *, allow_empty: bool = False) -> dict[str, Any]:
    """Load the portable rig in chassis-local metres, +Y up and +Z forward.

    The public format contains JSON values. A wheel's suspension extends along
    local -Y, its spin axis is +X, and steering rotates around +Y. Empty wheel
    lists are reserved for editor drafts. A blank binding is simulation-only.
    """
    if not isinstance(properties, Mapping):
        raise ValueError("Vehicle properties must be an object.")
    version = properties.get("version", 1)
    if type(version) is not int or version != 1:
        raise ValueError(f"Unsupported vehicle rig version {version!r}.")
    rows = properties.get("wheels", [])
    if not isinstance(rows, (list, tuple)) or (not rows and not allow_empty):
        raise ValueError("A vehicle rig requires a list of wheels with at least one wheel.")
    result = deepcopy({key: value for key, value in properties.items() if key != "wheels"})
    result["version"] = 1
    result["chassis_binding"] = _label(properties.get("chassis_binding", ""), "chassis_binding", optional=True)
    settings = asdict(VehicleRigSettings())
    for key, default in settings.items():
        raw = properties.get(key, default)
        settings[key] = list(_vec(raw)) if key == "center_of_mass_offset" else _number(raw, key)
    _check_settings(VehicleRigSettings(**settings))
    result.update(settings)
    output: list[dict[str, Any]] = []
    defaults = asdict(WheelRigSettings("", (0, 0, 0)))
    for i, source in enumerate(rows, start=1):
        try:
            item = wheel_properties(source)
            item["wheel_id"] = _label(item.get("wheel_id", ""), "Wheel ID")
            item["mount_position"] = list(_vec(item.get("mount_position")))
            if "tire_width" in item:
                item["tire_width"] = _number(item["tire_width"], "tire_width")
                if item["tire_width"] <= 0.:
                    raise ValueError("Tire width must be positive.")
            item["axle"] = _label(item.get("axle", defaults["axle"]), "axle")
            item["mesh_binding"] = _label(item.get("mesh_binding", ""), "mesh_binding", optional=True)
            item["collision_mask"] = _mask_name(item.get("collision_mask", defaults["collision_mask"]))
            for key, default in defaults.items():
                if key in {"tire_width", "pressure_kpa", "reference_pressure_kpa"} and key not in item:
                    continue
                if isinstance(default, bool):
                    item.setdefault(key, default)
                elif isinstance(default, float):
                    item[key] = _number(item.get(key, default), key)
            output.append(item)
        except ValueError as exc:
            raise ValueError(f"Wheel {i}: {exc}") from exc
    result["wheels"] = output
    if "linkage" in result:
        result["linkage"] = normalize_linkage(result)
    if "drivetrain" in result:
        if not any(item["driven"] for item in output):
            raise ValueError("A drivetrain requires at least one driven wheel.")
        result["drivetrain"] = normalize_drivetrain(result["drivetrain"])
    elif "traction_control" in result:
        raise ValueError("Traction control requires a drivetrain.")
    elif "abs" in result or "torque_split" in result:
        raise ValueError("ABS and torque split require a drivetrain.")
    _check_wheels([_wheel_settings(item) for item in output], result["chassis_binding"])
    if "traction_control" in result:
        result["traction_control"] = normalize_traction_control(result["traction_control"])
    if "abs" in result:
        result["abs"] = normalize_abs(result["abs"])
    if "torque_split" in result:
        driven = [wheel["axle"] for wheel in output if wheel["driven"]]
        result["torque_split"] = normalize_torque_split(result["torque_split"], driven)
    return result


def vehicle_rig_preset(axles: int = 2) -> dict[str, Any]:
    """Start with four or six wheels and edit their positions in chassis space."""
    if type(axles) is not int or axles not in (2, 3):
        raise ValueError("Choose two or three axles for a preset, or supply a custom wheel list.")
    pairs = [("front", 1.25), ("rear", -1.25)]
    if axles == 3:
        pairs.insert(1, ("middle", 0.0))
    wheels = [
        {"wheel_id": f"{axle}_{side}", "mount_position": [x, 0.56, z], "axle": axle, "steerable": axle == "front"}
        for axle, z in pairs for side, x in (("l", -0.8), ("r", 0.8))
    ]
    return normalize_vehicle_rig({"wheels": wheels})


def _vec(value: Any) -> Vector3:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("Expected a three-component vector.")
    result = tuple(_number(component, "Vector component") for component in value)
    return result  # type: ignore[return-value]


def _add(a: Vector3, b: Vector3) -> Vector3:
    return tuple(a[i] + b[i] for i in range(3))  # type: ignore[return-value]


def _subtract(a: Vector3, b: Vector3) -> Vector3:
    return tuple(a[i] - b[i] for i in range(3))  # type: ignore[return-value]


def _scale(value: Vector3, factor: float) -> Vector3:
    return tuple(component * factor for component in value)  # type: ignore[return-value]


def _length(value: Vector3) -> float:
    return math.sqrt(sum(component * component for component in value))


def _normalize(value: Vector3, fallback: Vector3) -> Vector3:
    length = _length(value)
    return _scale(value, 1.0 / length) if length > 1.0e-9 else fallback


def _dot(a: Vector3, b: Vector3) -> float:
    return sum(a[i] * b[i] for i in range(3))


def _cross(a: Vector3, b: Vector3) -> Vector3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


__all__ = [
    "VehicleControlInput", "VehicleDynamicsFrame", "VehicleDynamicsRuntime", "VehicleRigSettings",
    "WheelDynamicsResult", "WheelRigSettings", "normalize_vehicle_rig", "vehicle_rig_preset", "wheel_properties",
]
