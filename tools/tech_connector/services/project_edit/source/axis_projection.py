"""Index, slice and project records on an integer axis.

The planner binds the axis and chooses operations. Verify the sparse implementation
against a dense enumeration before accepting it as a candidate.
"""
from __future__ import annotations

import ast
import json
from dataclasses import dataclass

from .tuple_contracts import selected_column
from .input_coverage import complete_body
from ...prompt.literal_function_probe import observe_literal_calls


@dataclass(frozen=True)
class Axis:
    rows: str
    key: int
    value: int
    width: int
    origin: str
    span: str
    relative: bool
    period: str | None
    include_first: bool
    include_last: bool
    order: str
    invalid: str


def _bind(infer, guide, packet, options):
    schema = {"type":"object", "additionalProperties":False, "required":list(options),
              "properties":{k:{"type":"string", "enum":list(v)} for k,v in options.items()}}
    reply = infer(guide, json.dumps(packet), schema)
    if isinstance(reply, dict) and set(reply) == set(options) and all(
            reply[k] in values for k,values in options.items()):
        return reply
    raise ValueError("Missing or invalid axis bindings")


def interpret(fn, request, infer):
    selected = selected_column(fn)
    if not selected or not isinstance(fn.returns, ast.Name) or fn.returns.id != "list":
        return
    args = fn.args
    params = args.posonlyargs + args.args
    numbers = [p.arg for p in params if isinstance(p.annotation, ast.Name) and p.annotation.id=="int"]
    if (args.kwonlyargs or args.vararg or args.kwarg or args.defaults
            or len(numbers) not in (2,3) or len(params)!=len(numbers)+1
            or any(p.arg.startswith("_axis_") or p.arg in {"range","sorted","abs","ValueError"}
                   for p in params)):
        return
    columns = selected["columns"]
    packet = {"task":request, "source_interface":selected, "integer_parameters":numbers}
    domain = _bind(infer,
        "Select an operation ONLY if it implements the entire request. A slice reports one "
        "column of each matching row along an integer interval. A periodic slice can revisit "
        "the same position multiple times. Choose other for aggregation, additional filters, "
        "different output shape, or unrelated inputs. Bind source identifiers exactly.",
        packet, {"operation":["linear slice","periodic slice","other"],
                 "origin":numbers, "extent":numbers, "extent_type":["absolute endpoint","relative change"],
                 "coordinate":columns, "output":columns})
    if domain["operation"]=="other":
        return
    remainder = set(numbers)-{domain["origin"],domain["extent"]}
    cyclic = domain["operation"]=="periodic slice"
    if (domain["origin"]==domain["extent"] or len(remainder)!=int(cyclic)
            or domain["coordinate"]==domain["output"] or domain["output"]!=selected["result_item"]):
        raise ValueError("Ambiguous or unconsumed axis input")
    period = next(iter(remainder),None)
    from ...prompt.request_evidence import bind_contrasts, contrast_evidence
    packet.update(domain=domain,period=period,
                  opposing_actions=contrast_evidence(request),
                  first="origin before any change",
                  last="destination after the entire change")
    endpoints = bind_contrasts(packet["opposing_actions"],
        {"first":["include","exclude"], "last":["include","exclude"]},
        {"first":{"start","starting","initial","first","origin","beginning",domain["origin"].casefold()},
         "last":{"end","ending","final","last","destination","endpoint"}})
    policy = _bind(infer,
        "Choose endpoint membership in travel direction, independent of sign. Specify the "
        "order among equal keys separately from direction. Source order means the first "
        "input stays first within every equal-key group, regardless of traversal direction. "
        "Use reverse source order ONLY when explicitly instructed to reverse each group. "
        "Reject unsupported semantics. A periodic "
        "domain uses zero-based integer coordinates and requires positive size.",
        packet, {**endpoints,
                 "ties":["source order","reverse source order","other"],
                 "invalid_coordinates":["ValueError","ignore","other"] if cyclic else ["unbounded"]})
    if "other" in policy.values():
        return
    plan = Axis(selected["collection"],columns.index(domain["coordinate"]),columns.index(domain["output"]),
                len(columns),domain["origin"],domain["extent"],domain["extent_type"]=="relative change",
                period,policy["first"]=="include",policy["last"]=="include",
                policy["ties"],policy["invalid_coordinates"])
    return plan


def emit(p):
    """Visit only populated distances. Empty intervals never require a dense scan."""
    lines = []
    if p.period:
        lines += [f"if {p.period} <= 0:", "    raise ValueError()"]
    delta = p.span if p.relative else f"{p.span} - {p.origin}"
    lines += [f"_axis_delta = {delta}", "_axis_dir = -1 if _axis_delta < 0 else 1",
              "_axis_hits = {}", f"for _axis_row in {p.rows}:",
              f"    _axis_key = _axis_row[{p.key}]"]
    if p.period:
        lines += [f"    if not 0 <= _axis_key < {p.period}:",
                  "        raise ValueError()" if p.invalid=="ValueError" else "        continue"]
    lines += [f"    _axis_d = (_axis_key - {p.origin}) * _axis_dir"]
    lower = int(not p.include_first)
    upper = f"abs(_axis_delta) + {int(p.include_last)}"
    if p.period:
        lines += [f"    _axis_d = (_axis_d - {lower}) % {p.period} + {lower}",
                  f"    for _axis_pos in range(_axis_d, {upper}, {p.period}):"]
    else:
        lines += ["    _axis_pos = _axis_d", f"    if {lower} <= _axis_pos < {upper}:"]
    lines += ["        _axis_hits.setdefault(_axis_pos, [])",
              f"        _axis_hits[_axis_pos].append(_axis_row[{p.value}])",
              "_axis_out = []", "for _axis_pos in sorted(_axis_hits):",
              "    _axis_out.extend(_axis_hits[_axis_pos]" +
              ("[::-1]" if p.order=="reverse source order" else "") + ")", "return _axis_out"]
    return "\n".join(lines)


def reference(p, args):
    rows, origin, end = args[p.rows], args[p.origin], args[p.span]
    if p.relative:
        end += origin
    step = 1 if end >= origin else -1
    if p.period:
        size = args[p.period]
        if size <= 0 or (p.invalid == "ValueError" and any(row[p.key] not in range(size) for row in rows)):
            raise ValueError
    if p.order == "reverse source order":
        rows = rows[::-1]
    result = []
    for coordinate in range(origin if p.include_first else origin+step, end+step if p.include_last else end, step):
        key = coordinate % size if p.period else coordinate
        result.extend(row[p.value] for row in rows if row[p.key] == key)
    return result


def checks(fn, plan, request):
    p = plan
    code = complete_body(fn,"",emit(p))
    samples = {}
    for delta, size, positions in [(3,4,[1,3,2,1,0]),(-3,4,[3,2,0,3,1]),
                                   (10,4,[1,0,1]),(-9,4,[0,2,0]),(0,4,[0,1]),
                                   (2,4,[]),(1,4,[-1,4]),(2,0,[])]:
        rows = []
        for i, k in enumerate(positions):
            row = [None]*p.width
            row[p.key], row[p.value] = k, str(i)
            rows.append(tuple(row))
        args = {p.origin:1, p.span:delta if p.relative else 1+delta, p.rows:rows}
        if p.period:
            args[p.period] = size
        call = fn.name+repr(tuple(args[a.arg] for a in fn.args.posonlyargs+fn.args.args))
        try:
            expected = repr(reference(p,args))
        except ValueError:
            expected = "ValueError"
        samples[call] = dict(clause=request, example=call, expected=expected)
    evidence = observe_literal_calls(code,fn.name,list(samples),check_types=True)
    if len(evidence)!=len(samples) or any(row.observed!=sample["expected"]
                                        for row,sample in zip(evidence,samples.values())):
        raise ValueError("Sparse and dense axis calculations disagree")
    return code, list(samples.values())


def grid(fn, request, infer):
    """Bind a regular output axis independently of the source sampling density."""
    from .tuple_contracts import row_shapes, output_columns
    if not isinstance(fn,ast.FunctionDef) or fn.args.defaults or fn.args.kwonlyargs or fn.args.vararg or fn.args.kwarg:
        return
    projected = output_columns(fn, request)
    layouts = row_shapes(fn,request)
    if len(projected)!=2 or len(layouts)!=1:
        return
    rows, cols = next(iter(layouts.items()))
    params = fn.args.posonlyargs+fn.args.args
    integers = [p.arg for p in params if isinstance(p.annotation,ast.Name) and p.annotation.id=="int"]
    if (len(cols) not in (2,3) or len(integers)!=3 or len(params)!=4
            or any(a.arg.startswith("_axis_") or a.arg in {"range","len","min","sorted","ValueError"} for a in params)):
        return
    packet = dict(request=request, source_columns=cols, result_columns=projected, parameters=integers)
    binding = _bind(infer,
        "Choose the output coordinate expression for valid inputs only. The points may be "
        "unrelated to input order. Always adds the upper endpoint when not aligned.",
        packet, {"origin":integers,"upper":integers,"increment":integers,
                 "domain":["origin + i * increment up to upper","other"],
                 "endpoint":["exclude","when aligned","always"]})
    if "other" in binding.values() or {binding["origin"],binding["upper"],binding["increment"]}!=set(integers):
        return
    from ...prompt.request_evidence import conditional_outcomes
    guards = _bind(infer,"Resolve each input precondition independently. Use empty for a requested "
                   "empty result, ValueError for rejection of invalid input, other if unsupported.",
                   dict(packet,parameters=binding,outcomes=conditional_outcomes(request)),
                   {binding["increment"]+" <= 0":["ValueError","empty","other"],
                    binding["origin"]+" > "+binding["upper"]:["empty","ValueError","other"]})
    if "other" in guards.values():
        return
    binding["nonpositive increment"] = guards[binding["increment"]+" <= 0"]
    binding["descending bounds"] = guards[binding["origin"]+" > "+binding["upper"]]
    choices = {"coordinate":cols, "value":cols, "duplicates":["last","first","ValueError","other"],
               "empty":["empty","ValueError","other"], "outside":["nearest","omit","ValueError","other"]}
    if len(cols)==2:
        choices["between"] = ["previous","following","nearest","linear","other"]
    data = _bind(infer,"Resolve the numeric lookup against the original source records. "
                 "Choose switch by field for a per-record calculation policy. Use other if additional "
                 "operations or different outputs are required.",packet,choices)
    if "other" in data.values() or (data["coordinate"],data["value"])!=projected:
        return
    p = dict(binding,**data,rows=rows,cols=cols)
    if len(cols)==3:
        import re
        field, = set(cols)-set(projected)
        # Only a closed, source-declared binary domain can switch the expression.
        pairs = re.findall(r"\b([a-zA-Z_]\w*)\s+or\s+([a-zA-Z_]\w*)\b",request)
        if not pairs:
            return
        labels = list(dict.fromkeys(term for pair in pairs for term in pair))
        methods = ["previous","following","nearest","linear","other"]
        switch = _bind(infer,"Identify the source field values for the two different operations. "
                       "Copy their spelling. Previous and following copy the corresponding value. "
                       "Select which neighbor owns the field on the open interval.",
                       dict(packet,field=field),{"role":["switch by field","ignored","other"],
                       "owner":["previous","following"],
                       "label A":labels,"method A":methods,"label B":labels,"method B":methods})
        if (switch["role"]!="switch by field" or "other" in switch.values() or switch["label A"]==switch["label B"]
                or switch["method A"]==switch["method B"]
                or not any({a,b}=={switch["label A"],switch["label B"]} for a,b in pairs)):
            return
        p.update(selector=field,between=switch["role"],**switch)
    return p


def _grid_body(p):
    src = p["rows"]
    x,y = (p["cols"].index(p[k]) for k in ("coordinate","value"))
    start,end,stride = (p[k] for k in ("origin","upper","increment"))
    def action(key):
        return "raise ValueError()" if p[key]=="ValueError" else "return []"
    lines = [f"if {stride} <= 0:", "    "+action("nonpositive increment"),
             f"if {end} < {start}:", "    "+action("descending bounds"),
             f"if not {src}:", "    "+action("empty"), "_axis_table = {}",
             f"for _axis_row in {src}:", f"    _axis_i = _axis_row[{x}]"]
    if p["duplicates"]!="last":
        lines.extend(["    if _axis_i in _axis_table:",
                      "        continue" if p["duplicates"]=="first" else "        raise ValueError()"])
    lines.extend(["    _axis_table[_axis_i] = _axis_row", "_axis_grid = sorted(_axis_table)",
                  "_axis_result = []","_axis_j = 0",f"_axis_q = {start}",
                  "while _axis_q "+("< " if p["endpoint"]=="exclude" else "<= ")+end+":",
                  "    while _axis_j < len(_axis_grid) and _axis_grid[_axis_j] < _axis_q:",
                  "        _axis_j += 1",
                  "    if _axis_q in _axis_table:",
                  f"        _axis_v = _axis_table[_axis_q][{y}]",
                  "    elif _axis_j == 0 or _axis_j == len(_axis_grid):"])
    if p["outside"]=="nearest":
        lines.append(f"        _axis_v = _axis_table[_axis_grid[0 if _axis_j == 0 else -1]][{y}]")
    elif p["outside"]=="ValueError":
        lines.append("        raise ValueError()")
    else:
        lines.append("        _axis_v = None")
    lines.extend(["    else:", "        _axis_a = _axis_grid[_axis_j-1]",
                  "        _axis_b = _axis_grid[_axis_j]",
                  f"        _axis_u = _axis_table[_axis_a][{y}]", f"        _axis_w = _axis_table[_axis_b][{y}]"])
    formulas = {"previous":"_axis_u","following":"_axis_w",
                "nearest":"_axis_u if _axis_q-_axis_a <= _axis_b-_axis_q else _axis_w",
                "linear":"_axis_u + (_axis_w-_axis_u)*(_axis_q-_axis_a)/(_axis_b-_axis_a)"}
    if "selector" in p:
        i = p["cols"].index(p["selector"])
        anchor = "_axis_a" if p["owner"]=="previous" else "_axis_b"
        lines.extend([f"        if _axis_table[{anchor}][{i}] == {p['label A']!r}:",
                      "            _axis_v = "+formulas[p["method A"]],"        else:",
                      "            _axis_v = "+formulas[p["method B"]]])
    else:
        lines.append("        _axis_v = "+formulas[p["between"]])
    if p["outside"]=="omit":
        lines.extend(["    if _axis_v is not None:", "        _axis_result.append((_axis_q, _axis_v))"])
    else:
        lines.append("    _axis_result.append((_axis_q, _axis_v))")
    if p["endpoint"]=="always":
        lines.extend([f"    if _axis_q == {end}:", "        break", f"    _axis_q = min(_axis_q + {stride}, {end})"])
    else:
        lines.append(f"    _axis_q += {stride}")
    return "\n".join(lines+["return _axis_result"])


def _grid_reference(p,args):
    rows = args[p["rows"]]
    start,end,step = (args[p[k]] for k in ("origin","upper","increment"))
    for condition,key in ((step<=0,"nonpositive increment"),(end<start,"descending bounds"),(not rows,"empty")):
        if condition:
            if p[key]=="ValueError":
                raise ValueError
            return []
    ix, iy = [p["cols"].index(p[k]) for k in ("coordinate","value")]
    positions = [row[ix] for row in rows]
    if p["duplicates"]=="ValueError" and len(positions)!=len(set(positions)):
        raise ValueError
    points = list(range(start,end,step))
    if p["endpoint"]=="always" or (p["endpoint"]=="when aligned" and not (end-start)%step):
        points.append(end)
    def at(x):
        matches = [row for row in rows if row[ix]==x]
        return matches[-1 if p["duplicates"]=="last" else 0]
    result = []
    for x in points:
        a = max((v for v in positions if v<=x),default=None)
        b = min((v for v in positions if v>=x),default=None)
        if a is None or b is None:
            if p["outside"]=="ValueError":
                raise ValueError
            if p["outside"]=="omit":
                continue
            value = at(a if b is None else b)[iy]
        elif a==b:
            value = at(a)[iy]
        else:
            method = p["between"]
            if "selector" in p:
                label = at(a if p["owner"]=="previous" else b)[p["cols"].index(p["selector"])]
                method = {p["label A"]:p["method A"],p["label B"]:p["method B"]}[label]
            if method=="linear":
                value = (at(a)[iy]*(b-x)+at(b)[iy]*(x-a))/(b-a)
            else:
                value = at({"previous":a,"following":b,"nearest":min((a,b),key=lambda v:abs(x-v))}[method])[iy]
        result.append((x,value))
    return result


def grid_checks(fn,p,request):
    code = complete_body(fn,"",_grid_body(p))
    samples = {}
    for start,end,step,n in [(0,7,2,4),(-2,10,3,3),(1,7,1,3),(1,1,2,1),
                             (9,3,2,3),(0,2,0,1),(0,1,1,0),(0,8,4,3)]:
        rows = []
        for x,y,label in [(4,12,"B"),(0,4,"A"),(8,0,"A"),(4,16,"A")][:n]:
            fields = {p["coordinate"]:x,p["value"]:y}
            if "selector" in p:
                fields[p["selector"]]=p["label "+label]
            rows.append(tuple(fields[k] for k in p["cols"]))
        args = {p["rows"]:rows,p["origin"]:start,p["upper"]:end,p["increment"]:step}
        call = fn.name+repr(tuple(args[a.arg] for a in fn.args.posonlyargs+fn.args.args))
        try:
            expected = repr(_grid_reference(p,args))
        except ValueError:
            expected = "ValueError"
        samples[call]=dict(clause=request,example=call,expected=expected)
    traces = observe_literal_calls(code,fn.name,list(samples),check_types=True)
    if (len(traces)!=len(samples) or any(r.observed!=s["expected"] for r,s in zip(traces,samples.values()))):
        raise ValueError("Sequential and random-access projections disagree")
    return code, list(samples.values())
