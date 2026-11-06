"""Narrow structural reasoning lanes derived from approved requirement text."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class StructuralReasoningLane:
    """Generation guidance and adversarial cases for one detected task family."""

    name: str
    invariants: tuple[str, ...]
    transition_contract: tuple[str, ...]
    counterexamples: tuple[str, ...]


DEPENDENCY_GRAPH_LANE = StructuralReasoningLane(
    name="dependency_graph",
    invariants=(
        "Build the complete entity universe from both declared owners and referenced dependencies.",
        "Materialize an independent prerequisite set for every entity in the complete universe; an entity appearing only by reference has an empty set, and caller data is never mutated.",
        "Interpret graph[dependent] as that entity's prerequisites, not as its dependents or reverse adjacency.",
        "An entity is ready only when its prerequisite set is empty; after processing a ready batch, subtract that batch from every unresolved entity's prerequisite set.",
        "Order every complete ready batch deterministically and remove exactly that batch.",
        "Use strict progress: each successful iteration removes at least one unresolved entity.",
        "If unresolved entities remain with no ready entity, reject the cycle and report the unresolved members.",
    ),
    transition_contract=(
        "universe := all mapping keys union every referenced prerequisite",
        "remaining[entity] := a new set copied from graph.get(entity, empty)",
        "ready := sorted entities in remaining whose prerequisite set is empty",
        "if remaining is nonempty and ready is empty: reject using the remaining entity names",
        "append the complete ready tuple, delete those entities, then subtract the ready set from every surviving prerequisite set",
        "repeat until remaining is empty and return the immutable ordered batches",
    ),
    counterexamples=(
        "empty graph",
        "one dependent whose sole prerequisite appears only as a referenced dependency; the prerequisite must become ready first",
        "multiple simultaneously ready entities supplied out of order",
        "self-cycle",
        "multi-entity cycle plus an unrelated ready entity",
        "mutable dependency collections that must remain unchanged",
    ),
)


KEYED_STATE_LANE = StructuralReasoningLane(
    name="keyed_state_machine",
    invariants=(
        "Represent state per key and guard every public read and transition with the same lock.",
        "Validate constructor boundaries explicitly; bool is not an integer configuration value.",
        "Check whether a transition is allowed before mutating state, so rejected transitions are atomic no-ops.",
        "Read-only queries must not insert missing keys or otherwise change length.",
        "Reset must distinguish present from absent keys without raising for an absent key.",
        "Use explicit membership and sentinel checks so valid falsey keys and values do not become missing state.",
    ),
    transition_contract=(
        "constructor rejects non-integer, bool, or nonpositive attempt limits and stores validated limits, one lock, and an empty per-key count mapping",
        "record transition under lock: count := counts.get(key, 0); if count >= limit reject without writing; otherwise new_count := count + 1 and store exactly new_count",
        "derive the returned transition result from new_count, using exponent new_count - 1 where exponential attempts are requested, and cap at the configured bound",
        "remaining under lock is max(0, limit - counts.get(key, 0)); can-retry compares that same non-inserting count with limit",
        "reset removes with an explicit sentinel and returns whether an entry existed",
        "length reads the mapping size while holding the same lock",
    ),
    counterexamples=(
        "invalid constructor boundary including bool",
        "unknown-key read followed by a length check",
        "last allowed transition followed by one rejected transition and a state snapshot",
        "reset of a present key followed by reset of the same absent key",
        "distinct valid falsey keys",
        "concurrent transitions distributed across several keys",
    ),
)


BOUNDED_EVENT_STATE_LANE = StructuralReasoningLane(
    name="bounded_event_state",
    invariants=(
        "Guard sequence allocation, retention, reads, clear, and length with the same lock.",
        "Allocate monotonic identities independently from retained collection length and never reuse them after clear or eviction.",
        "Apply capacity only to retained records; cursors and identities remain stable across eviction.",
        "Deep-copy mutable values on ingestion and again on snapshot output.",
        "Use explicit optional-filter checks so falsey filter values remain valid.",
    ),
    transition_contract=(
        "constructor stores validated capacity, one lock, an empty retained collection, and next identity starting at one",
        "append under lock: deep-copy input, allocate and advance identity once, append, then evict oldest excess records",
        "snapshot under lock: select records with identity strictly above cursor and apply a filter only when filter is not None",
        "deep-copy every returned mutable payload and expose immutable outer and record shapes",
        "clear empties only retained records; it never resets the next identity",
        "length reads retained count under the same lock",
    ),
    counterexamples=(
        "invalid capacity including bool",
        "more appends than capacity",
        "cursor older than the oldest retained record",
        "clear followed by append without identity reuse",
        "mutable payload changed both before and after snapshot",
        "falsey filter value",
        "concurrent append identity uniqueness and ordering",
    ),
)


def classify_structural_reasoning_lane(
    requirement_texts: Iterable[str],
) -> StructuralReasoningLane | None:
    """Classify only strongly signaled dependency or state-machine families."""

    text = " ".join(str(value).strip() for value in requirement_texts).casefold()
    if not text:
        return None

    dependency_shape = any(
        marker in text
        for marker in (
            "graph maps",
            "dependency graph",
            "depends on",
            "dependencies",
            "currently runnable",
        )
    )
    dependency_behavior = any(
        marker in text
        for marker in (
            "cycle",
            "execution batch",
            "topological",
            "ready set",
            "dependency-only",
        )
    )
    if dependency_shape and dependency_behavior:
        return DEPENDENCY_GRAPH_LANE

    event_identity = any(
        marker in text
        for marker in (
            "monotonically increasing",
            "sequence ids",
            "strictly newer",
            "retained events",
            "event journal",
        )
    )
    event_retention = any(
        marker in text
        for marker in ("capacity", "newest", "clear()", "snapshot", "evict")
    )
    if event_identity and event_retention and "thread-safe" in text:
        return BOUNDED_EVENT_STATE_LANE

    keyed_transition = any(
        marker in text
        for marker in (
            "record_failure",
            "can_retry",
            "remaining(key",
            "per-key",
            "backoff",
            "retry",
        )
    )
    keyed_state = any(
        marker in text
        for marker in ("reset(key", "max_attempts", "attempts", "tracked keys")
    )
    if keyed_transition and keyed_state and "thread-safe" in text:
        return KEYED_STATE_LANE
    return None


__all__ = [
    "StructuralReasoningLane",
    "classify_structural_reasoning_lane",
]
