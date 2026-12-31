"""Compare literal observations against grounded source and requirement citations."""
from __future__ import annotations

import ast
import json

from tech_connector.services.project_edit.proof.example_values import (
    read_example_value as _probe_value,
)


def _cites_statement(implementation, citation):
    """Accept equivalent wrapped Python, never a comment or text inside a string."""
    import textwrap

    citation = textwrap.dedent(citation).strip()
    try:
        code = ast.parse(implementation)
    except (SyntaxError, ValueError, RecursionError):
        return False
    try:
        fragment = ast.parse(citation).body
    except (SyntaxError, ValueError, RecursionError):
        fragment = []  # e.g. the cited line opens a conditional suite
    target = ast.dump(fragment[0]) if len(fragment) == 1 else None
    lines = implementation.splitlines()
    for node in ast.walk(code):
        if (not isinstance(node, ast.stmt)
                or isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
            continue
        if lines[node.lineno-1].strip() == citation or (target and ast.dump(node) == target):
            return True
    return False


def _focused_dispute(reply, implementation, request):
    """Treat a reviewer as a source of test ideas, never as an execution oracle."""
    if not isinstance(reply, dict):
        raise ValueError("Missing focused review")
    keys = ("clause", "statement", "example", "expected", "observed")
    if (reply.get("status") not in ("disputed", "no_counterexample") or
            not all(isinstance(reply.get(k), str) and 0 < len(reply[k].strip())
                    <= (max(360,len(request)) if k=="clause" else 360) for k in keys)):
        raise ValueError("Incomplete focused review")
    def normal(text):
        return " ".join(text.split())
    # A citation must refer to a real requirement and to the proposed source.
    # Do not feed uncited guesses or a proposed patch back into the edit loop.
    if (normal(reply["clause"]) not in normal(request)
            or not _cites_statement(implementation, reply["statement"])
            or (normal(reply["expected"]) == normal(reply["observed"])) !=
               (reply["status"] == "no_counterexample")):
        raise ValueError("Unsubstantiated focused review")
    if reply["status"] == "no_counterexample":
        return ""
    return ("Potential behavioral counterexample, not a test result. Trace it against the original task. "
            "Repair the general invariant if confirmed, never special-case the data. "
            + json.dumps({key: reply[key] for key in keys}, ensure_ascii=False))


def _literal_probe_results(request, implementation, probes, target=None, *, access_errors=None, unavailable=None):
    """Only trace exact, independently proposed inputs for the edited function."""
    from tech_connector.services.prompt.literal_function_probe import RepeatedLoopState, TraceUnavailable, observe_literal_calls
    # Preserve all measured examples when the reviewer requests another
    # clause. Each call has its own isolated interpreter.
    if not probes:
        return None
    try:
        examples = []
        for probe in probes:
            if not probe["clause"].strip() or probe["clause"].strip() not in request:
                return None
            _probe_value(probe["expected"])
            examples.append(probe["example"])
        rows = observe_literal_calls(implementation, target, examples, check_types=True, request=request)
        for row in rows:
            _probe_value(row.observed)
        return rows
    except TraceUnavailable as exc:
        if unavailable is not None:
            unavailable.append(str(exc))
        return None
    except RepeatedLoopState as exc:
        if access_errors is not None:
            access_errors.append(exc)
        return None
    except (KeyError, IndexError) as exc:
        line = getattr(exc, "probe_line", None)
        if access_errors is not None and line:
            access_errors.append(
                f"The literal trace raised {type(exc).__name__} on line {line} before returning. "
                f"Check this statement: {implementation.splitlines()[line - 1].strip()[:200]}. "
                "Check every access against the declared input contract. All call arguments, "
                "including fallback expressions, are evaluated before the call. Derive defaults "
                "from the available inputs. Never assume additional fields. Recheck ordering, "
                "state transitions and boundaries against the entire request. Do not hide errors.")
        return None
    except (ArithmeticError, LookupError, ValueError, AttributeError, TypeError, SyntaxError, RecursionError) as exc:
        if unavailable is not None:
            unavailable.append(f"{type(exc).__name__}: {str(exc)[:160]}")
        return None


def _literal_finding(request, implementation, probes, rows):
    lines = implementation.splitlines()
    findings = []
    for probe, row in zip(probes, rows):
        if _probe_value(row.observed) != _probe_value(probe["expected"]):
            findings.append(_focused_dispute(
                dict(probe, status="disputed", statement=lines[row.line - 1].strip(), observed=row.observed),
                implementation, request))
    return "\n".join(findings)


def _verified_literal_probes(request, implementation, probes, target=None):
    if len(probes) != 2:
        return False
    rows = _literal_probe_results(request, implementation, probes, target)
    return bool(rows and not _literal_finding(request, implementation, probes, rows))


def _restored_conditions(request, before, after, probes, target):
    """Credit a repair only for the same inputs on both revisions, with no lost passes."""
    if not before or not target or not probes:
        return set()
    old = _literal_probe_results(request, before, probes, target)
    new = _literal_probe_results(request, after, probes, target)
    if not old or not new:
        return set()
    restored = set()
    for probe, prior, current in zip(probes, old, new):
        if prior.arguments != current.arguments:
            return set()
        expected = _probe_value(probe["expected"])
        passed = _probe_value(prior.observed) == expected
        if _probe_value(current.observed) == expected:
            if not passed:
                restored.add(probe["clause"])
        elif passed:
            return set()
    return restored


def _review_source_lines(implementation):
    """Only executable source lines may support a review finding."""
    lines = implementation.splitlines()
    executable = sorted({n.lineno for n in ast.walk(ast.parse(implementation))
                         if isinstance(n, ast.stmt) and not isinstance(n, (
                             ast.FunctionDef, ast.AsyncFunctionDef, ast.Import, ast.ImportFrom, ast.ClassDef))
                         and not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))})
    return lines, executable


def _indexed_probe_inputs(trace_input):
    """Expose positions in small, bound sequence arguments without inferring an outcome."""
    sequences = [(i, arg) for i, arg in enumerate(ast.literal_eval(trace_input))
                 if type(arg) in (list, tuple)]
    # This is optional context. Larger inputs keep their full original call.
    if not 1 < sum(len(seq) for _, seq in sequences) <= 12:
        return {}
    return {
        f"arg{i}[{j}]": {"value": repr(item), "index": j,
                         "prefix_count_including_current": j + 1,
                         "remaining_count": len(seq) - j - 1}
        for i, seq in sequences for j, item in enumerate(seq)
    }


def _prediction_value(value, example):
    """Accept an optional exact input echo, never a prediction for a different call."""
    if isinstance(value, str) and len(value) <= 360:
        text = value.strip()
        call = example.strip()
        if call and text.startswith(call):
            suffix = text[len(call):].lstrip()
            if suffix.startswith("->"):
                return _probe_value(suffix[2:].strip())
    return _probe_value(value)


def _resolve_trace_disputes(initial, rows, reference, alternative):
    """Only corroborate a third outcome on identical inputs with two independent traces."""
    if not alternative or not (len(initial) == len(rows) == len(reference) == len(alternative)):
        return {}
    confirmed = {}
    for i, (sample, actual, first, second) in enumerate(zip(initial, rows, reference, alternative)):
        if not (first.arguments == second.arguments == actual.arguments):
            return {}
        expected, value, a, b = map(_probe_value, (
            sample["expected"], actual.observed, first.observed, second.observed))
        if expected == value and b != value:
            return {}
        if a == b and a not in (expected, value):
            confirmed[i] = first.observed
    return confirmed


def _calculation_key(function):
    body = list(function.body)
    if ast.get_docstring(function, clean=False) is not None:
        body = body[1:]
    # Mere changes of local names, type annotations or formatting are not
    # independent algorithms. Never resolve a name or load a module here.
    ids = {arg.arg: str(i) for i, arg in enumerate(
        function.args.posonlyargs + function.args.args)}
    local = {n.id for n in ast.walk(function) if isinstance(n, ast.Name)
             and isinstance(n.ctx, ast.Store)}
    class Normalize(ast.NodeTransformer):
        def visit_Name(self, node):
            if node.id in ids or node.id in local:
                node.id = ids.setdefault(node.id, str(len(ids)))
            return node
        def visit_AnnAssign(self, node):
            return self.visit(ast.Assign(targets=[node.target], value=node.value))
    return ast.dump(Normalize().visit(ast.Module(body=body, type_ignores=[])))
