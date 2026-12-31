"""Structured Unreal context builders.

Keep this package init lightweight. Domain builders are imported lazily by the
call sites that actually need them so simple Unreal requests do not pull every
asset-family context module into memory.
"""

__all__ = ["UnrealSelectedContextService"]


def __getattr__(name: str):
    if name == "UnrealSelectedContextService":
        from .selected_context import UnrealSelectedContextService

        return UnrealSelectedContextService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
