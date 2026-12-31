"""Compatibility shim for the canonical reasoning service module.

The implementation lives in ``tech_connector.services.reasoning.goal_gap_planning_service``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.services.reasoning.goal_gap_planning_service import (
    ACTION_TYPES as ACTION_TYPES, ARTIFACT_TYPES as ARTIFACT_TYPES, Any as Any,
    ArtifactType as ArtifactType, CapabilityNode as CapabilityNode,
    CapabilityPattern as CapabilityPattern,
    CapabilityResolutionStrategy as CapabilityResolutionStrategy,
    GapResolutionOption as GapResolutionOption, Iterable as Iterable,
    OperationActionType as OperationActionType, PATTERNS as PATTERNS, Path as Path,
    RESOLUTION_STRATEGIES as RESOLUTION_STRATEGIES, annotations as annotations,
    build_goal_gap_plan as build_goal_gap_plan,
    compact_goal_gap_plan as compact_goal_gap_plan, dataclass as dataclass, field as field,
    goal_gap_planning_context as goal_gap_planning_context, re as re,
    render_goal_gap_plan as render_goal_gap_plan,
)
