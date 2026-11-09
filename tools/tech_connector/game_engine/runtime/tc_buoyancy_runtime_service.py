"""Deterministic pontoon buoyancy against any sampled TC water surface."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Any, Callable, Mapping, Sequence


Vec3 = tuple[float, float, float]
WaterSampler = Callable[[float, float], Any]


@dataclass(frozen=True)
class BuoyancyPontoon:
    pontoon_id: str
    position: Vec3
    radius: float = 0.5
    coefficient: float = 1.0


@dataclass(frozen=True)
class BuoyancySample:
    pontoon_id: str
    submerged_fraction: float
    force: Vec3
    water_height: float


@dataclass(frozen=True)
class BuoyancyFrame:
    samples: tuple[BuoyancySample, ...]
    total_force: Vec3
    total_torque: Vec3

    def to_dict(self) -> dict[str, Any]:
        return {"samples": [asdict(row) for row in self.samples], "total_force": self.total_force,
                "total_torque": self.total_torque}


def evaluate_buoyancy(
    pontoons: Sequence[BuoyancyPontoon], *, body_position: Vec3, center_of_mass: Vec3,
    linear_velocity: Vec3, angular_velocity: Vec3, water_sampler: WaterSampler,
    density: float = 1.0, linear_drag: float = 1.0, angular_drag: float = 1.0,
    gravity: float = 9.80665,
) -> BuoyancyFrame:
    if density <= 0.0 or gravity <= 0.0:
        raise ValueError("Buoyancy density and gravity must be positive.")
    samples: list[BuoyancySample] = []
    total_force: Vec3 = (0.0, 0.0, 0.0)
    total_torque: Vec3 = tuple(-float(value) * max(0.0, float(angular_drag)) for value in angular_velocity)  # type: ignore[assignment]
    for pontoon in pontoons:
        if not pontoon.pontoon_id or pontoon.radius <= 0.0 or pontoon.coefficient < 0.0:
            raise ValueError("Pontoons require an ID, positive radius, and non-negative coefficient.")
        world = _add(body_position, pontoon.position)
        raw = water_sampler(world[0], world[2])
        position = raw.position if hasattr(raw, "position") else raw.get("position", (world[0], 0.0, world[2]))
        velocity = raw.velocity if hasattr(raw, "velocity") else raw.get("velocity", (0.0, 0.0, 0.0))
        water_height = float(position[1])
        submerged = max(0.0, min(1.0, (water_height - (world[1] - pontoon.radius)) / (2.0 * pontoon.radius)))
        volume = 4.0 / 3.0 * math.pi * pontoon.radius ** 3
        lift = float(density) * volume * float(gravity) * submerged * pontoon.coefficient
        relative = _subtract(tuple(float(value) for value in linear_velocity), tuple(float(value) for value in velocity))
        drag_scale = max(0.0, float(linear_drag)) * submerged
        force = (-relative[0] * drag_scale, lift - relative[1] * drag_scale, -relative[2] * drag_scale)
        lever = _subtract(world, _add(body_position, center_of_mass))
        total_force = _add(total_force, force)
        total_torque = _add(total_torque, _cross(lever, force))
        samples.append(BuoyancySample(pontoon.pontoon_id, submerged, force, water_height))
    return BuoyancyFrame(tuple(samples), total_force, total_torque)


def _add(a: Vec3, b: Vec3) -> Vec3:
    return tuple(float(a[index]) + float(b[index]) for index in range(3))  # type: ignore[return-value]


def _subtract(a: Vec3, b: Vec3) -> Vec3:
    return tuple(float(a[index]) - float(b[index]) for index in range(3))  # type: ignore[return-value]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


__all__ = ["BuoyancyFrame", "BuoyancyPontoon", "BuoyancySample", "evaluate_buoyancy"]
