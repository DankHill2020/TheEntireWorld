"""Compatibility shim for the canonical reasoning service module.

The implementation lives in ``tech_connector.services.reasoning.cognitive_routing_service``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.services.reasoning.cognitive_routing_service import (
    Any as Any, CognitivePlanNode as CognitivePlanNode,
    CognitivePromptRouter as CognitivePromptRouter,
    CognitiveRoutingAnalysis as CognitiveRoutingAnalysis, Dict as Dict, List as List,
    Optional as Optional, PromptRouteDecision as PromptRouteDecision,
    RequestTask as RequestTask, RequestUnderstanding as RequestUnderstanding, Set as Set,
    Tuple as Tuple, annotations as annotations, dataclass as dataclass, field as field,
    has_explicit_no_project_edit_guard as has_explicit_no_project_edit_guard, json as json,
    logger as logger, logging as logging, re as re,
    upgrade_route_decision as upgrade_route_decision,
)
