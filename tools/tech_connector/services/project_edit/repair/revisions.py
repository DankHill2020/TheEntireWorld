"""Request-local edit identities and narrow revisions against immutable source."""
from __future__ import annotations

import ast
import copy
import io
import tokenize
from dataclasses import dataclass
from pathlib import Path


def _slot(change):
    action = change.get("action")
    anchor = change.get("original_content" if action == "modify" else "target_symbol")
    if action == "ensure_import":
        anchor = (anchor, change.get("new_content"))
    elif action == "create":
        anchor = None
    elif action in {"insert_before_symbol", "insert_after_symbol"}:
        # Different declarations can be inserted at the same anchor.
        try:
            nodes = ast.parse(change["new_content"]).body
            identities = tuple(n.name for n in nodes)
        except (SyntaxError, AttributeError, ValueError):
            identities = change["new_content"]
        anchor = (anchor, identities)
    return Path(change["path"]), action, anchor


def merge_changes(previous, current):
    """Replay in the original order. Never treat a path as one mutable edit."""
    # A group can contain multiple insertions at one anchor. Match repeated
    # identical insertions first; never guess which of several changed slots
    # the model meant to replace.
    result = list(previous)
    slots = {}
    for i, row in enumerate(previous):
        slots.setdefault(_slot(row), []).append(i)
    for change in current:
        candidates = slots.get(_slot(change), [])
        matches = [i for i in candidates if result[i]["new_content"] == change["new_content"]]
        if matches or len(candidates) == 1:
            i = (matches or candidates)[0]
            candidates.remove(i)
            result[i] = change
        elif candidates:
            raise ValueError("Ambiguous repeated anchor. Supply distinct source anchors.")
        else:
            result.append(change)
    return copy.deepcopy(result)


_TYPES = ("str", "int", "float", "bool", "bytes", "dict", "list", "tuple", "set", "frozenset")


@dataclass(frozen=True)
class AnnotationRevision:
    source: str
    slots: tuple

    @classmethod
    def prepare(cls, source, errors):
        """Only fill absent annotations. Never rewrite the body to satisfy a signature check."""
        if not errors or not all("complete type hints are invalid or missing:" in str(e) for e in errors):
            return None
        try:
            tree = ast.parse(source)
        except (ValueError, SyntaxError):
            return None
        lines = source.splitlines(keepends=True)
        starts = [0]
        for line in lines:
            starts.append(starts[-1] + len(line))

        def offset(line, byte_col):
            return starts[line-1] + len(lines[line-1].encode()[:byte_col].decode())

        slots = []
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or fn in tree.body:
                continue
            prefix = f"{fn.name}@{fn.lineno}."
            args = fn.args
            for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]:
                if arg and not arg.annotation and arg.arg not in {"self", "cls"}:
                    slots.append((prefix + arg.arg, offset(arg.end_lineno, arg.end_col_offset), ": "))
            if not fn.returns:
                # The final header colon precedes the first statement, even for
                # multi-line signatures, annotations and lambda defaults.
                end = offset(fn.body[0].lineno, fn.body[0].col_offset)
                colon = max(starts[t.start[0]-1] + t.start[1] for t in tokens
                            if t.string == ":" and starts[t.start[0]-1] + t.start[1] < end)
                slots.append((prefix + "return", colon, " -> "))
        return cls(source, tuple(slots)) if slots else None

    def packet(self, task):
        properties = {name: {"type": "string", "enum": [*_TYPES, *(["None"] if name.endswith(".return") else []),
                                                       "undetermined"]} for name, _, _ in self.slots}
        return (task + "\n\n" + self.source,
                "Infer missing helper annotations only, from their definitions and uses. "
                "Return the requested fields. Use undetermined if no type fits.",
                {"type": "object", "properties": properties, "required": list(properties),
                 "additionalProperties": False})

    def apply(self, reply):
        if not isinstance(reply, dict) or set(reply) != {name for name, _, _ in self.slots}:
            raise ValueError("Incomplete annotations")
        result = self.source
        for name, at, sep in sorted(self.slots, key=lambda s: -s[1]):
            value = reply[name]
            if value not in _TYPES and not (value == "None" and sep == " -> "):
                raise ValueError("Unsupported or uncertain annotation")
            result = result[:at] + sep + value + result[at:]
        ast.parse(result)
        return result


@dataclass(frozen=True)
class MeasuredRevision:
    """Keep private observations separate from the source shown to a writer."""
    owner: str
    changes: tuple
    checks: tuple
    remaining: tuple

    def losses(self, target, implementation, observe, canonical):
        if target != self.owner:
            return ["owner changed"]
        lost = []
        for probe, args in self.checks:
            rows = observe(implementation, [probe], target)
            if (not rows or len(rows) != 1 or rows[0].arguments != args or
                    canonical(rows[0].observed) != canonical(probe["expected"])):
                lost.append(probe["clause"])
        return lost

    @classmethod
    def advance(cls, previous, target, changes, implementation, probes, remaining, observe, canonical):
        """Only advance to a revision with new measured coverage and every old observation intact."""
        if not target or (previous and previous.losses(target, implementation, observe, canonical)):
            return previous
        checks = list(previous.checks) if previous else []
        known = {args for _, args in checks}
        for probe in probes:
            if not probe.get("expected") or not probe.get("example"):
                continue
            rows = observe(implementation, [probe], target)
            if not rows or len(rows) != 1:
                continue
            row = rows[0]
            if row.arguments not in known and canonical(row.observed) == canonical(probe["expected"]):
                checks.append((copy.deepcopy(probe), row.arguments))
                known.add(row.arguments)
        if not checks or (previous and len(checks) == len(previous.checks)):
            return previous
        return cls(target, tuple(copy.deepcopy(changes)), tuple(checks), tuple(remaining))

    def scoped_edit(self):
        if len(self.changes) != 1:
            return None
        edit = self.changes[0]
        if edit.get("action") != "replace_symbol" or edit.get("target_symbol") != self.owner:
            return None
        return BodyRevision(edit["new_content"], self.remaining)


@dataclass(frozen=True)
class StatementRevision:
    """Bind a measured AST statement back to one unambiguous source span."""
    source: str
    remaining: tuple
    first: int
    last: int
    indent: str
    retry: str = ""

    @classmethod
    def prepare(cls, source, measured, issue):
        owner, = ast.parse(source).body
        matches = [s for s in ast.walk(owner) if isinstance(s, ast.stmt)
                   and type(s) is type(measured) and ast.dump(s) == ast.dump(measured)]
        if len(matches) != 1:
            return None
        node, = matches
        lines = source.splitlines()
        indent = lines[node.lineno - 1][:node.col_offset]
        tail = lines[node.end_lineno - 1].encode()[node.end_col_offset:].strip()
        if not node.col_offset or indent.strip() or tail and not tail.startswith(b"#"):
            return None
        return cls(source, (issue,), node.lineno, node.end_lineno, indent)

    def packet(self, task):
        import textwrap
        block = textwrap.dedent("\n".join(self.source.splitlines()[self.first - 1:self.last]))
        return ("\n\n".join([task, self.source, *self.remaining,
                "Replace only this statement and its body:\n" + block, self.retry]),
                "Supply the corrected Python block. Start at column zero. Use relative indentation. "
                "You can add initialization before the statement within the replacement. Preserve "
                "the surrounding variables and behavior. Handle the diagnosed condition as specified. "
                "No other code, comments, line numbers, declarations or tests.",
                {"type": "object", "required": ["replacement"], "additionalProperties": False,
                 "properties": {"replacement": {"type": "string", "minLength": 1}}})

    def apply(self, reply):
        import textwrap
        if not isinstance(reply, dict) or set(reply) != {"replacement"} or not isinstance(reply["replacement"], str):
            raise ValueError("Expected one replacement block")
        code = textwrap.dedent(reply["replacement"].strip("\n"))
        if not ast.parse(code).body:
            raise ValueError("Empty replacement")
        patched = BodyRevision(self.source, self.remaining).apply({"edits": [{
            "first": self.first, "last": self.last, "replacement": textwrap.indent(code, self.indent)}]})
        if ast.dump(ast.parse(patched)) == ast.dump(ast.parse(self.source)):
            raise ValueError("The failing statement was unchanged")
        return patched


@dataclass(frozen=True)
class LoopRevision(StatementRevision):
    """Retain the measured loop's condition, state transition and existing exits."""

    def packet(self, task):
        import textwrap
        block = textwrap.dedent("\n".join(self.source.splitlines()[self.first - 1:self.last]))
        return ("\n\n".join([task, self.source, *self.remaining,
                    "This loop stays in place:\n" + block, self.retry]),
                "Supply two Python insertions. setup runs immediately before this loop. "
                "guard runs at the top of each iteration before the existing statements. "
                "Use the reported repeated state to enforce the user's required termination "
                "or error behavior. Preserve all valid iterations. Start each insertion at "
                "column zero and indent its nested statements. No loop header or existing body.",
                {"type": "object", "required": ["setup", "guard"], "additionalProperties": False,
                 "properties": {"setup": {"type": "string"}, "guard": {"type": "string", "minLength": 1}}})

    def apply(self, reply):
        import textwrap
        if not isinstance(reply, dict) or reply.keys() != {"setup", "guard"}:
            raise ValueError("Expected setup and guard")
        block = textwrap.dedent("\n".join(self.source.splitlines()[self.first - 1:self.last]))
        loop, = ast.parse(block).body
        if not isinstance(loop, ast.While):
            raise ValueError("Stale loop")
        def statements(key):
            code = textwrap.dedent(reply[key].strip("\n"))
            tree = ast.parse(code)
            if any(isinstance(n, (ast.While, ast.For, ast.FunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom))
                   for n in ast.walk(tree)):
                raise ValueError("Return only initialization and the guard")
            return tree.body
        setup, guard = statements("setup"), statements("guard")
        if not guard or any(isinstance(s, (ast.Return, ast.Break, ast.Continue, ast.Raise)) for s in guard):
            raise ValueError("The guard must permit successful iterations")
        loop.body[:0] = guard
        return super().apply({"replacement": "\n".join(ast.unparse(s) for s in [*setup, loop])})


@dataclass(frozen=True)
class BodyRevision:
    """Apply nonoverlapping line edits to one measured declaration, never to another retry."""
    source: str
    remaining: tuple
    retry: str = ""

    def _bounds(self):
        fn, = ast.parse(self.source).body
        return fn.body[0].lineno, fn.end_lineno

    def packet(self, task):
        first, last = self._bounds()
        coords = {"type": "integer", "minimum": first, "maximum": last}
        edit = {"type": "object", "required": ["first", "last", "replacement"],
                "additionalProperties": False, "properties": {
                    "first": coords, "last": coords, "replacement": {"type": "string"}}}
        numbered = "\n".join(f"{i}|{s}" for i, s in enumerate(self.source.splitlines(), 1))
        return ("\n\n".join([task, numbered, "Revisit these requirements:", *self.remaining, self.retry]),
                "Repair only the affected lines of this partially working Python function. "
                "Use original inclusive line numbers, no overlap. Provide complete replacement "
                "lines with indentation and without numbers. Keep all other working logic intact.",
                {"type": "object", "required": ["edits"], "additionalProperties": False,
                 "properties": {"edits": {"type": "array", "minItems": 1, "items": edit}}})

    def apply(self, reply):
        if (not isinstance(reply, dict) or set(reply) != {"edits"} or
                not isinstance(reply["edits"], list) or not reply["edits"]):
            raise ValueError("Missing scoped edits")
        first, last = self._bounds()
        lines = self.source.splitlines(keepends=True)
        spans = []
        for edit in reply["edits"]:
            if not isinstance(edit, dict) or set(edit) != {"first", "last", "replacement"}:
                raise ValueError("Invalid edit fields")
            a, b, text = edit["first"], edit["last"], edit["replacement"]
            if type(a) != int or type(b) != int or not first <= a <= b <= last or not isinstance(text, str):
                raise ValueError("Invalid edit range")
            spans.append((a, b, text))
        boundary = last + 1
        for a, b, text in sorted(spans, reverse=True):
            if b >= boundary:
                raise ValueError("Overlapping revisions")
            lines[a-1:b] = [text.rstrip("\r\n") + "\n"] if text else []
            boundary = a
        result = "".join(lines)
        old, = ast.parse(self.source).body
        new, = ast.parse(result).body
        if type(new) is not type(old) or not isinstance(new, (ast.FunctionDef, ast.AsyncFunctionDef)):
            raise ValueError("Declaration changed")
        new.body = old.body
        if ast.dump(new) != ast.dump(old):
            raise ValueError("Signature changed")
        return result
