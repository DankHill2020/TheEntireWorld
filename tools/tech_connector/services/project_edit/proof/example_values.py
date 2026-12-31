"""Read example inputs and predicted results while preserving their Python types."""

from __future__ import annotations

import ast


def normalize_example_input(text):
    """Compare probe syntax without executing it or relying on whitespace and quoting."""
    stripped = text.strip().removeprefix(">>> ").strip()
    try:
        return ast.dump(ast.parse(stripped, mode="eval"))
    except (ValueError, SyntaxError, RecursionError):
        return stripped


def build_expected_mapping(entries):
    parts = []
    for pair in entries:
        if not isinstance(pair, dict) or set(pair) != {"key", "value"}:
            raise ValueError("Invalid predicted mapping entry")
        for field in pair.values():
            if read_example_value(field)[0] == "exception":
                raise ValueError("Expected literal mapping entries")
        parts.append(pair["key"] + ": " + pair["value"])
    expected = "{" + ", ".join(parts) + "}"
    if len(read_example_value(expected)[1]) != len(entries):
        raise ValueError("Ambiguous predicted mapping")
    return expected


def read_example_value(value):
    """Compare small literal values without evaluating code or equating True and 1."""
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 360:
        raise ValueError("Incomplete value")
    if value.strip() in {"ValueError", "KeyError", "TypeError", "IndexError", "RuntimeError",
                         "ZeroDivisionError", "OverflowError", "AttributeError", "StopIteration"}:
        return "exception", value.strip()
    try:
        tree = ast.parse(value.strip(), mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 150:
            raise ValueError("Oversized value")
        def unpack(node, depth=0):
            if depth > 12:
                raise ValueError("Deeply nested value")
            if isinstance(node, (ast.List, ast.Tuple)):
                return type(node).__name__, tuple(unpack(item,depth+1) for item in node.elts)
            if isinstance(node, ast.Set):
                # Preserve element types, ignore display order, and reject
                # values Python would silently coalesce (e.g. True and 1).
                items = frozenset(unpack(item, depth+1) for item in node.elts)
                if len(ast.literal_eval(node)) != len(node.elts):
                    raise ValueError("Ambiguous set members")
                return "set", items
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "set" and not node.args and not node.keywords):
                return "set", frozenset()
            if isinstance(node, ast.Dict):
                # Keep order (including when it is a requirement). Reject duplicate keys.
                entries = tuple((unpack(k,depth+1),unpack(v,depth+1))
                                for k,v in zip(node.keys,node.values))
                if len(entries) != len(ast.literal_eval(node)):
                    raise ValueError("Ambiguous dictionary keys")
                return "dict", entries
            if isinstance(node, ast.Constant) or (
                isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub,ast.UAdd))
                and isinstance(node.operand,ast.Constant)
            ):
                v = ast.literal_eval(node)
                if type(v) in (int, str, bool, type(None)) or (
                    type(v) is float and float("-inf") < v < float("inf")
                ):
                    return type(v).__name__, v
            raise ValueError("Requires semantic review")
        return unpack(tree.body)
    except (ValueError, TypeError, SyntaxError, RecursionError, OverflowError) as exc:
        raise ValueError("Not a small data literal") from exc


def expected_result_fields(fields):
    return {"type":"object", "required":list(fields), "additionalProperties":False,
            "properties":dict.fromkeys(fields, {"type":"string", "minLength":1})}


def combine_result_fields(fields, parts):
    if not isinstance(parts, dict) or parts.keys() != set(fields):
        raise ValueError("Incomplete return fields")
    # Parse each slot separately. Never let one literal supply multiple fields.
    items = []
    for key in fields:
        value = parts[key]
        read_example_value(value)
        items.append(ast.parse(value.strip(), mode="eval").body)
    return ast.unparse(ast.Tuple(elts=items, ctx=ast.Load()))


def choose_list_item_type(param, index, previous, types):
    """Choose a JSON element shape for one probe, without inferring a project API."""
    hint = param.annotation
    if isinstance(hint, ast.Subscript):
        if (isinstance(hint.value, ast.Name) and hint.value.id == "list"
                and isinstance(hint.slice, ast.Name)):
            return types.get(hint.slice.id)
        return None
    if not isinstance(hint, ast.Name) or hint.id != "list":
        return None
    # For unparameterized lists, reuse only an unambiguous scalar shape from
    # validated calls. Keep nested and mixed Python containers lossless.
    shapes = set()
    for probe in previous:
        try:
            call = ast.parse(probe["example"].strip().removeprefix(">>> ").strip(), mode="eval").body
            item = (call.args[index] if index < len(call.args)
                    else next(k.value for k in call.keywords if k.arg == param.arg))
            if not isinstance(item, ast.List):
                return None
            shapes.update(type(ast.literal_eval(element)).__name__ for element in item.elts)
        except (AttributeError, KeyError, SyntaxError, ValueError, StopIteration, RecursionError):
            return None
    return types.get(next(iter(shapes))) if len(shapes) == 1 else None


def choose_record_format(param, index, previous, types):
    """Choose an encoding for new examples only. Never reinterpret existing predictions."""
    if not isinstance(param.annotation, ast.Name) or param.annotation.id != "list":
        return None
    shape = None
    for probe in previous:
        try:
            call = ast.parse(probe["example"].strip().removeprefix(">>> ").strip(), mode="eval").body
            item = (call.args[index] if index < len(call.args)
                    else next(k.value for k in call.keywords if k.arg == param.arg))
            if not isinstance(item, ast.List):
                return None
            for row in item.elts:
                if not isinstance(row, (ast.List, ast.Tuple)) or not 1 <= len(row.elts) <= 12:
                    return None
                kinds = {types.get(type(ast.literal_eval(v)).__name__) for v in row.elts}
                if None in kinds or len(kinds) != 1:
                    return None
                current = (tuple if isinstance(row, ast.Tuple) else list, len(row.elts), kinds.pop())
                if shape is not None and shape != current:
                    return None
                shape = current
        except (AttributeError, KeyError, SyntaxError, ValueError, StopIteration, RecursionError, TypeError):
            return None
    return shape


class _ProbeShapeError(ValueError):
    """A new test datum conflicts with its requested representation."""


def is_list_annotation(annotation):
    base = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    return isinstance(base, ast.Name) and base.id == "list"
