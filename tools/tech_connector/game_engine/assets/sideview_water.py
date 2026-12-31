"""Conservative water placement on a side-view terrain cross-section."""

from dataclasses import dataclass
import math


@dataclass
class _Basin:
    level: float
    width: int
    outlet: bool = False
    children: tuple = ()
    saddle: tuple = ()
    capacity: float = 0
    stored: float = 0
    deficit: float = 0


def preview_sideview_water(heights, rainfall):
    """Route rainfall, fill flat-bottomed basins, and account for spill and drainage.

    Columns have unit width. The two map ends drain out of the cross-section.
    This computes a static water balance, without evaporation or a fluid timestep.
    """
    if not isinstance(heights, list) or not isinstance(rainfall, list) or not 2 <= len(heights) == len(rainfall) <= 256:
        raise ValueError("Provide matching height and rainfall lists for 2 to 256 columns")
    if any(type(v) not in (int, float) or not math.isfinite(v) or abs(v) > 1e9 for v in heights+rainfall):
        raise ValueError("Heights and rainfall must be finite and bounded")
    if any(x < 0 for x in rainfall):
        raise ValueError("Rainfall cannot be negative")

    # A plateau is one downhill choice. It drains only if its boundary has a
    # lower neighbor or an open map edge. Flat lake floors retain rainfall.
    plateaus, owner = [], []
    for x, height in enumerate(heights):
        if not plateaus or height != plateaus[-1][2]:
            plateaus.append([x,x,height,0.0])
        start, _, level, rain = plateaus[-1]
        plateaus[-1] = [start,x,level,rain + rainfall[x]]
        owner.append(len(plateaus)-1)
    rain_at = [0.0]*len(heights)
    runoff, drained = [], 0.0
    for i in sorted(range(len(plateaus)), key=lambda j: -plateaus[j][2]):
        start,end,level,volume = plateaus[i]
        if start==0 or end==len(heights)-1:
            drained += volume
            if volume:
                runoff.append(dict(span=[start,end],downstream=None,volume=volume))
            continue
        sides = [x for x in (start-1,end+1) if heights[x] < level]
        if not sides:
            rain_at[start] += volume
            continue
        downstream = min(sides, key=lambda x:(heights[x],x))
        plateaus[owner[downstream]][3] += volume
        if volume:
            runoff.append(dict(span=[start,end],downstream=downstream,volume=volume))

    n = len(heights)
    nodes = [_Basin(h,1) for h in heights] + [_Basin(min(heights),0,outlet=True)]
    root = list(range(n+1))
    def find(a):
        while a != root[a]:
            root[a] = root[root[a]]
            a = root[a]
        return a
    edges = [(max(heights[x],heights[x+1]), x, x+1) for x in range(n-1)]
    edges.extend([(heights[0],0,n),(heights[-1],n-1,n)])
    for level,x,y in sorted(edges):
        left,right = find(x),find(y)
        if left==right:
            continue
        a,b = nodes[left],nodes[right]
        for child in (a,b):
            child.capacity = 0 if child.outlet else (level-child.level)*child.width
        root[left] = root[right] = len(nodes)
        root.append(len(nodes))
        nodes.append(_Basin(level,a.width+b.width,a.outlet or b.outlet,(left,right),(x,y)))

    def pour(index, volume):
        pool = nodes[index]
        for child in pool.children:
            capacity = nodes[child].deficit
            if capacity>0 and volume>0:
                used = min(volume,capacity)
                pour(child,used)
                volume -= used
        take = min(volume,pool.capacity-pool.stored)
        pool.stored += take
        pool.deficit = max(0,pool.capacity-pool.stored) + sum(nodes[i].deficit for i in pool.children)

    overflow, spills = [], []
    for i,pool in enumerate(nodes):
        amount = rain_at[i] if i<n else 0.0
        if pool.children:
            left,right = pool.children
            a,b = overflow[left],overflow[right]
            if not pool.outlet:
                for volume,sink in ((a,right),(b,left)):
                    transfer = min(volume,nodes[sink].deficit)
                    if transfer>0:
                        pour(sink,transfer)
                        spills.append(dict(saddle=list(pool.saddle),height=pool.level,volume=transfer))
                        if sink==right:
                            a-=transfer
                        else:
                            b-=transfer
            amount = a+b
        stored = min(amount,pool.capacity)
        pool.stored = stored
        pool.deficit = 0 if pool.outlet else (pool.capacity-stored) + sum(nodes[c].deficit for c in pool.children)
        overflow.append(amount-stored)
    drained += overflow[-1]
    depths = [0.0]*n
    frontier = [(len(nodes)-1,-math.inf)]
    while frontier:
        idx,upper = frontier.pop()
        pool = nodes[idx]
        if pool.stored>0 and pool.width:
            upper=max(upper,pool.level+pool.stored/pool.width)
        if idx<n:
            depths[idx]=max(0,upper-heights[idx])
        frontier.extend((c,upper) for c in pool.children)
    stored = math.fsum(depths)
    if not math.isclose(stored+drained,math.fsum(rainfall),rel_tol=1e-8,abs_tol=1e-6):
        raise RuntimeError("Side-view water preview failed its water balance check")
    return dict(depths=depths,surface=[h+d for h,d in zip(heights,depths)],
                stored=stored,drained=drained,runoff=runoff,spill_transfers=spills)
