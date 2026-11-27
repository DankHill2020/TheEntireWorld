"""Public game-runtime facade with lazy compatibility exports.

Runtime submodules are intentionally not imported at package import time. This
keeps editor and DCC helper startup independent from simulation backends.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any


_MODULES = (
    "engine_runtime_experience_service", "tc_engine_api", "tc_live_game_sync_service",
    "tc_simulation_runtime_service", "tc_engine_readiness_service", "tc_exotic_simulation_service",
    "tc_plasma_pic_service", "tc_magnetic_grid_service", "tc_cloth_authoring_service",
    "tc_procedural_animation_service", "tc_vehicle_dynamics_service", "tc_simulation_gpu_pic_service",
    "tc_simulation_gpu_magnetic_service", "tc_simulation_compute_provider_service",
    "tc_simulation_native_backend_service", "tc_simulation_native_constraints_service",
    "tc_simulation_gpu_backend_service", "tc_simulation_render_bridge_service",
    "tc_multiphysics_coupling_service", "tc_simulation_gpu_constraints_service",
    "tc_simulation_native_volume_service", "tc_simulation_gpu_volume_service",
    "tc_fx_data_channel_service", "procedural_runtime_service", "character_brain_service",
    "world_intelligence_runtime_service", "world_intelligence_command_service",
    "graph_execution_service", "graph_instance_service", "graph_debugger_service",
    "tc_ocean_surface_service", "world_streaming_runtime_service", "tc_buoyancy_runtime_service",
    "tc_network_impairment_service",
    "tc_renderer_visibility_qualification_service",
)

_OWNERS: dict[str, str] = {}


def __getattr__(name: str) -> Any:
    owner = _OWNERS.get(name)
    if owner is not None:
        value = getattr(import_module(f"{__name__}.{owner}"), name)
        globals()[name] = value
        return value
    for module_name in _MODULES:
        module = import_module(f"{__name__}.{module_name}")
        if hasattr(module, name):
            value = getattr(module, name)
            _OWNERS[name] = module_name
            globals()[name] = value
            return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_OWNERS))


__all__: list[str] = []
