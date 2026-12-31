"""Compatibility shim for the canonical reasoning service module.

The implementation lives in ``tech_connector.services.reasoning.semantic_execution_contract_service``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.services.reasoning.semantic_execution_contract_service import (
    Any as Any, SemanticExecutionContract as SemanticExecutionContract,
    annotations as annotations, asdict as asdict,
    build_requirement_fulfillment_links as build_requirement_fulfillment_links,
    build_requirement_verification_chunks as build_requirement_verification_chunks,
    build_semantic_execution_contract as build_semantic_execution_contract,
    contract_from_decision as contract_from_decision, dataclass as dataclass, field as field,
    hashlib as hashlib, re as re,
    render_semantic_execution_contract as render_semantic_execution_contract,
)
