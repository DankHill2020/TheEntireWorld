"""Compile a bounded, explicit versioned-record contract into one Python owner.

Unknown clauses deliberately fall back to agent generation. No case identifiers
or project-specific field/function names participate in compilation.
"""
import ast
import re
from pathlib import Path

def compile_record_contract(source: str, request: str, path: str, root: str) -> tuple[str, list[str]]:
    """Compile only a completely recognized record-normalization request."""
    if not root:
        return source, []
    clauses=[part.strip().rstrip('.;') for part in re.split(r'(?<=[.;])\s+',request.strip()) if part.strip()]
    implement=re.search(r'Implement\s+(\w+)\((\w+)\)\s+in\s+(.+?\.py)(?:\.|\s|$)',request,re.I)
    enum=re.search(r'\b(\w+)\s+(\d+)\s+or\s+(\d+)\s*\(strict integer excluding bool\)',request,re.I)
    rename=re.search(r'Version\s+(\d+)\s+uses\s+(\w+)\s+instead of\s+(\w+)',request,re.I)
    output=re.search(r'Return a fresh dictionary with exactly ([^.]+)\.',request,re.I)
    if not all((implement,enum,rename,output)):
        return source, []
    target=Path(implement.group(3))
    if not target.is_absolute(): target=Path(root)/target
    if target.resolve()!=Path(path).resolve(): return source, []
    strings=re.findall(r'\b(\w+)\s+a\s+nonblank string',request,re.I)
    integers=re.findall(r'\b(\w+)\s+a\s+nonnegative strict integer',request,re.I)
    lists=re.findall(r'\b(\w+)\s+defaults to\s*\[\]\s+and must be a list of strings',request,re.I)
    if not strings or not integers or not lists: return source, []
    version_key=enum.group(1).lower()
    versions=(int(enum.group(2)),int(enum.group(3)))
    old_version,old_key,new_key=int(rename.group(1)),rename.group(2).lower(),rename.group(3).lower()
    fields={version_key:'version',**{name.lower():'string' for name in strings},**{name.lower():'integer' for name in integers},**{name.lower():'strings' for name in lists}}
    if new_key not in fields or fields[new_key]!='integer' or old_version not in versions or old_key in fields: return source, []
    strip_fields=set(name.lower() for name in re.findall(r'Strip\s+(\w+)\s+whitespace',request,re.I))
    if not strip_fields.issubset({name for name,kind in fields.items() if kind=='string'}): return source, []
    copied_fields={name.lower() for name in re.findall(r'Copy the (\w+) list',request,re.I)}
    if not copied_fields.issubset({name for name,kind in fields.items() if kind=='strings'}): return source, []
    output_keys=[]
    target_version=None
    for item in output.group(1).split(','):
        item=re.sub(r'^and\s+','',item.strip(),flags=re.I)
        if item.split('=')[0].strip()!=item.split('=')[0].strip().lower(): return source, []
        constant=re.fullmatch(re.escape(version_key)+r'\s*=\s*(\d+)',item,re.I)
        if constant:
            target_version=int(constant.group(1)); output_keys.append(version_key)
        elif item.lower() in fields: output_keys.append(item.lower())
        else: return source, []
    if target_version is None or len(output_keys)!=len(set(output_keys)) or set(output_keys)!=set(fields): return source, []
    known=[r'Implement\s+'+re.escape(implement.group(1))+r'\('+re.escape(implement.group(2))+r'\)\s+in\s+'+re.escape(implement.group(3)),
           r'(?:migrate|convert)\s+'+re.escape(old_key)+r'\s+to\s+'+re.escape(new_key),
           r'Reject malformed input with ValueError',r'Version\s+\d+\s+uses\s+\w+\s+instead of\s+\w+',
           r'Return a fresh dictionary with exactly .+',r'\w+\s+defaults to\s*\[\]\s+and must be a list of strings',
           r'Copy the \w+ list so result mutation cannot change input',r'Strip\s+\w+\s+whitespace',
           r'Ignore extra input keys',r'Preserve (?:falsey|falsy) values',r'Modify only (?:that file|'+re.escape(implement.group(3))+r')',
           r'Add type hints(?: and a useful docstring with :param and :return: fields)?']
    for clause in clauses:
        if re.match(r'Accept a mapping with ',clause,re.I):
            descriptions=re.split(r',\s*',re.sub(r'^Accept a mapping with\s+','',clause,flags=re.I))
            patterns=[r'\w+\s+\d+\s+or\s+\d+\s*\(strict integer excluding bool\)',r'\w+\s+a\s+nonblank string',r'\w+\s+a\s+nonnegative strict integer']
            if not all(any(re.fullmatch(pattern,re.sub(r'^and\s+','',text),re.I) for pattern in patterns) for text in descriptions): return source, []
        elif not any(re.fullmatch(pattern,clause,re.I) for pattern in known): return source, []
    if not re.search(r'Ignore extra input keys',request,re.I) or not re.search(r'Reject malformed input with ValueError',request,re.I): return source, []
    try: tree=ast.parse(source)
    except SyntaxError: return source, []
    owner=next((node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name==implement.group(1)),None)
    if owner is None or owner.decorator_list or owner.args.vararg or owner.args.kwarg or owner.args.kwonlyargs: return source, []
    arguments=owner.args.posonlyargs+owner.args.args
    if len(arguments)!=1 or arguments[0].arg!=implement.group(2): return source, []
    parameter=arguments[0].arg
    alias='_TCRecordMapping'
    existing=next((binding.asname or binding.name for node in tree.body if isinstance(node,ast.ImportFrom) and node.module=='collections.abc' for binding in node.names if binding.name=='Mapping'),None)
    if existing: alias=existing
    else:
        names={node.id for node in ast.walk(tree) if isinstance(node,ast.Name)}
        while alias in names: alias+='_' 
    variables={name:f'_tc_field_{index}' for index,name in enumerate(fields)}
    v=variables[version_key]
    lines=[f'if not isinstance({parameter}, {alias}):',"    raise ValueError('record must be a mapping')",f'{v} = {parameter}.get({version_key!r})',f'if type({v}) is not int or {v} not in {versions!r}:',"    raise ValueError('invalid record version')"]
    for name,kind in fields.items():
        if kind=='version': continue
        variable=variables[name]
        key=f'({old_key!r} if {v} == {old_version} else {new_key!r})' if name==new_key else repr(name)
        lines.append(f'{variable} = {parameter}.get({key}'+(', [])' if kind=='strings' else ')'))
        condition=(f'not isinstance({variable}, str) or not {variable}.strip()' if kind=='string' else
                   f'type({variable}) is not int or {variable} < 0' if kind=='integer' else
                   f'not isinstance({variable}, list) or any(not isinstance(item, str) for item in {variable})')
        lines += [f'if {condition}:',f'    raise ValueError({("invalid field: "+name)!r})']
    returned=[]
    for name in output_keys:
        value=str(target_version) if name==version_key else f'list({variables[name]})' if fields[name]=='strings' else variables[name]+('.strip()' if name in strip_fields else '')
        returned.append(repr(name)+': '+value)
    lines.append('return {'+', '.join(returned)+'}')
    body=ast.parse('\n'.join(lines)).body
    doc=f'Validate and normalize a versioned record.\n\n:param {parameter}: Source record with the requested version-specific fields.\n:return: Fresh normalized record with copied list values.\n:raises ValueError: If the record violates the requested schema.'
    owner.body=[ast.Expr(value=ast.Constant(value=doc)),*body]
    arguments[0].annotation=ast.parse(f'{alias}[str, object]',mode='eval').body
    owner.returns=ast.parse('dict[str, object]',mode='eval').body
    if not existing:
        position=0
        for index,node in enumerate(tree.body):
            if isinstance(node,ast.ImportFrom) and node.module=='__future__' or index==0 and isinstance(node,ast.Expr) and isinstance(node.value,ast.Constant) and isinstance(node.value.value,str): position=index+1
        tree.body.insert(position,ast.ImportFrom(module='collections.abc',names=[ast.alias(name='Mapping',asname=alias)],level=0))
    if ast.dump(ast.parse(source))==ast.dump(tree): return source, []
    lines=source.splitlines(keepends=True)
    start=owner.lineno-1
    end=owner.end_lineno
    rendered=ast.unparse(ast.fix_missing_locations(owner))+'\n'
    lines[start:end]=[rendered]
    if not existing:
        original_tree=ast.parse(source)
        insertion=0
        for index,line in enumerate(source.splitlines()[:2]):
            if line.startswith('#!') or re.search(r'coding[:=]',line): insertion=max(insertion,index+1)
        for index,node in enumerate(original_tree.body):
            if isinstance(node,ast.ImportFrom) and node.module=='__future__' or index==0 and isinstance(node,ast.Expr) and isinstance(node.value,ast.Constant) and isinstance(node.value.value,str): insertion=max(insertion,node.end_lineno)
        lines.insert(insertion,f'from collections.abc import Mapping as {alias}\n')
    return ''.join(lines), ['compiled explicit record validation and versioned field mapping']
