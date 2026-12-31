"""Compatibility shim for the canonical reasoning service module.

The implementation lives in ``tech_connector.services.reasoning.request_prediction_service``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.services.reasoning.request_prediction_service import (
    AdaptiveExecutionState as AdaptiveExecutionState, Any as Any,
    ExecutionBudget as ExecutionBudget, PredictionRecord as PredictionRecord,
    annotations as annotations, budget_from_prediction as budget_from_prediction,
    build_shadow_execution_state as build_shadow_execution_state,
    predict_request as predict_request, re as re,
)
