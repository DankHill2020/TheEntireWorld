"""Compatibility alias for the canonical Unreal Blueprint operations module."""

from importlib import import_module as _import_module
import sys as _sys

_implementation = _import_module("unreal_tools.blueprint")
_sys.modules[__name__] = _implementation
