"""Compatibility shim for the canonical reasoning service module.

The implementation lives in ``tech_connector.services.reasoning.evidence_ranking_service``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.services.reasoning.evidence_ranking_service import (
    Any as Any, AttributionPath as AttributionPath, ContextMomentum as ContextMomentum,
    EvidenceSignal as EvidenceSignal, HARD_EXCLUDED_PARTS as HARD_EXCLUDED_PARTS,
    Iterable as Iterable, METADATA_FILENAMES as METADATA_FILENAMES, Path as Path,
    RankedTarget as RankedTarget, SOFT_EXCLUDED_PARTS as SOFT_EXCLUDED_PARTS,
    SOURCE_SUFFIXES as SOURCE_SUFFIXES, TargetEntity as TargetEntity,
    annotations as annotations, asdict as asdict, attribution_summary as attribution_summary,
    dataclass as dataclass, extract_target_entities as extract_target_entities,
    field as field, rank_target_candidates as rank_target_candidates, re as re,
    target_resolution_summary as target_resolution_summary,
)
