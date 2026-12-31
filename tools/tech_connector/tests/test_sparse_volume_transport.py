"""Independent physical controls for sparse transport through both CPU simulation paths."""

from __future__ import annotations

import copy
import math

import pytest

from tech_connector.game_engine.runtime.tc_simulation_gpu_backend_service import gpu_backend_support
from tech_connector.game_engine.runtime.tc_simulation_ir_service import (
    compile_simulation_world, execute_compiled_simulation,
)
from tech_connector.game_engine.runtime.tc_simulation_native_volume_service import (
    NativeSparseVolumeBuffers, synchronize_native_sparse_volumes,
)
from tech_connector.game_engine.runtime.tc_simulation_runtime_service import copy_simulation_world
from tech_connector.game_engine.runtime.tc_simulation_service import (
    SimulationWorld, SparseVolume, SparseVolumeCell, create_sparse_fire_volume,
)


def _pulse(velocity=(1.0, 0.0, 0.0), **settings):
    volume = SparseVolume(voxel_size=0.1, dissipation=0, cooling=0, buoyancy=0, **settings)
    volume.cells[(0, 0, 0)] = SparseVolumeCell(density=1.0, velocity=velocity)
    return SimulationWorld(volumes={"pulse": volume}, fields=[])


def _advance(world, backend, count, dt):
    plan = compile_simulation_world(world, backend=backend)
    for _ in range(count):
        result = execute_compiled_simulation(plan, world, dt)
        assert result["execution_backend"] == backend
    return world.volumes["pulse"]


@pytest.mark.parametrize("backend", ["reference_cpu", "native_cpu"])
@pytest.mark.parametrize("velocity", [(1, 0, 0), (-0.37, 0.48, 0.99), (3.25, -5.5, 1)])
def test_density_mass_and_centroid_follow_world_velocity(backend, velocity):
    world = _pulse(velocity)
    volume = _advance(world, backend, 10, 0.05)
    mass = math.fsum(cell.density for cell in volume.cells.values()) * volume.voxel_size ** 3
    assert mass == pytest.approx(0.001, rel=1e-10, abs=1e-14)
    for axis, speed in enumerate(velocity):
        moment = math.fsum(key[axis] * cell.density for key, cell in volume.cells.items())
        assert moment * volume.voxel_size ** 4 / mass == pytest.approx(speed * 0.5, abs=1e-10)
    assert all(0 < cell.density <= 1.0 for cell in volume.cells.values())


@pytest.mark.parametrize("backend", ["reference_cpu", "native_cpu"])
def test_no_drift_and_no_density_cutoff_for_dilute_stationary_material(backend):
    world = _pulse((0, 0, 0))
    world.volumes["pulse"].cells[(7, -9, 99)] = SparseVolumeCell(density=1e-7)
    before = copy.deepcopy(world.volumes["pulse"].cells)
    assert _advance(world, backend, 10, 0.05).cells == before


@pytest.mark.parametrize("backend", ["reference_cpu", "native_cpu"])
def test_closed_bounds_keep_material_at_domain_edges(backend):
    world = _pulse((1, -1, 2), bounds=((-1, -3, 0), (2, 1, 4)))
    volume = _advance(world, backend, 6, 0.1)
    assert set(volume.cells) == {(2, -3, 4)}
    assert volume.cells[(2, -3, 4)].density == pytest.approx(1.0)


@pytest.mark.parametrize("backend", ["reference_cpu", "native_cpu"])
def test_converging_sources_mix_carried_fields_without_wrong_neighbor_reads(backend):
    world = _pulse()
    volume = world.volumes["pulse"]
    volume.cells[(0, 0, 0)] = SparseVolumeCell(
        density=1, velocity=(1, 0, 0), temperature=200, fuel=0.5, flame=0.2, emission=10,
    )
    volume.cells[(2, 0, 0)] = SparseVolumeCell(
        density=3, velocity=(-1, 0, 0), temperature=80, fuel=0.2, flame=0.1, emission=2,
    )
    _advance(world, backend, 1, 0.1)
    assert set(volume.cells) == {(1, 0, 0)}
    merged = volume.cells[(1, 0, 0)]
    assert merged.density == 4
    assert merged.temperature == 110
    assert merged.velocity == (-0.5, 0, 0)
    assert merged.emission == 12
    assert merged.fuel == pytest.approx(0.67)
    assert merged.flame == pytest.approx(0.367)


@pytest.mark.parametrize("backend", ["reference_cpu", "native_cpu"])
def test_buoyancy_produces_transport_on_next_step(backend):
    world = create_sparse_fire_volume()
    compiled = compile_simulation_world(world, backend=backend)
    for step in range(2):
        execute_compiled_simulation(compiled, world, 0.05)
        cells = world.volumes["fire"].cells
        assert max(key[1] for key in cells) == step


def test_native_resident_outputs_survive_readback_mode_changes_and_volume_replacement():
    world = _pulse()
    plan = compile_simulation_world(world, backend="native_cpu")
    plan.metadata["native_volume_resident_output"] = True
    execute_compiled_simulation(plan, world, 0.1)
    assert set(world.volumes["pulse"].cells) == {(0, 0, 0)}
    plan.metadata["native_volume_resident_output"] = False
    result = execute_compiled_simulation(plan, world, 0.1)
    assert result["backend_receipt"]["volume_reused_resident_state"]
    assert result["backend_receipt"]["volume_synchronization_points"] == 1
    assert set(world.volumes["pulse"].cells) == {(2, 0, 0)}
    plan.metadata["native_volume_resident_output"] = True
    execute_compiled_simulation(plan, world, 0.1)
    world.volumes["pulse"] = _pulse((-1, 0, 0)).volumes["pulse"]
    execute_compiled_simulation(plan, world, 0.1)
    assert synchronize_native_sparse_volumes(world)
    assert set(world.volumes["pulse"].cells) == {(-1, 0, 0)}


def test_snapshot_reads_latest_resident_cells_and_resumes_without_replaying_displacement():
    world = _pulse()
    plan = compile_simulation_world(world, backend="native_cpu")
    plan.metadata["native_volume_resident_output"] = True
    for _ in range(4):
        result = execute_compiled_simulation(plan, world, 0.1)
        assert result["backend_receipt"]["volume_buffer_reallocations"] == 1
    snapshot = copy_simulation_world(world)
    assert set(snapshot.volumes["pulse"].cells) == {(4, 0, 0)}
    resumed = _advance(snapshot, "reference_cpu", 1, 0.1)
    assert set(resumed.cells) == {(5, 0, 0)}
    assert set(world.volumes["pulse"].cells) == {(4, 0, 0)}


def test_projection_rebuilds_stencils_on_new_voxels_and_agrees_with_reference():
    world = _pulse(pressure_iterations=4)
    volume = world.volumes["pulse"]
    volume.cells[(2, 0, 0)] = SparseVolumeCell(density=0.25, velocity=(-0.2, 0, 0))
    baseline = _advance(copy.deepcopy(world), "reference_cpu", 4, 0.05)
    actual = _advance(world, "native_cpu", 4, 0.05)
    assert actual.cells.keys() == baseline.cells.keys()
    for key, expected in baseline.cells.items():
        assert actual.cells[key].velocity == pytest.approx(expected.velocity)
        assert actual.cells[key].density == pytest.approx(expected.density)


def test_compilation_describes_real_cpu_stages_and_disallows_unimplemented_device_transport():
    world = _pulse()
    compiled = compile_simulation_world(world, profile="mobile", backend="native_cpu")
    stage = next(stage for stage in compiled.stages if stage.stage_id == "volume")
    assert stage.reads == ["sparse_volume"]
    assert stage.parameters["operations"] == ["advect", "dissipate", "combust", "cool", "buoyancy"]
    grid = next(resource for resource in compiled.resources if resource.resource_id == "sparse_volume")
    assert grid.metadata["resolution_scale"] == 1.0
    assert grid.metadata["voxel_sizes"] == {"pulse": 0.1}
    world.volumes["pulse"].pressure_iterations = 3
    compiled = compile_simulation_world(world, backend="reference_cpu")
    stage = next(stage for stage in compiled.stages if stage.stage_id == "volume")
    assert stage.parameters["operations"][-1] == "project"
    assert stage.parameters["projection_iterations"] == {"pulse": 3}
    supported, reasons = gpu_backend_support(world)
    assert not supported and any("advection" in reason for reason in reasons)


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("fault", ["bounds", "spacing", "velocity", "step"])
def test_invalid_motion_fails_before_modifying_density(native, fault):
    volume = _pulse().volumes["pulse"]
    dt = 0.1
    if fault == "bounds":
        volume.bounds = ((1, 0, 0), (-1, 0, 0))
    elif fault == "spacing":
        volume.voxel_size = 0
    elif fault == "velocity":
        volume.cells[(0, 0, 0)].velocity = (float("nan"), 0, 0)
    else:
        dt = -0.1
    if native:
        state = NativeSparseVolumeBuffers()
        state.upload(volume)
        with pytest.raises(ValueError):
            state.step(volume, dt)
        assert state.density.tolist() == [1.0]
    else:
        with pytest.raises(ValueError):
            volume.step(dt)
    assert set(volume.cells) == {(0, 0, 0)}
    assert volume.cells[(0, 0, 0)].density == 1.0
