"""Conservative source facts for independent iterator-contract reviews."""
import ast

GUIDANCE = (
    'The iterator_binding_audit reports source facts, not a contract verdict. '
    'A first-use list(parameter) or tuple(parameter) snapshot consumes the original iterator once; '
    'later traversals of that rebound snapshot do not consume the original iterator again. '
    'Materializing the entire input once does not by itself violate consume-once. '
    'Still check aliases, later rebindings, and explicit streaming, no-materialization or bounded-memory clauses. '
    'Do not withdraw unrelated findings based on this audit. '
)

def iterator_binding_audit(source, owner):
    """Report a snapshot only when it is the first explicit reference to the input parameter."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, TypeError):
        return []
    functions = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == owner]
    if len(functions) != 1:
        return []
    function = functions[0]
    body = list(function.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]
    snapshot_index = None
    parameters = {a.arg for a in function.args.posonlyargs + function.args.args + function.args.kwonlyargs}
    for index, statement in enumerate(body):
        if not isinstance(statement, ast.Assign) or len(statement.targets) != 1 or not isinstance(statement.targets[0], ast.Name):
            continue
        candidate = statement.targets[0].id
        if candidate not in parameters:
            continue
        # An earlier syntactic reference may consume, alias or rebind the input.
        if any(isinstance(n, ast.Name) and n.id == candidate for earlier in body[:index] for n in ast.walk(earlier)):
            continue
        snapshot_index = index
        break
    if snapshot_index is None:
        return []
    assignment = body[snapshot_index]
    if len(assignment.targets) != 1 or not isinstance(assignment.targets[0], ast.Name):
        return []
    parameter = assignment.targets[0].id
    parameters = {a.arg for a in function.args.posonlyargs + function.args.args + function.args.kwonlyargs}
    call = assignment.value
    if parameter not in parameters or not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
        return []
    constructor = call.func.id
    if constructor not in ('list', 'tuple') or call.keywords or len(call.args) != 1 or not isinstance(call.args[0], ast.Name) or call.args[0].id != parameter:
        return []
    # Any visible shadow makes builtin identity uncertain; never assume it.
    if constructor in parameters:
        return []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)) and node.id == constructor:
            return []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == constructor:
            return []
        if isinstance(node, (ast.Import, ast.ImportFrom)) and any((a.asname or a.name.split('.')[0]) == constructor for a in node.names):
            return []
    later_rebinding = any(isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)) and n.id == parameter for statement in body[snapshot_index+1:] for n in ast.walk(statement))
    return [dict(parameter=parameter, constructor=constructor, first_explicit_input_read_snapshot=True, snapshot_statement_index=snapshot_index,
                 later_rebinding_visible=later_rebinding,
                 fact='The first explicit source reference reads the original input once into a snapshot and rebinds the parameter. Later loads refer to that snapshot until another binding.')]
