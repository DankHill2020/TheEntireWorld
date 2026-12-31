"""Read-only cardinal-grid analyses for level and AI planning."""
from __future__ import annotations

from collections import deque


class _Grid:
    def __init__(self, rows):
        if (not isinstance(rows,list) or not 1 <= len(rows) <= 128
                or not isinstance(rows[0],str) or not 1 <= len(rows[0]) <= 128
                or any(not isinstance(row,str) or len(row)!=len(rows[0]) or set(row)-{".","#"} for row in rows)):
            raise ValueError("Use a rectangular 1–128 by 1–128 grid of open . and blocked # cells")
        self.width=len(rows[0])
        self.height=len(rows)
        # A blocked border lets each expansion use four offsets without
        # repeating bounds arithmetic or allocating coordinate tuples.
        self.stride=self.width+2
        self.cells=bytearray(self.stride*(self.height+2))
        for row,line in enumerate(rows,1):
            start=row*self.stride+1
            self.cells[start:start+self.width]=bytes(tile=="." for tile in line)
        self.neighbors=(-self.stride,-1,1,self.stride)

    def indices(self, points, limit, label):
        if not isinstance(points,list) or not 1<=len(points)<=limit:
            raise ValueError(f"Specify 1–{limit} {label} cells")
        result=[]
        for pair in points:
            if (not isinstance(pair,list) or len(pair)!=2 or any(type(x) is not int for x in pair)
                    or not 0<=pair[0]<self.width or not 0<=pair[1]<self.height):
                raise ValueError(f"Each {label} needs an in-grid [x,y] cell")
            index=(pair[1]+1)*self.stride+pair[0]+1
            if not self.cells[index]:
                raise ValueError(f"A {label} cell is blocked")
            result.append(index)
        if len(result)!=len(set(result)):
            raise ValueError(f"Duplicate {label} cells are ambiguous")
        return result

    def point(self, index):
        row,col=divmod(index,self.stride)
        return [col-1,row-1]

    def field(self, seeds, *, routes=False):
        distance=[-1]*len(self.cells)
        source=[-1]*len(self.cells) if routes else None
        following=[-1]*len(self.cells) if routes else None
        queue=deque(sorted(seeds))
        for seed in queue:
            distance[seed]=0
            if routes:
                source[seed]=seed
        while queue:
            cell=queue.popleft()
            cost=distance[cell]+1
            for offset in self.neighbors:
                candidate=cell+offset
                if not self.cells[candidate] or distance[candidate]>=0:
                    continue
                distance[candidate]=cost
                if routes:
                    source[candidate]=source[cell]
                    following[candidate]=cell
                queue.append(candidate)
        return distance,source,following


def preview_meeting_point(grid, goals):
    """Minimize the sum of separate shortest trips to all reachable goals."""
    board=_Grid(grid)
    targets=board.indices(goals,64,"goal")
    if not any("#" in row for row in grid):
        # Without walls, exact path lengths separate along the two axes.
        # For an even number of goals every cell in the median rectangle
        # is optimal, not just a corner or one selected candidate.
        points=[board.point(cell) for cell in targets]
        xs,ys=(sorted(axis) for axis in zip(*points))
        lo,hi=(len(points)-1)//2,len(points)//2
        cost=sum(abs(x-xs[lo])+abs(y-ys[lo]) for x,y in points)
        return {"reachable_to_all":True,"minimum_total_steps":cost,
                "best_cells":[[x,y] for y in range(ys[lo],ys[hi]+1) for x in range(xs[lo],xs[hi]+1)],
                "metric":"sum_of_separate_cardinal_shortest_paths"}
    summed,_,_=board.field(targets[:1])
    if any(summed[seed]<0 for seed in targets[1:]):
        return {"reachable_to_all":False,"minimum_total_steps":None,"best_cells":[],
                "metric":"sum_of_separate_cardinal_shortest_paths"}
    # All targets are in one component, so every subsequent BFS visits the
    # same component. Stream each field into one accumulator.
    eligible=[i for i,cost in enumerate(summed) if cost>=0]
    for target in targets[1:]:
        distance,_,_=board.field([target])
        for cell in eligible:
            summed[cell]+=distance[cell]
    best=min(summed[cell] for cell in eligible)
    return {"reachable_to_all":True,"minimum_total_steps":best,
            "best_cells":[board.point(cell) for cell in eligible if summed[cell]==best],
            "metric":"sum_of_separate_cardinal_shortest_paths"}


def preview_pursuit_turns(turns):
    """Compute two reusable nearest-opponent fields per board snapshot."""
    if not isinstance(turns,list) or not 1<=len(turns)<=16:
        raise ValueError("Provide 1–16 grid/teams turn snapshots")
    result=[]
    budget=0
    previous=None
    for turn in turns:
        if not isinstance(turn,dict) or set(turn)!={"grid","friendly","opposing"}:
            raise ValueError("Each turn needs the grid and both teams' cell lists")
        board=_Grid(turn["grid"])
        budget+=board.width*board.height
        if budget>131072:
            raise ValueError("Preview exceeds 131,072 total cells across turns")
        friendly=board.indices(turn["friendly"],256,"friendly")
        opposing=board.indices(turn["opposing"],256,"opposing")
        if set(friendly)&set(opposing):
            raise ValueError("Opposing teams cannot occupy the same cell in a snapshot")
        def side(units, opponents):
            distance,owners,following=board.field(opponents,routes=True)
            return [{"cell":board.point(i),"distance":distance[i] if distance[i]>=0 else None,
                     "target":board.point(owners[i]) if owners[i]>=0 else None,
                     "next_cell":board.point(following[i]) if following[i]>=0 else None} for i in units]
        result.append({"friendly":side(friendly,opposing),"opposing":side(opposing,friendly),
                       "topology_changed":previous is not None and previous!=turn["grid"],
                       "evaluated_fields":2})
        previous=turn["grid"]
    return {"turns":result,"metric":"nearest_cardinal_shortest_path",
            "scope":"Route advice only. Does not apply simultaneous moves, reserve cells or resolve unit collisions."}
