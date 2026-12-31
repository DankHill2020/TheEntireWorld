"""The Entire World scene authoring and game-runtime package.

The package root deliberately stays lightweight. Importing a focused helper
must not construct the whole authoring, deformation, scene, and runtime stack.
Legacy deformation symbols remain available through lazy attribute resolution.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any


_SUBMODULES = frozenset({"authoring", "deformation", "integration", "runtime", "scene"})


def _resolve_legacy_export(
    package: str,
    name: str,
    modules: tuple[str, ...],
    owners: dict[str, str],
) -> Any:
    """Resolve a compatibility name in the package's declared module order."""
    owner = owners.get(name)
    if owner is not None:
        return getattr(import_module(f"{package}.{owner}"), name)
    for module_name in modules:
        module = import_module(f"{package}.{module_name}")
        try:
            value = getattr(module, name)
        except AttributeError:
            continue
        owners[name] = module_name
        return value
    raise AttributeError(f"module {package!r} has no attribute {name!r}")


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
