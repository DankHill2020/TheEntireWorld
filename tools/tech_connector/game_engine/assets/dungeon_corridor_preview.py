"""Preview a minimal corridor graph while preserving entrance distances."""
from collections import deque

from jsonschema import Draft202012Validator, ValidationError


_ROOM = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_-]{0,47}$"}
DUNGEON_CORRIDOR_SCHEMA = {
    "type": "object", "required": ["rooms", "corridors", "entrance"], "additionalProperties": False,
    "properties": {
        "rooms": {"type": "array", "minItems": 2, "maxItems": 256, "uniqueItems": True, "items": _ROOM},
        "corridors": {"type": "array", "minItems": 1, "maxItems": 2048, "items": {
            "type": "array", "minItems": 2, "maxItems": 2, "items": _ROOM}},
        "entrance": _ROOM,
    },
}
_VALIDATOR = Draft202012Validator(DUNGEON_CORRIDOR_SCHEMA)


def preview_dungeon_corridors(spec):
    """Select an unweighted breadth-first spanning tree from existing corridors."""
    try:
        _VALIDATOR.validate(spec)
    except ValidationError as exc:
        raise ValueError("Supply a bounded room list, undirected corridor pairs, and one entrance.") from exc
    entrance = spec["entrance"]
    neighbors = {room: [] for room in spec["rooms"]}
    if entrance not in neighbors:
        raise ValueError("The entrance must name an authored room.")
    original = set()
    for a, b in spec["corridors"]:
        if a not in neighbors or b not in neighbors or a == b:
            raise ValueError("Corridors must connect two different existing rooms.")
        edge = tuple(sorted((a, b)))
        if edge in original:
            raise ValueError("Duplicate undirected corridor.")
        original.add(edge)
        neighbors[a].append(b)
        neighbors[b].append(a)

    # A BFS tree has the fewest possible edges and keeps the original room
    # distances from the entrance. Sorted neighbors make equal choices stable.
    distances, kept = {entrance: 0}, set()
    queue = deque([entrance])
    while queue:
        room = queue.popleft()
        for child in sorted(neighbors[room]):
            if child in distances:
                continue
            distances[child] = distances[room] + 1
            kept.add(tuple(sorted((room, child))))
            queue.append(child)
    if len(distances) != len(neighbors):
        raise ValueError("The authored corridor graph does not connect every room.")
    depth = max(distances.values())
    farthest = sorted(room for room, distance in distances.items() if distance == depth)
    return {"ok": True, "schema": "tech_connector.dungeon_corridor_preview.v1", "entrance": entrance,
            "kept_corridors": sorted(map(list, kept)), "removed_corridors": sorted(map(list, original - kept)),
            "entrance_distances": dict(sorted(distances.items())), "farthest_rooms": farthest,
            "suggested_goal": farthest[0]}
