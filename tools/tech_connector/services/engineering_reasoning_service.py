"""Compatibility shim for the canonical reasoning service module.

The implementation lives in ``tech_connector.services.reasoning.engineering_reasoning_service``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.services.reasoning.engineering_reasoning_service import (
    Any as Any, EngineeringReasoning as EngineeringReasoning,
    SolutionOption as SolutionOption, analyze_prompt as analyze_prompt,
    analyze_senior_prompt as analyze_senior_prompt, annotations as annotations,
    dataclass as dataclass, enrich_with_investigation as enrich_with_investigation,
    field as field, is_senior_engineering_prompt as is_senior_engineering_prompt, re as re,
    render_senior_prompt_analysis as render_senior_prompt_analysis,
)
