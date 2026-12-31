"""Deterministic inspection, tracing, and breakpoint tools for native TC FX.

The debugger operates on the same authored effect properties and simulation
world used by Garden and the packaged runtime.  It intentionally avoids a
second preview implementation: an editor trace therefore exposes the exact
particles, events, budgets, and module stacks that the runtime evaluated.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import statistics
import time
from typing import Any, Iterable, Mapping, Sequence

from tech_connector.game_engine.assets.effect_asset_service import (
    effect_world_from_properties,
    estimate_effect_cost,
    normalize_effect_properties,
    validate_effect_properties,
)


FX_DEBUG_SCHEMA = "tech_connector.fx_debug_session.v1"
_BREAKPOINT_METRICS = {
    "alive_particles",
    "budget_pressure",
    "budget_rejected_spawns",
    "collision_count",
    "event_count",
    "frame",
    "frame_ms",
}
_BREAKPOINT_OPERATORS = {"==", "!=", ">", ">=", "<", "<="}


@dataclass(frozen=True)
class FxDebugBreakpoint:
    metric: str
    operator: str
    value: float
    emitter_id: str = ""
    enabled: bool = True

    def normalized(self) -> "FxDebugBreakpoint":
        metric = str(self.metric or "").strip()
        operator = str(self.operator or "").strip()
        if metric not in _BREAKPOINT_METRICS:
            raise ValueError(f"Unsupported FX breakpoint metric: {metric}")
        if operator not in _BREAKPOINT_OPERATORS:
            raise ValueError(f"Unsupported FX breakpoint operator: {operator}")
        return FxDebugBreakpoint(
            metric=metric,
            operator=operator,
            value=float(self.value),
            emitter_id=str(self.emitter_id or "").strip(),
            enabled=bool(self.enabled),
        )


def fx_debugger_capabilities() -> dict[str, Any]:
    """Return the stable editor/API contract for the native FX debugger."""

    return {
        "schema": "tech_connector.fx_debugger_capabilities.v1",
        "runtime_source": "effect_world_from_properties",
        "supports": [
            "deterministic_preview_trace",
            "solver_selection_and_per_frame_execution",
            "particle_attribute_table",
            "emitter_live_counts",
            "event_timeline",
            "module_stack_readback",
            "collision_contact_counts",
            "budget_and_frame_profile_overlay",
            "conditional_breakpoints",
            "bounded_particle_capture",
        ],
        "breakpoint_metrics": sorted(_BREAKPOINT_METRICS),
        "breakpoint_operators": sorted(_BREAKPOINT_OPERATORS),
        "default_particle_capture_limit": 256,
    }


def run_fx_debug_session(
    properties: Mapping[str, Any],
    *,
    frame_count: int = 60,
    frame_rate: float = 60.0,
    breakpoints: Iterable[Mapping[str, Any] | FxDebugBreakpoint] = (),
    particle_limit: int = 256,
    capture_every: int = 1,
    backend_order: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Run a bounded native preview and return inspectable frame evidence."""

    frames_requested = max(1, min(3600, int(frame_count)))
    rate = max(1.0, min(480.0, float(frame_rate)))
    capture_limit = max(0, min(10_000, int(particle_limit)))
    capture_stride = max(1, int(capture_every))
    values = normalize_effect_properties(properties)
    normalized_breakpoints = tuple(_breakpoint(item) for item in breakpoints)
    world = effect_world_from_properties(values)
    return _run_world_debug_session(
        world, backend_order=backend_order,
        frames_requested=frames_requested,
        rate=rate,
        normalized_breakpoints=normalized_breakpoints,
        capture_limit=capture_limit,
        capture_stride=capture_stride,
        cost_estimate=estimate_effect_cost(
            values, quality=str(values.get("scalability") or "high")
        ).to_dict(),
        validation_issues=[item.to_dict() for item in validate_effect_properties(values)],
    )


def run_fx_debug_world(
    world: Any,
    *,
    frame_count: int = 60,
    frame_rate: float = 60.0,
    breakpoints: Iterable[Mapping[str, Any] | FxDebugBreakpoint] = (),
    particle_limit: int = 256,
    capture_every: int = 1,
    backend_order: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Trace a copy of the current live Garden world without mutating preview."""

    if getattr(world, "effect_system", None) is None:
        raise ValueError("FX debug trace requires an active effect system.")
    from .tc_simulation_runtime_service import copy_simulation_world
    return _run_world_debug_session(
        copy_simulation_world(world), backend_order=backend_order,
        frames_requested=max(1, min(3600, int(frame_count))),
        rate=max(1.0, min(480.0, float(frame_rate))),
        normalized_breakpoints=tuple(_breakpoint(item) for item in breakpoints),
        capture_limit=max(0, min(10_000, int(particle_limit))),
        capture_stride=max(1, int(capture_every)),
        cost_estimate={},
        validation_issues=[],
    )


def _run_world_debug_session(
    world: Any,
    *,
    backend_order: tuple[str, ...] | None,
    frames_requested: int,
    rate: float,
    normalized_breakpoints: Sequence[FxDebugBreakpoint],
    capture_limit: int,
    capture_stride: int,
    cost_estimate: Mapping[str, Any],
    validation_issues: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    system = world.effect_system
    dt = 1.0 / rate
    frames: list[dict[str, Any]] = []
    timings: list[float] = []
    stop_reason = "frame_limit"
    triggered: dict[str, Any] | None = None

    from .tc_simulation_ir_service import compile_simulation_world, execute_compiled_simulation
    from .tc_simulation_runtime_service import SimulationRuntimeInstance

    compiled = compile_simulation_world(
        world, profile=SimulationRuntimeInstance.effect_profile(system.quality), backend_order=backend_order,
    )
    for frame_index in range(frames_requested):
        started = time.perf_counter()
        execution = execute_compiled_simulation(compiled, world, dt)
        frame_ms = (time.perf_counter() - started) * 1000.0
        timings.append(frame_ms)
        frame = capture_fx_debug_frame(
            world,
            frame_index=frame_index + 1,
            frame_ms=frame_ms,
            particle_limit=capture_limit if frame_index % capture_stride == 0 else 0,
        )
        frame["execution"] = {
            key: execution[key] for key in (
                "planned_backend", "execution_backend", "execution_device", "particle_count",
                "gpu_resident", "resident_output", "readback_free",
            )
        }
        frame["execution"]["fallback_reasons"] = list(execution["backend_receipt"].get("fallback_reasons") or [])
        frames.append(frame)
        triggered = _triggered_breakpoint(frame, normalized_breakpoints)
        if triggered is not None:
            stop_reason = "breakpoint"
            break

    overlay = _profile_overlay(frames, timings, float(system.performance_metrics.get("target_frame_ms", 4.0)))
    return {
        "schema": FX_DEBUG_SCHEMA,
        "status": "breakpoint" if triggered else "completed",
        "stop_reason": stop_reason,
        "frames_requested": frames_requested,
        "frames_captured": len(frames),
        "frame_rate": rate,
        "fixed_step_seconds": dt,
        "deterministic_seed": int(system.deterministic_seed),
        "system": {
            "system_id": system.system_id,
            "name": system.name,
            "quality": system.quality,
            "solver_profile": system.solver_profile,
            "requested_backend": system.backend_preference,
        },
        "breakpoints": [asdict(item) for item in normalized_breakpoints],
        "triggered_breakpoint": triggered,
        "profile_overlay": overlay,
        "execution_diagnostics": list(compiled.diagnostics),
        "cost_estimate": dict(cost_estimate),
        "validation_issues": [dict(item) for item in validation_issues],
        "module_stacks": _module_stack_readback(system),
        "frames": frames,
    }


def capture_fx_debug_frame(
    world: Any,
    *,
    frame_index: int,
    frame_ms: float = 0.0,
    particle_limit: int = 256,
) -> dict[str, Any]:
    """Capture one bounded, JSON-safe frame from a running effect world."""

    system = getattr(world, "effect_system", None)
    if system is None:
        raise ValueError("FX debug capture requires a world with an effect system.")
    matching = [
        particle for particle in (getattr(world, "particles", ()) or ())
        if particle.effect_attributes.get("system_id") == system.system_id
    ]
    alive = [particle for particle in matching if particle.alive]
    by_emitter: dict[str, int] = {}
    for particle in alive:
        by_emitter[particle.emitter_id] = by_emitter.get(particle.emitter_id, 0) + 1
    events = [_json_safe(dict(item)) for item in (system.emitted_events or ())]
    metrics = dict(system.performance_metrics or {})
    metrics.update({
        "frame": int(frame_index),
        "frame_ms": float(frame_ms),
        "alive_particles": len(alive),
        "event_count": len(events),
        "collision_count": sum(1 for row in events if row.get("type") == "collision"),
    })
    particles = [
        _particle_row(particle)
        for particle in sorted(alive, key=lambda item: (item.emitter_id, item.particle_id))[
            : max(0, int(particle_limit))
        ]
    ]
    return {
        "frame": int(frame_index),
        "time_seconds": float(getattr(world, "time_seconds", 0.0)),
        "metrics": _json_safe(metrics),
        "emitters": [
            {
                "emitter_id": emitter.emitter_id,
                "name": emitter.name,
                "enabled": bool(emitter.enabled),
                "live_particles": int(by_emitter.get(emitter.emitter_id, 0)),
                "capacity": int(emitter.max_particles),
                "spawn_rate": float(emitter.spawn_rate),
                "simulation_update_divisor": int(emitter.update_rate_divisor),
                "renderer": _json_safe(dict(emitter.renderer)),
                "renderers": _json_safe(list(emitter.renderers)),
                "bursts": emitter.bursts,
            }
            for emitter in system.emitters
        ],
        "events": events,
        "particles": particles,
        "particle_rows_total": len(alive),
        "particle_rows_captured": len(particles),
        "capture_truncated": len(particles) < len(alive),
        "contacts": len(getattr(world, "debug_contacts", ()) or ()),
        "volume_cells": sum(len(volume.cells) for volume in (getattr(world, "volumes", {}) or {}).values()),
    }


def inspect_fx_particles(
    debug_session: Mapping[str, Any],
    *,
    frame: int = -1,
    emitter_id: str = "",
    attributes: Sequence[str] = (),
    limit: int = 256,
) -> dict[str, Any]:
    """Return a filtered particle attribute table from a captured session."""

    frames = list(debug_session.get("frames") or ())
    if not frames:
        raise ValueError("FX debug session contains no captured frames.")
    selected = frames[frame]
    rows = list(selected.get("particles") or ())
    if emitter_id:
        rows = [row for row in rows if str(row.get("emitter_id")) == str(emitter_id)]
    allowed = tuple(str(item) for item in attributes if str(item))
    if allowed:
        identity = ("particle_id", "emitter_id")
        rows = [
            {key: row[key] for key in (*identity, *allowed) if key in row}
            for row in rows
        ]
    rows = rows[: max(0, min(10_000, int(limit)))]
    return {
        "schema": "tech_connector.fx_particle_inspection.v1",
        "frame": int(selected.get("frame", 0)),
        "emitter_id": str(emitter_id or ""),
        "attributes": list(allowed),
        "row_count": len(rows),
        "rows": rows,
        "source_capture_truncated": bool(selected.get("capture_truncated")),
    }


def _particle_row(particle: Any) -> dict[str, Any]:
    velocity = tuple(float(value) for value in particle.velocity)
    speed = math.sqrt(sum(value * value for value in velocity))
    return {
        "particle_id": int(particle.particle_id),
        "emitter_id": str(particle.emitter_id),
        "position": [float(value) for value in particle.position],
        "velocity": list(velocity),
        "speed": speed,
        "age": float(particle.age),
        "lifetime": float(particle.lifetime),
        "normalized_age": min(1.0, float(particle.age) / max(1.0e-9, float(particle.lifetime)))
        if particle.lifetime > 0.0 else 0.0,
        "color": [float(value) for value in particle.color],
        "size": float(particle.size),
        "rotation": float(particle.rotation),
        "material": str(particle.material),
        "attributes": _json_safe(dict(particle.effect_attributes)),
    }


def _module_stack_readback(system: Any) -> list[dict[str, Any]]:
    return [
        {
            "emitter_id": emitter.emitter_id,
            "emitter_name": emitter.name,
            "modules": [
                {
                    "index": index,
                    "type": module.module_type,
                    "phase": {"spawn": "particle_spawn", "update": "particle_update"}.get(module.phase, module.phase),
                    "enabled": bool(module.enabled),
                    "parameters": _json_safe(dict(module.parameters)),
                }
                for index, module in enumerate(emitter.modules)
            ],
        }
        for emitter in system.emitters
    ]


def _profile_overlay(
    frames: Sequence[Mapping[str, Any]], timings: Sequence[float], target_frame_ms: float
) -> dict[str, Any]:
    ordered = sorted(float(value) for value in timings)
    p95 = _percentile(ordered, 0.95)
    maximum = max(ordered, default=0.0)
    mean = statistics.fmean(ordered) if ordered else 0.0
    peak_particles = max(
        (int(dict(frame.get("metrics") or {}).get("alive_particles", 0)) for frame in frames),
        default=0,
    )
    peak_pressure = max(
        (float(dict(frame.get("metrics") or {}).get("budget_pressure", 0.0)) for frame in frames),
        default=0.0,
    )
    rejected = sum(
        int(dict(frame.get("metrics") or {}).get("budget_rejected_spawns", 0))
        for frame in frames
    )
    return {
        "target_frame_ms": float(target_frame_ms),
        "mean_frame_ms": mean,
        "p50_frame_ms": _percentile(ordered, 0.50),
        "p95_frame_ms": p95,
        "maximum_frame_ms": maximum,
        "frames_over_target": sum(1 for value in ordered if value > target_frame_ms),
        "within_target": p95 <= target_frame_ms,
        "peak_live_particles": peak_particles,
        "peak_budget_pressure": peak_pressure,
        "rejected_spawns": rejected,
    }


def _breakpoint(value: Mapping[str, Any] | FxDebugBreakpoint) -> FxDebugBreakpoint:
    if isinstance(value, FxDebugBreakpoint):
        return value.normalized()
    return FxDebugBreakpoint(
        metric=str(value.get("metric") or ""),
        operator=str(value.get("operator") or ""),
        value=float(value.get("value", 0.0)),
        emitter_id=str(value.get("emitter_id") or ""),
        enabled=bool(value.get("enabled", True)),
    ).normalized()


def _triggered_breakpoint(
    frame: Mapping[str, Any], breakpoints: Sequence[FxDebugBreakpoint]
) -> dict[str, Any] | None:
    metrics = dict(frame.get("metrics") or {})
    emitter_counts = {
        str(item.get("emitter_id")): int(item.get("live_particles", 0))
        for item in frame.get("emitters") or ()
    }
    for breakpoint in breakpoints:
        if not breakpoint.enabled:
            continue
        actual = (
            emitter_counts.get(breakpoint.emitter_id, 0)
            if breakpoint.emitter_id and breakpoint.metric == "alive_particles"
            else metrics.get(breakpoint.metric, 0)
        )
        if _compare(float(actual), breakpoint.operator, breakpoint.value):
            return {**asdict(breakpoint), "actual": float(actual), "frame": int(frame.get("frame", 0))}
    return None


def _compare(actual: float, operator: str, expected: float) -> bool:
    return {
        "==": actual == expected,
        "!=": actual != expected,
        ">": actual > expected,
        ">=": actual >= expected,
        "<": actual < expected,
        "<=": actual <= expected,
    }[operator]


def _percentile(ordered: Sequence[float], fraction: float) -> float:
    if not ordered:
        return 0.0
    index = max(0, min(len(ordered) - 1, math.ceil(float(fraction) * len(ordered)) - 1))
    return float(ordered[index])


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return str(value)


__all__ = [
    "FX_DEBUG_SCHEMA",
    "FxDebugBreakpoint",
    "capture_fx_debug_frame",
    "fx_debugger_capabilities",
    "inspect_fx_particles",
    "run_fx_debug_session",
    "run_fx_debug_world",
]
