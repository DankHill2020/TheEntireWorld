"""Compatibility shim for the canonical reasoning service module.

The implementation lives in ``tech_connector.services.reasoning.request_understanding_fnn_service``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.services.reasoning.request_understanding_fnn_service import (
    Any as Any, FEATURE_NAMES as FEATURE_NAMES, ROUTES as ROUTES, RouteScore as RouteScore,
    RouteScoringResult as RouteScoringResult, SUPPORTED_DCC_HOSTS as SUPPORTED_DCC_HOSTS,
    WEIGHTS as WEIGHTS, annotations as annotations, asdict as asdict, dataclass as dataclass,
    math as math, prompt_features as prompt_features, re as re,
    score_prompt_routes as score_prompt_routes,
)
