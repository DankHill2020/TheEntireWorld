"""Lossless grouping of repeated fields for blind arithmetic review.

Input contains only destinations. Group by call and structural path, never by
the writer's numbers. A formula must expand to the original individual field
IDs before the normal dependency, arithmetic and semantic checks run.
"""
from __future__ import annotations

import re


def grouped_destinations(fields, width):
    """Find dense columns in arrays of records, keeping names and field IDs."""
    # When a single ordinary review fits, preserve the flat field identities.
    # Mixing independent writers can also turn a reference to a later object
    # into a reference to the first element of the preceding column.
    if len(fields) <= width or len({path.partition(".")[0] for _, path in fields.values()}) != 1:
        return fields, {}
    columns = {}
    for key, (target, path) in fields.items():
        match = re.fullmatch(r"([^\[\]]+)\[(\d+)\](\..+)", path)
        if not match:
            continue
        prefix, ordinal, suffix = match.groups()
        columns.setdefault((prefix, suffix), []).append((int(ordinal), key, target))

    if len({prefix for prefix, _ in columns}) != 1:
        return fields, {}
    groups = {}
    wire = {}
    members = set()
    for (prefix, suffix), column in columns.items():
        if len(column) < 4 or any(index != i for i, (index, _, _) in enumerate(column)):
            continue
        symbol = f"s{len(groups)}"
        keys = [key for _, key, _ in column]
        groups[symbol] = keys
        wire[symbol] = {"path": prefix + "[i]" + suffix,
                        "labels": [label for _, _, label in column], "ids": keys}
        members.update(keys)
    wire.update((k, v) for k, v in fields.items() if k not in members)
    if len(fields) - len(wire) < 8 or len(wire) > width:
        return fields, {}
    return wire, groups


def series_schema(groups, prefix, names, scalar):
    """Permit a shared rule or an exact-length list for nonuniform columns."""
    formula = {"type": "string", "pattern": prefix + "([0-9. +*/()i-]|" + "|".join(names) + ")+$"}
    return {symbol: {"oneOf": [formula, {
        "type": "array", "items": scalar, "minItems": len(keys), "maxItems": len(keys)
    }]} for symbol, keys in groups.items()}


def expand_series(values, groups):
    """Bind i to each record position. Individual overrides use ordinary fields."""
    if not groups:
        return values
    result = {}
    for key, value in values.items():
        if key not in groups:
            result[key] = value
            continue
        members = groups[key]
        if isinstance(value, str):
            clause, separator, expression = value.partition(":")
            if not separator or len(expression) > 80:
                raise ValueError("Invalid numeric column formula")
            value = [clause + ":" + re.sub(r"(?<![\w.])i(?![\w.])", str(i), expression)
                     for i in range(len(members))]
        if not isinstance(value, list) or len(value) != len(members):
            raise ValueError("Incomplete numeric column")
        result.update(zip(members, value))
    return result
