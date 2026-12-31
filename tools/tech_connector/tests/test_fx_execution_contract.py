"""Check authored FX at the preview, simulation and cooked-asset boundaries."""

import json

import pytest

from tech_connector.game_engine.assets.effect_asset_service import (
    compile_effect_payload, effect_world_from_properties, emission_schedule, validate_effect_properties,
)
from tech_connector.game_engine.runtime.tc_effect_system_service import prepare_effect_step
from tech_connector.game_engine.runtime.tc_fx_debugger_service import run_fx_debug_session
from tech_connector.game_engine.runtime.tc_simulation_runtime_service import SimulationRuntimeInstance


def _system(**changes):
    return {"duration": 1., "loop": False, "emitters": [{
        "id": "source", "capacity": 100, "spawn_rate": 0,
        "bursts": [{"time": .25, "count": 5}],
        "renderers": [{"type": "sprite"}, {"type": "light"}],
        "modules": [{"type": "initialize", "phase": "particle_spawn", "parameters": {"lifetime": 3.}}],
        **changes,
    }]}


@pytest.mark.parametrize("backend", ["native_cpu", "reference_cpu"])
def test_delayed_burst_drives_each_render_stream_once(backend):
    source = _system()
    result = run_fx_debug_session(source, frame_count=60, backend_order=(backend,))
    assert [frame["metrics"]["alive_particles"] for frame in result["frames"]] == [0] * 14 + [5] * 46
    assert result["module_stacks"][0]["modules"][0]["phase"] == "particle_spawn"
    assert len(result["frames"][14]["emitters"][0]["renderers"]) == 2
    runtime = SimulationRuntimeInstance(effect_world_from_properties(source), backend=backend)
    for _ in range(16):
        packet = runtime.advance(1 / 60)
    for kind in ("sprite", "light"):
        assert len(packet.streams[kind]) == 5
        assert all(p["renderer"]["type"] == kind for p in packet.streams[kind])


def test_step_can_cross_multiple_bursts_and_loop_boundaries():
    world = effect_world_from_properties(_system(duration=.5, loop=True, bursts=[
        {"time": .3, "count": 3}, {"time": 0, "count": 2}, {"time": .3, "count": 1},
    ]))
    system = world.effect_system
    prepare_effect_step(system, world, 1.3)
    assert len(world.particles) == 18
    prepare_effect_step(system, world, .1)
    assert len(world.particles) == 18
    prepare_effect_step(system, world, .1)
    assert len(world.particles) == 20


def test_emitter_modules_keep_their_phase_and_schedule_through_cooking():
    source = _system(modules=[
        {"type": "spawn_burst", "phase": "emitter_spawn", "parameters": {"time": .5, "count": 4}},
        {"type": "spawn_rate", "phase": "emitter_update", "parameters": {"rate": 2}},
        {"type": "spawn_burst", "phase": "emitter_update", "enabled": False, "parameters": {"count": 17}},
    ])
    cooked = json.loads(compile_effect_payload(source, platform="desktop", quality="high"))["emitters"][0]
    assert emission_schedule(cooked) == (2., [{"time": .25, "count": 5}, {"time": .5, "count": 4}])
    assert len(cooked["renderers"]) == 2
    world = effect_world_from_properties(source)
    assert [m.phase for m in world.effect_system.emitters[0].modules] == ["emitter_spawn", "emitter_update", "emitter_update"]
    prepare_effect_step(world.effect_system, world, .5)
    assert len(world.particles) == 10


@pytest.mark.parametrize("changes", [
    {"modules": [{"type": "initialize", "phase": "emitter_update"}]},
    {"bursts": [{"time": -1., "count": 1}]}, {"bursts": [{"time": 2., "count": 1}]},
    {"bursts": [{"time": .2, "count": .5}]}, {"bursts": [{"time": float("nan"), "count": 1}]},
])
def test_invalid_emission_is_caught_before_cooking_and_preview(changes):
    source = _system(**changes)
    assert any(issue.severity == "error" for issue in validate_effect_properties(source))
    with pytest.raises(ValueError):
        compile_effect_payload(source, platform="desktop", quality="high")
    with pytest.raises(ValueError):
        effect_world_from_properties(source)
