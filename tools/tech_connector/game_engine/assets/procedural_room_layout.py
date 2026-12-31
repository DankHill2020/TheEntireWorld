"""Seeded, corridor-free room layout for the native editor."""

from collections import defaultdict
from heapq import heappop, heappush
from random import Random


ROOM_LAYOUT_STAGES = (
    ("reserve", "Reserve the specified start and exit rooms", "Both reserved footprints fit without overlap"),
    ("partition", "Fill the grid with predefined rooms", "Each cell belongs to one authored footprint"),
    ("weight", "Find matching door sockets and assign seeded weights", "Each eligible room connection has a positive weight"),
    ("route", "Find the lowest-cost route to the exit", "The route uses matching sockets and has minimum total cost"),
    ("doors", "Open the matching doors along that route", "The route is traversable without added corridors"),
    ("branch", "Connect reachable side rooms", "At least one branch exists and the exit route stays unique"),
)


def preview_room_layout(spec, seed):
    """Place authored rectangles and connect their matching door sockets."""
    width, height = spec["size"]
    if any(type(n) is not int or not 1 <= n <= 32 for n in (width, height)) or width * height > 256:
        raise ValueError("Room preview supports up to 256 grid cells")
    if type(seed) is not int:
        raise ValueError("Specify an integer seed")
    catalog = spec["catalog"]
    if not 1 <= len(catalog) <= 32:
        raise ValueError("Use one to 32 room types")
    offsets = {"N": (0, -1, "S"), "E": (1, 0, "W"), "S": (0, 1, "N"), "W": (-1, 0, "E")}
    for name, definition in catalog.items():
        rw, rh = definition["size"]
        if any(type(n) is not int or not 1 <= n <= limit for n, limit in ((rw, width), (rh, height))):
            raise ValueError(f"Invalid room dimensions for {name}")
        authored = set()
        for sx, sy, direction in definition["sockets"]:
            dx, dy, _ = offsets[direction]
            if (type(sx) is not int or type(sy) is not int or not (0 <= sx < rw and 0 <= sy < rh)
                    or (0 <= sx+dx < rw and 0 <= sy+dy < rh) or (sx, sy, direction) in authored):
                raise ValueError(f"Invalid perimeter socket for {name}")
            authored.add((sx, sy, direction))

    def footprint(kind, x, y):
        rw, rh = catalog[kind]["size"]
        if type(x) is not int or type(y) is not int or not (0 <= x <= width-rw and 0 <= y <= height-rh):
            return ()
        return tuple((cx, cy) for cy in range(y, y+rh) for cx in range(x, x+rw))

    rng = Random(seed)
    rooms, used = [], set()
    for role in ("start", "exit"):
        room = spec["reserved"][role]
        kind, (x, y) = room["kind"], room["origin"]
        cells = footprint(kind, x, y)
        if not cells or used.intersection(cells):
            raise ValueError("Reserved start and exit must fit without overlap")
        used.update(cells)
        rooms.append({"id": role, "kind": kind, "origin": [x, y]})
    grid = [(x, y) for y in range(height) for x in range(width)]
    kinds = sorted(catalog)
    budget = 12000

    def complete():
        sockets, links = {}, set()
        for room in rooms:
            x, y = room["origin"]
            for sx, sy, d in catalog[room["kind"]]["sockets"]:
                sockets[x+sx, y+sy, d] = room["id"]
        for (x, y, d), a in sockets.items():
            dx, dy, reverse = offsets[d]
            b = sockets.get((x+dx, y+dy, reverse))
            if b and a != b:
                links.add(tuple(sorted((a, b))))
        adjacent = defaultdict(list)
        weighted = []
        for a, b in sorted(links):
            cost = rng.randint(1, 100)
            weighted.append([a, b, cost])
            adjacent[a].append((b, cost))
            adjacent[b].append((a, cost))
        dist, parent, queue = {"start": 0}, {}, [(0, "start")]
        while queue:
            cost, a = heappop(queue)
            if cost != dist[a]:
                continue
            for b, weight in adjacent[a]:
                if cost + weight < dist.get(b, float("inf")):
                    dist[b] = cost + weight
                    parent[b] = a
                    heappush(queue, (dist[b], b))
        if "exit" not in dist or len(dist) == 2:
            return None
        route = ["exit"]
        while route[-1] != "start":
            route.append(parent[route[-1]])
        route.reverse()
        # Trees grown from the route can add side rooms without reconnecting
        # either to the route or to another already-connected branch.
        doors = [list(edge) for edge in zip(route, route[1:])]
        work, seen = list(route), set(route)
        for a in work:
            for b, _ in adjacent[a]:
                if b not in seen:
                    seen.add(b)
                    work.append(b)
                    doors.append([a, b])
        if seen == set(route):
            return None
        return {"rooms": list(rooms), "start": "start", "exit": "exit", "route": route,
                "weighted_edges": weighted, "doors": doors}

    def place():
        nonlocal budget
        budget -= 1
        if budget < 0:
            raise ValueError("No usable layout within the preview search budget")
        if len(used) == len(grid):
            return complete()
        x, y = next(cell for cell in grid if cell not in used)
        choices = kinds[:]
        rng.shuffle(choices)
        for kind in choices:
            cells = footprint(kind, x, y)
            if not cells or used.intersection(cells):
                continue
            used.update(cells)
            rooms.append({"id": f"room_{len(rooms)}", "kind": kind, "origin": [x, y]})
            result = place()
            if result is not None:
                return result
            rooms.pop()
            used.difference_update(cells)
        return None

    result = place()
    if result is None:
        raise ValueError("Room catalog cannot tile this grid with a connected exit and a side branch")
    return result
