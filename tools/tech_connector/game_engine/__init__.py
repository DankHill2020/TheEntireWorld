"""The Entire World scene authoring and game-runtime package.

The package root deliberately stays lightweight. Importing a focused helper
must not construct the whole authoring, deformation, scene, and runtime stack.
Legacy deformation symbols remain available through lazy attribute resolution.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any


_SUBMODULES = frozenset({"authoring", "deformation", "integration", "runtime", "scene"})


def __getattr__(name: str) -> Any:
    if name in _SUBMODULES:
        module = import_module(f"{__name__}.{name}")
        globals()[name] = module
        return module

    deformation = import_module(f"{__name__}.deformation")
    try:
        value = getattr(deformation, name)
    except AttributeError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    deformation = import_module(f"{__name__}.deformation")
    return sorted(set(globals()) | set(_SUBMODULES) | set(getattr(deformation, "__all__", ())))


__all__ = sorted(_SUBMODULES)
