"""Shared dispatch for typed plans with a second calculation on private examples.

A matching interface is permission to ask for a plan, never proof of intent.
Operators decline unsupported shapes. Verification still runs on the final edit.
"""
from functools import partial


def _operators(preservation):
    from . import (axis_projection, keyed_stream, ordered_view, range_projection,
                   record_selection, sequence_query, spatial_groups, state_transitions)

    def axis(design, check):
        def build(fn, request, infer):
            plan = design(fn, request, infer)
            if plan:
                return (*check(fn, plan, request), plan)
        return build

    yield "axis_projection", axis(axis_projection.interpret, axis_projection.checks)
    yield "grid_projection", axis(axis_projection.grid, axis_projection.grid_checks)
    yield "spatial_groups", spatial_groups.interpret
    yield "group_projection", keyed_stream.grouped
    yield "timed_counter", state_transitions.scheduled_counter
    yield "membership_intervals", state_transitions.membership_history
    yield "transition_projection", state_transitions.interpret
    yield "ranked_selection", record_selection.text_selection
    yield "pair_projection", ordered_view.ordered_pairs
    yield "ordered_view", ordered_view.interpret
    yield "interval_coverage", range_projection.coverage
    yield "interval_transform", partial(range_projection.transform, preservation=preservation)
    yield "sequence_query", sequence_query.interpret


def resolve(fn, request, infer, preservation, report):
    if fn is None:
        return None
    for name, build in _operators(preservation):
        try:
            result = build(fn, request, infer)
            if result is None:
                continue
            code, observations, plan = result
            if not code or not observations or not plan:
                raise ValueError("Missing source, evidence or plan")
        except (ValueError, TypeError, KeyError, ArithmeticError, SyntaxError) as error:
            report(f"focused_{name}_unresolved:{type(error).__name__}:{str(error)[:150]}")
            return None
        report(f"focused_{name}_verified")
        return result
    return None

