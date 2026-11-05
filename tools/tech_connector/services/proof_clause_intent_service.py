"""Request-derived proof focus, including informal exception phrasing."""
from __future__ import annotations
import builtins
import re


def clause_proof_focus(clause: str) -> str:
    """Clarify explicit test intent without inventing fixtures or expected values.

    :param clause: One authoritative user requirement.
    :return: Generic authoring guidance, or empty text when intent is ambiguous.
    """
    text = str(clause or '')
    errors = []
    for name in re.findall(r'\b[A-Za-z_]\w*(?:Error|Exception)\b', text):
        kind = getattr(builtins, name, None)
        if isinstance(kind, type) and issubclass(kind, Exception) and name not in errors:
            errors.append(name)
    if len(errors) == 1 and re.search(r'\bonly\s+None\b', text, re.I) and re.search(r'\b(?:missing|invalid|reject\w*)\b', text, re.I):
        return ('This clause has accepted and rejected inputs. Exercise each explicitly allowed '
                'falsey value with valid other arguments. Separately call the real target with '
                'None for the named missing-value argument inside assertRaises('+errors[0]+'). '
                'Do not confuse None with other falsey values, and do not combine two invalid '
                'arguments in that rejection fixture.')
    negative_raise = re.search(r"\b(?:never|not|don't|dont|without)\s+(?:raise|throw)\b", text, re.I)
    positive_return = re.search(r'\b(?:return|returns|returning)\s+(?:an?\s+)?(?:'+'|'.join(errors)+r')\b', text, re.I) if errors else None
    if errors and not negative_raise and not positive_return and re.search(
        r'\b(?:if|when|should|must|raise\w*|throw\w*|reject\w*)\b', text, re.I,
    ):
        return ('This clause explicitly requests rejection with '+', '.join(errors)+'. '
                'Build a fixture that satisfies the written rejection condition and keep every '
                'other input valid. Use assertRaises for the real target call and the requested '
                'exception; do not call the invalid case outside that context. Do not infer '
                'exception precedence from a fixture violating two independent rules. '
                'Do not invent a return value for this rejection.')
    if re.search(r"\b(?:unchanged|not mutate|never mutate|leave\b[^.!?]*\balone|don['’]?t change|dont change)\b",text,re.I):
        return ('This clause preserves caller state. Use valid input, snapshot it before the '
                'real target call, and compare the caller input to that snapshot afterward. '
                'Use an explicit reusable list or dict for this preservation check. Never snapshot an iterator with list, tuple, deepcopy or iteration before the target call; that consumes or changes its protocol. Test one-shot consumption separately with fresh inputs. '
                'If the clause requests a new container, also verify distinct identity. '
                'Do not add unrelated numeric-output or rejection assertions.')
    return ''


def missing_none_rejection_proofs(source: str, rows: list[dict], files: list[tuple[str,str,str]]) -> list[str]:
    """Require an executable rejection for a clause explicitly forbidding None.

    :param source: Disposable model-written proof source.
    :param rows: Exact bound original requirement clauses.
    :param files: Source interfaces used only to resolve real owner aliases.
    :return: Missing-proof findings without inventing or changing any test fixture.
    """
    import ast
    from tech_connector.services.proof_collaborator_service import verified_function_import_aliases
    try:tree=ast.parse(source)
    except SyntaxError:return []
    aliases=verified_function_import_aliases(tree,files)
    tests={node.name:node for node in ast.walk(tree) if isinstance(node,ast.FunctionDef) and node.name.startswith('test_')}
    errors=[]
    for row in rows:
        text=str(row.get('requirement_text') or row.get('operation') or '')
        if not (re.search(r'\bonly\s+None\b',text,re.I) and re.search(r'\b(?:missing|invalid|reject\w*)\b',text,re.I)
                or re.search(r'\breject\s+None\b',text,re.I)):
            continue
        exceptions=re.findall(r'\b[A-Za-z_]\w*(?:Error|Exception)\b',text)
        if len(set(exceptions))!=1:continue
        expected=exceptions[0];test=tests.get(str(row.get('test_name') or ''))
        if test is None:continue
        owners={str(item.get('callable_name') or item.get('symbol') or '') for item in row.get('production_owners') or []}
        valid_aliases={alias for alias,owner in aliases.items() if owner in owners}
        parents={child:parent for parent in ast.walk(test) for child in ast.iter_child_nodes(parent)}
        def local_nodes(function):
            pending=list(reversed(function.body))
            while pending:
                node=pending.pop();yield node
                if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):continue
                pending.extend(reversed(list(ast.iter_child_nodes(node))))
        def enclosing_function(node):
            while node in parents:
                node=parents[node]
                if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):return node
            return None
        reachable=[test];seen_scopes={id(test)}
        for scope in reachable:
            nodes=list(local_nodes(scope))
            nested={node.name:node for node in nodes if isinstance(node,ast.FunctionDef)}
            for call in nodes:
                if not (isinstance(call,ast.Call) and isinstance(call.func,ast.Name)):continue
                child=nested.get(call.func.id)
                if child is not None and id(child) not in seen_scopes:
                    seen_scopes.add(id(child));reachable.append(child)
        def resolve(value,scope,before,seen):
            if not isinstance(value,ast.Name):return value
            identity=(id(scope),value.id,before)
            if identity in seen:return value
            seen=seen|{identity}
            assignments=[]
            for node in local_nodes(scope):
                if getattr(node,'lineno',before)>=before:continue
                if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name) and node.targets[0].id==value.id:
                    assignments.append((node.lineno,node.value))
                elif isinstance(node,ast.AnnAssign) and isinstance(node.target,ast.Name) and node.target.id==value.id and node.value is not None:
                    assignments.append((node.lineno,node.value))
            if assignments:
                line,expression=max(assignments,key=lambda item:item[0])
                return resolve(expression,scope,line,seen)
            return value
        def has_none(value,scope,before):
            resolved=resolve(value,scope,before,set())
            if isinstance(resolved,ast.Constant) and resolved.value is None:return True
            if isinstance(value,ast.Name):
                for loop in local_nodes(scope):
                    if not (isinstance(loop,ast.For) and isinstance(loop.target,ast.Name) and loop.target.id==value.id and loop.lineno<before):continue
                    iterable=resolve(loop.iter,scope,loop.lineno,set())
                    if isinstance(iterable,(ast.List,ast.Tuple)) and any(isinstance(item,ast.Constant) and item.value is None for item in iterable.elts):return True
            return False
        covered=False
        for scope in reachable:
            for node in local_nodes(scope):
                if not isinstance(node,ast.With):continue
                for item in node.items:
                    call=item.context_expr
                    if not (isinstance(call,ast.Call) and isinstance(call.func,ast.Attribute)
                            and call.func.attr in {'assertRaises','assertRaisesRegex'} and call.args):continue
                    exception=call.args[0]
                    name=exception.id if isinstance(exception,ast.Name) else exception.attr if isinstance(exception,ast.Attribute) else ''
                    if name!=expected:continue
                    covered=covered or any(isinstance(target,ast.Call) and isinstance(target.func,ast.Name)
                        and target.func.id in valid_aliases and enclosing_function(target) is scope
                        and any(has_none(value,scope,target.lineno) for value in [*target.args,*(kw.value for kw in target.keywords)])
                        for statement in node.body for target in ast.walk(statement))
        if not covered:
            errors.append(f"Disposable behavior harness {test.name}: the original clause explicitly rejects None with {expected}, but this proof covers no real owner call with None inside assertRaises({expected}). Retain accepted-value checks and add the missing rejection; keep other arguments valid.")
    return errors


def required_rejection_exceptions(text: str) -> list[str]:
    """Recognize explicit rejection directives, including concise amateur wording.

    :param text: Original approved clause, not generated observations or production output.
    :return: Permitted named rejection types; exception objects returned as data are excluded.
    """
    from tech_connector.services.prompt_clause_semantics_service import explicit_none_rejection_exceptions
    result=explicit_none_rejection_exceptions(text)
    for match in re.finditer(r'\b[A-Za-z_]\w*(?:Error|Exception)\b',text):
        name=match.group();kind=getattr(builtins,name,None)
        if not isinstance(kind,type) or not issubclass(kind,Exception):continue
        if re.search(r"\b(?:never|do not|don['’]?t|dont|without)\s+(?:raise|throw|reject)\b",text,re.I):continue
        if re.search(r'\breturn(?:s|ing)?\s+(?:an?\s+)?'+re.escape(name)+r'\b',text,re.I):continue
        explicit=bool(re.search(r'\b(?:reject\w*|raise\w*|throw\w*)\b',text,re.I)
            or re.search(r'\b(?:should|must)\s+(?:raise\s+)?'+re.escape(name)+r'\b',text,re.I)
            or re.search(r'\bvalidate\w*\b.*\bwith\s+'+re.escape(name)+r'\b',text,re.I)
            or re.search(r'(?:->|→)\s*'+re.escape(name)+r'\b',text))
        shorthand=bool(re.search(r'\b(?:if|when)\b',text,re.I)
            and not re.search(r'\b(?:is|isinstance|handle)\s+'+re.escape(name)+r'\b',text,re.I)
            and re.match(r'\s*(?:[,;.!]|$)',text[match.end():]))
        if (explicit or shorthand) and name not in result:result.append(name)
    return result


def missing_explicit_rejection_proofs(source: str, rows: list[dict], files: list[tuple[str,str,str]]) -> list[str]:
    """Require a real owner rejection observation for every explicit rejection clause.

    :param source: Model-authored or schema-compiled disposable tests.
    :param rows: Exact original behavior obligations, preserved unchanged.
    :param files: Public source interfaces used to verify subject imports.
    :return: Missing rejection findings; no fixture or assertion is rewritten.
    """
    import ast
    from tech_connector.services.proof_collaborator_service import verified_function_import_aliases
    try:tree=ast.parse(source)
    except SyntaxError:return []
    aliases=verified_function_import_aliases(tree,files)
    tests={node.name:node for node in ast.walk(tree) if isinstance(node,ast.FunctionDef) and node.name.startswith('test_')}
    errors=[]
    for row in rows:
        expected=required_rejection_exceptions(str(row.get('requirement_text') or row.get('operation') or ''))
        if not expected:continue
        test=tests.get(str(row.get('test_name') or ''))
        if test is None:continue
        owners={str(owner.get('callable_name') or owner.get('symbol') or '') for owner in row.get('production_owners') or []}
        bindings={alias for alias,owner in aliases.items() if owner in owners}
        def local_nodes(function):
            pending=list(reversed(function.body))
            while pending:
                node=pending.pop();yield node
                if not isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):
                    pending.extend(reversed(list(ast.iter_child_nodes(node))))
        scopes=[test];seen={id(test)}
        for scope in scopes:
            nodes=list(local_nodes(scope));nested={node.name:node for node in nodes if isinstance(node,ast.FunctionDef)}
            for call in nodes:
                child=nested.get(call.func.id) if isinstance(call,ast.Call) and isinstance(call.func,ast.Name) else None
                if child is not None and id(child) not in seen:seen.add(id(child));scopes.append(child)
        active={id(node) for scope in scopes for node in local_nodes(scope)}
        covered=False
        for scope in scopes:
            for node in local_nodes(scope):
                if isinstance(node,ast.With):
                    for item in node.items:
                        call=item.context_expr
                        if not (isinstance(call,ast.Call) and isinstance(call.func,ast.Attribute) and call.func.attr in {'assertRaises','assertRaisesRegex'} and call.args):continue
                        error=call.args[0];name=error.id if isinstance(error,ast.Name) else error.attr if isinstance(error,ast.Attribute) else ''
                        if name not in expected:continue
                        covered=covered or any(isinstance(target,ast.Call) and isinstance(target.func,ast.Name)
                            and target.func.id in bindings and id(target) in active for statement in node.body for target in ast.walk(statement))
                if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr in {'assertRaises','assertRaisesRegex'} and node.args:
                    error=node.args[0];name=error.id if isinstance(error,ast.Name) else error.attr if isinstance(error,ast.Attribute) else ''
                    index=2 if node.func.attr=='assertRaisesRegex' else 1
                    if name in expected and len(node.args)>index and isinstance(node.args[index],ast.Name) and node.args[index].id in bindings:covered=True
        if not covered:errors.append(f"Disposable behavior harness {test.name}: original clause explicitly requires rejection with {' or '.join(expected)}, but no executed owner call is checked with that requested exception. Positive-only probes do not prove rejection; construct the stated invalid boundary and keep other inputs valid.")
    return errors


def inherited_empty_validation_exceptions(clause: str, request: str) -> list[str]:
    """Resolve the original unambiguous exception for an explicit empty-input guard."""
    if not re.search(r'\b(?:validat\w*|check)\b',clause,re.I) or not re.search(r'\b(?:empty|no\s+(?:hits|items|entries|rows))\b',clause,re.I):return []
    kinds=[]
    for sentence in re.split(r'[.!?;]\s*',request):
        for name in required_rejection_exceptions(sentence):
            if name not in kinds:kinds.append(name)
    return kinds if len(kinds)==1 else []
