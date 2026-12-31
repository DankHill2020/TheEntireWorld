"""Converge on the original requirements before handing a plan to an executor."""
from __future__ import annotations

from contextvars import ContextVar
from functools import wraps
import copy
import hashlib
import json
import re
import time


def numeric_evidence(clauses):
    """Ground stated numbers and simple, unambiguous inclusive integer sequences."""
    from tech_connector.services.engine_editor_operation_service import SLOT_NUMBER, slot_count
    numbers, sequences = set(), []
    for source in clauses.values():
        numbers.update(re.findall(r"\b\d+(?:\.\d+)?\b", source))
        for token in re.findall(rf"\b{SLOT_NUMBER}\b", source, re.I):
            numbers.add(str(slot_count(token)))
        intervals = re.findall(r"\bfrom\s+(?:\w+\s+)?(\d+)\s+(?:to|through)\s+(\d+)\b(?!\.\d)", source, re.I)
        strides = re.findall(rf"\b(?:every|step of)\s+({SLOT_NUMBER})\b(?!\.\d)", source, re.I)
        if len(intervals) == len(strides) == 1 and not re.search(r"\b(exclusive|excluding|except|until)\b",source,re.I):
            start, end = map(int,intervals[0])
            stride = slot_count(strides[0])
            if stride and start < end and (end-start) % stride == 0:
                count = (end-start)//stride + 1
                sequences.append({"start":start,"end":end,"stride":stride,"inclusive_count":count})
                numbers.add(str(count))
                if count <= 128:
                    numbers.update(map(str,range(start,end+1,stride)))
    return numbers, sequences


def _covered(review):
    return {key for key, row in review.get("clause_coverage", {}).items()
            if row["status"] == "covered"}


def _defects(review):
    return sum(len(review.get(key) or []) for key in ("missing", "distorted", "unsupported_claims"))


def _checked(review):
    clauses = review.get("reviewed_request_clauses") or {}
    coverage = review.get("clause_coverage") or {}
    if review.get("matches_request") and (review.get("status") not in {"verified", "verified_literal_contract"}
            or _defects(review) or (clauses and set(clauses) != _covered(review))
            or any(row.get("status") != "covered" for row in coverage.values())):
        return {**review, "matches_request": False, "status": "mismatch",
                "reason": "The verdict still has unresolved requirements."}
    return review


def diagnose_stall(plan, review, attempts=()):
    """Use recorded failures, never a model's permission or execution claims."""
    if review.get("status") == "verifier_unavailable" and review.get("unsupported_finding_ids"):
        return {"cause": "unsubstantiated_review", "evidence": [review["reason"]]}
    messages = [str(plan.get("planning_failure") or ""), str(review.get("reason") or review.get("error") or "")]
    messages.extend(str(item) for item in plan.get("unknowns") or [])
    messages.extend(str(item.get("reason") or "") for item in review.get("missing", []) if isinstance(item, dict))
    # Keep history for diagnosis, but a stale transport error must not dictate
    # the repair after a different response has already reached validation.
    recent = attempts[-1] if attempts and not attempts[-1].get("accepted") else {}
    messages.extend(str(item.get("reason") or "") for item in attempts if not item.get("accepted"))
    history = " ".join(messages).casefold()
    text = str(recent.get("reason") or history).casefold()
    profiles = (plan.get("planning_timing") or {}).get("input_preparations") or []
    if any(s in history for s in ("permission denied", "unauthorized", "approval required", "cancelled")):
        cause = "authorization_or_cancellation"
    elif review.get("status") in {"verifier_integration_error", "verifier_unavailable"}:
        # A review transport failure is not evidence about a DCC connection.
        cause = review["status"]
    elif recent.get("repeated_invocations"):
        # A repeated result is structural evidence. Text in its original
        # diagnostic is context, not a newly observed provider error.
        cause = "repeated_invocations"
    elif any(s in text for s in ("wall-clock ceiling", "timed out", "timeout", "planning deadline reached",
                                  "planning budget exhausted", "did not finish within")):
        cause = "inference_timeout"
    elif any(s in text for s in ("context window", "context needs", "context length", "context overflow", "token window")) or any(
            (p.get("estimated_required_context") or 0) > (p.get("configured_max_context") or float("inf"))
            for p in profiles if not p.get("handled_in_windows")):
        cause = "context_overflow"
    elif any(s in text for s in ("not registered", "unknown operation", "unsupported tool")):
        cause = "capability_gap"
    elif plan.get("contract_errors") or any(s in text for s in ("unverified value", "invalid argument", "unknown argument",
                                  "unverified argument", "unverified callable")):
        cause = "ungrounded_arguments"
    elif any(s in text for s in ("model provider", "ollama", "inference server", "cloud provider",
                                  "account login", "provider authentication", "llama-server")):
        cause = "provider_unavailable"
    elif any(s in text for s in ("not connected", "offline", "unresolved context", "inspection has unresolved",
                                  "connection refused", "connection failed", "no active session", "select a session",
                                  "no session", "missing session", "session unavailable", "session required")):
        cause = "missing_host_evidence"
    elif any(s in text for s in ("unresolved capabilit", "discovery")):
        cause = "capability_gap"
    elif any(s in text for s in ("schema", "truncated", "json", "no valid revision", "usable development plan")):
        cause = "invalid_response"
    elif "argument" in text and (recent or plan.get("planning_failure")):
        cause = "ungrounded_arguments"
    elif recent.get("lost"):
        cause = "lost_coverage"
    elif any(row.get("status") == "contradicted" for row in review.get("clause_coverage", {}).values()):
        cause = "conflicting_steps"
    else:
        cause = "unresolved_requirements"
    return {"cause": cause, "evidence": list(dict.fromkeys(s[:320] for s in messages if s))[-4:]}


def _review_key(plan):
    """Deduplicate rejected executable graphs only inside this one request."""
    calls = plan.get("function_calls") or []
    # Some providers submit native steps or an action graph directly.
    # Keep those representations distinct and retain evidence-bearing fields.
    payloads = {k: plan[k] for k in ("actions", "steps", "graph", "changes") if k in plan}
    if not calls and not (plan.get("steps") or plan.get("actions") or plan.get("changes")
                          or (isinstance(plan.get("graph"), dict) and plan["graph"].get("actions"))):
        return None
    data = {key:plan.get(key) for key in (
        "host", "unknowns", "dcc_session_ports", "context_requests", "context_evidence",
        "known_gaps", "dcc_context_snapshots", "dcc_inspection_snapshots", "requirement_sources",
        "unreal_context_snapshot",
        "verification_checks", "checks", "dependencies", "tests", "review_steps")}
    def operation(row):
        return ({k:v for k,v in row.items() if k != "reason"} if isinstance(row, dict) else row)

    data["calls"] = [operation(row) for row in calls]
    for key, value in payloads.items():
        if isinstance(value, list):
            value = [operation(row) for row in value]
        elif key == "graph" and isinstance(value, dict) and isinstance(value.get("actions"), list):
            value = {**value, "actions": [operation(row) for row in value["actions"]]}
        data[key] = value
    try:
        raw = json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":"))
    except (ValueError, TypeError):
        return None  # An opaque context is never evidence of equality.
    return hashlib.sha256(raw.encode("utf8")).digest()


def _retains_context(previous, proposed):
    """A repair can add evidence, but cannot silently switch the user's scene or target."""
    original = previous.get("unreal_context_snapshot") or {}
    current = proposed.get("unreal_context_snapshot") or {}
    if original and (not current or current.get("invalid") or
                     any(current.get(k) != original[k] for k in ("session_port", "scene_identity") if k in original)
                     or any((current.get("fingerprints") or {}).get(k) != v
                            for k, v in (original.get("fingerprints") or {}).items())):
        return False
    ports = proposed.get("dcc_session_ports") or {}
    if any(ports.get(host) != port for host, port in (previous.get("dcc_session_ports") or {}).items()):
        return False
    inspections = proposed.get("dcc_inspection_snapshots") or []
    if any(row not in inspections for row in previous.get("dcc_inspection_snapshots") or []):
        return False
    for before in previous.get("dcc_context_snapshots") or []:
        if not any(all(now.get(k) == before.get(k) for k in ("host", "session_port", "scene_identity"))
                   and all((now.get("fingerprints") or {}).get(k) == value
                           for k, value in (before.get("fingerprints") or {}).items())
                   and all(all(name in (now.get(k) or []) for name in (before.get(k) or []))
                           for k in ("target_names", "material_names"))
                   for now in proposed.get("dcc_context_snapshots") or []):
            return False
    return True


def repair_invocations(calls, preserve=None):
    from .revision_bindings import retained_calls
    return retained_calls(calls, preserve)


_rejected_packets = ContextVar("tc_rejected_review_packets", default=None)


def _isolate_reviews(method):
    """Only remember rejected inputs while repairing this single proposal."""
    @wraps(method)
    def bounded(*args, **kwargs):
        from .quantity_review_service import _review_cache
        token = _rejected_packets.set(set())
        numeric_token = _review_cache.set({})
        try:
            return method(*args, **kwargs)
        finally:
            _review_cache.reset(numeric_token)
            _rejected_packets.reset(token)
    return bounded


@_isolate_reviews
def complete_reviewed_plan(plan, verify, repair, *, cancelled=None, on_accept=None, recover=None):
    """Recheck every proposal against the unchanged request. Never execute while planning.

    Each improvement renews the recovery budget. Without progress, change strategy
    and ultimately retain a blocked checkpoint instead of spinning on the same plan.
    """
    started = time.perf_counter()
    best = plan
    from tech_connector.services.prompt.planning_progress import checking, repairing, milestone
    checking(plan)
    initial = review = _checked(verify(plan))
    attempts = []
    strategies = ("fill_gaps", "isolate_requirement", "rebuild_dependencies")
    stalled = generic_used = 0
    escalated = set()
    reason = ""
    manifest = review.get("reviewed_request_clauses") or {}
    from tech_connector.services.task_graph import RejectedWork
    rejected = RejectedWork()
    if not review.get("matches_request"):
        rejected.reject(_review_key(plan), review.get("reason") or review.get("missing"))
    while review.get("status") == "mismatch" and not review.get("matches_request"):
        if cancelled and cancelled():
            reason = "Planning cancelled."
            break
        from tech_connector.services.prompt.planning_budget import seconds_left
        if seconds_left() == 0:
            reason = "Planning deadline reached. Retained the reviewed checkpoint without executing it."
            break
        diagnosis = diagnose_stall(best, review, attempts[-stalled:] if stalled else ())
        if diagnosis["cause"] == "authorization_or_cancellation":
            reason = "Recovery stopped. " + " ".join(diagnosis["evidence"])
            break
        if best.get("unknowns") or best.get("planning_failure") or best.get("model_role") == "typed_compiler":
            reason = str(best.get("planning_failure") or best.get("unknowns") or "Literal contract cannot be rewritten.")
            break
        covered = _covered(review)
        remaining = [key for key in manifest if key not in covered]
        # Prefer fresh contract evidence immediately for a known cause.
        groups = [remaining[i:i+3] for i in range(0, len(remaining), 3)] or [[]]
        untried = [g for g in groups if (tuple(sorted(covered)), tuple(g)) not in escalated]
        exhausted = generic_used == len(strategies)
        # A fresh tool search cannot fix an arithmetic contradiction. Give
        # the digest-bound value revision a chance before widening the search.
        numerical_conflict = (
            generic_used == 0 and diagnosis["cause"] == "conflicting_steps"
            and bool(review.get("reviewed_invocations_sha256"))
            and bool(review.get("distorted"))
            and not review.get("missing") and not review.get("unsupported_claims")
            and sum(1 for item in review.get("independent_quantity_checks") or ()
                    if item.get("agrees") is False) == len(review["distorted"])
        )
        # Enlarging an executable tool catalog cannot fix a stalled provider,
        # missing live evidence or malformed response. Keep the approved
        # tool bindings and focus on one unresolved requirement. Outline
        # recovery already derives smaller groups from the intended outcomes.
        narrow = bool(best.get("function_calls") and diagnosis["cause"] in {
            "inference_timeout", "context_overflow", "invalid_response", "missing_host_evidence"})
        if narrow and any(entry["strategy"] == "isolate_requirement"
                          and entry["diagnosis"]["cause"] == diagnosis["cause"]
                          for entry in (attempts[-stalled:] if stalled else ())):
            reason = ("Focused repair could not resolve the same failure. Retained the reviewed "
                      "checkpoint without executing it. " + attempts[-1]["reason"])
            break
        alternative = bool(recover and untried and not narrow and not numerical_conflict and (
            exhausted or diagnosis["cause"] not in {"unresolved_requirements", "lost_coverage"}))
        if exhausted and not alternative and not narrow:
            reason = "No verified progress after changing repair strategies. " + attempts[-1]["reason"]
            break
        focus = remaining[:1 if generic_used == 1 else 3]
        if narrow:
            focus = remaining[:1]
            strategy = "isolate_requirement"
        elif alternative:
            focus = untried[0]
            escalated.add((tuple(sorted(covered)), tuple(focus)))
            strategy = "rediscover_contracts" if best.get("function_calls") else "derive_from_outcomes"
        else:
            strategy = strategies[generic_used]
            generic_used += 1
        # A revision which gained one requirement at the cost of another
        # exposes coupled work. Preserve the proposal's producer graph and
        # reconsider those obligations together instead of regenerating it.
        if strategy == "rebuild_dependencies" and best.get("function_calls") and stalled:
            lost = {key for item in attempts[-stalled:] for key in item.get("lost", ())}
            if lost.intersection(covered):
                strategy = "reconcile_coverage"
                focus = [key for key in manifest if key in lost or key in remaining]
        feedback = {**review, "repair_strategy": strategy,
                    "repair_focus": {key: manifest[key] for key in focus},
                    "preserve_clause_ids": sorted(covered),
                    "preserve_requirements": {key: manifest[key] for key in manifest if key in covered},
                    "previous_rejection": attempts[-1]["reason"] if stalled else ""}
        begin = time.perf_counter()
        entry = {"strategy": strategy, "focus": focus, "accepted": False}
        if diagnosis:
            entry["diagnosis"] = diagnosis
            feedback["diagnosis"] = diagnosis
        attempts.append(entry)
        stalled += 1
        try:
            repairing(review, len(attempts), strategy)
            propose = recover if alternative else repair
            proposed = propose(copy.deepcopy(best), copy.deepcopy(feedback))
            if not proposed or proposed.get("planning_failure") or proposed.get("unknowns"):
                entry["reason"] = str((proposed or {}).get("planning_failure") or
                                      (proposed or {}).get("unknowns") or "No valid revision returned.")[:600]
                continue
            if (bool(best.get("function_calls")) != bool(proposed.get("function_calls"))
                    or (best.get("host") and proposed.get("host") != best["host"])):
                entry["reason"] = "Revision changed the target host or planning authority."
                continue
            if not _retains_context(best, proposed):
                reason = "Application context changed or evidence was lost during repair. Refresh before continuing."
                entry.update(context_changed=True, reason=reason)
                break
            if best.get("function_calls"):
                from .revision_bindings import carry_forward
                proposed = dict(proposed, function_calls=carry_forward(
                    best["function_calls"], proposed["function_calls"], review.get("clause_coverage") or {}))
            # Changing the explanation cannot repair a read or write. Keep
            # real changes to dependencies, checks and host evidence eligible.
            signature = _review_key(proposed)
            if previous_failure := rejected.cause(signature):
                entry.update(repeated_invocations=True, reason="Unchanged operations, arguments and checks. "
                             + previous_failure)
                continue
            if best == proposed:
                entry["reason"] = "Revision repeated the same proposal."
                continue
            checking(proposed)
            candidate = _checked(verify(proposed))
            if signature and candidate.get("status") == "mismatch":
                rejected.reject(signature, candidate.get("reason") or candidate.get("missing"))
            if (candidate.get("status") == "verifier_unavailable" and candidate.get("unsupported_finding_ids")
                    and not candidate.get("matches_request")):
                # The reviewer has already tried alternate decoding on the unchanged
                # candidate. Do not send the writer a fictitious omission or
                # replace a previously checked plan with an unapproved candidate.
                reason = candidate["reason"]
                entry.update(reason=reason, review_blocked=True,
                             unsupported_finding_ids=candidate["unsupported_finding_ids"])
                break
            if candidate.get("status") == "repeated_proposal":
                entry["repeated_invocations"] = True
                milestone("The same actions failed review earlier. Keeping the last checked plan.")
            if candidate.get("status") not in {"verified", "mismatch"}:
                entry["reason"] = str(candidate.get("reason") or "Review unavailable.")[:600]
                continue
            # Early argument checks can reject a call before semantic review
            # creates a manifest. Bind it at the first successful clause review.
            if manifest and ((candidate.get("reviewed_request_clauses") or {}) != manifest
                             or (candidate.get("reviewed_clause_sources") or {}) !=
                                (review.get("reviewed_clause_sources") or {})):
                entry["reason"] = "Review changed the original requirements."
                continue
            after = _covered(candidate)
            entry["gained"] = sorted(after - covered)
            entry["lost"] = sorted(covered - after)
            if entry["lost"]:
                entry["reason"] = "Revision lost prior requirements " + ", ".join(entry["lost"])
                continue
            if not (candidate.get("matches_request") or entry["gained"] or _defects(candidate) < _defects(review)):
                details = [str(row.get("reason")) for row in candidate.get("missing", [])
                           if isinstance(row, dict) and row.get("reason")]
                entry["reason"] = str(candidate.get("reason") or " ".join(details)
                                      or "No additional requirement satisfied.")[:600]
                continue
            if on_accept:
                on_accept(proposed)
            best, review = proposed, candidate
            manifest = review.get("reviewed_request_clauses") or {}
            entry.update(accepted=True, reason="Verified progress.")
            stalled = generic_used = 0
        except (ValueError, RuntimeError, TimeoutError, ConnectionError) as exc:
            entry["reason"] = f"{type(exc).__name__} {exc}"[:600]
        finally:
            entry["elapsed_ms"] = round((time.perf_counter() - begin) * 1000, 2)

    final_covered = _covered(review)
    trace = {"status": "verified" if review.get("matches_request") else "blocked",
             "attempts": attempts, "unresolved_clause_ids": [k for k in manifest if k not in final_covered],
             "elapsed_ms": round((time.perf_counter() - started) * 1000, 2)}
    if not review.get("matches_request"):
        trace["diagnosis"] = diagnose_stall(best, review, attempts)
    result = {**review, "plan_completion": trace, "execution_verified": False}
    if reason:
        result["reason"] = reason
    if attempts:
        result.update(repair_attempted=True, initial_verification=initial)
    if result.get("matches_request") and result.get("status") in {"verified", "verified_literal_contract"}:
        milestone("Review passed. No edits applied yet.")
    elif result.get("status") == "verifier_unavailable":
        milestone("Review could not finish. The plan is blocked.")
    elif result.get("status") == "mismatch":
        milestone("Review found unresolved requirements. The plan is blocked.")
    return best, result

