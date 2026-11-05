"""Compile explicit record-field validation contracts into independent tests."""
import ast
import copy
import re

def record_fixture_is_valid(value, request: str) -> bool:
    """Prove a literal fixture valid only for the supported explicit schema."""
    if not isinstance(value,dict) or not re.search(r'Accept a mapping',request,re.I) or not re.search(r'reject malformed input with ValueError',request,re.I):
        return False
    enum=re.search(r'\b(\w+)\s+(\d+)\s+or\s+(\d+)\s*\(strict integer excluding bool\)',request,re.I)
    strings=re.findall(r'\b(\w+)\s+a\s+nonblank string',request,re.I)
    integers=re.findall(r'\b(\w+)\s+a\s+nonnegative strict integer',request,re.I)
    lists=re.findall(r'\b(\w+)\s+defaults to\s*\[\]\s+and must be a list of strings',request,re.I)
    if not enum or not strings or not integers or not lists:
        return False
    version=value.get(enum.group(1).lower())
    if type(version) is not int or version not in (int(enum.group(2)),int(enum.group(3))):
        return False
    rename=re.search(r'Version\s+(\d+)\s+uses\s+(\w+)\s+instead of\s+(\w+)',request,re.I)
    for name in strings:
        item=value.get(name.lower())
        if not isinstance(item,str) or not item.strip(): return False
    for name in integers:
        key=name.lower()
        if rename and version==int(rename.group(1)) and key==rename.group(3).lower(): key=rename.group(2).lower()
        item=value.get(key)
        if type(item) is not int or item<0: return False
    for name in lists:
        item=value.get(name.lower(),[])
        if not isinstance(item,list) or any(not isinstance(member,str) for member in item): return False
    return True

def repair_record_validation_proofs(source: str, request: str, rows: list[dict]) -> tuple[str, list[str]]:
    """Add field-isolated negative fixtures only for supported explicit schemas."""
    if not re.search(r'Accept a mapping',request,re.I) or not re.search(r'return a fresh dictionary',request,re.I) or not re.search(r'reject malformed input with ValueError',request,re.I):
        return source, []
    owner_match=re.search(r'Implement\s+(\w+)\(data\)',request,re.I)
    if not owner_match:
        return source, []
    enum=re.search(r'\b(\w+)\s+(\d+)\s+or\s+(\d+)\s*\(strict integer excluding bool\)',request,re.I)
    strings=re.findall(r'\b(\w+)\s+a\s+nonblank string',request,re.I)
    integers=re.findall(r'\b(\w+)\s+a\s+nonnegative strict integer',request,re.I)
    lists=re.findall(r'\b(\w+)\s+defaults to\s*\[\]\s+and must be a list of strings',request,re.I)
    if not enum or not strings or not integers or not lists:
        return source, []
    fields={enum.group(1).lower():('enum',[int(enum.group(2)),int(enum.group(3))])}
    fields.update({name.lower():('string',None) for name in strings})
    fields.update({name.lower():('integer',None) for name in integers})
    fields.update({name.lower():('strings',None) for name in lists})
    valid={name: max(values) if kind=='enum' else 'valid' if kind=='string' else 0 if kind=='integer' else [] for name,(kind,values) in fields.items()}
    try:
        tree=ast.parse(source)
    except SyntaxError:
        return source, []
    owner=next((alias.asname or alias.name for node in tree.body if isinstance(node,ast.ImportFrom) for alias in node.names if alias.name==owner_match.group(1)),None)
    if not owner:
        return source, []
    contracts={str(row.get('test_name') or ''):str(row.get('requirement_text') or row.get('operation') or '') for row in rows}
    notes=[]
    marker='_tc_record_validation_complete'
    for test in ast.walk(tree):
        if not isinstance(test,ast.FunctionDef) or test.name not in contracts:
            continue
        clause=contracts[test.name]
        if any(isinstance(node,ast.Name) and node.id==marker for node in ast.walk(test)):
            continue
        if not re.search(r'Accept a mapping|must be a list of strings',clause,re.I):
            continue
        selected=[name for name in fields if re.search(r'\b'+re.escape(name)+r'\b',clause,re.I)]
        if not selected:
            continue
        extra=[f'{marker} = True',f'self.assertIsInstance({owner}({valid!r}), dict)']
        if re.search(r'Accept a mapping',clause,re.I):
            for invalid in (None,[], 'invalid'):
                extra += ['with self.assertRaises(ValueError):',f'    {owner}({invalid!r})']
        for name in selected:
            kind,values=fields[name]
            invalid_values=([True,False,float(values[0]),min(values)-1,max(values)+1,'invalid'] if kind=='enum' else
                            ['', '   ',None,1] if kind=='string' else
                            [-1,True,False,0.0,'0',None] if kind=='integer' else
                            ['invalid',[1],None,(),{}])
            for invalid in invalid_values:
                fixture=copy.deepcopy(valid)
                fixture[name]=invalid
                extra += [f'with self.subTest(field={name!r}, invalid={invalid!r}):','    with self.assertRaises(ValueError):',f'        {owner}({fixture!r})']
            if kind!='strings':
                missing=copy.deepcopy(valid)
                del missing[name]
                extra += [f'with self.subTest(field={name!r}, missing=True):','    with self.assertRaises(ValueError):',f'        {owner}({missing!r})']
        # The marker is used so it cannot be mistaken for an unused fixture.
        extra.append(f'self.assertTrue({marker})')
        test.body.extend(ast.parse('\n'.join(extra)).body)
        notes.append(test.name+': compiled isolated validation for '+', '.join(selected))
    return (ast.unparse(ast.fix_missing_locations(tree))+'\n',notes) if notes else (source,[])
