"""Review inferred call boundaries before code is drafted.

Rules operate only on local hypotheses. There is no access to project APIs,
evaluation fixtures, test results or application state.
"""
from __future__ import annotations

import ast
import re

from tech_connector.services.prompt.behavior_contract_checks import input_shapes


_ORDERED = re.compile(
    r"\b(?:def\s+\w+\s*\(|\w+\([^)]*,[^)]*\)|(?:signature|positional|argument\s+order|"
    r"parameters?|arguments?|inputs?\s+(?:are|in\s+order)|in\s+this\s+order)\b)", re.I)
_CONFIGURED = re.compile(
    r"\b(?:config\w*|configurable|custom\w*|input|adjustable|editable|expose\w*|"
    r"default\w*|dynamic\w*|parameter\w*|variable|provided|specified by)\b", re.I)
_STEP = re.compile(r"^(?:dt|delta_?(?:t|time|seconds?)|time_step|step_seconds?|elapsed_?(?:seconds?|time)?)$")
_PRIOR = re.compile(r"^(?:prior|previous|prev|current|old|initial|original|starting|base)_")
_NUMBERS = "zero one two three four five six seven eight nine ten eleven twelve".split()


def _fixed(request, name, values):
    """Require a stated magnitude, evidence of its role and unanimous examples."""
    if (len(values) < 3 or not all(type(x) in (int, float) for x in values)
            or len(set(values)) != 1 or values[0] in (0, 1) or _CONFIGURED.search(request)
            or _STEP.match(name) or _PRIOR.match(name)):
        return False
    tokens = set(name.split("_"))
    role = tokens.intersection({"rate", "limit", "max", "maximum", "min", "minimum", "count",
                                "speed", "factor", "multiplier", "threshold", "size", "length", "per"})
    if not role:
        return False
    for match in re.finditer(r"(?<![\w.])-?\d+(?:\.\d+)?\b|\b[a-z]+\b", request.lower()):
        word = match[0]
        if word.isalpha() and word not in _NUMBERS:
            continue
        if (_NUMBERS.index(word) if word.isalpha() else float(word)) != values[0]:
            continue
        surrounding = request.lower()[max(0, match.start()-20):match.end()+25]
        related = {w.rstrip("s") for w in re.findall(r"[a-z]+", surrounding)}
        if (any(w.rstrip("s") in related for w in tokens - {"per", "min", "max", "count", "size", "length"})
                or ("rate" in tokens and re.match(r"\s+per\b", request[match.end():], re.I))):
            return True
    return False


def prepare_interface(request, proposal):
    """Apply a stable convention to inferred arguments, never to user code.

    Operates before generation. Every hypothesis keeps the same named values.
    An explicit calling convention, uncertain types, or a non-scalar contract
    with no examples is left alone.
    """
    names = proposal["inputs"]
    shapes = input_shapes(proposal)
    if (len(names) < 2 or len(shapes) != len(names) or _ORDERED.search(request)
            or any(re.search(r"\b" + re.escape(n) + r"\b", request, re.I) for n in names if "_" in n)):
        return proposal
    tests = proposal["checks"]
    fixed = {}

    def role(i):
        name = names[i]
        if shapes[name] == "boolean":
            return 3 if _PRIOR.match(name) else 4
        if _STEP.match(name) and (not name.startswith("elapsed") or re.search(r"\b(?:per|tick|rate|update)\b", request, re.I)):
            return 2
        if shapes[name] == "list" and shapes[names[0]] == "list":
            return 0
        return 0 if _PRIOR.match(name) and shapes[name] == "number" else 1

    for i, name in enumerate(names):
        values = [t["args"][i] for t in tests]
        if _fixed(request, name, values):
            fixed[name] = values[0]
    indices = sorted((i for i, name in enumerate(names) if name not in fixed), key=role)
    if not indices or indices == list(range(len(names))):
        return proposal
    checks = [{**t, "args": [t["args"][i] for i in indices]} for t in tests]
    return {**proposal, "inputs": [names[i] for i in indices], "checks": checks,
            "assumptions": {"inferred_order": names, "fixed": fixed}}


def possible_input_mutation(fn, parameters):
    """Track direct aliases and distinguish an unconditional shallow copy.

    Only a fresh top-level container can discharge a warning. A conditional
    copy might never run. Nested elements may still belong to the caller.
    """
    aliases = {p: p for p in parameters}
    copies = {}
    assigned = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    mutators = {"sort", "reverse", "append", "insert", "remove", "pop", "clear",
                "extend", "update", "setdefault", "add", "discard", "popitem"}

    def origin(node):
        if isinstance(node, ast.Name):
            return aliases.get(node.id)
        if isinstance(node, ast.Subscript):
            if isinstance(node.value, ast.Name):
                return copies.get(node.value.id) or aliases.get(node.value.id)
            return origin(node.value)
        return None

    for stmt in fn.body:
        # A simple rebind inside an if/loop may run on any path.
        if isinstance(stmt, (ast.If, ast.For, ast.While, ast.Try, ast.Match)):
            for child in ast.walk(stmt):
                if isinstance(child, ast.Assign) and (src := origin(child.value)):
                    for target in child.targets:
                        if isinstance(target, ast.Name):
                            aliases[target.id] = src
        for node in ast.walk(stmt):
            if isinstance(node, ast.Subscript) and isinstance(node.ctx, (ast.Store, ast.Del)):
                if src := origin(node.value):
                    return src
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in mutators and (src := origin(node.func.value))):
                return src
        if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
            continue
        target, expr = stmt.targets[0].id, stmt.value
        if isinstance(expr, ast.Name) and expr.id in copies and expr.id not in aliases:
            copies[target] = copies[expr.id]
            aliases.pop(target, None)
        elif isinstance(expr, ast.Call) and not expr.keywords and (
                isinstance(expr.func, ast.Name) and expr.func.id in {"list", "dict", "set", "sorted"}
                and expr.func.id not in parameters and expr.func.id not in assigned and len(expr.args) == 1):
            if src := origin(expr.args[0]):
                copies[target] = src
                aliases.pop(target, None)
        elif src := origin(expr):
            aliases[target] = src
            copies.pop(target, None)
    return None


def boundary_risks(request, draft, proposal):
    """Identify concrete dimensional and structural discrepancies for review."""
    fn = ast.parse(draft["source"]).body[-1]
    nodes = list(ast.walk(fn))
    params = set(draft["parameters"])
    issues = []
    if proposal:
        for name in proposal.get("assumptions", {}).get("fixed", {}):
            if name in params:
                issues.append(f"Check the stated constant {name} before making it a required input.")
    if (re.search(r"\b(?:timer|clock|stopwatch)\b", request, re.I)
            and not any(_STEP.match(p) or p.startswith(("delta_", "elapsed_", "tick_", "frame_"))
                        for p in params)
            and not re.search(r"\b(?:per tick|per frame|fixed step|increment by)\b", request, re.I)):
        for n in nodes:
            if (isinstance(n, (ast.BinOp, ast.AugAssign)) and isinstance(n.op, (ast.Add, ast.Sub))
                    and isinstance(n.right if isinstance(n, ast.BinOp) else n.value, ast.Constant)):
                issues.append("A running clock changes by a constant per call. Check whether elapsed time is missing.")
                break
    if (re.search(r"\b(?:each|per|every|for)\s+(?:full|complete|completed|whole)\b", request, re.I)
            and not any((isinstance(n, ast.Call) and ast.unparse(n.func) in
                         {"int", "divmod", "math.floor", "math.trunc", "floor", "range"})
                        or isinstance(n, (ast.FloorDiv, ast.Mod)) for n in nodes)):
        issues.append("Check fractional inputs against the whole-unit rule before applying the rate.")
    sequences = {k for k, v in input_shapes(proposal).items() if v == "list"} if proposal else set()
    for stmt in fn.body:
        if not isinstance(stmt, ast.Assign) or not isinstance(stmt.targets[0], ast.Name):
            continue
        value = stmt.value
        if (isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "list"
                and len(value.args) == 1 and isinstance(value.args[0], ast.Name) and value.args[0].id in sequences):
            sequences.add(stmt.targets[0].id)
    for loop in (n for n in nodes if isinstance(n, ast.For) and isinstance(n.target, ast.Name)):
        seq = loop.iter
        if (isinstance(seq, ast.Call) and isinstance(seq.func, ast.Name) and seq.func.id == "range"
                and len(seq.args) == 1 and isinstance(seq.args[0], ast.Constant)
                and any(isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
                        and n.value.id in sequences and isinstance(n.slice, ast.Name)
                        and n.slice.id == loop.target.id for n in ast.walk(loop))
                and not any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                            and n.func.id == "len" for n in nodes)):
            issues.append("Fixed loop bound indexes a variable-length collection. Check empty or partial input.")
            break
    return issues


def draft_diagnostics(result):
    """Expose why a local draft is unverified, without claiming a host run."""
    selected = result.get("selected_attempt")
    attempts = result["attempts"]
    chosen = attempts[selected - 1] if selected else {}
    review = chosen.get("review", {})
    checks = review.get("checks", {})
    limitations = []
    if not chosen:
        limitations.append("no_usable_draft")
    if result.get("contract_error"):
        limitations.append("contract_unavailable")
    if chosen.get("contract_id") == "unmatched":
        limitations.append("interface_mismatch")
    if chosen.get("risks"):
        limitations.append("static_findings")
    if checks.get("runtime_errors"):
        limitations.append("runtime_errors")
    if review.get("conflicting_predictions"):
        limitations.append("conflicting_predictions")
    elif checks.get("failed"):
        limitations.append("behavior_disagreement")
    if review.get("unassessed_clauses"):
        limitations.append("unassessed_clauses")
    if checks.get("one_sided_inputs"):
        limitations.append("untested_decision")
    if checks.get("unvaried_inputs"):
        limitations.append("unvaried_inputs")
    if checks.get("unknown"):
        limitations.append("partial_observation")
    if review.get("probe") in {"unsupported", "no_examples"}:
        limitations.append(review["probe"])
    if review.get("status") in {"unavailable", "out_of_budget"}:
        limitations.append("review_unavailable")
    if review.get("issues"):
        limitations.append("review_findings")
    if any(row.get("duplicate") for row in attempts):
        limitations.append("repeated_attempt")
    return {
        "scope": "offline_behavior_draft",
        "limitations": limitations,
        "inferred_inputs": list(result.get("parameters", [])),
        "review_findings": result.get("review_flags", []),
        "check_reason": checks.get("reason") or review.get("detail"),
        "hypotheses": {"total": checks.get("total", 0), "consistent": len(checks.get("passed", ())),
                       "disputed": len(checks.get("failed", ())), "unknown": len(checks.get("unknown", ()))},
        "last_error": attempts[-1].get("error") if attempts and not attempts[-1].get("review") else None,
        "needs_independent_verification": True,
    }
