"""Typed, key-preserving queries on scalar mappings.

Plans contain only operator identifiers. The interpreter works on keys and
the Python backend on records. Neither backend receives a task description.
"""
import ast
import json
import re


_PREDICATES = {
    "all": "True", "positive": "value > 0", "nonnegative": "value >= 0",
    "negative": "value < 0", "nonzero": "value != 0",
}
_RANK = ("source", "key ascending", "key descending", "value ascending", "value descending")


def partitions(name):
    """Disjoint key domains. At least one must reach the selected transformation."""
    options = {}
    for group, other, select_members in [
        (name, f"keys outside {name}", False), (f"keys outside {name}", name, True)
    ]:
        for verb, action in [("exclude", "exclude"), ("keep unchanged", "preserve")]:
            pair = (action, "include")
            options[f"{verb} {group}, transform {other}"] = pair[::-1] if select_members else pair
    return options


_ORDER = {primary: (primary, "source") for primary in _RANK}
_ORDER.update({f"{primary}, then {tie}": (primary, tie)
               for primary in _RANK[3:] for tie in _RANK[1:3]})
_PROJECT = ("identity", "absolute", "negate", "square", "equal shares", "proportional shares")
_RESERVED = set("result rows key value item available total factor count sum sorted len abs ValueError".split())


def tools(fn, request):
    if not isinstance(fn, ast.FunctionDef) or not isinstance(fn.returns, ast.Name) or fn.returns.id != "dict":
        return {}
    args = fn.args
    if args.defaults or args.kwonlyargs or args.vararg or args.kwarg:
        return {}
    params = args.posonlyargs + args.args
    types = {a.annotation.id: a.arg for a in params if isinstance(a.annotation, ast.Name)}
    if ("dict" not in types or len(types) != len(params) or types.keys() - {"dict", "set", "int", "float"}
            or _RESERVED.intersection(types.values())):
        return {}
    options = {"source filter": list(_PREDICATES)}
    if "set" in types:
        options["partition"] = list(partitions(types["set"]))
    options["selection order"] = list(_ORDER)
    if "int" in types:
        options["maximum entries"] = ["unlimited", types["int"]]
    options["value transform"] = list(_PROJECT)
    literals = re.findall(r"(?<![\w.-])\d+(?:\.\d+)?\b", request)
    options["target sum"] = list(dict.fromkeys(["none", "1", "source sum", *literals,
                                                *[types[t] for t in ("float", "int") if t in types]]))
    options["zero outputs"] = ["include", "omit"]
    options["infeasible constraints"] = ["unsupported", "raise ValueError"]
    return options


def interpret(fn, request, units, infer, *, reconcile=None):
    """Two separate reads of the task. Neither sees the other's operation choices."""
    from .input_coverage import role_choices
    from ...prompt.request_evidence import unchanged_groups
    options = tools(fn, request)
    if not options:
        return (_joined_query(fn, request, units, infer, reconcile)
                or _indexed_join(fn, request, infer, reconcile))
    choices = role_choices(fn)
    intents = {f"c{i}":unit for i, unit in enumerate(units, 1)}
    # A repeated enum per sentence is prone to label copying on small
    # decoders. Point to the defect (if any) without losing the brief.
    fields = {"reported_defect": {"enum":["none", *intents]}}
    fields.update({f"arg:{k}":{"enum":v} for k,v in choices.items()})
    reading = infer(
        "Which sentence describes existing unwanted behavior? Choose its ID, or none if absent. "
        "Keep instructions and conditions separate from that symptom. "
        "For each parameter identify its unit or reference from the whole request.",
        json.dumps({"sentences":intents, "declaration":ast.unparse(fn), "roles":choices}),
        {"type":"object", "required":list(fields), "properties":fields, "additionalProperties":False})
    if not isinstance(reading, dict) or any(reading.get(k) not in v["enum"] for k,v in fields.items()):
        return None
    desired = [text for k,text in intents.items() if k != reading["reported_defect"]]
    if not desired:
        return None
    roles = {k:reading["arg:" + k] for k in choices}
    for name, role in roles.items():
        if role == "number of entries":
            if name not in options.get("maximum entries", ()):
                return None
            options["maximum entries"] = [name]
            options["target sum"] = [v for v in options["target sum"] if v != name]
        elif role == "aggregate amount" and name in options.get("maximum entries", ()):
            options["maximum entries"] = ["unlimited"]
        elif role.endswith(" values") and "partition" in options:
            return None
    preserve = unchanged_groups(request, [k for k,v in roles.items() if v.endswith(" keys")])
    if preserve and "partition" in options:
        name = next(iter(preserve))
        # An explicit output invariant has precedence over a description
        # of the pre-edit behavior. The model still selects eligibility.
        options["partition"] = [label for label, actions in partitions(name).items()
                                if actions[0] == "preserve"]
    task = {"original request":request, "declaration":ast.unparse(fn),
            "reported defect":intents.get(reading["reported_defect"]), "requirements":desired,
            "parameter units":roles, "available operators":options}
    guide = (
        "Choose operators for a query on a dictionary with numeric values. Identify membership, "
        "eligibility and ordering from the request, including secondary ordering. Preserve copies "
        "unchanged, include transforms a record, exclude drops it. Rank controls selection. "
        "Maximum entries counts the entire output. Target sum is the final total after distributing "
        "shares. Source filter applies before grouping. The current problem describes what to fix. "
        "Cite a required behavior governing the choice of records. Set complete "
        "false if any requirement cannot be expressed, if values are not numeric or if keys change.")
    # Anchor the partition citation in the specified behavior, including qualifiers.
    referenced = [unit for unit in desired if any(re.search(
        rf"\b{re.escape(name)}\b", unit, re.I) for name in roles)]
    citations = list(preserve.values()) or referenced or desired
    reply = infer(guide, json.dumps(task), schema(options, citations))
    plan = resolve(fn, options, citations, reply)
    if not plan:
        return None
    audit = infer(
        "Independently derive the final state for each class of input. Check the units of every "
        "bound and which entries are unchanged. " + guide, json.dumps(task), schema(options, citations))
    second = resolve(fn, options, citations, audit)
    if not second:
        return None
    if second != plan:
        if not reconcile:
            return None
        disputes = {k:sorted({audit[k], reply[k]}) for k in options if audit[k] != reply[k]}
        decisions = reconcile(disputes)
        if not decisions or any(decisions.get(k) not in choices for k, choices in disputes.items()):
            return None
        plan = resolve(fn, options, citations, {**reply, **{k:decisions[k] for k in disputes}})
        if not plan:
            return None
    return plan, checks(fn, plan, reply["evidence"])


def schema(options, units):
    props = {"numeric values": {"type":"boolean"}, **{k: {"enum": v} for k,v in options.items()},
             "evidence": {"enum":units}, "complete": {"type":"boolean"}}
    return {"type":"object", "required":list(props), "properties":props, "additionalProperties":False}


def resolve(fn, options, units, reply):
    if (not options or not isinstance(reply, dict) or reply.get("complete") is not True
            or reply.get("numeric values") is not True or reply.get("evidence") not in units
            or any(reply.get(k) not in allowed for k,allowed in options.items())):
        return None
    args = fn.args.posonlyargs + fn.args.args
    roles = {a.annotation.id: a.arg for a in args}
    plan = {k:reply[k] for k in options}
    plan["source"] = roles["dict"]
    mask = plan["mask"] = roles.get("set")
    if mask:
        plan["members"], plan["other keys"] = partitions(mask)[plan.pop("partition")]
    limit = plan["cap"] = plan.pop("maximum entries", "unlimited")
    total = plan["target sum"]
    if (total != "none") != plan["value transform"].endswith("shares"):
        return None
    if (limit != "unlimited" or total != "none") and plan["infeasible constraints"] == "unsupported":
        return None
    plan["rank by"], plan["tie break"] = _ORDER[plan.pop("selection order")]
    used = {plan["source"], mask, total, limit}
    if any(a.arg not in used for a in args):
        return None
    if total not in ("none", "source sum") and total not in roles.values():
        try:
            if not 0 < ast.literal_eval(total) <= 1e12:
                return None
        except (SyntaxError, ValueError):
            return None
    if total != "none" and plan["source filter"] not in ("positive", "nonnegative"):
        return None
    return plan


def emit(p):
    """Lower each selected operator against the representation of the prior stage."""
    if "indexed" in p:
        return _emit_indexed(p)
    if "domains" in p:
        return _emit_join(p)
    src = p["source"]
    lines = ["result = {}", "rows = []", f"for key, value in {src}.items():"]
    pred = _PREDICATES[p["source filter"]]
    if pred != "True":
        lines += [f"    if not ({pred}):", "        continue"]
    actions = {"include":"rows.append((key, value))", "exclude":"continue",
               "preserve":"result[key] = value"}
    if p["mask"]:
        lines += [f"    if key in {p['mask']}:", "        " + actions[p["members"]],
                  "    else:", "        " + actions[p["other keys"]]]
    else:
        lines.append("    " + actions["include"])
    for rank in (p["tie break"], p["rank by"]):
        if rank != "source":
            index = int(rank.startswith("value"))
            reverse = ", reverse=True" if rank.endswith("descending") else ""
            lines.append(f"rows.sort(key=lambda item: item[{index}]{reverse})")
    if p["cap"] != "unlimited":
        lines += [f"count = {p['cap']} - len(result)", "if count < 0:",
                  "    raise ValueError('Entry bound exceeded')", "rows = rows[:count]"]
    expr = {"identity":"value", "absolute":"abs(value)", "negate":"-value", "square":"value * value"}
    mode = p["value transform"]
    if mode.endswith("shares"):
        target = p["target sum"]
        if target == "source sum":
            target = f"sum({src}.values())"
        denominator = "len(rows)" if mode == "equal shares" else "sum(item[1] for item in rows)"
        lines += [f"available = {target} - sum(result.values())", f"total = {denominator}",
                  "if available < 0 or (available > 0 and total == 0):",
                  "    raise ValueError('Target sum is infeasible')",
                  "factor = available / total if total else 0"]
        expr.update({"equal shares":"factor", "proportional shares":"value * factor"})
    lines += ["for key, value in rows:", "    result[key] = " + expr[mode]]
    if p["zero outputs"] == "omit":
        lines.append("return {key: value for key, value in result.items() if value != 0}")
    else:
        lines.append("return result")
    return "\n".join(lines)


def evaluate(p, args):
    """Reference semantics use ordered keys, with no generated Python or AST evaluation."""
    if "domains" in p:
        return _evaluate_join(p, args)
    data = args[p["source"]]
    marked = args.get(p["mask"], set())
    domain = [k for k,v in data.items() if {
        "all":True, "positive":v>0, "nonnegative":v>=0, "negative":v<0, "nonzero":v!=0
    }[p["source filter"]]]
    def action(k):
        return p.get("members" if k in marked else "other keys", "include")
    fixed = {k:data[k] for k in domain if action(k).startswith("preserve")}
    keys = [k for k in domain if action(k) == "include"]
    rank = p["rank by"]
    if rank.startswith("value"):
        ties = p["tie break"]
        if ties != "source":
            keys = sorted(keys, reverse=ties.endswith("descending"))
        keys = sorted(keys, key=data.get, reverse=rank.endswith("descending"))
    elif rank.startswith("key"):
        keys = sorted(keys, reverse=rank.endswith("descending"))
    if p["cap"] in args:
        n = args[p["cap"]]
        if len(fixed) > n:
            raise ValueError
        keys = [k for i,k in enumerate(keys, len(fixed)) if i < n]
    mode = p["value transform"]
    if mode.endswith("shares"):
        target = p["target sum"]
        amount = (sum(data.values()) if target == "source sum" else
                  args[target] if target in args else float(target))
        mass = {k:1 if mode == "equal shares" else data[k] for k in keys}
        remainder = amount - sum(fixed.values())
        if remainder < 0 or (remainder and not sum(mass.values())):
            raise ValueError
        ratio = remainder / sum(mass.values()) if remainder else 0.0
        fixed.update({k:mass[k]*ratio for k in keys})
    else:
        fixed.update({k:{"identity":data[k], "absolute":abs(data[k]),
                         "square":data[k]**2, "negate":-data[k]}[mode] for k in keys})
    return {k:v for k,v in fixed.items() if v or p["zero outputs"] == "include"}


def checks(fn, plan, citation):
    """Vary sign, order, ties, membership, capacity, and empty or exhausted inputs."""
    out = []
    for values, marked, capacity in [
        ({"q":0.5, "r":0.25, "m":0.5, "n":-1.0}, {"r"}, 2),
        ({"b":0.0, "a":0.5}, {"missing"}, 3),
        ({}, set(), 0), ({"x":1.0}, {"x"}, 1), ({"x":2.0}, {"x"}, 0),
        ({"x":0.5, "y":0.25, "z":0.125}, set(), 3),
    ]:
        data = {"dict":values, "set":marked, "int":capacity, "float":2.0}
        args = {a.arg:data[a.annotation.id] for a in fn.args.posonlyargs + fn.args.args}
        try:
            expected = repr(evaluate(plan, args))
        except ValueError:
            expected = "ValueError"
        call = fn.name + "(" + ", ".join(map(repr, args.values())) + ")"
        out.append(dict(example=call, expected=expected, clause=citation))
    return out


def _joined_query(fn, request, units, infer, reconcile):
    """Keep roles for like-typed arguments distinct when normalizing keyed data."""
    if not isinstance(fn,ast.FunctionDef) or not isinstance(fn.returns,ast.Name) or fn.returns.id!="dict":
        return
    args = fn.args
    params = args.posonlyargs + args.args
    if args.vararg or args.kwarg or args.defaults or args.kwonlyargs:
        return
    maps = [a.arg for a in params if isinstance(a.annotation,ast.Name) and a.annotation.id=="dict"]
    targets = [a.arg for a in params if isinstance(a.annotation,ast.Name) and a.annotation.id=="int"]
    if (len(maps)<2 or len(targets)!=1 or len(params)!=len(maps)+1 or any(
            a.arg.startswith("_mq_") or a.arg in {"sum","int","len","ValueError","unbounded"}
            for a in params)):
        return
    # Bind each input independently. A key domain can itself provide a value
    # constraint. Distinct roles need not imply distinct parameter names.
    roles = ["upper limit per key", "relative weight per key", "identifiers only",
             "joint weight and upper limit", "other"]
    from ...prompt.request_evidence import named_definitions
    defined = named_definitions(request)
    meaning = {k:defined[k.casefold()] for k in maps if k.casefold() in defined}
    fields = {k:{"enum":roles} for k in maps}
    for name, sentences in meaning.items():
        if len(sentences)!=1:
            continue
        statement = sentences[0].casefold()
        if re.search(r"\b(?:and|or|but|not|also)\b",statement):
            continue
        # A direct dimensional definition narrows selection. Do not constrain
        # use based on a word occurring elsewhere in the brief.
        if re.search(r"\b(?:maximum|upper bound|upper limit|capacity|capacities|ceilings?|caps?)\b",statement):
            fields[name] = {"enum":[roles[0]]}
    binding = infer("Read the specification for each input separately. State what its VALUES "
                    "represent, independently of its keys and independently of any global "
                    "constraint. An upper limit can be a maximum, capacity or demand.",
                    json.dumps({"specification":request,"named mappings":maps,"explicit definitions":meaning}),
                    {"type":"object","required":maps,"properties":fields,"additionalProperties":False})
    if not isinstance(binding,dict) or any(binding.get(k) not in fields[k]["enum"]
                                             or binding.get(k)=="other" for k in maps):
        return
    limits = [k for k in maps if "upper limit" in binding[k]]
    weights = [k for k in maps if "weight" in binding[k]]
    if len(limits)>1 or len(weights)!=1:
        return
    options = {
        "source":maps, "weight":weights, "ceiling":limits or ["unbounded"],
        "value transform":["equal shares","proportional shares","other"],
        "zero outputs":["include","omit"],
        "overflow":["redistribute","clip","raise ValueError"],
        "precision":["floor","largest remainder","other"],
        "tie break":["key ascending","key descending","source"],
        "unused":["allow","raise ValueError"],
    }
    spec = schema(options,list(units))
    prompt = json.dumps({"request":request,"parameters":ast.unparse(args),
                         "value roles":binding, "target sum":targets[0],"available operations":options})
    guide = ("Select only if the requested result normalizes a numeric mapping to a total "
             "in integer units. Source determines all output keys. Join by key. Weight determines "
             "eligibility (positive values only, missing is zero) and proportionality. "
             "Ceiling is a per-key maximum. Overflow governs what happens after hitting a ceiling. "
             "Precision determines whether fractional parts are dropped or used to assign spare "
             "units. Unused is the policy when no eligible capacity remains. Include zeros to keep "
             "all source keys. Set complete false if any requirement cannot be represented.")
    def read(instruction):
        reply = infer(instruction,prompt,spec)
        if (isinstance(reply,dict) and reply.get("complete") is True
                and reply.get("numeric values") is True and reply.get("evidence") in units
                and all(reply.get(k) in opts for k,opts in options.items())):
            return {k:reply[k] for k in options}
    plan = read(guide)
    if not plan:
        return
    second = read("Derive each independent bound and disposition from the desired end state. "+guide)
    if not second:
        return
    disputes = {k:sorted({v,second[k]}) for k,v in plan.items() if v!=second[k]}
    if disputes:
        decision = reconcile(disputes) if reconcile else None
        if not decision or any(decision.get(k) not in choices for k,choices in disputes.items()):
            return
        plan.update({k:decision[k] for k in disputes})
    if ("other" in plan.values() or set(maps)-{plan["source"],plan["weight"],plan["ceiling"]}):
        return
    plan.update(domains=maps,target=targets[0])
    return plan, _joined_checks(fn,plan,request)


def _emit_join(p):
    """Lower a weighted projection with optional saturation and integer rounding."""
    src = p["source"]
    weight = p["weight"]
    limit = p["ceiling"]
    lines = [f"_mq_out = {{_mq_k: 0 for _mq_k in {src}}}", "_mq_active = {}",
             f"_mq_left = {p['target']}", f"for _mq_k in {src}:",
             f"    _mq_w = {weight}.get(_mq_k, 0)", "    if _mq_w > 0:",
             "        _mq_active[_mq_k] = " + ("1" if p["value transform"]=="equal shares" else "_mq_w"),
             "while _mq_active and _mq_left > 0:",
             "    _mq_sum = sum(_mq_active.values())"]
    if limit!="unbounded" and p["overflow"]!="clip":
        lines += ["    _mq_free = {}", "    _mq_fixed = 0",
                  "    for _mq_k, _mq_w in _mq_active.items():",
                  f"        _mq_max = {limit}[_mq_k]",
                  "        if _mq_left * _mq_w >= _mq_max * _mq_sum:"]
        if p["overflow"]=="raise ValueError":
            lines += ["            if _mq_left * _mq_w > _mq_max * _mq_sum:",
                      "                raise ValueError()"]
        lines += ["            _mq_out[_mq_k] = _mq_max", "            _mq_fixed += _mq_max",
                  "        else:", "            _mq_free[_mq_k] = _mq_w",
                  "    if len(_mq_free) < len(_mq_active):", "        _mq_active = _mq_free",
                  "        _mq_left -= _mq_fixed", "        continue"]
    lines += ["    _mq_parts = []", "    _mq_extra = _mq_left",
              "    for _mq_k, _mq_w in _mq_active.items():",
              "        _mq_n = _mq_left * _mq_w",
              "        _mq_q = int(_mq_n // _mq_sum)",
              "        _mq_out[_mq_k] = _mq_q", "        _mq_extra -= _mq_q",
              "        _mq_parts.append((_mq_n % _mq_sum, _mq_k))"]
    if p["precision"]=="largest remainder":
        if p["tie break"]!="source":
            reverse = ", reverse=True" if p["tie break"]=="key descending" else ""
            lines += [f"    _mq_parts.sort(key=lambda item: item[1]{reverse})"]
        lines += ["    _mq_parts.sort(key=lambda item: item[0], reverse=True)",
                  "    for _mq_part, _mq_k in _mq_parts[:_mq_extra]:",
                  "        _mq_out[_mq_k] += 1"]
    lines.append("    break")
    if limit!="unbounded" and p["overflow"]=="clip":
        lines += [f"for _mq_k in {src}:", f"    if _mq_out[_mq_k] > {limit}[_mq_k]:",
                  f"        _mq_out[_mq_k] = {limit}[_mq_k]"]
    if p["unused"]=="raise ValueError":
        lines += [f"if sum(_mq_out.values()) != {p['target']}:", "    raise ValueError()"]
    lines.append("return _mq_out" if p["zero outputs"]=="include" else
                 "return {_mq_k: _mq_v for _mq_k,_mq_v in _mq_out.items() if _mq_v}")
    return "\n".join(lines)


def _evaluate_join(p,args):
    """Reference uses exact fractions and eliminates one saturated key at a time."""
    from fractions import Fraction
    limits = args.get(p["ceiling"])
    weights = args[p["weight"]]
    result = dict.fromkeys(args[p["source"]],0)
    active = {k:1 if p["value transform"]=="equal shares" else weights[k]
              for k in result if weights.get(k,0)>0}
    target = args[p["target"]]
    while active and target > sum(result.values()):
        factor = Fraction(target-sum(result.values()),sum(active.values()))
        ideal = {k:w*factor for k,w in active.items()}
        if limits is not None and p["overflow"]!="clip":
            exceeded = [k for k in ideal if ideal[k]>limits[k]]
            if exceeded:
                if p["overflow"]=="raise ValueError":
                    raise ValueError
                key = exceeded[0]
                result[key] = limits[key]
                del active[key]
                continue
        result.update({k:int(v) for k,v in ideal.items()})
        if p["precision"]=="largest remainder":
            keys = list(active)
            if p["tie break"]!="source":
                keys.sort(reverse=p["tie break"]=="key descending")
            keys.sort(key=lambda k: result[k]-ideal[k])
            for k in keys[:target-sum(result.values())]:
                result[k] += 1
        break
    if limits is not None and p["overflow"]=="clip":
        result = {k:min(limits[k],v) for k,v in result.items()}
    if p["unused"]=="raise ValueError" and sum(result.values())!=target:
        raise ValueError
    return {k:v for k,v in result.items() if v or p["zero outputs"]=="include"}


def _joined_checks(fn,plan,request):
    from .input_coverage import complete_body
    from ...prompt.literal_function_probe import observe_literal_calls
    samples = {}
    for n, weights in [(7,[1,1,1]),(11,[5,2,1]),(2,[0,1,1]),(0,[]),(50,[]),(50,[1,2]),(9,[2,-1,1])]:
        domain = dict(zip("zab",[1,8,6]))
        args = {key:domain for key in plan["domains"]}
        if plan["weight"] not in (plan["source"],plan["ceiling"]):
            args[plan["weight"]] = dict(zip(domain,weights))
        args[plan["target"]] = n
        call = fn.name+repr(tuple(args[a.arg] for a in fn.args.posonlyargs+fn.args.args))
        try:
            expected = repr(evaluate(plan,args))
        except ValueError:
            expected = "ValueError"
        samples[call] = dict(example=call,expected=expected,clause=request)
    source = complete_body(fn,"",emit(plan))
    rows = observe_literal_calls(source,fn.name,list(samples),check_types=True)
    if (len(rows)!=len(samples) or not any(row.observed.startswith("{") for row in rows)
            or any(row.observed!=s["expected"] for row,s in zip(rows,samples.values()))):
        raise ValueError("Keyed reduction disagrees with independent arithmetic")
    return list(samples.values())


def _indexed_join(fn, request, infer, reconcile):
    """Join ordered rows with a numeric mapping, retaining immutable source positions."""
    from .tuple_contracts import row_shapes, declared_outputs
    from ...prompt.request_evidence import positional_domains
    from ...prompt.planning_window_service import choose_fields, confirm_effects
    if not isinstance(fn, ast.FunctionDef) or fn.args.kwonlyargs or fn.args.vararg or fn.args.kwarg or fn.args.defaults:
        return
    args = fn.args.posonlyargs + fn.args.args
    types = {a.annotation.id: a.arg for a in args if isinstance(a.annotation, ast.Name)}
    rows = row_shapes(fn, request)
    outputs = declared_outputs(fn, request)
    if (not {"list", "dict"} <= types.keys() or len(types) != len(args)
            or types.keys() - {"list", "dict", "set"} or len(outputs) != 2
            or len(rows.get(types["list"], ())) != 2
            or any(a.arg.startswith("_mq_") or a.arg in {"enumerate","sorted","min","max","len"} for a in args)):
        return
    mask = types.get("set")
    if mask and not positional_domains(request, [mask]):
        return
    cols = rows[types["list"]]
    menus = {
        "mapping key": {name:"match mapping keys to "+name for name in cols},
        "reduction": {"running quota": "distribute each requested amount across eligible rows in priority order",
                      "unsupported": "no shared amount per group or additional operations required"},
        "priority": {"ascending": "smallest amounts first", "descending": "largest amounts first",
                     "source": "original order"},
        "ties": {"first": "earlier position first", "last": "later position first"},
        "quantity written": {"remainder": "original amount minus applied quantity",
                             "applied": "quantity applied to that row", "original": "unchanged amount"},
        "commit": {"atomic": "keep every original row if any target is unmet",
                   "per key": "change only groups satisfying their target",
                   "partial": "commit all possible changes"},
        "summary": {"unmet": "positive missing amounts by key", "used": "total applied per key",
                    "excess": "positive surplus by key"},
        "return order": {"rows then mapping": outputs[0]+" contains rows",
                         "mapping then rows": outputs[1]+" contains rows"}}
    if mask:
        menus["eligible positions"] = {"outside": "exclude indices in "+mask, "inside": "only indices in "+mask}
    packet = {"request": request, "columns": cols, "table": types["dict"], "mask_of_positions": mask,
              "result_fields": outputs}
    from ...prompt.request_evidence import atomic_branch, map_keys
    fixed = {}
    if key := map_keys(request, types["dict"], cols):
        fixed["mapping key"] = key
        packet["aggregation unit"] = f"one {types['dict']} entry per {key}, possibly many rows per entry"
    if atomic_branch(request):
        fixed["commit"] = "atomic"
    packet["source_bindings"] = fixed
    choices = {key:list(values) for key,values in menus.items() if key not in fixed}
    guide = ("Bind an ordered keyed allocation of a positive target to nonnegative row amounts. "
             "A running quota is one amount per mapping key, shared by all matching positions. "
             "Use the specified order to decide which positions contribute first. "
             "Leave the original row positions intact. Choose unsupported if the requested behavior "
             "or result types cannot be expressed by these operations.")
    decisions = choose_fields(infer, guide, packet, choices)
    decisions = confirm_effects(infer, packet, choices,
                               {k:v for table in menus.values() for k,v in table.items()}, decisions,
                               reconcile=reconcile)
    decisions.update(fixed)
    if decisions["reduction"] != "running quota":
        return
    plan = dict(indexed=decisions, rows=types["list"], table=types["dict"],
                mask=mask, key=cols.index(decisions["mapping key"]))
    return plan, _join_probes(fn, plan, request)


def _emit_indexed(p):
    d, key = p["indexed"], p["key"]
    # Plan once over original indices. No write is published before all groups settle.
    lines = [f"_mq_out = {p['rows']}[:]", "_mq_order = []", "_mq_total = {}",
             f"for _mq_i, _mq_row in enumerate({p['rows']}):",
             f"    _mq_k, _mq_v = _mq_row[{key}], _mq_row[{1-key}]",
             f"    if _mq_k not in {p['table']}:", "        continue"]
    if p["mask"]:
        op = "in" if d["eligible positions"] == "outside" else "not in"
        lines += [f"    if _mq_i {op} {p['mask']}:", "        continue"]
    priority = {"ascending":"_mq_v", "descending":"-_mq_v", "source":"_mq_i"}[d["priority"]]
    tie = "_mq_i" if d["ties"] == "first" else "-_mq_i"
    lines += ["    _mq_total[_mq_k] = _mq_total.get(_mq_k, 0) + _mq_v",
              f"    _mq_order.append(({priority}, {tie}, _mq_i))",
              "_mq_unmet = {}", "_mq_summary = {}",
              f"for _mq_k, _mq_target in {p['table']}.items():",
              "    _mq_sum = _mq_total.get(_mq_k, 0)",
              "    if _mq_sum < _mq_target:",
              "        _mq_unmet[_mq_k] = _mq_target - _mq_sum"]
    if d["summary"] == "unmet":
        lines += ["_mq_summary = _mq_unmet"]
    elif d["summary"] == "used":
        lines.append("    _mq_summary[_mq_k] = min(_mq_target, _mq_sum)")
    else:
        lines += ["    if _mq_sum > _mq_target:", "        _mq_summary[_mq_k] = _mq_sum - _mq_target"]
    lines += [f"_mq_left = {p['table']}.copy()", "for _mq_priority, _mq_tie, _mq_i in sorted(_mq_order):",
              f"    _mq_k = _mq_out[_mq_i][{key}]", f"    _mq_v = _mq_out[_mq_i][{1-key}]"]
    if d["commit"] == "atomic":
        lines += ["    if _mq_unmet:", "        break"]
    elif d["commit"] == "per key":
        lines += ["    if _mq_k in _mq_unmet:", "        continue"]
    lines += ["    _mq_take = min(_mq_left[_mq_k], _mq_v)", "    _mq_left[_mq_k] -= _mq_take"]
    amount = {"remainder":"_mq_v - _mq_take", "applied":"_mq_take", "original":"_mq_v"}[d["quantity written"]]
    cols = [amount, amount]
    cols[key] = "_mq_k"
    lines.append("    _mq_out[_mq_i] = (" + ", ".join(cols) + ")")
    lines.append("return " + ("_mq_out, _mq_summary" if d["return order"] == "rows then mapping"
                              else "_mq_summary, _mq_out"))
    return "\n".join(lines)


def _joined_prefixes(p, rows, targets, mask):
    """Evaluate each group by prefix intersections without mutating any remaining targets."""
    d, key = p["indexed"], p["key"]
    result, summary, short = list(rows), {}, False
    for group, target in targets.items():
        members = [i for i,row in enumerate(rows) if row[key] == group
                   and (not p["mask"] or (i in mask) == (d["eligible positions"] == "inside"))]
        if d["priority"] != "source":
            if d["ties"] == "last":
                members.reverse()
            members.sort(key=lambda i: rows[i][1-key], reverse=d["priority"]=="descending")
        total = sum(rows[i][1-key] for i in members)
        if d["summary"] == "used":
            summary[group] = min(total,target)
        elif (d["summary"]=="unmet" and total < target) or (d["summary"]=="excess" and total > target):
            summary[group] = abs(total-target)
        if total < target:
            short = True
            if d["commit"] == "per key":
                continue
        start = 0
        for i in members:
            value = rows[i][1-key]
            end = start + value
            applied = min(end, target) - min(start, target)
            out = {"remainder":value-applied, "original":value, "applied":applied}[d["quantity written"]]
            result[i] = (out, group) if key else (group, out)
            start = end
    if short and d["commit"]=="atomic":
        result = rows
    return (result, summary) if d["return order"]=="rows then mapping" else (summary,result)


def _join_probes(fn, p, request):
    from .input_coverage import complete_body
    from ...prompt.literal_function_probe import observe_literal_calls
    probes = {}
    pool = [("p",7),("q",2),("p",3),("p",3),("q",6)]
    rows = [r[::-1] for r in pool] if p["key"] else pool
    for targets in ({"p":4, "q":1}, {"q":9, "p":1}, {"z":1, "q":20}, {}, {"p":13}):
        for mask in (set(),{0,1},{2,3},set(range(len(rows)))):
            args = {p["rows"]:rows, p["table"]:targets, p["mask"]:mask}
            call = fn.name+repr(tuple(args[a.arg] for a in fn.args.posonlyargs+fn.args.args))
            probes[call] = repr(_joined_prefixes(p,rows,targets,mask))
    code = complete_body(fn, "", emit(p))
    trace = observe_literal_calls(code,fn.name,list(probes),check_types=True)
    if len(trace)!=len(probes) or any(obs.observed!=out for obs,out in zip(trace,probes.values())):
        raise ValueError("Joined projection disagrees with prefix evaluation")
    return [dict(example=k, expected=v, clause=request) for k,v in probes.items()]
