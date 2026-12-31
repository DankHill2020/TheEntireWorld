"""Interpret controller receipts consistently without upgrading dispatch to proof."""


def requirement_findings(graph):
    """Check the original clause manifest against actual action identities before dispatch."""
    review = graph.get("planning_review") or {}
    if not isinstance(review, dict):
        yield "Expected a structured plan review."
        return
    manifest = review.get("reviewed_request_clauses")
    if manifest and not isinstance(manifest, dict):
        yield "Expected a requirement manifest keyed by clause identity."
        return
    if not manifest:
        return
    ids = {action["id"] for action in graph.get("actions", ())}
    seen = set()
    coverage = review.get("coverage") or ()
    if not isinstance(coverage, (list, tuple)):
        yield "Expected a list of requirement bindings."
        return
    for row in coverage:
        key = row.get("clause_id") if isinstance(row, dict) else None
        if not isinstance(key, str) or key not in manifest or key in seen:
            yield "Invalid or duplicate requirement identity in the reviewed plan."
            continue
        seen.add(key)
        if row.get("request") != manifest[key] or row.get("status") != "covered":
            yield f"{key}: reviewed requirement changed or remains unresolved."
        refs = row.get("call_ids")
        if not isinstance(refs, list) or not refs or any(not isinstance(ref, str) or ref not in ids for ref in refs):
            yield f"{key}: missing or stale action references in requirement coverage."
    for key in manifest.keys() - seen:
        yield f"{key}: requirement disappeared from the plan."


def acceptance(report, *, preview=False):
    report = report if isinstance(report, dict) else {}
    status = report.get("status") or "unknown"
    outcome = report.get("outcome") or {}
    if not isinstance(outcome, dict):
        outcome = {"evidence_error": "invalid outcome"}
    state = outcome.get("state")
    reconcile = bool(state == "reconciliation_required" or outcome.get("reconcile")
                     or (report.get("continuation") or {}).get("requires_reconciliation"))
    missing = bool(outcome.get("unobserved_writes") or outcome.get("unobserved_requirements")
                   or outcome.get("evidence_error") or report.get("discrepancies"))
    validation = report.get("validation") or {}
    invalid = bool(validation.get("valid") is False or validation.get("errors"))
    verified = (status == "completed" and state == "checks_passed"
                and not (preview or missing or reconcile or invalid))
    preview_ok = preview and status == "dry_run" and not (invalid or reconcile or missing)
    if status == "completed" and not verified:
        status = "executed_unverified"
    return {"status": status, "verified": verified, "preview_ok": preview_ok,
            "requires_inspection": reconcile or status == "executed_unverified",
            "ok": verified or preview_ok}

