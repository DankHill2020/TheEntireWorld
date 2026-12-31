"""Source-declared tuple layouts for independent probes and implementation guidance."""
import ast
import re


def parallel_streams(fn,request):
    """Bare primitive streams described together share an element kind, not a traversal order."""
    if not fn or fn.args.kwonlyargs or fn.args.vararg or fn.args.kwarg or fn.args.defaults:
        return {}
    args = fn.args.posonlyargs+fn.args.args
    if any(not isinstance(a.annotation,ast.Name) or a.annotation.id not in
            ("int","list","float","bool","str") for a in args):
        return {}
    lists = [a.arg for a in args if a.annotation.id=="list"]
    if len(lists)<2 or layouts(fn,request):
        return {}
    from ...prompt.request_evidence import mask_literals
    m = re.search(r"\blists of (?:unsorted |ordered |sorted )?(\w+)\b",mask_literals(request),re.I)
    if not m:
        return {}
    kind = {"number":"number","timestamp":"number","float":"number","integer":"integer",
            "string":"string","name":"string","word":"string"}.get(m[1].lower().removesuffix("s"))
    return dict.fromkeys(lists,kind) if kind else {}


def scalar_stream(fn,request):
    from ...prompt.request_evidence import scalar_sequence
    if not fn or fn.args.kwonlyargs or fn.args.defaults or fn.args.vararg or fn.args.kwarg:
        return
    args = fn.args.posonlyargs+fn.args.args
    if any(not isinstance(a.annotation,ast.Name) or a.annotation.id not in
           ("str","list","int","float","bool") for a in args):
        return
    streams = [a.arg for a in args if a.annotation.id=="list"]
    if len(streams)!=1 or layouts(fn,request):
        return
    if kind:=scalar_sequence(request,streams[0]):
        return {streams[0]:kind}


def text_inputs(fn):
    if not fn or not isinstance(fn.returns,ast.Name) or fn.returns.id!="str":
        return False
    args = fn.args
    if args.kwonlyargs or args.kwarg or args.vararg or args.defaults:
        return False
    params = args.posonlyargs+args.args
    return (all(isinstance(a.annotation,ast.Name) for a in params)
            and {a.annotation.id for a in params} == {"str","dict"})


def nested_mapping(fn, request):
    """Scalar entry arrays cannot carry heterogeneous branches."""
    from ...prompt.request_evidence import mask_literals
    return (fn and any(isinstance(a.annotation,ast.Name) and a.annotation.id=="dict"
                       for a in fn.args.posonlyargs+fn.args.args) and
            re.search(r"\bnested (?:dict(?:s|ionary|ionaries)?|maps?|objects?|mappings?)\b",
                      mask_literals(request),re.I))


def bind_literals(fn, request, values):
    """Restore input types from declared positional columns, never from a prediction."""
    import json
    shapes = row_shapes(fn,request)
    result = {}
    for a in fn.args.posonlyargs+fn.args.args:
        raw = values.get(a.arg)
        if not isinstance(raw,str) or len(raw)>300:
            raise ValueError("Expected a short literal")
        if isinstance(a.annotation,ast.Name) and a.annotation.id=="str" and not raw.startswith(("'",'"')):
            data = raw
        else:
            try:
                data = ast.literal_eval(raw)
            except (ValueError,SyntaxError):
                data = json.loads(raw)
        if columns := shapes.get(a.arg):
            if type(data) != list:
                raise ValueError("Expected positional records")
            rows = []
            for row in data:
                if type(row)==dict and set(row)==set(columns):
                    row = tuple(row[c] for c in columns)
                if type(row) not in (tuple,list) or len(row)!=len(columns):
                    raise ValueError("Incorrect positional record")
                rows.append(tuple(row))
            data = rows
        result[a.arg] = repr(data)
    if set(result)!=set(values):
        raise ValueError("Unexpected literal parameter")
    return result


def row_shapes(fn, request):
    """Extract named positional columns without implying sorting or iteration order."""
    from ...prompt.request_evidence import mask_literals
    text = mask_literals(request)
    shapes = {}
    params = fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs
    streams = [a for a in params if isinstance(a.annotation, ast.Name) and a.annotation.id == "list"]
    for arg in fn.args.posonlyargs + fn.args.args:
        hint = arg.annotation.value if isinstance(arg.annotation, ast.Subscript) else arg.annotation
        if not isinstance(hint, ast.Name) or hint.id != "list":
            continue
        name = re.escape(arg.arg).replace("_", "[_ ]")
        prefix = (rf"\b{name}\s+(?:are|contains?|consists? of|is a list of|"
                  r"(?:arrive|come|appear|are (?:provided|given|encoded|sent|represented)) as)\s+")
        if name.endswith("s") and not name.endswith(("ss","us","is")):
            prefix = rf"(?:{prefix}|\b(?:a|an|each|every)\s+{name[:-1]}\s+(?:is|contains)\s+)"
        groups = {tuple(v.strip() for v in m[1].split(",")) for m in re.finditer(
            prefix + r"\(\s*(\w+(?:\s*,\s*\w+)+)\s*\)", text, re.I)}
        # A record layout can precede the collection name as well as follow it.
        groups.update(tuple(v.strip() for v in m[1].split(",")) for m in re.finditer(
            rf"(?<!\w)\(\s*([a-z_]\w*(?:\s*,\s*[a-z_]\w*)+)\s*\)\s+{name}\b", text, re.I))
        if streams == [arg]:
            # A single collection can be described by its contents without
            # repeating its variable name. Never infer rows from an output.
            from ...prompt.request_evidence import request_units
            for unit in request_units(request):
                masked = mask_literals(unit)
                # A single input stream can be named by its element noun.
                # Require the layout to be explicitly introduced as input.
                for spec in re.finditer(r"\b(?:for|given|using|accepting)\s+\(\s*"
                        r"([a-z_]\w*(?:\s*,\s*[a-z_]\w*)+)\s*\)\s+[a-z_]\w*s\b", masked, re.I):
                    if not re.search(r"\b(?:return|output|emit)\b",masked[:spec.start()],re.I):
                        groups.add(tuple(s.strip() for s in spec[1].split(",")))
                declared = re.match(
                    r"^\s*(?:the\s+)?inputs?\s+(?:are|is|contain|contains|consist(?:s)? of)\s+"
                    r"(?:(?:un)?sorted|(?:un)?ordered|positional|incoming)?\s*"
                    r"\(\s*([a-z_]\w*(?:\s*,\s*[a-z_]\w*)+)\s*\)", masked, re.I)
                if declared:
                    groups.add(tuple(s.strip() for s in declared[1].split(",")))
                implicit = re.match(
                    r"^\s*(?:(?:each|every|an?)\s+(?:input\s+)?(?:record|row|entry|item|tuple)\s+"
                    r"(?:is|contains|has|consists of)|(?:input\s+)?(?:records|rows|entries|items|tuples)\s+"
                    r"(?:are|contain|have|consist of))\s+\(\s*([a-z_]\w*(?:\s*,\s*[a-z_]\w*)+)\s*\)",
                    masked, re.I)
                if implicit:
                    groups.add(tuple(s.strip() for s in implicit[1].split(",")))
                for match in re.finditer(
                        r"\b(?:represented by|encoded as|consisting of|given as|composed of|containing)\s+"
                        r"(?:(?:unordered|ordered|sorted|unsorted|named)\s+)?"
                        r"\(\s*([a-z_]\w*(?:\s*,\s*[a-z_]\w*)+)\s*\)\s+"
                        r"(?:tuples|pairs|triples|records|entries|rows)\b", masked,re.I):
                    if not re.search(r"\b(?:output|emit|return|returns|result|instead of|not)\b",
                                     masked[:match.start()],re.I):
                        groups.add(tuple(s.strip() for s in match[1].split(",")))
        if len(groups) != 1:
            continue
        fields, = groups
        if len(set(fields)) == len(fields) and all(s.isidentifier() for s in fields):
            shapes[arg.arg] = fields
    return shapes


def nested_sequence(fn, request):
    """Resolve one nested collection independently of scalar control parameters."""
    from ...prompt.request_evidence import mask_literals, request_units
    if not isinstance(fn,ast.FunctionDef):
        return {}
    args = fn.args.posonlyargs+fn.args.args
    if (fn.args.defaults or fn.args.kwonlyargs or fn.args.vararg or fn.args.kwarg
            or any(not isinstance(a.annotation,ast.Name) or a.annotation.id not in
                   ("int","str","float","list","bool") for a in args)):
        return {}
    streams = [a.arg for a in args if a.annotation.id == "list"]
    if len(streams)!=1 or row_shapes(fn,request):
        return {}
    name, = streams
    subject = re.escape(name.removesuffix("s"))
    kinds = set()
    for unit in request_units(request):
        text = mask_literals(unit).lower()
        # Bind the hierarchy first. Domain nouns need not be type names.
        # Only infer scalar text from a text operation on the sole stream.
        match = re.search(rf"\b(?:(?:each|every)\s+(?:{subject}|element|item|row|record)\s+"
                          r"(?:is|contains)\s+(?:an?\s+)?(?:list|array|sequence)|"
                          r"matrix|grid|rows|(?:list|array) of (?:lists|arrays))\s+of\s+"
                          r"(zeros? and ones?|0s? and 1s?|binary digits|\w+)\b",text)
        if not match or re.search(r"\b(?:emit|return|output|generate|produce|instead of)\b",text[:match.start()]):
            continue
        term = match[1].removesuffix("s")
        if term in {"bit", "binary digit"} or " and " in term:
            kinds.add("binary")
        elif term in {"integer","number","float","boolean","string","word","name","value"}:
            kinds.add({"float":"number","word":"string","name":"string","value":"mixed"}.get(term,term))
        elif (len(args)==1 and not re.search(r"\b(?:properties|attributes|fields?|objects?|"
                                              r"tuples?|records? with)\b",text)
              and re.search(r"\b(?:case[- ]?insensitive(?:ly)?|case[- ]?fold(?:ing)?|"
                            r"lowercase|uppercase|trim(?:ming)? whitespace)\b",mask_literals(request),re.I)):
            kinds.add("string")
    if len(kinds)!=1:
        return {}
    kind = kinds.pop()
    item = ({"enum":[0,1]} if kind=="binary" else {"type":kind} if kind!="mixed" else
            {"anyOf":[{"type":k} for k in ("string","number","boolean","null")]})
    return {name:{"type":"array","description":"Ordered values",
                  "items":{"type":"array","items":item}}}


def coupled_inputs(functions, request):
    """Detect cross-input processing independently of punctuation or prompt size."""
    for fn in functions:
        if not isinstance(fn, ast.FunctionDef):
            continue
        params = fn.args.posonlyargs + fn.args.args
        hints = [a.annotation.value if isinstance(a.annotation, ast.Subscript)
                 else a.annotation for a in params]
        collections = sum(isinstance(h, ast.Name) and h.id in {"list","dict","tuple","set"}
                          for h in hints)
        if collections and row_shapes(fn, request) and output_columns(fn, request):
            return True
        if collections >= 2 and (row_shapes(fn, request) or len(params) > 2):
            return True
    return False


def linked_columns(fn, request):
    """Carry named scalar references into both initial and replacement examples."""
    scalars = {a.arg for a in fn.args.posonlyargs + fn.args.args
               if isinstance(a.annotation, ast.Name) and a.annotation.id in {"str","bool","int","float"}}
    return {k:v for k,v in row_shapes(fn,request).items()
            if any(_referenced_parameter(field) in scalars for field in v)}


def _referenced_parameter(column):
    return re.sub(r"^(?:expected|required|initial|previous|current|target)_", "", column)


def source_columns(fn):
    """Read positional item structure from unchanged parameter uses, never the old behavior."""
    candidates = {a.arg: set() for a in fn.args.posonlyargs + fn.args.args
                  if isinstance(a.annotation, ast.Name) and a.annotation.id == "list"}
    rebound = set()
    stack = list(fn.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.Lambda,ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)):
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx,(ast.Store,ast.Del)):
            rebound.add(node.id)
        if isinstance(node, (ast.For,ast.comprehension)) and isinstance(node.iter,ast.Name):
            if node.iter.id in candidates:
                target = node.target
                items = target.elts if isinstance(target,(ast.Tuple,ast.List)) else ()
                fields = tuple(n.id for n in items if isinstance(n,ast.Name))
                if len(set(fields)) != len(items) or len(fields) < 2:
                    rebound.add(node.iter.id)
                else:
                    candidates[node.iter.id].add(fields)
        stack.extend(ast.iter_child_nodes(node))
    return {name:next(iter(groups)) for name, groups in candidates.items()
            if name not in rebound and len(groups)==1}


def selected_column(fn):
    """The element of a returned comprehension is interface evidence, not its filter."""
    if not isinstance(fn, ast.FunctionDef) or not fn.body or not isinstance(fn.body[-1],ast.Return):
        return None
    comp = fn.body[-1].value
    if not (isinstance(comp,ast.ListComp) and len(comp.generators) == 1
            and isinstance(comp.elt, ast.Name) and isinstance(comp.generators[0].iter,ast.Name)):
        return None
    stream = comp.generators[0].iter.id
    columns = source_columns(fn).get(stream, ())
    if comp.elt.id in columns:
        return {"collection":stream, "result_item":comp.elt.id, "columns":columns}
    return None


def nested_columns(fn, request):
    return {k:v for k,v in row_shapes(fn,request).items()
            if any(field.lower().startswith("list_of_") for field in v)}


def sample_item_type(fn, request):
    """Prefer an explicit primitive type for examples, never constrain the real input."""
    from ...prompt.request_evidence import mask_literals
    if sum(field.lower().startswith("list_of_") for columns in nested_columns(fn,request).values()
           for field in columns) != 1:
        return None
    text = mask_literals(request)
    kinds = {kind for k,kind in [("str(?:ing)?","string"),("int(?:eger)?","integer"),
                                ("float|number","number"),("bool(?:ean)?","boolean")]
             if re.search(r"\b(?:" + k + r")s?\b",text,re.I)}
    return next(iter(kinds)) if len(kinds) == 1 else None


def iteration_context(fn, request):
    """Exhibit the hierarchy of a declared array without deciding what to compute."""
    import keyword
    nested = nested_columns(fn,request)
    lines = []
    for stream, fields in nested.items():
        if any(keyword.iskeyword(f) or f in {a.arg for a in fn.args.posonlyargs + fn.args.args}
               for f in fields):
            continue
        lines.append(f"for {', '.join(fields)} in {stream}:")
        for field in fields:
            if field.lower().startswith("list_of_"):
                lines.append(f"    for position, element in enumerate({field}):")
                lines.append("        ...")
    if not lines:
        return ""
    return ("Declared data traversal (position is local to the nested sequence):\n"
            + "\n".join(lines))


def layouts(fn, request):
    """Accept only unambiguous declarations bound to a list parameter."""
    shapes = row_shapes(fn, request)
    result = {}
    for arg in fn.args.posonlyargs + fn.args.args:
        ann = arg.annotation
        if isinstance(ann, ast.Subscript):
            ann = ann.value
        if not isinstance(ann, ast.Name) or ann.id != "list":
            continue
        term = re.escape(arg.arg).replace("_", "[_ ]")
        start = rf"\b{term}\s+(?:are|contains?|consists? of|is a list of)\s+"
        if term.endswith("s") and not term.endswith(("ss", "us", "is")):
            singular = term[:-1]
            start = rf"(?:{start}|\b(?:a|an|each|every)\s+{singular}\s+(?:is|contains)\s+)"
        found = {len(shapes[arg.arg])} if arg.arg in shapes else set()
        from ...prompt.request_evidence import mask_literals
        for m in re.finditer(start + r"\(\s*(\w+(?:\s*,\s*\w+){1,11})\s*\)", mask_literals(request), re.I):
            found.add(len(m[1].split(",")))
        for m in re.finditer(start + r"(?:[\w-]+ ){0,3}(pairs|triples|quadruples)\b", request, re.I):
            found.add({"pairs":2, "triples":3, "quadruples":4}[m[1].lower()])
        if len(found) == 1:
            result[arg.arg] = found.pop()
    return result


def nested_layouts(fn, request):
    """Explicit row declarations for named list fields of a mapping."""
    from ...prompt.request_evidence import mask_literals
    if not any(isinstance(a.annotation, ast.Name) and a.annotation.id == "dict"
               for a in fn.args.args + fn.args.posonlyargs):
        return {}
    text = mask_literals(request)
    found = {}
    for m in re.finditer(
            r"\b(?:each|every|an?)\s+(\w+)\s+(?:entry|row|element|item|record)\s+"
            r"(?:is|contains)\s+(?:an?\s+)?\(\s*(\w+(?:\s*,\s*\w+){1,11})\s*\)", text, re.I):
        name = m[1]
        if re.search(r"\b" + re.escape(name) + r"\s+(?:as|is|contains)\s+(?:a\s+)?list\b", text, re.I):
            found.setdefault(name, set()).add(tuple(v.strip() for v in m[2].split(",")))
    return {name: next(iter(options)) for name, options in found.items() if len(options) == 1}


def output_columns(fn, request):
    """Column order for rows inside an output collection, separate from input order."""
    from ...prompt.request_evidence import mask_literals
    if not isinstance(fn.returns,ast.Name) or fn.returns.id!="list":
        return ()
    groups = {tuple(v.strip() for v in m[1].split(",")) for m in re.finditer(
        r"\b(?:return|output|emit)\s+(?:a list of\s+)?(?:(?:inclusive|exclusive|ordered|sorted)\s+)*"
        r"\(\s*([a-z_]\w*(?:\s*,\s*[a-z_]\w*)+)"
        r"\s*\)(?=\s+(?:pairs|triples|records|tuples|rows|in|using|for|per)\b|\s*[,.;]|$)",mask_literals(request),re.I)}
    if len(groups)==1:
        return groups.pop()
    return ()


def projection_sources(fn, request):
    """Bind derived names only to unique source columns. Preserve each reduction separately."""
    fields = row_shapes(fn, request)
    links = {}
    for out in output_columns(fn, request):
        operation, sep, name = out.partition("_")
        if not sep or operation not in {"first","last","min","max","sum","count","mean","initial","final"}:
            continue
        owners = [s for s, cols in fields.items() if name in cols]
        if len(owners) == 1 and not any(out in cols for cols in fields.values()):
            links[out] = {"collection": owners[0], "column": name, "reduction": operation}
    return links


def declared_outputs(fn, request):
    """Keep the original field order separately from record or parameter order."""
    from ...prompt.request_evidence import mask_literals
    if not isinstance(fn.returns, ast.Name) or fn.returns.id != "tuple":
        return ()
    matches = re.findall(r"\b(?:return|output|emit)\s+\(\s*([a-z_]\w*(?:\s*,\s*[a-z_]\w*)+)\s*\)",
                         mask_literals(request), re.I)
    if len(matches) != 1:
        return ()
    fields = tuple(term.strip() for term in matches[0].split(","))
    return fields if len(set(fields)) == len(fields) else ()


def alternative_results(request):
    """Identify return branches that cannot be bound to a single final projection."""
    from ...prompt.request_evidence import request_units, mask_literals
    return any(re.search(r"\b(?:return|emit|output)\s+\([^()]*\)\s*,?\s*"
                         r"(?:or|otherwise|else)\s+(?:return\s+)?(?:\(|\[|None\b|False\b|True\b)",
                         mask_literals(unit), re.I) for unit in request_units(request))


def output_parts(fn, request):
    """Bind explicitly separated collection results to a tuple return in source order."""
    from ...prompt.request_evidence import request_units, mask_literals
    if not isinstance(fn.returns, ast.Name) or fn.returns.id != "tuple":
        return ()
    parts = []
    item = r"(?:an? |the )?(?:dictionary|list|set|map|mapping|tuple|array)\b"
    for unit in request_units(request):
        match = re.fullmatch(r"(?:return|output|emit)\s+(.+?)[.!?]?",mask_literals(unit), re.I)
        if not match:
            continue
        fields = re.split(r"\s+(?:plus|and)\s+(?=" + item + ")",match[1],flags=re.I)
        if len(fields) > 1 and all(re.match(item, s, re.I) for s in fields):
            parts.append(tuple(fields))
    return parts[0] if len(parts) == 1 else ()


def replay_contract(fn, request):
    """Bind a single unsolved row stream and a tuple of state passed through by a stub."""
    from ...prompt.request_evidence import mask_literals
    if not isinstance(fn,ast.FunctionDef) or fn.args.defaults or fn.args.kwonlyargs or fn.args.vararg or fn.args.kwarg:
        return {}
    outputs = declared_outputs(fn,request)
    statements = fn.body[1:] if ast.get_docstring(fn) else fn.body
    if (not outputs or not statements or not isinstance(statements[-1],ast.Return)
            or not isinstance(statements[-1].value,ast.Tuple)):
        return {}
    returned = statements[-1].value.elts
    if len(returned)!=len(outputs) or not all(isinstance(n,ast.Name) for n in returned):
        return {}
    names = [n.id for n in returned]
    args = fn.args.posonlyargs+fn.args.args
    kinds = {a.arg:ast.unparse(a.annotation) for a in args if a.annotation}
    if (len(set(names))!=len(names) or len(names)+1!=len(args)
            or any(kinds.get(n) not in ("list","int","str","bool","float") for n in names)):
        return {}
    for name, output in zip(names,outputs):
        if [k for k in kinds if re.search(r"(?:^|_)"+re.escape(k)+r"(?:_|$)",output)]!=[name]:
            return {}
    other = [k for k in kinds if k not in names]
    if len(other)!=1 or kinds[other[0]]!="list":
        return {}
    text = mask_literals(request)
    declarations = re.findall(r"\b(?:apply|replay|process|consume|execute)\s+"
                              r"\(\s*([a-z_]\w*(?:\s*,\s*[a-z_]\w*)+)\s*\)",text,re.I)
    if len(declarations)!=1:
        return {}
    import keyword
    fields = [v.strip() for v in declarations[0].split(",")]
    if len(set(fields))!=len(fields) or any(k in kinds or keyword.iskeyword(k) for k in fields):
        return {}
    return dict(stream=other[0],columns=fields,state=names,
                copies=[k for k in names if kinds[k]=="list"])


def _guard_independent_effects(tree, conditions, state, columns):
    """Retain a planned scalar equality when emitting independently guarded effects.

    Limit lowering to direct operand comparisons and to statements whose
    only external effect is writing that one state field. Never gate a sibling.
    """
    for name, rule in conditions.items():
        try:
            test = ast.parse(rule["when"],mode="eval").body
        except (SyntaxError,ValueError,TypeError):
            continue
        terms = test.values if isinstance(test,ast.BoolOp) and isinstance(test.op,ast.And) else [test]
        for cond in terms:
            if not (isinstance(cond,ast.Compare) and len(cond.ops)==1 and isinstance(cond.ops[0],ast.Eq)
                    and isinstance(cond.left,ast.Name) and isinstance(cond.comparators[0],ast.Name)):
                continue
            pair = {cond.left.id,cond.comparators[0].id}
            if name not in pair or not pair.intersection(columns):
                continue
            def assigns(stmt):
                return {n.id for n in ast.walk(stmt) if isinstance(n,ast.Name)
                        and isinstance(n.ctx,ast.Store)}
            def protect(body):
                for i,stmt in enumerate(body):
                    if name not in assigns(stmt):
                        continue
                    if (assigns(stmt).intersection(state)=={name}
                            and not any(isinstance(n,(ast.Call,ast.Subscript)) and (
                                isinstance(n,ast.Call) and (not isinstance(n.func,ast.Name)
                                or n.func.id not in {"len","range","abs","min","max"})
                                or isinstance(n,ast.Subscript) and isinstance(n.ctx,ast.Store))
                                for n in ast.walk(stmt))
                            and i==len(body)-1):
                        if isinstance(stmt,ast.If) and ast.dump(stmt.test)==ast.dump(cond):
                            return
                        body[i] = ast.If(test=cond,body=[stmt],orelse=[])
                        return
                    if isinstance(stmt,ast.If) and i==len(body)-1:
                        protect(stmt.body)
                        protect(stmt.orelse)
                    return
            if not assigns(tree).intersection(columns):
                protect(tree.body)
    return tree


def replay_body(fn,request,contract,write):
    """Let the model implement independent event handlers in one shared state scope."""
    import json
    import textwrap
    from .input_coverage import complete_body
    from ...prompt.request_evidence import request_units, return_requirement
    units = {f"s{i}":v for i,v in enumerate(request_units(request))}
    categories = ["action","default no effect","constraint","other"]
    props = {"discriminator":{"enum":contract["columns"]},
             **{k:{"enum":categories} for k in units}}
    schema = {"type":"object","properties":props,"required":list(props),"additionalProperties":False}
    packet = json.dumps({"instructions":units,"interface":contract})
    try:
        decision = json.loads(write(packet,
            "Classify each sentence in a state machine. An action starts with a concrete event verb. "
            "The rule for unrecognized events is a default, never an action. "
            "Constraints include data encodings, invalid input rules, and output requirements. "
            "Use other for the task description, replay loop, and context.",schema))
        field = decision["discriminator"]
        if field not in contract["columns"]:
            return
        branches = {}
        default = False
        for key, unit in units.items():
            if return_requirement(unit) or re.match(r"^(?:replay|process|apply|consume|execute)\s+\(",unit,re.I):
                continue
            if re.search(r"\b(?:unknown|unrecognized|unrecognised|unhandled)\b",unit,re.I) and re.search(
                    r"\b(?:no[- ]?ops?|ignored|do nothing|no effect)\b",unit,re.I):
                default = True
                continue
            if decision[key]!="action":
                continue
            verb = re.match(r"^([A-Za-z_]\w*)\s+(?!\()",unit)
            if not verb:
                return
            event = verb[1].lower()
            if event in branches:
                return
            branches[event]=unit
        if not default:
            return
        if not branches:
            return
        shared = [v for v in units.values() if v not in branches.values()]
        roles = {k:{"enum":["integer position","numeric amount","identifier","data","other"]}
                 for k in [*contract["columns"],*contract["state"]] if k not in contract["copies"]}
        semantics = json.loads(write(packet, "Identify each operand's role from the complete request. "
            "Distinguish an integer position in an array from an item, name or amount.",
            {"type":"object","properties":roles,"additionalProperties":False,"required":list(roles)}))
        semantics[field] = "action label"
        for k in contract["copies"]:
            semantics[k] = "list, copy of initial data"
        rule = {"type":"object","additionalProperties":False,
                "properties":{"when":{"type":"string"},"effect":{"type":"string"}},
                "required":["when","effect"]}
        effects = {k:{"type":"object","properties":dict.fromkeys(contract["state"],rule),
                      "additionalProperties":False,"required":contract["state"]} for k in branches}
        transitions = json.loads(write(json.dumps({"request":request,"parameters":semantics,
                                                    "actions":branches}),
            "For each action specify when EACH state field changes and describe the effect. "
            "Use plain language. When a condition mentions a state without naming the object, "
            "identify which event operand it refers to and give the equality condition. "
            "Distinguish changes to the selection from changes to stored contents. "
            "Use unchanged if there is no effect. No code or new variables.",
            {"type":"object","properties":effects,"additionalProperties":False,"required":list(effects)}))
        scope_fields = {name:{"enum":["write","read only"]} for name in contract["state"]}
        scope = {"type":"object","additionalProperties":False,
                 "required":list(scope_fields),"properties":scope_fields}
        access = json.loads(write(json.dumps({"task":request,"variables":semantics,"events":branches}),
            "Classify actual writes for each action. A lookup or condition only READS the "
            "collection. Changing a reference or choosing an item leaves the underlying "
            "collection read only unless the action explicitly changes the stored contents. "
            "Conditional assignments count as writes.",
            {"type":"object","properties":dict.fromkeys(branches,scope),
             "required":list(branches),"additionalProperties":False}))
        # Resolve ambiguous single-word conditions independently of the draft.
        # A condition on the affected entity differs from one on global state.
        from ...prompt.request_evidence import relational_conditions
        questions = {}
        for action,sentence in branches.items():
            for condition in relational_conditions(sentence,contract["columns"],contract["state"]):
                left,right = condition
                if (semantics[left]==semantics[right]=="integer position"
                        and access[action][left]=="write"):
                    questions[action] = (left,right)
        if questions:
            choices = {k:{"enum":[f"{a} == {b}", "exists anywhere", "other"]}
                       for k,(a,b) in questions.items()}
            binding = json.loads(write(json.dumps({"request":request,"roles":semantics,
                "conditions":{k:branches[k] for k in questions}}),
                "Resolve what each conditional adjective describes. Is it the specific "
                "operand affected by this event or just the existence of any current selection?",
                {"type":"object","properties":choices,"additionalProperties":False,"required":list(choices)}))
            for label,(a,b) in questions.items():
                if binding[label]==f"{a} == {b}":
                    transitions[label][a]["when"]=binding[label]
        prefix = [f"{k} = {k}.copy()" for k in contract["copies"]]
        prefix.append("for "+", ".join(contract["columns"])+" in "+contract["stream"]+":")
        header = "\n".join(prefix)
        handlers = []
        for event,unit in branches.items():
            branch = f"    {'elif' if handlers else 'if'} {field} == {event!r}:"
            writable = {k:v for k,v in transitions[event].items() if access[event][k]=="write"}
            if not writable:
                return
            reply = write("Shared requirements: "+" ".join(shared)+
                          "\nOperands: "+json.dumps(semantics)+
                          "\nState variables: "+", ".join(contract["state"])+
                          "\nOnly implement this action: "+unit+
                          "\nWrite permissions: "+json.dumps(access[event])+
                          "\nDraft effects (correct any conflict with the action): "+json.dumps(writable)+
                          "\n\n"+header+"\n"+branch,
                "Implement just the body under the final condition. Use Python statements at "
                "column zero. No function or dispatch header. No return. State variables are "
                "already initialized and private. Apply all unconditional effects on every valid "
                "target. Use the operand's position for indexed writes. A conditional effect "
                "cannot prevent a preceding unconditional effect. Do not add unrelated changes. "
                "Use positions for identity when values may repeat. Check required indices before mutation. "
                "Assign directly to existing state variables. No renamed output variables. "
                "For circular searches use a finite number of offsets and modulo at every step. "
                "Provide the stated fallback after exhaustion. No print, IO or examples.")
            tree = ast.parse(_fragment(reply))
            if not tree.body or any(isinstance(n,(ast.Return,ast.FunctionDef,ast.Import,ast.ImportFrom,
                    ast.ClassDef,ast.Yield,ast.Global,ast.Nonlocal)) for n in ast.walk(tree)):
                return
            # A top-level break would swallow every later event.
            if any(isinstance(n,ast.Break) and not any(
                    isinstance(loop,(ast.While,ast.For)) and n in ast.walk(loop)
                    for loop in ast.walk(tree)) for n in ast.walk(tree)):
                return
            writes = set()
            for n in ast.walk(tree):
                if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store):
                    writes.add(n.id)
                elif isinstance(n,ast.Subscript) and isinstance(n.ctx,ast.Store) and isinstance(n.value,ast.Name):
                    writes.add(n.value.id)
            if writes.intersection(contract["state"]) != set(writable):
                return
            scalar_rules = {k:v for k,v in writable.items() if k not in contract["copies"]}
            _guard_independent_effects(tree,scalar_rules,contract["state"],contract["columns"])
            handlers.append(branch+"\n"+textwrap.indent(ast.unparse(tree),"        "))
        body = "\n".join([header,*handlers,"return "+", ".join(contract["state"])])
        return complete_body(fn,"",body)
    except (ValueError,KeyError,TypeError,SyntaxError):
        return


def replay_fields(fn, contract):
    fields = example_schema(fn,{contract["stream"]:len(contract["columns"])})
    for name in contract["copies"]:
        fields[name] = {"type":"array","description":"Ordered values",
                        "items":{"anyOf":[{"type":t} for t in ("integer","number","boolean","string","null")]}}
    return fields


def _returned_tuple_items(fn):
    """Return the elements of a lone tuple return, allowing a leading docstring."""
    body = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
    if len(body) != 1 or not isinstance(body[0], ast.Return):
        return None
    value = body[0].value
    return value.elts if isinstance(value, ast.Tuple) else None


def returned_containers(fn, request, fields):
    """Recover product types for mixed passthrough and new container fields."""
    outputs = declared_outputs(fn, request)
    if not outputs or not fields:
        return {}
    items = _returned_tuple_items(fn)
    if items is None:
        return {}
    if len(items) != len(outputs) or not any(isinstance(it, ast.Name) for it in items):
        return {}
    if not any(isinstance(it, ast.Dict) and not it.keys or isinstance(it, ast.List) and not it.elts for it in items):
        return {}
    scalar = {"anyOf": [{"type": k} for k in ("integer", "string", "boolean", "number", "null")]}
    result = {}
    for key, item in zip(outputs, items):
        if isinstance(item, ast.Name) and fields.get(item.id, {}).get("type") == "array":
            result[key] = fields[item.id]
        elif isinstance(item, ast.List) and not item.elts:
            result[key] = {"type":"array","description":"Ordered values","items":scalar}
        elif isinstance(item, ast.Dict) and not item.keys:
            result[key] = {"type":"array", "description":"Mapping entries", "items":{
                "type":"object", "properties":{"key":scalar, "value":scalar},
                "required":["key", "value"], "additionalProperties":False}}
        else:
            return {}
    return result


def returned_inputs(fn, request, fields):
    """Recover a tuple shape only when stub and requested output agree on names and order."""
    from ...prompt.request_evidence import mask_literals, request_units
    if not fields or not isinstance(fn.returns, ast.Name) or fn.returns.id != "tuple":
        return {}
    replay = replay_contract(fn,request)
    if replay and fields == replay_fields(fn,replay):
        return {key:fields[key] for key in replay["state"]}
    items = _returned_tuple_items(fn)
    if items is None:
        return {}
    if not items or any(not isinstance(n, ast.Name) or n.id not in fields for n in items):
        return {}
    kinds = {a.arg: ast.unparse(a.annotation) for a in fn.args.posonlyargs + fn.args.args if a.annotation}
    names = [n.id for n in items]
    if len(set(names)) != len(names) or any(kinds.get(k) not in {"dict","set","int","bool","float","str"}
                                            for k in names):
        return {}
    outputs = [unit for unit in request_units(mask_literals(request))
               if re.match(r"^(?:return|emit|output)\b",unit,re.I)]
    if len(outputs) != 1:
        return {}
    mentioned = [w for w in re.findall(r"\b\w+\b",outputs[0]) if w in fields]
    if mentioned != names:
        return {}
    return {name:fields[name] for name in names}


def result_transport(parts):
    """Use entry arrays so JSON cannot implicitly stringify Python dictionary keys."""
    literal = {"type":"string","minLength":1}
    item = {"type":"object","additionalProperties":False,
            "properties":{"key":literal,"value":literal},"required":["key","value"]}
    schema = {}
    for part in parts:
        if re.match(r"^(?:an? |the )?(dictionary|mapping)\b",part,re.I):
            schema[part] = {"type":"array","items":item}
        elif re.match(r"^(?:an? |the )?list\b",part,re.I):
            schema[part] = {"type":"array","items":literal}
        else:
            schema[part] = literal
    return {"type":"object","properties":schema,"required":list(parts),"additionalProperties":False}


def recover_parts(schema, values):
    """Parse elements separately, preserving explicit Python container and scalar types."""
    from jsonschema import Draft202012Validator
    if not Draft202012Validator(schema).is_valid(values):
        raise ValueError("Invalid typed return")
    def decode(term):
        try:
            return ast.literal_eval(term)
        except (TypeError, SyntaxError, RecursionError) as exc:
            raise ValueError("Invalid element literal") from exc
    result = {}
    for key, spec in schema["properties"].items():
        field = values[key]
        if spec["type"] == "string":
            result[key] = field
        elif spec["items"]["type"] == "object":
            try:
                data = {decode(v["key"]):decode(v["value"]) for v in field}
            except TypeError as exc:
                raise ValueError("Invalid mapping key") from exc
            if len(data) != len(field):
                raise ValueError("Duplicate mapping keys")
            result[key] = repr(data)
        else:
            result[key] = repr([decode(v) for v in field])
    return result


def staged_collections(fn, request, write, *, probes=(), checks=None):
    """Separate independent element transformations from cross-item resolution."""
    import textwrap
    import symtable
    from .input_coverage import complete_body
    if not isinstance(fn.returns,ast.Name) or fn.returns.id != "list" or not scalar_collections(fn):
        return None
    args = fn.args.posonlyargs + fn.args.args
    names = {a.arg for a in args}
    sources = [a.arg for a in args if a.annotation.id == "list"]
    if len(sources)!=1 or names.intersection({"item","prepared","value","results","re","finish"}):
        return None
    source, = sources
    import json
    scalars = [a.arg for a in args if a.annotation.id not in {"list","set"}]
    from ...prompt.request_evidence import transformation_steps
    tasks = {}
    for part in transformation_steps(request):
        coordinated = re.fullmatch(r"(remove|drop|exclude|discard) ([\w -]+?) and ([\w -]+)[.!?]?",part,re.I)
        actions = [coordinated[1]+" "+v for v in coordinated.groups()[1:]] if coordinated else [part]
        for action in actions:
            tasks[f"s{len(tasks)+1}"] = action
    if not re.search(r"\b(?:strings?|characters?|casefold|case[- ]insensitive|whitespace|"
                     r"prefix\w*|suffix\w*|filenames?|lowercase|uppercase|delimiter\w*)\b", request, re.I):
        return None
    from .text_steps import plan
    try:
        bindings = {}
        steps = plan(request,tasks,scalars,write,bindings=bindings)
        lines = ["value = item"]
        completed = set()
        for key in tasks:
            expression = steps[key].strip()
            if not expression or expression == "value":
                continue
            value = ast.parse(expression,mode="eval").body
            reads = {n.id for n in ast.walk(value) if isinstance(n,ast.Name)}
            if ("value" not in reads or reads - {"value","re",*scalars} or any(isinstance(n,
                    (ast.NamedExpr, ast.Lambda,ast.comprehension)) for n in ast.walk(value))):
                return None
            lines.append("value = " + ast.unparse(value))
            completed.add(key)
        tree = ast.parse("\n".join(lines))
    except (SyntaxError,ValueError,KeyError,TypeError,AttributeError):
        return None
    init = "import re\n" if any(isinstance(n,ast.Name) and n.id=="re" for n in ast.walk(tree)) else ""
    init += f"prepared = []\nfor item in {source}:\n" + textwrap.indent(ast.unparse(tree),"    ")
    init += "\n    prepared.append(value)"
    available = [ast.unparse(a) for a in args if a.arg!=source and
                 not any(isinstance(n,ast.Name) and n.id==a.arg for n in ast.walk(tree))]
    pending = [v for k,v in tasks.items() if k not in completed]
    # Isolate the continuation as a function. Its inputs are the complete output
    # of the first pass plus any as-yet-unconsumed arguments.
    signature = "def finish(" + ", ".join(["prepared: list", *available]) + ") -> list:"
    packet = {"input":"prepared contains the already transformed strings, in original order",
              "requirements":pending, "signature":signature}
    if len(available) == 1 and available[0].endswith(": set") and not names.intersection(
            {"index_keys", "entry", "outputs", "original", "candidate", "number"}):
        from . import keyed_stream
        policy = {}
        resolved = keyed_stream.plan(packet, available[0].split(":")[0], write, decisions=policy)
        if resolved:
            code = complete_body(fn, init, resolved)
            if checks is not None and probes:
                from .stream_review import check
                try:
                    checked = check(fn, request, tasks, bindings, policy, code, probes, write)
                except (ValueError, SyntaxError, KeyError, TypeError, IndexError, AttributeError):
                    return None
                if not checked:
                    return None
                checks.extend(checked)
            return code
    raw = write(json.dumps(packet),
        "Write the Python body of finish. Use each prepared value as supplied. Use private "
        "state. Apply any comparison rule to all sides of a comparison, separately from "
        "the returned representation. Prefer set comprehensions and explicit loops. "
        "Where each input yields one result, compute that value first and use a single "
        "commit point at the bottom of the loop to update all indexes and append it. "
        "No imports or comments. Start with initialization and end with return.")
    try:
        body = _fragment(raw)
        parsed = ast.parse(body)
        if len(parsed.body) == 1 and isinstance(parsed.body[0], ast.FunctionDef):
            supplied = parsed.body[0]
            intended = ast.parse(signature + " pass").body[0]
            if (supplied.decorator_list or supplied.name != intended.name
                    or ast.dump(supplied.args) != ast.dump(intended.args)
                    or not supplied.returns or ast.dump(supplied.returns) != ast.dump(intended.returns)):
                return None
            body = ast.unparse(supplied.body)
        staged = signature + "\n" + textwrap.indent(body, "    ")
        scope, = symtable.symtable(staged, "<continuation>", "exec").lookup("finish").get_namespaces()
        pending_scopes = [scope]
        while pending_scopes:
            current = pending_scopes.pop()
            if set(current.get_globals()) & names:
                return None
            pending_scopes.extend(current.get_children())
        end = ast.parse(body)
    except (ValueError, SyntaxError):
        return None
    if not end.body or not isinstance(end.body[-1],ast.Return) or not any(
            isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load) and n.id=="prepared"
            for n in ast.walk(end)):
        return None
    return complete_body(fn,init,ast.unparse(end))



def partition_outputs(fn,request,write,*,reference=False):
    """A partition is one traversal, not two independent output calculations."""
    import json
    import textwrap
    from .input_coverage import complete_body
    parts = output_parts(fn,request)
    records = row_shapes(fn,request)
    # Partitioning binds one outcome to each whole input row. When the
    # declaration includes a nested stream, retain its inner scope and
    # positional bindings in staged_outputs instead, including on review.
    if len(parts)!=2 or len(records)!=1 or nested_columns(fn, request):
        return
    stream,columns = next(iter(records.items()))
    names = {a.arg for a in fn.args.posonlyargs+fn.args.args}
    if names.intersection(columns) or (set(columns)|names).intersection(
            {"success","failure","occupied","sorted","set","item"}):
        return
    if not (re.match(r"(?:a |the )?(?:dictionary|map|mapping)\b",parts[0],re.I)
            and re.match(r"(?:a |the )?list\b",parts[1],re.I)):
        return
    context = {"request":request,"outputs":parts,"signature":ast.unparse(fn).splitlines()[0],
               "input columns":dict(enumerate(columns))}
    dependency = ["prior successes consume availability", "each decision is independent", "other"]
    spec = {"type":"object","additionalProperties":False,
            "required":["mode","order","key","dependency"],
            "properties":{"mode":{"enum":["partition by success","independent outputs","other"]},
                          "order":{"enum":["ascending","descending","given"]},"key":{"type":"string"},
                          "dependency":{"enum":dependency}}}
    selectors = {name:f"item[{i}]" for i,name in enumerate(columns)}
    if len(columns) > 1 and len(columns)<=8:
        for i,left in enumerate(columns):
            for j,right in enumerate(columns):
                if i==j or {left.lower(),right.lower()}.intersection({"id","identifier","key","uuid","name"}):
                    continue
                for op in ("*","+","-"):
                    if j>i or op=="-":
                        selectors[f"{left} {op} {right}"] = f"item[{i}] {op} item[{j}]"
        spec["properties"]["key"] = {"enum":[*selectors,"none","other"]}
        context["order options"] = list(selectors)
    context["dependency question"] = (
        "If the same resources were requested twice by different records, could the first "
        "decision change which choices remain valid for the second?")
    try:
        choice = json.loads(write(json.dumps(context),
            "Classify the return values. Partition only when each input belongs in exactly one "
            "of the two outputs depending on whether its operation succeeded. For sorting key "
            "choose a positive expression by column name. Use other if unavailable. "
            "Identify the dependency between rows from the rules. An exclusive assignment "
            "changes future availability, even if resources initially start empty.",spec))
        if choice["mode"]!="partition by success" or choice.get("dependency") not in dependency[:2]:
            return
        ordered = stream
        if choice["order"]!="given":
            ordering = selectors[choice["key"]]
            ordered = f"sorted({stream}, key=lambda item: {ordering}, reverse={choice['order']=='descending'})"
        setup = "success = {}\nfailure = []\n"
        # Storage is an implementation detail. An independent reference uses
        # explicit units rather than copying the writer's representation.
        state = "none"
        if choice["dependency"] == dependency[0]:
            state = "set of occupied units" if reference else "list of reservations"
        if state!="none":
            setup += "occupied = "+("set()" if state.startswith("set") else "[]")+"\n"
        loop = "for "+", ".join(columns)+" in "+ordered+":"
        instructions = ("Write ONLY the inner Python statements for a single current row; all "
            "fields are already unpacked. Do not write the enclosing loop or a return. Invalid "
            "inputs must go into failure then continue. Record each input in exactly one output "
            "in the requested representation. Use explicit loops; no generators, comprehensions, "
            "additional functions or imports. Never use success for conflict testing. ")
        if state!="none":
            instructions += ("The private ledger occupied is a "+state+". Check the entire proposed "
                             "reservation against occupied AND limits, including the end. "
                             "Use explicit nested for loops with a conflict flag instead of any() "
                             "or all(). Update occupied only after a successful check. "
                             "Exit the search after committing the first valid choice.")
        if state=="list of reservations":
            instructions += (" occupied starts empty. It is NOT a matrix and never indexed. "
                             "Store one tuple of interval bounds per successful assignment using "
                             "occupied.append. Unpack the same bounds in a for loop. Check every "
                             "axis. Adjacent half-open intervals do not intersect.")
        elif state=="set of occupied units":
            instructions += (" Construct a private list of required units for the current attempt "
                             "using explicit for loops and append. Check conflict using a second "
                             "for loop over that list with a Boolean flag. If valid add each unit "
                             "using occupied.add. No any or all, no generator expressions.")
        if state!="none":
            instructions += (" Preserve search priority: the first scan dimension named is the "
                             "OUTER loop, the next the inner loop. At every success write the "
                             "requested map entry success[key] = value AND update the ledger. "
                             "At every rejection append the key to failure.")
        body = _fragment(write(json.dumps(dict(context,provided=setup+loop,state=state)), instructions))
        code = setup+loop+"\n"+textwrap.indent(body,"    ")+"\nreturn success, failure"
        parsed = ast.parse(code)
        if sum(isinstance(n,ast.Return) for n in ast.walk(parsed))!=1:
            return
        return complete_body(fn,"",code)
    except (KeyError,TypeError,ValueError,SyntaxError):
        return


def staged_outputs(fn, request, write):
    """Compose independently requested result blocks. Each sees prior bindings and the full brief."""
    import textwrap
    from .input_coverage import complete_body
    parts = output_parts(fn, request)
    if not parts:
        return None
    labels = [f"result_{i+1}" for i in range(len(parts))]
    params = {arg.arg for arg in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs}
    if params.intersection(labels):
        return None
    blocks = []
    from ...prompt.request_evidence import request_units, review_priorities
    units = list(request_units(request))
    constraints = list(review_priorities(dict(enumerate(units))).values())
    for index,(label, part) in enumerate(zip(labels,parts)):
        packet = [request, "Signature: " + ast.unparse(fn).split("\n",1)[0]]
        if blocks:
            packet.append("Completed statements already in scope (do not repeat or change):\n"
                          + "\n".join(blocks))
        elif len(constraints) > 1:
            packet.append("Before writing state, enforce the exact rules:\n" +
                          "\n".join("- " + line for line in constraints if not re.match(
                              r"^(?:return|output|emit)\b",line,re.I)))
        packet.append(f"Calculate only output {index+1}: {part}. Store it in {label}.")
        inner = ""
        # Supply the actual binders for each nested sequence. Limit this
        # decomposition to one unambiguous stream with one sequence.
        nested = nested_columns(fn,request)
        if not index and len(nested) == 1 and len(row_shapes(fn,request)) == 1:
            traversal = iteration_context(fn,request)
            if traversal.count("enumerate(") == 1 and not params.intersection({"position","element"}):
                container = re.match(r"(?:an? |the )?(dictionary|mapping|list|set)\b", part, re.I)
                if container:
                    literal = {"dictionary":"{}", "mapping":"{}", "list":"[]", "set":"set()"}
                    inner = label + " = " + literal[container[1].lower()] + "\n" + (
                        traversal.split("\n",1)[1].rsplit("\n",1)[0])
        if inner:
            stream, fields = next(iter(nested.items()))
            context = [name for name in fields if not name.lower().startswith("list_of_")]
            scalars = [a.arg for a in fn.args.posonlyargs + fn.args.args if a.arg != stream]
            packet.append(f"Row metadata: {context}. External parameters: {scalars}. "
                          "Derive any global coordinates from metadata and local position, "
                          "then apply the external parameters as specified.")
            packet.append("Statements supplied by caller:\n" + inner)
            raw = write("\n\n".join(packet), (
                "Supply ONLY the innermost loop body. The caller already bound all row fields, "
                "position (zero-based index inside this row) and element (actual current value). "
                "Derive the result key and value, check ALL eligibility conditions and update "
                "the existing output variable using the request's precedence rule. No example, "
                "function header, container initialization, loops, returns or later stages. "
                "Use plain Python statements at column zero."))
            fragment = _fragment(raw)
            if not fragment:
                return None
            try:
                block = ast.parse(fragment)
            except SyntaxError:
                return None
            reads = {n.id for n in ast.walk(block) if isinstance(n, ast.Name)
                     and isinstance(n.ctx, ast.Load)}
            missing = [name for name in context + scalars if name not in reads]
            if missing:
                packet.append("Existing inner block:\n" + fragment +
                              "\nNot yet referenced: " + ", ".join(missing))
                destinations = [n.slice for n in ast.walk(block) if isinstance(n,ast.Subscript)
                                and isinstance(n.value,ast.Name) and n.value.id == label
                                and isinstance(n.ctx,ast.Store)]
                if len(destinations) == 1:
                    packet.append("The actual destination key for this element is "
                                  + ast.unparse(destinations[0]) +
                                  ". Apply any limits on that key to the entire expression.")
                revised = write("\n\n".join(packet), (
                    "What additional precondition on executing the existing inner block "
                    "accounts for the unused inputs? Give ONLY a single boolean Python "
                    "expression evaluated inside the loop before the existing block. "
                    "Use the names in scope, including the metadata, and the original rules. "
                    "If no further condition is needed, return True. If computation itself "
                    "is wrong, return None. No assignments, statements, explanation or if."))
                try:
                    guard = ast.parse(_fragment(revised),mode="eval").body
                except SyntaxError:
                    return None
                if not isinstance(guard, ast.Constant):
                    variables = {n.id for n in ast.walk(guard) if isinstance(n,ast.Name)}
                    if (not variables.intersection(missing) or
                            not variables.issubset(set(fields) | params | {"position","element"}) or
                            not isinstance(guard,(ast.Compare,ast.BoolOp,ast.UnaryOp,ast.Name)) or
                            any(isinstance(n,(ast.NamedExpr,ast.Call,ast.Attribute)) for n in ast.walk(guard))):
                        return None
                    fragment = "if " + ast.unparse(guard) + ":\n" + textwrap.indent(fragment,"    ")
                elif guard.value is not True:
                    return None
            if any(isinstance(n,(ast.For,ast.While,ast.Break))
                   or (isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)
                       and n.id in {label, "element", "position"}) for n in ast.walk(block)):
                return None
            raw = inner + "\n" + textwrap.indent(fragment, "        ")
        else:
            raw = write("\n\n".join(packet), (
                "Implement one stage inside the Python function. Preserve all applicable original "
                "rules. Use explicit loops and if statements. No imports, examples, helpers or "
                "return statements. Output only new Python statements starting at column zero. "
                + ("Use the completed state to derive the next result. Check the whole input domain, "
                   "including both boundaries and the empty case." if blocks else
                   "Identify the source of every comparison. Do not add an unstated priority "
                   "or tie breaker. Preserve original iteration order and element positions. Apply "
                   "eligibility before any write, and then use only the requested precedence rule.")))
        try:
            lines = textwrap.dedent(_fragment(raw)).strip()
            tree = ast.parse(lines)
            stores = {n.id for n in ast.walk(tree) if isinstance(n,ast.Name)
                      and isinstance(n.ctx, (ast.Store,ast.Del))}
            if (label not in stores or stores.intersection(labels[:index]) or
                    any(isinstance(n,(ast.Return,ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,
                                      ast.Import,ast.ImportFrom,ast.Yield,ast.Global,ast.Nonlocal))
                        for n in ast.walk(tree))):
                return None
            blocks.append(lines)
        except (SyntaxError,TypeError,ValueError):
            return None
    return complete_body(fn, "\n".join(blocks), "return " + ", ".join(labels))


def _fragment(response):
    import textwrap
    if response.count("\x60\x60\x60") == 2:
        block = re.search(r"(?m)^\s*\x60{3}(?:python|py)\s*\n([\s\S]+?)\n\s*\x60{3}\s*$", response)
        if block:
            return textwrap.dedent(block[1]).strip()
    return textwrap.dedent(re.sub(r"^\s*\x60\x60\x60(?:python|py)?\s*\n|\n\x60\x60\x60\s*$",
                                  "", response)).strip()


def preparation_scope(units, infer, *, fn=None):
    """The model chooses dependencies. The controller preserves the source spans and order."""
    import json
    from ...prompt.request_evidence import return_requirement, mask_literals
    source = {f"s{i}": text for i, text in enumerate(units, 1)}
    known, undecided = set(), {}
    for key, text in source.items():
        if fn is not None:
            if declared_outputs(fn, text) or return_requirement(text):
                continue
            if layouts(fn, text) or re.match(
                    r"(?i)^(?:raise|throw|validate|accept|reject|discard|ignore|group|filter|sort|deduplicate)\b",
                    mask_literals(text)):
                known.add(key)
                continue
        undecided[key] = text
    items = {"type":"array", "items":{"enum":list(undecided)}, "maxItems":len(undecided)}
    schema = {"type":"object", "properties":{"setup":items}, "required":["setup"],
              "additionalProperties":False}
    selection = infer(
        "Select ONLY any additional IDs needed for input preparation. Return [] if none. "
        "Skip the problem description, query calculations and result fields.",
        json.dumps({"bound":[source[k] for k in source if k in known],
                    "additional_candidates":undecided}), schema) if undecided else {"setup":[]}
    keys = selection.get("setup") if isinstance(selection, dict) else None
    if not isinstance(keys, list) or any(not isinstance(k, str) or k not in undecided for k in keys):
        raise ValueError("Unbound preparation requirement")
    # Selecting everything is no decomposition. Keep only known dependencies
    # for the partial stage. The next writer receives the entire request.
    if len(set(keys)) < len(undecided):
        known.update(keys)
    if not known or len(known) == len(source):
        raise ValueError("Ambiguous preparation scope")
    return "\n".join(v for k,v in source.items() if k in known)


def first_occurrences(fn, request):
    """Bind one unconditional idempotency key to its original position in a typed stream."""
    from ...prompt.request_evidence import mask_literals, request_units
    streams = row_shapes(fn, request)
    if len(streams) != 1:
        return {}
    (stream, columns), = streams.items()
    if any(a.arg.startswith("_tc_") or a.arg=="set" for a in fn.args.posonlyargs+fn.args.args):
        return {}
    indexes = set()
    for unit in request_units(request):
        text = mask_literals(unit)
        for match in re.finditer(r"\bonce per\s+(\w+)", text, re.I):
            if re.search(r"\b(?:if|unless|except|not|only for|successful|valid|after|last|latest)\b", text, re.I):
                return {}
            if not re.search(r"\b(?:even (?:on|for|if)|including|regardless of)\b",text,re.I):
                return {}
            hits = [i for i,field in enumerate(columns) if field.lower()==match[1].lower()]
            if len(hits)!=1:
                return {}
            indexes.add(hits[0])
    if len(indexes)!=1:
        return {}
    i = indexes.pop()
    return {"stream":stream, "column":columns[i], "ordinal":i,
            "setup":f"""_tc_seen = set()
_tc_first = []
for _tc_entry in {stream}:
    if _tc_entry[{i}] not in _tc_seen:
        _tc_seen.add(_tc_entry[{i}])
        _tc_first.append(_tc_entry)
{stream} = _tc_first"""}


def indexed_access(fn, request):
    """Materialize the explicitly requested position mask without changing row identity."""
    from ...prompt.request_evidence import positional_domains, mask_literals
    streams = row_shapes(fn, request)
    if len(streams) != 1:
        return ""
    args = fn.args.posonlyargs + fn.args.args
    names = [a.arg for a in args]
    domains = positional_domains(request, names)
    if len(domains) != 1 or set(names) & {"eligible", "enumerate", "position"}:
        return ""
    mask, = domains
    stream, = streams
    if mask == stream or not re.search(
            rf"\b(?:ignoring|excluding|except|skip|omitting|exclude|ignore)\s+(?:the\s+)?{re.escape(mask)}\b",
            mask_literals(request), re.I):
        return ""
    return (f"eligible = {{position: row for position, row in enumerate({stream}) "
            f"if position not in {mask}}}")


def guarded_prefix(fn, response):
    """Keep a complete conditional exit but never a speculative success path."""
    from ...prompt.literal_function_probe import direct_argument_write, unsupported_calls
    from .input_coverage import complete_body
    try:
        body = ast.parse(_fragment(response)).body
        if len(body) == 1 and isinstance(body[0], ast.FunctionDef):
            if body[0].name != fn.name or ast.dump(body[0].args) != ast.dump(fn.args):
                return ""
            body = body[0].body
        for i, stmt in enumerate(body):
            if isinstance(stmt, ast.If) and isinstance(stmt.body[-1], ast.Return):
                if stmt.orelse:
                    return ""
                prefix = ast.Module(body=body[:i+1], type_ignores=[])
                if sum(isinstance(n, ast.Return) for n in ast.walk(prefix)) != 1:
                    return ""
                inputs = {a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs}
                for expr in ast.walk(prefix):
                    if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute)
                            and isinstance(expr.func.value, ast.Name) and expr.func.value.id in inputs
                            and expr.func.attr not in {"get","items","values","keys","copy","index","count"}):
                        return ""
                fragment = ast.unparse(prefix)
                src = complete_body(fn, "", fragment)
                if direct_argument_write(src, fn.name) or unsupported_calls(src, fn.name):
                    return ""
                return fragment
    except (TypeError, ValueError, SyntaxError):
        return ""
    return ""


def prepare(fn, response):
    """Bind an optional model-authored prefix, without running it or guessing names."""
    from ...prompt.literal_function_probe import direct_argument_write, unsupported_calls
    from .input_coverage import complete_body
    fragment = _fragment(response)
    statements = ast.parse(fragment)
    if any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Return,
                          ast.Import, ast.ImportFrom, ast.Yield, ast.Global, ast.Nonlocal))
           for n in ast.walk(statements)):
        raise ValueError("Invalid preparation scope")
    if not any(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) for n in ast.walk(statements)):
        raise ValueError("Missing intermediate state")
    src = complete_body(fn, "", fragment)
    if direct_argument_write(src, fn.name) or unsupported_calls(src, fn.name):
        raise ValueError("Nonlocal effect or unsupported operation in preparation")
    return fragment


def project(fn, fields, response, *, prefix=""):
    """Keep Python block structure intact. Bind only explicit output assignments."""
    from .input_coverage import complete_body
    code = _fragment(response)
    if prefix:
        if code.startswith("def ") or code.startswith(prefix):
            raise ValueError("Continue in the existing scope without repeating setup")
        code = prefix + "\n" + code
    if code.startswith("def "):
        return code
    body = ast.parse(code)
    if not any(isinstance(node, ast.Return) for node in ast.walk(body)):
        assigned = {target.id for stmt in body.body if isinstance(stmt, ast.Assign)
                    for target in stmt.targets if isinstance(target, ast.Name)}
        if not assigned.issuperset(fields):
            raise ValueError("Missing unconditional output assignments: " +
                             ", ".join(name for name in fields if name not in assigned))
        code += "\nreturn (" + ", ".join(fields) + ")"
    return complete_body(fn, "", code)


def input_layout(fn, request):
    """Bind positional record names and an explicit stable sort to a single input stream."""
    from ...prompt.request_evidence import mask_literals, preserve_arguments
    if not fn or fn.args.defaults or fn.args.kwonlyargs or fn.args.vararg or fn.args.kwarg:
        return {}
    params = fn.args.posonlyargs + fn.args.args
    kinds = {}
    for arg in params:
        hint = arg.annotation.value if isinstance(arg.annotation, ast.Subscript) else arg.annotation
        if isinstance(hint, ast.Name):
            kinds[arg.arg] = hint.id
    streams = [name for name, kind in kinds.items() if kind == "list"]
    if len(streams) != 1:
        return {}
    text = mask_literals(request)
    # Resolve the row declaration separately from its access order. A return
    # shape, function call or conflicting instructions cannot define an input.
    stream = streams[0]
    rows = list(re.finditer(r"(?<!\w)\((\w+(?:\s*,\s*\w+)+)\)", text))
    if len(rows) != 1:
        return {}
    row = rows[0]
    prefix = re.split(r"[.;!\n]", text[:row.start()])[-1]
    if not prefix.strip() or re.search(r"\b(?:return|output|emit|exclude|except)\b", prefix, re.I):
        return {}
    fields = [f.strip() for f in row[1].split(",")]
    if len(set(fields)) != len(fields) or not all(f.isidentifier() for f in fields):
        return {}
    orders = list(re.finditer(
        r"\b(?:(ascending|descending)\s+(?:order\s+by\s+)?(\w+)|"
        r"(?:by|on)\s+(\w+)\s+(ascending|descending))\b", text, re.I))
    if len(orders) != 1:
        return {}
    order = orders[0]
    scope = re.split(r"[.;!\n]", text[:order.start()])[-1]
    if (re.search(r"\b(?:not|never|avoid|if|unless|without|return|output)\b", scope, re.I)
            or re.search(r"\b(?:then by|secondary|tie[- ]?breaker)\b", text, re.I)):
        return {}
    direction, key = order[1] or order[4], order[2] or order[3]
    if key not in fields:
        return {}
    suffix = ", reverse=True" if direction.lower() == "descending" else ""
    key_index = fields.index(key)
    ordering = f"sorted({stream}, key=lambda row: row[{key_index}]{suffix})"
    copies = {name: f"work_{name}" for name, kind in kinds.items()
              if kind in {"dict", "set"}} if preserve_arguments(request) else {}
    setup = [f"ordered_{stream} = {ordering}"]
    setup.extend(f"{local} = {name}.copy()" for name, local in copies.items())
    if any(stmt.split()[0] == arg.arg for stmt in setup for arg in params):
        return {}
    import keyword
    assigned = {stmt.split()[0] for stmt in setup}
    if any(keyword.iskeyword(f) or f in kinds or f in assigned for f in fields):
        return {}
    layout = {"record_fields": {stream: fields}, "setup": "\n".join(setup),
              "loop": f"for {', '.join(fields)} in ordered_{stream}:"}
    from ...prompt.request_evidence import request_evidence
    layout["copies"] = copies
    layout["outputs"] = list(request_evidence(request).returns)
    return layout


def source_shape(fn, layout):
    """Expose only the container types of a project stub to the independent reader."""
    if not _stub_outputs(fn, layout):
        return ""
    types = {p.arg: ast.unparse(p.annotation) for p in fn.args.posonlyargs + fn.args.args if p.annotation}
    items = fn.body[-1].value.elts
    return "tuple[" + ", ".join(types[n.id] if isinstance(n, ast.Name) else
                                type(n).__name__.lower() for n in items) + "]"


def result_fields(fn, layout, request):
    """A stub describes the return interface only. Never use a candidate's return as evidence."""
    if (not layout or fn is None or not isinstance(fn.returns, ast.Name) or fn.returns.id != "tuple"
            or re.search(r"\b(?:raise\w*|throw\w*|exception\w*|instead|change the return)\b", request, re.I)
            or not _stub_outputs(fn, layout)):
        return ()
    args = {a.arg: ast.unparse(a.annotation) for a in fn.args.posonlyargs + fn.args.args if a.annotation}
    return tuple(f"part_{i}_" + (item.id + "_" + args[item.id] if isinstance(item, ast.Name)
                                 else type(item).__name__.lower())
                 for i, item in enumerate(fn.body[-1].value.elts, 1))


def _stub_outputs(fn, layout):
    """Project a simple source stub onto working copies, without executing its expressions."""
    items = _returned_tuple_items(fn)
    if items is None:
        return None
    copies = layout["copies"]
    refs, init = [], []
    for i, item in enumerate(items, 1):
        if isinstance(item, ast.Name) and item.id in copies:
            refs.append(copies[item.id])
        elif (isinstance(item, ast.List) and not item.elts or isinstance(item, ast.Dict) and not item.keys):
            name = f"output_{i}"
            if name in ast.unparse(fn.args) or name in layout["loop"]:
                return None
            refs.append(name)
            init.append(f"{name} = {ast.unparse(item)}")
        else:
            return None
    if refs:
        return init, "return " + ", ".join(refs) + ("," if len(refs) == 1 else "")


def loop_outline(fn, layout, *, source_stub=False):
    """Give both writers the same interface, never the other writer's implementation."""
    import textwrap
    head = ast.unparse(fn).split("\n", 1)[0]
    lines = [layout["setup"], "# initialize additional state", layout["loop"],
             "    # process this record", "    ...", "# return the complete result"]
    for output in layout["outputs"]:
        lines.append("# " + " ".join(output.splitlines()))
    if source_stub and (projection := _stub_outputs(fn, layout)):
        init, result = projection
        lines[1:2] = init
        lines.append(result)
    return head + "\n" + textwrap.indent("\n".join(lines), "    ")


def loop_body(layout, proposal):
    """Splice authored statements into the source-bound traversal."""
    text = re.sub(r"^\s*```(?:python|py)?\s*\n|\n```\s*$", "", proposal.strip())
    module = ast.parse(text)
    fn, = module.body
    if not isinstance(fn, ast.FunctionDef) or fn.decorator_list:
        raise ValueError("Supply one Python function")
    loop, = [node for node in fn.body if isinstance(node, ast.For)]
    header = ast.parse(layout["loop"] + "\n    pass").body[0]
    if ast.dump(loop.target) != ast.dump(header.target) or loop.orelse:
        raise ValueError("Unbound record fields or loop exit")
    # The outline is context, not generated logic. Only splice statements into
    # its open regions. An echoed sort or copy never becomes executable.
    setup = ast.parse(layout["setup"]).body
    owned = {stmt.targets[0].id for stmt in setup}
    start = int(ast.get_docstring(fn) is not None)
    prefix = [s for s in fn.body[start:fn.body.index(loop)] if not (
        isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name)
        and s.targets[0].id in owned)]
    header.body = loop.body
    authored = [*prefix, header, *fn.body[fn.body.index(loop) + 1:]]
    if any(isinstance(n, ast.Name) and n.id in owned and not isinstance(n.ctx, ast.Load)
           for stmt in authored for n in ast.walk(stmt)):
        raise ValueError("Cannot rebind a controller-owned input")
    fn.body[start:] = [*setup, *authored]
    return ast.unparse(module)


def scalar_collections(fn):
    """Bind simple collection arguments to native wire values instead of quoted code."""
    args = fn.args.posonlyargs + fn.args.args
    if not all(isinstance(a.annotation, ast.Name) and a.annotation.id in
               {"list","set","str","int","bool","float"} for a in args):
        return {}
    kinds = {a.annotation.id for a in args}
    if not {"list","set"}.issubset(kinds):
        return {}
    fields = example_schema(fn,{})
    for arg in args:
        if arg.annotation.id == "list":
            fields[arg.arg] = {"type":"array","description":"Ordered values",
                               "items":{"anyOf":[{"type":t} for t in ("integer","string","boolean","number","null")]}}
    return fields


def example_schema(fn, widths, nested=None, *, item_type=None):
    """Constrain tuple arity without guessing a uniform field type."""
    fields = {}
    scalar = {"anyOf":[{"type":k} for k in ("integer","string","boolean","number","null")]}
    for param in fn.args.posonlyargs + fn.args.args:
        hint = param.annotation.value if isinstance(param.annotation, ast.Subscript) else param.annotation
        if nested and param.arg in nested:
            names = list(nested[param.arg])
            item = {"type":item_type} if item_type else scalar
            columns = {name:({"type":"array","items":item} if name.lower().startswith("list_of_")
                              else scalar) for name in names}
            for other in fn.args.posonlyargs + fn.args.args:
                if not isinstance(other.annotation, ast.Name):
                    continue
                kind = {"str":"string","int":"integer","bool":"boolean","float":"number"}.get(other.annotation.id)
                for name in names:
                    if kind and _referenced_parameter(name) == other.arg:
                        columns[name] = {"type":kind}
            fields[param.arg] = {
                "type":"array","description":"Positional records encoded by column name",
                "items":{"type":"object","required":names,"properties":columns,
                         "additionalProperties":False}}
        elif param.arg in widths:
            width = widths[param.arg]
            fields[param.arg] = {
                "type":"array", "description":"List of tuples encoded as JSON arrays",
                "items":{"type":"array", "minItems":width, "maxItems":width,
                         "items":scalar}}
        elif isinstance(hint, ast.Name) and hint.id == "dict":
            fields[param.arg] = {"type":"array", "description":"Mapping entries", "items":{
                "type":"object", "properties":{"key":scalar, "value":scalar},
                "required":["key", "value"], "additionalProperties":False}}
        elif isinstance(hint, ast.Name) and hint.id == "set":
            fields[param.arg] = {"type":"array", "description":"Distinct set elements", "items":scalar}
        elif isinstance(param.annotation, ast.Name) and param.annotation.id in {"int","bool","float","str"}:
            fields[param.arg] = {"type":{"int":"integer","bool":"boolean","float":"number",
                                         "str":"string"}[param.annotation.id]}
        else:
            fields[param.arg] = {"type":"string","minLength":1}
    return fields


def record_design(fn, request, nested, infer):
    """Resolve the holder independently. Preserve source clauses, not generated paraphrases."""
    import json
    maps = [a.arg for a in fn.args.posonlyargs + fn.args.args
            if isinstance(a.annotation, ast.Name) and a.annotation.id == "dict"]
    if not maps or "metadata" in nested:
        return {}
    scalar = {"type":"object", "additionalProperties":False,
              "properties":{"name":{"type":"string"}, "kind":{"enum":["integer","number","boolean","string"]},
                            "evidence":{"type":"string"}},
              "required":["name","kind","evidence"]}
    plan = infer(
        "Select the input mapping containing these list fields. Choose empty if ambiguous. "
        "Identify additional scalar fields needed to construct representative input records, "
        "including fields controlling which rules apply. Quote each field's name in an exact "
        "request excerpt. Exclude output-only fields, tuple members and other parameters. "
        "Return an empty list when uncertain.",
        json.dumps({"request":request, "interface":ast.unparse(fn).split("\n", 1)[0], "fields":nested}),
        {"type":"object", "properties":{"owner":{"enum":["", *maps]},
                                       "fields":{"type":"array","items":scalar}},
         "required":["owner","fields"], "additionalProperties":False})
    if not isinstance(plan, dict) or plan.get("owner") not in maps:
        return {}
    layout = {"record_argument":plan["owner"], "nested_lists":nested}
    excluded = set(maps).union(nested, *nested.values())
    fields = {}
    for item in plan.get("fields") or ():
        if not isinstance(item, dict):
            continue
        name, kind, quote = (item.get(key) for key in ("name", "kind", "evidence"))
        if (isinstance(name, str) and name.isidentifier() and name not in excluded
                and kind in ("integer", "number", "boolean", "string")
                and isinstance(quote, str) and quote in request
                and re.search(r"\b" + re.escape(name) + r"\b", quote)):
            fields[name] = kind
    if fields:
        layout["sample_fields"] = fields
    return layout


def sample_field_types(layout, request, outline):
    """Recover omitted discriminators from direct comparisons, without sharing values.

    Only names independently present in the request qualify. Nothing here
    asserts the field is mandatory in user data or predicts a test outcome.
    """
    result = dict(layout.get("sample_fields", {}))
    kinds = {int:"integer", float:"number", str:"string", bool:"boolean"}
    for line in outline.splitlines():
        step = line.partition("] ")[2].strip()
        try:
            tree = ast.parse(step + (" pass" if step.endswith(":") else ""))
        except (SyntaxError, ValueError, RecursionError):
            continue
        for test in ast.walk(tree):
            if not isinstance(test, ast.Compare) or len(test.ops) != 1:
                continue
            field, value = test.left, test.comparators[0]
            if isinstance(field, ast.Constant):
                field, value = value, field
            if (not isinstance(value, ast.Constant) or type(value.value) not in kinds
                    or not isinstance(field, ast.Subscript) or not isinstance(field.value, ast.Name)
                    or field.value.id != layout["record_argument"]
                    or not isinstance(field.slice, ast.Constant) or type(field.slice.value) is not str):
                continue
            key = field.slice.value
            if (key.isidentifier() and key not in layout["nested_lists"]
                    and re.search(r"\b" + re.escape(key) + r"\b", request)):
                result.setdefault(key, kinds[type(value.value)])
    return result


def sample_record_fields(fn, layout):
    """Constrain synthetic inputs only. Never impose inferred fields on user data."""
    holder = layout["record_argument"]
    props = {k: {"type": kind} for k, kind in layout["sample_fields"].items()}
    for key, names in layout["nested_lists"].items():
        props[key] = example_schema(fn, {holder:len(names)})[holder]
    return props


def record_schema(fn, holder, fields):
    """A mapping with one or more declared tuple lists and arbitrary other metadata."""
    props = example_schema(fn, {})
    if holder not in props or "items" not in props[holder] or "metadata" in fields:
        raise ValueError("Invalid record binding")
    members = {"metadata": props[holder]}
    for field, names in fields.items():
        members[field] = example_schema(fn, {holder:len(names)})[holder]
    props[holder] = {"type":"object", "properties":members, "required":list(members),
                     "additionalProperties":False}
    return props


def bind_record_literal(text, fields):
    """Decode JSON arrays only in declared tuple positions of a private probe input."""
    record = ast.literal_eval(text.strip())
    if not isinstance(record, dict):
        raise ValueError("Expected a record")
    for field, names in fields.items():
        rows = record.get(field)
        if not isinstance(rows, list) or any(
                not isinstance(row, (list, tuple)) or len(row) != len(names) for row in rows):
            raise ValueError("Probe contradicts the nested record layout")
        record[field] = [tuple(row) for row in rows]
    return repr(record)


def bind_example(fields, values):
    if not isinstance(values, dict) or values.keys() != fields.keys():
        raise ValueError("Unbound probe inputs")
    args = {}
    for key, spec in fields.items():
        value = values[key]
        if spec["type"] == "object":
            parts = bind_example(spec["properties"], value)
            record = ast.literal_eval(parts.pop("metadata"))
            if not isinstance(record, dict) or record.keys() & parts.keys():
                raise ValueError("Ambiguous record keys")
            record.update({k:ast.literal_eval(v) for k,v in parts.items()})
            value = record
        elif spec.get("description") == "Ordered values":
            from jsonschema import Draft202012Validator
            if not Draft202012Validator(spec).is_valid(value):
                raise ValueError("Invalid ordered collection")
        elif spec.get("description") == "Positional records encoded by column name":
            from jsonschema import Draft202012Validator
            if not Draft202012Validator(spec).is_valid(value):
                raise ValueError("Invalid named tuple fields")
            value = [tuple(row[name] for name in spec["items"]["required"]) for row in value]
        elif spec["type"] == "array" and spec["items"].get("type") != "array":
            if type(value) is not list:
                raise ValueError("Expected collection entries")
            is_map = spec["items"].get("type") == "object"
            container = {} if is_map else set()
            for item in value:
                if is_map:
                    if type(item) is not dict or item.keys() != {"key", "value"}:
                        raise ValueError("Invalid mapping entry")
                    element = item["key"]
                else:
                    element = item
                if type(element) not in (int, float, str, bool, type(None)) or element in container:
                    raise ValueError("Invalid or duplicate collection key")
                if is_map:
                    container[element] = item["value"]
                else:
                    container.add(element)
            value = container
        elif spec["type"] == "array":
            width = spec["items"]["minItems"]
            if type(value) is not list or any(
                type(row) is not list or len(row) != width or
                any(type(v) not in (int, float, bool, str, type(None)) for v in row)
                for row in value
            ):
                raise ValueError("Invalid example tuple layout")
            value = [tuple(row) for row in value]
        elif spec["type"] == "string" and "minLength" in spec:
            if not isinstance(value, str):
                raise ValueError("Expected a Python literal")
            args[key] = value
            continue
        elif type(value) not in {"integer":(int,), "number":(int,float),
                                  "boolean":(bool,), "string":(str,)}[spec["type"]]:
            raise ValueError("Invalid example scalar")
        args[key] = repr(value)
    return args
