"""Build independent map projections before publishing a new mapping."""
import ast
import json


def _ordered_fold(fn, context, choose):
    """Bind order, inclusion and contribution independently using the same named row."""
    from ...prompt.planning_window_service import choose_fields
    args = fn.args.posonlyargs+fn.args.args
    columns = context["tuple indices"]
    maps = [a.arg for a in args if isinstance(a.annotation,ast.Name) and a.annotation.id=="dict"]
    if len(columns)!=1 or len(maps)!=1 or not isinstance(fn.returns,ast.Name) or fn.returns.id!="dict":
        return
    source, fields = next(iter(columns.items()))
    names = [a.arg for a in args]
    if set(names)&{"_state","_row","sorted"}:
        return
    others = [k for k in names if k not in (maps[0],source)]
    order = choose_fields(choose,
        "Choose only if a left fold represents all outer operations. Each eligible tuple contributes "
        "one dictionary column to the current accumulator, which starts as a copy of the input map. "
        "Specify the primary sort independently of tie breakers.",context,
        {"operation":["fold","other"],"contribution":[*fields.values()],
         "primary order":[*fields.values(),"arrival"],"direction":["ascending","descending"]})
    if order["operation"]=="other":
        return
    def ref(field):
        return "_row["+str(next(k for k,v in fields.items() if v == field))+"]"
    arg = ref(order["contribution"])
    # Use a single namespace for predicates and projections. Never ask a model
    # to translate a previously identified field to an integer offset.
    import re
    request_text = context["specification"]
    literals = sorted({match[2] for match in re.finditer(
        r"""(?<!\w)(['"])([^'"\\\n]{1,32})\1(?!\w)""",request_text)})
    reads = {field:ref(field) for field in fields.values() if field != order["contribution"]}
    if not reads or len(others)>1:
        return
    eligibility = {} if others else {"all":"True"}
    ties = {"stable":None}
    for field, access in reads.items():
        label = f"record.{field}"
        if field!=order["primary order"]:
            ties[label] = access
        if others:
            value = others[0]
            for cmp in ("==","!="):
                eligibility[f"{label} {cmp} input.{value}"] = f"{access} {cmp} {value}"
        for literal in literals:
            if others:
                eligibility[f"{label} matches input.{value} or {literal!r}"] = (
                    f"{access} == {value} or {access} == {literal!r}")
            else:
                eligibility[f"{label} == {literal!r}"] = f"{access} == {literal!r}"
            ties[f"{label} equals {literal!r} first"] = f"{access} != {literal!r}"
            ties[f"{label} equals {literal!r} last"] = f"{access} == {literal!r}"
    from ...prompt.request_evidence import tie_precedence
    if precedence := tie_precedence(request_text):
        phrase, direction = precedence
        ties = {k:v for k,v in ties.items() if k.endswith(" "+direction)}
        if not ties:
            return
        context["required caller ordering"] = [phrase]
    choices = choose_fields(choose, "Read the eligibility and tie breaking clause. Keep any special "
        "values named alongside parameter matches. Select stable ONLY with no explicit precedence "
        "between equals. Choose other if requirements cannot be implemented.",
        {"task":request_text,"eligibility parameters":others,"cited constants":literals,
         "primary already bound":order["primary order"],"ordering":context["required caller ordering"]},
        {"include":[*eligibility,"other"],"tie":[*ties,"other"]})
    if "other" in choices.values():
        return
    include = eligibility[choices["include"]]
    tie = ties[choices["tie"]]
    start = source
    if order["primary order"]!="arrival":
        key = ref(order["primary order"])
        if order["direction"]=="descending":
            key = "-"+key
        if tie is not None:
            key = f"({key}, {tie})"
        start = f"sorted({source}, key=lambda _row: {key})"
    return (f"_state = deepcopy({maps[0]})\nfor _row in {start}:\n"
            f"    if {include}:\n"
            f"        _state = transform_tree(_state, {arg})\nreturn _state")


def compose(fn, request, write):
    """Ask for one pure transformation and its consumer separately, sharing only the interface."""
    import textwrap
    from .tuple_contracts import _fragment, nested_mapping, row_shapes
    from .input_coverage import complete_body
    from ...prompt.planning_window_service import choose_fields
    if not nested_mapping(fn,request):
        return
    if any(a.arg in {"transform_tree","deepcopy"} for a in fn.args.posonlyargs+fn.args.args):
        return
    context = {"specification":request,"signature":ast.unparse(fn).splitlines()[0],
               "tuple indices":{k:dict(enumerate(v)) for k,v in row_shapes(fn,request).items()}}
    def choose(system, packet, schema):
        return json.loads(write(packet,system,schema))
    try:
        choice = choose_fields(choose, "Select an independent pure operation that can be factored out "
            "and called by the outer function. Each invocation returns a fresh dictionary. Choose "
            "other if inapplicable.", context,
            {"helper":["transform one dictionary","combine two dictionaries","other"]})
        if choice["helper"]=="other":
            return
        arguments = "prior" if choice["helper"]=="transform one dictionary" else "prior, incoming"
        helper = f"def transform_tree({arguments}):"
        body = _fragment(write(json.dumps(dict(context,helper=helper)),
            "Write just this helper def as Python. Implement only the per-dictionary transformation. "
            "Parameters are dictionaries. Start with result = deepcopy(prior) if preserving entries. "
            "deepcopy already imported. Never mutate a parameter. Loop with .items(). Handle missing "
            "keys and type changes at EVERY depth. Test the new value's type and exceptional cases "
            "before key existence. Recursively process incoming subtrees even on insertion (normalize "
            "absent or incompatible prior branches to empty dicts). Use .pop(key,None) for removal. "
            "Use deepcopy(value) for replacements. Return a fresh dictionary. No imports."))
        body = body.removeprefix("from copy import deepcopy").strip()
        if not body.startswith("def "):
            body = helper+"\n"+textwrap.indent(body,"    ")
        node, = ast.parse(body).body
        if (not isinstance(node,ast.FunctionDef) or node.name!="transform_tree"
                or len(node.args.args)!=len(arguments.split(",")) or node.decorator_list):
            return
        if any(isinstance(n,(ast.Import,ast.ImportFrom,ast.FunctionDef)) and n is not node for n in ast.walk(node)):
            return
        for a in node.args.args:
            a.annotation = ast.Name(id="dict",ctx=ast.Load())
        node.returns = ast.Name(id="dict",ctx=ast.Load())
        setup = "from copy import deepcopy\n"+ast.unparse(node)
        from ...prompt.request_evidence import request_units
        import re
        context["required caller ordering"] = [u for u in request_units(request)
            if re.search(r"\b(?:order|ascending|descending|sort|first|last|priority)\b",u,re.I)]
        if len(node.args.args)==2:
            fold = _ordered_fold(fn,context,choose)
            if fold:
                return complete_body(fn,setup,fold)
        outer = _fragment(write(json.dumps(dict(context,available=helper,
            contract=choice["helper"]+" returning a fresh result, no side effects")),
            "Write only the outer caller statements, no imports or definitions. deepcopy and the "
            "given pure transformation helper are already defined. Do not rebind or ignore ANY "
            "parameter. Carry a private accumulator initialized with deepcopy of the initial input. "
            "Use a for loop, passing one dictionary at a time to the helper; assign each returned "
            "value back to the accumulator. No comprehensions. Respect input layout. Sort by direct "
            "tuple indices with Boolean comparisons to constants for tie breaks. If order specified "
            "begin with an assignment using sorted with a lambda key tuple in priority order. "
            "Apply all filters before changing state. Return the requested final value."))
        if outer.startswith(("def ","from ","import ")):
            return
        ast.parse(outer)
        return complete_body(fn,setup,outer)
    except (ValueError,TypeError,SyntaxError):
        return


def build(fn, request, contract, write, relations=None, probes=()):
    from .input_coverage import complete_body
    from jsonschema import Draft202012Validator
    args = fn.args.posonlyargs + fn.args.args
    names = [a.arg for a in args]
    if (not isinstance(fn.returns, ast.Name) or fn.returns.id != "dict" or len(args) < 2
            or any(not isinstance(a.annotation, ast.Name) or a.annotation.id != "dict" for a in args)
            or set(names).intersection({"original_key","original_value","output_key","output_value","result",
                                        "cursor","active","set","ValueError","KeyError"})):
        return None
    size = (relations or {}).get("len(result)")
    sources = [name for name in names if size == f"== len({name})"] or names
    selectors = {"key":"original_key", "value":"original_value"}
    for name in names:
        if sources == [name]:
            continue
        for part, ref in (("key","original_key"),("value","original_value")):
            selectors[f"lookup {part} in {name}, preserve if absent"] = f"{name}.get({ref}, {ref})"
            selectors[f"lookup {part} in {name}, null if absent"] = f"{name}.get({ref})"
    choices = {"source":[*sources, "unsupported"],
               "key_expression":[*[s for s in selectors if s == "key" or s.startswith("lookup key ")],"unsupported"],
               "value_expression":[*[s for s in selectors if s == "value" or s.startswith("lookup value ")],"unsupported"]}
    schema = {"type":"object","required":list(choices),
              "properties":{k:{"enum":v} for k,v in choices.items()},"additionalProperties":False}
    packet = {"request":request,"contract":contract,"cardinality":size,"expressions":selectors,
              "choices":choices}
    raw = write(json.dumps(packet),
        "Select the input whose entries form the output. Select how to derive each identifier "
        "and associated value separately from that original row. All input rows are projected "
        "once. Constraints are handled separately. Select unsupported if this cannot express "
        "the transformation.",schema)
    try:
        plan = json.loads(raw)
        if not Draft202012Validator(schema).is_valid(plan) or "unsupported" in plan.values():
            return None
        source = plan["source"]
        key = selectors[plan["key_expression"]]
        value = selectors[plan["value_expression"]]
        guards = constraints(request, names, source, write, plan, probes)
        return complete_body(fn, "", emit(source,key,value,guards))
    except (ValueError, TypeError, KeyError, SyntaxError, AttributeError):
        return None


def constraints(request, names, source, write, plan, probes):
    """Bind relations between finite key spaces independently of the projection."""
    from jsonschema import Draft202012Validator
    domains = list(names)
    rules = {"on_error":["ValueError","KeyError","no restrictions","unsupported"],
             "key_conflict":["reject","last wins","first wins"],
             "acyclic_links":["none",*domains]}
    for name in domains:
        rules[name + ".keys"] = ["unrestricted", "nonempty identifiers",
                                   *[f"subset of {n}" for n in domains if n != name]]
        rules[name + ".values"] = ["unrestricted", "nonempty values",
                                     *[f"keys of {n}" for n in domains],
                                     *[f"null or keys of {n}" for n in domains]]
    # A proposed precondition cannot exclude a known ordinary input. Only
    # discard contradictory options; no example data goes to the writer.
    if probes and isinstance(ast.literal_eval(probes[0]["expected"]), dict):
        call = ast.parse(probes[0]["example"], mode="eval").body
        if isinstance(call, ast.Call) and len(call.args) == len(names):
            values = dict(zip(names, map(ast.literal_eval,call.args)))
            if not all(isinstance(data,dict) for data in values.values()):
                raise ValueError("Expected native mapping samples")
            for name in names:
                for part, entries in [("keys",values[name].keys()), ("values",values[name].values())]:
                    key = name + "." + part
                    def compatible(rule):
                        if rule == "unrestricted":
                            return True
                        if rule.startswith("nonempty"):
                            return all(entries)
                        other = values[rule.split()[-1]]
                        return all((x is None and rule.startswith("null or")) or x in other for x in entries)
                    rules[key] = [rule for rule in rules[key] if compatible(rule)]
    schema = {"type":"object","properties":{k:{"enum":v} for k,v in rules.items()},
              "additionalProperties":False,"required":list(rules)}
    raw = write(json.dumps(dict(request=request, source=source, projection=plan, constraints=rules)),
        "Select only validity constraints required by the request. Each mapping consists of "
        "keys and values. Subset means every key must exist in the indicated mapping. "
        "Apply a key constraint only if that mapping's identifiers have an explicit precondition. "
        "New values need not already exist unless they represent references. An optional "
        "reference can be null. Acyclic links are followed from each key to its value. "
        "key_conflict describes duplicate keys during result assembly. Select unsupported "
        "for rules outside the vocabulary. Leave unrelated domains unrestricted.",schema)
    selected = json.loads(raw)
    if not Draft202012Validator(schema).is_valid(selected) or selected["on_error"] == "unsupported":
        raise ValueError("Unknown mapping constraints")
    return selected


def emit(source, key, value, constraints):
    error = constraints["on_error"]
    loop = [f"for original_key, original_value in {source}.items():",
            "    output_key = " + key, "    output_value = " + value]
    before, after = [], []
    for rule, kind in constraints.items():
        if "." not in rule or kind == "unrestricted":
            continue
        name, part = rule.split(".")
        domain = kind.split()[-1]
        entry = "original_key" if part == "keys" else "original_value"
        if kind.startswith("nonempty"):
            test = "not " + entry
        else:
            test = entry + " not in " + domain
            if kind.startswith("null or"):
                test = entry + " is not None and " + test
        output = after if name == "result" or domain == "result" else before
        output.extend([f"for original_key, original_value in {name}.items():",
                       f"    if {test}:", f"        raise {error}()"])
    domain = constraints["acyclic_links"]
    if domain != "none":
        output = after if domain == "result" else before
        output.extend([f"for original_key in {domain}:", "    active = set()",
                       "    cursor = original_key",
                       f"    while cursor is not None and cursor in {domain}:",
                       "        if cursor in active:", f"            raise {error}()",
                       "        active.add(cursor)", f"        cursor = {domain}[cursor]"])
    conflict = constraints["key_conflict"]
    if conflict != "last wins":
        action = "continue" if conflict == "first wins" else f"raise {error}()"
        loop.extend(["    if output_key in result:","        " + action])
    if error == "no restrictions" and (before or after or conflict == "reject"):
        raise ValueError("Missing failure policy")
    return "\n".join([*before, "result = {}", *loop, "    result[output_key] = output_value",
                      *after, "return result"])
