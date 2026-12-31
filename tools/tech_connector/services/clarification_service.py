"""Compatibility shim for the canonical reasoning service module.

The implementation lives in ``tech_connector.services.reasoning.clarification_service``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.services.reasoning.clarification_service import (
    APPROVAL_WORDS as APPROVAL_WORDS, Any as Any, CANCEL_WORDS as CANCEL_WORDS,
    CONFIRMATION as CONFIRMATION, ClarificationRenderResult as ClarificationRenderResult,
    ClarificationRequest as ClarificationRequest, ClarificationSlot as ClarificationSlot,
    PLAN_MISMATCH_LOCAL as PLAN_MISMATCH_LOCAL, PLAN_MISMATCH_ONLINE as PLAN_MISMATCH_ONLINE,
    PLAN_MISMATCH_SLOT as PLAN_MISMATCH_SLOT, RequestContext as RequestContext,
    SEMANTIC_CLARIFICATION as SEMANTIC_CLARIFICATION,
    SLOT_CLARIFICATION as SLOT_CLARIFICATION, annotations as annotations, asdict as asdict,
    bind_clarification_response as bind_clarification_response,
    build_confirmation as build_confirmation,
    build_plan_mismatch_clarification as build_plan_mismatch_clarification,
    build_problem_formulation_clarification as build_problem_formulation_clarification,
    build_slot_clarification as build_slot_clarification, build_slots as build_slots,
    cache_seconds_for_provider as cache_seconds_for_provider, choice_label as choice_label,
    choice_provider_for_slot as choice_provider_for_slot,
    clarify_kind_for_route as clarify_kind_for_route,
    confirmation_presentation as confirmation_presentation,
    context_dependencies_for_provider as context_dependencies_for_provider,
    control_type_for_slot as control_type_for_slot, dataclass as dataclass,
    expected_type_for_slot as expected_type_for_slot, field as field,
    format_choices as format_choices, hashlib as hashlib, json as json,
    model_tier_for_clarification as model_tier_for_clarification,
    pending_state_for_request as pending_state_for_request,
    proposed_input_approval_policy as proposed_input_approval_policy,
    provider_filters_for_slot as provider_filters_for_slot, re as re,
    refresh_policy_for_provider as refresh_policy_for_provider,
    render_clarification as render_clarification, render_confirmation as render_confirmation,
    render_slot_question as render_slot_question,
    resolve_slots_from_context as resolve_slots_from_context, slot_label as slot_label,
    ui_controls_for_request as ui_controls_for_request,
)
