"""Link verified ORIGINAL helper definitions into an independent reference namespace."""
from __future__ import annotations
import ast,copy,json,re

def freeze_reference_imports(response: str, snapshots: list[dict[str,str]], owner: str) -> str:
    """Replace only verified named imports with original helper definitions.

    :param response: Model reference source or source JSON.
    :param snapshots: Original read-only helper definitions, never candidate bodies.
    :param owner: Independent function receiving local helper definitions.
    :return: Isolated reference source, or unchanged input if no verified match exists.
    """
    try:
        try:payload=json.loads(response);source=payload['source']
        except (ValueError,KeyError,TypeError):payload=None;source=re.sub(r'^```(?:python|py)?\s*\n|\n?```$','',response.strip())
        tree=ast.parse(source);functions=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name==owner]
        if len(functions)!=1:return response
        definitions={}
        for snapshot in snapshots:
            for node in ast.parse(snapshot['original_definitions']).body:
                if isinstance(node,ast.FunctionDef):definitions[(snapshot['module'],node.name)]=node
        linked={}
        class Link(ast.NodeTransformer):
            def visit_ImportFrom(self,node):
                remaining=[]
                for alias in node.names:
                    definition=definitions.get((node.module,alias.name)) if not node.level else None
                    if definition is None or alias.asname not in (None,alias.name):remaining.append(alias)
                    else:linked[alias.name]=copy.deepcopy(definition)
                if remaining:node.names=remaining;return node
                return None
        Link().visit(tree)
        if not linked:return response
        function=functions[0];index=1 if ast.get_docstring(function,clean=False) is not None else 0
        function.body[index:index]=list(linked.values())
        rendered=ast.unparse(ast.fix_missing_locations(tree))+'\n'
        if payload is not None:payload['source']=rendered;return json.dumps(payload)
        return rendered
    except (SyntaxError,ValueError,TypeError,KeyError):return response
