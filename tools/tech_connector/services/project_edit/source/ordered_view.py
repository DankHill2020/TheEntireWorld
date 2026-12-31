"""Plan ordered data operations once, sharing the key across all consumers."""
from __future__ import annotations

import ast
import re
from functools import cmp_to_key

from ...prompt.literal_function_probe import nullable_parameters, observe_literal_calls
from ...prompt.planning_window_service import choose_fields, confirm_effects
from ...prompt.request_evidence import mask_literals
from .tuple_contracts import row_shapes, declared_outputs
from .input_coverage import complete_body


def ordered_pairs(fn,request,infer):
    """Match two primitive streams under a model-bound ranking and consumption policy."""
    from .tuple_contracts import parallel_streams
    streams = parallel_streams(fn,request)
    if (len(streams)!=2 or not isinstance(fn.returns,ast.Name) or fn.returns.id!="tuple"
            or not set(streams.values()) <= {"number","integer"}):
        return
    args = fn.args.posonlyargs+fn.args.args
    if len(args)!=3 or any(a.arg.startswith("_tc_") or a.arg in
            ("set","enumerate","sorted","abs","ValueError") for a in args):
        return
    limit, = [a for a in args if a.arg not in streams]
    if limit.annotation.id not in ("int","float"):
        return
    context = {"task":request,"collections":list(streams),"bound":limit.arg}
    choices = choose_fields(infer,"Choose only for a greedy pair join. Process one driving record "
            "at a time and select one eligible match from the other input. The two outputs must be "
            "matched pairs in selection order and unmatched entries from the second stream. "
            "Choose other when additional requirements cannot be represented.",context,
            {"join":["pair once","allow reuse","other"],"driving stream":list(streams),
             "process":["ascending values","descending values","input order"],
             "pairs":["positions","values","other"],"leftovers":["positions","values","other"],
             "leftover order":["original","ascending values","descending values"]})
    if "other" in choices.values():
        return
    source = choices["driving stream"]
    target, = [x for x in streams if x!=source]
    from ...prompt.request_evidence import traversal_order
    order = traversal_order(request, subject=source, streams=streams)
    if order:
        choices["process"] = "ascending values" if order == "chronological" else "input order"
    rules = choose_fields(infer,"Decide eligibility separately from ranking. First choose the "
        "permitted distances, then the candidate preference and tie breakers in priority order. "
        "A smaller value and an earlier arrival are different tie breakers.",dict(context,candidates=target),
        {"distance":["absolute","forward only","backward only","other"],
         "bound":["inclusive","exclusive","other"], "negative":["raise ValueError","no matches","other"],
         "priority":["nearest","farthest","lowest value","highest value","first received","last received"],
         "ties":["smaller value first","larger value first","input order"],
         "final tie":["lower index","higher index"]})
    if "other" in rules.values():
        return
    p = dict(choices,**rules,source=source,target=target,limit=limit.arg)
    return pair_checks(fn,p,request)


def _ordered_stream(source,order):
    rows = f"enumerate({source})"
    sign = "-" if order=="descending values" else ""
    return f"sorted([({sign}_tc_v, _tc_i) for _tc_i, _tc_v in {rows}])"


def _indexed_loop(source,order,i,v):
    if order in ("input order","original"):
        return f"for {i}, {v} in enumerate({source}):"
    return f"for _tc_order, {i} in {_ordered_stream(source,order)}:\n    {v} = {source}[{i}]"


def _pair_code(p):
    source,target,bound = p["source"],p["target"],p["limit"]
    score = {"nearest":"_tc_d","farthest":"-_tc_d","lowest value":"_tc_y",
             "highest value":"-_tc_y","first received":"_tc_j","last received":"-_tc_j"}
    key = [score[p["priority"]]]
    if p["ties"] != "input order":
        key.append("_tc_y" if p["ties"]=="smaller value first" else "-_tc_y")
    key.append("_tc_j" if p["final tie"]=="lower index" else "-_tc_j")
    lines = []
    if p["negative"]=="raise ValueError":
        lines += [f"if {bound} < 0:", "    raise ValueError('Expected a nonnegative bound')"]
    lines += ["_tc_used = set()", "_tc_pairs = []",_indexed_loop(source,p["process"],"_tc_i","_tc_x"),
              "    _tc_best = None",f"    for _tc_j, _tc_y in enumerate({target}):"]
    if p["join"]=="pair once":
        lines += ["        if _tc_j in _tc_used:","            continue"]
    if p["distance"]!="absolute":
        side = "<" if p["distance"]=="forward only" else ">"
        lines += [f"        if _tc_y {side} _tc_x:","            continue"]
    reject = ">" if p["bound"]=="inclusive" else ">="
    pair = "_tc_i, _tc_match" if p["pairs"]=="positions" else f"_tc_x, {target}[_tc_match]"
    rest = "_tc_j" if p["leftovers"]=="positions" else "_tc_y"
    lines += ["        _tc_d = abs(_tc_y - _tc_x)", f"        if _tc_d {reject} {bound}:",
              "            continue", "        _tc_rank = ("+", ".join(key)+")",
              "        if _tc_best is None or _tc_rank < _tc_best:",
              "            _tc_best = _tc_rank","            _tc_match = _tc_j",
              "    if _tc_best is not None:","        _tc_used.add(_tc_match)",
              f"        _tc_pairs.append(({pair}))","_tc_unused = []",
              _indexed_loop(target,p["leftover order"],"_tc_j","_tc_y"),
              "    if _tc_j not in _tc_used:",f"        _tc_unused.append({rest})",
              "return _tc_pairs, _tc_unused"]
    return "\n".join(lines)


def _pair_reference(p,left,right,limit):
    if limit<0 and p["negative"]=="raise ValueError":
        return "ValueError"
    remaining = set(range(len(right)))
    def order(data,kind):
        return sorted(range(len(data)),key=data.__getitem__,reverse=kind=="descending values") if (
            kind.endswith("values")) else range(len(data))
    pairs = []
    for i in order(left,p["process"]):
        options = sorted(remaining) if p["join"]=="pair once" else list(range(len(right)))
        if p["distance"]=="forward only":
            options = [j for j in options if right[j]>=left[i]]
        if p["distance"]=="backward only":
            options = [j for j in options if right[j]<=left[i]]
        def distance(j):
            return abs(left[i]-right[j])
        options = [j for j in options if distance(j)<limit or (distance(j)==limit and p["bound"]=="inclusive")]
        if not options:
            continue
        options.sort(reverse=p["final tie"]=="higher index")
        if p["ties"]!="input order":
            options.sort(key=right.__getitem__,reverse=p["ties"]=="larger value first")
        if p["priority"] in ("nearest","farthest"):
            options.sort(key=distance,reverse=p["priority"]=="farthest")
        elif p["priority"].endswith("value"):
            options.sort(key=right.__getitem__,reverse=p["priority"]=="highest value")
        else:
            options.sort(reverse=p["priority"]=="last received")
        selected = options[0]
        remaining.discard(selected)
        pairs.append((i,selected) if p["pairs"]=="positions" else (left[i],right[selected]))
    rest = [j if p["leftovers"]=="positions" else right[j]
            for j in order(right,p["leftover order"]) if j in remaining]
    return repr((pairs,rest))


def pair_checks(fn,p,request):
    code = complete_body(fn,"",_pair_code(p))
    examples = []
    for left,right,limit in [([3,2,2],[4,1,1,8],1),([2],[3,1,1],1),([3,1,7],[2],1),
                             ([],[4,1],0),([1],[],1),([0,0],[0],0),([3],[2],-1)]:
        args = {p["source"]:left,p["target"]:right,p["limit"]:limit}
        call = fn.name+repr(tuple(args[a.arg] for a in fn.args.posonlyargs+fn.args.args))
        examples.append(dict(clause=request,example=call,expected=_pair_reference(p,left,right,limit)))
    rows = observe_literal_calls(code,fn.name,[x["example"] for x in examples],check_types=True)
    if [x.observed for x in rows]!=[x["expected"] for x in examples]:
        raise ValueError("Joined selection and stable-sort calculation disagree")
    return code,examples,p


def _contract(fn, request):
    if (not isinstance(fn, ast.FunctionDef) or fn.args.defaults or fn.args.kwonlyargs
            or fn.args.vararg or fn.args.kwarg):
        return
    rows = row_shapes(fn, request)
    if len(rows) != 1:
        return
    (source, fields), = rows.items()
    args = fn.args.posonlyargs + fn.args.args
    if any(a.arg.startswith("_tc_") or a.arg in {"sorted", "len", "ValueError"} for a in args):
        return
    inputs = {a.arg: ast.unparse(a.annotation) if a.annotation else "" for a in args if a.arg != source}
    bounds = [k for k, v in inputs.items() if v == "tuple"]
    sizes = [k for k, v in inputs.items() if v == "int"]
    if len(bounds) != 1 or len(sizes) > 1 or len(inputs) != len(sizes) + 1:
        return
    names = {tuple(col.strip() for col in match.split(",")) for match in re.findall(
        r"(?<!\w)\(\s*(\w+(?:\s*,\s*\w+)+)\s*\)", mask_literals(request))}
    outputs = declared_outputs(fn, request)
    keys = [k for k in names if k not in (fields, outputs) and set(k) <= set(fields)
            and len(k) == len(set(k))]
    if len(keys) != 1 or not (outputs or isinstance(fn.returns, ast.Name) and fn.returns.id == "list"):
        return
    return dict(source=source, fields=fields, key=keys[0], bound=bounds[0],
                optional=bounds[0] in nullable_parameters(fn, request),
                limit=next(iter(sizes), None), outputs=outputs)


def interpret(fn, request, infer):
    frame = _contract(fn, request)
    if not frame:
        return
    # Offer both directions per component. A tuple boundary and the data
    # must always be compared in exactly the same coordinate system.
    options = {}
    aliases = {}
    def field(name, **menu):
        options[name] = list(menu)
        for operation, effect in menu.items():
            if operation in aliases and aliases[operation] != effect:
                raise ValueError("Ambiguous operator")
            aliases[operation] = effect

    for col in frame["key"]:
        field("order " + col, ascending="smaller first", descending="larger first")
    field("filter by " + frame["bound"], after="strictly later in display order",
          before="strictly earlier in display order", through="before or equal",
          starting="after or equal", unsupported="other calculation")
    field("distinct by", all_rows="retain duplicates",
          **{"group "+c: "one winner per "+c for c in frame["fields"]})
    field("on equal ranks", earlier="keep first received", later="keep last received")
    if frame["limit"]:

        field("invalid limit", nonpositive="raise ValueError for zero or negative",
              negative="reject only below zero", no_error="use Python slicing")
    for output in frame["outputs"]:
        field("return " + output, rows="list of selected original records", count="number returned",
              remaining="number omitted", first_key="first visible key or None",
              last_key="last visible key or None", continuation="last visible key only if more remain",
              next_key="key of first omitted record or None", unsupported="other calculation")
    packet = {"request": request, "interface": frame}
    decisions = choose_fields(infer, "Choose operators for a sorted view of unchanged rows. "
        "Rank records first, resolve duplicates, filter using the rank and slice. "
        "Choose unsupported if this cannot express the request. Match named outputs in order.",
        packet, options)
    decisions = confirm_effects(infer, packet, options, aliases, decisions)
    if "unsupported" in decisions.values():
        return
    # Express selection against the resolved primary axis. "First" and
    # "last" otherwise refer to arrival, display or returned fields at once.
    primary = frame["key"][0]
    higher = decisions["order " + primary] == "descending"
    priority = "largest" if higher else "smallest"
    opposite = "smallest" if higher else "largest"
    packet["ordering"] = {col: decisions["order "+col] for col in frame["key"]}
    packet["filter"] = decisions["filter by " + frame["bound"]]
    options.clear()
    if decisions["distinct by"] != "all_rows":
        field("winner for different " + primary, **{
            priority + " " + primary: "highest display priority",
            opposite + " " + primary: "lowest display priority"})
    if frame["limit"]:
        field("start of slice", **{"first eligible item": "continue in display order",
                                   "skip ahead to final block": "take tail of eligible results"})
    if options:
        strategy = choose_fields(infer, "Select the winning rank for unequal values independently "
                                "of any tie breaker. Choose where to begin reading after filtering. "
                                "Do not confuse the displayed rows with returned metadata.", packet, options)
        decisions["winner"] = "first" if strategy.get("winner for different " + primary,
                                priority + " " + primary) == priority + " " + primary else "last"
        decisions["take"] = "prefix" if strategy.get("start of slice") == "first eligible item" else "suffix"
    else:
        decisions["winner"] = "first"
    frame["operations"] = decisions
    return (*_check(fn, request, frame), frame)


def _emit(p):
    d, bound, size = p["operations"], p["bound"], p["limit"]
    keys = [(p["fields"].index(col), d["order "+col]=="descending") for col in p["key"]]
    lines = []
    if size and d["invalid limit"] != "no_error":
        op = "<=" if d["invalid limit"] == "nonpositive" else "<"
        lines += [f"if {size} {op} 0:", "    raise ValueError('Invalid limit')"]
    rows = p["source"]
    if d["on equal ranks"] == ("later" if d["winner"] == "first" or d["distinct by"] == "all_rows" else "earlier"):
        rows += "[::-1]"
    for i, rev in reversed(keys):
        lines.append(f"_tc_rows = sorted({rows}, key=lambda row: row[{i}], reverse={rev})")
        rows = "_tc_rows"
    if d["distinct by"] != "all_rows":
        i = p["fields"].index(d["distinct by"][6:])
        if d["winner"] == "last":
            lines.append("_tc_rows = _tc_rows[::-1]")
        lines.extend(["_tc_seen = set()", "_tc_unique = []", "for _tc_row in _tc_rows:",
                      f"    if _tc_row[{i}] not in _tc_seen:", f"        _tc_seen.add(_tc_row[{i}])",
                      "        _tc_unique.append(_tc_row)"])
        rows = "_tc_unique" + ("[::-1]" if d["winner"] == "last" else "")
    op = d["filter by " + bound]
    tests = [bound + " is None"] if p["optional"] else []
    equal = []
    for j, (index, desc) in enumerate(keys):
        lhs, rhs = f"_tc_row[{index}]", f"{bound}[{j}]"
        sign = "<" if (op in ("before","through")) != desc else ">"
        tests.append(" and ".join(equal + [f"{lhs} {sign} {rhs}"]))
        equal.append(f"{lhs} == {rhs}")
    if op in ("through","starting"):
        tests.append(" and ".join(equal))
    lines += ["_tc_candidates = []", f"for _tc_row in {rows}:", "    if " + " or ".join(tests) + ":",
              "        _tc_candidates.append(_tc_row)"]
    section = ""
    if size:
        section = f"[:{size}]" if d["take"] == "prefix" else f"[-{size}:]"
    lines.append("_tc_result = _tc_candidates" + section)
    if not p["outputs"]:
        return "\n".join(lines + ["return _tc_result"])

    def key(row):
        return "(" + ", ".join(f"{row}[{i}]" for i,_ in keys) + ")"
    more = "len(_tc_candidates) > len(_tc_result)"
    expr = dict(rows="_tc_result", count="len(_tc_result)",
                remaining="len(_tc_candidates) - len(_tc_result)",
                first_key=key("_tc_result[0]")+" if _tc_result else None",
                last_key=key("_tc_result[-1]")+" if _tc_result else None",
                continuation=key("_tc_result[-1]")+f" if _tc_result and {more} else None",
                next_key=key("_tc_candidates[len(_tc_result)]")+f" if {more} else None")
    return "\n".join(lines + ["return (" + ", ".join(expr[d["return "+k]] for k in p["outputs"]) + ")"])


def _reference(p, rows, boundary, size):
    """Choose group winners before sorting. Use a comparator, not the generated predicate."""
    d = p["operations"]
    if size is not None and (size < 0 and d["invalid limit"] != "no_error"
                             or size == 0 and d["invalid limit"] == "nonpositive"):
        raise ValueError
    def key(row):
        return tuple(row[p["fields"].index(k)] for k in p["key"])
    def compare(a, b):
        for x, y, col in zip(a, b, p["key"]):
            if x != y:
                return 1 if (x > y) == (d["order "+col] == "ascending") else -1
        return 0
    if d["distinct by"] != "all_rows":
        group = p["fields"].index(d["distinct by"][6:])
        chosen = {}
        for row in rows:
            prev = chosen.get(row[group])
            if prev is None:
                chosen[row[group]] = row
                continue
            delta = compare(key(row), key(prev))
            if (delta == 0 and d["on equal ranks"] == "later"
                    or delta == (-1 if d["winner"] == "first" else 1)):
                chosen[row[group]] = row
        rows = list(chosen.values())
    else:
        if d["on equal ranks"] == "later":
            rows = rows[::-1]
    relation = {"after": (1,), "before": (-1,), "starting": (0,1), "through": (-1,0)}
    rows = [r for r in rows if boundary is None or
            compare(key(r),boundary) in relation[d["filter by "+p["bound"]]]]
    rows.sort(key=cmp_to_key(lambda a,b: compare(key(a), key(b))))
    visible = rows if size is None else (rows[:size] if d["take"]=="prefix" else rows[-size:])
    if not p["outputs"]:
        return visible
    remain = len(rows) - len(visible)
    parts = dict(rows=visible, count=len(visible), remaining=remain,
                 last_key=key(visible[-1]) if visible else None,
                 first_key=key(visible[0]) if visible else None,
                 continuation=key(visible[-1]) if remain and visible else None,
                 next_key=key(rows[len(visible)]) if remain else None)
    return tuple(parts[d["return "+k]] for k in p["outputs"])


def _check(fn, request, p):
    code = complete_body(fn, "", _emit(p))
    cases = {}
    width = len(p["key"])
    rows = []
    for n, values in enumerate([(4,2), (2,4), (4,1), (4,2), (6,4), (4,5), (2,3)]):
        row = [n] * len(p["fields"])
        for i, field in enumerate(p["key"]):
            row[p["fields"].index(field)] = values[i % 2]
        rows.append(tuple(row))
    for marker, count in (((4,3), 2), ((4,1), 1), ((6,4), 3), ((0,0), 1),
                          ((8,8), 2), ((4,2), 0), (None, 3), (None, 99), ((3,1), -1)):
        if marker is None and not p["optional"]:
            continue
        bound = tuple(marker[i%2] for i in range(width)) if marker else None
        data = {p["source"]: rows, p["limit"]: count, p["bound"]: bound}
        call = fn.name + repr(tuple(data[a.arg] for a in fn.args.posonlyargs + fn.args.args))
        try:
            cases[call] = repr(_reference(p, rows, bound, count if p["limit"] else None))
        except ValueError:
            cases[call] = "ValueError"
    observations = observe_literal_calls(code, fn.name, list(cases), check_types=True, request=request)
    if len(observations) != len(cases) or any(
            row.observed != value for row, value in zip(observations, cases.values())):
        raise ValueError("Ordered view disagrees with comparator")
    return code, [dict(example=k, expected=v, clause=request) for k, v in cases.items()]

