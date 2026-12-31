"""Preview off-grid solid obstacles without editing the authored navigation map."""
from collections import Counter
import math

from jsonschema import Draft202012Validator, ValidationError

_ID = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_-]{0,47}$"}
_CELL = {"type": "array", "minItems": 2, "maxItems": 2,
         "items": {"type": "integer", "minimum": 0, "maximum": 63}}
_POINT = {**_CELL, "items": {"type": "number", "minimum": -128, "maximum": 128}}
DYNAMIC_GRID_OBSTACLE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["grid", "start", "goal", "obstacles", "destroy"],
    "properties": {
        "grid": {"type": "array", "minItems": 1, "maxItems": 64,
                 "items": {"type": "string", "pattern": "^[.#]{1,64}$"}},
        "start": _CELL, "goal": _CELL,
        "obstacles": {"type": "array", "minItems": 1, "maxItems": 64, "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "min", "max"],
            "properties": {"id": _ID, "min": _POINT, "max": _POINT}}},
        "destroy": {"type": "array", "maxItems": 16, "uniqueItems": True, "items": _ID},
    },
}
_VALIDATOR = Draft202012Validator(DYNAMIC_GRID_OBSTACLE_SCHEMA)


def preview_dynamic_grid_obstacles(spec, route_query):
    """Replan after removal using the editor's existing grid route solver."""
    try:
        _VALIDATOR.validate(spec)
    except ValidationError as exc:
        raise ValueError("Use a bounded obstacle grid, cells, boxes, and ordered destroy events.") from exc
    grid = spec["grid"]
    width, height = len(grid[0]), len(grid)
    if any(len(line) != width for line in grid):
        raise ValueError("The authored grid must be rectangular.")
    if any(x >= width or y >= height for x, y in (spec["start"], spec["goal"])):
        raise ValueError("Choose start and goal cells inside the grid.")
    occupied, obstacles = Counter(), {}
    for row in spec["obstacles"]:
        name, (left, top), (right, bottom) = row["id"], row["min"], row["max"]
        if (name in obstacles or not all(map(math.isfinite, (left, top, right, bottom)))
                or left >= right or top >= bottom):
            raise ValueError("Each solid obstacle needs a unique ID and finite, nonempty bounds.")
        # Strictly positive overlap. An edge touching an adjacent tile does not block it.
        tiles = [(x, y) for y in range(max(0, math.floor(top)), min(height, math.ceil(bottom)))
                 for x in range(max(0, math.floor(left)), min(width, math.ceil(right)))]
        obstacles[name] = tiles
        occupied.update(tiles)
    if not set(spec["destroy"]) <= obstacles.keys():
        raise ValueError("Destroy events must identify existing solid obstacles.")
    stages = []
    for removed in [None, *spec["destroy"]]:
        if removed is not None:
            for cell in obstacles.pop(removed):
                occupied[cell] -= 1
                if not occupied[cell]:
                    del occupied[cell]
        rows = ["".join("#" if (x, y) in occupied else c for x, c in enumerate(row))
                for y, row in enumerate(grid)]
        route = route_query(rows, [1, 1], spec["start"], spec["goal"])
        stages.append({"removed": removed, "intact": sorted(obstacles),
                       "obstacle_cells": sorted([x, y] for x, y in occupied),
                       "grid": rows, "route": route})
    return {"ok": True, "schema": "tech_connector.dynamic_grid_obstacle_preview.v1",
            "base_grid": list(grid), "stages": stages}
