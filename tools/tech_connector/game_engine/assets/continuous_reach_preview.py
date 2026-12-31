"""Point-unit geodesic reach queries and conservative polygonal previews."""

from heapq import heappop, heappush
from math import ceil, floor, hypot, isfinite

EPS = 1e-8
_COORD={"type":"number","minimum":-10000,"maximum":10000}
_POINT={"type":"array","minItems":2,"maxItems":2,"items":_COORD}
REACH_SCHEMA={"type":"object","additionalProperties":False,
    "required":["bounds","origin","budget","sample_step","obstacles","probes"],"properties":{
        "bounds":{"type":"array","minItems":4,"maxItems":4,"items":_COORD},
        "origin":_POINT,
        "budget":{"type":"number","minimum":0.01,"maximum":1000},
        "sample_step":{"type":"number","minimum":0.01,"maximum":100},
        "obstacles":{"type":"array","maxItems":16,"items":{"type":"array","minItems":3,"maxItems":16,"items":_POINT}},
        "probes":{"type":"array","maxItems":128,"items":_POINT},
}}


def _cross(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def _inside(p,poly):
    """Strict interior. A point unit may walk on an obstacle's boundary."""
    parity=False
    x,y=p
    for a,b in zip(poly,poly[1:]+poly[:1]):
        if abs(_cross(a,b,p))<EPS and all(min(u,v)-EPS<=w<=max(u,v)+EPS for u,v,w in zip(a,b,p)):
            return False
        if (a[1]>y)!=(b[1]>y) and x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]:
            parity=not parity
    return parity


def _bound(poly):
    return min(p[0] for p in poly),min(p[1] for p in poly),max(p[0] for p in poly),max(p[1] for p in poly)


def _overlap(a,b):
    return a[0]<=b[2]+EPS and b[0]<=a[2]+EPS and a[1]<=b[3]+EPS and b[1]<=a[3]+EPS


def _turn_parameters(a,b,c,d):
    """Parameters on a→b where segments meet, including collinear overlap."""
    dx,dy=b[0]-a[0],b[1]-a[1]
    ex,ey=d[0]-c[0],d[1]-c[1]
    qx,qy=c[0]-a[0],c[1]-a[1]
    k=dx*ey-dy*ex
    if abs(k)>EPS:
        t=(qx*ey-qy*ex)/k
        s=(qx*dy-qy*dx)/k
        return [max(0,min(1,t))] if -EPS<=t<=1+EPS and -EPS<=s<=1+EPS else []
    if abs(qx*dy-qy*dx)>EPS:
        return []
    m=dx*dx+dy*dy
    if m<=EPS**2:
        return []
    t0=(qx*dx+qy*dy)/m
    t1=((d[0]-a[0])*dx+(d[1]-a[1])*dy)/m
    left=max(0,min(t0,t1))
    right=min(1,max(t0,t1))
    return [left,right] if left<=right+EPS else []


def _free(a,b,obstacles):
    if a==b:
        return True
    limits=_bound((a,b))
    for p,p_bounds in obstacles:
        if not _overlap(limits,p_bounds):
            continue
        events=[0,1]
        for c,d in zip(p,p[1:]+p[:1]):
            events.extend(_turn_parameters(a,b,c,d))
        events=sorted(events)
        for left,right in zip(events,events[1:]):
            if right-left<=EPS:
                continue
            t=(left+right)/2
            if _inside((a[0]+(b[0]-a[0])*t,a[1]+(b[1]-a[1])*t),p):
                return False
    return True


def _area(loop):
    return sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(loop,loop[1:]+loop[:1]))/2


def _triangles(loop):
    left=list(loop)
    result=[]
    while len(left)>3:
        for i,b in enumerate(left):
            a,c=left[i-1],left[(i+1)%len(left)]
            if _cross(a,b,c)<=EPS:continue
            if any(min(_cross(a,b,p),_cross(b,c,p),_cross(c,a,p))>=-EPS for p in left if p not in (a,b,c)):
                continue
            result.append((a,b,c));left.pop(i);break
        else:
            raise ValueError("Obstacle vertices must define a simple nondegenerate polygon.")
    if _area(left)<=EPS:
        raise ValueError("Obstacle has an ill-conditioned triangle.")
    return [*result,tuple(left)]


def _hull(points):
    points=sorted(set(points))
    def half(sequence):
        hull=[]
        for p in sequence:
            while len(hull)>1 and _cross(hull[-2],hull[-1],p)<=EPS:
                hull.pop()
            hull.append(p)
        return hull[:-1]
    return half(points)+half(reversed(points))


def _overlaps_interior(a,b):
    """Two convex polygons have positive-area overlap iff no edge separates them."""
    for poly,other in ((a,b),(b,a)):
        for p,q in zip(poly,poly[1:]+poly[:1]):
            if max(_cross(p,q,r) for r in other)<=EPS:
                return False
    return True


def _rings(cells):
    edges=set()
    for x,y in cells:
        square=((x,y),(x+1,y),(x+1,y+1),(x,y+1))
        for a,b in zip(square,square[1:]+square[:1]):
            if (b,a) in edges:edges.remove((b,a))
            else:edges.add((a,b))
    out={}
    for a,b in edges:out.setdefault(a,set()).add(b)
    rings=[]
    while out:
        origin=min(out);a=origin;b=min(out[origin])
        ring=[]
        while True:
            ring.append(a)
            out[a].remove(b)
            if not out[a]:del out[a]
            if b==origin:break
            direction=(b[0]-a[0],b[1]-a[1])
            def turn(c):
                nxt=(c[0]-b[0],c[1]-b[1])
                cross=direction[0]*nxt[1]-direction[1]*nxt[0]
                return 2 if cross>0 else 0 if cross<0 else 1 if direction==nxt else -1
            a,b=b,max(out[b],key=turn)
        rings.append([p for i,p in enumerate(ring) if _cross(ring[i-1],p,ring[(i+1)%len(ring)])])
    return rings


def _number(v):
    return type(v) in (int,float) and -10000<=v<=10000 and isfinite(v)


def _point(value):
    if not isinstance(value,list) or len(value)!=2 or not all(_number(v) for v in value):
        raise ValueError("Use two finite coordinates per point, within ±10,000.")
    return tuple(map(float,value))


def _parse(spec):
    if not isinstance(spec,dict) or set(spec)!={"bounds","origin","budget","sample_step","obstacles","probes"}:
        raise ValueError("Supply bounds, origin, budget, sample_step, obstacles and probes.")
    raw=spec["bounds"]
    if not isinstance(raw,list) or len(raw)!=4 or not all(_number(v) for v in raw) or raw[0]>=raw[2] or raw[1]>=raw[3]:
        raise ValueError("Bounds must be ordered finite coordinates.")
    bounds=tuple(map(float,raw))
    def contains(p):
        return bounds[0]<=p[0]<=bounds[2] and bounds[1]<=p[1]<=bounds[3]
    origin=_point(spec["origin"])
    budget,step=spec["budget"],spec["sample_step"]
    if not contains(origin) or not _number(budget) or not .01<=budget<=1000 or not _number(step) or not .01<=step<=100:
        raise ValueError("Use a valid origin, positive budget and sample spacing.")
    raw=spec["obstacles"]
    if not isinstance(raw,list) or len(raw)>16:
        raise ValueError("Use up to 16 disjoint simple polygon obstacles.")
    obstacles=[]
    tris=[]
    for obj in raw:
        if not isinstance(obj,list) or not 3<=len(obj)<=16:
            raise ValueError("Use 3 to 16 boundary vertices per obstacle.")
        loop=[_point(p) for p in obj]
        if len(set(loop))!=len(loop) or not all(contains(p) for p in loop):
            raise ValueError("Obstacle vertices must be unique and within bounds.")
        edges=list(zip(loop,loop[1:]+loop[:1]))
        if any(_turn_parameters(a,b,c,d) for i,(a,b) in enumerate(edges) for c,d in edges[:i] if not {a,b}&{c,d}):
            raise ValueError("Obstacle edges intersect.")
        if any(abs(_cross(loop[i-1],p,loop[(i+1)%len(loop)]))<=EPS for i,p in enumerate(loop)):
            raise ValueError("Remove redundant collinear obstacle corners.")
        if _area(loop)<0:loop.reverse()
        bb=_bound(loop)
        for other,other_bb in obstacles:
            if _overlap(bb,other_bb) and (_inside(loop[0],other) or _inside(other[0],loop) or
                any(_turn_parameters(a,b,c,d) for a,b in edges for c,d in zip(other,other[1:]+other[:1]))):
                raise ValueError("Obstacles must not touch, overlap or enclose each other.")
        obstacles.append((loop,bb))
        tris.extend((t,_bound(t)) for t in _triangles(loop))
    raw=spec["probes"]
    if not isinstance(raw,list) or len(raw)>128 or sum(len(loop) for loop,_ in obstacles)>64:
        raise ValueError("Limit the query to 64 obstacle corners and 128 probes.")
    if any(_inside(origin,loop) for loop,_ in obstacles):
        raise ValueError("The unit's origin is inside an obstacle.")
    return bounds,origin,budget,step,obstacles,tris,[_point(p) for p in raw],contains


def preview_continuous_reach(spec):
    bounds,origin,budget,step,obstacles,tris,probes,contains=_parse(spec)
    nodes=list(dict.fromkeys([origin,*sorted(p for loop,_ in obstacles for p in loop)]))
    graph=[[] for _ in nodes]
    edges=0
    for i,a in enumerate(nodes):
        for j,b in enumerate(nodes[:i]):
            if _free(a,b,obstacles):
                cost=hypot(a[0]-b[0],a[1]-b[1])
                graph[i].append((j,cost));graph[j].append((i,cost))
                edges+=1
    dist=[float("inf")]*len(nodes);dist[0]=0
    pred=[None]*len(nodes)
    pending=[(0,0)]
    while pending:
        cost,u=heappop(pending)
        if cost!=dist[u]:continue
        for v,h in graph[u]:
            if cost+h<dist[v]:
                dist[v]=cost+h;pred[v]=u
                heappush(pending,(dist[v],v))
    witness=[]
    for probe in probes:
        if not contains(probe) or any(_inside(probe,loop) for loop,_ in obstacles):
            witness.append({"point":probe,"reachable":False,"distance":None,"path":[]})
            continue
        routes=[(dist[i]+hypot(p[0]-probe[0],p[1]-probe[1]),i) for i,p in enumerate(nodes)
                if isfinite(dist[i]) and _free(p,probe,obstacles)]
        if not routes:
            witness.append({"point":probe,"reachable":False,"distance":None,"path":[]})
            continue
        cost,i=min(routes)
        path=[probe] if probe!=nodes[i] else []
        while i is not None:
            path.append(nodes[i]);i=pred[i]
        witness.append({"point":probe,"reachable":cost<=budget+EPS,"distance":cost,"path":path[::-1]})

    minx,miny,maxx,maxy=bounds
    startx=max(0,floor((origin[0]-budget-minx)/step))
    starty=max(0,floor((origin[1]-budget-miny)/step))
    endx=min(floor((maxx-minx)/step+EPS),ceil((origin[0]+budget-minx)/step))
    endy=min(floor((maxy-miny)/step+EPS),ceil((origin[1]+budget-miny)/step))
    count=max(0,endx-startx)*max(0,endy-starty)
    if count>20000:
        raise ValueError("Preview would exceed 20,000 cells. Increase sample_step.")
    viable=sorted((budget-dist[i],p) for i,p in enumerate(nodes) if dist[i]<=budget)[::-1]
    cells=set()
    for y in range(starty,endy):
        for x in range(startx,endx):
            a,b=minx+x*step,miny+y*step
            corners=[(a,b),(a+step,b),(a+step,b+step),(a,b+step)]
            cell_bounds=(a,b,a+step,b+step)
            if any(_overlaps_interior(corners,t) for t,bb in tris if _overlap(cell_bounds,bb)):
                continue
            for remainder,p in viable:
                if max(hypot(q[0]-p[0],q[1]-p[1]) for q in corners)>remainder+EPS:
                    continue
                hull=_hull([p,*corners])
                bb=_bound(hull)
                if not any(_overlaps_interior(hull,t) for t,tb in tris if _overlap(bb,tb)):
                    cells.add((x,y));break
    return {"ok":True,"probe_paths":witness,"region_rings":[{"hole":_area(r)<0,
             "points":[(minx+x*step,miny+y*step) for x,y in r]} for r in _rings(cells)],
            "preview_kind":"conservative_grid_contours_with_continuous_point_paths",
            "sample_step":step,"reach_area":len(cells)*step*step,"sampled_cells":count,
            "covered_cells":len(cells),"waypoints":len(nodes),"visibility_edges":edges}
