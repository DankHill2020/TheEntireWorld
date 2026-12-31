"""Reusable directed walk operations for user-selected adjacency lists.

A frame machine emits Python; a separate recursive visitor checks its ordering
and error semantics on small synthetic structures before the normal edit gates.
"""
import ast

_RESERVED = set("stack active done output root node cursor children child set list sorted ValueError KeyError".split())


def signature(fn):
    if not fn or not isinstance(fn.returns, ast.Name) or fn.returns.id not in {"list","tuple"}:
        return {}
    args = fn.args
    if args.defaults or args.kwonlyargs or args.vararg or args.kwarg:
        return {}
    types = {}
    for param in args.posonlyargs + args.args:
        hint = param.annotation
        if isinstance(hint, ast.Subscript):
            hint = hint.value
        if param.arg in _RESERVED or not isinstance(hint, ast.Name):
            return {}
        types[param.arg] = hint.id
    if sorted(types.values()) not in (["dict"], ["dict","list"], ["dict","list","set"]):
        return {}
    return {value:key for key,value in types.items()}


def operators(fn):
    types = signature(fn)
    if not types:
        return {}
    graph = types["dict"]
    opts = {
        "direction": [f"follow values in {graph}", f"follow reverse links in {graph}"],
        "start": [f"all keys of {graph}"],
        "emit": ["on entry before children", "on exit after children", "leaf nodes only"],
        "siblings": ["original order", "reverse order", "sorted ascending"],
        "revisit": ["once per node","once per path"],
        "cycle": ["ignore edge", "raise ValueError", "raise KeyError"],
        "missing": ["ignore node", "treat as leaf", "raise ValueError", "raise KeyError"],
    }
    if "list" in types:
        opts["start"].append(f"only from {types['list']}")
    if "set" in types:
        opts["members"] = ["prune entire branch", "hide node but visit children", "show only members"]
    return opts


def bind(fn, request):
    """Resolve explicit relations before exposing the remaining tool choices."""
    from ...prompt.role_order import first_role

    options = operators(fn)
    if not options:
        return {}
    order = first_role(request, {
        "parent": {"parent", "parents", "ancestor", "ancestors", "owner", "owners", "container", "containers"},
        "child": {"child", "children", "descendant", "descendants", "subtree", "subtrees",
                  "dependency", "dependencies", "prerequisites", "prerequisite"},
    })
    if order:
        options["emit"] = ["on entry before children" if order == "parent" else "on exit after children"]
    else:
        # Container annotations describe storage. Only offer this operation with
        # evidence of an edge relation in the request or mapping declaration.
        import re
        from ...prompt.request_evidence import mask_literals
        relation = mask_literals(request) + " " + signature(fn)["dict"].replace("_", " ")
        if not re.search(r"\b(?:adjacency|edges?|graph|subtrees?|tree|hierarch(?:y|ies)|"
                         r"prerequisites?|dependenc(?:y|ies)|children|descendants?|neighbou?rs?)\b",
                         relation, re.I):
            return {}
    from ...prompt.request_evidence import bind_conditional_choices
    explicit = bind_conditional_choices(
        request, options,
        {"cycle": {"cycle", "cycles", "cyclic"}, "missing": {"missing", "absent", "unknown"}},
        {f"raise {error}": {f"{verb} {error.lower()}" for verb in ("raise", "throw")}
         for error in ("ValueError", "KeyError")})
    options.update({k: [v] for k, v in explicit.items()})
    return options


def contract(options, units):
    fields = {"evidence": {"enum": units},
              **{k: {"enum": v} for k, v in options.items() if len(v) > 1},
              "supported": {"type": "boolean"}}
    return {"type":"object","properties":fields,"additionalProperties":False,"required":list(fields)}


def packet(fn, request, options):
    import json
    prompt = ("Bind the request to a depth-first walk returning node identifiers from an adjacency list. "
              "Single choices are fixed. Choose only the remaining fields. Follow the listed links "
              "and their original sequence unless the request specifies a different relation or order. "
              "A visit once per node emits each identifier at most once across the entire walk. "
              "Once per path repeats the identifier on each route reaching it. A cycle is a link "
              "back to active work. A missing reference points to an absent key. Read the complete "
              "exception clause for both fields, including coordinated alternatives. Exception "
              "messages include the node. "
              "The start option chooses entry points. The members action applies to the set argument. "
              "Cite an ordering requirement. Set supported=false for unrelated or unsupported behavior.")
    return (prompt, request + "\n\nInterface: " + ast.unparse(fn.args)
            + "\nTool options:\n" + json.dumps(options, separators=(",",":")))


def unpack(fn, units, reply, options):
    if not isinstance(reply, dict) or reply.get("supported") is not True or reply.get("evidence") not in units:
        raise ValueError("Walk not supported")
    plan = {key: labels[0] if len(labels) == 1 else reply.get(key) for key, labels in options.items()}
    validate(fn, plan)
    return plan


def check_effects(fn, request, plan, options, infer):
    """Check observable behavior separately from the selected traversal mechanics."""
    from ...prompt.request_evidence import conditional_outcomes
    from ...prompt.planning_window_service import attributed_effects

    effects = {"once per node":"A shared identifier appears once overall",
               "once per path":"A shared identifier repeats on each route",
               "ignore edge":"Skip the cyclic link",
               "ignore node":"Omit the absent identifier and keep going",
               "treat as leaf":"Include the absent identifier without descendants",
               "raise ValueError":"Stop with ValueError",
               "raise KeyError":"Stop with KeyError",
               "prune entire branch":"Skip the member and everything under it",
               "hide node but visit children":"Skip only the member",
               "show only members":"Include only members in the output"}
    choices = {k:v for k,v in options.items() if len(v)>1 and all(x in effects for x in v)}
    if choices:
        context = {"request":request, "interface":ast.unparse(fn.args),
                   "situations": {k: v for k,v in {
                       "members": f"What happens to a node in {signature(fn).get('set')} and its descendants?",
                       "revisit": "What if distinct paths reach the same node?",
                       "cycle": "What if a link leads back to an active ancestor?",
                       "missing": "What if a referenced identifier is absent from the graph?"
                   }.items() if k in choices},
                   "condition_effects":conditional_outcomes(request)}
        answers = attributed_effects(infer, context, choices, effects)
        plan = {**plan,**answers}
    validate(fn,plan)
    return plan


def validate(fn, plan):
    opts = operators(fn)
    if (not opts or not isinstance(plan, dict) or opts.keys() != plan.keys()
            or any(plan[key] not in labels for key, labels in opts.items())):
        raise ValueError("Unsupported traversal")
    return signature(fn)


def emit(fn, plan):
    types = validate(fn, plan)
    graph = types["dict"]
    starts = types.get("list") if plan["start"].startswith("only") else f"list({graph})"
    handling = plan.get("members")
    lines = ["output = []", "active = set()", "done = set()", f"for root in {starts}:",
             "    stack = [(root, None, 0)]", "    while stack:", "        node, children, cursor = stack.pop()"]
    def put(level, text):
        lines.append("    " * (2 + level) + text)
    def publish(level):
        if handling in ("hide node but visit children", "show only members"):
            op = "not in" if handling.startswith("hide") else "in"
            put(level, f"if node {op} {types['set']}:")
            level += 1
        put(level,"output.append(node)")
    def guard(condition, action):
        put(0,"if " + condition + ":")
        put(1,action + "(node)" if action.startswith("raise") else "continue")
    # Resume the parent after each child. Never reorder the source to feed a LIFO stack.
    put(0,"if children is not None:")
    put(1,"if cursor < len(children):")
    put(2,"stack.append((node, children, cursor + 1))")
    put(2,"stack.append((children[cursor], None, 0))")
    put(2,"continue")
    put(1,"active.discard(node)")
    if plan["revisit"] == "once per node":
        put(1,"done.add(node)")
    if plan["emit"].startswith("on exit"):
        publish(1)
    put(1,"continue")
    if handling == "prune entire branch":
        guard(f"node in {types['set']}", "")
    if plan["revisit"] == "once per node":
        guard("node in done", "")
    guard("node in active", plan["cycle"])
    if plan["missing"] != "treat as leaf":
        guard(f"node not in {graph}", plan["missing"])
    put(0, "active.add(node)")

    if plan["direction"].startswith("follow reverse"):
        put(0,f"children = [child for child in {graph} if node in {graph}[child]]")
    else:
        put(0,f"children = {graph}.get(node, [])")
    if plan["emit"] == "leaf nodes only":
        put(0,"if not children:")
        publish(1)
    elif plan["emit"].startswith("on entry"):
        publish(0)
    if plan["siblings"] == "sorted ascending":
        put(0, "children = sorted(children)")
    elif plan["siblings"] == "reverse order":
        put(0, "children = children[::-1]")
    put(0, "stack.append((node, children, 0))")
    lines.append("return " + ("tuple(output)" if fn.returns.id == "tuple" else "output"))
    return "\n".join(lines)


def visit(plan, graph, starts, members):
    result, visited = [], set()
    def walk(item, ancestors):
        if plan.get("members") == "prune entire branch" and item in members:
            return
        if plan["revisit"] == "once per node" and item in visited:
            return
        condition = "cycle" if item in ancestors else "missing" if item not in graph else None
        if condition and plan[condition] != "treat as leaf":
            if plan[condition].startswith("raise"):
                raise {"raise ValueError":ValueError, "raise KeyError":KeyError}[plan[condition]](item)
            return
        links = graph.get(item, ())
        if plan["direction"].startswith("follow reverse"):
            links = [k for k, v in graph.items() if item in v]
        visible = not (plan.get("members") == "hide node but visit children" and item in members
                       or plan.get("members") == "show only members" and item not in members)
        if visible and plan["emit"] == "on entry before children":
            result.append(item)
        if plan["siblings"] == "reverse order":
            links = links[::-1]
        elif plan["siblings"] == "sorted ascending":
            links = sorted(links)
        for link in links:
            walk(link, ancestors | {item})
        if visible and (plan["emit"] == "on exit after children" or
                        plan["emit"] == "leaf nodes only" and not links):
            result.append(item)
        visited.add(item)
    for entry in graph if plan["start"].startswith("all") else starts:
        walk(entry, set())
    return result


def checks(fn, plan, clause):
    validate(fn, plan)
    result = []
    for graph, starts, members in [
            ({0:[2,1],1:[4],2:[4],3:[],4:[],5:[6],6:[]},[0,5,3,0],{5}),
            ({0:[1],1:[0]},[0],{2}),
            ({0:[1],1:[3]},[0],{2}),
            ({0:[2],1:[2],2:[],3:[3]},[1,0],{2})]:
        data = {"list":starts, "set":members, "dict":graph}
        try:
            value = visit(plan, graph, starts, members)
            expected = repr(value if fn.returns.id == "list" else tuple(value))
        except (KeyError, ValueError) as exc:
            expected = type(exc).__name__
        arg_names = fn.args.posonlyargs + fn.args.args
        roles = {v:k for k,v in signature(fn).items()}
        example = fn.name + repr(tuple(data[roles[a.arg]] for a in arg_names))
        result.append(dict(clause=clause, example=example, expected=expected))
    return result
