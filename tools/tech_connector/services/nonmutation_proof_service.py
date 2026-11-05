"""Repair an unambiguous non-mutation proof without changing production code."""
import ast
import re
from typing import Any

def repair_nonmutation_proofs(source: str, rows: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Replace return/input zip comparisons with before/after input snapshots."""
    tests = {str(row.get('test_name') or '') for row in rows
             if re.search(r'\b(?:do not|must not|never) mutate\b',
                          str(row.get('requirement_text') or row.get('operation') or ''), re.I)}
    if not tests:
        return source, []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source, []
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    alias = '_tc_deepcopy'
    while alias in used:
        alias += '_'
    notes = []
    for test in ast.walk(tree):
        if not isinstance(test, ast.FunctionDef) or test.name not in tests:
            continue
        if any(isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr=='assertEqual' and any(isinstance(arg,ast.Name) and arg.id.startswith('_tc_input_snapshot') for arg in node.args) for node in ast.walk(test)):
            continue
        for index, statement in enumerate(list(test.body)):
            if not (isinstance(statement, ast.Assign) and len(statement.targets) == 1
                    and isinstance(statement.targets[0], ast.Name)
                    and isinstance(statement.value, ast.Call) and statement.value.args
                    and isinstance(statement.value.args[0], ast.Name)):
                continue
            result = statement.targets[0].id
            argument = statement.value.args[0].id
            # Snapshot only explicit reusable containers. Copying or materializing
            # an iterator changes the input protocol and cannot prove non-mutation.
            fixture = next((item.value for item in reversed(test.body[:index])
                            if isinstance(item, ast.Assign) and any(
                                isinstance(target, ast.Name) and target.id == argument
                                for target in item.targets)), None)
            if not isinstance(fixture, (ast.List, ast.Dict, ast.Set, ast.Tuple)):
                continue
            bad = []
            for assertion in test.body[index+1:]:
                if not (isinstance(assertion, ast.Expr) and isinstance(assertion.value, ast.Call)
                        and isinstance(assertion.value.func, ast.Attribute)
                        and assertion.value.func.attr == 'assertTrue'):
                    continue
                if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'zip'
                       and len(n.args) == 2 and all(isinstance(a, ast.Name) for a in n.args)
                       and {a.id for a in n.args} == {result, argument} for n in ast.walk(assertion)):
                    bad.append(assertion)
            snapshot = '_tc_input_snapshot'
            while snapshot in used:
                snapshot += '_'
            used.add(snapshot)
            capture = ast.parse(f'{snapshot} = {alias}({argument})').body[0]
            test.body.insert(test.body.index(statement), capture)
            if not bad:
                check=ast.parse(f'self.assertEqual({argument}, {snapshot})').body[0]
                test.body.insert(test.body.index(statement)+1,check)
            for assertion in bad:
                assertion.value = ast.parse(f'self.assertEqual({argument}, {snapshot})').body[0].value
            notes.append(test.name + ': prove non-mutation using an input snapshot')
            break
    if not notes:
        return source, []
    position = 0
    for index, item in enumerate(tree.body):
        if isinstance(item, ast.ImportFrom) and item.module == '__future__' or index == 0 and isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant) and isinstance(item.value.value, str):
            position = index + 1
    tree.body.insert(position, ast.ImportFrom(module='copy', names=[ast.alias(name='deepcopy', asname=alias)], level=0))
    return ast.unparse(ast.fix_missing_locations(tree)) + '\n', notes
