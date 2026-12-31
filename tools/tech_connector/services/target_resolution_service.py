"""Compatibility shim for the canonical reasoning service module.

The implementation lives in ``tech_connector.services.reasoning.target_resolution_service``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.services.reasoning.target_resolution_service import (
    Any as Any, AttributionPath as AttributionPath, ContextMomentum as ContextMomentum,
    Iterable as Iterable, Path as Path, RankedTarget as RankedTarget,
    TargetResolution as TargetResolution, annotations as annotations,
    apply_resolution_to_state as apply_resolution_to_state, asdict as asdict,
    dataclass as dataclass, extract_target_entities as extract_target_entities,
    field as field, momentum_from_operation_memory as momentum_from_operation_memory,
    rank_target_candidates as rank_target_candidates, re as re,
    resolve_target_candidates as resolve_target_candidates,
    target_resolution_summary as target_resolution_summary,
)
