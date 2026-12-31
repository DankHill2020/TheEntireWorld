"""Identify explicit requests for plan review and present the available evidence."""
from __future__ import annotations

import re


_PLAN_PREFIX = re.compile(
    r"^\s*(?:please\s+)?(?:(?:plan\s+only|plan\s+first)\s*[:.,—-]\s*|"
    r"(?:first\s+)?(?:show|give)\s+me\s+(?:just\s+|only\s+)?(?:the|a|your)\s+plan\s+(?:for|to)\s+|"
    r"what\s+steps\s+would\s+you\s+take\s+to\s+|"
    r"(?:confirm|tell me)\s+what\s+you\s+understood\s+and\s+(?:show me|give me)\s+(?:the|your)\s+plan\s+(?:for|to)\s+|"
    r"(?:only|just)\s+(?:plan|outline)\s+(?:how to\s+)?|"
    r"(?:outline|plan)\s+how\s+(?:you(?:\s+would|'d)\s+|to\s+))",
    re.IGNORECASE,
)
_PLAN_SUFFIX = re.compile(
    r"(?:^|[.!?;]\s*|,\s+|\n\s*)"
    r"(?:(?:please\s+)?(?:plan|design|outline)\s+only|"
    r"(?:confirm\s+what\s+you\s+understood\s+and\s+)?"
    r"(?:(?:show|give)\s+me\s+|show\s+)(?:the|your)\s+plan"
    r"(?:\s+and\s+(?:the\s+)?(?:checks|steps))?"
    r"\s+(?:first|before\s+(?:any\s+(?:edits|changes)|(?:you\s+)?(?:edit|change|run|apply|build)\s+(?:it|this|anything)))|"
    r"(?:do\s+not|don['’]?t)\s+(?:edit|modify|change|execute|run|apply)"
    r"(?:\s+(?:it|this|anything|the (?:plan|changes)))?(?:\s+yet)?)"
    r"[.!?]?\s*$",
    re.IGNORECASE,
)


def _plan_review_request(text: str) -> str | None:
    """Separate review instructions from the work to be planned, not its constraints."""
    text = str(text or "")
    prefix = _PLAN_PREFIX.match(text)
    suffix = _PLAN_SUFFIX.search(text)
    if not prefix and not suffix:
        return None
    task = text[prefix.end() if prefix else 0:suffix.start() if suffix else len(text)].strip()
    return task


def _render_plan_review(planning_result: dict, references: dict, *, verified: bool, blocker: str = "",
                        host_evidence: list | None = None) -> str:
    def short(value, limit=280):
        return " ".join(str(value or "").split())[:limit]

    lines = [
        "What I understood",
        short(planning_result.get("interpreted_request") or planning_result.get("behavior"), 900)
        or "The planner did not resolve the requested outcome.",
    ]
    context = []
    for key in ("host", "target", "scope"):
        if value := short(planning_result.get(key)):
            context.append(f"- {key.title()} — {value}")
    for name, row in list(references.items())[:8]:
        if not isinstance(row, dict):
            continue
        value = row.get("value")
        # Selection text and source buffers are evidence, not useful display
        # targets. Report their labels without printing their contents.
        if name == "editor_selection" or isinstance(value, dict):
            value = row.get("path") or row.get("label") or "attached as context"
        elif isinstance(value, list):
            value = ", ".join(short(item, 100) for item in value[:4] if isinstance(item, str))
        if label := short(value):
            context.append(f"- {name.replace('_', ' ').capitalize()} — {label}")
    if context:
        lines.extend(["", "Context used", *context])

    steps = [row for row in planning_result.get("steps") or [] if isinstance(row, dict)]
    calls = [row for row in planning_result.get("function_calls") or [] if isinstance(row, dict)]
    if verified:
        component_previews = {
            ("maya", "rigging.transfer_selected_skin_weights"): (
                "rigging.preview_selected_skin_transfer", ("source_mesh", "target_mesh"), "vertex_indices", "target_mesh"),
            ("blender", "rigging.propagate_shape_key_basis"): (
                "rigging.preview_shape_key_propagation", ("object_name", "sample_values"),
                "selected_vertex_indices", "object_name"),
        }
        for call in calls:
            args = call.get("arguments") or {}
            host = args.get("host")
            rule = component_previews.get((host, args.get("operation")))
            if rule is None:
                continue
            preview, identity_keys, indices_key, target_key = rule
            params = args["params"]
            for entry in host_evidence or []:
                evidence = entry.get("value") or {}
                if (entry.get("source") != "live_registered_inspection"
                        or (evidence.get("host"), evidence.get("operation")) != (host, preview)
                        or evidence.get("read_completed") is not True or evidence.get("ok") is not True):
                    continue
                result = evidence.get("result") or {}
                revision = params.get("expected_context_fingerprint")
                indices = result.get(indices_key)
                if (not isinstance(revision, str) or not revision or result.get("context_fingerprint") != revision
                        or any((evidence.get("params") or {}).get(key) != params.get(key)
                               for key in identity_keys)
                        or not isinstance(indices, list) or not indices
                        or not all(type(index) is int and index >= 0 for index in indices)):
                    continue
                displayed = ", ".join(map(str, indices[:12]))
                if len(indices) > 12:
                    displayed += f", and {len(indices) - 12} more"
                lines.extend(["", f"Scope confirmed in {'Blender' if host == 'blender' else 'Maya'}",
                    f"- {len(indices)} target vertices on {short(result.get(target_key))} — {displayed}."])
                if host == "blender" and isinstance(samples := result.get("sample_values"), list):
                    lines.append("- Evaluated blend values — " + ", ".join(map(str, samples)) + ".")
                break
    if steps:
        ids = {str(row["step_id"]): n for n, row in enumerate(steps, 1) if row.get("step_id")}
        lines.extend(["", "Steps I would take" if verified else "Draft steps"])
        for index, step in enumerate(steps, 1):
            objective = short(step.get("objective") or step.get("title") or step.get("action"))
            lines.append(f"{index}. {objective or 'Resolve this step'}")
            predecessors = [str(ids[str(dep)]) for dep in step.get("depends_on") or [] if str(dep) in ids]
            if predecessors:
                lines.append(f"   After step {' and '.join(predecessors)}.")
            if success := short(step.get("success_condition"), 400):
                lines.append(f"   Check I would run — {success}")
    if not steps and calls and verified:
        lines.extend(["", "Steps I would take"])
        for index, call in enumerate(calls, 1):
            arguments = call.get("arguments") or {}
            operation = arguments.get("operation") if isinstance(arguments, dict) else ""
            description = short(call.get("reason") or operation or call.get("action_type"))
            lines.append(f"{index}. {description or 'Resolve this step'}")
    if calls and verified:
        invocations = []
        checks = []
        for call in calls:
            arguments = call.get("arguments") or {}
            if isinstance(arguments, dict):
                name = short(arguments.get("operation") or arguments.get("tool") or call.get("action_type"), 120)
                host = short(arguments.get("host") or arguments.get("server"), 80)
                invocations.append(f"{len(invocations) + 1}. {host} — {name}" if host
                                   else f"{len(invocations) + 1}. {name}")
            for outcome in call.get("expected_outcomes") or []:
                if not isinstance(outcome, dict) or not (label := short(outcome.get("name") or outcome.get("path"), 140)):
                    continue
                if "equals" in outcome:
                    label += f" equals {outcome['equals']!r}"[:140]
                elif "approx" in outcome:
                    label += f" is approximately {outcome['approx']!r}"[:140]
                if label not in checks:
                    checks.append(label)
        if invocations:
            lines.extend(["", "Tool calls in execution order", *invocations[:20]])
            if len(invocations) > 20:
                lines.append(f"{len(invocations) - 20} additional calls are in the plan details.")
        if checks:
            lines.extend(["", "Planned result checks", *[f"- {check}" for check in checks[:12]]])
            if len(checks) > 12:
                lines.append(f"- {len(checks) - 12} additional checks are in the plan details.")
    review = planning_result.get("request_plan_verification") or {}
    coverage = review.get("covered") or []
    coverage_lines = []
    reviewed_clauses = review.get("reviewed_request_clauses") or {}
    completion = review.get("plan_completion") or {}
    attempts = completion.get("attempts") or []
    if attempts:
        accepted = sum(1 for item in attempts if item.get("accepted"))
        lines.extend(["", "Plan revisions",
                      f"Checked {len(attempts)} revisions and kept {accepted}."])
        if verified and completion.get("status") == "verified":
            lines.append("The revised plan passed review. Execution still needs verification.")
        elif completion.get("status") == "blocked":
            lines.append("Kept the best partial plan. No changes were run.")
            if review.get("reason"):
                lines.append(short(review["reason"], 320))
    clause_results = review.get("clause_coverage") or {}
    clause_sources = review.get("reviewed_clause_sources") or {}
    for key, phrase in reviewed_clauses.items():
        row = clause_results.get(key) or {}
        if row.get("status") != "covered":
            continue
        refs = []
        for field, label in (("step_ids", "Step"), ("call_ids", "Tool call")):
            for reference in row.get(field) or []:
                number = str(reference).rpartition("_")[2]
                if number.isdecimal():
                    refs.append(f"{label} {number}")
        location = ", ".join(refs)
        source = short(clause_sources.get(key), 100)
        context_label = " · ".join(filter(None, (source, location)))
        suffix = f" ({context_label})" if context_label else ""
        coverage_lines.append(f"- {short(phrase, 220)} → {short(row.get('evidence'), 220)}{suffix}")
    if not coverage_lines:
        coverage_lines = [
            f"- {fragment} → {evidence}"
            for row in coverage if isinstance(row, dict)
            if (fragment := short(row.get("request_fragment"), 220))
            and (evidence := short(row.get("plan_evidence"), 220))
        ]
    if coverage_lines:
        lines.extend(["", "How the plan covers your request", *coverage_lines[:6]])
        if len(coverage_lines) > 6:
            lines.append(f"- {len(coverage_lines) - 6} additional items are in the plan details.")
    if not verified:
        findings = [
            f"- {fragment} → {reason}"
            for key in ("missing", "distorted", "unsupported_claims")
            for row in review.get(key) or [] if isinstance(row, dict)
            if (fragment := short(row.get("request_fragment") or row.get("plan_claim"), 220))
            and (reason := short(row.get("reason"), 240))
        ]
        if findings:
            lines.extend(["", "What still needs a plan", *findings[:6]])
            if len(findings) > 6:
                lines.append(f"- {len(findings) - 6} additional findings are in the plan details.")
        fallback = planning_result.get("recovery_outline") or {}
        diagnosis = fallback.get("diagnosis") or completion.get("diagnosis") or {}
        if diagnosis.get("cause"):
            lines.extend(["", "Recovery", "Initial blocker — " + diagnosis["cause"].replace("_", " ")])
        if fallback.get("steps"):
            lines.extend(["", "Alternative workflow for review",
                "Request coverage checked. Tool bindings remain unresolved." if fallback.get("status") == "coverage_verified"
                else "Some requirements are still unresolved."])
            for i, step in enumerate(fallback["steps"], 1):
                lines.extend([f"{i}. {short(step.get('objective'), 320)}",
                              f"   Check — {short(step.get('success_condition'), 320)}"])
            for row in (fallback.get("review") or {}).get("missing", []):
                if isinstance(row, dict):
                    lines.append(f"- Still missing — {short(row.get('request_fragment'), 240)}")
        problem = fallback.get("binding_failure") or fallback.get("reason") or (fallback.get("review") or {}).get("error")
        if problem:
            lines.append(f"Recovery blocked — {short(problem, 320)}")
    for label, key in (("Assumptions to confirm", "assumptions"), ("Still unresolved", "unknowns")):
        values = [short(row) for row in (planning_result.get(key) or []) if isinstance(row, str)]
        if values:
            lines.extend(["", label, *[f"- {value}" for value in dict.fromkeys(filter(None, values))]])
    if verified:
        if review.get("status") == "verified_literal_contract":
            basis = "This plan matches a registered workflow and passed its argument and order checks."
        elif not calls:
            basis = "These steps passed request coverage review. No tool calls were verified."
        else:
            basis = "This plan passed request coverage review."
        lines.extend(["", f"{basis} Its results have not been tested."])
    else:
        lines.extend(["", "This plan is not verified." + (f" {short(blocker, 540)}" if blocker else "")])
    lines.append("No changes were applied.")
    return "\n".join(lines)
