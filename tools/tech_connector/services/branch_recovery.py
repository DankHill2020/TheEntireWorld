"""Controller-only continuation of an interrupted, reviewed action graph."""
from __future__ import annotations

import copy
from dataclasses import dataclass

from .execution_conditions import ConditionReview
from .execution_journal import fingerprint
from .state_inspection import controller_review
from .submission_recovery import _inspect_submission, recovery_readers
from .task_graph import TaskGraph, binding_sites, same_value


@dataclass(frozen=True)
class BranchRecovery:
    """The original review, never an instruction to execute or a list of successes."""

    graph: dict
    policy: dict
    condition_review: ConditionReview


def _intent(graph, policy):
    return policy.get("original_prompt") or policy.get("goal") or graph.get("goal") or graph.get("prompt")


def _dispatch_identity(row):
    args = row["args"]
    if row["type"] == "mcp_call_tool":
        return row["type"], args["server"], args["tool"], args.get("arguments", {})
    return row["type"], args["host"], args["operation"], args["params"]


def _compare_plans(old, new, steps):
    """Only the outstanding guarded choice and its observations may change."""
    before, after = TaskGraph(old["actions"]), TaskGraph(new["actions"])
    pending = [k for k in before.order if k in steps and steps[k]["state"] == "not_dispatched"]
    if not pending:
        raise ValueError("No undispatched conditional work remains.")
    predicate = old.get("_condition_checks", {}).get(pending[0])
    retained = [k for k in before.order if k in steps and k not in pending]
    if retained + pending != [k for k in before.order if k in steps]:
        raise ValueError("The original receipt does not describe a completed prefix.")
    if any(steps[k]["state"] != "postconditions_observed" or steps[k]["prior_state"] != "acknowledged"
           for k in retained):
        raise ValueError("A prior edit is uncertain, changed or lacks independent evidence.")
    # A crash after claim can leave the already reviewed branch unfinished.
    # An unchanged retry still needs new approval and fresh condition reads.
    unchanged_plan = all(fingerprint(old.get(field) or {}) == fingerprint(new.get(field) or {}) for field in (
        "actions", "_state_checks", "_condition_checks", "_approved_readbacks",
    ))
    if unchanged_plan:
        return pending[0], retained, before, after
    if not predicate:
        raise ValueError("The next outstanding write is not a reviewed branch.")
    opposite = {**predicate, "expected": not predicate["expected"]}
    replaced = {k for k in pending if old["_condition_checks"].get(k) == predicate}
    writers = [k for k in after.order if after.nodes[k]["requires_approval"]]
    alternate = {k for k in writers if k not in steps or k in replaced}
    if (writers[:len(retained)] != retained or not alternate or writers[len(retained)] not in alternate
            or any(new["_condition_checks"].get(k) != opposite for k in alternate)):
        raise ValueError("Review the opposite branch of the same target and Boolean field.")
    seen = [_dispatch_identity(before.nodes[k]) for k in retained]
    for key in alternate:
        operation = _dispatch_identity(after.nodes[key])
        if any(same_value(operation, done) for done in seen):
            raise ValueError("An alternate operation would repeat an existing write.")
        seen.append(operation)

    def readers(tasks, graph, key):
        return {q["id"] for q in recovery_readers(tasks, key, graph.get("_approved_readbacks", {}),
                                                  allow_destination=True)}

    def unchanged(tasks, graph, switched):
        # An inspector shared by a retained operation is itself protected.
        preserve = {predicate["source"]}
        changed = set(switched)
        for key in tasks.order:
            if tasks.nodes[key]["requires_approval"]:
                bucket = changed if key in switched else preserve
                bucket.update(readers(tasks, graph, key))
        # A reader's value can feed an unrelated write or another condition.
        # Protect every such producer, including transitive value bindings.
        for key in reversed(tasks.order):
            if key in changed and key not in preserve:
                continue
            row = tasks.nodes[key]
            preserve.update(binding["from_action"] for _, binding in binding_sites(row))
            if guard := graph.get("_condition_checks", {}).get(key):
                preserve.add(guard["source"])
        if preserve.intersection(switched):
            raise ValueError("Refresh the consumers of an output supplied by the replaced branch.")
        return [key for key in tasks.order if key not in changed or key in preserve]

    fixed = unchanged(before, old, replaced)
    if fixed != unchanged(after, new, alternate):
        raise ValueError("Keep all work outside the selected branch in the same order.")
    for key in fixed:
        if (fingerprint(before.nodes[key]) != fingerprint(after.nodes[key])
                or old.get("_condition_checks", {}).get(key) != new.get("_condition_checks", {}).get(key)
                or old.get("_state_checks", {}).get(key) != new.get("_state_checks", {}).get(key)
                or key in steps and readers(before, old, key) != readers(after, new, key)):
            raise ValueError(f"The branch change would replace unrelated work: {key}.")
    # Changing the implementation cannot shed a prerequisite of the original choice.
    required = set().union(*(before.parents[k] for k in replaced)) & set(fixed)
    for key in alternate:
        if not required.issubset(after.parents[key]):
            raise ValueError("The new branch lost a required dependency.")
    return writers[len(retained)], retained, before, after


def inspect_branch(engine, graph, context, previous, *, before_claim=False):
    """Called under the dispatch lock. Recover only from the journal plus fresh reads."""
    from .action_execution_engine import _execution_scope

    if (not isinstance(previous, BranchRecovery) or not isinstance(previous.policy, dict)
            or not isinstance(previous.graph, dict) or not isinstance(previous.condition_review, ConditionReview)):
        raise ValueError("Supply the prior controller review separately from the proposed graph.")
    previous = copy.deepcopy(previous)
    parent = previous.policy.get("submission_id")
    if not parent or str(parent) == str(context.policy["submission_id"]):
        raise ValueError("Continuation requires distinct parent and child submission IDs.")
    local = _execution_scope(context)
    local.approved = False
    local.policy = {**controller_review(previous.policy), "submission_id": parent,
                    "original_prompt": _intent(previous.graph, previous.policy)}
    local.services.pop("branch_recovery", None)
    local.services["condition_review"] = previous.condition_review
    checked = engine.validate_plan(previous.graph, default_host=local.current_dcc_host,
                                   project_root=local.project_root, condition_review=previous.condition_review)
    if not checked["valid"]:
        raise ValueError("The original branch no longer validates against its review.")
    old = checked["graph"]
    if (not isinstance(local.policy["original_prompt"], str) or not local.policy["original_prompt"].strip()
            or local.policy["original_prompt"] != _intent(graph, context.policy)):
        raise ValueError("Keep the original user request when changing branches.")
    from .action_execution_engine import _bind_session_ports
    _bind_session_ports(old, local)
    for field in ("goal", "prompt", "host_session_snapshot", "dcc_session_ports", "jira_task_snapshot",
                  "planning_review", "development_part", "dcc_context_snapshots", "dcc_inspection_snapshots",
                  "unreal_context_snapshot"):
        if not same_value(old.get(field), graph.get(field)):
            raise ValueError("The branch changed the reviewed scope: " + field)
    evidence = {}
    result = _inspect_submission(engine, old, local, parent, {"steps": {}}, continuation=evidence)
    if not evidence:
        reason = "; ".join(result.get("errors", [])) or result["status"]
        raise ValueError("Unable to confirm the prior submission: " + reason)
    if not same_value(old.get("_request_checks"), graph.get("_request_checks")):
        raise ValueError("The branch changed the original request checks.")
    first, retained, tasks, after = _compare_plans(old, graph, result["steps"])
    new_positions = {k: pos for pos, k in enumerate(after.order, 1)}
    if before_claim and first in graph["_condition_checks"]:
        # Invalid or unavailable evidence must not consume the sole continuation.
        from .execution_conditions import BranchCheck
        predicate = graph["_condition_checks"][first]
        query = copy.deepcopy(after.nodes[predicate["source"]])
        BranchCheck(first, query, predicate, graph.get("dcc_session_ports") or {}, {},
                    graph.get("host_session_snapshot") or {}).require_current(engine, context)
    positions = {k: pos for pos, k in enumerate(tasks.order, 1)}
    if set(evidence["positions"]) - {positions[k] for k in result["steps"]}:
        raise ValueError("Unexpected write position in the original receipt.")
    targets = {k: evidence["garden_targets"][positions[k]] for k in retained
               if positions[k] in evidence["garden_targets"]}
    for row in graph["actions"]:
        for _, binding in binding_sites(row):
            key = binding.get("from_action")
            if key in retained and (key not in targets or binding != {"from_action":key, "result_path":"asset_id"}):
                raise ValueError("Reinspect the required output instead of assuming a retained return value.")
    for key in retained:
        pos = positions[key]
        check = context.services["_state_checks"].get(key)
        if check is not None:
            digest = evidence["observed_states"].get(pos)
            if not digest:
                raise ValueError("Missing prior state digest for " + key)
            if hasattr(check, "capture"):
                check.baseline = evidence["measurements"].get(pos)
            check.require("observed", digest)
    return {
        "parent": parent, "prior_execution_id": evidence["prior_execution_id"],
        "prior_state": evidence["prior_state"], "first": first, "retained": retained,
        "positions": [(positions[k], new_positions[k], fingerprint(tasks.nodes[k])) for k in retained],
        "inspections": {q for k in retained for q in result["steps"][k]["inspections"]},
        "state": {k: evidence["observed_states"][positions[k]] for k in retained
                  if positions[k] in evidence["observed_states"]},
        "original": evidence["original_state"], "targets": targets,
    }
