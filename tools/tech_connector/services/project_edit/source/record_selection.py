"""Typed selection over named records. Interpret decisions separately from emitted Python."""
from __future__ import annotations

import ast
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class Selection:
    rows: str
    fields: tuple
    optional: tuple
    group: str | None
    separate: bool
    predicate: str | None
    quantifier: str
    rank: str | None
    reduce: str
    descending: bool
    project: str | None
    measure: str | None
    total: str
    terms: tuple
    relation: str
    exhaustion: str


def _select(infer, context, guide, choices):
    schema = {"type":"object", "additionalProperties":False, "required":[*choices, "supported"],
              "properties":{**{k:{"enum":list(v)} for k,v in choices.items()}, "supported":{"type":"boolean"}}}
    result = infer(guide + " Set supported false if ambiguous or outside these operations.",
                   json.dumps({**context, "choices":choices}), schema)
    if (not isinstance(result, dict) or result.get("supported") is not True
            or any(result.get(k) not in v for k,v in choices.items())):
        return None
    return {k:result[k] for k in choices}


def text_selection(fn, request, infer):
    """Bind token, field and row quantifiers separately; allow any original projection."""
    from .tuple_contracts import row_shapes
    from ...prompt.planning_window_service import choose_fields
    if (not fn or fn.args.defaults or fn.args.kwonlyargs or fn.args.vararg or fn.args.kwarg
            or not isinstance(fn.returns,ast.Name) or fn.returns.id!="list"):
        return
    params = fn.args.posonlyargs+fn.args.args
    shapes = row_shapes(fn, request)
    if len(shapes)!=1 or any(a.arg.startswith("_tc_") or a.arg in
            {"len","set","sorted","enumerate","ValueError"} for a in params):
        return
    source, = shapes
    fields = shapes[source]
    texts = [a.arg for a in params if isinstance(a.annotation,ast.Name) and a.annotation.id=="str"]
    limits = [a.arg for a in params if isinstance(a.annotation,ast.Name) and a.annotation.id=="int"]
    if len(texts)!=1 or len(limits)>1 or len(params)!=2+len(limits):
        return
    context = {"request":request, "columns":fields, "parameters":ast.unparse(fn.args)}
    options = {"unit":["whole value","whitespace tokens","characters"],
               "quantifier":["every unit","some unit","no unit"],
               "test":["contains","starts with","ends with","equals"],
               "normalize":["identity","casefold","lower","upper"],
               "trim":["strip","preserve"],
               "unsupported":["all filters representable","other"]}
    if limits:
        options["nonpositive limit"]=["no results","error","other"]
    spec = choose_fields(infer,"Choose eligibility rules for selecting rows against one text "
        "parameter. Quantify search units independently of their alternative destinations. "
        "Choose membership tests only. Later sort preferences do not exclude other items. "
        "Use other if the contract needs different operations.", context,options)
    if "other" in spec.values():
        return
    roles = choose_fields(infer,"What role does each input column play during filtering? "
        "Mark every comparison operand, including all alternatives. Skip rules exclude entire "
        "records. Ignore columns used only for display or ordering.",context,dict.fromkeys(fields,
        ["compare","skip when true","skip when false","ignore","other"]))
    if "other" in roles.values() or "compare" not in roles.values():
        return
    eligibility = choose_fields(infer, "For ONE unit, is matching a single column sufficient? "
        "Separate that decision from the number of units. What if the text is blank?",
        dict(context, compared=[f for f in fields if roles[f]=="compare"]),
        {"one matching column suffices":["yes","no","other"],
         "empty":["no results","allow","error","other"]})
    if "other" in eligibility.values():
        return
    spec["columns"] = "any" if eligibility["one matching column suffices"]=="yes" else "all"
    spec["empty"] = eligibility["empty"]
    operators = ["original","normalized","length","exact first","prefix first","suffix first"]
    terms = {op+" "+f:(op,i) for op in operators for i,f in enumerate(fields) if roles[f]=="compare"}
    def array(values,minimum=0):
        return {"type":"array","items":{"enum":list(values)},"minItems":minimum,"maxItems":len(values)}
    schema = {"project":array(fields,1),"shape":{"enum":["scalar","tuple"]},
              "duplicates":{"enum":["all","unique output"]},
              "supported":{"type":"boolean"}}
    order = infer("Specify the returned original fields in output order and identity policy. "
        "Ignore sorting at this stage. Use supported=false for unsupported projections.",
        json.dumps(context),
        {"type":"object","properties":schema,"required":list(schema),"additionalProperties":False})
    if not order or order.get("supported") is not True:
        return
    from ...prompt.request_evidence import ranked_fields
    priorities = ranked_fields(request,fields)
    if not priorities:
        return
    from ...prompt.request_evidence import ranking_modifier
    keys = {phrase:ranking_modifier(phrase) for field,phrase in priorities}
    slots = {phrase:operators+["other"] for phrase,op in keys.items() if not op}
    if slots:
        keys.update(choose_fields(infer,"For each named operand choose the operation required by its "
            "own ordering phrase. Use other for unsupported operations.", context,slots))
    order["rank"] = [keys[phrase]+" "+field for field,phrase in priorities]
    if (not order.get("project")
            or any(x not in fields for x in order["project"]) or any(x not in terms for x in order["rank"])
            or len(set(order["rank"]))!=len(order["rank"])
            or (order["shape"]=="scalar" and len(order["project"])!=1)):
        return
    p = dict(spec, source=source, text=texts[0], limit=limits[0] if limits else None,
             roles=[roles[k] for k in fields],project=[fields.index(k) for k in order["project"]],
             scalar=order["shape"]=="scalar",unique=order["duplicates"]=="unique output",
             rank=[terms[t] for t in order["rank"]])
    return _text_checks(fn,request,p)


def _text_body(p):
    def normalize(s):
        return s if p["normalize"]=="identity" else f'{s}.{p["normalize"]}()'
    lines = []
    if p["limit"]:
        lines.extend([f'if {p["limit"]} <= 0:',"    return []" if p["nonpositive limit"]=="no results"
                      else "    raise ValueError('Invalid limit')"])
    text = p["text"]+(".strip()" if p["trim"]=="strip" else "")
    lines.append("_tc_text = "+normalize(text))
    if p["empty"]!="allow":
        lines += ["if not _tc_text:", "    return []" if p["empty"]=="no results"
                  else "    raise ValueError('Empty argument')"]
    units = {"whole value":"[_tc_text]","characters":"_tc_text","whitespace tokens":"_tc_text.split()"}
    lines += ["_tc_units = "+units[p["unit"]],"_tc_ranked = []",
              f'for _tc_i, _tc_row in enumerate({p["source"]}):']
    comparisons = []
    for i,role in enumerate(p["roles"]):
        raw = f"_tc_row[{i}]"
        if role.startswith("skip"):
            lines += ["    if "+("not " if role.endswith("false") else "")+raw+":","        continue"]
        if role=="compare":
            s = normalize(raw)
            comparisons.append({"contains":f"_tc_unit in {s}","equals":f"_tc_unit == {s}",
                                "starts with":f"{s}.startswith(_tc_unit)",
                                "ends with":f"{s}.endswith(_tc_unit)"}[p["test"]])
    cond = (" or " if p["columns"].startswith("any") else " and ").join(comparisons)
    reject = {"every unit":"_tc_hits != len(_tc_units)","some unit":"_tc_hits == 0","no unit":"_tc_hits != 0"}
    lines += ["    _tc_hits = 0","    for _tc_unit in _tc_units:",f"        if {cond}:",
              "            _tc_hits += 1","    if "+reject[p["quantifier"]]+":","        continue"]
    terms = []
    for op,index in p["rank"]:
        raw = f"_tc_row[{index}]"
        s = normalize(raw)
        terms.append({"original":raw,"normalized":s,"length":f"len({raw})",
                      "exact first":f"{s} != _tc_text","prefix first":f"not {s}.startswith(_tc_text)",
                      "suffix first":f"not {s}.endswith(_tc_text)"}[op])
    parts = [f"_tc_row[{i}]" for i in p["project"]]
    value = parts[0] if p["scalar"] else "("+", ".join(parts)+",)"
    lines += ["    _tc_ranked.append(("+", ".join([*terms,"_tc_i",value])+"))",
              "_tc_output = []","_tc_seen = set()","for _tc_entry in sorted(_tc_ranked):",
              "    _tc_value = _tc_entry[-1]"]
    if p["unique"]:
        lines += ["    if _tc_value in _tc_seen:","        continue","    _tc_seen.add(_tc_value)"]
    lines.append("    _tc_output.append(_tc_value)")
    if p["limit"]:
        lines += [f'    if len(_tc_output) >= {p["limit"]}:',"        break"]
    return "\n".join(lines+["return _tc_output"])


def _text_reference(p,rows,text,size):
    normalize = {"identity":lambda x:x,"lower":str.lower,"casefold":str.casefold,"upper":str.upper}[p["normalize"]]
    if size is not None and size<=0:
        return "[]" if p["nonpositive limit"]=="no results" else "ValueError"
    q = normalize(text.strip() if p["trim"]=="strip" else text)
    if not q and p["empty"]!="allow":
        return "[]" if p["empty"]=="no results" else "ValueError"
    units = {"whole value":[q],"whitespace tokens":q.split(),"characters":list(q)}[p["unit"]]
    match = {"contains":str.__contains__,"equals":str.__eq__,"starts with":str.startswith,
             "ends with":str.endswith}[p["test"]]
    output = []
    for row in rows:
        if any((r=="skip when true" and v) or (r=="skip when false" and not v)
               for r,v in zip(p["roles"],row)):
            continue
        columns = [normalize(v) for r,v in zip(p["roles"],row) if r=="compare"]
        quantify = any if p["columns"].startswith("any") else all
        flags = [quantify(match(col,u) for col in columns) for u in units]
        if {"every unit":all(flags),"some unit":any(flags),"no unit":not any(flags)}[p["quantifier"]]:
            output.append(row)
    for op,i in reversed(p["rank"]):
        func = {"length":len,"original":lambda x:x,"normalized":normalize,
                "exact first":lambda x:normalize(x)==q,"prefix first":lambda x:normalize(x).startswith(q),
                "suffix first":lambda x:normalize(x).endswith(q)}[op]
        output.sort(key=lambda row:func(row[i]),reverse=op.endswith("first"))
    projected = [tuple(row[i] for i in p["project"]) for row in output]
    if p["scalar"]:
        projected = [row[0] for row in projected]
    if p["unique"]:
        projected = list(dict.fromkeys(projected))
    return repr(projected[:size])


def _text_checks(fn,request,p):
    from .input_coverage import complete_body
    from ...prompt.literal_function_probe import observe_literal_calls
    code = complete_body(fn,"",_text_body(p))
    values = ["ax","X","x","xB","a x","Y","x a","ß","Á"]
    rows = [tuple((r=="skip when false") if r.startswith("skip") else values[(k+i)%len(values)]
                  for i,r in enumerate(p["roles"])) for k in range(len(values))]
    rows += rows[:2]+[tuple(not x if isinstance(x,bool) else x for x in rows[1])]
    checks = []
    for query,size in [(" x ",5),("a X",3),("x",12),("ss",2),(" ",5),("X",0),("missing",3)]:
        args = {p["source"]:rows,p["text"]:query,p["limit"]:size}
        call = fn.name+repr(tuple(args[a.arg] for a in fn.args.posonlyargs+fn.args.args))
        checks.append(dict(clause=request,example=call,expected=_text_reference(
            p,rows,query,size if p["limit"] else None)))
    read = observe_literal_calls(code,fn.name,[c["example"] for c in checks],check_types=True)
    if [r.observed for r in read]!=[c["expected"] for c in checks]:
        raise ValueError("Ranking and reference order disagree")
    return code,checks,p


def interpret(fn, request, records, infer):
    """Bind independent roles before selecting operators, with no implicit transformation."""
    if (not records or len(records) != 1 or not isinstance(fn.returns, ast.Name)
            or fn.returns.id != "list" or fn.args.vararg or fn.args.kwarg
            or fn.args.kwonlyargs or fn.args.defaults):
        return
    rows, shape = next(iter(records.items()))
    params = [a for a in fn.args.posonlyargs + fn.args.args if a.arg != rows]
    if any(not isinstance(a.annotation, ast.Name) or a.annotation.id not in {"int", "float"}
           for a in params):
        return
    names = [rows, *(p.arg for p in params)]
    if any(name.startswith("_tc_") or name in {"sorted","sum","len","min","max","enumerate",
           "ValueError","list","bool"} for name in names):
        return
    fields, optional = tuple(shape["fields"]), tuple(shape["optional"])
    from ...prompt.planning_window_service import distinct_bindings
    context = {"request":request, "interface":ast.unparse(fn.args), "record_inputs":records}
    context["scalar inputs requiring a threshold"] = [p.arg for p in params]
    # Invert the binding. Filling nullable slots silently discarded entire
    # columns. Make a decision about every declared input in its own right.
    from ...prompt.request_evidence import request_units
    import re
    clauses = [u for u in request_units(request) if u != shape["source"]]
    choices = {}
    for field in fields:
        used = any(re.search(rf"(?<!\w){re.escape(field)}(?!\w)", c, re.I) for c in clauses)
        options = ["group identifier"] if field in optional else [
            "group identifier","eligibility flag","priority","output","additive quantity"]
        if not used:
            options.append("other")
        choices[field] = options
    def choose(available, fixed, conflicts):
        return _select(infer, dict(context, already_bound=fixed, conflicting_roles=conflicts),
        "Classify EACH input column by how it participates in the request. "
        "Inclusion and exclusion are both eligibility. Priority controls ordering. "
        "Output is the requested value returned per member. Additive quantities share units "
        "with a threshold. Other means unused. Mark unsupported for transforms, multiple "
        "roles for the same field, or anything beyond selecting and ordering records. "
        "Use each role at most once except other.", available)
    binding = distinct_bindings(choices, choose, repeatable=("other",))
    if not binding:
        return
    inverse = {role:key for key, role in binding.items() if role != "other"}
    if not inverse:
        return
    context["roles"] = binding
    group, predicate, rank, project, measure = (inverse.get(role) for role in (
        "group identifier", "eligibility flag", "priority", "output", "additive quantity"))
    if not params and measure:
        return
    if params and not measure:
        measure = "(count)"
    choices = {}
    if group in optional:
        choices["missing grouping field"] = ["separate each","combine missing"]
    if predicate:
        choices[f"exclude unit when {predicate} is"] = ["true for any", "true for all",
                                                          "false for any", "false for all"]
    from ...prompt.request_evidence import ordering_evidence
    nested = ordering_evidence(request) if rank and group else []
    explicit = nested[0] if len(nested) == 1 else None
    if explicit:
        context["ordering_evidence"] = explicit
    elif rank:
        # Separate the basis of comparison from the preference for a winner.
        choices[f"representative {rank} within one unit"] = [
            "maximum (largest / latest)", "minimum (smallest / earliest)", "first", "last", "sum"]
        choices["which representative goes first"] = ["smaller","larger"]
    if not choices:
        return
    rules = _select(infer, context,
        "Determine how units are formed and excluded. Then compute one representative "
        "per unit BEFORE comparing units. Min means smallest/earliest, max means largest/latest, "
        "first and last mean input positions. Separately decide which representative wins "
        "when two units compete. Ties keep source order.", choices)
    if not rules:
        return
    threshold = {}
    terms = ()
    if measure:
        from ...prompt.request_evidence import additive_bound
        symbols = [a.arg for a in params]
        packet = dict(context, quantity=measure, variables={
            "remaining":"sum over all records left after removing selected records",
            "selected":"sum over selected records only", "required scalar inputs":symbols})
        for _ in range(2):
            threshold = infer(
                "Write a single Python comparison that is true as soon as processing may stop. "
                "Express the real-world constraint directly, before algebraic rearrangement. "
                "Only use +, -, <, <=, >, >=, one running sum from variables, and each actual "
                "scalar input exactly once. Do not use field names or calls.",
                json.dumps(packet), {"type":"object", "additionalProperties":False,
                    "properties":{"condition":{"type":"string"},
                                  "target unmet":{"enum":["return selected","raise ValueError"]}},
                    "required":["condition","target unmet"]})
            if not isinstance(threshold, dict):
                return
            try:
                total, op, terms = additive_bound(threshold.get("condition"), symbols,
                                                  {"remaining":-1, "selected":1})
                if threshold.get("target unmet") not in ("raise ValueError","return selected"):
                    raise ValueError("Missing exhaustion policy")
                if ("ValueError" in request) != (threshold["target unmet"] == "raise ValueError"):
                    raise ValueError("Check error policy against the explicit request")
            except (ValueError, SyntaxError) as exc:
                packet.update(rejected=threshold, error=str(exc))
                continue
            rules.update({"running total":total,"stop when total":op,"target unmet":threshold["target unmet"]})
            break
        else:
            return
    quantifier = {"true for any":"none true", "true for all":"not all true",
                  "false for any":"all true","false for all":"any true"}
    rules["allow a unit when"] = quantifier.get(rules.get(f"exclude unit when {predicate} is"))
    if explicit:
        rules["within unit rank value"] = explicit["reduce"]
        rules["order units"] = explicit["order"]
    elif rank:
        rules["within unit rank value"] = rules[f"representative {rank} within one unit"].split()[0]
        rules["order units"] = "descending" if rules["which representative goes first"] == "larger" else "ascending"
    plan = Selection(rows, fields, optional, group,
        rules.get("missing grouping field") == "separate each", predicate,
        rules.get("allow a unit when"), rank, rules.get("within unit rank value"),
        rules.get("order units") == "descending", project, measure,
        rules.get("running total"), terms, rules.get("stop when total"), rules.get("target unmet"))
    context.update(decisions=rules, stop_expression=_condition(plan, plan.total) if measure else "take all eligible")
    review = infer(
        "Audit for missing behavior and contradictions. First check the stop equation by moving "
        "terms to opposite sides. Independently check which members are eligible together, "
        "reduction versus sorting direction, ties, error conditions, and the exact output shape. "
        "Return complete only for a full match.", json.dumps(context),
        {"type":"object","properties":{"issues":{"type":"array","items":{"type":"string"}},
          "complete":{"type":"boolean"}},"required":["issues","complete"],"additionalProperties":False})
    if isinstance(review, dict) and review.get("issues") == [] and review.get("complete") is True:
        return plan


def _condition(plan, value):
    rhs = "0" + "".join((" + " if sign == "plus" else " - ") + arg for arg,sign in plan.terms)
    return f"{value} {plan.relation} {rhs}"


def emit(p):
    lines = ["_tc_sets = {}", "_tc_value = 0", f"for _tc_i, _tc_row in enumerate({p.rows}):"]
    amount = "1" if p.measure == "(count)" else f"_tc_row[{p.measure!r}]"
    if p.total == "remaining":
        lines.append(f"    _tc_value += {amount}")
    key = "_tc_i"
    if p.group:
        key = f"_tc_row.get({p.group!r})"
        if p.separate:
            key = f"(0, {key}) if {p.group!r} in _tc_row else (1, _tc_i)"
    lines.extend([f"    _tc_key = {key}", "    if _tc_key not in _tc_sets:",
                  "        _tc_sets[_tc_key] = []", "    _tc_sets[_tc_key].append(_tc_row)",
                  "_tc_order = []", "for _tc_batch in _tc_sets.values():"])
    if p.predicate:
        pred = {"any true":"_tc_yes > 0", "all true":"_tc_yes == len(_tc_batch)",
                "none true":"_tc_yes == 0", "not all true":"_tc_yes < len(_tc_batch)"}[p.quantifier]
        lines.extend(["    _tc_yes = 0","    for _tc_row in _tc_batch:",
                      f"        if _tc_row[{p.predicate!r}]:","            _tc_yes += 1",
                      f"    if not ({pred}):","        continue"])
    if p.rank:
        lines.extend(["    _tc_scores = []","    for _tc_row in _tc_batch:",
                      f"        _tc_scores.append(_tc_row[{p.rank!r}])"])
    score = {"minimum":"min(_tc_scores)", "maximum":"max(_tc_scores)", "first":"_tc_scores[0]",
             "last":"_tc_scores[-1]", "sum":"sum(_tc_scores)", None:"0"}[p.reduce]
    lines.append(f"    _tc_order.append(({score}, _tc_batch))")
    if p.rank:
        lines.append(f"_tc_order.sort(key=lambda item: item[0], reverse={p.descending})")
    lines.extend(["_tc_out = []","for _tc_score, _tc_batch in _tc_order:"])
    if p.measure:
        lines.extend(["    if " + _condition(p, "_tc_value") + ":", "        break"])
    output = f"_tc_row[{p.project!r}]" if p.project else "_tc_row"
    lines.extend(["    for _tc_row in _tc_batch:", f"        _tc_out.append({output})"])
    if p.measure:
        lines.append("        _tc_value " + ("+=" if p.total == "selected" else "-=") + " " + amount)
    if p.exhaustion == "raise ValueError":
        lines.extend(["if not (" + _condition(p, "_tc_value") + "):",
                      "    raise ValueError('Requested target cannot be reached')"])
    return "\n".join([*lines, "return _tc_out"])


def evaluate(p, args):
    """Reference evaluation by grouping indices and searching prefixes."""
    rows = args[p.rows]
    def identity(i):
        if not p.group or (p.separate and p.group not in rows[i]):
            return (i,)
        return (None, rows[i].get(p.group))
    ids = [identity(i) for i in range(len(rows))]
    batches = [[i for i, label in enumerate(ids) if label == k] for k in dict.fromkeys(ids)]
    if p.predicate:
        qualify = {"any true":any, "none true":lambda xs:not any(xs),
                   "all true":all, "not all true":lambda xs:not all(xs)}[p.quantifier]
        batches = [b for b in batches if qualify(rows[i][p.predicate] for i in b)]
    if p.rank:
        reduce = {"first":lambda xs:xs[0],"last":lambda xs:xs[-1],"minimum":min,
                  "maximum":max,"sum":sum}[p.reduce]
        batches.sort(key=lambda b:reduce([rows[i][p.rank] for i in b]), reverse=p.descending)
    selected = []
    if p.measure:
        import operator
        compare = {"<":operator.lt,"<=":operator.le,">":operator.gt,">=":operator.ge}[p.relation]
        limit = sum(args[k] if sign=="plus" else -args[k] for k,sign in p.terms)
        for batch in [*batches, None]:
            indices = selected if p.total == "selected" else set(range(len(rows))).difference(selected)
            if compare(sum(1 if p.measure == "(count)" else rows[i][p.measure] for i in indices), limit):
                break
            if batch is None:
                if p.exhaustion == "raise ValueError":
                    raise ValueError
                break
            selected.extend(batch)
    else:
        selected = [i for batch in batches for i in batch]
    return [rows[i][p.project] if p.project else rows[i] for i in selected]


def checks(fn, p, request):
    from ...prompt.literal_function_probe import observe_literal_calls
    from .input_coverage import complete_body

    code = complete_body(fn, "", emit(p))
    params = fn.args.posonlyargs + fn.args.args
    samples = {}
    for flags in ((True,), (False,), (), (False, True, False, False), (True, False, True),
                  (False,)*4, (True,)*4):
        rows = []
        for i, flag in enumerate(flags):
            row = {key:i+1 for key in p.fields}
            if p.rank:
                row[p.rank] = (2,1,1,3)[i]
            if p.predicate:
                row[p.predicate] = flag
            if p.group:
                if i and p.group in p.optional and i == 2:
                    del row[p.group]
                else:
                    row[p.group] = i % 2 if p.group not in p.optional else i // 2
            rows.append(row)
        for size in (0,1,5,12):
            args = {k:size if sign=="plus" else 1 for k,sign in p.terms}
            args[p.rows] = rows
            text = fn.name + "(" + ", ".join(repr(args[a.arg]) for a in params) + ")"
            try:
                expected = repr(evaluate(p,args))
            except ValueError:
                expected = "ValueError"
            samples[text] = dict(example=text, expected=expected, clause=request)
    evidence = observe_literal_calls(code, fn.name, list(samples), check_types=True)
    if (len(evidence) != len(samples) or not any(row.observed.startswith("[") for row in evidence)
            or any(row.observed != s["expected"] for row,s in zip(evidence,samples.values()))):
        raise ValueError("Record selection failed differential verification")
    values = list(samples.values())
    # Include different outcomes up front when possible, retaining all checks.
    diverse = next((i for i, row in enumerate(values) if row["expected"] != values[0]["expected"]), None)
    if diverse:
        values.insert(1, values.pop(diverse))
    return code, values
