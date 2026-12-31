"""Conformance coverage for the qualified native GPU particle stage."""

from __future__ import annotations

from pathlib import Path
import sys

import numpy as np
import pytest

from tech_connector.game_engine.runtime import tc_simulation_ir_service as ir
from tech_connector.game_engine.runtime import tc_gpu_compute_service as compute
from tech_connector.game_engine.runtime.tc_gpu_compute_service import (
    NATIVE_LIBRARY_CANDIDATES,
    NativeD3D11ParticleCompute,
    gpu_world_eligibility,
)
from tech_connector.game_engine.runtime.tc_simulation_service import (
    DistanceConstraint,
    ForceField,
    GeometryEmitter,
    PlaneCollider,
    SphereCollider,
    SimulationParticle,
    SimulationWorld,
)


requires_d3d11 = pytest.mark.skipif(
    sys.platform != "win32" or not any(Path(path).exists() for path in NATIVE_LIBRARY_CANDIDATES),
    reason="The native D3D11 compute library is not available in this build.",
)


def _simple_world() -> SimulationWorld:
    return SimulationWorld(
        particles=[
            SimulationParticle((0.0, 1.0, 0.0), velocity=(1.0, 0.0, 0.0), material="water"),
            SimulationParticle((1.0, 2.0, 3.0), velocity=(-1.0, 0.5, 0.25), material="water"),
        ],
        fields=[ForceField()],
        substeps=3,
        constraint_iterations=1,
        self_collision=False,
    )


@requires_d3d11
def test_native_gpu_integration_matches_reference_solver() -> None:
    gpu_world = _simple_world()
    reference_world = _simple_world()
    reference_world.step(1.0 / 60.0)

    telemetry = NativeD3D11ParticleCompute().dispatch(gpu_world, 1.0 / 60.0)

    assert telemetry.backend == "d3d11"
    assert telemetry.particle_count == 2
    assert telemetry.workgroups == 1
    assert telemetry.readback_bytes == 64
    assert not telemetry.gpu_resident
    for actual, expected in zip(gpu_world.particles, reference_world.particles):
        assert actual.position == pytest.approx(expected.position, abs=2.0e-6)
        assert actual.velocity == pytest.approx(expected.velocity, abs=2.0e-6)


@requires_d3d11
def test_native_gpu_dispatches_large_array_in_workgroups() -> None:
    service = NativeD3D11ParticleCompute()
    positions = np.zeros((1000, 4), dtype=np.float32)
    velocities = np.zeros((1000, 4), dtype=np.float32)
    positions[:, 3] = 1.0

    telemetry = service.integrate_arrays(positions, velocities, substeps=2)

    assert telemetry.workgroups == 4
    assert positions[0, 1] < 0.0
    assert velocities[0, 1] < 0.0
    assert telemetry.dispatch_ms > 0.0


@requires_d3d11
def test_resident_gpu_step_defers_cpu_readback() -> None:
    service = NativeD3D11ParticleCompute()
    positions = np.asarray([[0.0, 1.0, 0.0, 0.03]], dtype=np.float32)
    velocities = np.zeros((1, 4), dtype=np.float32)
    original_positions = positions.copy()

    upload = service.upload_resident_arrays(positions, velocities)
    step = service.step_resident(dt=1.0 / 60.0, substeps=2)

    assert service.resident_particle_count == 1
    assert upload.gpu_resident and upload.upload_bytes == 32
    assert step.gpu_resident and not step.synchronized_readback
    assert step.upload_bytes == 0 and step.readback_bytes == 0
    assert positions == pytest.approx(original_positions)

    readback = service.readback_resident(positions, velocities)
    assert readback.readback_bytes == 32
    assert positions[0, 1] < original_positions[0, 1]


@requires_d3d11
def test_gpu_plane_collision_matches_reference_solver() -> None:
    def world() -> SimulationWorld:
        return SimulationWorld(
            particles=[SimulationParticle((0.0, 0.025, 0.0), velocity=(0.5, -1.0, 0.0), radius=0.03)],
            fields=[ForceField()], plane_colliders=[PlaneCollider(friction=0.4, restitution=0.2)],
            substeps=3, constraint_iterations=2, self_collision=False,
        )

    gpu_world = world()
    reference_world = world()
    reference_world.step(1.0 / 60.0)

    telemetry = NativeD3D11ParticleCompute().dispatch(gpu_world, 1.0 / 60.0)

    assert "plane_collision" in telemetry.supported_stages
    assert gpu_world.particles[0].position == pytest.approx(reference_world.particles[0].position, abs=2.0e-6)
    assert gpu_world.particles[0].velocity == pytest.approx(reference_world.particles[0].velocity, abs=2.0e-6)


@requires_d3d11
def test_gpu_sessions_keep_multiple_worlds_isolated() -> None:
    first = NativeD3D11ParticleCompute()
    second = NativeD3D11ParticleCompute()
    assert first.session_id != second.session_id
    first_positions = np.asarray([[0.0, 1.0, 0.0, 0.03]], dtype=np.float32)
    second_positions = np.asarray([[0.0, 10.0, 0.0, 0.03]], dtype=np.float32)
    first_velocities = np.zeros_like(first_positions)
    second_velocities = np.zeros_like(second_positions)

    first.upload_resident_arrays(first_positions, first_velocities)
    second.upload_resident_arrays(second_positions, second_velocities)
    first.step_resident(acceleration=(0.0, -10.0, 0.0), dt=0.1)
    second.step_resident(acceleration=(0.0, 5.0, 0.0), dt=0.1)
    first.readback_resident(first_positions, first_velocities)
    second.readback_resident(second_positions, second_velocities)

    assert first_positions[0, 1] == pytest.approx(0.9, abs=2.0e-6)
    assert second_positions[0, 1] == pytest.approx(10.05, abs=2.0e-6)
    first.close()
    assert first.resident_particle_count == 0
    assert second.resident_particle_count == 1
    second.close()


@requires_d3d11
def test_gpu_sphere_collision_matches_reference_solver() -> None:
    def world() -> SimulationWorld:
        return SimulationWorld(
            particles=[SimulationParticle(
                (0.95, 0.0, 0.0), velocity=(-1.0, 0.8, 0.0), radius=0.1, material="water"
            )],
            fields=[], sphere_colliders=[SphereCollider((0.0, 0.0, 0.0), 1.0, friction=0.35, restitution=0.4)],
            substeps=2, constraint_iterations=2, self_collision=False,
        )

    gpu_world = world()
    reference_world = world()
    reference_world.step(1.0 / 60.0)

    telemetry = NativeD3D11ParticleCompute().dispatch(gpu_world, 1.0 / 60.0)

    assert "sphere_collision" in telemetry.supported_stages
    assert gpu_world.particles[0].position == pytest.approx(reference_world.particles[0].position, abs=3.0e-6)
    assert gpu_world.particles[0].velocity == pytest.approx(reference_world.particles[0].velocity, abs=2.0e-5)


def test_gpu_eligibility_fails_closed_for_unqualified_constraints() -> None:
    world = _simple_world()
    constraint = DistanceConstraint(0, 1, 1.0)
    world.constraints.append(constraint)
    assert gpu_world_eligibility(world) == (True, "")

    constraint.break_threshold = 1.0
    eligible, reason = gpu_world_eligibility(world)

    assert not eligible
    assert "distance constraints" in reason and "breaking" in reason


def test_gpu_eligibility_rejects_incompatible_material_responses() -> None:
    world = _simple_world()
    world.particles[1].material = "goo"

    eligible, reason = gpu_world_eligibility(world)

    assert not eligible
    assert "material-neighbor" in reason


@requires_d3d11
@pytest.mark.parametrize("resident", [False, True])
def test_compiled_gpu_and_reference_handoff_preserve_motion(monkeypatch, resident):
    # Exercise the provider Garden actually dispatches, even on a machine with CuPy installed.
    monkeypatch.setattr(ir, "BACKENDS", dict(ir.BACKENDS))
    monkeypatch.setattr(ir, "SIMULATION_EXECUTORS", dict(ir.SIMULATION_EXECUTORS))
    compute._register_service(NativeD3D11ParticleCompute())
    world, expected = _simple_world(), _simple_world()
    compiled = ir.compile_simulation_world(world, backend_order=("gpu_compute", "reference_cpu"))
    assert compiled.metadata["planned_backend"] == "gpu_compute"
    assert compiled.metadata["actual_backend"] is None
    assert not compiled.metadata["gpu_resident"]
    compiled.metadata["gpu_resident_output"] = resident
    dt = 1 / 60
    first = ir.execute_compiled_simulation(compiled, world, dt)
    expected.step(dt)
    receipt = first["backend_receipt"]
    assert first["execution_backend"] == "gpu_compute"
    assert receipt["compute_provider"] == "d3d11"
    assert receipt["workgroups"] > 0 and first["particle_count"] == 2
    assert receipt["dispatch_telemetry"]["readback_bytes"] == (0 if resident else 64)
    assert first["resident_output"] is resident
    if resident:
        warm = ir.execute_compiled_simulation(compiled, world, dt)
        expected.step(dt)
        assert warm["readback_free"]
        assert warm["backend_receipt"]["dispatch_telemetry"]["upload_bytes"] == 0
    else:
        assert not first["readback_free"]
        for actual, reference in zip(world.particles, expected.particles):
            assert actual.position == pytest.approx(reference.position, abs=2e-6)
            assert actual.velocity == pytest.approx(reference.velocity, abs=2e-6)

    del ir.SIMULATION_EXECUTORS["gpu_compute"]
    fallback = ir.execute_compiled_simulation(compiled, world, dt)
    expected.step(dt)
    assert fallback["execution_backend"] == "reference_cpu"
    assert fallback["backend_receipt"]["fallback_reasons"]
    assert not fallback["gpu_resident"] and "dispatch_telemetry" not in compiled.metadata
    assert len(world.particles) == len(expected.particles) == 2
    for actual, reference in zip(world.particles, expected.particles):
        assert actual.position == pytest.approx(reference.position, abs=2e-6)
        assert actual.velocity == pytest.approx(reference.velocity, abs=2e-6)


@requires_d3d11
def test_gpu_decline_respects_fallback_chain_and_emits_once(monkeypatch):
    monkeypatch.setattr(ir, "BACKENDS", dict(ir.BACKENDS))
    monkeypatch.setattr(ir, "SIMULATION_EXECUTORS", dict(ir.SIMULATION_EXECUTORS))
    compute._register_service(NativeD3D11ParticleCompute())
    world = _simple_world()
    world.emitters.append(GeometryEmitter([(0, 1, 0), (1, 1, 0), (0, 1, 1)], [(0, 1, 2)], rate=60))
    compiled = ir.compile_simulation_world(world, backend_order=("gpu_compute", "reference_cpu"))
    tick = ir.execute_compiled_simulation(compiled, world, 1 / 60)
    assert tick["compiled_backend"] == "gpu_compute" and tick["execution_backend"] == "reference_cpu"
    assert "emitters" in str(tick["backend_receipt"]["fallback_reasons"])
    assert world.emitters[0].emitted_count == 1
    assert len(world.particles) == 3 and world.time_seconds == pytest.approx(1 / 60)


@requires_d3d11
def test_resident_checkpoint_readback_and_restore_keep_authoritative_motion(monkeypatch):
    from tech_connector.game_engine.runtime.tc_simulation_runtime_service import SimulationRuntimeInstance
    monkeypatch.setattr(ir, "BACKENDS", dict(ir.BACKENDS))
    monkeypatch.setattr(ir, "SIMULATION_EXECUTORS", dict(ir.SIMULATION_EXECUTORS))
    compute._register_service(NativeD3D11ParticleCompute())
    runtime = SimulationRuntimeInstance(_simple_world(), backend="gpu_compute", checkpoint_interval=0)
    runtime.compiled.metadata["gpu_resident_output"] = True
    expected = _simple_world()
    for _ in range(2):
        expected.step(1 / 60)
        runtime.advance(1 / 60, materialize_streams=False, include_state_hash=False)
    assert runtime.compiled.metadata["last_execution"]["readback_free"]
    checkpoint = runtime.capture_checkpoint()
    assert not hasattr(checkpoint.world, "_compiled_d3d11_service")
    assert runtime.compiled.metadata["last_execution"]["gpu_readback"]
    assert not runtime.compiled.metadata["last_execution"]["readback_free"]
    for current, reference in zip(checkpoint.world.particles, expected.particles):
        assert current.position == pytest.approx(reference.position, abs=2e-6)
    runtime.enable_cache()
    runtime.advance(1 / 60, materialize_streams=False, include_state_hash=False)
    expected.step(1 / 60)
    assert runtime.cache.frames[3].positions[0] == pytest.approx(expected.particles[0].position, abs=2e-6)
    runtime.rollback(2)
    assert runtime.deployment_manifest()["actual_backend"] is None
    runtime.advance(1 / 60)
    assert runtime.world.particles[0].position == pytest.approx(expected.particles[0].position, abs=2e-6)
