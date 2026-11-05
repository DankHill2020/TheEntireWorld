"""Reject vacuous fixtures for a copy of state when separate work is empty."""
import ast

def literal_collection(expression):
    try:node=ast.parse(expression,mode='eval').body
    except (TypeError,SyntaxError):return None
    if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id in {'iter','single_pass'} and len(node.args)==1 and not node.keywords:node=node.args[0]
    try:value=ast.literal_eval(node)
    except (TypeError,ValueError):return None
    return value if isinstance(value,(dict,list,tuple,set)) else None

def nonvacuous_copy_probe_error(rows, rule):
    if not rule:return ''
    source=rule['source_parameter'];empty=rule['empty_parameters']
    for row in rows:
        if not isinstance(row,dict) or row.get('raises')!='':continue
        arguments=row.get('arguments') or {}
        value=literal_collection(arguments.get(source,''))
        if value is None or not value:continue
        if all((item:=literal_collection(arguments.get(name,''))) is not None and not item for name in empty):return ''
    return ('Empty-work copy proof needs at least one valid success probe with nonempty '+source+' and empty '+', '.join(empty)+'. An empty source cannot detect losing its data. Choose original-contract-valid input contents; do not change the reference, production code, or expected outcomes.')
