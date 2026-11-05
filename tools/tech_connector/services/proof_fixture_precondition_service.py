"""Detect an explicitly conflicting None fixture without executing candidate code."""
from __future__ import annotations
import ast
import re


def rejection_fixture_conflicts(source: str, generated_files: list[tuple[str,str,str]], request: str) -> list[str]:
    """Reject only a proven exception-type conflict in a single callable task.

    This checks request-derived input preconditions, not domain output oracles.
    Unknown fixtures, ambiguous owners and unsupported control flow are retained.
    """
    rules=re.findall(r"\breject\s+`?([A-Za-z_]\w*)\s*(?:=|is)\s*None`?\s+with\s+([A-Za-z_]\w*Error)\b",request,re.I)
    if not rules:return []
    try:
        functions=[n for _,_,text in generated_files for n in ast.parse(text).body if isinstance(n,ast.FunctionDef)]
        tree=ast.parse(source)
    except SyntaxError:return []
    if len(functions)!=1:return []
    owner=functions[0];parameters=[a.arg for a in owner.args.posonlyargs+owner.args.args]
    aliases={owner.name}|{a.asname or a.name for n in tree.body if isinstance(n,ast.ImportFrom) for a in n.names if a.name==owner.name}
    result=[];unknown=object()
    for method in ast.walk(tree):
        if not isinstance(method,ast.FunctionDef) or not method.name.startswith('test_'):continue
        if any(isinstance(n,(ast.If,ast.For,ast.While,ast.Try,ast.FunctionDef)) for statement in method.body for n in ast.walk(statement)):continue
        values={}
        for statement in method.body:
            if isinstance(statement,ast.Assign) and len(statement.targets)==1 and isinstance(statement.targets[0],ast.Name):
                try:values[statement.targets[0].id]=ast.literal_eval(statement.value)
                except (ValueError,TypeError):values.pop(statement.targets[0].id,None)
            if not isinstance(statement,ast.With):continue
            for item in statement.items:
                context=item.context_expr
                if not (isinstance(context,ast.Call) and isinstance(context.func,ast.Attribute) and context.func.attr in {'assertRaises','assertRaisesRegex'} and context.args and isinstance(context.args[0],ast.Name)):continue
                expected=context.args[0].id
                for call in (n for body in statement.body for n in ast.walk(body) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id in aliases):
                    arguments=dict(zip(parameters,call.args));arguments.update({k.arg:k.value for k in call.keywords if k.arg})
                    for parameter,exception in rules:
                        expression=arguments.get(parameter)
                        if expression is None or expected==exception:continue
                        if isinstance(expression,ast.Name):value=values.get(expression.id,unknown)
                        else:
                            try:value=ast.literal_eval(expression)
                            except (ValueError,TypeError):value=unknown
                        if value is None:
                            result.append(f"{method.name}: conflicting invalid fixture: {parameter}=None violates a separate {exception} rule while this test expects {expected}. Keep {parameter} non-None to isolate the intended rejection; do not assume exception precedence.")
    return list(dict.fromkeys(result))
