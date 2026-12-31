"""Compose positional queries from independent selection, grouping and projection decisions."""
from __future__ import annotations

import ast
import operator
from itertools import groupby

from ...prompt.planning_window_service import choose_fields
from ...prompt.literal_function_probe import observe_literal_calls
from .input_coverage import complete_body

COMPARE = {"<": operator.lt, "<=": operator.le, ">": operator.gt,
           ">=": operator.ge, "==": operator.eq, "!=": operator.ne}
AGGREGATES = {"sum": sum, "mean": lambda v: sum(v) / len(v),
              "min": min, "max": max, "count": len}
INDEX = ("first index", "last index", "exclusive stop", "span", "matches")
FIELDS = [*INDEX, *(mode+" "+agg for mode in ("source","selected","score") for agg in AGGREGATES)]


def interpret(fn, request, infer):
    if not isinstance(fn, ast.FunctionDef) or not isinstance(fn.returns, ast.Name) or fn.returns.id != "list":
        return
    args = fn.args
    inputs = args.posonlyargs + args.args
    if (args.kwonlyargs or args.defaults or args.vararg or args.kwarg or not 2 <= len(inputs) <= 3
            or any(not isinstance(a.annotation, ast.Name) or a.annotation.id not in ("int","float","list")
                   or a.arg.startswith("_seq_") or a.arg in {"sum","min","max","len","range","ValueError"}
                   for a in inputs)):
        return
    columns = [a.arg for a in inputs if a.annotation.id == "list"]
    scalars = [a.arg for a in inputs if a.annotation.id != "list"]
    if len(columns) != 1:
        return
    context = dict(request=request, signature=ast.unparse(fn).splitlines()[0])
    from ...prompt.request_evidence import named_comparison, intervening_count
    from .tuple_contracts import output_columns
    comparison = named_comparison(request,scalars)
    if not comparison and not any(op in request for op in ("<",">","==","!=")):
        return
    columns_out = output_columns(fn,request)
    roles = choose_fields(infer, "Can this ENTIRE task be a read-only positional query of a flat numeric "
        "sequence? Select positions by comparing each value or aggregate with a scalar. Results may "
        "be per match or grouped by distance. Choose other if any transformation cannot be expressed.",
        context, {"domain":["numeric query","other"],"comparison operand":[comparison[0]] if comparison else scalars})
    if roles["domain"] == "other":
        return
    operand = roles["comparison operand"]
    width = next((s for s in scalars if s != operand), None)
    if width and not any(a.arg == width and a.annotation.id == "int" for a in inputs):
        return
    options = {"comparison":list(COMPARE), "group":["individual","nearby","all together","other"]}
    if comparison:
        options["comparison"] = [comparison[1]]
    if width:
        options.update(direction=["ending here","starting here"], edges=["full","allow partial"],
                       measure=list(AGGREGATES), nonpositive=["ValueError","empty"],
                       oversized=["normal edge policy","ValueError"])
    select = choose_fields(infer, "Bind selection at each original index. Direction means where the "
        "current index lies in its window. Oversized means a positive width greater than available data. "
        "Do not add extra errors. Group nearby only for runs or small gaps.",
        dict(context, operand=operand, width=width), options)
    if select["group"] == "other":
        return
    if columns_out and len(set(columns_out)) != len(columns_out):
        return
    keys = ["project "+c for c in columns_out] or ["field"+str(i) for i in range(1,5)]
    output = {k:FIELDS+["other"]+([] if columns_out or k == keys[0] else ["end"]) for k in keys}
    if not columns_out:
        output["form"] = ["scalars","tuples","other"]
    allowed = "unselected positions allowed between neighbors"
    if select["group"] == "nearby":
        gap = intervening_count(request)
        output[allowed] = [str(gap)] if gap is not None else [str(i) for i in range(10)]+["other"]
    project = choose_fields(infer, "Map each returned column to one calculation. Source aggregates "
        "include every original value from first through last. Selected includes only matched originals. "
        "Score aggregates operate on calculated measures. Use end in every unused field. Choose other "
        "if the result does not fit or if you cannot implement every requirement.", context, output)
    gap = project.get(allowed,"0")
    fields = [project[key] for key in keys]
    if "other" in project.values():
        return
    if "end" in fields:
        i = fields.index("end")
        if any(v != "end" for v in fields[i:]):
            return
        fields = fields[:i]
    if columns_out:
        project["form"] = "tuples"
    if project["form"] == "scalars" and len(fields) != 1:
        return
    plan = dict(source=columns[0], width=width, operand=operand, fields=fields,
                gap=int(gap), form=project["form"], **select)
    code, probes = checks(fn,plan,request)
    return code, probes, plan


def _expression(kind, seq):
    if kind == "mean":
        return f"(sum({seq}) / len({seq}))"
    return f"{'len' if kind == 'count' else kind}({seq})"


def emit(p):
    source, width = p["source"], p["width"]
    lines = []
    if width:
        action = "raise ValueError('Expected a positive size')" if p["nonpositive"] == "ValueError" else "return []"
        lines.extend([f"if {width} <= 0:", "    "+action])
        if p["oversized"] == "ValueError":
            lines.extend([f"if {width} > len({source}):", "    raise ValueError('Size exceeds available values')"])
    lines.extend(["_seq_groups = []",f"for _seq_i in range(len({source})):"])
    if width:
        if p["direction"] == "ending here":
            part = f"max(0, _seq_i + 1 - {width}):_seq_i + 1"
        else:
            part = f"_seq_i:_seq_i + {width}"
        lines.append(f"    _seq_values = {source}[{part}]")
        if p["edges"] == "full":
            lines.extend([f"    if len(_seq_values) < {width}:", "        continue"])
        score = _expression(p["measure"],"_seq_values")
    else:
        score = f"{source}[_seq_i]"
    lines += ["    _seq_score = "+score, f"    if _seq_score {p['comparison']} {p['operand']}:"]
    item = "(_seq_i, _seq_score)"
    if p["group"] == "individual":
        lines.append(f"        _seq_groups.append([{item}])")
    else:
        condition = "not _seq_groups"
        if p["group"] == "nearby":
            condition += f" or _seq_i - _seq_groups[-1][-1][0] > {p['gap']+1}"
        lines += ["        if "+condition+":", "            _seq_groups.append([])",
                  f"        _seq_groups[-1].append({item})"]
    lines += ["_seq_result = []","for _seq_group in _seq_groups:",
              "    _seq_a = _seq_group[0][0]", "    _seq_b = _seq_group[-1][0]"]
    expressions = dict(zip(INDEX,("_seq_a","_seq_b","_seq_b + 1","_seq_b - _seq_a + 1","len(_seq_group)")))
    for field in p["fields"]:
        if field not in expressions:
            mode, agg = field.split()
            values = {"source":f"{source}[_seq_a:_seq_b + 1]",
                      "selected":f"[{source}[_seq_x[0]] for _seq_x in _seq_group]",
                      "score":"[_seq_x[1] for _seq_x in _seq_group]"}[mode]
            expressions[field] = _expression(agg, values)
    result = ", ".join(expressions[f] for f in p["fields"])
    if p["form"] == "tuples":
        result = "("+result+",)"
    lines += [f"    _seq_result.append({result})", "return _seq_result"]
    return "\n".join(lines)


def reference(p, data, size, operand):
    """Enumerate by offset and partition by a prefix count of breaks."""
    scores = {}
    if p["width"]:
        if size <= 0:
            if p["nonpositive"] == "ValueError":
                raise ValueError
            return []
        if size > len(data) and p["oversized"] == "ValueError":
            raise ValueError
    for i, value in enumerate(data):
        if p["width"]:
            start = i - size + 1 if p["direction"] == "ending here" else i
            sample = [v for j,v in enumerate(data) if start <= j < start+size]
            if len(sample) != size and p["edges"] == "full":
                continue
            value = AGGREGATES[p["measure"]](sample)
        if COMPARE[p["comparison"]](value, operand):
            scores[i] = value
    marks = list(scores)
    cuts = [b for a,b in zip(marks,marks[1:]) if b-a-1 > p["gap"]]
    labels = {"individual":lambda k:k,"all together":lambda k:0,
              "nearby":lambda k:sum(x <= k for x in cuts)}
    result = []
    for _, items in groupby(marks, labels[p["group"]]):
        group = list(items)
        a,b = min(group), max(group)
        values = dict(zip(INDEX,(a,b,b+1,b+1-a,len(group))))
        ranges = {"source":data[a:b+1], "selected":[data[k] for k in group],
                  "score":[scores[k] for k in group]}
        for name in p["fields"]:
            if name not in values:
                mode, kind = name.split()
                values[name] = AGGREGATES[kind](ranges[mode])
        row = tuple(values[f] for f in p["fields"])
        result.append(row if p["form"] == "tuples" else row[0])
    return result


def checks(fn, plan, request):
    code = complete_body(fn,"", emit(plan))
    samples = {}
    for data, size, bound in [([6,0,5,3,5,0,0,6],1,3),([6,1,3,2,9],2,2),
                              ([],1,0),([1],2,0),([1,2],0,1),([-1,1,2,0,3],3,1)]:
        args = {plan["source"]:data,plan["operand"]:bound,plan["width"]:size}
        example = fn.name + repr(tuple(args[a.arg] for a in fn.args.posonlyargs + fn.args.args))
        try:
            expected = repr(reference(plan,data,size,bound))
        except ValueError:
            expected = "ValueError"
        samples[example] = dict(clause=request,example=example,expected=expected)
    actual = observe_literal_calls(code,fn.name,list(samples),check_types=True)
    if len(actual) != len(samples) or any(a.observed!=s["expected"] for a,s in zip(actual,samples.values())):
        raise ValueError("Sequence projections disagree")
    return code, list(samples.values())
