"""Backend-independent compilation contract for TC simulation and effects."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
import time
from typing import Any


@dataclass(frozen=True)
class SimulationExecutionProfile:
    name: str
    target_frame_ms: float
    substep_scale: float
    iteration_scale: float
    particle_scale: float
    volume_resolution_scale: float
    solver_precision: str
    render_style: str
    deterministic: bool = True
    prefer_gpu: bool = True
    allow_topology_changes: bool = True
    stateless_effects: bool = False


EXECUTION_PROFILES = {
    "cinematic": SimulationExecutionProfile("cinematic", 33.3, 2.0, 2.0, 1.75, 1.5, "float64", "photoreal"),
    "photoreal": SimulationExecutionProfile("photoreal", 16.6, 1.5, 1.5, 1.25, 1.25, "float32", "photoreal"),
    "realtime": SimulationExecutionProfile("realtime", 4.0, 1.0, 1.0, 1.0, 1.0, "float32", "photoreal"),
    "mobile": SimulationExecutionProfile("mobile", 2.0, 0.55, 0.5, 0.4, 0.5, "float16", "simplified", allow_topology_changes=False, stateless_effects=True),
    "toony": SimulationExecutionProfile("toony", 4.0, 0.8, 0.8, 0.8, 0.75, "float32", "toony"),
    "stylized": SimulationExecutionProfile("stylized", 4.0, 0.8, 0.8, 0.8, 0.75, "float32", "stylized"),
    "retro": SimulationExecutionProfile("retro", 1.0, 0.35, 0.3, 0.15, 0.25, "float16", "retro", allow_topology_changes=False, stateless_effects=True),
}


@dataclass(frozen=True)
class SimulationBackendCapabilities:
    backend_id: str
    available: bool
    execution_device: str
    domains: tuple[str, ...]
    deterministic: bool
    topology_changes: bool
    sparse_volumes: bool
    max_particles: int
    notes: str = ""
    contract_version: int = 1


BACKENDS = {
    "reference_cpu": SimulationBackendCapabilities(
        "reference_cpu", True, "cpu",
        ("cloth", "softbody", "fluid", "particle", "granular", "volume", "rigid", "effect", "surface"),
        True, True, True, 100_000,
        "Deterministic Python reference backend for correctness tests and fallback playback.",
    ),
    "native_cpu": SimulationBackendCapabilities(
        "native_cpu", False, "cpu",
        ("cloth", "softbody", "fluid", "particle", "granular", "volume", "rigid", "effect", "surface"),
        True, True, True, 2_000_000,
        "Planned SIMD/task-graph backend.",
    ),
    "gpu_compute": SimulationBackendCapabilities(
        "gpu_compute", False, "gpu",
        ("cloth", "softbody", "fluid", "particle", "granular", "volume", "rigid", "effect", "surface"),
        True, True, True, 20_000_000,
        "Planned compute backend with graph-colored constraints, GPU broadphase, and sparse grids.",
    ),
}

SIMULATION_EXECUTORS: dict[str, Any] = {}


@dataclass
class SimulationResource:
    resource_id: str
    resource_type: str
    element_count: int
    access: str = "read_write"
    format: str = "structured"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class SimulationStage:
    stage_id: str
    stage_type: str
    reads: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)
    iterations: int = 1
    enabled: bool = True
    parameters: dict[str, Any] = field(default_factory=dict)


@dataclass
class CompiledSimulationIR:
    profile: SimulationExecutionProfile
    backend: SimulationBackendCapabilities
    domains: list[str]
    resources: list[SimulationResource]
    stages: list[SimulationStage]
    outputs: list[dict[str, Any]]
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> list[str]:
        errors: list[str] = []
        resource_ids = {item.resource_id for item in self.resources}
        stage_ids: set[str] = set()
        for stage in self.stages:
            if stage.stage_id in stage_ids:
                errors.append(f"Duplicate simulation stage: {stage.stage_id}")
            stage_ids.add(stage.stage_id)
            for resource_id in stage.reads + stage.writes:
                if resource_id not in resource_ids:
                    errors.append(f"{stage.stage_id}: unknown resource {resource_id}")
        unsupported = sorted(set(self.domains) - set(self.backend.domains))
        if unsupported:
            errors.append("Backend does not support domains: " + ", ".join(unsupported))
        # Availability describes whether this process can execute the backend;
        # it does not invalidate a portable IR compiled for that backend.
        return errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "tech_connector.simulation_ir.v1",
            "profile": asdict(self.profile),
            "backend": asdict(self.backend),
            "domains": list(self.domains),
            "resources": [asdict(item) for item in self.resources],
            "stages": [asdict(item) for item in self.stages],
            "outputs": list(self.outputs),
            "diagnostics": list(self.diagnostics),
            "metadata": dict(self.metadata),
        }


def register_simulation_backend(capabilities: SimulationBackendCapabilities) -> None:
    name = capabilities.backend_id
    if not name or name == "auto" or name != name.strip().lower():
        raise ValueError("Use a lowercase simulation backend ID other than auto.")
    if capabilities.contract_version != 1:
        raise ValueError(f"Unsupported simulation backend version {capabilities.contract_version} for {name}.")
    if not capabilities.domains or capabilities.max_particles < 1:
        raise ValueError("A backend must declare supported simulation types and a positive particle limit.")
    BACKENDS[name] = capabilities


def register_simulation_executor(backend_id: str, executor: Any) -> None:
    if not callable(executor):
        raise TypeError("A simulation runtime executor must be callable.")
    SIMULATION_EXECUTORS[str(backend_id)] = executor


def simulation_backend_status(backend_id: str) -> dict[str, Any]:
    """Return the truthful runtime state shown by authoring and diagnostics UI."""
    capabilities = BACKENDS.get(str(backend_id))
    if capabilities is None:
        raise KeyError(f"Unknown simulation backend: {backend_id}")
    executor_installed = callable(SIMULATION_EXECUTORS.get(capabilities.backend_id))
    available = bool(capabilities.available and executor_installed)
    reason = ""
    if not capabilities.available:
        reason = capabilities.notes or "The backend is not installed in this process."
    elif not executor_installed:
        reason = "Backend capabilities are registered, but no runtime executor is installed."
    return {
        "backend_id": capabilities.backend_id,
        "contract_version": capabilities.contract_version,
        "available": available,
        "executor_installed": executor_installed,
        "execution_device": capabilities.execution_device,
        "domains": list(capabilities.domains),
        "deterministic": capabilities.deterministic,
        "topology_changes": capabilities.topology_changes,
        "sparse_volumes": capabilities.sparse_volumes,
        "max_particles": capabilities.max_particles,
        "reason": reason,
    }


def simulation_backend_statuses() -> list[dict[str, Any]]:
    return [simulation_backend_status(backend_id) for backend_id in BACKENDS]


def plan_simulation_backend(
    domains: list[str], *, backend: str = "auto", backend_order: tuple[str, ...] | None = None,
    authored_backend: str = "auto",
) -> dict[str, Any]:
    """Resolve the preferred solver for the given domains without dispatching a tick."""
    requested = str(backend or "auto").strip().lower()
    order = _backend_preferences(requested, backend_order, authored_backend)
    portable_auto = requested == "auto" and backend_order is None and str(authored_backend or "auto").lower() == "auto"
    target, diagnostics = _select_backend(domains, order, portable_auto=portable_auto)
    planned = target.backend_id if simulation_backend_status(target.backend_id)["available"] else "reference_cpu"
    return {
        "schema": "tech_connector.simulation_backend_plan.v1",
        "requested_backend": requested, "backend_order": list(order),
        "compiled_backend": target.backend_id, "planned_backend": planned,
        "execution_device": BACKENDS[planned].execution_device, "diagnostics": diagnostics,
    }


def compile_simulation_world(
    world: Any,
    *,
    profile: str = "realtime",
    backend: str = "auto",
    backend_order: tuple[str, ...] | None = None,
) -> CompiledSimulationIR:
    """Compile a mutable reference world into a validated staged execution plan."""
    execution_profile = EXECUTION_PROFILES.get(str(profile).lower())
    if execution_profile is None:
        raise KeyError(f"Unknown simulation execution profile: {profile}")
    domains = _simulation_domains(world)
    plan = plan_simulation_backend(
        domains, backend=backend, backend_order=backend_order,
        authored_backend=getattr(getattr(world, "effect_system", None), "backend_preference", "auto"),
    )
    selected_backend = BACKENDS[plan["compiled_backend"]]
    diagnostics = list(plan["diagnostics"])
    planned = plan["planned_backend"]
    particle_count = len(getattr(world, "particles", ()) or ())
    constraint_count = (
        len(getattr(world, "constraints", ()) or ())
        + len(getattr(world, "area_constraints", ()) or ())
        + len(getattr(world, "volume_constraints", ()) or ())
        + len(getattr(world, "bending_constraints", ()) or ())
        + len(getattr(world, "attachments", ()) or ())
    )
    collider_count = (
        len(getattr(world, "plane_colliders", ()) or ())
        + len(getattr(world, "sphere_colliders", ()) or ())
        + len(getattr(world, "mesh_colliders", ()) or ())
    )
    fields = list(getattr(world, "fields", ()) or ())
    curve_fields = list(getattr(world, "curve_fields", ()) or ())
    field_types = sorted({str(getattr(item, "field_type", "field")) for item in fields})
    collider_shapes = {
        "plane": len(getattr(world, "plane_colliders", ()) or ()),
        "sphere": len(getattr(world, "sphere_colliders", ()) or ()),
        "triangle_mesh": len(getattr(world, "mesh_colliders", ()) or ()),
    }
    from tech_connector.game_engine.runtime.tc_multiphysics_coupling_service import compile_multiphysics_coupling
    coupling_plan = compile_multiphysics_coupling(
        world, domains, backend=selected_backend.backend_id,
        maximum_pairs_per_particle=16 if execution_profile.name != "mobile" else 8,
    )
    resources = [
        SimulationResource(
            "particles", "particle_soa", particle_count, format=execution_profile.solver_precision,
            metadata={"attributes": ["position", "velocity", "inverse_mass", "mass", "charge", "species", "radius"]},
        ),
        SimulationResource("constraints", "constraint_soa", constraint_count),
        SimulationResource(
            "colliders", "collision_acceleration", collider_count, access="read",
            metadata={"shape_counts": collider_shapes, "broadphase": "spatial_hash",
                      "mesh_acceleration": "bvh", "continuous_contact": True},
        ),
        SimulationResource(
            "fields", "composable_force_fields", len(fields) + len(curve_fields), access="read",
            metadata={"types": field_types, "curve_field_count": len(curve_fields), "time_varying": True},
        ),
        SimulationResource("events", "event_stream", 0, format="append_buffer"),
        SimulationResource("cache_frames", "versioned_frame_cache", 0, format="tc.sim_cache.v1"),
    ]
    if coupling_plan.stages:
        resources.append(SimulationResource(
            "coupling_contacts", "bounded_multiphysics_exchange", coupling_plan.maximum_contact_pairs,
            metadata={"stage_count": len(coupling_plan.stages),
                      "fallback_stage_count": coupling_plan.fallback_stage_count,
                      "overflow_policy": "prioritize_nearest_high_impulse"},
        ))
    effect_system = getattr(world, "effect_system", None)
    data_channels = dict(getattr(effect_system, "data_channels", {}) or {})
    subgraphs = dict(getattr(effect_system, "subgraphs", {}) or {})
    subgraph_errors = [f"{key}: {error}" for key, graph in subgraphs.items() for error in graph.validate()]
    if subgraph_errors:
        raise ValueError("Invalid FX subgraphs: " + "; ".join(subgraph_errors))
    channel_resources: list[str] = []
    for channel_id, channel in sorted(data_channels.items()):
        resource_id = f"data_channel.{channel_id}"
        channel_resources.append(resource_id)
        resources.append(SimulationResource(
            resource_id, "typed_event_stream", 0, format="append_buffer",
            metadata={"capacity": channel.schema.capacity, "scope": channel.schema.scope,
                      "schema": channel.schema.to_dict()},
        ))
    if getattr(world, "volumes", None):
        cell_count = sum(len(volume.cells) for volume in world.volumes.values())
        resources.append(SimulationResource(
            "sparse_volume", "sparse_indexed_grid", cell_count,
            metadata={
                "resolution_scale": 1.0,  # CPU transport respects the authored voxel spacing.
                "requested_resolution_scale": execution_profile.volume_resolution_scale,
                "voxel_sizes": {name: volume.voxel_size for name, volume in world.volumes.items()},
                "bounds": {name: volume.bounds for name, volume in world.volumes.items()},
            },
        ))
    if getattr(world, "pic_grids", None):
        cell_count = sum(
            int(grid.resolution[0]) * int(grid.resolution[1]) * int(grid.resolution[2])
            for grid in world.pic_grids
        )
        resources.append(SimulationResource(
            "electromagnetic_grid", "pic_scalar_vector_grid", cell_count,
            metadata={"fields": ["charge_density", "potential", "electric_field"]},
        ))
    if getattr(world, "magnetic_grids", None):
        cell_count = sum(math.prod(tuple(int(value) for value in grid.resolution)) for grid in world.magnetic_grids)
        resources.append(SimulationResource(
            "magnetic_grid", "magnetodynamic_vector_grid", cell_count,
            metadata={"fields": ["velocity", "magnetic", "electric", "current_density"]},
        ))
    if set(domains) & {"fluid", "effect", "volume", "rigid"}:
        resources.append(SimulationResource("secondary", "secondary_effect_stream", 0, format="append_buffer"))
    if "fluid" in domains or "surface" in domains:
        resources.append(SimulationResource("surface_mesh", "surface_mesh", 0, format="triangle_mesh"))
    stages = [
        SimulationStage("emit", "source_and_spawn", writes=["particles", "events"]),
        SimulationStage(
            "integrate", "integrate_forces", reads=["particles", "fields"], writes=["particles"],
            parameters={"field_types": field_types, "curve_fields": len(curve_fields), "composable": True},
        ),
        SimulationStage("broadphase", "spatial_hash_or_bvh", reads=["particles", "colliders"], writes=["events"]),
        SimulationStage(
            "constraints", "xpbd_constraint_batches", reads=["constraints", "particles"], writes=["particles"],
            iterations=max(1, round(int(getattr(world, "constraint_iterations", 1)) * execution_profile.iteration_scale)),
            parameters={
                "graph_coloring_required": selected_backend.execution_device == "gpu",
                "operations": ["distance", "area", "volume", "attachments"]
                + (["dihedral_bending"] if getattr(world, "bending_constraints", None) else [])
                + (["hard_strain_limit"] if any(
                    float(getattr(item, "strain_limit", 0.0)) > 1.0
                    for item in getattr(world, "constraints", ())
                ) else []),
            },
        ),
        SimulationStage(
            "collision", "continuous_contact", reads=["colliders", "particles"], writes=["particles", "events"],
            parameters={"shape_counts": collider_shapes, "broadphase": "spatial_hash",
                        "mesh_acceleration": "bvh", "continuous_contact": True,
                        "self_collision": bool(getattr(world, "self_collision", False)),
                        "debug_contacts": True},
        ),
    ]
    coupling_stages = [
        SimulationStage(
            f"couple.{item.stage_id}", "multiphysics_coupling",
            reads=["particles", "fields"] + (["colliders"] if item.phase == "contact" else []),
            writes=["particles", "events"] + (["coupling_contacts"] if item.maximum_pairs else []),
            parameters=item.to_dict(),
        )
        for item in coupling_plan.stages
    ]
    pre_coupling = [item for item in coupling_stages if item.parameters["phase"] == "pre_solve"]
    immediate_coupling = [item for item in coupling_stages if item.parameters["phase"] in {"contact", "exchange"}]
    post_coupling = [item for item in coupling_stages if item.parameters["phase"] == "post_solve"]
    stages[1:1] = pre_coupling
    stages.extend(immediate_coupling)
    for item in coupling_plan.stages:
        if item.fallback_backend:
            diagnostics.append({
                "severity": "warning", "code": "coupling_backend_fallback",
                "stage": item.stage_id, "message": item.fallback_reason,
            })
    interactions = getattr(world, "interactions", None)
    if getattr(interactions, "enabled", False):
        stages.insert(1, SimulationStage(
            "particle_interactions", "long_and_short_range_interactions",
            reads=["particles"], writes=["particles"],
            parameters={
                "gravity": bool(interactions.gravity_constant),
                "electrostatic": bool(interactions.coulomb_constant),
                "lennard_jones": bool(interactions.lennard_jones_epsilon),
                "yukawa": bool(interactions.yukawa_strength),
                "acceleration_structure": "exact_reference_or_backend_accelerated",
                "long_range_method": interactions.resolved_long_range_method(particle_count),
                "opening_angle": float(interactions.opening_angle),
                "short_range_method": interactions.resolved_short_range_method(particle_count),
            },
        ))
    if getattr(world, "volumes", None):
        projection = {name: max(0, int(volume.pressure_iterations)) for name, volume in world.volumes.items()}
        operations = ["advect", "dissipate", "combust", "cool", "buoyancy"]
        if any(projection.values()):
            operations.append("project")
        stages.append(SimulationStage(
            "volume", "sparse_volume_solve", reads=["sparse_volume"], writes=["sparse_volume"],
            parameters={
                "operations": operations,
                "advection": "conservative_forward_trilinear",
                "projection_iterations": projection,
            },
        ))
    if getattr(world, "pic_grids", None):
        stages.insert(1, SimulationStage(
            "pic_fields", "charge_deposit_poisson_field_sample",
            reads=["particles"], writes=["electromagnetic_grid", "particles"],
            parameters={"operations": ["cic_deposit", "poisson", "electric_gradient", "cic_sample"]},
        ))
    if getattr(world, "magnetic_grids", None):
        stages.insert(1, SimulationStage(
            "magnetic_induction", "induction_diffusion_divergence_clean",
            reads=["particles", "magnetic_grid"], writes=["magnetic_grid", "particles"],
            parameters={"operations": ["velocity_deposit", "induction", "resistive_diffusion", "divergence_clean", "lorentz_sample"]},
        ))
    if set(domains) & {"fluid", "effect", "volume", "rigid"}:
        stages.append(SimulationStage(
            "secondary", "secondary_effect_generation", reads=["particles", "events"],
            writes=["secondary"], parameters={"outputs": ["foam", "spray", "mist", "debris", "dust"]},
        ))
    if "fluid" in domains or "surface" in domains:
        stages.append(SimulationStage(
            "surface", "particle_or_field_meshing", reads=["particles"], writes=["surface_mesh"],
            parameters={"preview_decimation": True, "production_meshing": True},
        ))
    if getattr(world, "effect_system", None) is not None:
        stateless = effect_system_is_stateless(world.effect_system)
        stages.append(SimulationStage(
            "effects", "stateless_effect" if stateless and execution_profile.stateless_effects else "stateful_effect_graph",
            reads=["particles", "events"], writes=["particles", "events"],
            parameters={"stateless_eligible": stateless, "subgraphs": sorted(subgraphs)},
        ))
    if channel_resources:
        stages.append(SimulationStage(
            "data_channels", "typed_event_routing", reads=["events"], writes=channel_resources,
            parameters={"channels": sorted(data_channels), "bounded": True, "tick_deterministic": True},
        ))
    stages.extend(post_coupling)
    stages.append(SimulationStage("render_prepare", "render_stream_compaction", reads=["particles"], writes=["events"]))
    stages.append(SimulationStage(
        "cache", "versioned_resumable_cache", reads=["particles", "events"], writes=["cache_frames"],
        enabled=False, parameters={"resume_supported": True, "checkpoint_supported": True},
    ))
    outputs = _compiled_outputs(domains, execution_profile)
    compiled = CompiledSimulationIR(
        execution_profile,
        selected_backend,
        domains,
        resources,
        stages,
        outputs,
        diagnostics,
        {
            "source_substeps": int(getattr(world, "substeps", 1)),
            "compiled_substeps": max(1, round(int(getattr(world, "substeps", 1)) * execution_profile.substep_scale)),
            "target_frame_ms": execution_profile.target_frame_ms,
            "particle_budget": min(selected_backend.max_particles, max(1, round(particle_count * execution_profile.particle_scale))),
            "reference_world_attached": True,
            "requested_backend": plan["requested_backend"],
            "backend_order": plan["backend_order"],
            "planned_backend": planned,
            "selection_reasons": [item["message"] for item in plan["diagnostics"]],
            "actual_backend": None,
            "execution_state": "pending",
            "scale": asdict(getattr(world, "scale", {})) if hasattr(getattr(world, "scale", None), "__dataclass_fields__") else {},
            # v1 readers use execution_backend as a prediction before the first tick.
            "execution_backend": planned,
            "gpu_resident": False,
            "workflow": dict(getattr(getattr(world, "effect_system", None), "workflow", {}) or {}),
            "multiphysics_coupling": coupling_plan.to_dict(),
        },
    )
    errors = compiled.validate()
    if errors:
        raise ValueError("Invalid compiled simulation IR: " + "; ".join(errors))
    return compiled


def synchronize_simulation_inputs(world: Any) -> None:
    """A fallback must read the latest positions and volume cells before stepping."""
    if getattr(world, "_gpu_buffers_authoritative", False):
        from .tc_gpu_compute_service import synchronize_gpu_world
        if not synchronize_gpu_world(world):
            from .tc_simulation_gpu_backend_service import synchronize_gpu_particles
            synchronize_gpu_particles(world)
    if getattr(world, "_gpu_volumes_authoritative", False):
        from .tc_simulation_gpu_volume_service import synchronize_gpu_sparse_volumes
        synchronize_gpu_sparse_volumes(world)
    if getattr(world, "_native_buffers_authoritative", False):
        from .tc_simulation_native_backend_service import synchronize_native_particles
        synchronize_native_particles(world)
    if getattr(world, "_native_volumes_authoritative", False):
        from .tc_simulation_native_volume_service import synchronize_native_sparse_volumes
        synchronize_native_sparse_volumes(world)
    for owner in ("gpu", "native"):
        for resource in ("buffers", "volumes"):
            if getattr(world, f"_{owner}_{resource}_authoritative", False):
                raise RuntimeError(f"Could not read {owner} {resource} for reference simulation.")


def execute_compiled_reference(compiled: CompiledSimulationIR, world: Any, dt: float) -> None:
    """Execute a compatible compiled plan with the deterministic reference solver.

    :param compiled: Validated simulation IR.
    :param world: Mutable reference simulation world.
    :param dt: Tick duration in seconds.
    :return: None.
    """

    synchronize_simulation_inputs(world)
    substeps = int(getattr(world, "substeps", 1))
    iterations = int(getattr(world, "constraint_iterations", 1))
    try:
        world.substeps = int(compiled.metadata["compiled_substeps"])
        constraint_stage = next(stage for stage in compiled.stages if stage.stage_id == "constraints")
        world.constraint_iterations = int(constraint_stage.iterations)
        world.step(float(dt))
    finally:
        world.substeps = substeps
        world.constraint_iterations = iterations


def execute_compiled_simulation(compiled: CompiledSimulationIR, world: Any, dt: float) -> dict[str, Any]:
    """Dispatch one compiled tick to the installed runtime backend."""
    compiled.metadata.update(execution_state="running", actual_backend=None, execution_backend=None, gpu_resident=False)
    for key in ("dispatch_telemetry", "last_execution", "execution_error"):
        compiled.metadata.pop(key, None)
    try:
        telemetry = _execute_tick(compiled, world, dt)
    except Exception as error:
        # An executor may have modified the world. Never replay the same tick speculatively.
        compiled.metadata.update(execution_state="failed", execution_error=str(error),
                                 execution_backend=None, actual_backend=None, gpu_resident=False)
        raise
    compiled.metadata.update(execution_state="completed", actual_backend=telemetry["execution_backend"])
    return telemetry


def execute_simulation_fallback(
    compiled: CompiledSimulationIR, world: Any, dt: float, declined: str, reasons: list[str],
) -> dict[str, Any]:
    """Advance a tick only after the previous provider declined or restored its inputs."""
    order = tuple(compiled.metadata.get("backend_order") or ("gpu_compute", "native_cpu", "reference_cpu"))
    remaining = order[order.index(declined) + 1:] if declined in order else ("reference_cpu",)
    failures = list(reasons)
    for name in remaining:
        limit = _backend_limit(name, compiled.domains)
        if limit:
            failures.append(f"{name}: {limit}")
            continue
        synchronize_simulation_inputs(world)
        started = time.perf_counter()
        result = SIMULATION_EXECUTORS[name](compiled, world, float(dt))
        if result is not None and not isinstance(result, dict):
            raise TypeError("A simulation executor must return a receipt dictionary or None.")
        receipt = dict(result or {})
        receipt.setdefault("execution_backend", name)
        receipt["fallback_reasons"] = failures + list(receipt.get("fallback_reasons") or [])
        if name == "reference_cpu":
            receipt.setdefault("stage_ms", {"reference_fallback": (time.perf_counter() - started) * 1000.0})
            receipt.setdefault("buffer_residency", "host_objects")
            receipt.setdefault("dispatches", 1)
        return receipt
    raise RuntimeError("Cannot advance the simulation. " + " ".join(failures))


def _execute_tick(compiled: CompiledSimulationIR, world: Any, dt: float) -> dict[str, Any]:
    execution_backend = compiled.backend.backend_id
    forced_fallback_reasons = list(compiled.metadata.get("selection_reasons") or [])
    coupling = dict(compiled.metadata.get("multiphysics_coupling") or {})
    if int(coupling.get("fallback_stage_count", 0) or 0) > 0 and execution_backend != "reference_cpu":
        execution_backend = "reference_cpu"
        forced_fallback_reasons.append(
            f"{coupling['fallback_stage_count']} multiphysics coupling stage(s) require reference execution; "
            "hybrid per-stage device scheduling is not installed."
        )
    reason = _backend_limit(execution_backend, compiled.domains)
    started = time.perf_counter()
    if reason:
        if execution_backend == "reference_cpu":
            raise RuntimeError("Cannot advance the simulation. " + reason)
        result = execute_simulation_fallback(compiled, world, dt, execution_backend, [reason])
        execution_backend = result["execution_backend"]
    else:
        result = SIMULATION_EXECUTORS[execution_backend](compiled, world, float(dt))
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if result is not None and not isinstance(result, dict):
        raise TypeError("A simulation executor must return a receipt dictionary or None.")
    backend_receipt = dict(result or {})
    if execution_backend != compiled.metadata.get("planned_backend") and execution_backend == compiled.backend.backend_id:
        # An embedded host may have installed the portable target since compilation.
        forced_fallback_reasons = []
    if forced_fallback_reasons:
        backend_receipt["fallback_reasons"] = [*backend_receipt.get("fallback_reasons", ()), *forced_fallback_reasons]
    execution_backend = str(backend_receipt.get("execution_backend") or execution_backend)
    if execution_backend not in BACKENDS:
        raise ValueError(f"Executor reported an unregistered backend: {execution_backend}")
    actual_capabilities = BACKENDS[execution_backend]
    compiled.metadata["execution_backend"] = execution_backend
    compiled.metadata["gpu_resident"] = bool(
        actual_capabilities.execution_device == "gpu"
        and backend_receipt.get("buffer_residency") in {"device", "gpu", "persistent_device"}
    )
    if execution_backend != compiled.backend.backend_id and not any(
        item.get("code") == "runtime_backend_fallback" for item in compiled.diagnostics
    ):
        reasons = "; ".join(backend_receipt.get("fallback_reasons") or [])
        compiled.diagnostics.append({
            "severity": "warning", "code": "runtime_backend_fallback",
            "message": f"Executed on {execution_backend} instead of {compiled.backend.backend_id}."
                       + (f" {reasons}" if reasons else ""),
        })
    telemetry = {
        "schema": "tech_connector.simulation_execution.v1",
        "requested_backend": compiled.metadata.get("requested_backend", "auto"),
        "planned_backend": compiled.metadata.get("planned_backend", compiled.backend.backend_id),
        "compiled_backend": compiled.backend.backend_id,
        "execution_backend": execution_backend,
        "execution_device": actual_capabilities.execution_device,
        "gpu_resident": bool(compiled.metadata["gpu_resident"]),
        "resident_output": bool(backend_receipt.get("resident_output", False)),
        "synchronization_points": int(backend_receipt.get("synchronization_points", 0) or 0),
        "readback_free": bool(
            compiled.metadata["gpu_resident"]
            and backend_receipt.get("resident_output", False)
            and int(backend_receipt.get("synchronization_points", 0) or 0) == 0
        ),
        "elapsed_ms": elapsed_ms,
        "target_frame_ms": compiled.profile.target_frame_ms,
        "within_budget": elapsed_ms <= compiled.profile.target_frame_ms,
        "particle_count": len(getattr(world, "particles", ()) or ()),
        "stage_ms": dict(backend_receipt.get("stage_ms") or {"monolithic_reference": elapsed_ms}),
        "memory_bytes": int(backend_receipt.get("memory_bytes", 0) or 0),
        "backend_receipt": backend_receipt,
    }
    compiled.metadata["last_execution"] = telemetry
    history = list(compiled.metadata.get("execution_history") or [])
    history.append({key: value for key, value in telemetry.items() if key != "backend_receipt"})
    compiled.metadata["execution_history"] = history[-120:]
    return telemetry


register_simulation_executor("reference_cpu", execute_compiled_reference)


def effect_system_is_stateless(system: Any) -> bool:
    if (getattr(system, "event_bindings", None) or getattr(system, "data_channel_bindings", None)
            or getattr(system, "data_channel_consumers", None)):
        return False
    supported = {
        "initialize", "add_velocity", "rotation", "gravity", "drag", "vortex", "curl_noise",
        "orbit", "kill_box", "color_over_life", "size_over_life",
    }
    return all(
        str(module.module_type) in supported
        for emitter in getattr(system, "emitters", ()) or ()
        for module in getattr(emitter, "modules", ()) or ()
    )


def _backend_preferences(requested: str, order: tuple[str, ...] | None, authored_backend: str) -> tuple[str, ...]:
    """A call overrides an authored preference. Every chain ends with the portable solver."""
    if order is not None:
        if requested != "auto" or not isinstance(order, (list, tuple)) or not order:
            raise ValueError("Choose a backend or provide a nonempty backend order for Auto.")
        names = tuple(str(item).strip().lower() for item in order)
        if len(set(names)) != len(names) or "reference_cpu" in names[:-1]:
            raise ValueError("Choose each backend once and put reference_cpu last.")
        unknown = sorted(set(names) - BACKENDS.keys())
        if unknown:
            raise ValueError("Unknown simulation backends: " + ", ".join(unknown))
    else:
        if requested == "auto":
            requested = str(authored_backend or "auto").strip().lower()
        if requested == "reference_cpu":
            return ("reference_cpu",)
        names = ("native_cpu",) if requested in {"auto", "native_cpu"} else (requested, "native_cpu")
    return names if names[-1] == "reference_cpu" else (*names, "reference_cpu")


def _backend_limit(backend_id: str, domains: list[str]) -> str:
    if backend_id not in BACKENDS:
        return "No provider is registered under this name."
    status = simulation_backend_status(backend_id)
    if not status["available"]:
        return status["reason"]
    missing = sorted(set(domains).difference(status["domains"]))
    return "Unsupported simulation types: " + ", ".join(missing) if missing else ""


def _select_backend(
    domains: list[str], order: tuple[str, ...], *, portable_auto: bool,
) -> tuple[SimulationBackendCapabilities, list[dict[str, Any]]]:
    rejected = []
    for name in order:
        reason = _backend_limit(name, domains)
        if reason:
            rejected.append(f"{name}: {reason}")
            continue
        if not rejected:
            return BACKENDS[name], []
        code = "requested_backend_native_fallback" if name == "native_cpu" else "requested_backend_unavailable"
        target = name
        # Preserve a portable native IR for Auto in embedded hosts without NumPy.
        if portable_auto and name == "reference_cpu" and set(domains) <= set(BACKENDS["native_cpu"].domains):
            target, code = "native_cpu", "production_backend_unavailable"
        return BACKENDS[target], [{
            "severity": "warning", "code": code,
            "message": f"Using {name}. " + " ".join(rejected),
        }]
    raise RuntimeError("No compatible simulation executor. " + " ".join(rejected))


def _simulation_domains(world: Any) -> list[str]:
    phases = {str(particle.phase) for particle in getattr(world, "particles", ()) or ()}
    domains: set[str] = set()
    if "cloth" in phases:
        domains.add("cloth")
    if phases & {"softbody", "reformable"}:
        domains.add("softbody")
    if "fluid" in phases:
        domains.add("fluid")
    if "rigid_cluster" in phases:
        domains.add("rigid")
    if phases - {"cloth", "softbody", "reformable", "fluid", "rigid_cluster"} or getattr(world, "emitters", None):
        domains.add("particle")
    if getattr(world, "volumes", None):
        domains.add("volume")
    if getattr(world, "effect_system", None) is not None:
        domains.add("effect")
        workflow = dict(getattr(world.effect_system, "workflow", {}) or {})
        workflow_domain = str(dict(workflow.get("solver", {}) or {}).get("domain", ""))
        if workflow_domain:
            domains.add(workflow_domain)
    if getattr(world, "deformable_surfaces", None):
        domains.add("surface")
    return sorted(domains or {"particle"})


def _compiled_outputs(domains: list[str], profile: SimulationExecutionProfile) -> list[dict[str, Any]]:
    outputs = [{"role": "runtime_state", "format": "tc.sim.buffers", "required": True}]
    if "volume" in domains:
        outputs.append({"role": "volume", "format": "tc.sparse_volume", "required": True})
    if set(domains) & {"cloth", "softbody", "rigid"}:
        outputs.append({"role": "deformation", "format": "tc.deformation_stream", "required": True})
    if "effect" in domains:
        outputs.append({"role": "render_streams", "format": f"tc.render.{profile.render_style}", "required": True})
        outputs.append({"role": "events", "format": "tc.runtime.event_stream", "required": True})
    return outputs


try:
    from tech_connector.game_engine.runtime.tc_simulation_native_backend_service import install_native_cpu_backend
    install_native_cpu_backend()
except ImportError:  # pragma: no cover - NumPy-free embedded DCC interpreters retain the reference backend.
    pass

try:
    from tech_connector.game_engine.runtime.tc_simulation_gpu_backend_service import install_gpu_compute_backend
    install_gpu_compute_backend()
except (ImportError, KeyError):  # pragma: no cover - optional compute providers remain explicitly unavailable.
    pass
