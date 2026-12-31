"""Compatibility exports for model routing contracts.

The canonical implementation lives in ``reasoning_runtime.models``.
"""

from reasoning_runtime.models.routing import (
    ABC as ABC, Any as Any, ContextVar as ContextVar,
    ModelProviderLockError as ModelProviderLockError,
    ModelProviderRoute as ModelProviderRoute, ModelRequest as ModelRequest,
    ModelResponse as ModelResponse, ModelRoute as ModelRoute, ModelRouter as ModelRouter,
    StaticModelRouter as StaticModelRouter, abstractmethod as abstractmethod,
    annotations as annotations,
    assert_model_provider_healthy as assert_model_provider_healthy,
    contextmanager as contextmanager, current_model_calls as current_model_calls,
    current_model_provider_route as current_model_provider_route, dataclass as dataclass,
    field as field, locked_model_provider_route as locked_model_provider_route,
    mark_model_provider_failed as mark_model_provider_failed,
    model_provider_integrity as model_provider_integrity,
    public_provider_route as public_provider_route,
)
