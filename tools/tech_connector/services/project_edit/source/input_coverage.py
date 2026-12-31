"""Check that focused edits consume the inputs the user actually describes."""
import ast
import re
import textwrap


def _isolate_returned_mapping(fn, steps):
    """Lower a terminal sequence of field assignments to a private result.

    Only redirect a straight-line suffix writing literal keys on the dict
    that is actually returned. Never translate a nested write or a deletion.
    """
    try:
        body = ast.parse("\n".join(steps)).body
    except (SyntaxError, ValueError, RecursionError):
        return steps
    if (len(body) < 2 or not isinstance(body[-1], ast.Return)
            or not isinstance(body[-1].value, ast.Name)):
        return steps
    owner = body[-1].value.id
    if not any(a.arg == owner and isinstance(a.annotation, ast.Name)
               and a.annotation.id == "dict" for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)):
        return steps
    # A literal expansion evaluates the base once and cannot shadow a local.
    # Decline reads after writes since they could require the updated state.
    keys, values = [None], [ast.Name(owner, ast.Load())]
    for stmt in body[:-1]:
        if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
            return steps
        target = stmt.targets[0]
        if (not isinstance(target, ast.Subscript) or not isinstance(target.value, ast.Name)
                or target.value.id != owner or not isinstance(target.slice, ast.Constant)
                or type(target.slice.value) is not str
                or any(isinstance(n, (ast.Call, ast.NamedExpr)) or
                       isinstance(n, ast.Name) and n.id == owner for n in ast.walk(stmt.value))):
            return steps
        keys.append(target.slice)
        values.append(stmt.value)
    return ["return " + ast.unparse(ast.Dict(keys, values))]


def protect_returned_mapping(source, target):
    """Apply the same ownership rule to a draft before any preview or observation."""
    try:
        module = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return source
    if len(module.body) != 1 or not isinstance(module.body[0], ast.FunctionDef):
        return source
    fn = module.body[0]
    if fn.name != target or fn.decorator_list or not isinstance(fn.body[-1], ast.Return):
        return source
    start = len(fn.body) - 1
    while start and isinstance(fn.body[start - 1], ast.Assign):
        prior = fn.body[start - 1]
        if len(prior.targets) != 1 or not isinstance(prior.targets[0], ast.Subscript):
            break
        start -= 1
    if start == len(fn.body) - 1:
        return source
    owner = fn.body[-1].value
    if not isinstance(owner, ast.Name) or any(
            isinstance(n, ast.Name) and n.id == owner.id and isinstance(n.ctx, (ast.Store, ast.Del))
            for stmt in fn.body[:start] for n in ast.walk(stmt)):
        return source
    result = _isolate_returned_mapping(fn, [ast.unparse(n) for n in fn.body[start:]])
    if len(result) != 1:
        return source
    lines = source.splitlines(keepends=True)
    first, last = fn.body[start], fn.body[-1]
    segment = lines[first.lineno - 1:last.end_lineno]
    indent = segment[0][:first.col_offset]
    if indent.strip() or any("#" in s or ";" in s for s in segment):
        return source
    newline = "\n" if segment[-1].endswith("\n") else ""
    return "".join([*lines[:first.lineno - 1], indent + result[0] + newline, *lines[last.end_lineno:]])


def staged_design(fn, request, clauses, infer):
    """Plan coupled transformations as a sequence, not one stub per sentence."""
    import json
    phases = {
        "entry": "Initialize from arguments. Include only explicitly requested exclusions.",
        "processing": "Ordered passes, state lifetime, input to output, errors and termination",
        "result": "Exact return type and how to construct it without losing other data",
    }
    from ...prompt.request_evidence import check_input_effects, request_evidence
    parameters = [a.arg for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)]
    required = bindings(fn, request)
    guide = (
        "You are designing an algorithm for another developer. Give precise pseudocode, "
        "not a summary of requirements. Trace every input through each transformation in "
        "execution order. Do not assume that empty inputs or failed checks allow an early "
        "exit. Gather all requested findings before returning. Show the repeated operations, "
        "updates, loop exit conditions and the values handed to the next step. Keep temporary "
        "state local to one traversal. Include every requested error condition and its raise "
        "statement at the point of use. Use each required argument by name in the step that "
        "reads it. No invented fields or examples.")
    if records := record_inputs(fn, request):
        guide += (" Compute distinct facts for individual items, related sets and the collection "
                  "as a whole. Account for optional fields without conflating absent values. "
                  "Check eligibility at the scope governed by each constraint. Derive sort keys "
                  "from complete data. Derive the stopping condition in terms of input quantities. "
                  "State the formula for the final output including pending changes before planning "
                  "any early return. Derive the exact direction of each reduction independently "
                  "of the outer sort direction. Sort by a precomputed field only. "
                  "Use finite passes over private working sets and no generator expressions.")
        guide += " Identify the role of each parameter from the interface and the requested behavior."
    if request_evidence(request).preserve_inputs:
        guide += (" All arguments are read-only. Construct private working state before changing "
                  "any field. Apply changes to the private result and return it.")
    packet = {"interface": f"{fn.name}({ast.unparse(fn.args)})" +
              (" -> " + ast.unparse(fn.returns) if fn.returns else ""),
              "request": request, "requirements": clauses, "phase_meanings": phases,
              "required_inputs": required}
    if records:
        packet["dictionary_rows"] = records
    from .tuple_contracts import row_shapes
    if columns := row_shapes(fn, request):
        packet["positional_columns"] = columns
        from ...prompt.request_evidence import text_processing
        if text_processing(request) and any(isinstance(a.annotation, ast.Name) and a.annotation.id=="str"
                                            for a in fn.args.posonlyargs+fn.args.args):
            from ...prompt.planning_window_service import choose_fields
            semantics = choose_fields(infer,
                "Identify independent quantifiers and operations before writing code. "
                "Use unrelated when an operation is not requested. Scope each decision locally. "
                "Do not apply ranking preferences as acceptance conditions.",
                {"request":request,"inputs":packet["interface"],"columns":columns}, {
                    "text unit":["whole value","whitespace tokens","characters","lines","unrelated"],
                    "unit quantifier":["all","any","none","unrelated"],
                    "fields per unit":["any","all","one named field","unrelated"],
                    "comparison normalization":["casefold","lower","upper","none","unrelated"],
                    "duplicates":["retain","distinct emitted values","distinct originals","unrelated"],
                    "ordering":["computed key","source order","unrelated"]})
            packet["constraint_scopes"] = semantics
            phases = {"entry":"Preconditions, normalization, and empty values.",
                      "processing":"Filter expressions using declared positional columns.",
                      "ranking":"Ordered expressions defining priority and every tie.",
                      "result":"Original or transformed values, uniqueness and bounds."}
            packet["phase_meanings"] = phases
            guide = ("Describe each stage as precise, short statements in plain English. "
                     "Do not write Python. Derive the exact comparisons, including every operand.")

        guide += (" Separate the test for admitting a row from the ordered preference key. "
                  "For nested quantifiers show both the outer operation and inner condition "
                  "with names of the operands. Distinguish transformed operands and original "
                  "fields, element comparisons and aggregate comparisons. Include tie breakers.")
    from ...prompt.request_evidence import positional_domains, branch_dependencies
    if positions := positional_domains(request, parameters):
        packet["original_zero_based_position_sets"] = positions
        guide += (" Compare a position set only against the original index from enumerate, "
                  "including when checking eligibility before any transformation.")
    if branches := branch_dependencies(request):
        packet["dependencies"] = branches
        guide += (" Resolve the entire first branch before any change. Preserve its output "
                  "and early exit before starting work that belongs to the alternative.")
    from .tuple_contracts import selected_column
    if selected := selected_column(fn):
        packet["source_projection"] = selected
        dimensions = scalar_roles(fn,request,infer)
        if dimensions:
            packet["scalar_semantics"] = dimensions
        guide += (" Source rows are tuples. Unpack all declared columns in their source order. "
                  "A column value is data, not a list index. Derive the outer iteration space "
                  "from the requested domain, and the inner selection predicate from row fields. "
                  "Use bounded integer iteration where possible. Check before and after conditions, "
                  "units, signs, inclusivity, progress and repeated visits. Never invent "
                  "validation rules. State exactly which field is emitted.")
    schema = {"type": "object", "required": list(phases), "additionalProperties": False,
              "properties": {k: {"type": "array", "items": {"type": "string", "minLength": 3},
                                 "minItems": 1} for k in phases}}
    for attempt in range(2):
        decision = infer(guide, json.dumps(packet), schema)
        rows = _design_rows(decision, phases, clauses)
        if not rows:
            return ""
        if request_evidence(request).preserve_inputs:
            decision["result"] = _isolate_returned_mapping(fn, decision["result"])
            rows = _design_rows(decision, phases, clauses)
        # Inspection operates on individual raw statements. Display labels and
        # interleaved fragments otherwise prevent AST-based policy checks.
        retained = {phase: [] for phase in phases}
        issues = []
        for phase in phases:
            for step in decision[phase]:
                try:
                    check_input_effects(request, parameters, [step, *step.splitlines()])
                except ValueError as exc:
                    issues.append(str(exc))
                else:
                    retained[phase].append(step)
        missing = missing_design_inputs([s for group in retained.values() for s in group], required)
        if not missing and not issues:
            if selected and dimensions:
                rows.append("Parameter roles (authoritative over the draft algorithm): "
                            + json.dumps(dimensions))
            if "constraint_scopes" in packet:
                rows.insert(0,"Decision scopes: " + json.dumps(packet["constraint_scopes"]))
                rows.insert(1,"Positional columns: " + json.dumps(columns))
            return "\n".join(rows)
        packet.update(previous_design=retained, unresolved_inputs=missing, rejected_effects=issues)
        guide += (" Restore missing input operations and resolve rejected effects. Retain all valid steps. "
                  "For a read-only record, construct the return value directly by expanding the "
                  "original mapping into a new mapping with the changed fields.")
    return ""


def scalar_roles(fn, request, infer):
    """Disambiguate measurement roles before deriving loops and comparisons."""
    import json
    roles = {
        "coordinate":"an absolute position",
        "signed displacement":"a net relative change, not a stride",
        "stride":"the change for each iteration",
        "count":"the number of items",
        "period":"the size of a repeating domain",
        "limit":"a bound or threshold",
        "value":"data rather than an iteration parameter",
        "other":"unknown or unrelated",
    }
    numeric = [a.arg for a in fn.args.posonlyargs+fn.args.args
               if isinstance(a.annotation,ast.Name) and a.annotation.id in {"int","float"}]
    if len(numeric)<2:
        return {}
    choices = dict.fromkeys(numeric,{"enum":list(roles)})
    if "repeating_domain" in numeric:
        return {}
    choices["repeating_domain"] = {"enum":["none",*numeric]}
    spec = {"type":"object","additionalProperties":False,"required":list(choices),
            "properties":choices}
    decision = infer("Classify each parameter by its physical or logical meaning in the request. "
                     "Distinguish an entire interval from an individual iteration. "
                     "For repeating_domain choose the size that causes coordinates to wrap, "
                     "or none when the space is linear.",
                     json.dumps({"task":request,"arguments":numeric,"roles":roles}),spec)
    if not isinstance(decision,dict) or set(decision)!=set(choices):
        return {}
    result = {}
    for name in numeric:
        role = "period" if decision["repeating_domain"]==name else decision[name]
        if role not in roles:
            return {}
        meaning = roles[role]
        if role=="signed displacement":
            meaning += f". Unit traversal takes abs({name}) steps with sign determined by {name}."
        if role=="period":
            meaning += f". For zero-based periodic coordinates project with coordinate % {name}."
        result[name] = role + ": " + meaning
    return result


def _consumed(statements, sinks=()):
    """Follow local computations backwards from uses, never assuming unknown calls are pure.

    Merge possible bindings conservatively across branches. An ambiguous use
    may need a probe, but a chain of unused computations cannot count as one.
    """
    used, dependencies = set(sinks), {}
    for statement in statements:
        refs = {n.id for n in ast.walk(statement)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target = statement.targets[0]
        elif isinstance(statement, ast.AnnAssign):
            target = statement.target
        else:
            target = None
        if isinstance(target, ast.Name) and statement.value is not None:
            calls = [n.func for n in ast.walk(statement.value) if isinstance(n, ast.Call)]
            if all((isinstance(c, ast.Name) and c.id in {
                    "len", "list", "tuple", "set", "dict", "sorted", "sum", "max", "min"})
                   or (isinstance(c, ast.Attribute) and c.attr in {
                       "items", "values", "keys", "copy", "get"}) for c in calls):
                dependencies.setdefault(target.id, set()).update(refs)
                continue
        used.update(refs)
    pending = list(used)
    while pending:
        for name in dependencies.get(pending.pop(), ()):
            if name not in used:
                used.add(name)
                pending.append(name)
    return used


def missing_design_inputs(rows, required):
    """Analyze parseable operations and preserve references in prose or loop headers."""
    from ...prompt.request_evidence import mask_literals
    statements, prose = [], set()
    for row in rows:
        try:
            statements.extend(ast.parse(textwrap.dedent(row).strip()).body)
        except (SyntaxError, ValueError, RecursionError):
            prose.update(re.findall(r"(?<![.\w])[a-zA-Z_]\w*", mask_literals(row)))
    used = _consumed(statements, prose)
    return {name: rule for name, rule in required.items() if name not in used}


def _design_rows(decision, phases, clauses):
    if not isinstance(decision, dict) or decision.keys() != phases.keys():
        return ""
    rows = []
    for phase in phases:
        steps = decision[phase]
        if not isinstance(steps, list) or not steps:
            return ""
        for step in steps:
            if (not isinstance(step, str) or len(step.strip()) < 3 or
                    step.strip() in {"...", "pass", *clauses.values()}):
                return ""
            rows.append(f"[{phase}] {step.strip()}")
    return rows


def flow_outline(fn, request, clauses, infer):
    """Keep every source obligation bound to its proposed operation, independent of probes."""
    import json
    interface = f"{fn.name}({ast.unparse(fn.args)})"
    if fn.returns:
        interface += " -> " + ast.unparse(fn.returns)
    # Separate decisions for complementary conditions. A free-form summary can
    # merge exceptions into the main path and drop trailing preservation rules.
    roles = ["context", "early return", "initialize", "per record", "per traversal",
             "per group", "error guard", "finalize", "invariant"]
    step = {"type": "object", "additionalProperties": False, "required": ["phase", "effect"],
            "properties": {"phase": {"enum": roles}, "effect": {"type": "string", "minLength": 8}}}
    from ...prompt.request_evidence import check_input_effects
    parameters = [p.arg for p in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)]
    # Leave room for executable operations, including compound guards, in
    # each inference. Carry the complete request and prior bindings forward.
    accepted = {}
    keys = list(clauses)
    for start in range(0, len(keys), 4):
        pending = keys[start:start + 4]
        for attempt in range(2):
            packet = {"request": request, "interface": interface,
                      "clauses": {key: clauses[key] for key in pending}}
            if accepted:
                packet["previous_steps"] = [accepted[k] for k in keys if k in accepted]
            if attempt:
                packet["feedback"] = ("Missing concrete steps. Supply only the unresolved clauses. "
                                      "Provide actual statements, preserving the inputs.")
            decision = infer(
                "Design a single algorithm in dependency order. For each clause explain HOW the "
                "input becomes the output, in words. Do not write Python. Account for every verb "
                "in compound requirements, including the intermediate values passed between "
                "operations. Identify which state is private to each iteration and which survives, "
                "the stopping condition for repeated work, and where errors apply. Interpret each "
                "clause using the full request. Identify early exits and preserve unrelated data. "
                "Use only the given data. No examples, placeholders, names of helper functions or code.",
                json.dumps(packet), {"type": "object", "required": pending, "additionalProperties": False,
                                     "properties": dict.fromkeys(pending, step)})
            if not isinstance(decision, dict) or decision.keys() - set(pending):
                return ""
            for key in pending:
                item = decision.get(key)
                if not isinstance(item, dict) or item.get("phase") not in roles:
                    continue
                code = item.get("effect")
                if not isinstance(code, str) or code.strip() in {
                        "", "-", "=", "...", "pass", clauses[key].strip()}:
                    continue
                try:
                    check_input_effects(request, parameters, [code])
                except ValueError:
                    continue
                accepted[key] = f"[{item['phase']}] {clauses[key]} => {code.strip()}"
            pending = [k for k in pending if k not in accepted]
            if not pending:
                break
        if pending:
            return ""
    if missing_design_inputs([s.partition(" => ")[2] for s in accepted.values()], bindings(fn, request)):
        return ""
    return "\n".join(accepted[k] for k in keys)


def record_inputs(fn, request):
    """Ground unnamed dictionary rows only when the signature has one possible stream."""
    from ...prompt.request_evidence import request_units, mask_literals
    if not fn:
        return {}
    streams = []
    for p in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs):
        hint = p.annotation
        if isinstance(hint, ast.Subscript):
            if not (isinstance(hint.slice, ast.Name) and hint.slice.id == "dict"):
                continue
            hint = hint.value
        if isinstance(hint, ast.Name) and hint.id in {"list", "List"}:
            streams.append(p.arg)
    if len(streams) != 1:
        return {}
    rows = {}
    for unit in request_units(request):
        match = re.fullmatch(
            r"(?:each|every|a|an)\s+(?:record|entry|item|row|element)\s+"
            r"(?:has|contains|includes|provides)\s+(.+?)[.!?]?", mask_literals(unit), re.I)
        if not match:
            continue
        fields, optional = [], []
        for part in re.split(r",\s*(?:and\s+)?|\s+and\s+", match[1], flags=re.I):
            key = re.fullmatch(r"(?:(optional(?:ly)?)\s+)?([A-Za-z_]\w*)", part, re.I)
            if not key or key[2] in fields:
                return {}
            fields.append(key[2])
            if key[1]:
                optional.append(key[2])
        if len(fields) < 2 or rows:
            return {}
        rows[streams[0]] = {"fields":fields, "optional":optional, "source":unit}
    return rows


def bindings(fn, request):
    """Bind names to source units, retaining the user's own wording for review."""
    from ...prompt.request_evidence import request_evidence
    if fn is None:
        return {}
    result = {}
    for param in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs):
        name = param.arg
        if name.startswith("_") or len(name) < 3:
            continue
        stem = name[:-1] if name.endswith("s") and not name.endswith(("ss", "us", "is")) else name
        term = r"\b" + re.escape(stem).replace("_", r"[_ ]") + r"s?\b"
        matches = [unit for unit in request_evidence(request).units if re.search(term, unit, re.I)]
        # An exclusion on some records still requires reading the collection.
        # Drop the binding only when the parameter itself is the excluded object.
        excluded = (
            r"\b(?:ignor\w*|remove|disregard|without using|(?:never|don't|do not) "
            r"(?:use|read|access))\s+(?:(?:the|all|any|parameter|argument)\s+)*" + term
            + r"(?!\s+(?:where|when|if|with|that|whose|which)\b)"
            + r"|\b(?:unused|deprecated)\s+" + term
            + r"|" + term + r"\s+(?:(?:is|are)\s+)?(?:unused|deprecated|no longer used|for compatibility)\b"
        )
        if not matches or any(re.search(excluded, unit, re.I) for unit in matches):
            continue
        # A prohibition on mutation alone does not demand a read.
        active = [s for s in matches if not re.match(
            r"^(?:leave|keep|preserve|do not|don't|never)\b", s, re.I)]
        if active:
            result[name] = active[0]
    for name, shape in record_inputs(fn, request).items():
        result.setdefault(name, shape["source"])
    return result


def role_choices(fn):
    """Finite reference vocabulary from the signature, independent of example data."""
    kinds = {}
    for arg in fn.args.posonlyargs + fn.args.args:
        hint = arg.annotation.value if isinstance(arg.annotation, ast.Subscript) else arg.annotation
        if isinstance(hint, ast.Name):
            kinds[arg.arg] = hint.id
    maps = [name for name, kind in kinds.items() if kind == "dict"]
    choices = {}
    for name, kind in kinds.items():
        if kind in {"set", "list", "tuple"} and maps:
            choices[name] = [f"{other} {role}" for other in maps for role in ("keys", "values")]
            choices[name] += ["independent data", "other or unknown"]
        elif kind == "dict" and len(maps) > 1:
            choices[name] = ["record with fields", "items keyed by identifier",
                             "reference lookup", "other or unknown"]
        elif kind in {"int", "float"}:
            choices[name] = ["number of entries", "amount per entry", "aggregate amount",
                             "index or identifier", "other or unknown"]
    return choices


def output_relations(fn, request):
    """Offer independent measures of a mapping. No solution or example values."""
    result = fn.returns.value if isinstance(fn.returns, ast.Subscript) else fn.returns
    if not isinstance(result, ast.Name) or result.id != "dict":
        return {}
    args = fn.args.posonlyargs + fn.args.args
    numeric = [a.arg for a in args if isinstance(a.annotation, ast.Name)
               and a.annotation.id in ("int", "float")]
    # A record or lookup table is not necessarily a numeric measure.
    maps = [a.arg for a in args if isinstance(a.annotation, ast.Name) and a.annotation.id == "dict"]
    constants = list(dict.fromkeys(["0", "1", *re.findall(r"(?<![\w.-])\d+(?:\.\d+)?\b", request)]))
    relations = {}
    # Keep the direction of each parameter constraint independent of the
    # aggregate target. A result can have several simultaneous bounds.
    for name in numeric:
        relations[f"bound by {name}"] = ["unspecified", "upper bound", "lower bound", "exact"]
    measures = ["len({})"]
    if numeric:
        measures.append("sum({}.values())")
    for measure in measures:
        bounds = constants + [measure.format(m) for m in maps]
        relations[measure.format("result")] = ["unspecified"] + [
            f"{op} {bound}" for bound in bounds for op in ("==", "<=", ">=")]
    if maps and numeric:
        relations["ranking"] = ["unspecified", "input order", "key ascending", "key descending",
                                "value ascending", "value descending"]
        relations["ties"] = ["unspecified", "input order", "key ascending", "key descending"]
        relations["distribution"] = ["unspecified", "unchanged", "equal", "proportional", "other"]
    return relations


def dimensional_context(fn, roles, relations=None, *, preserved=None):
    """Lower selected argument relationships to reusable expressions with explicit units."""
    signature = {a.arg: a.annotation for a in fn.args.posonlyargs + fn.args.args}
    facts = []
    for name, role in roles.items():
        if role == "number of entries":
            facts.append(f"{name} measures cardinality. Compare to len(collection). "
                         f"{name} - len(subset) is a count, usable for a slice.")
        elif role == "aggregate amount":
            facts.append(f"{name} measures a total. Compare to a sum in the same units.")
        elif role in {"record with fields", "items keyed by identifier", "reference lookup"}:
            facts.append(f"{name} is a {role}.")
        elif role in {"amount per entry", "index or identifier"}:
            facts.append(f"{name} measures {role}.")
        else:
            source, _, location = role.partition(" ")
            if source in signature and location in ("keys", "values"):
                member = "key" if location == "keys" else "value"
                facts.append(f"For key, value in {source}.items(), membership is {member} in {name}.")
    relations = relations or {}
    for prop in ("ranking", "ties"):
        if relations.get(prop) not in (None, "unspecified"):
            facts.append(f"{prop}: {relations[prop]}.")
    # Both cardinality and sum are additive over disjoint sets. Derive the
    # residual for each from its own original unit, never from another bound.
    for name, role in roles.items():
        bound = relations.get(f"bound by {name}")
        op = {"upper bound": "<=", "lower bound": ">=", "exact": "=="}.get(bound)
        if op and role == "number of entries":
            facts.append(f"len(result) {op} {name}. A count is never a value multiplier.")
            if preserved is not False:
                facts.append(f"remaining_count = {name} - len(unchanged_entries). Count only retained entries.")
        elif op and role == "aggregate amount":
            facts.append(f"sum(result.values()) {op} {name}.")
            if preserved is not False:
                facts.append(f"remaining_amount = {name} - sum(unchanged_entries.values()).")
    for measure in ("len(result)", "sum(result.values())"):
        relation = relations.get(measure)
        if not relation or relation == "unspecified":
            continue
        facts.append(f"Successful output: {measure} {relation}.")
        op, bound = relation.split()
        if op == "==" and measure == "sum(result.values())":
            if preserved is not False:
                facts.append(f"remaining_amount = {bound} - sum(unchanged_entries.values()).")
            mode = relations.get("distribution")
            if mode == "proportional":
                facts.append("For proportional distribution among selected entries only: "
                             "factor = remaining_amount / sum(selected.values()), output = value * factor.")
            elif mode == "equal":
                facts.append("For equal distribution: output = remaining_amount / len(selected).")
    return facts


def unread(fn, required):
    """A docstring, signature, or comment is not a load of a parameter."""
    loads = _consumed(fn.body)
    if {"locals", "vars"} & loads:
        return []
    return [name for name in required if name not in loads]


def unexercised(fn, required, observations):
    """A collection that is always empty cannot check how its contents affect a result."""
    if not observations:
        return []
    values = [ast.literal_eval(row.arguments) for row in observations]
    return [arg.arg for index, arg in enumerate(fn.args.posonlyargs + fn.args.args)
            if arg.arg in required and all(index < len(args) and isinstance(
                args[index], (list, tuple, dict, set)) and not args[index] for args in values)]

def unknown_keys(parameters, statements, evidence):
    """A literal key absent from the request and source is an assumption, not a contract."""
    unknown = set()
    for statement in statements:
        try:
            tree = ast.parse(statement)
        except (ValueError, SyntaxError, RecursionError):
            continue
        for item in ast.walk(tree):
            if isinstance(item, ast.Subscript):
                receiver, key = item.value, item.slice
            elif (isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute)
                  and item.func.attr == "get" and item.args):
                receiver, key = item.func.value, item.args[0]
            else:
                continue
            if (isinstance(receiver, ast.Name) and receiver.id in parameters
                    and isinstance(key, ast.Constant) and isinstance(key.value, str)):
                literal = key.value
                if not re.search(r"(?<!\w)" + re.escape(literal) + r"(?!\w)", evidence, re.I):
                    unknown.add(ast.unparse(item))
    return sorted(unknown)


def record_dependencies(fn, request):
    """Extract simple record declarations only when later behavior cites the fields."""
    from ...prompt.request_evidence import request_evidence
    result = {}
    units = request_evidence(request).units
    for name, clause in bindings(fn, request).items():
        match = re.match(
            rf"^{re.escape(name)}\s+(?:records|items|rows|entries)\s+(?:have|contain|include)\s+"
            r"([a-z_]\w*(?:,\s*[a-z_]\w*)*,?\s+and\s+[a-z_]\w*)\b", clause, re.I)
        if not match:
            continue
        rest = " ".join(s for s in units if s != clause and not re.match(
            r"^\w+ (?:records|items|rows|entries) (?:have|contain|include) ", s, re.I))
        fields = re.split(r",?\s+and\s+|,\s*", match[1], flags=re.I)
        used = [key for key in fields if re.search(rf"\b{re.escape(key)}s?\b", rest, re.I)
                or re.search(rf"\b{re.escape(key)}s?\b", clause[match.end():], re.I)]
        if used:
            result[name] = used
    return result


def example_shapes(fn, request, previous, types):
    """Infer only scalar wire types from earlier calls. Return no sample values."""
    roles = record_dependencies(fn, request)
    kinds = {}
    params = fn.args.posonlyargs + fn.args.args
    for example in previous:
        sample = {}
        try:
            call = ast.parse(example["example"], mode="eval").body
            values = {arg.arg: item for arg, item in zip(params, call.args)}
            values.update({k.arg: k.value for k in call.keywords})
            for name in roles:
                for record in ast.literal_eval(values[name]):
                    for key, value in record.items():
                        sample.setdefault(key, set()).add(types.get(type(value).__name__))
        except (KeyError, TypeError, ValueError, AttributeError, SyntaxError):
            continue
        # This schema guides one fresh example only. Reuse a coherent set of
        # scalar types from one call even if another uses a different encoding.
        if all(len(sample.get(k, ())) == 1 and None not in sample[k]
               for keys in roles.values() for k in keys):
            kinds = sample
            break
        for key, observed in sample.items():
            kinds.setdefault(key, set()).update(observed)
    result = {}
    for name, keys in roles.items():
        if all(len(kinds.get(key, ())) == 1 and None not in kinds[key] for key in keys):
            result[name] = {key: {"type": next(iter(kinds[key]))} for key in keys}
    return result


def missing_fields(fn, dependencies):
    """A literal field absent throughout a direct-key implementation needs review."""
    if not dependencies:
        return []
    keys = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Subscript):
            k = n.slice
        elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and n.func.attr == "get" and n.args):
            k = n.args[0]
        else:
            continue
        if isinstance(k, ast.Constant) and isinstance(k.value, str):
            keys.add(k.value)
    if not keys:
        return []
    return [f"{name}.{key}" for name, fields in dependencies.items() for key in fields if key not in keys]



def dropped_initializers(code, fn):
    """Flag working variables dropped between a setup draft and its consumer."""
    if not code:
        return []
    setup = ast.parse(code)
    assigned = [n.targets[0].id for n in setup.body if isinstance(n, ast.Assign)
                and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)]
    # Check only the handoff, not every assignment within a loop or a helper.
    prefix = [ast.dump(s) for s in setup.body]
    body = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
    if [ast.dump(s) for s in body[:len(prefix)]] != prefix:
        return assigned
    used = {node.id for s in body[len(prefix):] for node in ast.walk(s)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    return [name for name in assigned if name not in used]


def field_evidence(units, key):
    """Prefer constraints involving this field to schema, context and output prose."""
    from ...prompt.request_evidence import return_requirement
    token = re.escape(key)
    mentions = [unit for unit in units if re.search(rf"\b{token}s?\b", unit, re.I)
                and not return_requirement(unit)]
    exact = [s for s in mentions if re.search(rf"\b{token}\b", s, re.I)]
    # A declaration can also state effects, e.g. "records have ... and
    # contribute to each owner's budget". Keep the operative relationship.
    relationships = [s for s in exact if re.search(
        rf"\b{token}['’]s\s+\w+|\bper[ -]{token}\b|\bby\s+{token}\b", s, re.I)]
    if relationships:
        return relationships
    active = [s for s in exact if not re.match(
        r"^\w+ (?:records|items|rows|entries) (?:have|contain|include) ", s, re.I)]
    constraints = [s for s in active if re.search(
        r"\b(?:don't|never|do not|without|only|must|maximum|minimum|limit|at most|at least|"
        r"per|unique|every|each|exactly|cap|threshold|count|total|sum|once)\b", s, re.I)]
    return constraints or active or exact or mentions


def traversal(fn, request):
    """Resolve an unambiguous explicit single-key ordering to a stable Python expression."""
    matches = []
    for name, fields in record_dependencies(fn, request).items():
        for key in fields:
            pattern = rf"\b(ascending|descending)\s+(?:order\s+)?(?:by\s+)?{re.escape(key)}\b"
            for match in re.finditer(pattern, request, re.I):
                reverse = ", reverse=True" if match[1].lower() == "descending" else ""
                matches.append(f"sorted({name}, key=lambda row: row[{key!r}]{reverse})")
    if len(matches) == 1 and not re.search(r"\b(?:then by|secondary|break ties by|tie.breaker)\b", request, re.I):
        return matches[0]
    return ""


INDEX_KINDS = ("membership", "frequency", "sum", "values", "none")


def related_records(fn, request):
    inputs = bindings(fn, request)
    return {name: fields for name, fields in record_dependencies(fn, request).items()
            if list(inputs.values()).count(inputs[name]) > 1}


def index_setup(fn, name, fields, choices):
    """Compile model-selected reductions to a single read-only pass over one input."""
    params = {a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs}
    if (name not in params or not isinstance(choices, dict) or choices.keys() != set(fields)
            or any(op not in INDEX_KINDS for op in choices.values())):
        raise ValueError("Invalid index selection")
    initial, updates = [], []
    item = "record"
    while item in params:
        item = "_" + item
    for key in fields:
        op = choices[key]
        if op == "none":
            continue
        prefix = {"membership": "seen", "frequency": "count", "sum": "sum", "values": "values"}[op]
        target = f"{prefix}_{key}"
        if not target.isidentifier() or target in params:
            raise ValueError("Invalid index variable")
        value = f"{item}[{key!r}]"
        start, step = {
            "membership": ("set()", f"{target}.add({value})"),
            "frequency": ("{}", f"{target}[{value}] = {target}.get({value}, 0) + 1"),
            "sum": ("0", f"{target} += {value}"),
            "values": ("[]", f"{target}.append({value})"),
        }[op]
        initial.append(f"{target} = {start}")
        updates.append(f"    {step}")
    return "\n".join([*initial, f"for {item} in {name}:", *updates]) if updates else ""


def complete_body(fn, setup, reply):
    """Preserve the approved declaration and model-designed preparation in a continuation."""
    fragment = re.sub(r"^\s*```(?:py|python)?\s*\n|\n```\s*$", "", reply)
    fragment = textwrap.dedent(fragment).strip()
    if fragment.startswith(("def ", "async def ")):
        return fragment
    declaration = ast.unparse(fn).split("\n", 1)[0]
    doc = ast.get_docstring(fn)
    body = (repr(doc) + "\n" if doc else "") + setup + "\n" + fragment
    return declaration + "\n" + textwrap.indent(body, "    ")


def ground_lookup_defaults(fn, request, plan, infer):
    """Resolve eager reads from the same mapping before they become unconditional errors.

    Keep supported expressions and explicit sentinel keys as supplied. Only a
    parameter explicitly chosen as the fallback may replace an invented key.
    """
    from ...prompt.planning_window_service import choose_fields
    args = fn.args.posonlyargs+fn.args.args
    maps = {a.arg for a in args if isinstance(a.annotation,ast.Name) and a.annotation.id=="dict"}
    alternatives = [a.arg for a in args if isinstance(a.annotation,ast.Name)
                    and a.annotation.id in ("int","str","float","bool")]
    if not maps or not alternatives:
        return plan
    revisions, needs = {}, {}
    for field, expression in plan["reject_if"].items():
        body = ast.parse(expression,mode="eval")
        for node in ast.walk(body):
            if (not isinstance(node,ast.Call) or not isinstance(node.func,ast.Attribute)
                    or node.func.attr!="get" or len(node.args)!=2 or node.keywords
                    or not isinstance(node.func.value,ast.Name) or node.func.value.id not in maps):
                continue
            default = node.args[1]
            if (isinstance(default,ast.Subscript) and isinstance(default.value,ast.Name)
                    and default.value.id==node.func.value.id and isinstance(default.slice,ast.Constant)
                    and isinstance(default.slice.value,str)
                    and default.slice.value and default.slice.value not in request):
                key = ast.unparse(default)
                needs.setdefault(key,[]).append((node,field))
                revisions[field] = body
    if not needs:
        return plan
    decisions = choose_fields(infer,"A mapping lookup evaluates its fallback before checking the key. "
        "The proposed fallback indexes a key not supplied in the brief. Select the original scalar "
        "parameter specifying the missing-entry policy, or unresolved if none is established.",
        {"request":request,"parameters":ast.unparse(fn.args),"lookups":plan["reject_if"]},
        dict.fromkeys(needs, [*alternatives,"unresolved"]))
    if "unresolved" in decisions.values():
        raise ValueError("Cannot ground lookup fallback")
    for key, nodes in needs.items():
        for node,_ in nodes:
            node.args[1] = ast.Name(id=decisions[key],ctx=ast.Load())
    return dict(plan,reject_if={**plan["reject_if"],**{k:ast.unparse(v) for k,v in revisions.items()}})


def stream_schema(keys):
    text = {"type": "string", "minLength": 1}
    fields = {"stop_if": text, "reject_if": {
        "type": "object", "additionalProperties": False,
        "required": keys, "properties": dict.fromkeys(keys, text)},
        "update_indexes": {"type": "boolean"}, "emit": text}
    return {"type": "object", "additionalProperties": False, "required": list(fields),
            "properties": fields}


def missing_dependencies(fn, request, expression):
    """Detect a scalar decision that lost a linked source of state."""
    inputs = bindings(fn, request)
    loaded = {n.id for n in ast.walk(ast.parse(expression, mode="eval"))
              if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    return {name: clause for name, clause in inputs.items()
            if name not in loaded and any(inputs.get(other) == clause for other in loaded)
            and name in related_records(fn, request)}


def compose_comparison(previous, dependencies, parts):
    """Keep the two sides of a comparison and apply model-selected reductions."""
    node = ast.parse(previous.strip(), mode="eval").body
    if not isinstance(node, ast.Compare) or len(node.ops) != 1:
        raise ValueError("Not a simple comparison")
    base = ast.unparse(node.left)
    for name in dependencies:
        term = ast.parse(parts[name], mode="eval").body
        if name not in {n.id for n in ast.walk(term) if isinstance(n, ast.Name)}:
            raise ValueError("Unbound contribution")
        op = parts["combine_" + name]
        if op not in ("+", "-", "*", "/"):
            raise ValueError("Invalid operation")
        base = f"({base}) {op} ({ast.unparse(term)})"
    cmp = {"upper_bound": ">=", "lower_bound": "<=", "exact_match": "==",
           "above": ">", "below": "<", "different": "!="}[parts["boundary"]]
    return f"({base}) {cmp} ({ast.unparse(node.comparators[0])})"


def conflicting_stop(data):
    def tree(expr):
        return ast.dump(ast.parse(expr.strip(), mode="eval").body)
    stop = tree(data["stop_if"])
    return stop != tree("False") and any(tree(item) == stop for item in data["reject_if"].values())


def stream_body(data, keys, setup):
    """Assemble the model's filter/map expressions. Reuse state updates only by request."""
    if (not isinstance(data, dict) or set(data) != set(stream_schema(keys)["required"])
            or not isinstance(data["reject_if"], dict) or set(data["reject_if"]) != set(keys)
            or not isinstance(data["update_indexes"], bool)):
        raise ValueError("Incomplete stream plan")

    def expression(text):
        if not isinstance(text, str) or len(text) > 500:
            raise ValueError("Missing expression")
        return ast.unparse(ast.parse(text.strip(), mode="eval").body)

    lines = ["result = []", "for record in ordered:"]
    for condition, action in [(data["stop_if"], "break"), *(
            (data["reject_if"][key], "continue") for key in keys)]:
        value = expression(condition)
        if value != "False":
            lines.extend((f"    if {value}:", f"        {action}"))
    lines.append("    result.append(" + expression(data["emit"]) + ")")
    if data["update_indexes"]:
        loop, = [node for node in ast.parse(setup).body if isinstance(node, ast.For)]
        if not isinstance(loop.target, ast.Name) or loop.target.id != "record":
            raise ValueError("Ambiguous loop binding")
        lines.extend("    " + ast.unparse(s) for s in loop.body)
    lines.append("return result")
    return "\n".join(lines)

