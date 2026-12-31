"""Bounded, read-only rehearsal for cooperative movement on one time axis."""

from heapq import heappop, heappush
from math import ceil, dist, hypot, isfinite
from itertools import count

from jsonschema import Draft202012Validator


def _obj(fields, required):
    return {"type": "object", "properties": fields, "required": required, "additionalProperties": False}


def _arr(items, limit, minimum=0):
    return {"type": "array", "items": items, "minItems": minimum, "maxItems": limit}


_ID = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_-]{0,31}$"}
_CELL = _arr({"type": "integer", "minimum": 0, "maximum": 19}, 2, 2)
_SPEED = {"type": "number", "minimum": 0.25, "maximum": 8}
_TIME = {"type": "integer", "minimum": 1, "maximum": 30000}
COOPERATIVE_NAVIGATION_SCHEMA = _obj({
    "grid": _arr({"type": "string", "pattern": "^[.#]{1,20}$"},20,2),
    "horizon_ms": _TIME,
    "agents": _arr(_obj({
        "id": _ID, "role": {"enum": ["player", "ally", "wanderer"]}, "start": _CELL, "goal": _CELL,
        "walk": _SPEED, "run": _SPEED,
    },["id","role","start","walk"]),5,2),
    "events": _arr(_obj({
        "at_ms": _TIME, "player_goal": _CELL, "player_running": {"type":"boolean"},
        "wander_goals": {"type":"object","maxProperties":5,"propertyNames":_ID,"additionalProperties":_CELL},
    },["at_ms"]),8),
    "follow": _obj({"run_at": {"type":"number","exclusiveMinimum":0,"maximum":15},
                    "walk_at": {"type":"number","minimum":0,"maximum":15}},["run_at","walk_at"]),
},["grid","horizon_ms","agents","events","follow"])
_VALIDATOR = Draft202012Validator(COOPERATIVE_NAVIGATION_SCHEMA)
_DIRS = [(x,y) for x in (-1,0,1) for y in (-1,0,1) if x or y]
_MIN_SEPARATION = 0.36
_EPSILON = 1e-8
_MAX_EXPANSIONS = 16000
_MAX_PAIR_CHECKS = 650000
_WAIT_MS = 100


class _NoSchedule(RuntimeError):
    pass


def _interpolate(segment, now):
    t0,t1,a,b=segment
    f=(now-t0)/(t1-t0) if t1>t0 else 0
    return tuple(x+(y-x)*f for x,y in zip(a,b))


def _duration(point, target, speed):
    return max(1, ceil(dist(point,target)*1000/speed))


def _minimum_separation(first, second):
    left,right=max(first[0],second[0]),min(first[1],second[1])
    if left>right:
        return float("inf")
    a,b=_interpolate(first,left),_interpolate(second,left)
    u,v=_interpolate(first,right),_interpolate(second,right)
    offset=(a[0]-b[0],a[1]-b[1])
    delta=(u[0]-v[0]-offset[0],u[1]-v[1]-offset[1])
    divisor=delta[0]**2+delta[1]**2
    nearest=max(0.0,min(1.0,-(offset[0]*delta[0]+offset[1]*delta[1])/divisor)) if divisor else 0.0
    return hypot(offset[0]+delta[0]*nearest,offset[1]+delta[1]*nearest)


def _continuous_start(schedule, at):
    for leg in schedule:
        if leg[0]<=at<leg[1]:
            p=_interpolate(leg,at)
            return p,leg[3] if leg[2]!=leg[3] and at>leg[0] else None
    return schedule[-1][3],None


def _prefix(schedule, at):
    result=[]
    for leg in schedule:
        if leg[1]<=at:
            result.append(leg)
        elif leg[0]<at:
            result.append((leg[0],at,leg[2],_interpolate(leg,at)))
            break
        else:
            break
    return result


class _Planner:
    def __init__(self, grid, end):
        self.end=end
        self.walkable={(x,y) for y,line in enumerate(grid) for x,value in enumerate(line) if value=="."}
        self.neighbors={}
        for x,y in self.walkable:
            self.neighbors[x,y]=[(x+dx,y+dy) for dx,dy in _DIRS
                if (x+dx,y+dy) in self.walkable and (not dx or not dy or
                    ((x+dx,y) in self.walkable and (x,y+dy) in self.walkable))]
        self.expansions=0
        self.pairs=0

    def _safe(self, segment, reserved):
        for path in reserved:
            for other in path:
                self.pairs+=1
                if self.pairs>_MAX_PAIR_CHECKS:
                    raise _NoSchedule("Reached the bounded reservation comparison budget.")
                if other[1]<segment[0]:
                    continue
                if other[0]>segment[1]:
                    break
                if _minimum_separation(segment,other)<_MIN_SEPARATION-_EPSILON:
                    return False
        return True

    def path(self, begin, destination, at, speed, reserved):
        point, committed=begin
        initial=[]
        if committed is not None:
            arrived=at+_duration(point,committed,speed)
            leg=(at,arrived,point,committed)
            if arrived>self.end or not self._safe(leg,reserved):
                return None
            initial=[leg]
            start=committed
        else:
            arrived,start=at,tuple(map(int,point))
        if start not in self.walkable:
            raise _NoSchedule("A route did not start on a usable cell or a committed segment.")
        key=(start,arrived)
        # Euclidean distance is a lower bound on remaining time with or without
        # diagonal moves. The queue is deterministic even for identical costs.
        serial=count()
        queue=[(arrived+dist(start,destination)*1000/speed,next(serial),start,arrived)]
        parent={key:None}
        while queue:
            _,_,cell,now=heappop(queue)
            self.expansions+=1
            if self.expansions>_MAX_EXPANSIONS:
                raise _NoSchedule("Reached the bounded space-time search budget.")
            hold=(now,self.end,cell,cell)
            if cell==destination and self._safe(hold,reserved):
                steps=[]
                state=(cell,now)
                while parent[state] is not None:
                    previous,step=parent[state]
                    steps.append(step)
                    state=previous
                return initial+list(reversed(steps))+[hold]
            for target in [*self.neighbors[cell],cell]:
                when=now+(_WAIT_MS if target==cell else _duration(cell,target,speed))
                next_key=(target,when)
                if when>self.end or next_key in parent:
                    continue
                leg=(now,when,cell,target)
                if self._safe(leg,reserved):
                    parent[next_key]=((cell,now),leg)
                    heappush(queue,(when+dist(target,destination)*1000/speed,next(serial),target,when))
        return None


def preview_cooperative_navigation(spec):
    """Rehearse ordered input/follower updates without editing or running a level."""
    if error:=next(_VALIDATOR.iter_errors(spec),None):
        field=".".join(map(str,error.absolute_path)) or "spec"
        raise ValueError(f"Invalid cooperative navigation input at {field}: {error.message}")
    grid,agents,events=spec["grid"],spec["agents"],spec["events"]
    end=spec["horizon_ms"]
    if not all(isfinite(v) for a in agents for k,v in a.items() if k in {"walk","run"}) or not all(
            isfinite(v) for v in spec["follow"].values()):
        raise ValueError("Speeds and follower thresholds must be finite.")
    if any(("goal" in a and a["role"]=="ally") or ("run" in a and a["role"]=="wanderer") for a in agents):
        raise ValueError("Allies derive their goal from the leader; wanderers use only their own walk speed.")
    if len({len(row) for row in grid})!=1:
        raise ValueError("Use a rectangular grid.")
    planner=_Planner(grid,end)
    agent_by_id={a["id"]:a for a in agents}
    leaders=[a["id"] for a in agents if a["role"]=="player"]
    starts={a["id"]:tuple(a["start"]) for a in agents}
    if len(leaders)!=1 or len(agent_by_id)!=len(agents) or len(set(starts.values()))!=len(agents):
        raise ValueError("Use one player and distinct agent IDs and start cells.")
    if not set(starts.values())<=planner.walkable:
        raise ValueError("Every agent needs a walkable start cell.")
    leader=leaders[0]
    allies=[a["id"] for a in agents if a["role"]=="ally"]
    wanderers=[a["id"] for a in agents if a["role"]=="wanderer"]
    order=[leader,*allies,*wanderers]
    goals={a["id"]:tuple(a.get("goal",a["start"])) for a in agents if a["role"]!="ally"}
    modes=dict.fromkeys(agent_by_id,False)
    if spec["follow"]["walk_at"]>=spec["follow"]["run_at"]:
        raise ValueError("The follower walk threshold must be below its run threshold.")
    if any(agent_by_id[k].get("run",0)<=agent_by_id[k]["walk"] for k in [leader,*allies]):
        raise ValueError("Player and ally run speeds must exceed their walk speeds.")
    when=[e["at_ms"] for e in events]
    if when!=sorted(set(when)) or any(t>=end for t in when):
        raise ValueError("Use strictly increasing event times inside the rehearsal.")
    points=list(goals.values())
    for event in events:
        if "player_goal" in event:
            points.append(tuple(event["player_goal"]))
        wander=event.get("wander_goals") or {}
        if not set(wander)<=set(wanderers):
            raise ValueError("Wander goals must target declared wanderers, not followers or the player.")
        points.extend(tuple(cell) for cell in wander.values())
    if not set(points)<=planner.walkable:
        raise ValueError("Every explicit goal must be a walkable cell.")

    schedule={}
    phases=[]
    for index,event in enumerate([{"at_ms":0},*events]):
        at=event["at_ms"]
        begins={k:_continuous_start(schedule[k],at) if k in schedule else (starts[k],None) for k in order}
        next_goals=dict(goals)
        next_modes=dict(modes)
        if "player_goal" in event:
            next_goals[leader]=tuple(event["player_goal"])
        if "player_running" in event:
            next_modes[leader]=event["player_running"]
        next_goals.update((k,tuple(v)) for k,v in (event.get("wander_goals") or {}).items())
        for ally in allies:
            gap=dist(begins[ally][0],begins[leader][0])
            if gap>=spec["follow"]["run_at"]:
                next_modes[ally]=True
            elif gap<=spec["follow"]["walk_at"]:
                next_modes[ally]=False
        planned={}
        destinations={}
        error=None
        for i,k in enumerate(order):
            others=[*planned.values(),*[
                [(at,end,begins[j][0],begins[j][0])] for j in order[i+1:]]]
            options=[next_goals[k]] if k not in allies else sorted(
                planner.neighbors[next_goals[leader]],
                key=lambda pos:(dist(pos,begins[k][0]),pos))
            speed=agent_by_id[k]["run" if next_modes[k] else "walk"]
            try:
                for option in options:
                    candidate=planner.path(begins[k],option,at,speed,others)
                    if candidate:
                        planned[k],destinations[k]=candidate,option
                        break
                if k not in planned:
                    raise _NoSchedule(f"No collision-free route for {k} within this horizon and priority order.")
            except _NoSchedule as exc:
                error=str(exc)
                break
        if error:
            if not schedule:
                raise ValueError(error)
            phases.append({"at_ms":at,"accepted":False,"reason":error,"positions":{k:row[0] for k,row in begins.items()}})
            continue
        schedule={k:_prefix(schedule.get(k,[]),at)+planned[k] for k in order}
        modes,goals=next_modes,next_goals
        phases.append({"at_ms":at,"accepted":True,"positions":{k:row[0] for k,row in begins.items()},
                      "committed_next_cell":{k:row[1] for k,row in begins.items()},
                      "running":dict(modes),"destinations":destinations,
                      "speeds":{k:agent_by_id[k]["run" if modes[k] else "walk"] for k in order}})
    return {"cooperative_routes":schedule,"phases":phases,"horizon_ms":end,"minimum_separation":_MIN_SEPARATION,
            "search_expansions":planner.expansions,"reservation_comparisons":planner.pairs,
            "scope":"Prioritized grid rehearsal. Allies target a legal cell near the leader's destination and update at the supplied events."}
