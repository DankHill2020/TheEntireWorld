"""Route in logical cells and return waypoints in an authored 2D projection."""
import math

from jsonschema import Draft202012Validator, ValidationError

from ..runtime.waypoint_progress_service import WaypointDistanceIndex

_SCALAR = {"type": "number", "minimum": -1e7, "maximum": 1e7}
_VEC2 = {"type": "array", "minItems": 2, "maxItems": 2, "items": _SCALAR}
PROJECTED_GRID_ROUTE_SCHEMA = {
    "type": "object", "required": ["grid","origin","axis_x","axis_y","start","offset"],
    "additionalProperties": False,
    "properties": {
        "grid": {"type": "array", "minItems": 1, "maxItems": 128,
                 "items": {"type": "string", "pattern": "^[.#]{1,128}$"}},
        **dict.fromkeys(("origin","axis_x","axis_y","start","offset"),_VEC2),
        "sample_distances": {"type": "array", "maxItems": 64, "items": _SCALAR},
    },
}
_VALIDATOR = Draft202012Validator(PROJECTED_GRID_ROUTE_SCHEMA)


def preview_projected_grid_route(spec, route_query):
    try:
        _VALIDATOR.validate(spec)
    except ValidationError as exc:
        raise ValueError("Specify a bounded grid, 2D origin and axes, start and world offset.") from exc
    origin, u, v = (spec[key] for key in ("origin","axis_x","axis_y"))
    start, offset = spec["start"], spec["offset"]
    goal = [a+b for a,b in zip(start,offset)]
    if not all(math.isfinite(n) for point in (origin,u,v,start,goal) for n in point):
        raise ValueError("Projection and endpoint coordinates must be finite.")
    det = u[0]*v[1]-u[1]*v[0]
    if abs(det) <= 1e-9*math.hypot(*u)*math.hypot(*v):
        raise ValueError("Projection axes must span a stable 2D basis.")
    grid = spec["grid"]
    width,height = len(grid[0]),len(grid)

    def inverse(point):
        dx,dy = (a-b for a,b in zip(point,origin))
        coords = ((dx*v[1]-dy*v[0])/det,(u[0]*dy-u[1]*dx)/det)
        if not all(math.isfinite(v) and 0 <= v < bound for v,bound in zip(coords,(width,height))):
            raise ValueError("Projected route endpoint lies outside the grid.")
        return [math.floor(n) for n in coords]

    first,last = inverse(start),inverse(goal)
    route = route_query(grid,[1,1],first,last)
    result = {"ok":True,"schema":"tech_connector.projected_grid_route_preview.v1","start_cell":first,
              "goal_cell":last,"requested_goal":goal,"route":route,"waypoints":[],"samples":[]}
    if route["status"] != "success":
        return result

    def center(cell):
        x,y = cell
        return [o+(x+.5)*a+(y+.5)*b for o,a,b in zip(origin,u,v)]

    waypoints = [list(start)]
    # Within one convex projected tile the direct path is already clear.
    if first != last:
        for point in map(center,route["cells"]):
            if point != waypoints[-1]:
                waypoints.append(point)
    if goal != waypoints[-1]:
        waypoints.append(goal)
    result["waypoints"] = waypoints
    distances = spec.get("sample_distances") or []
    if len(waypoints)==1:
        result["travel_length"] = 0.0
        if any(not math.isfinite(value) for value in distances):
            raise ValueError("Sample distance must be finite.")
        result["samples"] = [{"distance":0.0,"position":list(start)} for _ in distances]
    else:
        index = WaypointDistanceIndex(waypoints)
        result["travel_length"] = index.length
        for sample in distances:
            dist, xy, _ = index.sample(sample)
            result["samples"].append({"distance":dist,"position":list(xy)})
    return result
