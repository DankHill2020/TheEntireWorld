"""Rehearse offscreen tile simulation independently of rendered residency."""

from collections import deque
import json

from tech_connector.game_engine.runtime.world_streaming_runtime_service import (
    StreamingCellState, StreamingSource, WorldStreamingRuntime,
)


def _integer(low, high):
    return {"type": "integer", "minimum": low, "maximum": high}


def _array(item, low, high):
    return {"type": "array", "items": item, "minItems": low, "maxItems": high}


def _record(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


_POINT = _array(_integer(0, 255), 2, 2)
CHUNK_PERSISTENCE_SCHEMA = _record(
    chunks=_array(_integer(1, 8), 2, 2),
    player=_array(_POINT, 2, 64),
    animal=_record(start=_POINT, goal=_POINT, tiles_per_tick=_integer(1, 16)),
    obstacles=_array(_POINT, 0, 2048),
    floods=_array(_record(tick=_integer(1, 64), tile=_POINT, depth=_integer(0, 100)), 0, 128),
    track_lifetime=_integer(1, 32),
    checkpoint_after_tick=_integer(1, 64),
)
CHUNK_SIZE = 32


def _route(start, goal, blocked, width, height):
    pending = deque([start])
    parent = {start: None}
    while pending:
        x, y = cell = pending.popleft()
        if cell == goal:
            break
        for neighbor in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if (neighbor not in parent and neighbor not in blocked
                    and 0 <= neighbor[0] < width and 0 <= neighbor[1] < height):
                parent[neighbor] = cell
                pending.append(neighbor)
    if goal not in parent:
        raise ValueError("The animal goal is unreachable in the supplied navigation data.")
    path = []
    at = goal
    while at is not None:
        path.append(at)
        at = parent[at]
    return path[::-1]


def _chunk(tile):
    return (tile[0] // CHUNK_SIZE, tile[1] // CHUNK_SIZE)


def _chunk_id(tile):
    return "{}:{}".format(*_chunk(tile))


def _residency(cx, cy):
    return WorldStreamingRuntime([
        StreamingCellState(f"{x}:{y}", (x * CHUNK_SIZE, y * CHUNK_SIZE,
            (x + 1) * CHUNK_SIZE, (y + 1) * CHUNK_SIZE), 1.0)
        for y in range(cy) for x in range(cx)
    ], maximum_loaded_cells=9, memory_mb=9.0, maximum_requests=9,
        unload_hysteresis_frames=0, preload_seconds=0)


def _visible_sources(tile, cx, cy):
    center_x, center_y = _chunk(tile)
    return [
        StreamingSource(f"{x}:{y}", ((x + .5) * CHUNK_SIZE, (y + .5) * CHUNK_SIZE), 0)
        for y in range(max(0, center_y - 1), min(cy, center_y + 2))
        for x in range(max(0, center_x - 1), min(cx, center_x + 2))
    ]


def _validate(spec):
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(CHUNK_PERSISTENCE_SCHEMA)
    if error := next(validator.iter_errors(spec), None):
        raise ValueError(f"Invalid chunk scenario at {list(error.absolute_path)}: {error.message}")
    cx, cy = spec["chunks"]
    def tile(point):
        x, y = point
        if x >= cx * CHUNK_SIZE or y >= cy * CHUNK_SIZE:
            raise ValueError("Every supplied tile must be inside the authored chunk bounds.")
        return (x, y)
    players = [tile(p) for p in spec["player"]]
    blocked = {tile(p) for p in spec["obstacles"]}
    start, goal = (tile(spec["animal"][key]) for key in ("start", "goal"))
    if blocked.intersection([start, goal, *players]):
        raise ValueError("The animal or player starts, ends, or visits a blocked tile.")
    if spec["checkpoint_after_tick"] >= len(players):
        raise ValueError("The checkpoint needs at least one following tick for a resume test.")
    floods = {}
    for event in spec["floods"]:
        at, tick = tile(event["tile"]), event["tick"]
        if tick > len(players) or at in floods.setdefault(tick, {}):
            raise ValueError("Water changes must name a unique tile per tick inside the rehearsal.")
        floods[tick][at] = event["depth"]
    return (cx, cy), players, blocked, start, goal, floods


def preview_chunk_persistence(spec):
    """Compare uninterrupted play and checkpoint resume without writing a project."""
    (cx, cy), players, blocked, start, goal, floods = _validate(spec)
    route = _route(start, goal, blocked, cx * CHUNK_SIZE, cy * CHUNK_SIZE)
    speed = spec["animal"]["tiles_per_tick"]
    age = spec["track_lifetime"]
    split = spec["checkpoint_after_tick"]

    def simulate(first, last, checkpoint=None):
        state = json.loads(checkpoint) if checkpoint else {"tile": list(start), "tracks": [], "flood": []}
        if checkpoint:
            assert state["tick"] == first - 1
        at = tuple(state["tile"])
        traveled = route.index(at)
        marks = {tuple(row[0]): row[1] for row in state["tracks"]}
        water = {tuple(row[0]): row[1] for row in state["flood"]}
        renderer = _residency(cx, cy)
        stages = []
        for tick in range(first, last + 1):
            resident = renderer.tick(_visible_sources(players[tick - 1], cx, cy)).resident
            marks = {position: expiry for position, expiry in marks.items() if tick < expiry}
            stop = min(traveled + speed, len(route) - 1)
            passed = route[traveled + 1:stop + 1]
            for cell in passed:
                marks[cell] = tick + age
            traveled = stop
            at = route[traveled]
            for cell, depth in floods.get(tick, {}).items():
                if depth:
                    water[cell] = depth
                else:
                    water.pop(cell, None)
            stages.append({
                "tick": tick, "resident_chunks": resident, "animal": at, "traveled": passed,
                "offscreen_steps": sum(_chunk_id(cell) not in resident for cell in passed),
                "active_tracks": sorted(marks),
                "visible_tracks": sorted(cell for cell in marks if _chunk_id(cell) in resident),
                "flood": sorted(water.items()),
                "visible_flood": sorted((cell, depth) for cell, depth in water.items() if _chunk_id(cell) in resident),
            })
        checkpoint = json.dumps({"tick": last, "tile": at, "tracks": sorted(marks.items()),
                                 "flood": sorted(water.items())}, separators=(",", ":"), sort_keys=True)
        return stages, checkpoint

    full, final = simulate(1, len(players))
    before, checkpoint = simulate(1, split)
    restored, resumed = simulate(split + 1, len(players), checkpoint)
    return {"ok": True, "chunk_size": CHUNK_SIZE, "resident_chunk_budget": 9,
            "route": route, "frames": full, "checkpoint": json.loads(checkpoint),
            "checkpoint_bytes": len(checkpoint.encode()), "checkpoint_resume_matches": before + restored == full and resumed == final,
            "offscreen_steps": sum(frame["offscreen_steps"] for frame in full),
            "scope": "Read-only tile and state rehearsal. No level is saved, no meshes are loaded, and flood depth changes are supplied events."}
