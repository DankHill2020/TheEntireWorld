"""Verify API-retention clauses as source properties, without runtime fixtures."""
from __future__ import annotations
import ast
import copy
import re


def source_proves_public_api_clause(text: str, files: list[tuple[str,str,str]]) -> bool:
    """Prove an exact requested function signature from an unambiguous declaration.

    :param text: Whole authoritative requirement; mixed behavior is not classified.
    :param files: Original and candidate source overlays, never executed.
    :return: True only for an evidenced signature match without decorators or dynamic defaults.
    """
    text=re.sub(r'^\s*In\s+[A-Za-z_][A-Za-z0-9_./\\-]*\.py\s+', '',text,flags=re.I)
    blanket = re.fullmatch(r'\s*(?:keep|retain|preserve)\s+(?:the\s+)?public\s+(?:APIs|signatures|interfaces)[.!]?\s*',text,re.I)
    if blanket:
        found=False
        for _path,original,source in files:
            try:before=ast.parse(original);after=ast.parse(source)
            except SyntaxError:return False
            before_body=list(before.body);after_body=list(after.body)
            for body in (before_body,after_body):
                if body and isinstance(body[0],ast.Expr) and isinstance(body[0].value,ast.Constant) and isinstance(body[0].value.value,str):body.pop(0)
            if ast.dump(ast.Module(body=before_body,type_ignores=[]),include_attributes=False)==ast.dump(ast.Module(body=after_body,type_ignores=[]),include_attributes=False):
                found=found or bool(before_body)
                continue
            # This proof covers simple function interfaces only. Classes,
            # assignments and dynamic exports retain the existing general route.
            if any(isinstance(node,(ast.ClassDef,ast.Assign,ast.AnnAssign)) for node in before.body):return False
            old={node.name:node for node in before.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and not node.name.startswith('_')}
            new={node.name:node for node in after.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and not node.name.startswith('_')}
            for name,node in old.items():
                found=True
                other=new.get(name)
                if other is None or type(node) is not type(other) or node.decorator_list or other.decorator_list:return False
                wanted=copy.deepcopy(node.args);actual=copy.deepcopy(other.args)
                for args in (wanted,actual):
                    for argument in [*args.posonlyargs,*args.args,*args.kwonlyargs,*([args.vararg] if args.vararg else []),*([args.kwarg] if args.kwarg else [])]:argument.annotation=None
                    for default in [*args.defaults,*[value for value in args.kw_defaults if value is not None]]:
                        try:ast.literal_eval(default)
                        except (ValueError,TypeError):return False
                if ast.dump(wanted,include_attributes=False)!=ast.dump(actual,include_attributes=False):return False
        return found
    match=re.fullmatch(r'\s*(?:keep|retain|preserve)\s+(`?[A-Za-z_]\w*\([^;\n]*\)`?)(?:\s+public)?[.!]?\s*',text,re.I)
    if not match:return False
    signature=match.group(1)
    if signature.startswith('`') != signature.endswith('`'):return False
    signature=signature.strip('`')
    try:requested=ast.parse('def '+signature+':\n    pass\n').body[0]
    except SyntaxError:return False
    owners=[]
    for _path,original,source in files:
        try:tree=ast.parse(source);before=ast.parse(original)
        except SyntaxError:return False
        for node in tree.body:
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name==requested.name:
                prior=next((old for old in before.body if isinstance(old,(ast.FunctionDef,ast.AsyncFunctionDef)) and old.name==node.name),None)
                owners.append((node,prior))
    if len(owners)!=1:return False
    candidate,prior=owners[0]
    if candidate.decorator_list or prior is not None and (prior.decorator_list or type(prior) is not type(candidate)):return False
    wanted=copy.deepcopy(requested.args);actual=copy.deepcopy(candidate.args)
    wanted_args=[*wanted.posonlyargs,*wanted.args,*wanted.kwonlyargs]
    actual_args=[*actual.posonlyargs,*actual.args,*actual.kwonlyargs]
    if len(wanted_args)!=len(actual_args):return False
    for expected,found in zip(wanted_args,actual_args):
        if expected.annotation is None:found.annotation=None
    for expected,found in [(wanted.vararg,actual.vararg),(wanted.kwarg,actual.kwarg)]:
        if expected is not None and found is not None and expected.annotation is None:found.annotation=None
    for default in [*actual.defaults,*[value for value in actual.kw_defaults if value is not None]]:
        try:ast.literal_eval(default)
        except (ValueError,TypeError):return False
    return ast.dump(wanted,include_attributes=False)==ast.dump(actual,include_attributes=False)
