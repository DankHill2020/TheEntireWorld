"""Compatibility shim for the canonical reasoning service module.

The implementation lives in ``tech_connector.services.reasoning.multi_stage_reasoning_service``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.services.reasoning.multi_stage_reasoning_service import (
    Any as Any, ReasoningStage as ReasoningStage, annotations as annotations,
    build_reasoning_pipeline as build_reasoning_pipeline, dataclass as dataclass,
    field as field, render_reasoning_pipeline as render_reasoning_pipeline,
)
