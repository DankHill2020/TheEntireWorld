"""Calculate literal suffix-budget proof expectations from the approved request."""
import ast
import re

def repair_suffix_budget_oracles(source: str, request: str) -> tuple[str, list[str]]:
    """Correct numeric oracles only for an explicit lowest-fitting-suffix contract."""
    suffix = bool(re.search(r'lowest index whose suffix sum fits (?:the )?budget', request, re.I))
    greedy = bool(re.search(r'Greedily accept each affordable request in input order', request, re.I))
    if not suffix and not greedy:
        return source, []
    owner_match=re.search(r'\bImplement\s+(\w+)\s*\(',request,re.I)
    if not owner_match:
        return source, []
    try:
        tree=ast.parse(source)
    except SyntaxError:
        return source, []
    notes=[]
    for test in ast.walk(tree):
        if not isinstance(test,ast.FunctionDef) or not test.name.startswith('test_'):
            continue
        values={}
        assignments={}
        results={}
        for statement in test.body:
            if isinstance(statement,ast.Assign) and len(statement.targets)==1 and isinstance(statement.targets[0],ast.Name):
                name=statement.targets[0].id
                assignments[name]=statement
                try: values[name]=ast.literal_eval(statement.value)
                except (ValueError,TypeError): pass
                call=statement.value
                if isinstance(call,ast.Call) and isinstance(call.func,ast.Name) and call.func.id==owner_match.group(1) and len(call.args)==2:
                    try:
                        args=[values[a.id] if isinstance(a,ast.Name) else ast.literal_eval(a) for a in call.args]
                    except (KeyError,ValueError,TypeError): continue
                    sizes,budget=args
                    if suffix and isinstance(sizes,(list,tuple)) and all(type(x) is int and x>0 for x in sizes) and type(budget) is int and budget>=0:
                        results[name]=next((i for i in range(len(sizes)) if sum(sizes[i:])<=budget),None)
                    elif greedy and isinstance(sizes,(list,tuple)) and type(budget) is int and budget>=0 and all(isinstance(x,(tuple,list)) and len(x)==2 and isinstance(x[0],str) and x[0].strip() and type(x[1]) is int and x[1]>0 for x in sizes):
                        selected=[]
                        remaining=budget
                        for label,cost in sizes:
                            if cost<=remaining:
                                selected.append(label)
                                remaining-=cost
                        results[name]=tuple(selected)
            if not (isinstance(statement,ast.Expr) and isinstance(statement.value,ast.Call)):
                continue
            assertion=statement.value
            if not (isinstance(assertion.func,ast.Attribute) and assertion.func.attr=='assertEqual' and len(assertion.args)==2 and isinstance(assertion.args[0],ast.Name) and assertion.args[0].id in results):
                continue
            expected=results[assertion.args[0].id]
            if isinstance(assertion.args[1],ast.Name) and sum(isinstance(node,ast.Name) and isinstance(node.ctx,ast.Load) and node.id==assertion.args[1].id for node in ast.walk(test))!=1:
                continue
            try: previous=values[assertion.args[1].id] if isinstance(assertion.args[1],ast.Name) else ast.literal_eval(assertion.args[1])
            except (KeyError,ValueError,TypeError): continue
            if previous != expected:
                replacement=ast.parse(repr(expected),mode='eval').body
                if isinstance(assertion.args[1],ast.Name) and assertion.args[1].id in assignments:
                    assignments[assertion.args[1].id].value=replacement
                    values[assertion.args[1].id]=expected
                else:
                    assertion.args[1]=replacement
                notes.append(test.name+': recalculated the explicitly requested budget policy')
    return (ast.unparse(ast.fix_missing_locations(tree))+'\n',notes) if notes else (source,[])
