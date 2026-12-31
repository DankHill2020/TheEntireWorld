"""Ordered scalar lookups over records. No application or task identifiers.

The model binds axes, domains and per-column operators. The compiler and
the small reference evaluator use different search algorithms.
"""
import ast
from bisect import bisect_left
import json
import re


def catalog(fn, task):
    from .tuple_contracts import declared_outputs, layouts
    from ...prompt.request_evidence import mask_literals
    if not isinstance(fn, ast.FunctionDef) or fn.args.defaults or fn.args.kwonlyargs or fn.args.vararg or fn.args.kwarg:
        return None
    streams = layouts(fn, task)
    outputs = declared_outputs(fn, task)
    if len(streams) != 1 or not outputs:
        return None
    rows, width = next(iter(streams.items()))
    args = fn.args.posonlyargs + fn.args.args
    numbers = [a.arg for a in args if isinstance(a.annotation, ast.Name) and a.annotation.id in {"int","float"}]
    if len(numbers) + 1 != len(args) or not 1 <= len(numbers) <= 2:
        return None
    reserved = "index item keys lo hi point left right alpha delta lower upper min max sorted len range ValueError".split()
    if any(a.arg in reserved for a in args):
        return None
    fields = re.findall(r"\b(?:is|are|contains?)\s+\((\w+(?:\s*,\s*\w+)+)\)", mask_literals(task), re.I)
    if len(fields) != 1:
        return None
    columns = [s.strip() for s in fields[0].split(",")]
    if len(set(columns)) != width:
        return None
    options = {
        "lookup argument": numbers, "index column": columns,
        "duplicates": ["first", "last", "error"],
        "outside bounds": ["clamp", "error"],
        "empty input": ["raise ValueError", "unsupported"],
    }
    if len(numbers) > 1:
        options["window"] = ["distance from minimum", "distance from maximum", "distance from lookup"]
        options["discard records where"] = ["distance > width", "distance >= width"]
        options["negative window"] = ["raise ValueError", "absolute value", "unsupported"]
    # Periods come only from the user's numeric vocabulary.
    periods = list(dict.fromkeys(re.findall(r"(?<![\w.-])[1-9]\d{0,5}\b", mask_literals(task))))
    modes = ["lower", "upper", "nearest lower tie", "nearest upper tie", "linear"]
    modes += [f"cyclic linear period {period} half positive" for period in periods]
    modes += [f"cyclic linear period {period} half negative" for period in periods]
    for name in outputs:
        options["column for " + name] = columns
        options["operation for " + name] = ["effective coordinate", *modes]
    return rows, numbers, columns, outputs, options


def _domain(modes, index):
    """The coordinate axis is ordered. Only dependent measures can wrap."""
    if index:
        return [m for m in modes if m in ("effective coordinate", "lower", "upper")
                or m.startswith("nearest ")]
    return [m for m in modes if m != "effective coordinate"]


def bind(metadata, decision):
    rows, numbers, columns, outputs, options = metadata
    if (not isinstance(decision, dict) or decision.get("supported") is not True
            or any(decision.get(k) not in v or decision[k] == "unsupported" for k,v in options.items())):
        return None
    key = columns.index(decision["index column"])
    fields = []
    for name in outputs:
        i = columns.index(decision["column for " + name])
        op = decision["operation for " + name]
        if op not in _domain(options["operation for " + name], i == key):
            return None
        fields.append((i, op))
    query = decision["lookup argument"]
    radius = next((name for name in numbers if name != query), None)
    return dict(rows=rows, query=query, radius=radius, key=key, fields=fields,
                duplicates=decision["duplicates"], outside=decision["outside bounds"],
                window=decision.get("window"), inclusive=decision.get("discard records where") == "distance > width",
                absolute=decision.get("negative window") == "absolute value", width=len(columns))


def interpret(fn, request, infer, reconcile):
    meta = catalog(fn, request)
    if not meta:
        return None
    from ...prompt.request_evidence import conditional_outcomes
    rows, numbers, columns, outputs, opts = meta
    # Separate the source's expected consequence from choosing a policy.
    # Ask for the condition's subject, never a prediction from generated code.
    errors = [row for row in conditional_outcomes(request)
              if re.fullmatch(r"(?:raise|throw)\s+ValueError", row["effect"], re.I)]
    error_modes = {"empty input": "raise ValueError", "duplicates": "error",
                   "outside bounds": "error", "negative window": "raise ValueError"}
    subjects = {"empty input": f"empty collection {rows}", "duplicates":"repeated coordinate",
                "outside bounds":"lookup outside the coordinate range"}
    if len(numbers) > 1:
        subjects["negative window"] = "negative width or extent of the retained input range"
    context = {"request":request, "inputs":ast.unparse(fn.args), "source columns":columns,
               "requested outputs":outputs}
    if guards := conditional_outcomes(request):
        context["conditional_outcomes"] = guards

    def decide(choices, instructions):
        fields = {k:{"enum":v} for k,v in choices.items()}
        fields["supported"] = {"type":"boolean"}
        schema = {"type":"object", "properties":fields, "required":list(fields), "additionalProperties":False}
        packet = json.dumps({**context, "available choices":choices})
        first = infer(instructions, packet, schema)
        if not isinstance(first, dict) or first.get("supported") is not True:
            return None
        second = infer("Independently check units, roles and edge cases. " + instructions, packet, schema)
        if not isinstance(second, dict) or second.get("supported") is not True:
            return None
        return resolve_choices(choices, first, second, reconcile)

    axes = {k:v for k,v in opts.items()
            if k in ("lookup argument", "index column") or k.startswith("column for ")}
    condition_keys = {f"condition {i+1}":row for i,row in enumerate(errors)}
    if condition_keys:
        context["required error conditions"] = condition_keys
        context["condition meanings"] = subjects
        for key in condition_keys:
            axes[key] = [*subjects, "unsupported"]
    binding = decide(axes, "Is this a one-dimensional numeric table lookup? Bind the query to "
                     "its ordered coordinate column. Map each output to the column with its units. "
                     "Map each required error condition separately to its triggering event, "
                     "using condition meanings. Set supported false for an unmatched event or role.")
    if not binding:
        return None
    guards = {}
    for key, row in condition_keys.items():
        event = binding.pop(key)
        if event not in subjects:
            return None
        guards[event] = row
    context["column bindings"] = binding
    policies = {k:v for k,v in opts.items() if k not in axes}
    for event in guards:
        policies[event] = [error_modes[event]]
    for name in outputs:
        option = "operation for " + name
        policies[option] = _domain(policies[option], binding["column for " + name] == binding["index column"])
    decision = decide(policies, "Choose lookup policies. The remaining scalar, if present, defines "
                      "window width. Effective coordinate is the lookup point after bounds handling. "
                      "Lower and upper select neighboring records. Linear blends numbers. Cyclic "
                      "linear uses the shortest path, wraps into the period and resolves exact half "
                      "periods by the selected sign. Set supported false if any rule is missing.")
    if not decision:
        return None
    plan = bind(meta, {**binding, **decision, "supported":True})
    if plan and guards:
        plan["guards"] = guards
    return plan


def resolve_choices(opts, a, b, reconcile):
    """Keep agreed fields. Resolve a contradictory abstention against all allowed policies."""
    agreed, conflicts = {}, {}
    for name, values in opts.items():
        if a.get(name) not in values or b.get(name) not in values:
            return None
        if "unsupported" in (a[name], b[name]):
            conflicts[name] = values
        elif a[name] != b[name]:
            conflicts[name] = sorted({a[name], b[name]})
        else:
            agreed[name] = a[name]
    if conflicts:
        choices = reconcile(conflicts)
        if not choices or any(choices.get(k) not in v or choices[k] == "unsupported"
                              for k,v in conflicts.items()):
            return None
        agreed.update({k:choices[k] for k in conflicts})
    return agreed


def emit(plan):
    key, rows, query, radius = (plan[k] for k in ("key","rows","query","radius"))
    lines = [f"if not {rows}:", "    raise ValueError('No records')"]
    if radius:
        if plan["absolute"]:
            radius = f"abs({radius})"
        else:
            lines += [f"if {radius} < 0:", "    raise ValueError('Negative window')"]
    lines += ["index = {}", f"for item in {rows}:", f"    point = item[{key}]"]
    if plan["duplicates"] != "last":
        lines += ["    if point in index:", "        " +
                  ("continue" if plan["duplicates"] == "first" else "raise ValueError('Duplicate key')")]
    lines += ["    index[point] = item", "keys = sorted(index)"]
    if radius:
        origin = {"distance from minimum":"keys[0]", "distance from maximum":"keys[-1]",
                  "distance from lookup":query}[plan["window"]]
        op = "<=" if plan["inclusive"] else "<"
        lines += [f"keys = [point for point in keys if abs(point - {origin}) {op} {radius}]",
                  "if not keys:", "    raise ValueError('Empty window')"]
    if plan["outside"] == "error":
        lines += [f"if not keys[0] <= {query} <= keys[-1]:", "    raise ValueError('Outside bounds')"]
    lines += [f"point = min(keys[-1], max(keys[0], {query}))",
              "lo = keys[0]", "hi = keys[-1]", "for item in keys:",
              "    if item <= point:", "        lo = item",
              "    if item >= point:", "        hi = item", "        break",
              "left = index[lo]", "right = index[hi]",
              "alpha = (point - lo) / (hi - lo) if hi != lo else 0.0"]
    result = []
    for n,(i,mode) in enumerate(plan["fields"]):
        a,b = f"left[{i}]", f"right[{i}]"
        expr = {"effective coordinate":"point", "lower":a, "upper":b,
                "nearest lower tie":f"{a} if alpha <= 0.5 else {b}",
                "nearest upper tie":f"{a} if alpha < 0.5 else {b}",
                "linear":f"{a} + alpha * ({b} - {a})"}.get(mode)
        if mode.startswith("cyclic"):
            period = int(mode.split()[3])
            cmp = ">" if mode.endswith("positive") else ">="
            lines += [f"delta = ({b} - {a}) % {period}", f"if delta {cmp} {period / 2}:",
                      f"    delta -= {period}"]
            expr = f"({a} + alpha * delta) % {period}"
        ident = f"column_{n}"
        if ident in (rows, query, radius):
            raise ValueError("Parameter shadows query field")
        lines.append(f"{ident} = {expr}")
        result.append(ident)
    lines.append("return (" + ", ".join(result) + ")")
    return "\n".join(lines)


def evaluate(p, args):
    rows, x = args[p["rows"]], args[p["query"]]
    if not rows:
        raise ValueError
    groups = {}
    for row in rows:
        groups.setdefault(row[p["key"]], []).append(row)
    if p["duplicates"] == "error" and any(len(g) > 1 for g in groups.values()):
        raise ValueError
    axis = sorted(groups)
    if p["radius"]:
        span = args[p["radius"]]
        if span < 0 and not p["absolute"]:
            raise ValueError
        anchor = {"distance from minimum":min(axis), "distance from maximum":max(axis),
                  "distance from lookup":x}[p["window"]]
        axis = [v for v in axis if abs(v-anchor) < abs(span) or
                (p["inclusive"] and abs(v-anchor) == abs(span))]
    if not axis or (p["outside"] == "error" and not axis[0] <= x <= axis[-1]):
        raise ValueError
    x = sorted((axis[0], x, axis[-1]))[1]
    idx = bisect_left(axis, x)
    high = axis[idx]
    low = axis[idx-1] if x != high else high
    frac = (x-low)/(high-low) if high != low else 0
    pos = -1 if p["duplicates"] == "last" else 0
    out = []
    for col,mode in p["fields"]:
        first, last = groups[low][pos][col], groups[high][pos][col]
        if mode == "effective coordinate":
            out.append(x)
        elif mode.startswith("cyclic"):
            period = int(mode.split()[3])
            d = (last-first+period/2) % period - period/2
            if d == -period/2 and mode.endswith("positive"):
                d = -d
            out.append((first + d*frac) % period)
        elif mode == "linear":
            out.append(first*(1.0-frac) + last*float(frac))
        elif mode.startswith("nearest"):
            out.append(first if frac < .5 or (frac == .5 and "lower" in mode) else last)
        else:
            out.append(first if mode == "lower" else last)
    return tuple(out)


def checks(fn, p, citation):
    periods = [int(m.split()[3]) for _,m in p["fields"] if m.startswith("cyclic")]
    unit = periods[0] / 2 if periods else 4
    params = fn.args.posonlyargs + fn.args.args
    samples = []
    cases = [([8,0,4,12],6,12), ([8,4,0,4],-2,4), ([],2,4),
             ([4],9,0), ([4,0],1,-2), ([0,8,4],10,1)]
    if periods:
        for offset in (-2*max(periods)-16, 2*max(periods)):
            cases.append(([offset, offset+8], offset+4, 8))
    # Produce isolated witnesses for the source-bound guards. Compute
    # their required outcome without consulting the selected implementation.
    witnesses = {"empty input": ([], 0, 1), "duplicates": ([1, 1], 1, 1),
                 "outside bounds": ([0, 2], 3, 5), "negative window": ([1], 1, -1)}
    for event, rule in p.get("guards", {}).items():
        axis, x, span = witnesses[event]
        data = [tuple(k if i == p["key"] else 1 for i in range(p["width"])) for k in axis]
        args = {p["rows"]:data, p["query"]:x, p["radius"]:span}
        expr = fn.name + "(" + ", ".join(repr(args[a.arg]) for a in params) + ")"
        samples.append(dict(example=expr, expected="ValueError", clause=rule["source"]))
    for axis, x, span in cases:
        data = [tuple(k if i == p["key"] else float((n-1)*unit+i)
                      for i in range(p["width"])) for n,k in enumerate(axis)]
        args = {p["rows"]:data, p["query"]:x, p["radius"]:span}
        try:
            expected = repr(evaluate(p, args))
        except ValueError:
            expected = "ValueError"
        expr = fn.name + "(" + ", ".join(repr(args[a.arg]) for a in params) + ")"
        samples.append(dict(example=expr, expected=expected, clause=citation))
    return samples
