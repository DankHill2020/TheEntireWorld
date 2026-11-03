"""Truthful source-adapter capability registry for TC-native scene conversion."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class SourceConversionAdapter:
    provider: str
    implementation_state: str
    live_bridge: bool
    scene_hierarchy: bool
    geometry: bool
    materials: bool
    cameras_lights: bool
    rig_topology: bool
    skin_weights: bool
    animation: bool
    references: bool
    interchange_fallbacks: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()

    def readiness(self) -> dict[str, Any]:
        data = asdict(self)
        data["interchange_fallbacks"] = list(self.interchange_fallbacks)
        data["limitations"] = list(self.limitations)
        required = (self.scene_hierarchy, self.geometry, self.materials, self.rig_topology, self.skin_weights, self.animation)
        data["standalone_character_conversion_ready"] = all(required)
        data["static_scene_conversion_ready"] = self.scene_hierarchy and self.geometry
        data["automatic_character_interchange_ready"] = bool(
            data["standalone_character_conversion_ready"]
            or (self.live_bridge and "fbx" in self.interchange_fallbacks)
        )
        data["fully_functional_modes"] = [
            mode for mode, ready in (
                ("static_scene", data["static_scene_conversion_ready"]),
                ("character", data["standalone_character_conversion_ready"]),
                ("character_interchange", data["automatic_character_interchange_ready"]),
            ) if ready
        ]
        return data


_ADAPTERS = {
    "maya": SourceConversionAdapter(
        "maya", "implemented", True, True, True, True, True, True, True, True, True,
        ("usd", "fbx", "alembic"),
        ("Unsupported plug-in nodes remain explicit source proxies until baked or replaced.",),
    ),
    "blender": SourceConversionAdapter(
        "blender", "static_scene_ready", True, True, True, True, True, False, False, False, False,
        ("usd", "gltf", "fbx", "alembic"),
        ("Loaded armatures use direct packed extraction; linked libraries must be locally resolvable before conversion.",),
    ),
    "motionbuilder": SourceConversionAdapter(
        "motionbuilder", "static_scene_ready", True, True, True, True, True, False, False, True, False,
        ("fbx",),
        ("Character topology, weights, and takes are automatically baked through a temporary FBX without modifying the open scene.",),
    ),
    "3dsmax": SourceConversionAdapter(
        "3dsmax", "static_scene_ready", True, True, True, True, True, False, False, False, False,
        ("usd", "fbx", "alembic"),
        ("Rig controllers, skin weights, and animation are automatically baked through a temporary FBX during character conversion.",),
    ),
    "houdini": SourceConversionAdapter(
        "houdini", "static_scene_ready", True, True, True, True, True, False, False, False, False,
        ("usd", "fbx", "alembic"),
        ("Detected character networks use a disposable FBX ROP; simulations and procedural networks still require their authored bake ranges.",),
    ),
    "unreal": SourceConversionAdapter(
        "unreal", "static_scene_ready", True, True, True, True, True, False, False, True, True,
        ("usd", "fbx", "gltf", "alembic"),
        ("Blueprints, Niagara graphs, custom materials, and gameplay code require translation or baking.",),
    ),
    "unity": SourceConversionAdapter(
        "unity", "static_scene_ready", True, True, True, True, True, False, False, True, True,
        ("usd", "fbx", "gltf", "alembic"),
        ("MonoBehaviours, Shader Graphs, and custom runtime components require translation or replacement.",),
    ),
}


def source_conversion_adapters() -> dict[str, dict[str, Any]]:
    return {provider: adapter.readiness() for provider, adapter in _ADAPTERS.items()}


def conversion_readiness(provider: str) -> dict[str, Any]:
    key = str(provider or "").strip().lower().split(":", 1)[0]
    if key == "max":
        key = "3dsmax"
    adapter = _ADAPTERS.get(key)
    if adapter is None:
        return {
            "provider": key,
            "implementation_state": "unknown",
            "standalone_character_conversion_ready": False,
            "static_scene_conversion_ready": False,
            "automatic_character_interchange_ready": False,
            "fully_functional_modes": [],
            "limitations": ["No registered TC source adapter."],
        }
    return adapter.readiness()
