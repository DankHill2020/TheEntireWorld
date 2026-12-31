"""Read-only rehearsal for authored, non-spatial portal navigation."""

from heapq import heappop, heappush

from jsonschema import Draft202012Validator


_ID = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_-]{0,47}$"}
_NAMES = {"type": "array", "uniqueItems": True, "maxItems": 48, "items": _ID}


def _object(fields, required):
    return {"type": "object", "properties": fields, "required": required, "additionalProperties": False}


def _rows(schema, minimum, maximum):
    return {"type": "array", "items": schema, "minItems": minimum, "maxItems": maximum}


PORTAL_REHEARSAL_SCHEMA = _object(
    {
        "rooms": {**_NAMES, "minItems": 2},
        "exterior": _ID,
        "portals": _rows(_object({"id": _ID, "from": _ID, "to": _ID,
                                  "cost": {"type": "integer", "minimum": 1, "maximum": 10000}},
                                 ["id", "from", "to", "cost"]), 1, 96),
        "actors": _rows(_object({"id": _ID, "room": _ID, "goal": _ID},
                                ["id", "room", "goal"]), 1, 24),
        "squad": {**_NAMES, "minItems": 1, "maxItems": 24},
        "proposals": _rows(_object(
            {"observed": _NAMES, "changes": _rows({
                **_object({"portal": _ID, "to": _ID, "enabled": {"type": "boolean"}}, ["portal"]),
                "anyOf": [{"required": ["to"]}, {"required": ["enabled"]}],
            }, 1, 12)}, ["observed", "changes"]), 1, 16),
    },
    ["rooms", "exterior", "portals", "actors", "squad", "proposals"],
)
PORTAL_REHEARSAL_SCHEMA["x-id-references"] = {
    "rooms.*": ["exterior", "portals.*.from", "portals.*.to", "actors.*.room", "actors.*.goal",
                "proposals.*.observed.*", "proposals.*.changes.*.to"],
    "actors.*.id": ["squad.*"],
    "portals.*.id": ["proposals.*.changes.*.portal"],
}
_VALIDATOR = Draft202012Validator(PORTAL_REHEARSAL_SCHEMA)


def _unique(rows):
    values = {row["id"]: row for row in rows}
    if len(values) != len(rows):
        raise ValueError("Portal and actor IDs must be unique within their own lists.")
    return values


def _resolve(rooms, portals, actors, squad, exterior, revision):
    neighbors = {room: [] for room in rooms}
    for link in portals.values():
        if link["enabled"]:
            a, b, key, cost = link["from"], link["to"], link["id"], link["cost"]
            neighbors[a].append((b, key, cost))
            neighbors[b].append((a, key, cost))

    # One reverse shortest-path field per distinct destination, independent of
    # where rooms happen to be placed in the rendered level.
    fields = {}

    def path(start, goal):
        if goal not in fields:
            dist, queue = {goal: 0}, [(0, goal)]
            while queue:
                value, room = heappop(queue)
                if value != dist[room]:
                    continue
                for origin, _, cost in neighbors[room]:
                    total = value + cost
                    if origin not in dist or total < dist[origin]:
                        dist[origin] = total
                        heappush(queue, (total, origin))
            fields[goal] = dist
        d = fields[goal]
        if start not in d:
            return {"rooms": [], "portals": [], "cost": None, "revision": revision}
        room, route, links = start, [start], []
        while room != goal:
            origin, link, _ = min(
                (a, b, c) for a, b, c in neighbors[room] if a in d and d[a] + c == d[room]
            )
            room = origin
            links.append(link)
            route.append(room)
        return {"rooms": route, "portals": links, "cost": d[start], "revision": revision}

    routes = {key: path(actor["room"], actor["goal"]) for key, actor in actors.items()}
    exits = [key for key in squad if path(actors[key]["room"], exterior)["cost"] is not None]
    return {"revision": revision, "occupancy": {key: actor["room"] for key, actor in actors.items()},
            "portals": list(portals.values()), "routes": routes, "squad_with_exit": exits}


def preview_portal_navigation(spec):
    """Rehearse portal changes without moving actors or writing to a project."""
    if error := next(_VALIDATOR.iter_errors(spec), None):
        at = ".".join(map(str, error.absolute_path)) or "spec"
        raise ValueError(f"Invalid portal navigation input at {at}: {error.message}")
    rooms, exterior, squad = set(spec["rooms"]), spec["exterior"], spec["squad"]
    portals = {key: {**row, "enabled": True} for key, row in _unique(spec["portals"]).items()}
    actors = _unique(spec["actors"])
    if exterior not in rooms or not set(squad) <= actors.keys():
        raise ValueError("The exterior and every squad actor must refer to declared IDs.")
    if any(not {p["from"], p["to"]} <= rooms or p["from"] == p["to"] for p in portals.values()):
        raise ValueError("Portal endpoints must be distinct declared rooms.")
    if any(not {a["room"], a["goal"]} <= rooms for a in actors.values()):
        raise ValueError("Actor rooms and goals must be declared.")
    # Validate inputs for the entire rehearsal first so typos never appear as
    # simulated rejection/approval decisions.
    for phase in spec["proposals"]:
        changes = phase["changes"]
        ids = [c["portal"] for c in changes]
        if len(set(ids)) != len(ids) or not set(ids) <= portals.keys() or not set(phase["observed"]) <= rooms:
            raise ValueError("Each proposal needs distinct declared portals and declared observed rooms.")
        if any("to" in c and (c["to"] not in rooms or c["to"] == portals[c["portal"]]["from"]) for c in changes):
            raise ValueError("Retargeted portal endpoints must be distinct declared rooms.")

    current = _resolve(rooms, portals, actors, squad, exterior, 0)
    if not current["squad_with_exit"]:
        raise ValueError("At least one squad member must have an exit before the rehearsal.")
    initial, history = current, []
    for phase in spec["proposals"]:
        candidate = portals.copy()
        affected = set()
        for change in phase["changes"]:
            key = change["portal"]
            old = portals[key]
            new = {**old, **{field: change[field] for field in ("enabled", "to") if field in change}}
            if old != new:
                affected.update((old["from"], old["to"], new["to"]))
                candidate[key] = new
        previous, decision = current["revision"], "unchanged"
        if affected:
            if exterior in affected:
                decision = "exterior_locked"
            elif affected.intersection(phase["observed"]):
                decision = "room_observed"
            else:
                projected = _resolve(rooms, candidate, actors, squad, exterior, previous + 1)
                if not projected["squad_with_exit"]:
                    decision = "would_trap_squad"
                else:
                    decision, portals, current = "accepted", candidate, projected
        history.append({"decision": decision, "affected_rooms": sorted(affected),
                        "invalidated_revision": previous if decision == "accepted" else None,
                        "state": current})
    return {"initial": initial, "portal_navigation_rehearsal": history}
