"""Trace small, pure Python edits on literal data without loading candidate code.

This is a bounded subset for focused previews. Unsupported syntax, side effects,
and ambiguous inputs are reasons to require a separate review. A local pure
helper can be interpreted as syntax. No proposed Python callable is run.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from time import thread_time

from .behavior_probe_service import _BINARY, _COMPARE, _UNARY, _TEXT_METHODS, _bounded

_BUILTINS = {fn.__name__: fn for fn in (
    abs, min, max, round, len, sum, sorted, bool, int, float, all, any, list, tuple, dict, repr, range)}
_TYPES = {kind.__name__: kind for kind in (int, bool, float, str, list, tuple, dict, set)}
_VIEWS = {"items": dict.items, "keys": dict.keys, "values": dict.values}
_REGEX_CALLS = {"sub":re.sub, "split":re.split}
_TEXT = {**_TEXT_METHODS, "replace":str.replace, "isascii":str.isascii, "lstrip":str.lstrip,
         "rstrip":str.rstrip, "partition":str.partition, "rpartition":str.rpartition,
         "find":str.find, "rfind":str.rfind}
_METHODS = {"append", "extend", "setdefault", "add", "discard", "sort", "get", "pop", "copy", "index", *_VIEWS, *_TEXT}


def reference_calculation_guidance():
    """Describe the operations supported by the local tracer."""
    return (" Omit comments and docstrings. Use simple assignments, if, for, return. "
            f"Prefer these built-ins: {', '.join(sorted(_BUILTINS))}. "
            f"Allowed container method names: {', '.join(sorted(_METHODS))}.")


_SET_OPS = {ast.BitAnd: set.intersection, ast.BitOr: set.union,
            ast.Sub: set.difference, ast.BitXor: set.symmetric_difference}
_ERRORS = {"ValueError", "KeyError", "TypeError", "IndexError", "RuntimeError"}
_ALLOWED = (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Return, ast.Break, ast.Continue, ast.For, ast.Pass,
            ast.While, ast.If, ast.Expr, ast.Slice,
            ast.Name, ast.Load, ast.Store, ast.Call, ast.Attribute, ast.Constant, ast.Raise,
            ast.IfExp, ast.Compare, ast.UnaryOp, ast.BinOp, ast.BoolOp, ast.And, ast.Or,
            ast.Tuple, ast.List, ast.Dict, ast.Subscript, ast.ListComp, ast.DictComp,
            ast.GeneratorExp, ast.SetComp, ast.comprehension,
            ast.JoinedStr, ast.FormattedValue, ast.Is, ast.IsNot, *_BINARY, *_SET_OPS, *_COMPARE, *_UNARY)


@dataclass(frozen=True)
class LiteralObservation:
    arguments: str
    observed: str
    line: int


class RepeatedLoopState(ValueError):
    """The deterministic interpreter returned to the same live loop state."""

    def __init__(self, node):
        super().__init__(f"The loop at line {node.lineno} repeats the same state while its condition "
                         f"remains true ({ast.unparse(node.test)}). It cannot terminate. "
                         "Ensure each iteration makes progress and enforce the stated error behavior.")
        self.line = node.lineno
        self.statement = node


def _scalar_loop_writes(node):
    # Observe only loops whose entire mutable state consists of direct name
    # assignments. Reject calls, subscript writes, iterators and in-place
    # mutations unless we know they cannot advance hidden state.
    writes = set()
    for child in ast.walk(node):
        if isinstance(child, (ast.Delete, ast.For, ast.comprehension, ast.FunctionDef, ast.NamedExpr)):
            return None
        if isinstance(child, ast.Call) and not (
                isinstance(child.func, ast.Attribute) and child.func.attr == "get"):
            return None
        if isinstance(getattr(child, "ctx", None), ast.Store):
            if not isinstance(child, ast.Name):
                return None
            writes.add(child.id)
    return tuple(sorted(writes))


def _container_checkpoint(state, local, iterating):
    """Exact values, alias relationships, ownership and dictionary insertion order.

    Only for pure literal traces. Mutable sets, helpers and unobservable state disable
    the shortcut. Preserve the ordinary interpreter and its resource accounting.
    """
    aliases = {}

    def freeze(value):
        kind = type(value)
        if kind in (bool, int, float, str, type(None), range):
            return kind, repr(value)
        if kind is set and id(value) not in local:
            # Read-only call arguments stay alive for the entire trace.
            # Their identity is stable and mutation requires local ownership.
            return kind, id(value), id(value) in iterating
        if kind not in (tuple, list, dict):
            raise TypeError
        identity = id(value)
        if identity in aliases:
            return "ref", aliases[identity]
        aliases[identity] = len(aliases)
        items = (tuple((freeze(k),freeze(v)) for k,v in value.items()) if kind is dict
                 else tuple(freeze(item) for item in value))
        return kind, identity in local, identity in iterating, items

    try:
        return tuple((k, freeze(v)) for k,v in state.items())
    except (TypeError, RecursionError):
        return None


class DuplicateLiteralInput(ValueError):
    """Two examples bound the same literal values to the same arguments."""


class TraceUnavailable(ValueError):
    """A limitation of the verifier, never evidence that a candidate failed."""


class _TraceWork:
    """Share resource accounting through helper calls, without counting syntax or iterations."""

    def __init__(self):
        self.started = thread_time()
        self.ticks = 0
        self.retained = 0

    def step(self):
        self.ticks += 1
        # Do not charge time spent waiting for other applications or model inference.
        if not self.ticks % 256 and thread_time() - self.started > 2.0:
            raise TraceUnavailable("Local observation exhausted its CPU safety allowance")

    def account(self, value):
        self.retained += value.__sizeof__()
        if self.retained > 32 * 1024 * 1024:
            raise TraceUnavailable("Local observation exhausted its container memory allowance")


def _require(condition, reason="Outside the literal probe subset"):
    if not condition:
        raise TraceUnavailable(reason)


def _check_data(item):
    # Bound expanded size even for shared references. Cycles hit the depth bound.
    remaining = 256

    def check(value, depth):
        nonlocal remaining
        remaining -= 1
        _require(depth <= 8 and remaining >= 0)
        if type(value) is range:
            _require(len(value) <= 128)
        elif type(value) in (list, tuple, dict, set):
            _require(len(value) <= 128)
            for key in value:
                check(key, depth + 1)
                if type(value) is dict:
                    check(value[key], depth + 1)
        elif value is not None:
            _bounded(value)
    check(item, 0)
    return item


def _valid_hint(hint):
    """Recognize built-in annotations structurally, without resolving or evaluating them."""
    if isinstance(hint, ast.Name):
        return hint.id in _TYPES
    if isinstance(hint, ast.Constant):
        return hint.value is None
    if isinstance(hint, ast.BinOp) and isinstance(hint.op, ast.BitOr):
        return (isinstance(hint.left, ast.Name) and _valid_hint(hint.left)
                and isinstance(hint.right, ast.Constant) and hint.right.value is None)
    if isinstance(hint, ast.Subscript) and isinstance(hint.value, ast.Name):
        if hint.value.id not in ("list", "tuple", "dict", "set"):
            return False
        args = hint.slice.elts if isinstance(hint.slice, ast.Tuple) else [hint.slice]
        return bool(args) and all(_valid_hint(arg) for arg in args)
    return False


def _project_sort_value(row, field):
    index, size, sign, comparison, arithmetic = field
    value = row[index]
    if size:
        value = len(value)
    if arithmetic:
        op, column = arithmetic
        second = row[column]
        _require(type(value) in (int,float) and type(second) in (int,float))
        value = _bounded(_BINARY[op](value,second))
    if sign:
        _require(type(value) in (int, float, bool))
        value = _UNARY[sign](value)
    if comparison is not None:
        return (value == comparison[1]) == comparison[0]
    return value


def _sort_projection(call):
    """Decode only structural key selectors. No user lambda ever runs."""
    if not call.keywords:
        return None
    options = {kw.arg: kw.value for kw in call.keywords}
    _require(len(options) == len(call.keywords) and options.keys() <= {"key", "reverse"})
    if "reverse" in options:
        flag = options["reverse"]
        _require(isinstance(flag, ast.Constant) and type(flag.value) is bool)
    # Keep the supported in-place sort contract restricted to explicit
    # projections when keywords are used.
    if "key" not in options:
        _require(isinstance(call.func, ast.Name) and call.func.id == "sorted")
        return None
    key = options["key"]
    _require(isinstance(key, ast.Lambda))
    args = key.args
    _require(len(args.args) == 1 and not (args.posonlyargs or args.defaults or args.kwonlyargs
                                          or args.vararg or args.kwarg))
    compound = isinstance(key.body, ast.Tuple)
    parts = key.body.elts if compound else (key.body,)
    _require(1 <= len(parts) <= 8)
    indices = []
    for part in parts:
        # Signed numeric projections express mixed ordering while retaining
        # Python's stable tie order. Only decode a single sign on a known key.
        sign = None
        if isinstance(part, ast.UnaryOp):
            sign = type(part.op)
            _require(sign in (ast.USub, ast.UAdd))
            part = part.operand
        # Length of a direct field is a structural ordering key. Decode
        # the shape here and never call a function supplied by the source.
        comparison = None
        if isinstance(part, ast.Compare):
            _require(sign is None and len(part.ops) == 1 and isinstance(part.ops[0], (ast.Eq,ast.NotEq))
                     and isinstance(part.comparators[0],ast.Constant))
            comparison = (isinstance(part.ops[0],ast.Eq),part.comparators[0].value)
            part = part.left
        arithmetic = None
        if isinstance(part, ast.BinOp):
            _require(type(part.op) in (ast.Mult,ast.Add,ast.Sub) and comparison is None)
            right = part.right
            _require(isinstance(right,ast.Subscript) and isinstance(right.value,ast.Name)
                     and right.value.id==args.args[0].arg and isinstance(right.slice,ast.Constant)
                     and type(right.slice.value) in (str,int))
            arithmetic = (type(part.op),right.slice.value)
            part = part.left
            if isinstance(part,ast.UnaryOp):
                _require(sign is None and type(part.op) in (ast.USub,ast.UAdd)
                         and arithmetic[0] is ast.Mult)
                sign = type(part.op)
                part = part.operand
        size = isinstance(part, ast.Call)
        if size:
            _require(isinstance(part.func, ast.Name) and part.func.id == "len"
                     and args.args[0].arg != "len" and not part.keywords and len(part.args) == 1)
            part = part.args[0]
        _require(isinstance(part, ast.Subscript) and isinstance(part.value, ast.Name)
                 and part.value.id == args.args[0].arg and isinstance(part.slice, ast.Constant)
                 and type(part.slice.value) in (str, int))
        indices.append((part.slice.value, size, sign, comparison, arithmetic))

    if compound:
        return lambda row: tuple(_project_sort_value(row, field) for field in indices)
    return lambda row: _project_sort_value(row, indices[0])


def _private_allocations(fn):
    """Single-binding containers allocated by this frame, never arguments or aliases."""
    from collections import Counter
    stores = Counter()
    pending = list(fn.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.FunctionDef):
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            stores[node.id] += 1
        pending.extend(ast.iter_child_nodes(node))
    params = {a.arg for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)}
    return {stmt.targets[0].id for stmt in fn.body
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name) and stores[stmt.targets[0].id] == 1
            and stmt.targets[0].id not in params
            and (isinstance(stmt.value, (ast.List, ast.Dict, ast.Set))
                 or isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, ast.Name)
                 and stmt.value.func.id in {"set", "list", "dict","deepcopy"})}


def _local_helpers(fn, nodes, reserved):
    """Validate helper calls and writes against the lexical owner's allocations."""
    helpers, headers = {}, set()
    for child in fn.body:
        if not isinstance(child, ast.FunctionDef):
            continue
        args = child.args
        names = [arg.arg for arg in args.args]
        _require(child.name not in helpers and child.name not in reserved
                 and not child.decorator_list and not getattr(child, "type_params", None)
                 and not (args.posonlyargs or args.defaults or args.kwonlyargs or args.kwarg or args.vararg)
                 and len(set(names)) == len(names) and reserved.isdisjoint(names))
        for hint in [child.returns, *(a.annotation for a in args.args)]:
            _require(hint is None or _valid_hint(hint))
        helpers[child.name] = child
        headers.update([child, args, *args.args])
    if not helpers:
        return {}, headers
    call_names = set()
    for node in nodes:
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in helpers:
            child = helpers[node.func.id]
            _require(not node.keywords and len(node.args) == len(child.args.args))
            call_names.add(node.func)
    for node in nodes:
        if isinstance(node, ast.Name) and node.id in helpers:
            _require(node in call_names)
        if isinstance(node, ast.arg):
            _require(node.arg not in helpers)
        if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
            _require(call_names.isdisjoint(ast.walk(node)))
    outer = _private_allocations(fn)
    for child in helpers.values():
        shadowed = {a.arg for a in child.args.args} | {
            n.id for n in ast.walk(child) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        private = _private_allocations(child) | (outer - shadowed)
        # Short-circuit predicates already have isolated generator scope.
        # Permit only pure comparisons with a single local iteration target.
        predicates = {c.args[0].generators[0] for c in ast.walk(child)
                      if isinstance(c,ast.Call) and isinstance(c.func,ast.Name)
                      and c.func.id in ("all","any") and len(c.args)==1
                      and isinstance(c.args[0],ast.GeneratorExp)
                      and len(c.args[0].generators)==1 and isinstance(c.args[0].elt,(ast.Compare,ast.BoolOp))
                      and isinstance(c.args[0].generators[0].target,ast.Name)
                      and all(not isinstance(n,ast.Call) or (
                          isinstance(n.func,ast.Attribute) and n.func.attr in _TEXT
                          and not n.args and not n.keywords) for n in ast.walk(c.args[0]))}
        for node in ast.walk(child):
            _require(not isinstance(node, (ast.Delete, ast.Lambda, ast.comprehension)) or node in predicates)
            if isinstance(node, ast.Attribute):
                _require(node.attr in _TEXT or node.attr in _VIEWS or node.attr == "get" or (node.attr in _METHODS
                         and isinstance(node.value, ast.Name) and node.value.id in private))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                _require(node.func.id not in {'iter', 'next'})
            if isinstance(node, ast.Subscript) and not isinstance(node.ctx, ast.Load):
                _require(isinstance(node.value, ast.Name) and node.value.id in private)
    return helpers, headers


def _simple_pattern(call):
    """One literal character class, with optional repetition. No groups or backtracking syntax."""
    if not (isinstance(call,ast.Call) and isinstance(call.func,ast.Attribute)
            and isinstance(call.func.value,ast.Name) and call.func.value.id == "re"
            and call.func.attr in _REGEX_CALLS and not call.keywords
            and len(call.args) == (3 if call.func.attr == "sub" else 2)):
        return False
    pattern = call.args[0]
    if not (isinstance(pattern,ast.Constant) and type(pattern.value) is str
            and len(pattern.value) <= 128
            and re.fullmatch(r"\[(?:\\[^\n]|[^\[\]\\\n])+\]\+?",pattern.value)):
        return False
    if call.func.attr == "sub":
        replacement = call.args[1]
        if not (isinstance(replacement,ast.Constant) and type(replacement.value) is str
                and "\\" not in replacement.value and len(replacement.value) <= 32):
            return False
    try:
        re.compile(pattern.value)
    except re.error:
        return False
    return True


def _function(source, target, *, trace_helpers=False):
    module = ast.parse(source).body
    if (module and isinstance(module[0], ast.Expr) and isinstance(module[0].value, ast.Constant)
            and isinstance(module[0].value.value, str)):
        module = module[1:]
    regex = bool(module and isinstance(module[0],ast.Import) and len(module[0].names)==1
                 and module[0].names[0].name=="re" and module[0].names[0].asname is None)
    if regex:
        module = module[1:]
    _require(module and (target or len(module) == 1))
    names = set()
    for fn in module:
        # Never infer the target among siblings or skip code that runs at import.
        _require(isinstance(fn, ast.FunctionDef) and not fn.decorator_list
                 and not getattr(fn, "type_params", None) and fn.name not in names)
        names.add(fn.name)
        args = fn.args
        _require(not (args.defaults or args.vararg or args.kwarg or args.kwonlyargs))
        for hint in [fn.returns, *(a.annotation for a in args.posonlyargs + args.args)]:
            _require(hint is None or _valid_hint(hint))
    fn = next((item for item in module if not target or item.name == target), None)
    _require(fn is not None)
    first = 1 if ast.get_docstring(fn,clean=False) is not None else 0
    copier = first < len(fn.body) and isinstance(fn.body[first],ast.ImportFrom)
    if copier:
        # Model the isolated, unaliased standard library operation on plain
        # bounded literals only. Never import a module from a generated file.
        stmt = fn.body[first]
        _require(not stmt.level and stmt.module == "copy" and len(stmt.names)==1
                 and stmt.names[0].name == "deepcopy" and not stmt.names[0].asname)
        del fn.body[first]
    if first < len(fn.body) and isinstance(fn.body[first],ast.Import):
        imports = fn.body[first].names
        _require(not regex and len(imports)==1 and imports[0].name=="re" and not imports[0].asname)
        regex = True
        del fn.body[first]
    params = [arg.arg for arg in fn.args.posonlyargs + fn.args.args]
    _require(len(set(params)) == len(params))
    nodes = [node for stmt in fn.body for node in ast.walk(stmt)]
    patterns = {node.func for node in nodes if regex and _simple_pattern(node)}
    if regex:
        _require(patterns and "re" not in names and "re" not in params)
        receivers = {func.value for func in patterns}
        _require(all(node in receivers for node in nodes if isinstance(node,ast.Name) and node.id == "re"))
        _require(not any(isinstance(n,ast.arg) and n.arg == "re" for n in nodes))
    # Only admit lambda/keyword syntax as part of a validated sort key,
    # including on branches that the example will never visit.
    selectors = set()
    iterations = {node.iter for node in nodes if isinstance(node, (ast.For, ast.comprehension))}
    eager = {node.args[0] for node in nodes if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Name) and node.func.id in {"sum", "sorted", "list", "tuple", "min", "max"}
             and len(node.args) == 1}
    for call in (node for node in nodes if isinstance(node, ast.Call)):
        if call.keywords:
            _require((isinstance(call.func, ast.Attribute) and call.func.attr == "sort" and not call.args)
                     or (isinstance(call.func, ast.Name) and call.func.id == "sorted" and len(call.args) == 1))
            _sort_projection(call)
            for keyword in call.keywords:
                selectors.update(ast.walk(keyword))
        if isinstance(call.func, ast.Name) and call.func.id in {"enumerate", "reversed"}:
            _require(call in iterations and len(call.args) == 1)
        if isinstance(call.func, ast.Attribute) and call.func.attr in _VIEWS:
            _require((call in iterations or call in eager) and not call.args)
    bound = names | set(params) | {n.id for n in nodes if isinstance(n, ast.Name)
                                   and isinstance(n.ctx, ast.Store)}
    # Check even cold branches. Calls must resolve to known, unshadowed builtins
    # or a collection operation whose receiver we created in this trace.
    intrinsic = _BUILTINS.keys() | _ERRORS | {"set", "iter", "next", "isinstance", "enumerate","reversed"}
    if copier:
        intrinsic = intrinsic | {"deepcopy"}
        _require(not any(isinstance(n,ast.arg) and n.arg=="deepcopy" for n in nodes))
    _require(bound.isdisjoint(_TYPES.keys() | intrinsic))
    helpers, headers = {}, set()
    if trace_helpers:
        helpers, headers = _local_helpers(fn, nodes, _TYPES.keys() | intrinsic | names)
        _require(bound.isdisjoint(helpers))
    for node in nodes:
        if not isinstance(node, _ALLOWED + (ast.Delete, ast.Del)) and node not in selectors and node not in headers:
            raise TraceUnavailable(f"Unsupported {type(node).__name__} at line {getattr(node, 'lineno', '?')}")
    for node in nodes:
        if isinstance(node, ast.Call):
            _require(isinstance(node.func, ast.Name) and (node.func.id in intrinsic or node.func.id in helpers)
                     or node.func in patterns
                     or isinstance(node.func, ast.Attribute) and node.func.attr in _METHODS)
            if isinstance(node.func, ast.Attribute) and node.func.attr == "sort":
                _require(not node.args)
        if isinstance(node, ast.Delete):
            _require(len(node.targets) == 1 and isinstance(node.targets[0], ast.Subscript)
                     and not isinstance(node.targets[0].slice, ast.Slice))
        if isinstance(node, ast.Pass):
            # An explicit no-op conditional is valid. A function or loop
            # placeholder is still outside the supported subset.
            _require(any(isinstance(parent, ast.If) and (node in parent.body or node in parent.orelse)
                         for parent in nodes))
        if isinstance(node, ast.Attribute):
            _require(node in patterns or node.attr in _METHODS)
        if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Subscript):
            _require(isinstance(node.target.value, ast.Name)
                     and not isinstance(node.target.slice, ast.Slice) and type(node.op) in _BINARY)
        if isinstance(node, ast.AnnAssign):
            _require(_valid_hint(node.annotation))
        if isinstance(node, ast.FormattedValue):
            _require(node.format_spec is None and node.conversion in (-1, ord("r"), ord("s")))
        if isinstance(node, ast.GeneratorExp):
            # A default for next() must be a data literal. Other extra
            # arguments can introduce effects between construction and use.
            consumer = next((parent.func for parent in nodes if isinstance(parent, ast.Call)
                             and (parent.args == [node] or (
                                 isinstance(parent.func, ast.Name) and parent.func.id == "next"
                                 and len(parent.args) == 2 and parent.args[0] is node
                                 and isinstance(parent.args[1], ast.Constant)))), None)
            if isinstance(consumer, ast.Attribute):
                _require(consumer.attr == "extend" and isinstance(consumer.value, ast.Name)
                         and not any(isinstance(n, ast.Name) and n.id == consumer.value.id
                                     for n in ast.walk(node)))
            else:
                _require(isinstance(consumer, ast.Name)
                         and (consumer.id in {"min", "max", "sum", "sorted", "set", "list", "tuple", "next"}
                              or (consumer.id in {"any", "all"} and isinstance(node.elt, (ast.Compare,ast.BoolOp)))))
            if isinstance(consumer,ast.Name) and consumer.id in {"any","all"} and all(
                    isinstance(g.iter,ast.Call) and isinstance(g.iter.func,ast.Name)
                    and g.iter.func.id=="range" and 1<=len(g.iter.args)<=3 and not g.iter.keywords
                    and isinstance(g.target,ast.Name) and not g.is_async for g in node.generators):
                # Only range cursors and pure comparisons. Later bounds may read
                # previous indices, but not uninitialized local generator slots.
                remaining = {g.target.id for g in node.generators}
                _require(len(remaining)==len(node.generators))
                for i,g in enumerate(node.generators):
                    if i:
                        _require(not any(isinstance(c,ast.Name) and c.id in remaining for c in ast.walk(g.iter)))
                    remaining.remove(g.target.id)
                    _require(not any(isinstance(c,ast.Name) and c.id in remaining
                                     for condition in g.ifs for c in ast.walk(condition)))
                allowed_ranges = {g.iter for g in node.generators}
                _require(not any((isinstance(c,ast.Call) and c not in allowed_ranges)
                            or isinstance(c,(ast.ListComp,ast.SetComp,ast.DictComp))
                            for c in ast.walk(node)))
                continue
        if isinstance(node, (ast.GeneratorExp, ast.SetComp)):
            # Restrict inner calls to pure numeric reductions. Check every
            # branch, including filters that this particular input skips.
            # The scope check above rejects *any* binding of these builtins.
            # A direct dictionary view uses the same bounded iteration() as
            # a for statement. Do not admit a computed receiver or a call in
            # any other position, including an unexecuted filter.
            views = {g.iter for g in node.generators
                     if isinstance(g.iter, ast.Call) and isinstance(g.iter.func, ast.Attribute)
                     and g.iter.func.attr in _VIEWS and isinstance(g.iter.func.value, ast.Name)
                     and not g.iter.args and not g.iter.keywords}
            views.update(g.iter for g in node.generators
                         if isinstance(g.iter, ast.Call) and isinstance(g.iter.func, ast.Name)
                         and g.iter.func.id == "enumerate" and not g.iter.keywords
                         and len(g.iter.args) == 1 and isinstance(g.iter.args[0], ast.Name))
            for child in ast.walk(node):
                if isinstance(child, ast.Call) and child not in views:
                    if (isinstance(child.func, ast.Attribute) and child.func.attr in _TEXT
                            and not child.keywords and (not child.args or
                                (child.func.attr in {"startswith","endswith"} and len(child.args)==1
                                 and isinstance(child.args[0],(ast.Name,ast.Constant))))):
                        continue
                    _require(isinstance(child.func, ast.Name)
                             and child.func.id in {"abs", "min", "max", "sum"}
                             and not child.keywords and child.args
                             and (len(child.args) == 1 or child.func.id in {"min", "max"}))
                if isinstance(child, ast.comprehension):
                    _require(child.iter in views or not any(isinstance(n, ast.Call) for n in ast.walk(child.iter)))
                    _require(not any(isinstance(n, ast.Subscript) for n in ast.walk(child.target)))
        if isinstance(node, (ast.ListComp, ast.DictComp, ast.GeneratorExp, ast.SetComp)):
            _require(len(node.generators) == 1 and not node.generators[0].is_async)
            if isinstance(node, ast.DictComp):
                _require(not any(isinstance(n, ast.Subscript) for n in ast.walk(node.generators[0].target)))
    return fn, params


def unsupported_calls(source, target):
    """Name unavailable calls without evaluating any user expressions."""
    fn = next((item for item in ast.parse(source).body
               if isinstance(item, ast.FunctionDef) and item.name == target), None)
    if fn is None:
        return []
    available = set(_BUILTINS) | _ERRORS | {"set", "isinstance", "enumerate", "next", "iter", "reversed"}
    available.update(item.name for item in fn.body if isinstance(item, ast.FunctionDef))
    first = int(ast.get_docstring(fn) is not None)
    if first < len(fn.body) and ast.unparse(fn.body[first]) == "from copy import deepcopy":
        available.add("deepcopy")
    findings = []
    for child in fn.body:
        if not isinstance(child, ast.FunctionDef):
            continue
        shadowed = {a.arg for a in child.args.args} | {
            n.id for n in ast.walk(child) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        locals_ = _private_allocations(child) | (_private_allocations(fn) - shadowed)
        for call in ast.walk(child):
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and call.func.attr in {"add", "append", "discard"}
                    and isinstance(call.func.value, ast.Name) and call.func.value.id not in locals_):
                findings.append(f"{child.name} writes nonlocal or argument {call.func.value.id} at line {call.lineno}")
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if ((isinstance(func, ast.Name) and func.id not in available)
                or (isinstance(func, ast.Attribute) and func.attr not in _METHODS)):
            findings.append(f"{ast.unparse(func)} at line {node.lineno}")
    return findings


def direct_argument_write(source, target):
    """Report direct writes to unchanged built-in container parameters.

    This is a negative check only. Alias writes and ambiguous bindings still
    need behavioral review. A local copy or a rebound parameter is distinct.
    """
    try:
        owners = [n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == target]
    except (SyntaxError, ValueError, RecursionError):
        return ""
    if len(owners) != 1 or owners[0].decorator_list:
        return ""
    fn = owners[0]
    methods = {"list": {"append", "insert", "extend", "sort", "reverse", "remove"},
               "dict": {"setdefault", "update"},
               "set": {"add", "remove", "discard", "update", "intersection_update",
                       "difference_update", "symmetric_difference_update"}}
    params = {}
    for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs):
        hint = arg.annotation
        if isinstance(hint, ast.Subscript):
            hint = hint.value
        if isinstance(hint, ast.Name) and hint.id in methods:
            params[arg.arg] = methods[hint.id] | {"clear", "pop", "popitem"}
    nodes = []
    pending = list(fn.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda,
                             ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp)):
            continue
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            params.pop(node.id, None)
        nodes.append(node)
        pending.extend(ast.iter_child_nodes(node))
    for node in reversed(nodes):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.attr in params.get(node.func.value.id, ())):
            return f"Line {node.lineno} calls {node.func.value.id}.{node.func.attr} on a caller argument."
        if (isinstance(node, ast.Subscript) and isinstance(node.ctx, (ast.Store, ast.Del))
                and isinstance(node.value, ast.Name) and node.value.id in params):
            return f"Line {node.lineno} writes directly into argument {node.value.id}."
    return ""


def _subscript_slot(expr):
    if (isinstance(expr, ast.Subscript) and isinstance(expr.value, ast.Subscript)
            and isinstance(expr.value.value, ast.Name)
            and isinstance(expr.value.slice, ast.Name) and isinstance(expr.slice, ast.Name)):
        return expr.value.value.id, expr.value.slice.id, expr.slice.id


def nested_lookup_warning(source, target):
    """Flag an outer-only membership guard on a nested read before insert.

    Limit this advisory to a locally built ordinary dictionary, a direct
    comparison and an assignment to the very same nested slot. A conditional
    or a preceding inner-key test can be intentional. Never evaluate the AST.
    """
    if not source or len(source) > 8000:
        return ""
    try:
        fn = next((n for n in ast.parse(source).body
                   if isinstance(n, ast.FunctionDef) and n.name == target), None)
    except (SyntaxError, ValueError, RecursionError):
        return ""
    if fn is None:
        return ""

    initialized = set()
    for stmt in fn.body:
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            if (len(targets) == 1 and isinstance(targets[0], ast.Name)
                    and isinstance(stmt.value, ast.Dict) and not stmt.value.keys):
                initialized.add(targets[0].id)
        if not initialized or not isinstance(stmt, ast.For):
            continue
        for branch in stmt.body:
            if not (isinstance(branch, ast.If) and isinstance(branch.test, ast.BoolOp)
                    and isinstance(branch.test.op, ast.Or) and len(branch.test.values) == 2):
                continue
            guard, use = branch.test.values
            if not (isinstance(guard, ast.Compare) and len(guard.ops) == 1
                    and isinstance(guard.ops[0], ast.NotIn) and isinstance(guard.left, ast.Name)
                    and isinstance(guard.comparators[0], ast.Name) and isinstance(use, ast.Compare)):
                continue
            group, outer = guard.comparators[0].id, guard.left.id
            if group not in initialized:
                continue
            reads = {_subscript_slot(expr) for expr in (use.left, use.comparators[0])}
            for update in branch.body:
                if not isinstance(update, ast.Assign) or len(update.targets) != 1:
                    continue
                key = _subscript_slot(update.targets[0])
                if key and key in reads and key[:2] == (group, outer) and key[2] != outer:
                    return (f"Line {branch.lineno} reads {group}[{outer}][{key[2]}] before insertion. "
                            f"Membership of {outer} alone cannot establish membership of {key[2]}. "
                            "Check the case of a new inner key in an existing group before reading it.")
    return ""


def _membership_update(action):
    if (isinstance(action, ast.Expr) and isinstance(action.value, ast.Call)
            and isinstance(action.value.func, ast.Attribute)
            and action.value.func.attr == "add" and len(action.value.args) == 1):
        return action.value.func.value, action.value.args[0]
    if (isinstance(action, ast.Assign) and len(action.targets) == 1
            and isinstance(action.targets[0], ast.Subscript)):
        return action.targets[0].value, action.targets[0].slice
    return None, None


def _membership_field(expr, owner):
    if isinstance(expr, ast.Name) and expr.id == owner:
        return ()
    if (isinstance(expr, ast.Subscript) and isinstance(expr.value, ast.Name)
            and expr.value.id == owner and isinstance(expr.slice, ast.Constant)
            and type(expr.slice.value) in (int, str)):
        return (expr.slice.value,)
    return None


def _unwrap_sorted_input(expr):
    if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name)
            and expr.func.id == "sorted" and len(expr.args) == 1):
        return expr.args[0]
    return expr


def _eager_membership_warning(fn, stores):
    """A materialized membership filter cannot see updates made by its consumer.

    Match only identity projections and the same collection and key on both
    sides. An independent check inside the loop may already handle repeats.
    """
    collections = set()
    lists = {}
    for stmt in fn.body:
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            lhs = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            if len(lhs) != 1 or not isinstance(lhs[0], ast.Name) or stores.count(lhs[0].id) != 1:
                continue
            rhs = stmt.value
            if (isinstance(rhs, ast.Dict) or isinstance(rhs, ast.Call)
                    and isinstance(rhs.func, ast.Name) and rhs.func.id in ("dict", "set")):
                collections.add(lhs[0].id)
            elif isinstance(batch := _unwrap_sorted_input(rhs), ast.ListComp):
                lists[lhs[0].id] = batch
        if not (collections and isinstance(stmt, ast.For) and isinstance(stmt.target, ast.Name)):
            continue
        batch = _unwrap_sorted_input(stmt.iter)
        if isinstance(batch, ast.Name):
            batch = lists.get(batch.id)
        if not isinstance(batch, ast.ListComp) or len(batch.generators) != 1:
            continue
        gen = batch.generators[0]
        if not isinstance(gen.target, ast.Name) or _membership_field(batch.elt, gen.target.id) != ():
            continue
        checks = {}
        for condition in gen.ifs:
            terms = (condition.values if isinstance(condition, ast.BoolOp)
                     and isinstance(condition.op, ast.And) else [condition])
            for term in terms:
                if (isinstance(term, ast.Compare) and len(term.ops) == 1
                        and isinstance(term.ops[0], ast.NotIn)
                        and isinstance(term.comparators[0], ast.Name)
                        and term.comparators[0].id in collections):
                    key = _membership_field(term.left, gen.target.id)
                    if key is not None:
                        checks[term.comparators[0].id, key] = term.lineno
        if not checks:
            continue
        reads = [n.id for s in stmt.body for n in ast.walk(s)
                 if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)]
        for action in stmt.body:
            state, key = _membership_update(action)
            if not isinstance(state, ast.Name) or reads.count(state.id) != 1:
                continue
            line = checks.get((state.id, _membership_field(key, stmt.target.id)))
            if line:
                return (f"Line {line} filters against {state.id} before the loop on line "
                        f"{stmt.lineno}. Updates on line {action.lineno} cannot change that "
                        f"list. Check whether repeated values of {ast.unparse(key)} must see "
                        "earlier updates within this call before processing them.")
    return ""


def copied_state_warning(source, target):
    """Spot a loop using a stale copy or precomputed filter while updating state.

    This is revision advice only. A snapshot can be intentional. Require
    a matching key and collection. Never rewrite the candidate or approve
    it on this basis.
    """
    try:
        fn, params = _function(source, target)
    except (SyntaxError, ValueError, RecursionError):
        return ""
    stores = [n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]
    origins = {}
    for statement in fn.body:
        if isinstance(statement, (ast.Assign, ast.AnnAssign)):
            targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
            rhs = statement.value
            if (len(targets) == 1 and isinstance(targets[0], ast.Name)
                    and stores.count(targets[0].id) == 1 and targets[0].id not in params
                    and isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name)
                    and rhs.func.id in ("set", "dict") and len(rhs.args) == 1
                    and isinstance(rhs.args[0], ast.Name) and rhs.args[0].id in params
                    and rhs.args[0].id not in stores):
                origins[targets[0].id] = rhs.args[0].id
        if not origins or not isinstance(statement, ast.For):
            continue
        for guard, update in zip(statement.body, statement.body[1:]):
            if not (isinstance(guard, ast.If) and not guard.orelse and len(guard.body) == 1
                    and isinstance(guard.body[0], ast.Continue) and isinstance(guard.test, ast.Compare)
                    and len(guard.test.ops) == 1 and isinstance(guard.test.ops[0], ast.In)
                    and isinstance(guard.test.comparators[0], ast.Name)
                    and isinstance(guard.test.left, ast.Name)):
                continue
            container, key = _membership_update(update)
            original = guard.test.comparators[0].id
            if (isinstance(container, ast.Name) and origins.get(container.id) == original
                    and isinstance(key, ast.Name) and key.id == guard.test.left.id):
                return (f"Line {guard.lineno} checks {original}, but the loop updates {container.id}. "
                        f"Check what happens when {key.id} occurs twice in one input. Use evolving "
                        "state for later reads unless the request requires the original snapshot.")
    return _eager_membership_warning(fn, stores)


def guarded_branch_warning(source, target):
    """Find unreachable branches after an adjacent terminating guard on ordered data.

    This is revision advice for a small literal function, not a proof about
    arbitrary Python objects (including partial orderings and NaNs).
    """
    try:
        fn, _ = _function(source, target)
    except (SyntaxError, ValueError, RecursionError):
        return ""

    def terms(test, truth):
        # Only decompose a conjunction known true or a disjunction known false.
        # Neither side may contain a call, assignment or other unknown expression.
        if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And if truth else ast.Or):
            parts = [terms(value, truth) for value in test.values]
            return set().union(*parts) if all(parts) else set()
        if not isinstance(test, ast.Compare) or (not truth and len(test.ops) != 1):
            return set()
        operands = [test.left, *test.comparators]
        if not all(isinstance(n, ast.Name) or isinstance(n, ast.Constant)
                   and type(n.value) in (int, float, str) for n in operands):
            return set()
        result = set()
        for a, op, b in zip(operands, test.ops, operands[1:]):
            if not isinstance(op, (ast.Lt, ast.Gt, ast.LtE, ast.GtE)):
                return set()
            if isinstance(op, (ast.Gt, ast.GtE)) == truth:
                a, b = b, a
            result.add((ast.dump(a), ast.dump(b), isinstance(op, (ast.Lt, ast.Gt)) == truth))
        return result

    for node in ast.walk(fn):
        for field in ("body", "orelse"):
            block = getattr(node, field, None)
            if not isinstance(block, list):
                continue
            for guard, branch in zip(block, block[1:]):
                if (not isinstance(guard, ast.If) or guard.orelse
                        or not isinstance(guard.body[-1], (ast.Return, ast.Raise, ast.Continue))
                        or not isinstance(branch, ast.If)):
                    continue
                known = terms(guard.test, False)
                for outcome, dead in ((True, branch.orelse), (False, branch.body)):
                    required = terms(branch.test, outcome)
                    if dead and required and required <= known:
                        return (
                            f"For ordered values the guard on line {guard.lineno} "
                            f"({ast.unparse(guard.test)}) exits early. Every remaining input makes "
                            f"{ast.unparse(branch.test)} {outcome}. The branch at line "
                            f"{dead[0].lineno} cannot run. Check its intended behavior against "
                            "all requested cases, including exceptions, before revising."
                        )
    return ""


class _RaisedInHelper(Exception):
    """Propagate a declared error to the caller without executing exception code."""


class _Trace:
    def __init__(self, inputs, work=None):
        self.state = inputs
        self.work = work or _TraceWork()
        self.local = {}
        self.iterating = set()
        self.in_generator = False
        self.helpers = {}
        self.outer = None

    def local_call(self, node):
        helper, local_names = self.helpers[node.func.id]
        args = [self.value(arg) for arg in node.args]
        # Python treats a name assigned anywhere in a function as local.
        # Do not silently fall back to an enclosing value before assignment.
        owner = self if self.outer is None else self.outer
        env = {k: v for k, v in owner.state.items() if k not in local_names}
        env.update({a.arg: v for a, v in zip(helper.args.args, args, strict=True)})
        child = _Trace(env, self.work)
        child.outer = owner
        child.helpers = owner.helpers
        child.local = owner.local
        child.iterating = self.iterating.copy()
        outcome = child.block(helper.body)
        _require(isinstance(outcome, tuple))
        return outcome[0]

    def step(self):
        self.work.step()

    def own(self, value):
        if type(value) in (dict, list, set) and id(value) not in self.local:
            self.work.account(value)
            self.local[id(value)] = value
        return value

    def writable(self, receiver, kind):
        _require(type(receiver) is kind and id(receiver) in self.local
                 and id(receiver) not in self.iterating)

    def value(self, node):
        self.step()
        try:
            return _check_data(self.expression(node))
        except TraceUnavailable as exc:
            if not hasattr(exc, "line"):
                exc.line = node.lineno
                exc.args = (f"{exc} at {type(node).__name__} on line {exc.line}",)
            raise

    def iteration(self, node, *, unordered=False):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in _VIEWS):
            mapping = self.value(node.func.value)
            _require(type(mapping) is dict and id(mapping) not in self.iterating)
            # Track the underlying mapping so no mutation can invalidate a view.
            return mapping, _VIEWS[node.func.attr](mapping)
        numbered = (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "enumerate")
        backward = (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "reversed")
        iterable = node.args[0] if numbered or backward else node
        if (isinstance(iterable, ast.Call) and isinstance(iterable.func, ast.Name)
                and iterable.func.id == "range"):
            # Iteration is lazy. Keep allocation checks on materialized results.
            seq = range(*(self.value(arg) for arg in iterable.args))
        else:
            seq = self.value(iterable)
        _require((unordered or type(seq) is not set) and id(seq) not in self.iterating)
        if backward:
            _require(type(seq) in (tuple, list, dict, range, str))
            return seq, reversed(seq)
        return seq, enumerate(seq) if numbered else seq

    def index(self, node):
        if not isinstance(node, ast.Slice):
            return self.value(node)
        return slice(*(None if part is None else self.value(part)
                       for part in (node.lower, node.upper, node.step)))

    def comprehension(self, node, *, predicate=None, default_node=None):
        get = self.value
        if len(node.generators)>1:
            _require(predicate in (any,all))
            def visit(level):
                clause = node.generators[level]
                _,values = self.iteration(clause.iter)
                for item in values:
                    self.step()
                    self.bind(clause.target,item)
                    if all(get(cond) for cond in clause.ifs):
                        hit = (visit(level+1) if level+1<len(node.generators) else bool(get(node.elt)))
                        if hit == (predicate is any):
                            return hit
                return predicate is all
            outer, mode = self.state,self.in_generator
            self.state,self.in_generator = dict(outer),True
            try:
                return visit(0)
            finally:
                self.state,self.in_generator = outer,mode
        gen = node.generators[0]
        seq, entries = self.iteration(gen.iter, unordered=isinstance(node,ast.SetComp))
        self.iterating.add(id(seq))
        surrounding = self.state
        self.state = dict(surrounding)
        outer_generator = self.in_generator
        self.in_generator = outer_generator or isinstance(node, (ast.GeneratorExp, ast.SetComp))
        result = {} if isinstance(node, ast.DictComp) else []
        try:
            for item in entries:
                self.step()
                self.bind(gen.target, item)
                if all(get(condition) for condition in gen.ifs):
                    if predicate is next:
                        return get(node.elt)
                    if predicate is not None:
                        # A later item may raise. Preserve Python's short circuit.
                        matched = bool(get(node.elt))
                        if matched == (predicate is any):
                            return matched
                        continue
                    if isinstance(node, ast.DictComp):
                        key = get(node.key)
                        result[key] = get(node.value)
                    else:
                        result.append(get(node.elt))
                    _check_data(result)
        finally:
            self.iterating.remove(id(seq))
            self.state = surrounding
            self.in_generator = outer_generator
        if predicate is next:
            if default_node is not None:
                return get(default_node)
            raise _RaisedInHelper("StopIteration",node.lineno)
        if predicate is not None:
            return predicate is all
        return self.own(set(result) if isinstance(node, ast.SetComp) else result)

    def expression(self, node):
        get = self.value
        if isinstance(node, ast.Name):
            _require(node.id in self.state)
            return self.state[node.id]
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.JoinedStr):
            # No format specs, arbitrary formatters or dynamic widths.
            return "".join(map(get, node.values))
        if isinstance(node, ast.FormattedValue):
            value = get(node.value)
            return repr(value) if node.conversion == ord("r") else str(value)
        if isinstance(node, ast.Subscript):
            seq = get(node.value)
            index = self.index(node.slice)
            try:
                part = seq[index]
            except (KeyError, IndexError) as exc:
                # Preserve Python's exception type. Report only the candidate
                # line, never the hidden argument or the missing key's value.
                exc.probe_line = node.lineno
                raise
            # Only a slice owns a new list. Indexing may return caller data.
            return self.own(part) if isinstance(node.slice, ast.Slice) else part
        if isinstance(node, ast.IfExp):
            return get(node.body if get(node.test) else node.orelse)
        if isinstance(node, ast.BoolOp):
            for expr in node.values:
                result = get(expr)
                if bool(result) == isinstance(node.op, ast.Or):
                    break
            return result
        if isinstance(node, ast.UnaryOp):
            return _UNARY[type(node.op)](get(node.operand))
        if isinstance(node, ast.BinOp):
            left, right = get(node.left), get(node.right)
            if type(left) is set or type(right) is set:
                _require(type(left) is type(right) is set and type(node.op) in _SET_OPS)
                # Pure algebra on already bounded built-ins. Never predict set
                # order, call a receiver-supplied method, or mutate either input.
                return self.own(_SET_OPS[type(node.op)](left, right))
            _require(type(node.op) in _BINARY)
            if isinstance(node.op, ast.Mult) and list in (type(left), type(right)):
                values, count = (left, right) if type(left) is list else (right, left)
                _require(type(count) is int and abs(count) <= 128 and len(values) * count <= 128)
                return self.own(values * count)
            if type(left) not in (int, float, bool) or type(right) not in (int, float, bool):
                _require(isinstance(node.op, ast.Add) and type(left) is type(right))
            return self.own(_BINARY[type(node.op)](left, right))
        if isinstance(node, ast.Compare):
            left = get(node.left)
            for op, arg in zip(node.ops, node.comparators):
                right = get(arg)
                if isinstance(op, (ast.Is, ast.IsNot)):
                    # Identity of ordinary literals varies by Python build.
                    _require(left is None or right is None or bool in (type(left), type(right)))
                    matches = (left is right) == isinstance(op, ast.Is)
                else:
                    matches = _COMPARE[type(op)](left, right)
                if not matches:
                    return False
                left = right
            return True
        if isinstance(node, ast.Tuple):
            return tuple(map(get, node.elts))
        if isinstance(node, ast.List):
            return self.own(list(map(get, node.elts)))
        if isinstance(node, (ast.ListComp, ast.DictComp, ast.GeneratorExp, ast.SetComp)):
            return self.comprehension(node)
        if isinstance(node, ast.Dict):
            result = {}
            for key, value in zip(node.keys, node.values):
                if key is None:
                    # Only bounded, already evaluated plain dictionaries. As in
                    # Python a spread owns the outer copy, not its children.
                    mapping = get(value)
                    _require(type(mapping) is dict)
                    result.update(mapping)
                    _check_data(result)
                else:
                    name = get(key)
                    result[name] = get(value)
            return self.own(result)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if _simple_pattern(node) and "re" not in self.state:
                args = [get(arg) for arg in node.args]
                _require(all(type(arg) is str for arg in args))
                result = _REGEX_CALLS[node.func.attr](*args)
                return self.own(result) if type(result) is list else result
            if node.func.attr == "index":
                receiver = get(node.func.value)
                _require(type(receiver) in (list,tuple,str) and 1<=len(node.args)<=3 and not node.keywords)
                args = [get(a) for a in node.args]
                try:
                    return type(receiver).index(receiver,*args)
                except ValueError:
                    raise _RaisedInHelper("ValueError",node.lineno)
            if node.func.attr in _TEXT:
                receiver = get(node.func.value)
                _require(type(receiver) is str and not node.keywords and len(node.args) <= 3)
                args = [get(a) for a in node.args]
                if node.func.attr == "join":
                    _require(len(args) == 1 and type(args[0]) in (list,tuple,str))
                # Dispatch on an exact builtin and an allowlisted descriptor only.
                result = _TEXT[node.func.attr](receiver, *args)
                return self.own(result) if type(result) is list else result
            if node.func.attr == "copy":
                receiver = get(node.func.value)
                _require(not node.args and type(receiver) in (dict, list, set))
                # A shallow copy owns only its outer container.
                return self.own(receiver.copy())
            if node.func.attr == "pop":
                receiver = get(node.func.value)
                if type(receiver) is list:
                    self.writable(receiver, list)
                    _require(len(node.args) <= 1)
                    return list.pop(receiver, *map(get, node.args))
                self.writable(receiver, dict)
                _require(1 <= len(node.args) <= 2)
                return dict.pop(receiver, *map(get, node.args))
            _require(node.func.attr in {"get", "setdefault"} and 1 <= len(node.args) <= 2)
            receiver = get(node.func.value)
            if node.func.attr == "get":
                _require(type(receiver) is dict)
                return dict.get(receiver, *map(get, node.args))
            self.writable(receiver, dict)
            result = dict.setdefault(receiver, *map(get, node.args))
            _check_data(receiver)
            return result
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in self.helpers:
                return self.local_call(node)
            if node.func.id == "deepcopy":
                from copy import deepcopy
                _require(len(node.args) == 1 and not node.keywords)
                return self.own(deepcopy(get(node.args[0])))
            if node.func.id == "isinstance":
                _require(len(node.args) == 2 and isinstance(node.args[1], ast.Name)
                         and node.args[1].id in _TYPES)
                return isinstance(get(node.args[0]), _TYPES[node.args[1].id])
            if node.func.id == "set":
                _require(len(node.args) <= 1)
                return self.own(set(get(node.args[0])) if node.args else set())
            if node.func.id == "next":
                # This is a single operation, never an exposed iterator. No
                # order-dependent predictions about multi-member sets.
                _require(len(node.args) in (1, 2))
                inner = node.args[0]
                if isinstance(inner, ast.GeneratorExp):
                    return self.comprehension(inner, predicate=next,
                                              default_node=node.args[1] if len(node.args) == 2 else None)
                _require(len(node.args) == 1)
                _require(isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name)
                         and inner.func.id == "iter" and len(inner.args) == 1)
                items = get(inner.args[0])
                _require(type(items) is set and len(items) == 1)
                return next(iter(items))
            _require(node.func.id in _BUILTINS, f"Unbound function on line {node.lineno}")
            fn = _BUILTINS[node.func.id]
            arg = node.args[0] if len(node.args) == 1 else None
            if fn in (any, all) and isinstance(arg, ast.GeneratorExp):
                return self.comprehension(arg, predicate=fn)
            if (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute)
                    and arg.func.attr in _VIEWS):
                # A dictionary view can feed one eager consumer. Never expose
                # a live view or confer ownership of the nested caller data.
                _require(fn in (sum, sorted, list, tuple, min, max))
                _, entries = self.iteration(arg)
                args = [_check_data(list(entries))]
            else:
                args = [get(arg) for arg in node.args]
            if self.in_generator:
                values = args
                if fn is not abs and len(args) == 1:
                    values = args[0]
                    _require(type(values) in (list, tuple, range))
                _require(all(type(value) in (int, float, bool) for value in values))
            if any(type(arg) is set for arg in args):
                # Sorting simple scalars without a projection removes all set
                # ordering ambiguity. A user key could introduce ties.
                _require(fn in (len, bool, all, any) or (
                    fn is sorted and len(args)==1 and _sort_projection(node) is None
                    and (all(type(x) is str for x in args[0]) or all(type(x) is int for x in args[0]))))
            if fn in (dict, list, tuple):
                _require(len(args) <= 1)
            if fn is sum:
                _require(len(args) == 1 and all(type(v) in (int, float, bool) for v in args[0]))
            if fn is sorted:
                reverse = any(k.arg == "reverse" and k.value.value for k in node.keywords)
                result = sorted(*args, key=_sort_projection(node), reverse=reverse)
            else:
                result = fn(*args)
            return self.own(result) if fn in (dict, list, sorted) else result
        raise ValueError("Unsupported expression")

    def bind(self, target, value):
        if isinstance(target, ast.Name):
            self.state[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            _require(len(target.elts) == len(value))
            for part, entry in zip(target.elts, value):
                self.bind(part, entry)
        elif isinstance(target, ast.Subscript):
            receiver = self.value(target.value)
            self.writable(receiver, list if type(receiver) is list else dict)
            _require(not isinstance(target.slice, ast.Slice))
            receiver[self.value(target.slice)] = value
            _check_data(receiver)
        else:
            raise ValueError("Unsupported binding")

    def _check_private_receiver(self, name, receiver):
        """Only update a directly named, local, unaliased list or dictionary."""
        self.writable(receiver, list if type(receiver) is list else dict)
        # Mutable containers can be shared via other bindings, including
        # nested tuple/list/dict values and temporary iteration sources.
        pending = [value for key, value in self.state.items() if key != name]
        pending.extend(self.local[key] for key in self.iterating if key in self.local)
        seen = set()
        for _ in range(1024):
            if not pending:
                return
            item = pending.pop()
            _require(item is not receiver)
            if type(item) not in (dict, tuple, list) or id(item) in seen:
                continue
            # User inputs cannot contain a container allocated by this trace.
            if type(item) is not tuple and id(item) not in self.local:
                continue
            seen.add(id(item))
            pending.extend(item.values() if type(item) is dict else item)
        _require(not pending)

    def _augment(self, node):
        target = node.target
        _require(type(node.op) in _BINARY)
        if isinstance(target, ast.Name):
            current = self.state[target.id]
        else:
            # Python fetches the receiver, index and old value before the
            # right operand. Calling bind here would evaluate the index twice.
            _require(isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name)
                     and not isinstance(target.slice, ast.Slice))
            receiver = self.value(target.value)
            self._check_private_receiver(target.value.id, receiver)
            index = self.value(target.slice)
            current = receiver[index]
        _require(type(current) in (int, float))
        delta = self.value(node.value)
        _require(type(delta) in (int, float))
        result = _check_data(_BINARY[type(node.op)](current, delta))
        if isinstance(target, ast.Name):
            self.bind(target, result)
        else:
            # The index or right operand can change other local collections.
            self._check_private_receiver(target.value.id, receiver)
            receiver[index] = result
            _check_data(receiver)

    def block(self, statements):
        for node in statements:
            self.step()
            if isinstance(node, ast.FunctionDef):
                _require(self.outer is None)
                targets = {n.target for n in ast.walk(node) if isinstance(n,ast.comprehension)}
                self.helpers[node.name] = node, {
                    v.id for v in ast.walk(node) if isinstance(v, ast.Name)
                    and isinstance(v.ctx, ast.Store) and v not in targets}
            elif isinstance(node, ast.Assign):
                _require(len(node.targets) == 1)
                self.bind(node.targets[0], self.value(node.value))
            elif isinstance(node, ast.AnnAssign):
                self.bind(node.target, self.value(node.value))
            elif isinstance(node, ast.Delete):
                target = node.targets[0]
                receiver = self.value(target.value)
                self.writable(receiver, dict if type(receiver) is dict else list)
                del receiver[self.value(target.slice)]
            elif isinstance(node, ast.AugAssign):
                self._augment(node)
            elif isinstance(node, ast.If):
                signal = self.block(node.body if self.value(node.test) else node.orelse)
                if signal is not None:
                    return signal
            elif isinstance(node, ast.Continue):
                return "continue"
            elif isinstance(node, ast.Pass):
                continue
            elif isinstance(node, ast.Break):
                return "break"
            elif isinstance(node, ast.While):
                # Brent's cycle detector keeps one exact state instead of storing
                # every iteration of a long but progressing calculation.
                writes = _scalar_loop_writes(node)
                can_snapshot = self.outer is None and not self.helpers and not any(
                    isinstance(n, ast.FunctionDef) for n in ast.walk(node))
                checkpoint, span, distance = None, 1, 0
                while self.value(node.test):
                    signature = None
                    if writes is not None:
                        values = [self.state.get(k) for k in writes]
                        if all(type(v) in (bool, int, float, str, type(None)) for v in values):
                            signature = tuple((k in self.state, type(v), repr(v))
                                              for k, v in zip(writes, values))
                        else:
                            writes = None
                    if writes is None and can_snapshot:
                        signature = _container_checkpoint(self.state,self.local,self.iterating)
                    if signature is not None:
                        if signature == checkpoint:
                            raise RepeatedLoopState(node)
                        if checkpoint is None or distance == span:
                            if checkpoint is not None:
                                span *= 2
                            checkpoint, distance = signature, 0
                        distance += 1
                    signal = self.block(node.body)
                    if signal == "break":
                        break
                    if isinstance(signal, tuple):
                        return signal
                else:
                    signal = self.block(node.orelse)
                    if signal is not None:
                        return signal
            elif isinstance(node, ast.For):
                seq, entries = self.iteration(node.iter)
                self.iterating.add(id(seq))
                exhausted = True
                try:
                    for item in entries:
                        self.step()
                        self.bind(node.target, item)
                        signal = self.block(node.body)
                        if signal == "break":
                            exhausted = False
                            break
                        if isinstance(signal, tuple):
                            return signal
                finally:
                    self.iterating.remove(id(seq))
                # The iterator is finished. An else can modify private state
                # and break/continue here belongs to an enclosing loop.
                if exhausted:
                    signal = self.block(node.orelse)
                    if signal is not None:
                        return signal
            elif isinstance(node, ast.Expr):
                call = node.value
                if isinstance(call, ast.Constant) and isinstance(call.value, str):
                    continue
                _require(isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute))
                if call.func.attr in {"setdefault", "pop"}:
                    self.value(call)  # same receiver, argument, ownership and size checks
                    continue
                receiver = self.value(call.func.value)
                if call.func.attr == "sort":
                    self.writable(receiver, list)
                    reverse = any(k.arg == "reverse" and k.value.value for k in call.keywords)
                    list.sort(receiver, key=_sort_projection(call), reverse=reverse)
                    continue
                _require(call.func.attr in {"append", "extend", "add", "discard"})
                _require(len(call.args) == 1)
                kind, update = {"append": (list, list.append), "extend": (list, list.extend),
                                "add": (set, set.add), "discard": (set, set.discard)}[call.func.attr]
                self.writable(receiver, kind)
                if isinstance(call.args[0], ast.GeneratorExp):
                    # No aliases can observe the partial list during iteration.
                    _require(update is list.extend and not call.keywords)
                    self._check_private_receiver(call.func.value.id, receiver)
                value = self.value(call.args[0])
                if update is list.extend:
                    _require(type(value) in (tuple, list) and len(receiver) + len(value) <= 128)
                update(receiver, value)
                _check_data(receiver)
            elif isinstance(node, ast.Return):
                value = self.value(node.value)
                if self.outer is not None:
                    _require(type(value) in (int, float, str, bool, type(None)) or id(value) in self.local)
                    return value, node.lineno
                if getattr(self, "detached", False):
                    pending = [value]
                    while pending:
                        item = pending.pop()
                        if type(item) in (list,dict,set):
                            _require(id(item) not in self.inputs, "Return aliases mutable input data")
                        if type(item) in (list,dict,tuple):
                            pending.extend(item.values() if type(item) is dict else item)
                return repr(value), node.lineno
            elif isinstance(node, ast.Raise):
                exc = node.exc
                _require(not node.cause and isinstance(exc, ast.Call)
                         and isinstance(exc.func, ast.Name) and exc.func.id in _ERRORS)
                for arg in exc.args:
                    self.value(arg)
                if self.outer is not None:
                    raise _RaisedInHelper(exc.func.id, node.lineno)
                return exc.func.id, node.lineno
            else:
                raise ValueError("Unsupported statement")


def _argument_matches(hint, value):
    """Use only unambiguous built-in annotations. Never import or evaluate a hint."""
    if isinstance(hint, ast.BinOp) and isinstance(hint.op, ast.BitOr):
        return _argument_matches(hint.left, value) or _argument_matches(hint.right, value)
    if isinstance(hint, ast.Constant) and hint.value is None:
        return value is None
    if isinstance(hint, ast.Subscript):
        hint = hint.value
    if not isinstance(hint, ast.Name) or hint.id not in _TYPES:
        return True
    return type(value) is _TYPES[hint.id] or (hint.id == "float" and type(value) is int)


def nullable_parameters(fn, request):
    """The user's explicit sentinel is part of the call contract, even in legacy stubs."""
    from .request_evidence import mask_literals
    text = mask_literals(request)
    if not re.search(r"\bNone\b", text):
        return set()
    params = fn.args.posonlyargs + fn.args.args
    result = {p.arg for p in params if re.search(
        rf"\b(?:optional\s+{re.escape(p.arg)}|{re.escape(p.arg)}\s+(?:is optional|may be None|can be None))\b",
        text, re.I)}
    tuples = [p.arg for p in params if isinstance(p.annotation, ast.Name) and p.annotation.id=="tuple"]
    if len(tuples) == 1 and re.search(r"\boptional\s+\(\s*\w+(?:\s*,\s*\w+)+\s*\)", text, re.I):
        result.add(tuples[0])
    return result


def _bound_literals(fn, text, *, check_types=False, nullable=()):
    params = fn.args.posonlyargs + fn.args.args
    names = [arg.arg for arg in params]
    _require(isinstance(text, str) and len(text) <= 512)
    call = ast.parse(text.strip().removeprefix(">>> ").strip(), mode="eval").body
    _require(isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
             and call.func.id == fn.name and len(call.args) + len(call.keywords) == len(names))
    bound = dict(zip(names, call.args))
    for keyword in call.keywords:
        _require(keyword.arg in names[len(fn.args.posonlyargs):] and keyword.arg not in bound)
        bound[keyword.arg] = keyword.value
    for arg in bound.values():
        for item in ast.walk(arg):
            if isinstance(item, ast.Dict):
                _require(len(ast.literal_eval(item)) == len(item.keys))
            elif isinstance(item, ast.Set):
                _require(len(ast.literal_eval(item)) == len(item.elts))
    args = _check_data(tuple(ast.literal_eval(bound[name]) for name in names))
    # Direct observation can intentionally test malformed inputs. Impose
    # annotations only for independently generated contract examples.
    for param, value in zip(params, args):
        if check_types and not (value is None and param.arg in nullable) and not _argument_matches(param.annotation, value):
            raise ValueError(f"Probe argument {param.arg} contradicts the declared type")
    return args


def bind_positional_probe(functions, example):
    """Qualify a bare argument list only when one original signature binds it.

    Never redirect an explicit call or coerce a value. The chosen target and
    its post-edit signature still have to pass normal review and observation.
    """
    if not isinstance(example, str) or len(example) > 300:
        return example
    text = example.strip()
    try:
        args = ast.parse(text, mode="eval").body
        if isinstance(args, ast.Tuple) and len(args.elts) >= 2:
            count = len(args.elts)
        elif isinstance(args, (ast.List, ast.Dict, ast.Set, ast.Constant, ast.UnaryOp)):
            count = 1
        else:
            return example
        # literal_eval accepts only literal values, including the sole
        # spelling of an empty set. It rejects starred args and other calls.
        _check_data(ast.literal_eval(args))
    except (SyntaxError, ValueError, TypeError, ArithmeticError, RecursionError):
        return example
    matches = []
    for fn in functions:
        params = fn.args
        if (params.vararg or params.kwarg or params.defaults or params.kwonlyargs
                or fn.decorator_list or not isinstance(fn, ast.FunctionDef)):
            return example  # The subset cannot exclude another possible binding.
        if len(params.args) + len(params.posonlyargs) != count:
            continue
        call = f"{fn.name}({text})"
        if len(call) > 300:
            return example
        try:
            _bound_literals(fn, call, check_types=True)
        except (ValueError, SyntaxError, TypeError, ArithmeticError, RecursionError):
            continue
        matches.append(call)
    return matches[0] if len(matches) == 1 else example


def check_probe_binding(source, target, example):
    """Validate the input even for a body outside the tracer's safe subset."""
    for fn in ast.parse(source).body:
        if isinstance(fn, ast.FunctionDef) and fn.name == target:
            if not (fn.decorator_list or fn.args.defaults or fn.args.vararg
                    or fn.args.kwarg or fn.args.kwonlyargs):
                try:
                    _bound_literals(fn, example, check_types=True)
                except (SyntaxError, TypeError, ArithmeticError, RecursionError) as exc:
                    raise ValueError("Invalid literal probe input") from exc
            return


def invalid_example_positions(source, target, examples, *, request=""):
    """Identify misbound or duplicate inputs without inspecting the proposed body."""
    functions = [node for node in ast.parse(source).body
                 if isinstance(node, ast.FunctionDef) and node.name == target]
    if len(functions) != 1:
        return []
    fn, = functions
    if (fn.decorator_list or fn.args.defaults or fn.args.vararg or fn.args.kwarg
            or fn.args.kwonlyargs):
        return []
    seen, invalid = set(), []
    nullable = nullable_parameters(fn, request) if request else ()
    for index, text in enumerate(examples):
        try:
            key = repr(_bound_literals(fn, text, check_types=True, nullable=nullable))
        except (ValueError, SyntaxError, TypeError, ArithmeticError, RecursionError, KeyError):
            invalid.append(index)
            continue
        if key in seen:
            invalid.append(index)
        seen.add(key)
    return invalid


def observe_literal_calls(source, target, examples, *, check_types=False, request=""):
    """Bind complete literal calls by the declaration, without loading candidate code."""
    fn, names = _function(source, target, trace_helpers=True)
    nullable = nullable_parameters(fn, request) if request and check_types else ()
    results = []
    for text in examples:
        args = _bound_literals(fn, text, check_types=check_types, nullable=nullable)
        try:
            trace = _Trace(dict(zip(names, args)))
            if request and re.search(r"\b(?:detached (?:snapshot|result|copy)|deep copy|no shared mutable)\b",request,re.I):
                trace.detached,trace.inputs = True,set()
                pending = list(args)
                while pending:
                    item = pending.pop()
                    if type(item) in (dict,list,set):
                        trace.inputs.add(id(item))
                    if type(item) in (dict,list,tuple):
                        pending.extend(item.values() if type(item) is dict else item)
            result = trace.block(fn.body)
        except _RaisedInHelper as signal:
            result = signal.args
        except RecursionError as exc:
            raise TraceUnavailable("Local observation exceeded the interpreter stack") from exc
        _require(isinstance(result, tuple))
        results.append(LiteralObservation(repr(args), *result))
    if len({row.arguments for row in results}) != len(results):
        raise DuplicateLiteralInput("A previous example already used these argument values")
    return results
