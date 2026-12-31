"""Typed transformations of key/value streams. No model text is executed.

Each stage consumes the preceding stream. Code generation and observation use
different implementations, with a separate semantic review of the selected plan.
"""
from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Flow:
    owner: str
    field: str
    columns: tuple
    steps: tuple
    bypass: tuple = ()
    updates: tuple = ()


def _object(**properties):
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def _menu(columns, lookups):
    key, value = columns
    choices = {}
    for i, field in enumerate(columns):
        for op in ("sort ascending", "sort descending", "distinct first", "keep positive",
                   "keep nonnegative", "keep nonzero", "keep negative", "absolute value"):
            choices[f"{op} on {field}"] = (op, i, "")
        for table in lookups:
            for op in ("replace once", "follow links until terminal, ValueError on cycle",
                       "require membership", "exclude members"):
                choices[f"{op} on {field} using {table}"] = (op, i, table)
    for op in ("sum", "minimum", "maximum", "count", "last"):
        choices[f"group by {key}, {op} of {value}, first appearance order"] = (op, 1, "")
    for table in lookups:
        for op in ("multiply", "add", "limit", "partition"):
            choices[f"{op} {value} by {table}[{key}]"] = (op, 1, table)
    choices[f"swap {key} and {value}"] = ("swap", 0, "")
    return choices


def quantities(request):
    """Retain the evidence for scalar choices separately from operation names."""
    numbers = {}
    words = "zero one two three four five six seven eight nine ten".split()
    for match in re.finditer(r"(?<![\w.-])(?:-?\d+(?:\.\d+)?|"+"|".join(words)+r")\b", request, re.I):
        text = match[0].lower()
        number = str(words.index(text)) if text in words else text
        numbers.setdefault(number, []).append(request[max(0, match.start()-36):match.end()])
    return numbers


def _literal(text, request):
    if not isinstance(text, str):
        raise ValueError("Expected a literal")
    value = ast.literal_eval(text)
    if text in quantities(request):
        return value
    if type(value) not in (str, int, bool, float) or not re.search(
            r"(?<![\w.-])" + re.escape(text) + r"(?!\w|\.\d)", request):
        raise ValueError("Unsupported source constant")
    return value


def _pairs(rows, request, field):
    pairs = {}
    for row in rows:
        name = row["field"]
        if (not isinstance(name, str) or not name.isidentifier() or name in pairs or name == field
                or not re.search(r"\b" + re.escape(name) + r"\b", request)):
            raise ValueError("Unbound record field")
        pairs[name] = _literal(row["literal"], request)
    return tuple(pairs.items())


def _resolve_stages(labels, choices, columns, request, numbers, infer):
    """Bind related scalar choices together. Never let one lookup set another's policy."""
    from ...prompt.planning_window_service import resolve_fields

    contracts, questions = {}, {}
    text = {"type": "string"}
    for index, label in enumerate(labels):
        op, _, table = choices[label]
        key = f"stage_{index + 1}"
        if op in _REDUCE or op == "aggregate":
            # Don't let the proposed reduction anchor the second interpretation.
            questions[key] = f"How are {columns[1]} values combined for equal {columns[0]} keys?"
            from ...prompt.request_evidence import request_units
            contracts[key] = _object(evidence={"enum":list(request_units(request))},
                                     combine={"enum":[*_REDUCE, "unsupported"]})
        elif op in ("partition", "multiply", "add", "limit"):
            questions[key] = f"Missing key and invalid value policy for {label}"
            contracts[key] = _object(evidence=text, fallback={"enum":[*numbers, "not specified"] + (
                ["KeyError"] if "KeyError" in request else [])},
                invalid_bound={"enum":["ValueError", "unspecified"]})

    def ask(keys, schema, feedback):
        return infer(
            "Resolve each decision from the full request and downstream uses. Cite an exact "
            "excerpt for each. For grouping, sum combines totals, count counts occurrences, "
            "last replaces. For a lookup, quote the missing-key rule and distinguish it from "
            "invalid values. Do not invent defaults.",
            json.dumps(dict(request=request, quantities=numbers,
                            questions={key: questions[key] for key in keys}, corrections=feedback)),
            schema)

    def validate(key, decision):
        quote = decision["evidence"].strip().rstrip(".!?")
        if "combine" in decision:
            if not quote or quote not in request or decision["combine"] not in _REDUCE:
                raise ValueError("Cite the relevant original grouping requirement.")
        elif decision["fallback"] != "KeyError":
            value = decision["fallback"]
            if value not in numbers or quote not in request or value not in quantities(quote):
                raise ValueError("Numeric fallback missing from cited evidence")
        return decision

    return resolve_fields(contracts, ask, validate)


def interpret(fn, request, layout, infer, preserved=()):
    """Select a finite program from the actual signature, then audit its meaning."""
    nested = layout.get("nested_lists", {})
    if len(nested) != 1 or not isinstance(fn.returns, ast.Name) or fn.returns.id != "dict":
        return
    field, columns = next(iter(nested.items()))
    args = fn.args.posonlyargs + fn.args.args
    names = [a.arg for a in args]
    owner = layout["record_argument"]
    if (len(columns) != 2 or len(set(columns)) != 2 or owner not in names
            or any(not isinstance(a.annotation, ast.Name) or a.annotation.id != "dict" for a in args)
            or any(name.startswith("_tc_") or name in {"list","dict","set","min","max","abs","sorted","ValueError"}
                   for name in names)):
        return
    maps = [k for k in names if k != owner]
    choices = _menu(columns, maps)
    literal = {"type":"string"}
    vocabulary = list(dict.fromkeys(word for word in re.findall(r"\b[a-zA-Z_]\w*\b", request)
                                   if word not in {*names, *columns, field}))
    if not vocabulary:
        return
    numbers = quantities(request)
    literals = {"enum":list(numbers)} if numbers else literal
    properties = {"type":"array", "items":_object(field={"enum":vocabulary}, literal=literals)}
    packet = {"request":request, "interface":ast.unparse(fn).splitlines()[0],
              "stream":f"{owner}[{field!r}]", "columns":columns, "lookups":maps}
    metadata = infer(
        "Only describe scalar fields of the containing record. set_on_return assigns literal "
        "field values required on the output. bypass_if_equal encodes only an instruction to "
        "leave an entire record untouched. The item stream is handled separately. "
        "Give bare keys and Python literals. Use [] for absent rules. "
        "Do not treat any failure or per-row rule as a bypass.",
        json.dumps(dict(packet, unchanged_clauses=list(preserved), quantities=numbers)),
        _object(set_on_return=properties, bypass_if_equal=properties))
    if (not isinstance(metadata, dict) or set(metadata) != {"set_on_return", "bypass_if_equal"}
            or any(not isinstance(items, list) or any(
                not isinstance(item, dict) or set(item) != {"field", "literal"}
                or item["field"] not in vocabulary for item in items) for items in metadata.values())):
        return
    # Resolve the reference itself before trusting a predicted value. A bad
    # value must not disable disambiguation or turn shorthand into a new field.
    from ...prompt.request_evidence import scalar_references
    references = scalar_references(request)
    for guard in metadata["bypass_if_equal"]:
        token = guard["field"]
        hint = references.get(token)
        if not hint:
            continue
        fields = {item["field"]: item["literal"] for item in metadata["set_on_return"]}
        candidates = [name for name in hint["fields"] if name in fields]
        if not candidates:
            continue
        linked = infer("Bind the abbreviated condition to a record field. Distinguish a "
                       "literal property name from a shorthand for a property and its value.",
                       json.dumps({"request":request, "condition":token, "output":metadata["set_on_return"]}),
                       _object(property={"enum":[*candidates, token, "ambiguous"]}))
        if not isinstance(linked, dict) or linked.get("property") not in [*candidates, token]:
            return
        if linked["property"] != token:
            guard.update(field=linked["property"], literal=hint["literal"])
    # The audit resolves scalar policies separately from the proposed order.
    # Choose the group boundary here. Derive its measure once alongside
    # related policies, before the independent review of the assembled plan.
    grouping = f"group by {columns[0]}, aggregate {columns[1]}, first appearance order"
    choices[grouping] = ("aggregate", 1, "")
    operators = [name for name, (op, _, _) in choices.items() if op not in _REDUCE]
    schema = _object(stages={"type":"array", "items":_object(
                         effect=literal, operation={"enum":[*operators, "unsupported"]})})
    packet["operator_families"] = {
        "filter": "keep positive (>0), keep nonnegative (>=0), keep negative (<0), keep nonzero, require membership or exclude members",
        "map": "replace once (one hop), follow links until terminal (transitive closure with cycle error), absolute value, swap",
        "reduce": "group by key to combine duplicate values; aggregation policy is chosen separately",
        "order": "sort ascending, sort descending, distinct first",
        "numeric lookup": "add, multiply, limit (discard excess), partition (split into bounded pieces, conserve total, rejects nonpositive bounds)"}
    guide = ("Design only transformations on rows in actual execution order. The outer record "
             "is already handled. Separate each operation, even within a compound sentence. "
             "Read through to the final result before choosing operators. Work backward from "
             "the units of the requested output and emit in dependency order. Include each "
             "effect only once even if a later clause restates its timing. Each stage consumes "
             "the previous stage. First column is key, second is amount. "
             "Describe the effect, then pick the matching operation. Error policies, defaults, "
             "ordering implicit in grouping, and metadata are handled separately, omit them. "
             "Unmatched replacements keep the key. Select unsupported when the required behavior is absent.")
    from .input_coverage import bindings
    required = set(bindings(fn, request)) - {owner}
    for _ in range(2):
        program = infer(guide, json.dumps(packet), schema)
        if not isinstance(program, dict):
            return
        try:
            labels = [s["operation"] for s in program["stages"]]
            reply = {**metadata, "stages":labels}
            # Only cite policies for this revision. A corrected lookup can change the default.
            policies = {}
            if not labels or len(set(labels)) != len(labels):
                raise ValueError("Choose distinct, necessary stages")
            decisions = _resolve_stages(labels, choices, columns, request, numbers, infer)
            steps = []
            for i, label in enumerate(labels):
                op, index, table = choices[label]
                key = f"stage_{i+1}"
                default = None
                if op in _REDUCE or op == "aggregate":
                    op = decisions[key]["combine"]
                    labels[i] = next(k for k,v in choices.items() if v == (op, index, table))
                elif key in decisions:
                    policy = decisions[key]
                    policies[key] = dict(policy, lookup=table)
                    if policy["fallback"] != "KeyError":
                        default = _literal(policy["fallback"], request)
                    if op == "partition" and policy["invalid_bound"] != "ValueError":
                        raise ValueError("Partition requires an explicit invalid bound policy")
                if (op == "partition" or op.startswith("follow")) and "ValueError" not in request:
                    raise ValueError("No declared error policy")
                steps.append((op, index, table, default))
            if len(set(labels)) != len(labels):
                raise ValueError("Duplicate stage after resolving operation semantics")
            if not required.issubset(s[2] for s in steps):
                raise ValueError("A required lookup is unused")
            if len(preserved) > len(metadata["bypass_if_equal"]):
                raise ValueError("Missing record exemption")
            reply["policies"] = policies
            flow = Flow(owner, field, tuple(columns), tuple(steps),
                        _pairs(reply["bypass_if_equal"], request, field),
                        _pairs(reply["set_on_return"], request, field))
        except (TypeError, KeyError, ValueError, SyntaxError, AttributeError) as exc:
            packet.update(issue=str(exc), previous=program)
            continue
        review = infer(
            "Independently audit the proposed program against every requirement. It returns a "
            "copy with the transformed stream as tuples plus set_on_return, except bypass_if_equal "
            "returns the input unchanged. Check ordering, error behavior and metadata. "
            "Give only concrete errors. Use an empty issues array for a complete match.",
            json.dumps({"request":request, "input":packet["stream"], "columns":columns,
                        "semantics":guide, "proposal":reply}),
            _object(issues={"type":"array","items":literal}, complete={"type":"boolean"}))
        if isinstance(review, dict) and review.get("complete") is True and review.get("issues") == []:
            return flow
        if not isinstance(review, dict) or not review.get("issues"):
            return
        packet.update(issue=review["issues"], previous=reply)


_FILTERS = {"keep positive": "> 0", "keep nonnegative": ">= 0", "keep nonzero": "!= 0",
            "keep negative": "< 0"}
_REDUCE = {"sum":"_tc_prev + _tc_v", "minimum":"min(_tc_prev, _tc_v)",
           "maximum":"max(_tc_prev, _tc_v)", "last":"_tc_v", "count":"_tc_prev + 1"}


def emit(flow):
    """Lower stages to ordinary, editable Python with distinct input and output lists."""
    lines = []
    for name, value in flow.bypass:
        lines.extend([f"if {flow.owner}.get({name!r}) == {value!r}:", f"    return {flow.owner}"])
    lines.append(f"_tc_rows = list({flow.owner}[{flow.field!r}])")
    for op, index, table, default in flow.steps:
        col = ("_tc_k", "_tc_v")[index]
        if op.startswith("sort"):
            lines.append(f"_tc_rows.sort(key=lambda row: row[{index}], reverse={op.endswith('descending')})")
            continue
        if op in _REDUCE:
            lines.extend(["_tc_groups = {}", "for _tc_k, _tc_v in _tc_rows:",
                          "    _tc_prev = _tc_groups.get(_tc_k, _tc_v)" if op != "sum" and op != "count"
                          else "    _tc_prev = _tc_groups.get(_tc_k, 0)",
                          "    _tc_groups[_tc_k] = " + _REDUCE[op], "_tc_rows = list(_tc_groups.items())"])
            continue
        lines.append("_tc_next = []")
        if op == "distinct first":
            lines.append("_tc_seen = set()")
        lines.append("for _tc_k, _tc_v in _tc_rows:")
        block = []
        if op in _FILTERS:
            block.extend([f"if not ({col} {_FILTERS[op]}):", "    continue"])
        elif op == "distinct first":
            block.extend([f"if {col} in _tc_seen:", "    continue", f"_tc_seen.add({col})"])
        elif op == "absolute value":
            block.append(f"{col} = abs({col})")
        elif op == "swap":
            block.append("_tc_k, _tc_v = _tc_v, _tc_k")
        elif op == "replace once":
            block.append(f"{col} = {table}.get({col}, {col})")
        elif op.startswith("follow"):
            block.extend(["_tc_path = set()", f"while {col} in {table}:",
                          f"    if {col} in _tc_path:", "        raise ValueError('Cyclic reference')",
                          f"    _tc_path.add({col})", f"    {col} = {table}[{col}]"])
        elif op in ("require membership", "exclude members"):
            test = "not in" if op.startswith("require") else "in"
            block.extend([f"if {col} {test} {table}:", "    continue"])
        else:
            read = f"{table}[_tc_k]" if default is None else f"{table}.get(_tc_k, {default!r})"
            block.append("_tc_size = " + read)
            if op == "partition":
                block.extend(["if _tc_size <= 0:", "    raise ValueError('Expected a positive bound')",
                              "while _tc_v > 0:", "    _tc_piece = min(_tc_v, _tc_size)",
                              "    _tc_next.append((_tc_k, _tc_piece))", "    _tc_v -= _tc_piece"])
            else:
                block.append({"multiply":"_tc_v *= _tc_size", "add":"_tc_v += _tc_size",
                              "limit":"_tc_v = min(_tc_v, _tc_size)"}[op])
        if op != "partition":
            block.append("_tc_next.append((_tc_k, _tc_v))")
        lines.extend("    " + line for line in block)
        lines.append("_tc_rows = _tc_next")
    lines.extend([f"_tc_result = dict({flow.owner})", f"_tc_result[{flow.field!r}] = _tc_rows"])
    lines.extend(f"_tc_result[{key!r}] = {value!r}" for key, value in flow.updates)
    return "\n".join([*lines, "return _tc_result"])


def evaluate(flow, args):
    """Independently execute plan semantics on small controller-owned examples."""
    from ...prompt.literal_function_probe import _TraceWork

    work = _TraceWork()
    record = args[flow.owner]
    if any(record.get(name) == value for name, value in flow.bypass):
        return record
    rows = record[flow.field]
    for op, index, table, default in flow.steps:
        if op in _REDUCE:
            aggregate = {"sum":sum, "minimum":min, "maximum":max, "last":lambda vs:vs[-1], "count":len}[op]
            keys = list(dict.fromkeys(k for k, _ in rows))
            rows = [(k, aggregate([v for key,v in rows if key == k])) for k in keys]
            continue
        if op.startswith("sort"):
            rows = sorted(rows, key=lambda row:row[index], reverse=op.endswith("descending"))
            continue
        output = []
        mapping = args.get(table, {})
        for row in rows:
            cell = row[index]
            if op in _FILTERS:
                if not {"keep positive":cell > 0, "keep nonnegative":cell >= 0,
                        "keep negative":cell < 0, "keep nonzero":cell != 0}[op]:
                    continue
            elif op == "distinct first":
                if any(previous[index] == cell for previous in output):
                    continue
            elif op == "absolute value":
                cell = abs(cell)
            elif op == "swap":
                output.append(row[::-1])
                continue
            elif op == "replace once":
                if cell in mapping:
                    cell = mapping[cell]
            elif op.startswith("follow"):
                for _ in range(len(mapping) + 1):
                    if cell not in mapping:
                        break
                    cell = mapping[cell]
                else:
                    raise ValueError
            elif op in ("require membership", "exclude members"):
                if (cell in mapping) != (op == "require membership"):
                    continue
            else:
                size = mapping.get(row[0], default)
                if size is None:
                    raise KeyError
                if op == "partition":
                    if size <= 0:
                        raise ValueError
                    whole, remainder = divmod(max(cell, 0), size)
                    # Share the observer's resource accounting. Avoid allocating
                    # a model-sized list before checking available work space.
                    for _ in range(int(whole)):
                        work.step()
                        part = (row[0], size)
                        work.account(part)
                        output.append(part)
                    if remainder:
                        output.append((row[0], remainder))
                    continue
                cell = {"add":cell + size, "multiply":cell * size, "limit":min(cell,size)}[op]
            output.append((row[0], cell) if index else (cell, row[1]))
        rows = output
    return {**record, flow.field:rows, **dict(flow.updates)}


def checks(fn, flow, request, preserved=()):
    """Use inputs with independent state, repeated keys, empty streams and map perturbations."""
    from ...prompt.literal_function_probe import TraceUnavailable, observe_literal_calls
    from .input_coverage import complete_body

    parameters = [a.arg for a in fn.args.posonlyargs + fn.args.args]
    tables = {name:{1:2, 2:3, 3:2, 4:1} for name in parameters if name != flow.owner}
    for op, _, table, _ in flow.steps:
        if op.startswith("follow"):
            tables[table] = {1:2, 2:3}
    # Choose ordinary values different from all bypass conditions.
    base = {name: 0 if value else 1 for name, value in flow.bypass}
    rows = [(1,5), (4,2), (1,2), (3,0), (2,-1)]
    samples = []
    def add(sequence, changes=None, fields=None, citation=request):
        record = {"_untouched":9, **base, flow.field:sequence, **(fields or {})}
        args = {**tables, **(changes or {}), flow.owner:record}
        try:
            expected = repr(evaluate(flow, args))
        except TraceUnavailable:
            raise
        except (ValueError, KeyError) as exc:
            expected = type(exc).__name__
        text = fn.name + "(" + ", ".join(repr(args[name]) for name in parameters) + ")"
        if not any(s["example"] == text for s in samples):
            samples.append(dict(example=text, expected=expected, clause=citation))
    add(rows)
    add([])
    add([(7,2), (4,3)])
    add([(3,1), (1,2), (3,3), (2,4)])
    for name in tables:
        for alternate in ({1:2, 2:1}, {1:0}, {1:-1}, {}):
            add([(1,3)], {name:alternate})
    for index, pair in enumerate(flow.bypass):
        add(rows, fields=dict([pair]), citation=preserved[index] if index < len(preserved) else request)
    if preserved and not flow.bypass:
        raise ValueError("No distinguishing bypass input")
    code = complete_body(fn, "", emit(flow))
    observations = observe_literal_calls(code, fn.name, [s["example"] for s in samples], check_types=True)
    if (len(observations) != len(samples)
            or any(row.observed != sample["expected"] for row, sample in zip(observations, samples))
            or not any(row.observed.startswith("{") for row in observations)):
        raise ValueError("Record transformation failed differential verification")
    return code, samples
