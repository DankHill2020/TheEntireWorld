"""Coverage for production-shaped FX workflow and backend contracts."""

from __future__ import annotations

from dataclasses import replace

import pytest

from tech_connector.game_engine.runtime import tc_simulation_ir_service as ir
from tech_connector.game_engine.runtime.tc_effect_system_service import (
    bake_effect_system,
    create_effect_world,
    set_effect_parameter,
)
from tech_connector.game_engine.runtime.tc_fx_workflow_service import (
    FX_SOLVER_PROFILES,
    FxPerformanceContract,
    audit_fx_world,
    build_fx_workflow_plan,
    solver_profile_for_preset,
)
from tech_connector.game_engine.runtime.tc_simulation_ir_service import (
    compile_simulation_world,
    execute_compiled_simulation,
    simulation_backend_status,
)


def test_all_major_fx_domains_have_authoring_controls_and_stages() -> None:
    assert {
        "particle_realtime", "flip_liquid", "viscous_goop", "granular",
        "softbody", "destruction", "sparse_pyro", "ocean_surface",
    } <= set(FX_SOLVER_PROFILES)
    for profile in FX_SOLVER_PROFILES.values():
        assert profile.controls
        assert len(profile.stages) >= 4
        assert len({control.control_id for control in profile.controls}) == len(profile.controls)


def test_realflow_style_liquid_pipeline_separates_secondary_and_meshing() -> None:
    plan = build_fx_workflow_plan("flip_liquid")
    stage_ids = [stage.stage_id for stage in plan.stages]

    assert stage_ids.index("simulate") < stage_ids.index("secondary") < stage_ids.index("surface")
    assert plan.solver.secondary_outputs == ("splash", "foam", "bubbles", "mist")
    assert plan.solver.supports_meshing


def test_specialist_presets_receive_sensible_solver_profiles() -> None:
    assert solver_profile_for_preset("mudslide").profile_id == "viscous_goop"
    assert solver_profile_for_preset("fog").profile_id == "sparse_pyro"
    assert solver_profile_for_preset("avalanche").profile_id == "granular"
    assert solver_profile_for_preset("earthquake").profile_id == "destruction"


def test_effect_workflow_and_performance_contract_are_live_editable() -> None:
    world = create_effect_world("sparks", quality="realtime")
    system = world.effect_system

    assert set_effect_parameter(system, "solver_profile", "viscous_goop") == "viscous_goop"
    assert set_effect_parameter(system, "backend_preference", "gpu_compute") == "gpu_compute"
    assert set_effect_parameter(system, "performance_contract.maximum_particles", 4321) == 4321
    assert system.workflow["solver"]["profile_id"] == "viscous_goop"
    assert system.workflow["requested_backend"] == "gpu_compute"
    assert system.performance_contract["maximum_particles"] == 4321


def test_viscous_controls_reach_runtime_material_and_spawned_particles() -> None:
    world = create_effect_world("mudslide", quality="realtime")
    system = world.effect_system
    set_effect_parameter(system, "parameters.solver_viscosity", 3.25)
    set_effect_parameter(system, "parameters.solver_adhesion", 0.8)

    world.step(1.0 / 30.0)

    assert world.materials["goo"].viscosity == 3.25
    assert world.materials["goo"].adhesion == 0.8
    assert all(particle.phase == "fluid" and particle.material == "goo" for particle in world.particles)


def test_performance_contract_normalizes_unsafe_values() -> None:
    contract = FxPerformanceContract(
        target_frame_ms=0.0,
        maximum_particles=0,
        maximum_volume_cells=-4,
        maximum_mesh_vertices=0,
        overflow_policy="unknown",
    ).normalized()

    assert contract.target_frame_ms == 0.1
    assert contract.maximum_particles == 1
    assert contract.maximum_volume_cells == 1
    assert contract.maximum_mesh_vertices == 1
    assert contract.overflow_policy == "reduce_detail"


def _without_accelerators(monkeypatch):
    # Keep the portable targets, but simulate a process with no optional executors.
    for name in ("gpu_compute", "native_cpu"):
        monkeypatch.delitem(ir.SIMULATION_EXECUTORS, name, raising=False)


def test_compiled_ir_contains_secondary_surface_cache_and_truthful_fallback(monkeypatch) -> None:
    _without_accelerators(monkeypatch)
    world = create_effect_world("refractive_bubbles", quality="realtime")
    world.step(1.0 / 30.0)
    assert world.particles and all(p.phase == "fluid" for p in world.particles)
    compiled = compile_simulation_world(world, backend="gpu_compute")

    stage_ids = {stage.stage_id for stage in compiled.stages}
    assert {"secondary", "surface", "cache"} <= stage_ids
    assert compiled.metadata["requested_backend"] == "gpu_compute"
    assert compiled.metadata["execution_backend"] == "reference_cpu"
    assert compiled.metadata["gpu_resident"] is False
    assert not simulation_backend_status("gpu_compute")["available"]
    assert any(item["code"] == "requested_backend_unavailable" for item in compiled.diagnostics)

    portable = compile_simulation_world(world, backend="auto")
    tick = execute_compiled_simulation(portable, world, 1.0 / 60.0)
    assert tick["execution_backend"] == "reference_cpu" and tick["particle_count"] > 0
    assert any(item["code"] == "runtime_backend_fallback" for item in portable.diagnostics)


def test_effect_bake_records_resumable_stage_checkpoint() -> None:
    cache = bake_effect_system(create_effect_world("sparks"), start_frame=1, end_frame=3)

    assert cache.metadata["workflow_stages"]["simulate"]["state"] == "cached"
    assert cache.metadata["checkpoints"]["simulate"] == 3
    assert cache.resumable_frame("simulate").frame == 3


def test_simulation_enforces_particle_contract_and_reports_pressure() -> None:
    world = create_effect_world("rain", quality="cinematic")
    system = world.effect_system
    set_effect_parameter(system, "performance_contract.maximum_particles", 12)

    for _frame in range(20):
        world.step(1.0 / 30.0)

    assert sum(1 for particle in world.particles if particle.alive) <= 12
    assert system.performance_metrics["particle_budget"] == 12
    assert system.performance_metrics["budget_pressure"] <= 1.0


def test_audit_explains_backend_fallback_and_stateless_opportunity(monkeypatch) -> None:
    _without_accelerators(monkeypatch)
    report = audit_fx_world(create_effect_world("sparks", quality="realtime"))

    assert report.status == "warning"
    assert report.metrics["effective_preview_backend"] == "reference_cpu"
    assert report.metrics["stateless_compatible"]
    assert any(item["code"] == "backend_fallback" for item in report.diagnostics)
    assert any("stateless" in recommendation for recommendation in report.recommendations)


def test_auto_honors_artist_choice_and_per_runtime_override(monkeypatch):
    from tech_connector.game_engine.runtime.tc_simulation_runtime_service import SimulationRuntimeInstance

    world = create_effect_world("sparks", quality="realtime")
    set_effect_parameter(world.effect_system, "backend_preference", "reference_cpu")
    assert audit_fx_world(world).metrics["effective_preview_backend"] == "reference_cpu"
    assert compile_simulation_world(world).backend.backend_id == "reference_cpu"
    monkeypatch.setitem(ir.BACKENDS, "custom", replace(ir.BACKENDS["reference_cpu"], backend_id="custom"))
    monkeypatch.setitem(ir.SIMULATION_EXECUTORS, "custom", ir.execute_compiled_reference)
    order = ("custom", "reference_cpu")
    report = audit_fx_world(world, backend_order=order)
    runtime = SimulationRuntimeInstance(world, backend_order=order)
    assert report.metrics["effective_preview_backend"] == "custom"
    assert runtime.deployment_manifest()["actual_backend"] is None
    frame = runtime.advance(1 / 60)
    assert frame.diagnostics["actual_backend"] == "custom"
    assert frame.diagnostics["alive_particles"] > 0
    runtime.set_quality("high")
    runtime.reset()
    assert runtime.compiled.metadata["backend_order"] == list(order)
    assert runtime.compiled.backend.backend_id == "custom"
    assert runtime.world.effect_system.backend_preference == "reference_cpu"
    with pytest.raises(ValueError, match="Unknown simulation"):
        compile_simulation_world(world, backend_order=("typo",))


def test_unsupported_domains_skip_installed_provider(monkeypatch):
    world = create_effect_world("refractive_bubbles", quality="realtime")
    world.step(1 / 30)
    assert world.particles
    monkeypatch.setitem(ir.BACKENDS, "gpu_compute", replace(
        ir.BACKENDS["gpu_compute"], available=True, domains=("particle", "effect"),
    ))
    monkeypatch.setitem(ir.SIMULATION_EXECUTORS, "gpu_compute", lambda *_: pytest.fail("incompatible executor"))
    compiled = compile_simulation_world(world, backend_order=("gpu_compute", "reference_cpu"))
    assert "fluid" in compiled.domains
    assert compiled.backend.backend_id == "reference_cpu"
    assert "fluid" in compiled.diagnostics[0]["message"]
    assert execute_compiled_simulation(compiled, world, 1 / 60)["particle_count"] > 0


def test_failed_tick_cannot_reuse_previous_success_or_repeat_work(monkeypatch):
    world = create_effect_world("sparks", quality="realtime")
    compiled = compile_simulation_world(world, backend="reference_cpu")
    execute_compiled_simulation(compiled, world, 1 / 60)
    before = world.time_seconds

    def broken_tick(plan, current, dt):
        current.time_seconds += dt
        return {"execution_backend": "unknown"}

    monkeypatch.setitem(ir.SIMULATION_EXECUTORS, "reference_cpu", broken_tick)
    with pytest.raises(ValueError, match="unregistered backend"):
        execute_compiled_simulation(compiled, world, 1 / 60)
    assert world.time_seconds == pytest.approx(before + 1 / 60)
    assert compiled.metadata["execution_state"] == "failed"
    assert compiled.metadata["actual_backend"] is None
    assert "last_execution" not in compiled.metadata


def test_custom_order_survives_unavailable_first_provider(monkeypatch):
    monkeypatch.delitem(ir.SIMULATION_EXECUTORS, "native_cpu", raising=False)
    monkeypatch.setitem(ir.BACKENDS, "alternate", replace(ir.BACKENDS["reference_cpu"], backend_id="alternate"))
    monkeypatch.setitem(ir.SIMULATION_EXECUTORS, "alternate", ir.execute_compiled_reference)
    world = create_effect_world("sparks")
    set_effect_parameter(world.effect_system, "backend_preference", "alternate")
    compiled = compile_simulation_world(world, backend_order=("native_cpu", "alternate"))
    assert compiled.metadata["planned_backend"] == "alternate"
    tick = execute_compiled_simulation(compiled, world, 1 / 60)
    assert tick["execution_backend"] == "alternate"
    assert "native_cpu" in str(tick["backend_receipt"]["fallback_reasons"])
    with pytest.raises(ValueError, match="Unsupported simulation backend version"):
        ir.register_simulation_backend(replace(ir.BACKENDS["alternate"], contract_version=2))
    assert ir.BACKENDS["alternate"].contract_version == 1


def test_live_solver_change_and_rollback_restore_the_right_policy():
    from tech_connector.game_engine.runtime.tc_simulation_runtime_service import SimulationRuntimeInstance
    runtime = SimulationRuntimeInstance.from_effect_preset("sparks")
    original = runtime.compiled.metadata["backend_order"]
    runtime.queue_parameter("backend_preference", "reference_cpu", tick=2)
    runtime.advance(1 / 60)
    tick = runtime.advance(1 / 60)
    assert tick.tick == 2 and tick.diagnostics["actual_backend"] == "reference_cpu"
    assert runtime.compiled.metadata["backend_order"] == ["reference_cpu"]
    runtime.rollback(0)
    assert runtime.compiled.metadata["backend_order"] == original
    assert runtime.advance(2 / 60).diagnostics["actual_backend"] == "reference_cpu"
