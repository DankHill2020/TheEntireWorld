"""Closed, composable expression vocabulary for string transformations."""
from __future__ import annotations

import json
import re


def recursive_body(fn, request, write, probes=()):
    """Keep recursion state out of the public interface. The model supplies the traversal."""
    import ast
    import textwrap
    from .tuple_contracts import text_inputs, _fragment
    from .input_coverage import complete_body
    from ...prompt.request_evidence import syntax_examples
    if not text_inputs(fn) or not re.search(r"\b(?:recurs\w+|cycles?|cyclic)\b",request,re.I):
        return
    params = fn.args.posonlyargs + fn.args.args
    if len(params)!=2 or any(p.arg in ("visit","active","fragment") for p in params):
        return
    text, = [p.arg for p in params if p.annotation.id=="str"]
    lookup, = [p.arg for p in params if p.annotation.id=="dict"]
    signature = "def visit(fragment: str, active: list) -> str:"
    response = write(json.dumps({"request":request, "notation":syntax_examples(request),
        "available mapping":lookup, "implementation":signature}),
        "Write this single Python helper inside the existing function. No imports, comments, tests or "
        "other definitions. Process fragment with one left-to-right while loop and a list of output "
        "parts. Read escape syntax before tokens. Respect every stated rule on characters, delimiters, "
        "missing data and exceptions. Keep original spans by slicing. Use explicit membership tests "
        "and only recurse on an existing value with visit(value, active + [key]). Test active first. "
        "Use built-in annotations, .find, .isascii, explicit loops and ''.join. No regular expressions. "
        "NEVER call .get or recurse into an absent item. Use if key not in the supplied mapping "
        "then handle the absence directly, elif key in active, else visit the mapped value. "
        "Do not introduce new reasons to raise.")
    body = _fragment(response)
    if not body.startswith("def "):
        body = signature+"\n"+textwrap.indent(body,"    ")
    try:
        node, = ast.parse(body).body
    except (ValueError,SyntaxError):
        return
    if (not isinstance(node,ast.FunctionDef) or node.name!="visit" or node.decorator_list
            or [a.arg for a in node.args.args]!=["fragment","active"] or node.args.defaults
            or node.args.posonlyargs or node.args.kwonlyargs or node.args.vararg or node.args.kwarg):
        return
    template = ast.parse(signature+" pass").body[0]
    node.args,node.returns = template.args, template.returns
    def render(helper):
        return complete_body(fn,ast.unparse(helper),f"return visit({text}, [])")
    def observations(helper):
        from ...prompt.literal_function_probe import observe_literal_calls
        results = []
        for probe in probes:
            try:
                row, = observe_literal_calls(render(helper),fn.name,[probe["example"]],check_types=True)
                results.append(row.observed == probe["expected"])
            except (ValueError,TypeError,IndexError,KeyError,ArithmeticError,RecursionError):
                results.append(None)
        return results
    return render(separate_defaults(node,request,lookup,write,observations))


def separate_defaults(fn, request, lookup, write, observations):
    """Factor eager default arguments from recursive calls. Ask which paths actually recurse."""
    import ast
    from ...prompt.planning_window_service import choose_fields
    # Only split a pure lookup with a named key. Expressions with effects
    # cannot safely move across the call boundary.
    calls = []
    for call in ast.walk(fn):
        if (not isinstance(call,ast.Call) or not isinstance(call.func,ast.Name)
                or call.func.id!=fn.name or len(call.args)!=2 or call.keywords):
            continue
        read = call.args[0]
        if (isinstance(read,ast.Call) and isinstance(read.func,ast.Attribute) and read.func.attr=="get"
                and isinstance(read.func.value,ast.Name) and read.func.value.id==lookup
                and len(read.args)==2 and not read.keywords and isinstance(read.args[0],ast.Name)
                and not any(isinstance(n,(ast.Call,ast.NamedExpr,ast.Await)) for n in ast.walk(read.args[1]))):
            calls.append(call)
    if not calls:
        return fn
    # Do not ask the author to judge its own implementation. Compare each
    # isolated alternative against private, pre-generation probes. Preserve
    # every previous success and refuse untraceable alternatives.
    import copy
    previous = observations(fn)
    for call in calls:
        if False not in previous:
            break
        read = call.args[0]
        key, fallback = read.args
        container = read.func.value
        found = ast.Subscript(container,key,ast.Load())
        descend = ast.Call(call.func,[found,call.args[1]],[])
        branch = ast.IfExp(ast.Compare(key,[ast.In()],[container]),descend,fallback)
        alternative = copy.deepcopy(fn,{id(call):branch})
        after = observations(alternative)
        if (None not in after and all(b for a,b in zip(previous,after) if a)
                and any(b for a,b in zip(previous,after) if a is False)):
            # This copy no longer shares call identities with the original.
            return alternative
    return fn


def _calls():
    unary = {
        "no transformation": "value",
        "lowercase": "value.lower()", "uppercase":"value.upper()",
        "casefold":"value.casefold()", "trim whitespace":"value.strip()",
        "collapse whitespace":"' '.join(value.split())",
        "normalize path separators":r"value.replace('\\', '/')",
        "remove directory (keep filename)":"value.rsplit('/', 1)[-1]",
        "remove filename (keep directory)":"value.rpartition('/')[0]",
        "drop final extension":"value.rsplit('.', 1)[0]",
        "extension only":"value.rpartition('.')[-1]",
    }
    binary = {
        "prepend":"{arg} + value", "append":"value + {arg}",
        "fallback when empty":"value or {arg}",
        "trim outside characters":"value.strip({arg})",
        "trim left characters":"value.lstrip({arg})",
        "trim right characters":"value.rstrip({arg})",
        "before first delimiter":"value.split({arg}, 1)[0]",
        "after last delimiter":"value.rsplit({arg}, 1)[-1]",
        "before last delimiter":"value.rsplit({arg}, 1)[0]",
    }
    for chars,pattern in [
        ("ASCII letters","A-Za-z"),("ASCII digits","0-9"),("ASCII alphanumeric","A-Za-z0-9"),
        ("ASCII word characters","A-Za-z0-9_"),("whitespace",r"\s"),("word characters",r"\w")]:
        for suffix,negate in [("matching ",""),("outside ","^")]:
            pattern_text = "[" + negate + pattern + "]+"
            binary["replace runs " + suffix + chars] = "re.sub(" + repr(pattern_text) + ", {arg}, value)"
    return unary,binary


def plan(request, tasks, scalars, write, *, bindings=None):
    """Keep literal strings and parameter references distinct throughout translation."""
    unary,binary = _calls()
    names = list(unary) + list(binary) + ["unsupported"]
    choice = {"type":"object","additionalProperties":False,
              "properties":{"operation":{"enum":names},
                            "argument":{"type":"string"}},
              "required":["operation","argument"]}
    # A comparison, tie break or output invariant cannot be implemented
    # by changing a single display value. Preserve it for the collection pass.
    transform = {}
    for key, instruction in tasks.items():
        if re.match(r"(?i)^(?:preserve|compare|match|disambiguate|deduplicate|sort|"
                    r"order|rank|choose|pick|return|emit|reject|skip|ignore|group)\b",instruction):
            continue
        transform[key] = instruction
    if not transform:
        raise ValueError("No element transformation")
    from ...prompt.planning_window_service import resolve_fields

    unused = {}

    def ask(keys, schema, errors):
        packet = dict(request=request, steps={k:transform[k] for k in keys}, parameters=scalars,
                      unary=list(unary), with_argument=list(binary))
        if errors:
            packet["correct"] = errors
        if len(keys) == 1 and keys[0] in unused:
            key = keys[0]
            # Retain grounded data and change the action domain, instead of
            # repeating the whole choice with the same invalid combinations.
            arg = unused[key]
            schema = {"type":"object","additionalProperties":False,
                      "properties":{"operation":{"enum":[*binary,"unsupported"]}},
                      "required":["operation"]}
            packet = {"context":request, "operation to select":transform[key],
                      "bound operand":arg, "available actions":binary}
            selected = json.loads(write(json.dumps(packet),
                "Select just the operation for the indicated instruction and its supplied operand. "
                "Use unsupported if none can implement it.",schema))
            return {"operation":selected.get("operation"),"argument":arg}
        reply = write(json.dumps(packet),
            "Select the independent text operation for each step IN ORDER. For context, goals, "
            "comparison-only rules and cross-item decisions select no transformation. Preserve "
            "spelling unless explicitly transforming it. Use unsupported for an unlisted transformation. "
            "Argument is a literal string without quotes, or $parameter for a named input. "
            "Leave argument empty for unary operations. All results flow into the next step.",schema)
        return json.loads(reply)

    def bind(key, row):
        op, arg = row["operation"], row["argument"]
        if bindings is not None:
            bindings[key] = (op, arg)
        if op in unary:
            if arg:
                if arg in transform[key] or (arg.startswith("$") and arg[1:] in scalars):
                    unused[key] = arg
                raise ValueError(f"{op} cannot take {arg!r}. Select a matching operation with_argument or clear the argument.")
            return unary[op]
        elif op in binary:
            if arg.startswith("$") and arg[1:] in scalars:
                operand = arg[1:]
            elif arg in scalars:
                operand = arg
            elif arg and arg in request:
                operand = repr(arg)
            else:
                raise ValueError("Unbound literal or parameter")
            return binary[op].format(arg=operand)
        return None

    selected = resolve_fields(dict.fromkeys(transform,choice), ask, bind)
    if None in selected.values():
        raise ValueError("Unsupported text transformation")
    return {key:selected.get(key,"value") for key in tasks}
