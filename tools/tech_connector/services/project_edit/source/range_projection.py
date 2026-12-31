"""Algebra for bounded integer ranges. No application vocabulary or task fixtures.

Model selects the roles, ordering, measure, output projection and selection.
Compare a point-set interpreter with separately emitted span arithmetic.
"""
import ast
import re

from .tuple_contracts import layouts

MEASURES = {"all": "x", "covered": "covered", "uncovered": "x - covered",
            "double_covered": "x + covered"}
FILTERS = {"every": None, "positive": "right > left", "empty": "right == left",
           "any_overlap": "hits > 0", "no_overlap": "hits == 0"}
OUTPUTS = {"replace_bounds": "row[:-2] + (left, right)", "bounds": "(left, right)",
           "length": "right - left", "attach_length": "row + (right - left,)",
           "original": "row", "prefix": "row[:-2]"}
ORDERS = {"source": "{rows}", "ascending_start": "sorted({rows}, key=lambda r: r[-2])",
          "descending_start": "sorted({rows}, key=lambda r: r[-2], reverse=True)"}
RESERVED = {"ranges","out","row","raw","a","b","x","covered","hits","left","right",
            "mapped","min","max","sorted","r","pair"}


def tools(fn, request):
    if not fn or not isinstance(fn.returns, ast.Name) or fn.returns.id != "list":
        return None
    args = fn.args
    params = args.posonlyargs + args.args
    if args.kwonlyargs or args.vararg or args.kwarg or args.defaults or len(params) != 3:
        return None
    widths = layouts(fn, request)
    bounds = [p.arg for p in params if isinstance(p.annotation, ast.Name) and p.annotation.id == "int"]
    if (len(widths) != 2 or len(bounds) != 1 or any(p.arg in RESERVED for p in params)
            or not re.search(r"\bhalf[- ]open\b", request, re.I)):
        return None
    return {"rows": list(widths), "mask": list(widths), "upper": bounds,
            "measure": list(MEASURES), "keep": list(FILTERS), "output": list(OUTPUTS),
            "order": list(ORDERS)}

def meanings(plan, *, review=False):
    """Describe primitive effects with the actual source names, not opaque tool IDs."""
    rows, mask = plan["rows"], plan["mask"]
    if review:
        return {
            "measure": dict(all="each position contributes 1",
                covered=f"inside {mask}: 1, outside: 0",
                uncovered=f"inside {mask}: 0, outside: 1",
                double_covered=f"inside {mask}: 2, outside: 1"),
            "output": dict(original="all original fields, unchanged", bounds="new bounds only",
                replace_bounds="same tuple structure, with updated coordinates",
                length="a number instead of a tuple", attach_length="wider tuple including length",
                prefix="only the original non-coordinate fields"),
            "keep": dict(empty="only zero length", positive="only positive length",
                every="all rows", any_overlap=f"intersects {mask}", no_overlap=f"disjoint from {mask}"),
            "order": dict(source="original sequence", ascending_start="earliest first",
                          descending_start="latest first")}
    return {
        "measure": dict(all="preserve coordinates", covered=f"keep only regions in {mask}",
            uncovered=f"remove regions in {mask}", double_covered=f"duplicate regions in {mask}"),
        "output": dict(original=f"unmodified {rows}", bounds="discard metadata, emit coordinate pairs",
            replace_bounds=f"transformed {rows} with metadata intact", length="durations only",
            attach_length="append quantity to input tuple", prefix="discard coordinates, emit metadata"),
        "keep": dict(every="retain even empty rows", positive="discard nonpositive results",
            empty="discard all nonempty results", any_overlap=f"discard rows outside {mask}",
            no_overlap=f"discard rows touching {mask}"),
        "order": dict(source="preserve row order", ascending_start="sort increasing by position",
                      descending_start="sort decreasing by position")}


def decision(roles, *, review=False):
    fields = {"requirement": {"type": "string", "minLength": 1},
              **{key: {"enum": list(labels.values())} for key, labels in meanings(roles, review=review).items()},
              "complete": {"type": "boolean"}}
    return {"type": "object", "additionalProperties": False, "required": list(fields), "properties": fields}


def resolve(roles, reply, fn, request, *, review=False):
    if not isinstance(reply, dict):
        raise ValueError("Invalid projection")
    plan = {**roles, "complete": reply.get("complete"), "evidence": reply.get("requirement")}
    for key, labels in meanings(roles, review=review).items():
        plan[key] = next((k for k, label in labels.items() if label == reply.get(key)), None)
    validate(plan, fn, request)
    return plan


def validate(plan, fn, request):
    options = tools(fn, request)
    if (not options or not isinstance(plan, dict) or plan.keys() != options.keys() | {"evidence","complete"}
            or plan["complete"] is not True or plan["rows"] == plan["mask"]
            or any(plan[key] not in values for key, values in options.items())
            or not isinstance(plan["evidence"], str) or not plan["evidence"].strip()
            or plan["evidence"] not in request):
        raise ValueError("Unbound projection")


def emit(plan, fn, request):
    validate(plan, fn, request)
    upper, mask = plan["upper"], plan["mask"]
    widths = layouts(fn, request)
    key = widths[mask] - 2
    source = ORDERS[plan["order"]].format(rows=plan["rows"]).replace("[-2]", f"[{widths[plan['rows']]-2}]")
    test = FILTERS[plan["keep"]]
    lines = [
        "ranges = []",
        f"for pair in sorted({mask}, key=lambda r: r[{key}]):",
        f"    a, b = max(0, pair[-2]), min({upper}, pair[-1])",
        "    if b <= a:",
        "        continue",
        "    if ranges and a <= ranges[-1][1]:",
        "        ranges[-1] = (ranges[-1][0], max(b, ranges[-1][1]))",
        "    else:",
        "        ranges.append((a, b))",
        "out = []",
        f"for row in {source}:",
        "    mapped = []",
        "    hits = 0",
        "    for raw in row[-2:]:",
        f"        x = max(0, min({upper}, raw))",
        "        covered = 0",
        "        for a, b in ranges:",
        "            if a >= x:",
        "                break",
        "            covered += min(x, b) - a",
        "        hits = covered - hits",
        "        mapped.append(" + MEASURES[plan["measure"]] + ")",
        "    left, right = mapped"]
    if test:
        lines.extend([f"    if not ({test}):", "        continue"])
    lines.extend(["    out.append(" + OUTPUTS[plan["output"]] + ")", "return out"])
    return "\n".join(lines)


def interpret(plan, data):
    """Small-input specification. Enumerate points, without sorting or merging masks."""
    domain = set(range(data[plan["upper"]]))
    masked = {i for i in domain if any(r[-2] <= i < r[-1] for r in data[plan["mask"]])}
    weights = {"all":list(domain), "covered":list(masked), "uncovered":list(domain - masked),
               "double_covered":list(domain) + list(masked)}[plan["measure"]]
    rows = data[plan["rows"]]
    if plan["order"] != "source":
        rows = sorted(rows, key=lambda r:r[-2], reverse=plan["order"] == "descending_start")
    result = []
    for row in rows:
        lo, hi = [sum(i < pos for i in weights) for pos in row[-2:]]
        overlap = any(row[-2] <= i < row[-1] for i in masked)
        if {"positive":hi > lo, "empty":lo == hi, "every":True,
            "any_overlap":overlap, "no_overlap":not overlap}[plan["keep"]]:
            result.append({"replace_bounds":(*row[:-2],lo,hi), "bounds":(lo,hi),
                           "length":hi-lo, "attach_length":(*row,hi-lo),
                           "original":row, "prefix":row[:-2]}[plan["output"]])
    return result


def checks(plan, fn, request):
    """Compare compilation to denotational semantics on two small domains."""
    validate(plan, fn, request)
    widths = layouts(fn, request)
    names = [arg.arg for arg in fn.args.posonlyargs + fn.args.args]
    probes = []
    for limit, rows, mask in (
        (8, [(5, 9), (-1, 4), (3, 5)], [(3, 6), (2, 4), (3, 6)]),
        (5, [(0, 2), (2, 3), (3, 5)], [(4, 7), (-1, 1)]),
    ):
        data = {plan["upper"]: limit}
        for key, spans in ((plan["rows"], rows), (plan["mask"], mask)):
            data[key] = [(i,) * (widths[key] - 2) + span for i, span in enumerate(spans)]
        args = tuple(data[name] for name in names)
        probes.append(dict(example=fn.name + repr(args), expected=repr(interpret(plan, data)),
                           clause=plan["evidence"]))
    return probes


def coverage(fn, request, infer):
    """Reduce overlapping intervals with independent partition, priority and projection."""
    from .tuple_contracts import row_shapes
    from ...prompt.request_evidence import mask_literals
    from ...prompt.planning_window_service import choose_fields, distinct_bindings
    if (not fn or not isinstance(fn.returns,ast.Name) or fn.returns.id!="dict"
            or fn.args.defaults or fn.args.kwonlyargs or fn.args.vararg or fn.args.kwarg
            or not re.search(r"\bhalf[- ]open\b",mask_literals(request),re.I)):
        return
    params = fn.args.posonlyargs+fn.args.args
    rows = row_shapes(fn,request)
    numbers = [a.arg for a in params if isinstance(a.annotation,ast.Name) and a.annotation.id=="int"]
    if (len(params)!=3 or len(rows)!=1 or len(numbers)!=2 or
            any(a.arg.startswith("_rp_") or a.arg in ("enumerate","sorted","range","len","max","min","set")
                for a in params)):
        return
    (source,columns), = rows.items()
    if len(columns)<3:
        return
    context = dict(request=request,source=source,fields=columns,arguments=numbers)
    roles = distinct_bindings({"lower bound":numbers,"upper bound":numbers,
                               "interval start":columns,"interval end":columns},
        lambda options,fixed,prior:choose_fields(infer,"Assign range endpoints. Parameters "
            "bound the domain. Input columns define the original intervals.",
            dict(context,fixed=fixed),options))
    if not roles:
        return
    axes = choose_fields(infer,"Identify the grouping for simultaneous competition separately "
        "from the key of the final totals. Columns with different partition values compete "
        "independently. Global means all records compete together. A duration sum counts "
        "covered units. Choose other if these operations are insufficient.",dict(context,roles=roles),
        {"partition":[*columns,"global"],"output key":columns,
         "measure":["duration sum","other"],"keys with zero":["omit","other"]})
    if "other" in axes.values():
        return
    priority = choose_fields(infer,"Choose which active records contribute during an overlap "
        "within one partition. Original input order and original endpoints are unaffected "
        "by clipping. Use other when the requested priority or tie break is unavailable.",
        dict(context,roles=roles,aggregation=axes),
        {"preference":["earliest start","latest start","earliest end","latest end",
                       "input order","all active","other"],
         "coordinates":["original","clipped"],"input tie":["first","last","other"]})
    if "other" in priority.values():
        return
    from ...prompt.request_evidence import request_units
    # Resolve the origin of a comparison operand locally: changing the output
    # domain does not necessarily change the space used to rank contributors.
    basis = set()
    for unit in request_units(request):
        clause = mask_literals(unit).lower()
        if re.search(r"\b(?:not|never|unless|instead|except|avoid)\b",clause):
            continue
        basis.update(re.findall(r"\b(?:earliest|latest|lowest|highest|smallest|largest)\s+"
                                r"(original|clipped)\s+\w+",clause))
    if len(basis)==1:
        priority["coordinates"] = basis.pop()
    p = dict(source=source, lower=roles["lower bound"],upper=roles["upper bound"],
             begin=columns.index(roles["interval start"]),end=columns.index(roles["interval end"]),
             group=columns.index(axes["partition"]) if axes["partition"]!="global" else None,
             key=columns.index(axes["output key"]),width=len(columns),**priority)
    return _coverage_checks(fn,request,p)


def _coverage_body(p):
    """Use constant-coverage segments so work never scales with absolute time."""
    starts = f"_rp_row[{p['begin']}]"
    ends = f"_rp_row[{p['end']}]"
    group = f"_rp_row[{p['group']}]" if p["group"] is not None else "None"
    preference = p["preference"]
    metric = "0"
    if preference.endswith("start"):
        metric = starts if p["coordinates"]=="original" else "_rp_lo"
    elif preference.endswith("end"):
        metric = ends if p["coordinates"]=="original" else "_rp_hi"
    if preference.startswith("earliest"):
        metric = "-"+metric
    tie = "_rp_i" if p["input tie"]=="last" else "-_rp_i"
    lines = ["_rp_totals = {}", "_rp_parts = {}",
             f"for _rp_i, _rp_row in enumerate({p['source']}):",
             f"    _rp_lo = max({p['lower']}, {starts})", f"    _rp_hi = min({p['upper']}, {ends})",
             "    if _rp_hi <= _rp_lo:", "        continue",
             f"    _rp_key = _rp_row[{p['key']}]"]
    if preference=="all active":
        lines.append("    _rp_totals[_rp_key] = _rp_totals.get(_rp_key, 0) + (_rp_hi - _rp_lo)")
    else:
        lines += [f"    _rp_group = {group}","    if _rp_group not in _rp_parts:",
                  "        _rp_parts[_rp_group] = []",
                  f"    _rp_parts[_rp_group].append((_rp_lo, _rp_hi, ({metric}, {tie}), _rp_key))",
                  "for _rp_rows in _rp_parts.values():",
                  "    _rp_edges = set()", "    for _rp_lo, _rp_hi, _rp_rank, _rp_key in _rp_rows:",
                  "        _rp_edges.add(_rp_lo)", "        _rp_edges.add(_rp_hi)",
                  "    _rp_points = sorted(_rp_edges)",
                  "    for _rp_j in range(1, len(_rp_points)):",
                  "        _rp_x = _rp_points[_rp_j - 1]", "        _rp_best = None",
                  "        for _rp_lo, _rp_hi, _rp_rank, _rp_key in _rp_rows:",
                  "            if _rp_lo <= _rp_x < _rp_hi and (_rp_best is None or _rp_rank > _rp_best):",
                  "                _rp_best = _rp_rank", "                _rp_winner = _rp_key",
                  "        if _rp_best is not None:",
                  "            _rp_length = _rp_points[_rp_j] - _rp_x",
                  "            _rp_totals[_rp_winner] = _rp_totals.get(_rp_winner, 0) + _rp_length"]
    return "\n".join(lines+["return _rp_totals"])


def _coverage_checks(fn,request,p):
    from .input_coverage import complete_body
    from ...prompt.literal_function_probe import observe_literal_calls
    def measure(rows, lower, upper):
        answer, first = {}, {}
        order = p["preference"]
        groups = {}
        for i, row in enumerate(rows):
            if max(lower,row[p["begin"]])<min(upper,row[p["end"]]):
                groups.setdefault(row[p["group"]] if p["group"] is not None else None,i)
        for x in range(lower,upper):
            active = [row for row in rows if row[p["begin"]]<=x<row[p["end"]]]
            if order!="all active":
                if p["input tie"]=="last":
                    active.reverse()
                if order!="input order":
                    def coordinate(r):
                        if order.endswith("start"):
                            return (max(lower,r[p["begin"]]) if p["coordinates"]=="clipped"
                                    else r[p["begin"]])
                        return min(upper,r[p["end"]]) if p["coordinates"]=="clipped" else r[p["end"]]
                    active.sort(key=coordinate,reverse=order.startswith("latest"))
                winners = {}
                for row in active:
                    winners.setdefault(row[p["group"]] if p["group"] is not None else None,row)
                active = winners.values()
            for winner in active:
                k = winner[p["key"]]
                answer[k] = answer.get(k,0)+1
                part = winner[p["group"]] if p["group"] is not None else None
                ordinal = rows.index(winner) if order=="all active" else groups[part]
                first[k] = min(first.get(k,(ordinal,x)),(ordinal,x))
        return {k:answer[k] for k in sorted(answer,key=first.get)}
    code = complete_body(fn,"",_coverage_body(p))
    rows = []
    for a,b,g,k in [(1,6,1,2),(-1,8,1,3),(2,4,2,3),(3,6,1,1),(3,5,1,2),(4,4,2,1)]:
        row = [k]*p["width"]
        if p["group"] is not None:
            row[p["group"]] = g
        row[p["begin"]],row[p["end"]] = a,b
        rows.append(tuple(row))
    probes = []
    for data,lo,hi in [(rows,0,7),(rows[::-1],2,4),(rows[:2],2,6),([],0,3),(rows,3,3)]:
        args = {p["source"]:data,p["lower"]:lo,p["upper"]:hi}
        call = fn.name+repr(tuple(args[a.arg] for a in fn.args.posonlyargs+fn.args.args))
        probes.append(dict(clause=request,example=call,expected=repr(measure(data,lo,hi))))
    observed = observe_literal_calls(code,fn.name,[c["example"] for c in probes],check_types=True)
    if len(observed)!=len(probes) or any(list(ast.literal_eval(a.observed).items())!=list(ast.literal_eval(b["expected"]).items())
                                         for a,b in zip(observed,probes)):
        raise ValueError("Segment projection disagrees with point sampling")
    return code,probes,p


def transform(fn, request, infer, *, preservation=()):
    """Bind a piecewise translation on a sequence of intervals with attached attributes."""
    from .tuple_contracts import row_shapes
    from ...prompt.planning_window_service import choose_fields, confirm_effects
    if not isinstance(fn, ast.FunctionDef) or not isinstance(fn.returns, ast.Name) or fn.returns.id != "list":
        return
    a = fn.args
    args = a.posonlyargs + a.args
    names = [x.arg for x in args]
    scalars = [x.arg for x in args if isinstance(x.annotation,ast.Name) and x.annotation.id == "int"]
    shapes = row_shapes(fn, request)
    if (a.defaults or a.kwonlyargs or a.vararg or a.kwarg or len(names)!=3 or len(scalars)!=2
            or len(shapes)!=1 or any(n.startswith("_rp_") or n=="ValueError" for n in names)):
        return
    (rows, fields), = shapes.items()
    widths = [c for c in fields if re.search(r"(?:^|_)(?:length|duration|width|extent|span)$",c,re.I)]
    if not widths:
        return
    from ...prompt.request_evidence import mask_literals, unchanged_groups
    text = mask_literals(request)
    coordinates = [s for s in scalars if re.search(
        rf"\b(?:at|from|after|before)\s+(?:frame|index|position|point|time|offset|coordinate)\s+{re.escape(s)}\b",
        text, re.I)]
    protected = unchanged_groups(request, fields)
    context = {"request":request, "arguments":names, "fields":fields}
    options = {"range extent":widths, "position axis":[c for c in fields if c not in widths],
               "amount of translation":scalars, "rule":["piecewise displacement","unsupported"]}
    if len(coordinates)==1:
        options.pop("amount of translation")
        context["explicit boundary"] = coordinates[0]
    roles = choose_fields(infer, "Identify a transformation moving intervals relative to a boundary. "
                          "Select the global position and extent of each input interval, and the "
                          "displacement parameter. Select unsupported if this changes the shape of "
                          "the record, row order, requires unrelated computation or aggregation.", context, options)
    if roles["rule"]=="unsupported":
        return
    x, n = fields.index(roles["position axis"]), fields.index(roles["range extent"])
    delta = (next(s for s in scalars if s not in coordinates) if len(coordinates)==1
             else roles["amount of translation"])
    cut, = set(scalars)-{delta}
    plan = dict(rows=rows, start=x, extent=n, amount=delta, pivot=cut, fields=fields)
    context["roles"] = plan
    context["preserve_if_true"] = list(protected)
    options = {"move": ["left portion", "right portion", "all", "unsupported"],
               "sign": ["increase", "decrease"],
               "spanning boundary": ["partition", "translate together", "preserve"],
               "negative displacement": ["error", "allow", "no change"]}
    meaning = {"left portion":"before the pivot only", "right portion":"from the pivot onward",
               "all":"both sides", "unsupported":"different operation",
               "increase":"add amount to position","decrease":"subtract amount from position",
               "partition":"separate fragments on either side", "translate together":"shift the entire interval",
               "preserve":"keep whole interval unchanged", "allow":"use signed amount",
               "error":"raise ValueError","no change":"return original rows",
               "copy":"unchanged data", "relative":"advance by the offset inside original interval",
               "translate":"also shift this coordinate with the global position",
               "exclude when true":"truthy flag leaves entire row unchanged",
               "exclude when false":"only process if truthy"}
    for i,field in enumerate(fields):
        if i not in (x,n) and field not in protected:
            options[field] = ["copy", "relative", "translate", "exclude when true", "exclude when false"]
    decisions = choose_fields(infer, "Select which positions move, and the effect on each attached column. "
                              "Independent continuous coordinates use relative offsets within the old "
                              "interval. Exclude means bypass the transformation entirely. "
                              "Select unsupported if the options do not cover the request.", context, options)
    decisions = confirm_effects(infer, context, options, meaning, decisions)
    if decisions["move"] == "unsupported":
        return
    decisions.update(dict.fromkeys(protected, "exclude when true"))
    plan["operations"] = decisions
    code, probes = _verify_transform(fn, request, plan)
    # Cite a preservation requirement only when switching the flag alone
    # changes the measured result of an otherwise identical transformation.
    for field, source in protected.items():
        matches = [clause for clause in preservation if clause in source and
                   re.search(r"\b" + re.escape(field) + r"\b", clause, re.I)]
        if len(matches)!=1:
            continue
        for probe in probes:
            values = ast.literal_eval(ast.parse(probe["example"],mode="eval").body.args[names.index(rows)])
            expected = ast.literal_eval(probe["expected"]) if probe["expected"].startswith("[") else []
            if any(untouched in expected and original not in expected and
                   [i for i,(a,b) in enumerate(zip(original,untouched)) if a!=b] == [fields.index(field)]
                   for original,untouched in zip(values[::2], values[1::2])):
                probe["clause"] = matches[0]
                break
    return code, probes, plan


def _transform_body(p):
    d, x, width, delta, cut = p["operations"],p["start"],p["extent"],p["amount"],p["pivot"]
    body = []
    if d["negative displacement"] != "allow":
        body.extend([f"if {delta} < 0:", "    raise ValueError()" if d["negative displacement"]=="error"
                     else f"    return {p['rows']}[:]"])
    body += ["_rp_result = []", f"for _rp_row in {p['rows']}:",
             f"    _rp_x = _rp_row[{x}]",f"    _rp_n = _rp_row[{width}]"]
    bypass = [f"{delta} == 0"]
    for i, name in enumerate(p["fields"]):
        if d.get(name) == "exclude when true":
            bypass.append(f"_rp_row[{i}]")
        if d.get(name) == "exclude when false":
            bypass.append(f"not _rp_row[{i}]")
    body += ["    if " + " or ".join(bypass)+":", "        _rp_result.append(_rp_row)", "        continue"]
    displacement = delta if d["sign"] == "increase" else "-"+delta
    def part(offset, amount, moving):
        terms = []
        for i, field in enumerate(p["fields"]):
            value = f"_rp_row[{i}]"
            if i==width:
                value = amount
            else:
                if (i==x or d.get(field)=="relative") and offset:
                    value += " + " + offset
                if moving and (i==x or d.get(field)=="translate"):
                    value += " + " + displacement
            terms.append(value)
        return "        _rp_result.append((" + ", ".join(terms) + "))"
    left, right = d["move"]!="right portion", d["move"]!="left portion"
    body += [f"    if _rp_x >= {cut}:", part("", "_rp_n", right),
             f"    elif _rp_x + _rp_n <= {cut}:", part("", "_rp_n", left), "    else:"]
    if d["spanning boundary"] == "partition":
        body += [f"        _rp_offset = {cut} - _rp_x", part("", "_rp_offset",left),
                 part("_rp_offset","_rp_n - _rp_offset",right)]
    else:
        body.append(part("", "_rp_n", d["spanning boundary"]=="translate together"))
    return "\n".join(body + ["return _rp_result"])


def _sample_transform(p, rows, at, change):
    """Independently reconstruct runs by mapping each original unit position."""
    from itertools import groupby
    d, fields = p["operations"], p["fields"]
    if change < 0 and d["negative displacement"] == "error":
        return "ValueError"
    if change == 0 or change < 0 and d["negative displacement"]=="no change":
        return repr(rows)
    output = []
    for row in rows:
        if any(d.get(name) == ("exclude when true" if v else "exclude when false")
               for name,v in zip(fields,row)):
            output.append(row)
            continue
        start, count = row[p["start"]], row[p["extent"]]
        sides = [start+i >= at for i in range(count)]
        mixed = len(set(sides)) > 1
        for side, offsets in groupby(range(count), key=lambda i: sides[i] if (
                d["spanning boundary"]=="partition" or not mixed) else None):
            moved = (d["spanning boundary"]=="translate together" if side is None else
                     d["move"] in ("all","right portion" if side else "left portion"))
            offsets = list(offsets)
            out = list(row)
            out[p["extent"]] = len(offsets)
            for i, name in enumerate(fields):
                if i == p["start"] or d.get(name)=="relative":
                    out[i] += offsets[0]
                if moved and (i == p["start"] or d.get(name)=="translate"):
                    out[i] += change * (1 if d["sign"]=="increase" else -1)
            output.append(tuple(out))
    return repr(output)


def _verify_transform(fn, request, p):
    from ...prompt.literal_function_probe import observe_literal_calls
    from .input_coverage import complete_body
    samples = []
    for start in [5,2,0,4]:
        for exclude in [False, True]:
            row = [exclude if p["operations"].get(name,"").startswith("exclude") else 30+i
                   for i,name in enumerate(p["fields"])]
            row[p["start"]],row[p["extent"]] = start,4
            samples.append(tuple(row))
    code = complete_body(fn,"",_transform_body(p))
    examples = {}
    for cut,delta in [(4,3),(2,0),(7,1),(6,-2),(0,4),(11,2)]:
        data = {p["rows"]: samples, p["pivot"]: cut, p["amount"]: delta}
        example = fn.name + repr(tuple(data[arg.arg] for arg in fn.args.posonlyargs+fn.args.args))
        examples[example] = _sample_transform(p,samples,cut,delta)
    observations = observe_literal_calls(code, fn.name, list(examples), check_types=True)
    if len(observations) != len(examples) or any(row.observed!=value
                                                 for row,value in zip(observations,examples.values())):
        raise ValueError("Piecewise and unit projections disagree")
    return code, [dict(clause=request,example=k,expected=v) for k,v in examples.items()]
