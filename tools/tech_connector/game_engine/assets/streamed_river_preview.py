"""Seeded terrain patches with globally routed rivers and world-space seams."""

import hashlib
from heapq import heappop, heappush
from collections import deque

from jsonschema import Draft202012Validator


_Q = 1024
_Q2 = _Q * _Q
_MAX_FINE_SAMPLES = 48000
_NEIGHBORS = tuple((i,j) for i in (-1,0,1) for j in (-1,0,1) if i or j)
_CARDINAL = ((1,0),(-1,0),(0,1),(0,-1))


def _int(minimum,maximum):
    return {"type":"integer","minimum":minimum,"maximum":maximum}


def _object(props,required):
    return {"type":"object","properties":props,"required":required,"additionalProperties":False}


RIVER_CHUNK_SCHEMA = _object({
    "seed":_int(0,2147483647), "width":_int(12,72), "height":_int(8,72),
    "river_sources":_int(1,6), "river_radius_milli":_int(350,1500),
    "chunks":{"type":"array","minItems":1,"maxItems":12,"items":_object({
        "id":{"type":"string","pattern":"^[A-Za-z][A-Za-z0-9_-]{0,31}$"},
        "bounds":{"type":"array","minItems":4,"maxItems":4,"items":_int(0,71)},
        "samples_per_cell":{"type":"integer","enum":[1,2,4,8]},
    },["id","bounds","samples_per_cell"])},
},["seed","width","height","river_sources","river_radius_milli","chunks"])
_VALIDATOR = Draft202012Validator(RIVER_CHUNK_SCHEMA)


def _hash(seed,x,y,lane):
    return int.from_bytes(hashlib.blake2s(f"{seed}:{x}:{y}:{lane}".encode("ascii"),digest_size=4).digest(),"big")


def _curve(frac):
    return frac*frac*(3*_Q-2*frac)//_Q2


def _blend(a,b,t):
    return (a*(_Q-t)+b*t)//_Q


class _World:
    def __init__(self, cfg):
        self.seed,self.width,self.height=(int(cfg[key]) for key in ("seed","width","height"))
        self.radius=int(cfg["river_radius_milli"])
        self.noise_lattice={}
        self.elev={(x,y):self.raw_height(x*_Q,y*_Q)
                   for y in range(self.height) for x in range(self.width)}
        self.ocean=self._ocean()
        self.routes=self._routes(int(cfg["river_sources"]))
        self.buckets={}
        extent=(_Q*self.radius+999)//1000
        for river in self.routes:
            points,beds=river["coarse_path"],river["bed_elevations"]
            for index, ((x,y),(u,v)) in enumerate(zip(points,points[1:])):
                segment=(x*_Q,y*_Q,u*_Q,v*_Q,beds[index],beds[index+1])
                for by in range((min(y,v)*_Q-extent)//_Q,(max(y,v)*_Q+extent)//_Q+1):
                    for bx in range((min(x,u)*_Q-extent)//_Q,(max(x,u)*_Q+extent)//_Q+1):
                        self.buckets.setdefault((bx,by),[]).append(segment)

    def _noise(self,x,y,span,lane):
        x0,xf=divmod(x,span*_Q)
        y0,yf=divmod(y,span*_Q)
        a,b=_curve(xf//span),_curve(yf//span)

        def at(u,v):
            key=(u,v,lane)
            if key not in self.noise_lattice:
                self.noise_lattice[key]=(_hash(self.seed,u,v,lane)%2049)-1024
            return self.noise_lattice[key]

        return _blend(_blend(at(x0,y0),at(x0+1,y0),a),
                      _blend(at(x0,y0+1),at(x0+1,y0+1),a),b)

    def raw_height(self,x,y):
        # Trend toward a broad east coast, plus seeded continuous detail
        # sampled in absolute coordinates instead of using chunk-local noise.
        return ((3*(self.width-1)*_Q-4*x)*33)//_Q + (
            240*self._noise(x,y,8,1)+125*self._noise(x,y,3,2)+45*self._noise(x,y,1,3))//_Q

    def _ocean(self):
        shore=[(x,y) for (x,y),z in self.elev.items() if z<=0 and (
            x in {0,self.width-1} or y in {0,self.height-1})]
        reached=set(shore)
        frontier=deque(shore)
        while frontier:
            x,y=frontier.popleft()
            for dx,dy in _CARDINAL:
                p=x+dx,y+dy
                if p in self.elev and p not in reached and self.elev[p]<=0:
                    reached.add(p)
                    frontier.append(p)
        if not reached:
            raise ValueError("The coarse terrain contains no boundary-connected ocean.")
        return reached

    def _routes(self, count):
        # A single reverse shortest-path field identifies a global outlet for
        # every coarse cell. Cost favors descent and accounts for diagonals.
        # We retain paths, not a fine heightfield, once the field is solved.
        distances={xy:0 for xy in self.ocean}
        queue=sorted((0,y,x) for x,y in self.ocean)
        future={}
        while queue:
            total,y,x=heappop(queue)
            if distances[x,y]!=total:
                continue
            destination=x,y
            for dx,dy in _NEIGHBORS:
                p=x+dx,y+dy
                if p not in self.elev or p in self.ocean:
                    continue
                cost=total+(14 if dx and dy else 10)+max(0,self.elev[destination]-self.elev[p])*3
                if cost<distances.get(p,10**12):
                    distances[p]=cost
                    future[p]=destination
                    heappush(queue,(cost,p[1],p[0]))
        start=[]
        west=[p for p in future if (1<=p[0]<=self.width//3 and 1<=p[1]<self.height-1 and self.elev[p]>180)]
        west.sort(key=lambda p:(_hash(self.seed,*p,17),p))
        for candidate in west:
            if all(abs(candidate[0]-x)+abs(candidate[1]-y)>=3 for x,y in start):
                start.append(candidate)
            if len(start)==count:
                break
        if len(start)!=count:
            raise ValueError("This terrain has too few well-separated elevated river sources.")
        routes=[]
        for source in start:
            path=[source]
            beds=[self.elev[source]-40]
            while path[-1] not in self.ocean:
                path.append(future[path[-1]])
                beds.append(min(beds[-1]-1,self.elev[path[-1]]-40))
            routes.append({"source":source,"outlet":path[-1],"outlet_terrain_height":self.elev[path[-1]],
                           "coarse_path":path,"bed_elevations":beds,"route_cost":distances[source]})
        return routes

    def _river_bed(self,x,y):
        selected=None
        radius_square=(_Q*self.radius)**2
        for xa,ya,xb,yb,starting_bed,ending_bed in self.buckets.get((x//_Q,y//_Q),()):
            dx,dy=xb-xa,yb-ya
            denominator=dx*dx+dy*dy
            numerator=max(0,min(denominator,(x-xa)*dx+(y-ya)*dy))
            rx=(x-xa)*denominator-numerator*dx
            ry=(y-ya)*denominator-numerator*dy
            if (rx*rx+ry*ry)*1000000<=radius_square*denominator*denominator:
                bed=(starting_bed*(denominator-numerator)+ending_bed*numerator)//denominator
                selected=bed if selected is None else min(selected,bed)
        return selected

    def chunk(self, name, bounds, scale):
        x0,y0,x1,y1=bounds
        stride=_Q//scale
        height,river,terrain=[],[],[]
        for y in range(y0*_Q,y1*_Q+1,stride):
            z,t,mask=[],[],[]
            for x in range(x0*_Q,x1*_Q+1,stride):
                raw=self.raw_height(x,y)
                bed=self._river_bed(x,y)
                if bed is None:
                    z.append(raw);mask.append(".")
                else:
                    z.append(min(raw,bed));mask.append("~")
                t.append(raw)
            height.append(z)
            terrain.append(t)
            river.append("".join(mask))
        return {"id":name,"bounds":bounds,"samples_per_cell":scale,"width_samples":len(height[0]),
                "height_samples":len(height),"terrain_height":terrain,"carved_height":height,"river_mask":river}


def preview_streamed_rivers(spec):
    """Route a bounded coarse world, then generate only the requested high-resolution patches."""
    if error:=next(_VALIDATOR.iter_errors(spec),None):
        at=".".join(map(str,error.absolute_path)) or "spec"
        raise ValueError(f"Invalid streamed-river input at {at}: {error.message}")
    w,h=int(spec["width"]),int(spec["height"])
    if len({row["id"] for row in spec["chunks"]})!=len(spec["chunks"]):
        raise ValueError("Use distinct chunk IDs.")
    requests=[]
    total=0
    for row in spec["chunks"]:
        x0,y0,x1,y1=map(int,row["bounds"])
        scale=int(row["samples_per_cell"])
        if not (0<=x0<x1<w and 0<=y0<y1<h):
            raise ValueError("Chunk bounds are closed sample coordinates inside this world.")
        total+=((x1-x0)*scale+1)*((y1-y0)*scale+1)
        if total>_MAX_FINE_SAMPLES:
            raise ValueError("Requested chunk samples exceed the preview budget.")
        requests.append((row["id"],(x0,y0,x1,y1),scale))
    world=_World(spec)
    chunks=[world.chunk(*args) for args in requests]
    return {"seed":world.seed,"world_size":[w,h],"rivers":world.routes,"streamed_river_chunks":chunks,
            "preview_work":{"coarse_samples":len(world.elev),"requested_samples":total,
                            "largest_chunk_samples":max(c["width_samples"]*c["height_samples"] for c in chunks),
                            "ocean_cells":len(world.ocean)},
            "scope":"Read-only seeded height and river samples, not live world streaming, rendering or hydraulic simulation."}
