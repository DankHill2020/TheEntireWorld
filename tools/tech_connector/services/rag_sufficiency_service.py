"""Compatibility shim for the canonical reasoning service module.

The implementation lives in ``tech_connector.services.reasoning.rag_sufficiency_service``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.services.reasoning.rag_sufficiency_service import (
    Any as Any, RagSufficiencyResult as RagSufficiencyResult, annotations as annotations,
    build_rag_evidence_packet as build_rag_evidence_packet, dataclass as dataclass,
    evaluate_project_rag_sufficiency as evaluate_project_rag_sufficiency, field as field,
    re as re, render_rag_sufficiency_summary as render_rag_sufficiency_summary,
)
