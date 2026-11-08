"""Model-written nested documentation patches that cannot replace algorithms."""
from __future__ import annotations
import ast
import json
import re


def requests_nested_helper_documentation(text: str) -> bool:
    """Return whether a repair request explicitly requires callable documentation."""

    lower = str(text or "").casefold()
    return bool(
        re.search(
            r"\b(?:docstring|docstrings|function docs|function documentation)\b",
            lower,
        )
        or (
            re.search(r":param\b", lower)
            and re.search(r":return\b", lower)
            and re.search(r"\b(?:docs|documentation|docstrings?)\b", lower)
        )
    )


def callable_documentation_targets(
    source: str, *, include_existing_docstrings: bool = True,
) -> dict[str, str]:
    """Collect verified callable names and source for a documentation-only query.

    :param source: Exact existing owner implementation.
    :param include_existing_docstrings: Keep existing prose unless replacing rejected documentation.
    :return: Qualified callable names mapped to behavioral source evidence.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    def behavioral_source(node: ast.AST) -> str:
        if include_existing_docstrings:
            return ast.unparse(node)
        # Work on a separate syntax tree; production source stays untouched.
        evidence = ast.parse(ast.unparse(node))
        for owner in ast.walk(evidence):
            if isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(owner) is not None:
                owner.body = owner.body[1:] or [ast.Pass()]
        return ast.unparse(ast.fix_missing_locations(evidence)).strip()
    targets = {}
    def visit(node: ast.AST, prefix: str) -> None:
        for child in getattr(node,'body',[]):
            if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef)):
                qualified = prefix+'.'+child.name if prefix else child.name
                targets[qualified] = behavioral_source(child)
                visit(child,qualified)
    visit(tree,'')
    return targets


def apply_callable_documentation(source: str, response: str) -> str:
    """Apply model-written docstrings while preserving all executable syntax.

    :param source: Existing implementation, whose signature and body are retained.
    :param response: JSON mapping the exact verified callable names to docstrings.
    :return: Documentation-only change, or original source on invalid response.
    """
    targets=callable_documentation_targets(source)
    try:
        docs=json.loads(response)
        if not targets or not isinstance(docs,dict) or set(docs)!=set(targets): return source
        for qualified,value in list(docs.items()):
            if isinstance(value,dict):
                value=_structured_callable_doc(targets[qualified],value)
                docs[qualified]=value
            if not isinstance(value,str) or not value.strip(): return source
            candidate=re.sub(r'^```(?:python)?\s*|\s*```$','',value.strip())
            if candidate.startswith(('def ','async def ')):
                definition=ast.parse(candidate)
                if len(definition.body)!=1 or not isinstance(definition.body[0],(ast.FunctionDef,ast.AsyncFunctionDef)):
                    return source
                node=definition.body[0]
                if node.name!=qualified.rsplit('.',1)[-1] or not ast.get_docstring(node): return source
                docs[qualified]=ast.get_docstring(node)
        tree=ast.parse(source)
    except (ValueError,TypeError,SyntaxError):
        return source
    def visit(node: ast.AST,prefix: str) -> None:
        for child in getattr(node,'body',[]):
            if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef)):
                qualified=prefix+'.'+child.name if prefix else child.name
                documentation=ast.Expr(value=ast.Constant(value=docs[qualified]))
                if ast.get_docstring(child) is not None: child.body[0]=documentation
                else: child.body.insert(0,documentation)
                visit(child,qualified)
    visit(tree,'')
    return ast.unparse(ast.fix_missing_locations(tree)).rstrip()+'\n'


def missing_helper_documentation(source: str) -> dict[str, str]:
    """Collect undocumented nested callables from one proposed owner.

    :param source: Complete proposed callable source.
    :return: Qualified helper names mapped to their source evidence.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    result = {}

    def visit(node: ast.AST, prefix: str) -> None:
        for child in getattr(node, 'body', []):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualified = prefix + '.' + child.name if prefix else child.name
                parameters = [arg.arg for arg in (*child.args.posonlyargs, *child.args.args,
                                                  *child.args.kwonlyargs) if arg.arg not in {'self','cls'}]
                doc = ast.get_docstring(child) or ''
                incomplete = not doc or not re.search(r':returns?\s*:', doc)
                incomplete = incomplete or any(not re.search(
                    rf':param\s+(?:[^:\s]+\s+)?{re.escape(name)}\s*:', doc) for name in parameters)
                if prefix and incomplete:
                    fields = ', '.join([*(f':param {name}:' for name in parameters), ':return:'])
                    result[qualified] = 'Required fields: ' + fields + '\n' + ast.unparse(child)
                visit(child, qualified)

    visit(tree, '')
    return result


def apply_helper_documentation(source: str, response: str) -> str:
    """Transplant only known helper docstrings from a model response.

    :param source: Original proposed owner, retained for all executable code.
    :param response: JSON object mapping verified helper names to docstrings.
    :return: Owner source with documentation inserted, or unchanged on invalid output.
    """
    targets = missing_helper_documentation(source)
    try:
        docs = json.loads(response)
        if not isinstance(docs, dict) or set(docs) != set(targets) or any(
            not isinstance(value, str) or not value.strip() for value in docs.values()
        ):
            return source
        for qualified, value in list(docs.items()):
            candidate = re.sub(r'^```(?:python)?\s*|\s*```$', '', value.strip())
            if candidate.startswith(('def ', 'async def ')):
                proposed = ast.parse(candidate)
                if (len(proposed.body) != 1
                        or not isinstance(proposed.body[0], (ast.FunctionDef, ast.AsyncFunctionDef))
                        or proposed.body[0].name != qualified.rsplit('.',1)[-1]
                        or not ast.get_docstring(proposed.body[0])):
                    return source
                # Some code models echo the helper with the requested docstring.
                # Extract that text only; none of its executable code is accepted.
                docs[qualified] = ast.get_docstring(proposed.body[0])
        tree = ast.parse(source)
    except (ValueError, SyntaxError):
        return source

    def visit(node: ast.AST, prefix: str) -> None:
        for child in getattr(node, 'body', []):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualified = prefix + '.' + child.name if prefix else child.name
                if qualified in docs:
                    documentation = ast.Expr(value=ast.Constant(value=docs[qualified]))
                    if ast.get_docstring(child) is not None:
                        child.body[0] = documentation
                    else:
                        child.body.insert(0, documentation)
                visit(child, qualified)

    visit(tree, '')
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + '\n'


def callable_documentation_repair_payload(source: str, findings: list[str]) -> dict:
    """Provide behavioral evidence and the exact reasons rejected prose needs repair.

    :param source: Existing owner implementation; executable syntax is read only.
    :param findings: Current documentation validation findings.
    :return: Model evidence with exact output keys and rejected summaries.
    """
    clean = callable_documentation_targets(source, include_existing_docstrings=False)
    existing = callable_documentation_targets(source)
    rejected = {}
    for name, text in existing.items():
        node = ast.parse(text).body[0]
        doc = ast.get_docstring(node) or ''
        if doc:
            rejected[name] = doc.splitlines()[0]
    return {
        'callables': clean,
        'validation_findings': [str(value) for value in findings if not str(value).startswith(
            ('APPROVED BEHAVIOR CONTRACTS FOR THIS OWNER:', 'CONTRACT PRECEDENCE:'))],
        'rejected_summaries_do_not_repeat': rejected,
        'output_contract': 'Return exactly a JSON mapping from callable names to records with summary, parameters, returns and raises. Write semantic description strings; the framework supplies docstring syntax.',
        'exact_output_keys': list(clean),
    }


def _callable_doc_fields(text: str) -> tuple[list[str], list[str]]:
    node = ast.parse(text).body[0]
    parameters = [arg.arg for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
                  if arg.arg not in {'self', 'cls'}]
    parameters += [arg.arg for arg in (node.args.vararg, node.args.kwarg) if arg is not None]
    errors = []
    class Raised(ast.NodeVisitor):
        def visit_FunctionDef(self, child):
            if child is node:
                for statement in child.body:self.visit(statement)
        visit_AsyncFunctionDef = visit_FunctionDef
        def visit_Raise(self, child):
            value = child.exc.func if isinstance(child.exc, ast.Call) else child.exc
            if isinstance(value, (ast.Name, ast.Attribute)):
                name = ast.unparse(value)
                if name.rsplit('.', 1)[-1][:1].isupper() and name not in errors:errors.append(name)
    Raised().visit(node)
    return parameters, errors


def callable_documentation_response_schema(source: str) -> dict:
    """Describe docstring fields whose syntax the framework can supply safely.

    :param source: Existing callable definitions, used only for names and fields.
    :return: Exact structured documentation response schema.
    """
    properties = {}
    for name, text in callable_documentation_targets(source).items():
        parameters, errors = _callable_doc_fields(text)
        properties[name] = {'type':'object','properties':{
            'summary':{'type':'string','minLength':32,'maxLength':400},
            'parameters':{'type':'object','properties':{key:{'type':'string','minLength':4} for key in parameters},
                          'required':parameters,'additionalProperties':False},
            'returns':{'type':'string','minLength':4},
            'raises':{'type':'object','properties':{key:{'type':'string','minLength':4} for key in errors},
                      'required':errors,'additionalProperties':False}},
            'required':['summary','parameters','returns','raises'],'additionalProperties':False}
    return {'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}


def _structured_callable_doc(text: str, record: dict) -> str:
    parameters, errors = _callable_doc_fields(text)
    if (set(record) != {'summary','parameters','returns','raises'}
            or not isinstance(record['parameters'],dict) or set(record['parameters']) != set(parameters)
            or not isinstance(record['raises'],dict) or set(record['raises']) != set(errors)):
        raise ValueError('Documentation fields differ from the real callable.')
    values=[record['summary'],record['returns'],*record['parameters'].values(),*record['raises'].values()]
    if any(not isinstance(value,str) or not value.strip() for value in values):
        raise ValueError('Documentation contains an empty or non-text field.')
    flatten=lambda value:' '.join(value.split())
    return '\n'.join([flatten(record['summary']), '',
        *(f':param {name}: '+flatten(record['parameters'][name]) for name in parameters),
        ':return: '+flatten(record['returns']),
        *(f':raises {name}: '+flatten(record['raises'][name]) for name in errors)])
