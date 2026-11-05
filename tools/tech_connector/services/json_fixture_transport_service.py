"""Lossless JSON literal transport for model-selected test inputs."""
from __future__ import annotations
import ast
import math
from typing import Any

def json_probe_rows(rows: Any) -> tuple[list[dict],list[str]]:
    """Convert only selected fixture values to safe Python literal expressions.

    :param rows: Model probe list; no expected results or source algorithms.
    :return: Equivalent fixture expressions, or explicit transport errors.
    """
    if not isinstance(rows,list): return [],['Probe rows must be a list.']
    result=[]
    for row in rows:
        if not isinstance(row,dict) or not isinstance(row.get('arguments'),dict):
            return [],['Every probe needs an arguments object.']
        values={}
        for name,value in row['arguments'].items():
            if isinstance(value,dict) and set(value)=={'$expr'}:
                if not isinstance(value['$expr'],str): return [],['$expr must contain one safe fixture expression string.']
                values[name]=value['$expr']
            elif isinstance(value,dict) and set(value)=={'$literal'}:
                values[name]=repr(value['$literal'])
            else:
                values[name]=repr(value)
        result.append({**row,'arguments':values})
    return result,[]

def fixture_expression_json(expression: str) -> Any:
    """Render a known input fixture losslessly as JSON data or an explicit expression.

    :param expression: Previously reference-validated fixture input expression.
    :return: JSON-native data when types survive JSON, otherwise an expression tag.
    """
    try: value=ast.literal_eval(expression)
    except (ValueError,TypeError,SyntaxError): return {'$expr':expression}
    def compatible(item: Any) -> bool:
        if item is None or type(item) in {str,bool,int}: return True
        if type(item) is float: return math.isfinite(item)
        if type(item) is list: return all(compatible(child) for child in item)
        if type(item) is dict: return all(type(key) is str and compatible(child) for key,child in item.items())
        return False
    if not compatible(value): return {'$expr':expression}
    if isinstance(value,dict) and (set(value)=={'$expr'} or set(value)=={'$literal'}):
        return {'$literal':value}
    return value
