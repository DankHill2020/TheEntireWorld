"""Grouped reductions on sparse 2D collections.

The planner selects filter, grouping relation, metrics, and sort order separately.
No assumption about row lengths or the presence of a rectangular border.
"""
import ast
import json

from .input_coverage import complete_body
from .tuple_contracts import nested_sequence, output_columns
from ...prompt.literal_function_probe import observe_literal_calls
from ...prompt.planning_window_service import choose_fields


_AXES = ("row", "column", "value")
_EDGES = {
    "horizontal": ((0,-1),(0,1)),
    "vertical": ((-1,0),(1,0)),
    "diagonal": ((-1,-1),(-1,1),(1,-1),(1,1)),
}
_EDGES["cardinal"] = _EDGES["vertical"] + _EDGES["horizontal"]
_EDGES["eight-way"] = _EDGES["cardinal"] + _EDGES["diagonal"]


def interpret(fn, request, infer):
    nested = nested_sequence(fn, request)
    if not nested or not (columns := output_columns(fn, request)):
        return
    name, = nested
    params = fn.args.posonlyargs + fn.args.args
    if (nested[name]["items"]["items"] != {"enum":[0,1]} or len(params)>2
            or any(p.arg.startswith("_sg") or p.arg in ("min","max","enumerate","set","sorted","len")
                   for p in params)):
        return
    switches = [a.arg for a in params if a.annotation.id=="bool"]
    if len(params)!=1+len(switches):
        return
    context = {"request": request, "input": name, "columns": columns}
    group = ["all", "row", "column", "value", "single position",
             *["connected "+key for key in _EDGES], "other"]
    modes = [False, True] if switches else [None]
    labels = [f"{switches[0]}={mode}" if switches else "grouping" for mode in modes]
    grouping = choose_fields(infer, "Choose how to select and group positions from a binary array. "
        "Connected means transitive closure. Cardinal includes the four edges, diagonal only "
        "the four corners, eight-way both. Select the complete relation in each mode, "
        "including all always-active links. Only group included positions. "
        "Choose other if any selection, grouping or boundary condition cannot be expressed.",
        context, {"include":["ones","zeros","all","other"], **dict.fromkeys(labels,group),
                  "outside array":["excluded","other"]})
    if "other" in grouping.values():
        return
    if switches and grouping[labels[0]] == grouping[labels[1]]:
        # A control parameter that changes nothing needs a new reading. Permit
        # abstention if the flag controls a different part of the calculation.
        grouping.update(choose_fields(infer, "Compare the two modes. Which offsets can participate? "
            "Cardinal covers four edge contacts. Diagonal covers only corners. Eight-way "
            "combines all edge and corner contacts. If the switch controls a different "
            "operation choose other.", dict(context, switch=switches[0]), dict.fromkeys(labels,group)))
        if "other" in grouping.values() or grouping[labels[0]] == grouping[labels[1]]:
            return
    metrics = ["count", *(f"{op} {axis}" for op in ("min","max","sum","extent") for axis in _AXES),
               *(f"{op} {kind}" for op in ("exposed","internal") for kind in _EDGES), "other"]
    measures = choose_fields(infer, "Assign one independent reduction to each requested output. "
        "Rows run down, columns run right, indices start at zero. Extent is inclusive size. "
        "Exposed counts links leaving the group. Internal counts directed links within the group. "
        "Do not change measures when the grouping policy changes. Use other if incomplete.",
        context, dict.fromkeys(columns,metrics))
    if "other" in measures.values():
        return
    # Name a composite projection once. Both ranking and readback then use
    # the full ordered expansion even when the underlying columns change.
    dimension_keys = [s for s in columns if measures[s] in {
        "min row", "max row", "min column", "max column"}]
    composite = {}
    if len(dimension_keys)>1 and "bounds" not in columns:
        composite["bounds"] = dimension_keys
    terms = [sign+s for sign in "+-" for s in (*columns,*composite)]
    order = infer("Give ONLY explicitly requested stable sort keys in priority order. "
                  "Use the composite key for a requested composite, with one sign for the "
                  "whole key. Skip unrelated return fields. "
                  "+ means ascending, - descending. "
                  "Leave the array empty for encounter order. Use other for unsupported orders.",
                  json.dumps({**context, "fields":measures, "composite keys":composite, "terms":terms}),
                  {"type":"object","additionalProperties":False,"required":["sort"],
                   "properties":{"sort":{"type":"array","maxItems":len(columns),
                                         "items":{"enum":[*terms,"other"]}}}})
    keys = order.get("sort") if isinstance(order,dict) else None
    if (not isinstance(keys,list) or any(t not in terms for t in keys)
            or len({t[1:] for t in keys})!=len(keys)):
        return
    keys = [term[0]+col for term in keys for col in composite.get(term[1:], [term[1:]])]
    if len(set(term[1:] for term in keys))!=len(keys):
        return
    plan = dict(source=name, switch=switches[0] if switches else None, include=grouping["include"],
                groups=[grouping[k] for k in labels], fields=[measures[k] for k in columns],
                order=[(columns.index(k[1:]),k[0]=="-") for k in keys])
    return verify(fn, request, plan)


def _partition(kind):
    if kind.startswith("connected "):
        offsets = _EDGES[kind.split()[1]]
        return f"""_sg_seen = set()
_sg_parts = []
for _sg_seed in _sg_cells:
    if _sg_seed in _sg_seen:
        continue
    _sg_seen.add(_sg_seed)
    _sg_stack = [_sg_seed]
    _sg_group = {{}}
    while _sg_stack:
        _sg_pos = _sg_stack.pop()
        _sg_group[_sg_pos] = True
        for _sg_dr, _sg_dc in {offsets!r}:
            _sg_next = (_sg_pos[0] + _sg_dr, _sg_pos[1] + _sg_dc)
            if _sg_next in _sg_cells and _sg_next not in _sg_seen:
                _sg_seen.add(_sg_next)
                _sg_stack.append(_sg_next)
    _sg_parts.append(_sg_group)"""
    key = {"row":"_sg_pos[0]", "column":"_sg_pos[1]", "all":"0",
           "single position":"_sg_pos","value":"_sg_cells[_sg_pos]"}[kind]
    return f"""_sg_buckets = {{}}
for _sg_pos in _sg_cells:
    _sg_key = {key}
    if _sg_key not in _sg_buckets:
        _sg_buckets[_sg_key] = {{}}
    _sg_buckets[_sg_key][_sg_pos] = True
_sg_parts = list(_sg_buckets.values())"""


def emit(p):
    from textwrap import indent
    keep = {"all":"True","ones":"_sg_item == 1","zeros":"_sg_item == 0"}[p["include"]]
    lines = ["_sg_cells = {}", f'for _sg_i, _sg_row in enumerate({p["source"]}):',
             "    for _sg_j, _sg_item in enumerate(_sg_row):", f"        if {keep}:",
             "            _sg_cells[(_sg_i, _sg_j)] = _sg_item"]
    kinds = p["groups"]
    if p["switch"]:
        lines.extend([f'if {p["switch"]}:',indent(_partition(kinds[1]),"    "),
                      "else:",indent(_partition(kinds[0]),"    ")])
    else:
        lines.append(_partition(kinds[0]))
    lines += ["_sg_output = []","for _sg_group in _sg_parts:"]
    fields = []
    for i,metric in enumerate(p["fields"]):
        if metric == "count":
            fields.append("len(_sg_group)")
            continue
        op,axis = metric.split()
        local = f"_sg_field{i}"
        if axis in _EDGES:
            membership = "in" if op=="internal" else "not in"
            lines += [f"    {local} = 0", "    for _sg_i, _sg_j in _sg_group:",
                      f"        for _sg_dr, _sg_dc in {_EDGES[axis]!r}:",
                      f"            if (_sg_i+_sg_dr, _sg_j+_sg_dc) {membership} _sg_group:",
                      f"                {local} += 1"]
            fields.append(local)
        else:
            value = {"row":"_sg_pos[0]","column":"_sg_pos[1]","value":"_sg_cells[_sg_pos]"}[axis]
            lines += [f"    {local} = []", "    for _sg_pos in _sg_group:", f"        {local}.append({value})"]
            fields.append(f"max({local})-min({local})+1" if op=="extent" else f"{op}({local})")
    lines.append("    _sg_output.append(("+", ".join(fields)+"))")
    if p["order"]:
        key = ", ".join(("-" if desc else "")+f"row[{i}]" for i,desc in p["order"])
        lines.append(f"return sorted(_sg_output, key=lambda row: ({key}))")
    else:
        lines.append("return _sg_output")
    return "\n".join(lines)

def reference(data, mode, p):
    """Small-data oracle. Merge equivalent sets by comparing every pair of positions."""
    active = {"all":{0,1},"ones":{1},"zeros":{0}}[p["include"]]
    cells = {(r,c):v for r,row in enumerate(data) for c,v in enumerate(row) if v in active}
    kind = p["groups"][int(bool(mode))]
    def linked(x,y):
        a,b = abs(x[0]-y[0]), abs(x[1]-y[1])
        if kind.startswith("connected "):
            return adjacent(kind.split()[1],a,b)
        return {"all":True,"row":a==0,"column":b==0,"value":cells[x]==cells[y],
                "single position":x==y}[kind]
    def adjacent(relation,a,b):
        return {"cardinal":a+b==1, "eight-way":max(a,b)==1, "vertical":a==1 and not b,
                "horizontal":b==1 and not a, "diagonal":a==b==1}[relation]
    parts = []
    for pos in cells:
        group = {pos}
        for other in parts[:]:
            if any(linked(pos,x) for x in other):
                group.update(other)
                parts.remove(other)
        parts.append(group)
    def aggregate(group, metric):
        if metric=="count":
            return len(group)
        op,axis = metric.split()
        if axis in _AXES:
            values = sorted((r,c,cells[r,c])[_AXES.index(axis)] for r,c in group)
            return {"min":values[0],"max":values[-1],"extent":values[-1]-values[0]+1,
                    "sum":sum(values)}[op]
        links = sum(adjacent(axis,abs(r-y),abs(c-x)) for r,c in group for y,x in group)
        degree = {"cardinal":4,"diagonal":4,"horizontal":2,"vertical":2,"eight-way":8}[axis]
        return links if op=="internal" else degree*len(group)-links
    out = [tuple(aggregate(g,field) for field in p["fields"]) for g in sorted(parts,key=min)]
    for i,desc in reversed(p["order"]):
        out.sort(key=lambda row:row[i], reverse=desc)
    return out


def verify(fn, request, p):
    source = complete_body(fn, "", emit(p))
    checks = []
    for data in [[], [[],[1,0],[],[0]], [[0,1],[1]], [[1,1,1],[1,0,1],[0,0],[1]],
                 [[0],[0,0,1],[1,1],[1,0,1]]]:
        for mode in ([False, True] if p["switch"] else [None]):
            args = {p["source"]:data,p["switch"]:mode}
            call = fn.name+repr(tuple(args[a.arg] for a in fn.args.posonlyargs+fn.args.args))
            checks.append(dict(example=call,expected=repr(reference(data,mode,p)),clause=request))
    rows = observe_literal_calls(source, fn.name, [c["example"] for c in checks],check_types=True)
    if [r.observed for r in rows]!=[c["expected"] for c in checks]:
        raise ValueError("Grouped reductions disagree with relational calculation")
    return source, checks, p

