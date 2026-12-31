"""Keep current scene evidence and share repeated fields without changing the observations."""

from __future__ import annotations
import json


def _discard_conflicting_scene_inventory(candidates):
    """Live targeted reads take precedence over a polled scene inventory."""
    live = [row["value"] for row in candidates
            if row.get("kind") == "dcc_development_context"
            and isinstance(row.get("value"), dict) and row["value"].get("ok")]
    def conflicts(row):
        if row.get("source") != "continuous_bridge_inventory" or not isinstance(row.get("value"), dict):
            return False
        inventory = row["value"]
        identity = inventory.get("identity")
        if not isinstance(identity, dict):
            return False
        for observed in live:
            if observed.get("host") != inventory.get("host"):
                continue
            if observed.get("session_port") != inventory.get("session_port"):
                continue
            scene = observed.get("scene_identity")
            if isinstance(scene, dict) and any(
                identity[key] != scene[key] for key in ("pid", "file", "scene")
                if key in identity and key in scene
            ):
                return True
        return False
    return [row for row in candidates if not conflicts(row)]


def _share_scene_fields(packet):
    """Factor exact common observations only on the inference wire."""
    rows = [c for c in packet.get("context_candidates", [])
            if c.get("kind") == "dcc_development_context" and isinstance(c.get("value"), dict)]
    if len(rows) < 2 or "shared_scene_fields" in packet:
        return packet
    def encode(value):
        return json.dumps(value, default=str, separators=(",", ":"))
    shared = {k: v for k, v in rows[0]["value"].items()
              if all(k in row["value"] and encode(row["value"][k]) == encode(v)
                     for row in rows[1:])}
    if not shared:
        return packet
    ids = {id(row) for row in rows}
    compact = dict(packet, shared_scene_fields={
        "applies_to": "Merge these fields into every dcc_development_context value",
        "fields": shared})
    compact["context_candidates"] = [
        dict(row, value={k: v for k, v in row["value"].items() if k not in shared})
        if id(row) in ids else row for row in packet["context_candidates"]]
    return compact if len(encode(compact)) < len(encode(packet)) else packet


def _shared_scene_objects(objects):
    """Losslessly factor repeated observations on a model-only copy."""
    if not isinstance(objects, list) or len(objects) < 3 or not all(isinstance(x, dict) for x in objects):
        return objects
    varying = []
    def factor(values, path):
        first = values[0]
        if all(type(v) is dict and v.keys() == first.keys() for v in values):
            return {key: factor([v[key] for v in values], path + [key]) for key in first}
        if all(type(v) is list and len(v) == len(first) for v in values):
            return [factor(list(col), path + [i]) for i, col in enumerate(zip(*values))]
        representation = repr(first)
        if all(repr(v) == representation for v in values[1:]):
            return first
        varying.append([path, values])
        return None
    shared = factor(objects, [])
    if shared is None:
        return objects
    result = dict(object_count=len(objects), shared=shared, differences=varying,
                  encoding='For object i copy shared, then replace each [path, values] at path with values[i]. Array indexes start at zero.')
    def size(value):
        return len(json.dumps(value, default=str, separators=(",", ":")))
    return result if size(result) < size(objects) else objects


def _compact_observation_rows(value):
    """Encode repeated scene observations without touching the original binding."""
    from itertools import groupby
    if isinstance(value, dict):
        return {key: _compact_observation_rows(child) for key, child in value.items()}
    if not isinstance(value, list) or not value or not all(isinstance(row, dict) for row in value):
        return value
    rows = [_compact_observation_rows(row) for row in value]
    if len(rows) < 2:
        return rows
    groups = []
    for fields, group in groupby(rows, key=tuple):
        batch = list(group)
        columns, shared = {}, {}
        for field in fields:
            values = [row[field] for row in batch]
            first = repr(values[0])
            if all(repr(v) == first for v in values[1:]):
                shared[field] = values[0]
            else:
                columns[field] = values
        groups.append(dict(count=len(batch), shared=shared, columns=columns))
    compact = dict(groups_in_key_order=groups)
    return compact if len(json.dumps(compact, default=str)) < len(json.dumps(rows, default=str)) else rows
