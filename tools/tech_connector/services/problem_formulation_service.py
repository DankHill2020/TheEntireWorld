"""Compatibility shim for the canonical reasoning service module.

The implementation lives in ``tech_connector.services.reasoning.problem_formulation_service``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.services.reasoning.problem_formulation_service import (
    Any as Any, Callable as Callable, Iterable as Iterable, MeaningEdge as MeaningEdge,
    MeaningNode as MeaningNode, Optional as Optional,
    ProblemFormulation as ProblemFormulation, SemanticCallback as SemanticCallback,
    annotations as annotations, asdict as asdict,
    build_problem_formulation as build_problem_formulation, dataclass as dataclass,
    evaluate_formulation_adequacy as evaluate_formulation_adequacy, field as field,
    problem_formulation_context as problem_formulation_context, re as re,
)
