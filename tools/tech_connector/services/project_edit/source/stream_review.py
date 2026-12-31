"""Check a string stream against independent scalar and set operations.

No candidate Python is imported. The reviewer receives the request and
proposed semantics but neither predictions nor measured outputs.
"""
import ast
import json
import re
import string


def _transform(text, op, arg):
    plain = {
        "no transformation": lambda: text,
        "lowercase": text.lower, "uppercase": text.upper, "casefold": text.casefold,
        "trim whitespace": text.strip,
        "collapse whitespace": lambda: re.sub(r"\s+", " ", text.strip()),
        "normalize path separators": lambda: text.translate({92: "/"}),
        "remove directory (keep filename)": lambda: text.rpartition("/")[2],
        "remove filename (keep directory)": lambda: "/".join(text.split("/")[:-1]),
        "drop final extension": lambda: text.rpartition(".")[0] if "." in text else text,
        "extension only": lambda: text.split(".")[-1],
        "prepend": lambda: arg + text, "append": lambda: text + arg,
        "fallback when empty": lambda: text if text else arg,
        "trim outside characters": lambda: text.lstrip(arg).rstrip(arg),
        "trim left characters": lambda: text.lstrip(arg),
        "trim right characters": lambda: text.rstrip(arg),
        "before first delimiter": lambda: text.partition(arg)[0],
        "after last delimiter": lambda: text.rpartition(arg)[2],
        "before last delimiter": lambda: text.rpartition(arg)[0] if arg in text else text,
    }
    if op in plain:
        return plain[op]()
    kind, domain = op.removeprefix("replace runs ").split(" ", 1)
    contains = {
        "ASCII letters": string.ascii_letters.__contains__,
        "ASCII digits": string.digits.__contains__,
        "ASCII alphanumeric": lambda c: c.isascii() and c.isalnum(),
        "ASCII word characters": lambda c: c.isascii() and (c.isalnum() or c == "_"),
        "word characters": lambda c: c.isalnum() or c == "_", "whitespace": str.isspace,
    }[domain]
    parts, previous = [], False
    for c in text:
        selected = contains(c) == (kind == "matching")
        if not selected or not previous:
            parts.append(arg if selected else c)
        previous = selected
    return "".join(parts)


def _resolve(items, prior, policy):
    normalize = {"caseless": str.casefold, "exact": lambda s: s, "trim": str.strip,
                 "trim and ignore case": lambda s: s.strip().casefold()}[policy["comparison"]]
    result = []
    for text in items:
        # Search a fresh snapshot rather than maintaining a mutable index.
        values = list(prior)
        if policy["history"] == "include emitted values":
            values.extend(result)
        keys = list(map(normalize, values))
        exists = normalize(text) in keys
        action = policy["on_match"]
        if action == "try numbered alternatives" and exists:
            for index in range(len(keys) + 1):
                digit = str(policy["first"] + index * policy["increment"])
                parts = {"original then number": [text, digit], "number then original": [digit, text],
                         "number only": [digit]}[policy["order"]]
                candidate = policy["separator"].join(parts)
                if normalize(candidate) not in keys:
                    result.append(candidate)
                    break
            else:
                raise ValueError("No progressing alternative")
        elif (action == "include only matches") == exists:
            result.append(text)
    return result


def check(fn, request, tasks, bindings, policy, code, probes, write):
    from ...prompt.literal_function_probe import observe_literal_calls

    args = fn.args.posonlyargs + fn.args.args
    source, = [a.arg for a in args if a.annotation.id == "list"]
    pool, = [a.arg for a in args if a.annotation.id == "set"]
    scalars = {a.arg for a in args if a.annotation.id == "str"}
    if not probes or len(scalars) + 2 != len(args):
        return []
    # Keep the generator's probes. Add duplicates, non-ASCII input, mixed
    # separators, and collisions with both earlier and preexisting values.
    def project(text, values):
        for key in tasks:
            if key not in bindings:
                continue
            op, arg = bindings[key]
            if arg.startswith("$") and arg[1:] in scalars:
                arg = values[arg[1:]]
            elif arg in scalars:
                arg = values[arg]
            text = _transform(text, op, arg)
            if len(text) > 512:
                raise ValueError("Text outside probe bounds")
        return text

    samples = {}
    for probe in probes:
        call = ast.parse(probe["example"], mode="eval").body
        if not isinstance(call, ast.Call) or ast.unparse(call.func) != fn.name:
            return []
        values = {a.arg:ast.literal_eval(v) for a,v in zip(args,call.args)}
        values.update((k.arg,ast.literal_eval(k.value)) for k in call.keywords)
        samples[probe["example"]] = values
    base = dict(values)
    words = ["", "Δ!!", r"z\Sky-42.x.y", "z/Ax", "z/ax", "z/Ax"]
    label = project(words[-1], base)
    for rows, state in [(words, set()), (words, {label.swapcase()}), ([], {label})]:
        trial = dict(base)
        trial[source], trial[pool] = rows, state
        samples[fn.name + "(" + ", ".join(repr(trial[a.arg]) for a in args) + ")"] = trial
    checks = []
    for example, data in samples.items():
        items = [project(x, data) for x in data[source]]
        expected = _resolve(items, data[pool], policy)
        checks.append(dict(example=example, expected=repr(expected), clause=request))
    evidence = observe_literal_calls(code, fn.name, list(samples), check_types=True)
    if not all(ast.literal_eval(row.observed) == ast.literal_eval(test["expected"])
               for row, test in zip(evidence, checks, strict=True)):
        raise ValueError("Execution disagrees with the reference evaluator")
    # A differential test checks code generation, not interpretation. Require
    # a separate coverage judgment for all source steps.
    assigned = {}
    for key, task in tasks.items():
        operation = bindings.get(key)
        assigned[key] = {"source":task, "owner":"collection"} if (
            not operation or operation[0] == "no transformation") else {"source":task,"element":operation}
    packet = dict(request=request, steps=assigned,
                  collection={"decision":policy, "index":"private copy of input keys",
                              "order":"input order", "writes":"only private state and new result",
                              "output":"one original or alternative per input" if
                              policy["on_match"] == "try numbered alternatives" else "filtered values"})
    fields = {k:{"enum":["covered","missing","contradicted"]} for k in tasks}
    reply = write(json.dumps(packet),
        "Audit each instruction against the proposed operations, their order and collection "
        "policy. For owner collection, evaluate the collection object including state, "
        "cardinality, comparison and order. Report covered, missing or contradicted for each step.",
        {"type":"object","additionalProperties":False,"properties":fields,"required":list(fields)})
    if json.loads(reply) != dict.fromkeys(tasks, "covered"):
        return []
    return checks
