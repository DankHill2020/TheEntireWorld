"""Apply an explicit membership policy to a stream of prepared values.

Index and emission are one operation. Comparisons never modify display data.
"""
import ast
import json



def _format_expression(policy):
    fields = {
        "original then number": ("original", "number"),
        "number then original": ("number", "original"),
        "number only": ("number",),
    }[policy["order"]]
    elements = []
    for field in fields:
        if elements:
            elements.append(ast.Constant(policy["separator"]))
        elements.append(ast.FormattedValue(ast.Name(field, ast.Load()), -1))
    return ast.unparse(ast.JoinedStr(elements))


def compose(policy, source):
    key = {"exact": "", "caseless": ".casefold()", "trim": ".strip()",
           "trim and ignore case": ".strip().casefold()"}[policy["comparison"]]
    lines = [f"index_keys = {{entry{key} for entry in {source}}}",
             "outputs = []", "for original in prepared:", "    candidate = original"]
    match = f"candidate{key} in index_keys"
    action = policy["on_match"]
    if action in ("omit", "include only matches"):
        test = match if action == "omit" else match.replace(" in ", " not in ")
        lines.extend([f"    if {test}:", "        continue"])
    elif action == "try numbered alternatives":
        start, delta = policy["first"], policy["increment"]
        if type(start) is not int or type(delta) is not int or not delta:
            raise ValueError("Invalid sequence")
        update = _format_expression(policy)
        lines.extend([f"    number = {start}", f"    while {match}:",
                      f"        candidate = {update}", f"        number += {delta}"])
    else:
        raise ValueError("Not a membership operation")
    if policy["history"] == "include emitted values":
        lines.append(f"    index_keys.add(candidate{key})")
    elif policy["history"] != "initial set only":
        raise ValueError("Missing history policy")
    return "\n".join([*lines, "    outputs.append(candidate)", "return outputs"])


def plan(packet, source, write, *, decisions=None):
    fields = {"comparison":{"enum":["exact","caseless","trim","trim and ignore case"]},
              "history":{"enum":["initial set only","include emitted values"]},
              "on_match":{"enum":["omit","include only matches","try numbered alternatives","other"]},
              "order":{"enum":["original then number","number then original","number only"]},
              "separator":{"type":"string"},"first":{"type":"integer"},"increment":{"type":"integer"}}
    schema = {"type":"object","properties":fields,"required":list(fields),"additionalProperties":False}
    choices = {k:v["enum"] for k,v in fields.items() if "enum" in v}
    raw = write(json.dumps(dict(packet, decisions=choices)),
        "Describe how previously prepared strings interact with the input set. "
        "Choose the comparison key, whether to include earlier outputs in the index, "
        "and the action on a match. For numbered alternatives select component order, "
        "the literal separator between the two components, first number and signed increment. "
        "For other policies leave separator empty and use zeros. Select other when the "
        "choices cannot express the rules.",schema)
    try:
        policy = json.loads(raw)
        if policy["on_match"] == "try numbered alternatives":
            separator = policy["separator"]
            if separator and not any(separator in v for v in packet["requirements"]):
                return None
            if not isinstance(separator, str):
                return None
        body = compose(policy, source)
        if decisions is not None:
            decisions.update(policy)
        return body
    except (ValueError, KeyError, TypeError):
        return None


def grouped(fn,request,infer):
    """Select identity, relation, projection and order independently on nested streams."""
    from .tuple_contracts import nested_sequence
    from .input_coverage import complete_body
    from ...prompt.literal_function_probe import observe_literal_calls
    fields = nested_sequence(fn,request)
    if not fields or len(fn.args.posonlyargs+fn.args.args)!=1 or not isinstance(fn.returns,ast.Name) or fn.returns.id!="list":
        return
    source,spec = next(iter(fields.items()))
    if (spec["items"]["items"].get("type")!="string" or source.startswith("_ks_")
            or source in {"sorted","len","range"}):
        return
    def select(guide,choices):
        schema = {"type":"object","additionalProperties":False,"required":list(choices),
                  "properties":{k:{"enum":v} for k,v in choices.items()}}
        response = infer(guide,json.dumps({"task":request,"operations":choices}),schema)
        if not isinstance(response,dict) or any(response.get(k) not in v for k,v in choices.items()):
            raise ValueError("Missing grouped transform")
        return response
    policy = select("Resolve preprocessing before grouping, then equality, then rendering. "
        "Select other for arbitrary changes, counts or non-string content. Original spelling "
        "means case before folding. Whitespace preprocessing happens before any comparison.",
        {"whitespace":["trim","preserve","other"],"equality":["exact","caseless","other"],
         "spelling":["original","comparison key","other"],
         "representative":["first","last","other"], "empty strings":["keep","drop","other"]})
    if "other" in policy.values():
        return
    policy["comparison"] = {
        ("trim","exact"):"trim", ("trim","caseless"):"trim and ignore case",
        ("preserve","exact"):"exact", ("preserve","caseless"):"caseless"
    }[policy["whitespace"],policy["equality"]]
    policy["display"] = ("trimmed" if policy["whitespace"]=="trim"
                         and policy["spelling"]=="original" else policy["spelling"])
    policy.update(select("Resolve grouping after deduplication. Connected components combine all rows "
        "linked by any chain of shared entries. Global encounter means preserve original order across "
        "all rows. Alphabetical means sort by text. Choose other if requirements extend beyond "
        "these choices. The output is a list of nonempty lists of distinct strings.",
        {"grouping":["connected components","all in one","one per input row","other"],
         "members":["global encounter","alphabetical","other"],
         "groups":["first encountered","alphabetical","other"],"coverage":["complete","other"]}))
    if "other" in policy.values():
        return
    code = complete_body(fn,"",_groups_body(source,policy))
    samples = []
    for data in [[["z","B"],["m","a"],["b"," M "],["a","b"]], [[" v ","V","v",""]],
                 [[],["   "],[]], [["2","1"],["3"," 2"],["a","A"]],[],[["ß"],["SS"]]]:
        samples.append(dict(clause=request,example=fn.name+"("+repr(data)+")",
                            expected=repr(_group_reference(policy,data))))
    rows = observe_literal_calls(code,fn.name,[s["example"] for s in samples],check_types=True)
    if len(rows)!=len(samples) or any(row.observed!=s["expected"] for row,s in zip(rows,samples)):
        raise ValueError("Group traversal does not match set reduction")
    return code,samples,policy


def _groups_body(source,p):
    """Represent membership by edges. Project after the relation has settled."""
    lines = ["_ks_names = {}", "_ks_rows = []", "_ks_edges = {}",
             f"for _ks_row in {source}:", "    _ks_keys = []", "    for _ks_item in _ks_row:"]
    key = {"exact":"","caseless":".casefold()","trim":".strip()",
           "trim and ignore case":".strip().casefold()"}[p["comparison"]]
    lines.append("        _ks_key = _ks_item"+key)
    if p["empty strings"]=="drop":
        lines.extend(["        if not _ks_key:", "            continue"])
    spelling = {"original":"_ks_item","trimmed":"_ks_item.strip()","comparison key":"_ks_key"}[p["display"]]
    if p["representative"]=="first":
        lines.extend(["        if _ks_key not in _ks_names:", "            _ks_names[_ks_key] = "+spelling])
    else:
        lines.append("        _ks_names[_ks_key] = "+spelling)
    lines += ["        _ks_keys.append(_ks_key)"]
    if p["grouping"]=="connected components":
        lines.extend([
            "        _ks_edges.setdefault(_ks_key, [])",
            "        _ks_edges[_ks_key].append(_ks_keys[0])",
            "        _ks_edges[_ks_keys[0]].append(_ks_key)",
            "_ks_labels = {}",
            "for _ks_key in _ks_names:",
            "    if _ks_key in _ks_labels:",
            "        continue",
            "    _ks_pending = [_ks_key]",
            "    _ks_labels[_ks_key] = len(_ks_rows)",
            "    _ks_rows.append([])",
            "    while _ks_pending:",
            "        _ks_current = _ks_pending.pop()",
            "        for _ks_next in _ks_edges[_ks_current]:",
            "            if _ks_next not in _ks_labels:",
            "                _ks_labels[_ks_next] = _ks_labels[_ks_current]",
            "                _ks_pending.append(_ks_next)",
            "for _ks_key in _ks_names:",
            "    _ks_rows[_ks_labels[_ks_key]].append(_ks_names[_ks_key])"])
    elif p["grouping"]=="all in one":
        lines.extend(["if _ks_names:", "    _ks_rows.append(list(_ks_names.values()))"])
    else:
        lines += ["    if _ks_keys:", "        _ks_rows.append(_ks_keys)",
                  "_ks_rows = [[_ks_names[_ks_key] for _ks_key in _ks_names if _ks_key in _ks_group] "
                  "for _ks_group in _ks_rows]"]
    if p["members"]=="alphabetical":
        lines += ["_ks_rows = [sorted(_ks_group) for _ks_group in _ks_rows]"]
    if p["groups"]=="alphabetical":
        lines.append("_ks_rows.sort(key=lambda entry: entry[0])")
    return "\n".join([*lines,"return _ks_rows"])


def _group_reference(p,records):
    """Compare with incremental set union, without walking an adjacency list."""
    names,groups = {},[]
    for row in records:
        members = set()
        for raw in row:
            key = raw.strip() if "trim" in p["comparison"] else raw
            if p["comparison"] in ("caseless","trim and ignore case"):
                key = key.casefold()
            if not key and p["empty strings"]=="drop":
                continue
            members.add(key)
            if key not in names or p["representative"]=="last":
                names[key] = {"original":raw,"trimmed":raw.strip(),"comparison key":key}[p["display"]]
        if not members:
            continue
        if p["grouping"]=="one per input row":
            groups.append(members)
            continue
        hits = [i for i,g in enumerate(groups) if g & members or p["grouping"]=="all in one"]
        for i in reversed(hits):
            members.update(groups.pop(i))
        groups.insert(hits[0] if hits else len(groups),members)
    result = [[v for k,v in names.items() if k in group] for group in groups]
    if p["members"]=="alphabetical":
        result = list(map(sorted,result))
    if p["groups"]=="alphabetical":
        result.sort(key=lambda row:row[0])
    return result
