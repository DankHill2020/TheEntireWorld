"""Signature-only views for disposable references, without masked type placeholders."""
from __future__ import annotations
import ast


def annotation_free_interfaces(interfaces: list[str]) -> list[str]:
    """Preserve verified names/defaults while removing non-authoritative annotations."""
    result=[]
    for interface in interfaces:
        lines=[]
        for line in str(interface).splitlines():
            stripped=line.strip()
            if stripped.startswith(('def ','async def ')):
                try:node=ast.parse(stripped.rstrip(':')+':\n    pass').body[0]
                except SyntaxError:
                    lines.append(line);continue
                for arg in [*node.args.posonlyargs,*node.args.args,*node.args.kwonlyargs]:arg.annotation=None
                if node.args.vararg:node.args.vararg.annotation=None
                if node.args.kwarg:node.args.kwarg.annotation=None
                node.returns=None
                lines.append(ast.unparse(node).split(':\n',1)[0])
            else:lines.append(line)
        result.append('\n'.join(lines))
    return result


def inherited_scalar_validation_requirements(requirements: list[str], dependencies: list[dict], parameters: set[str]) -> list[str]:
    """Retain explicitly shared parameter validation at an empty-input boundary.

    Only original dependency clauses naming the exact scalar are carried across;
    no helper algorithm, output, fixture or candidate body is used.
    """
    import re
    result=[]
    for clause in requirements:
        if not re.search(r'\b(?:validat\w*|check)\b',clause,re.I) or not re.search(r'\b(?:empty|no\s+(?:hits|items|entries|rows))\b',clause,re.I):continue
        for parameter in sorted(parameters):
            if not re.search(r'\b'+re.escape(parameter)+r'\b',clause):continue
            for dependency in dependencies:
                signature=str(dependency.get('signature') or '')
                if not re.search(r'\b'+re.escape(parameter)+r'\b',signature):continue
                for original in dependency.get('requirements') or []:
                    shared_name=bool(re.search(r'\b'+re.escape(parameter)+r'\b',original))
                    if shared_name and re.search(r'\b(?:reject\w*|rais\w*|throw\w*)\b',original,re.I) and re.search(r'\b[A-Za-z_]\w*(?:Error|Exception)\b',original):
                        result.append('Before iterating, validate `'+parameter+'` even on empty inputs using its original shared parameter contract: '+original)
                    whole_inputs=re.search(r'\b(?:(?:those|these|all)\s+(\d+)|(?P<both>both))\s+(?:inputs|arguments|parameters)\b',original,re.I)
                    if whole_inputs:
                        try:dependency_signature=ast.parse('def '+signature+':\n    pass').body[0]
                        except SyntaxError:dependency_signature=None
                        if dependency_signature is not None:
                            declared=[*dependency_signature.args.posonlyargs,*dependency_signature.args.args,*dependency_signature.args.kwonlyargs]
                            shared_name=shared_name or (2 if whole_inputs.group('both') else int(whole_inputs.group(1)))==len(declared)
                    if (shared_name
                            and re.search(r'\b(?:integers?|ints?)\b',original,re.I)
                            and re.search(r'\b(?:exclud\w*|reject\w*)\s+bool\b|\bbool\b[^.;]*\bdoesn.?t\s+count\b',original,re.I)):
                        result.append('Before iterating, validate `'+parameter+'` even on empty inputs using its original shared parameter contract: '+original)
    return list(dict.fromkeys(result))


def reference_signature_audit(source: str, files: list[tuple[str,str,str]], owner: str) -> dict[str,bool]:
    """Compare public parameter shapes without exposing candidate bodies or annotations."""
    import copy
    def shape(node: ast.FunctionDef) -> str:
        args=copy.deepcopy(node.args)
        for arg in [*args.posonlyargs,*args.args,*args.kwonlyargs,*([args.vararg] if args.vararg else []),*([args.kwarg] if args.kwarg else [])]:arg.annotation=None
        return ast.dump(args,include_attributes=False)
    try:
        actual=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name==owner)
        expected=[n for _,_,body in files for n in ast.parse(body).body if isinstance(n,ast.FunctionDef) and n.name==owner]
    except (SyntaxError,StopIteration):return {'verified':False}
    return {'verified':len(expected)==1,'parameter_shape_matches':len(expected)==1 and shape(actual)==shape(expected[0]),'annotations_are_runtime_contract':False}

def inherited_filter_container_requirements(requirements,dependencies):
    """Preserve a directly filtered helper container unless conversion is requested."""
    import re
    text=' '.join(requirements)
    if not re.search(r'\bfilter\w*\b|\bkeep\s+only\b',text,re.I):return []
    if re.search(r'\breturn\w*\s+(?:an?\s+)?(?:tuple|list)\b',text,re.I):return []
    choices=[]
    for dependency in dependencies:
        match=re.match(r'([A-Za-z_]\w*)\(',str(dependency.get('signature') or ''))
        if not match or not re.search(r'\b'+re.escape(match.group(1))+r'\b',text):continue
        kinds={kind.casefold() for clause in dependency.get('requirements',[]) for kind in re.findall(r'\breturn\w*\s+(?:an?\s+)?(tuple|list)\b',clause,re.I)}
        if len(kinds)==1:choices.append((match.group(1),next(iter(kinds))))
    if len(choices)!=1:return []
    helper,kind=choices[0]
    return ['Filtering preserves the '+kind+' result container from verified helper '+helper+'; the requested filter does not request a container conversion.']
