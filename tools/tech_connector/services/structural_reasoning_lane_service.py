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


REACHABLE_DEPENDENCY_LANE = StructuralReasoningLane(
    name="reachable_dependency_dfs",
    invariants=(
        "Traverse only from the requested roots; unreachable cycles and records are irrelevant.",
        "Preserve root order and each owner's declared dependency order while emitting every reachable entity once.",
        "Emit an entity only after all of its reachable dependencies, including missing mapping entries treated as leaves.",
        "Track unseen, visiting, and complete states separately; encountering a visiting entity is a reachable cycle.",
        "Materialize one-shot root and dependency iterables at most once and never mutate caller collections.",
        "Apply exclusions or projections only after the complete dependency traversal so they cannot hide cycles or prune dependencies.",
    ),
    transition_contract=(
        "for each root in caller order, visit(root)",
        "visit(entity): if complete return; if visiting reject the reachable cycle; otherwise mark visiting",
        "materialize graph.get(entity, empty) once and recursively visit dependencies in declared order",
        "move entity from visiting to complete and append it exactly once",
        "return the immutable postorder; downstream filters consume that complete order through the shared helper",
    ),
    counterexamples=(
        "duplicate roots sharing one dependency",
        "missing graph entry used as a leaf",
        "reachable self-cycle and multi-node cycle",
        "unreachable cycle with empty or unrelated roots",
        "generator roots and generator dependency rows",
        "excluded cyclic root that must still raise",
    ),
)


TTL_LRU_LANE = StructuralReasoningLane(
    name="ttl_lru_cache",
    invariants=(
        "Guard every cache operation with one lock and use an ordered mapping for effectively constant-time recency updates.",
        "Store insertion/update timestamps separately from recency; successful reads refresh recency but never TTL age.",
        "Treat an entry as expired when age is greater than or equal to TTL and remove it lazily before returning.",
        "Use membership or a private sentinel so cached falsey values remain hits.",
        "Evict expired entries before capacity eviction, then remove the least-recently-used live entry.",
        "Length must remove expired entries under the same lock before reporting retained live count.",
    ),
    transition_contract=(
        "constructor validates positive non-bool capacity, stores ttl and clock, one reentrant lock, and an ordered mapping",
        "put under lock removes an existing key, stores value with current timestamp at most-recent position, expires stale rows, then evicts oldest live rows to capacity",
        "get under lock distinguishes absence with a sentinel, removes and misses expired rows, otherwise moves the row to most-recent position and returns its value",
        "clear and length run under the same lock; length first performs lazy expiry",
    ),
    counterexamples=(
        "capacity zero and bool capacity",
        "cached zero, false, empty string, and empty container",
        "age exactly equal to TTL",
        "recently read old entry whose TTL still expires",
        "expired least-recent row before live capacity eviction",
        "concurrent get/put/clear operations",
    ),
)


VALIDATED_PROJECTION_LANE = StructuralReasoningLane(
    name="validated_record_projection",
    invariants=(
        "Validate every input record and every required field before eligibility filtering or output projection.",
        "Use strict type checks where bool must not stand in for integer and missing fields must not become falsey defaults.",
        "Do not invent sign or range restrictions absent from the approved requirements; signed frame ranges remain signed when allowed.",
        "Normalize names once, reject unsafe or blank names and path segments, and deduplicate by normalized identity only after eligibility is established.",
        "Preserve caller order and first eligible spelling; ineligible rows never reserve a deduplication key.",
        "Build fresh outputs with exactly the requested keys and never mutate records, paths, selections, or iterables supplied by the caller.",
        "Normalize container paths at their boundary, rejecting traversal, repeated separators, invalid segments, and case-insensitive duplicate targets.",
        "When an output field requires the original input spelling, retain that original value separately from any normalized Path used for validation.",
    ),
    transition_contract=(
        "materialize each one-shot input exactly once while validating its complete required schema",
        "normalize identity and boundary fields, then decide eligibility using strict booleans and declared enum values",
        "validate every identifier and every container-path segment with a full-string safe-name match; prefix matches never establish validity",
        "for eligible rows reject duplicates by normalized identity, otherwise record the first spelling in input order",
        "every explicitly invalid row or duplicate target raises; silent continue, skip, or filtering is reserved only for explicitly ineligible valid rows",
        "project each accepted row into a fresh exact-key result and return the requested immutable outer shape",
    ),
    counterexamples=(
        "missing required field versus an explicitly false field",
        "bool supplied for an integer field",
        "ineligible duplicate before an eligible spelling",
        "case-insensitive duplicate target",
        "blank, traversal, repeated-separator, unsafe-stem, and wrong-suffix paths",
        "a valid prefix followed by a hyphen, dot, separator, or other unsafe suffix",
        "empty input and generator input",
    ),
)


CANONICAL_CODEC_LANE = StructuralReasoningLane(
    name="canonical_codec_boundary",
    invariants=(
        "Validate the public model fields on both encode and decode; construction alone is not proof of a valid wire value.",
        "Accept only the declared transport input types and normalize decode, Unicode, JSON, schema, and serialization failures to the requested public exception family.",
        "Require a JSON object with exactly the declared keys; reject both missing and unknown keys before model construction.",
        "Use strict integer validation excluding bool, explicit nonblank string validation, and membership checks that preserve falsey payloads.",
        "Canonical encoding uses UTF-8, sorted keys, and compact separators and never mutates or aliases caller-owned mutable payloads.",
    ),
    transition_contract=(
        "encode validates model type and every field, creates a detached exact-key mapping, and serializes canonically inside normalized error handling",
        "decode validates transport type, decodes UTF-8 when needed, parses JSON inside normalized error handling, then requires an exact-key object",
        "validate decoded fields, detach the payload, construct the preserved public model, and return it",
    ),
    counterexamples=(
        "bool and zero version",
        "blank kind",
        "falsey payload values",
        "invalid UTF-8 and malformed JSON",
        "non-object JSON plus missing and unknown keys",
        "non-serializable payload and mutable input aliasing",
    ),
)


REGISTRY_INTEGRITY_LANE = StructuralReasoningLane(
    name="registry_integrity_cleanup",
    invariants=(
        "The registry literal contains every requested key exactly once and binds each key to its intended callable.",
        "Remove shadowing duplicates and imports proven unused after cleanup without renaming public declarations.",
        "Lookup is a non-mutating indexed read and unknown names raise the requested exception rather than returning an ambiguous missing value.",
        "Preserve callable identity so resolving a name returns the registered callable object itself.",
    ),
    transition_contract=(
        "derive the exact requested key-to-callable table, emit one literal entry per key, and remove stale duplicates",
        "resolve by direct subscription or explicit membership without modifying the table",
        "remove imports with no remaining load sites and preserve all named public functions",
    ),
    counterexamples=(
        "duplicate literal key shadowing the correct callable",
        "unknown lookup",
        "lookup followed by registry equality check",
        "resolved callable invocation and identity comparison",
        "stale imports after cleanup",
    ),
)


SHARED_HELPER_LANE = StructuralReasoningLane(
    name="shared_helper_delegation",
    invariants=(
        "Import and call the named canonical helper rather than duplicating, approximating, or bypassing its behavior.",
        "Apply uniqueness to the helper's canonical result, preserving the first canonical value and caller order.",
        "Consume one-shot inputs once and return a fresh immutable result without mutating inputs.",
        "Keep edits within the requested consumer file and preserve the helper as the single policy owner.",
    ),
    transition_contract=(
        "for each input in order call the imported canonical helper exactly through the approved module interface",
        "derive a stable deduplication key from the canonical result and append only its first occurrence",
        "return the immutable ordered collection",
    ),
    counterexamples=(
        "different raw paths that canonicalize identically",
        "generator input",
        "helper monkeypatch used to prove delegation",
        "falsey but valid canonical result",
        "caller list unchanged",
    ),
)


EXACT_RATIONAL_ROUNDING_LANE = StructuralReasoningLane(
    name="exact_rational_rounding",
    invariants=(
        "Validate integers with type(value) is int semantics so bool is rejected.",
        "Keep numerator and denominator as integers; never convert values or their ratio to float.",
        "Compute quotient and remainder from absolute magnitude, compare twice the remainder with the positive denominator, and increment on equality for half-away-from-zero.",
        "Apply the original sign only after rounding the nonnegative magnitude.",
        "Validate positive rate or denominator boundaries before division and return an integer for arbitrarily large inputs.",
    ),
    transition_contract=(
        "validate all integer inputs excluding bool and reject nonpositive rates",
        "numerator := abs(value * target_rate); denominator := source_rate; quotient, remainder := divmod(numerator, denominator)",
        "if 2 * remainder >= denominator increment quotient; return quotient with the sign of value * target_rate",
    ),
    counterexamples=(
        "positive and negative exact halfway values",
        "just below and just above halfway",
        "zero and negative frame/value",
        "bool inputs",
        "rates at zero or below",
        "integers beyond floating-point precision",
    ),
)


def classify_structural_reasoning_lane(
    requirement_texts: Iterable[str],
) -> StructuralReasoningLane | None:
    """Classify only strongly signaled dependency or state-machine families."""

    text = " ".join(str(value).strip() for value in requirement_texts).casefold()
    if not text:
        return None

    helper_reuse = (
        ("find and reuse" in text or "use the imported" in text or "shared helper" in text)
        and ("canonical" in text or "helper" in text)
        and any(marker in text for marker in ("first-seen order", "first seen order", "dropping duplicates", "deduplicate"))
    )
    if helper_reuse:
        return SHARED_HELPER_LANE

    rational_rounding = (
        any(marker in text for marker in ("halfway", "half-way", "away from zero"))
        and any(marker in text for marker in ("do not use float", "without floating", "preserve exactness"))
        and any(marker in text for marker in ("rate", "ratio", "conversion", "round"))
    )
    if rational_rounding:
        return EXACT_RATIONAL_ROUNDING_LANE

    canonical_codec = (
        any(marker in text for marker in ("encode", "decode"))
        and "json" in text
        and any(marker in text for marker in ("canonical", "sorted keys", "compact separators"))
        and any(marker in text for marker in ("exactly", "unknown", "missing keys"))
    )
    if canonical_codec:
        return CANONICAL_CODEC_LANE

    ttl_lru = (
        any(marker in text for marker in ("lru", "least-recently-used", "least recently used"))
        and "ttl" in text
        and "capacity" in text
        and any(marker in text for marker in ("thread-safe", "thread safe", "lock"))
    )
    if ttl_lru:
        return TTL_LRU_LANE

    registry_cleanup = (
        "registry" in text
        and "duplicate" in text
        and any(marker in text for marker in ("unused import", "stale import", "shadow"))
        and any(marker in text for marker in ("exactly", "unknown", "keyerror"))
    )
    if registry_cleanup:
        return REGISTRY_INTEGRITY_LANE

    validated_projection = (
        any(marker in text for marker in ("input order", "project order", "first eligible", "return a tuple"))
        and any(marker in text for marker in ("deduplicate", "duplicate stems", "removing case-insensitive duplicates"))
        and any(marker in text for marker in ("reject", "invalid", "unsafe"))
        and any(marker in text for marker in ("mapping", "dicts", "path", "records", "snapshots"))
    )
    if validated_projection:
        return VALIDATED_PROJECTION_LANE

    reachable_dependency = (
        any(marker in text for marker in ("graph maps", "dependency", "dependencies"))
        and "roots" in text
        and any(marker in text for marker in ("depth-first", "depth first", "reachable"))
        and any(marker in text for marker in ("cycle", "loop"))
    )
    if reachable_dependency:
        return REACHABLE_DEPENDENCY_LANE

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
            "loop",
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
