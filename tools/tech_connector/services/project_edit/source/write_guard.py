"""Isolate a single conditional write for a blind review of its eligibility rule."""
import ast
import copy


def complete_rejections(source, name, request, infer):
    """Resolve missing negative paths independently of a writer's success paths.

    Only consider terminal conditional writes. Preserve surrounding branches and
    only offer exception types that the user explicitly named.
    """
    import re
    from ...prompt.request_evidence import mask_literals, precondition_contract
    from ...prompt.planning_window_service import choose_fields

    contract = precondition_contract(request)
    if not contract or not contract["failure_clauses"]:
        return source
    errors = sorted(set(re.findall(r"\b[A-Z]\w*Error\b",
                                   mask_literals(" ".join(contract["failure_clauses"]))))
                    & {"ValueError", "KeyError", "IndexError", "TypeError", "RuntimeError",
                       "LookupError", "PermissionError", "OverflowError"})
    if not errors:
        return source
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    if len(tree.body)!=1 or not isinstance(tree.body[0],ast.FunctionDef) or tree.body[0].name!=name:
        return source
    nodes, situations = {}, {}
    def inspect(block, path):
        for node in block:
            if isinstance(node, (ast.For, ast.While)):
                inspect(node.body, [*path, ast.unparse(node).splitlines()[0]])
            elif isinstance(node, ast.If):
                test = ast.unparse(node.test)
                if (node is block[-1] and not node.orelse and
                        any(isinstance(s,(ast.Assign,ast.Delete,ast.AugAssign)) for s in node.body)
                        and all(isinstance(s,(ast.Assign,ast.Delete,ast.AugAssign)) for s in node.body)):
                    key = f"line_{node.lineno}"
                    nodes[key] = node
                    situations[key] = dict(scope=path, forbidden_when=f"not ({test})",
                                           guarded_writes=[ast.unparse(s) for s in node.body])
                inspect(node.body,[*path,test])
                inspect(node.orelse,[*path,f"not ({test})"])
    inspect(tree.body[0].body, [])
    if not nodes:
        return source
    outcomes = choose_fields(infer,
        "Read the original rules. For each candidate missing branch, what must happen if its "
        "condition fails? Select the named exception only for a required explicit rejection. "
        "Choose keep for unrelated conditions or intentional no-ops. Use unresolved if unclear.",
        dict(request=request, contract=contract, situations=situations, declaration=source),
        {key:["keep", *errors, "unresolved"] for key in nodes})
    if "unresolved" in outcomes.values():
        raise ValueError("Unresolved rejection policy")
    if all(v=="keep" for v in outcomes.values()):
        return source
    for key, outcome in outcomes.items():
        if outcome!="keep":
            nodes[key].orelse = [ast.Raise(exc=ast.Call(
                func=ast.Name(id=outcome, ctx=ast.Load()),
                args=[ast.Constant(value="Precondition failed: "+ast.unparse(nodes[key].test))],
                keywords=[]), cause=None)]
    return ast.unparse(tree)+"\n"


def isolate(source):
    tree = ast.parse(source)
    choices = []
    for loop in ast.walk(tree):
        if not isinstance(loop, ast.For):
            continue
        tail = loop.body[-1]
        if not (isinstance(tail, ast.If) and not tail.orelse and len(tail.body) == 1):
            continue
        action = tail.body[0]
        if not (isinstance(action, ast.Assign) and len(action.targets) == 1
                and isinstance(action.targets[0], ast.Subscript)):
            continue
        guards = [tail.test]
        for prior in reversed(loop.body[:-1]):
            if not (isinstance(prior, ast.If) and not prior.orelse and len(prior.body) == 1
                    and isinstance(prior.body[0], ast.Continue)):
                break
            guards.append(prior.test)
        if any(isinstance(n, (ast.NamedExpr,ast.Await,ast.Yield)) for guard in guards for n in ast.walk(guard)):
            continue
        choices.append((loop,guards))
    if len(choices) != 1:
        return
    loop,guards = choices[0]
    write = loop.body[-1]
    # A missing condition often means its operand is also absent from the
    # proposed write. Derive scope from the enclosing declaration as well.
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    owner = parents.get(loop)
    while owner and not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        owner = parents.get(owner)
    params = set()
    if isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
        params.update(a.arg for a in owner.args.posonlyargs + owner.args.args + owner.args.kwonlyargs)
    bindings = sorted(params | {n.id for expr in [*guards,write.body[0]] for n in ast.walk(expr)
                                if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load)})
    context = {"write":ast.unparse(write.body[0]),"symbols":bindings,
               "preceding_context":ast.unparse(ast.Module(body=loop.body[:-len(guards)], type_ignores=[])),
               "loop":ast.unparse(loop).splitlines()[0]}
    target = write.body[0].targets[0]
    if not isinstance(target.value,ast.Name):
        return

    def replace(condition, policy):
        if policy not in ("replace", "insert only", "update only"):
            return
        if isinstance(condition,str) and condition.startswith("`") and condition.endswith("`"):
            condition = condition[1:-1]
        try:
            test = ast.parse(condition.strip(),mode="eval").body
        except (SyntaxError,AttributeError,RecursionError,ValueError):
            return
        if not isinstance(test,(ast.Name,ast.Compare,ast.BoolOp,ast.UnaryOp)):
            return
        if any(isinstance(n,(ast.Call,ast.Attribute,ast.NamedExpr,ast.Lambda))
               or (isinstance(n,ast.Name) and (n.id not in bindings or n.id == target.value.id))
               for n in ast.walk(test)):
            return
        corrected = copy.deepcopy(write)
        if policy != "replace":
            membership = ast.Compare(left=target.slice,
                ops=[ast.NotIn() if policy == "insert only" else ast.In()],comparators=[target.value])
            test = ast.BoolOp(op=ast.And(), values=[test,membership])
        corrected.test = test
        loop.body[-len(guards):] = [corrected]
        return ast.unparse(tree)
    return context,replace
