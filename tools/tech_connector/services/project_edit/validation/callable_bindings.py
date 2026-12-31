"""Preserve the call contract of focused edits without importing proposed source."""
from __future__ import annotations

import ast
from typing import NamedTuple


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


class _Binding(NamedTuple):
    kind: type
    positional: tuple[str, ...]
    positional_only: int
    required: int
    varargs: bool
    keywords: bool
    named: frozenset[str]
    mandatory_named: frozenset[str]


def _call_shape(fn):
    """Ignore annotations. Bind positional, keyword and optional arguments as Python does."""
    args = fn.args
    positional = [*args.posonlyargs, *args.args]
    mandatory = len(positional) - len(args.defaults)
    return _Binding(
        type(fn), tuple(a.arg for a in positional), len(args.posonlyargs), mandatory,
        args.vararg is not None, args.kwarg is not None,
        frozenset(a.arg for a in args.kwonlyargs),
        frozenset(a.arg for a, value in zip(args.kwonlyargs, args.kw_defaults) if value is None),
    )


def _compatible(before: _Binding, after: _Binding):
    return (
        after.kind is before.kind
        and after.positional[:len(before.positional)] == before.positional
        and after.positional_only <= before.positional_only
        and after.required <= before.required
        and (not before.varargs or (after.varargs and after.positional == before.positional))
        and (not before.keywords or after.keywords)
        and before.named <= after.named and after.mandatory_named <= before.mandatory_named
    )


def approved_interfaces(plan, root, owner):
    """Only a declaration contract on the approved file and symbol can replace its binding."""
    found = {}
    for chunk in (plan or {}).get("chunks") or ():
        if not isinstance(chunk, dict) or chunk.get("is_test"):
            continue
        path = chunk.get("path") or chunk.get("file")
        if not path:
            continue
        try:
            if (root / path).resolve() != owner:
                continue
        except (TypeError, OSError, RuntimeError, ValueError):
            continue
        contract = chunk.get("declaration_contract") or {}
        if not isinstance(contract, dict):
            continue
        name = contract.get("owner") or chunk.get("owner")
        if not name or (chunk.get("owner") and chunk["owner"] != name):
            continue
        for signature in contract.get("callable_signatures") or ():
            try:
                head = signature.strip().rstrip(":")
                node, = ast.parse(head + ":\n    pass").body
            except (AttributeError, SyntaxError, ValueError, RecursionError):
                continue
            if isinstance(node, _FUNCTIONS) and node.name == name:
                found.setdefault(node.name, []).append(head)
    return found


def binding_gap(original, candidate, approved):
    """Return actionable evidence on an incompatible replacement, allowing optional extensions."""
    previous = {fn.name: fn for fn in ast.parse(original).body if isinstance(fn, _FUNCTIONS)}
    for fn in ast.parse(candidate).body:
        if not isinstance(fn, _FUNCTIONS) or fn.name not in previous:
            continue
        old = previous[fn.name]
        shape = _call_shape(fn)
        if _compatible(_call_shape(old), shape):
            continue
        contracts = approved.get(fn.name, ())
        if any(_call_shape(ast.parse(head + ":\n    pass").body[0]) == shape for head in contracts):
            continue
        prefix = "async " if isinstance(old, ast.AsyncFunctionDef) else ""
        required = " or ".join(contracts) or f"{prefix}def {old.name}({ast.unparse(old.args)})"
        return (f"The edit changes how callers bind arguments to {fn.name}. "
                f"Keep the approved interface {required}. Restore argument names, order, "
                "keyword access and optional parameters, and implement the behavior using that interface.")
    return ""
