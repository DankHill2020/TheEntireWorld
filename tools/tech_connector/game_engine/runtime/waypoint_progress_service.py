"""Reusable distance-to-position queries for ordered 2D gameplay paths."""
from bisect import bisect_right
from itertools import pairwise
import math

from jsonschema import Draft202012Validator, ValidationError

_NUMBER = {"type": "number", "minimum": -1e9, "maximum": 1e9}
_VEC = {"type": "array", "minItems": 2, "maxItems": 2, "items": _NUMBER}
_ID = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_-]{0,47}$"}
WAYPOINT_PROGRESS_SCHEMA = {
    "type": "object", "required": ["waypoints", "agents"],
    "additionalProperties": False,
    "properties": {
        "waypoints": {"type": "array", "minItems": 2, "maxItems": 1024, "items": _VEC},
        "agents": {"type": "array", "minItems": 1, "maxItems": 256, "items": {
            "type": "object", "required": ["id", "distance"], "additionalProperties": False,
            "properties": {"id": _ID, "distance": _NUMBER}}},
        "tower": {"type": "object", "required": ["center", "radius"], "additionalProperties": False,
                  "properties": {"center": _VEC, "radius": {"type": "number", "minimum": 0, "maximum": 1e9}}},
    },
}
_VALIDATOR = Draft202012Validator(WAYPOINT_PROGRESS_SCHEMA)


class WaypointDistanceIndex:
    """Compile segment lengths once, then sample by binary search."""

    __slots__ = ("points", "segments", "ends", "length")

    def __init__(self, points):
        self.points = tuple((float(x), float(y)) for x,y in points)
        if len(self.points) < 2 or not all(math.isfinite(v) for point in self.points for v in point):
            raise ValueError("A waypoint path requires at least two finite positions.")
        segments, ends, length = [], [], 0.0
        for i,(start,end) in enumerate(pairwise(self.points)):
            span = math.dist(start,end)
            if span == 0:
                continue
            next_end = length + span
            if not math.isfinite(next_end) or next_end <= length:
                raise ValueError("Waypoint lengths exceed numeric precision.")
            segments.append((i,length,span))
            ends.append(next_end)
            length = next_end
        if not segments:
            raise ValueError("A waypoint path needs at least one nonzero segment.")
        self.segments,self.ends,self.length = tuple(segments),tuple(ends),length

    def sample(self, progress):
        if type(progress) not in (float,int) or not math.isfinite(progress):
            raise ValueError("Progress must be finite.")
        progress = max(0.0, min(progress,self.length))
        if progress == self.length:
            return progress,self.points[-1],self.segments[-1][0]
        segment, start_distance, span = self.segments[bisect_right(self.ends,progress)]
        t = (progress-start_distance)/span
        start,end = self.points[segment:segment+2]
        return progress,tuple(a+(b-a)*t for a,b in zip(start,end)),segment


def preview_waypoint_progress(spec):
    try:
        _VALIDATOR.validate(spec)
    except ValidationError as exc:
        raise ValueError("Specify a bounded waypoint route, agents and optional circular tower range.") from exc
    ids = {agent["id"] for agent in spec["agents"]}
    if len(ids) != len(spec["agents"]):
        raise ValueError("Agent IDs must be unique.")
    tower = spec.get("tower")
    if tower is not None and not all(map(math.isfinite, (*tower["center"],tower["radius"]))):
        raise ValueError("Tower range needs finite values.")
    path = WaypointDistanceIndex(spec["waypoints"])
    sampled, front, back = [], None, None
    for agent in spec["agents"]:
        distance,xy,segment = path.sample(agent["distance"])
        inside = tower is None or math.dist(tower["center"],xy) <= tower["radius"]
        row = {"id":agent["id"],"distance":distance,"position":list(xy),"segment":segment,"in_range":inside}
        sampled.append(row)
        if inside:
            # Both rankings break equal clamped progress by stable ID.
            if front is None or (-distance,row["id"]) < (-front["distance"],front["id"]):
                front = row
            if back is None or (distance,row["id"]) < (back["distance"],back["id"]):
                back = row
    return {"ok":True,"schema":"tech_connector.waypoint_progress_preview.v1",
            "length":path.length,"nonzero_segments":len(path.segments),"agents":sampled,
            "front_in_range":front["id"] if front else None,"back_in_range":back["id"] if back else None}
