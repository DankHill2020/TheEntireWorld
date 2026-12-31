"""Bounded repair of conditional expressions by recombining typed subexpressions.

Only inputs, request literals, and proposed operations are eligible. Never add
a lookup table of examples or substitute a model's own answers for a test.
"""
from __future__ import annotations

import ast
import itertools
import re
import time
from functools import lru_cache


def compose_transition(request, samples, proposals, *, deadline=None):
    from .behavior_probe_service import _parse, _bounded, _compute, _equal, evaluate_transition
    if len(samples) < 4 or len(samples[0][0]) > 10:
        return None
    deadline = deadline or time.monotonic() + 1.5
    names = tuple(sorted(samples[0][0]))
    bools = [k for k in names if all(type(row[k]) is bool for row, _ in samples)]
    numbers = [k for k in names if all(type(row[k]) in (int,float) for row, _ in samples)]
    literals = list(dict.fromkeys(["0", "1", "-1"] + re.findall(
        r"(?<![\w.])-?\d{1,9}(?:\.\d{1,8})?(?!\w)", request)))[:10]
    from tech_connector.services.prompt.plan_completion_service import numeric_evidence
    numeric, _ = numeric_evidence({"request":request})
    for hour, suffix in re.findall(r"\b(1[0-2]|0?[1-9])\s*([ap])\.?m\b", request.lower()):
        numeric.add(str(int(hour) % 12 + (12 if suffix == "p" else 0)))
    literals = list(dict.fromkeys(literals + sorted(v for v in numeric if re.fullmatch(
        r"-?\d{1,9}(?:\.\d{1,8})?", v))))[:12]
    parts = dict.fromkeys([*names, *literals, "True", "False"])
    comparisons = []
    operators = set()
    for source in proposals:
        try:
            tree = _parse(source, names)
        except (SyntaxError, ValueError, TypeError, RecursionError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare) and len(node.ops) == 1:
                comparisons.append(node)
            if isinstance(node, ast.BinOp):
                operators.add(type(node.op))
            if isinstance(node, ast.expr) and not isinstance(node, (ast.List, ast.Tuple)):
                parts[ast.unparse(node)] = None
    # Use a bounded screen to select candidates. Final acceptance below always
    # evaluates the whole batch, including cases not used during the search.
    screen = samples[:64]
    options = list(parts)[:128]
    guards = list(bools)
    for a in numbers:
        for b in [*literals, *numbers]:
            if a == b:
                continue
            guards.extend([f"{a} < {b}", f"{a} <= {b}", f"{a} == {b}"])
            if b in numbers:
                options.extend([f"{a} - {b}", f"{a} + {b}", f"min({a}, {b})", f"max({a}, {b})",
                                f"{a} * {b}", f"{a} % {b}", f"{a} / {b}"])
            else:
                options.extend([f"{a} + {b}", f"{a} - {b}", f"{a} * {b}", f"{a} / {b}"])
    for a, b in itertools.combinations(numbers, 2):
        guards.extend([f"abs({a}) < abs({b})", f"abs({a}) <= abs({b})"])
    for a, b in itertools.combinations(bools, 2):
        guards.extend([f"{a} and {b}", f"{a} or {b}", f"{a} != {b}"])
    # Recover guards that lost a transformation of a raw value. Reuse
    # operations seen in actual proposals, never fit a threshold to examples.
    for test in comparisons[:5]:
        if not isinstance(test.left, ast.Name) or test.left.id not in numbers:
            continue
        for other in numbers:
            if other == test.left.id:
                continue
            for op in sorted(operators, key=lambda cls: cls.__name__):
                if op not in (ast.Mod, ast.Sub, ast.Add, ast.Mult, ast.Div, ast.FloorDiv):
                    continue
                lhs = ast.BinOp(test.left, op(), ast.Name(other, ast.Load()))
                guards.append(ast.unparse(ast.Compare(lhs, test.ops, test.comparators)))
    # Preserve promising intermediate values from the proposal and try caps.
    for part in list(parts)[len(names)+len(literals)+2:][:18]:
        for limit in [*numbers, *literals]:
            options.extend([f"min({part}, {limit})", f"max({part}, {limit})",
                            f"({part}) + {limit}", f"({part}) * {limit}"])
    factors = [s for s in literals if s not in ("-1","0","1")]
    for a in numbers:
        for v in factors:
            options.extend([f"{v} - {a}", f"({v} - {a}) / {v}", f"({a} - {v}) / {v}"])
            for b in numbers:
                options.extend([f"min({a}, {v} - {b})", f"max({a}, {v} - {b})"])
            for k in factors:
                options.extend([f"{a} * {v} + {k}", f"({k} - {a}) / {v}"])
    columns = {}
    expired = object()

    def column(code):
        if code not in columns:
            if time.monotonic() >= deadline:
                raise TimeoutError
            try:
                node = _parse(code, names)
            except (ValueError, SyntaxError, RecursionError):
                return []
            values = []
            for row, _ in screen:
                try:
                    values.append(_bounded(_compute(node, row)))
                except (TypeError, ValueError, ArithmeticError, IndexError, RecursionError):
                    values.append(expired)
            columns[code] = values
        return columns[code]

    def matches(expression, examples):
        try:
            return all(_equal(evaluate_transition(expression, inputs), expected) for inputs, expected in examples)
        except (ArithmeticError, TypeError, ValueError, IndexError, SyntaxError, RecursionError):
            return False

    def synthesize(expected, previous=()):
        full = (1 << len(screen))-1
        leaves, tests = {}, {}
        boolean = all(type(v) is bool for v in expected)
        derived = []
        # Downstream outputs can reference earlier amounts from the same
        # snapshot. Try both signs and limits without fitting any new constants.
        if previous:
            for a in numbers:
                for sign in ("-", "+"):
                    residual = f" {sign} ".join([a, *(f"({v})" for v in previous)])
                    derived.append(residual)
                    if len(previous) == 1:
                        for b in numbers:
                            for scale in ["1", *factors]:
                                derived.extend([f"min({residual}, {b} * {scale})",
                                                f"max({residual}, {b} * {scale})"])
        for code in sorted(dict.fromkeys([*options, *guards, *derived]), key=len):
            values = column(code)
            if not values:
                continue
            if all(type(x) is bool for x in values):
                mask = sum(1 << i for i,x in enumerate(values) if x)
                if mask not in (0, full):
                    tests.setdefault(mask, code)
                if not boolean:
                    continue
            elif boolean:
                continue
            mask = sum(1 << i for i,(x,y) in enumerate(zip(values, expected)) if _equal(x,y))
            if mask:
                leaves.setdefault(mask, code)
        if not leaves:
            return None
        if full in leaves:
            return leaves[full]
        # Precompute a short list of promising splits. Prefer reusable predicates
        # over deeper trees that distinguish individual samples.
        values = sorted(leaves.items(), key=lambda item:(-item[0].bit_count(),len(item[1])))[:64]
        def coverage(bits):
            return max((bits & mask).bit_count() for mask,_ in values)
        @lru_cache(maxsize=512)
        def solve(bits, depth):
            if time.monotonic() >= deadline:
                raise TimeoutError
            direct = [s for m,s in values if m & bits == bits]
            if direct:
                return min(direct, key=len)
            if not depth:
                return None
            splits = []
            for mask, test in tests.items():
                left = bits & mask
                right = bits ^ left
                if left and right:
                    splits.append((-(coverage(left)+coverage(right)),len(test),test,left,right))
            best = None
            for _,_,test,left,right in sorted(splits)[:10]:
                x = solve(left,depth-1)
                if not x:
                    continue
                y = solve(right,depth-1)
                if y:
                    rule = f"(({x}) if ({test}) else ({y}))"
                    if best is None or len(rule)<len(best):
                        best = rule
            return best
        for depth in (1,2,3):
            rule = solve(full, depth)
            if rule:
                return rule
        return None

    for _ in range(4):
        if time.monotonic() >= deadline:
            return None
        columns.clear()
        targets = [expected for _,expected in screen]
        try:
            if all(type(x) in (tuple,list) for x in targets) and len(set(map(len,targets))) == 1:
                if not 1 <= len(targets[0]) <= 5:
                    return None
                exprs = []
                for col in zip(*targets):
                    result = synthesize(col, exprs)
                    if not result:
                        break
                    exprs.append(result)
                candidate = ("[" + ", ".join(exprs) + "]") if len(exprs) == len(targets[0]) else None
            else:
                candidate = synthesize(targets)
            if not candidate:
                return None
            candidate = ast.unparse(_parse(candidate, names))
            if matches(candidate,samples):
                return candidate
            screen += list(itertools.islice((row for row in samples if not matches(candidate,[row])), 12))
        except (TimeoutError, SyntaxError, ValueError, RecursionError):
            return None
    return None
