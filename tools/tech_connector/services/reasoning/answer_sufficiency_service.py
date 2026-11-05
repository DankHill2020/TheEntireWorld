"""Compatibility alias for the canonical answer validation service."""

from importlib import import_module as _import_module
import sys as _sys

_implementation = _import_module("reasoning_runtime.reasoning.answer_sufficiency_service")
_sys.modules[__name__] = _implementation
