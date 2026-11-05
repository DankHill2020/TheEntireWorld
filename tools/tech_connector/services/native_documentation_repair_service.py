"""One bounded documentation-only repair of an otherwise completed native draft."""
import ast,json,re,textwrap
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage

def _callables(tree,prefix=''):
    for node in getattr(tree,'body',[]):
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
            name=prefix+'.'+node.name if prefix else node.name
            if not isinstance(node,ast.ClassDef):yield name,node
            yield from _callables(node,name)

def _logic(source):
    tree=ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node,(ast.Module,ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
            if node.body and isinstance(node.body[0],ast.Expr) and isinstance(node.body[0].value,ast.Constant) and isinstance(node.body[0].value.value,str):node.body.pop(0)
    return ast.dump(tree,include_attributes=False)

def repair_native_documentation(files,errors,*,request,query,selected_model,settings,timeout):
    """Change rejected docstrings only; caller must rerun preview and staged tests."""
    prefixes=('Requested useful docstrings are too vague:','Requested docstrings are missing:')
    if not errors or not all(str(error).startswith(prefixes) for error in errors):return files,{'ok':False,'reason':'not_documentation_only'}
    from tech_connector.services.helper_documentation_service import callable_documentation_repair_payload,callable_documentation_response_schema,apply_callable_documentation
    rejected_names=set()
    for error in errors:
        if str(error).startswith(prefixes[0]):
            names=re.findall(r'([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s+uses\b',str(error)[len(prefixes[0]):])
        else:
            parts=re.split(r'[,;]',str(error)[len(prefixes[1]):])
            names=[part.strip().strip('`\"\'[] ') for part in parts]
            if any(not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',name) for name in names):names=[]
        if not names:return files,{'ok':False,'reason':'unrecognized_documentation_findings'}
        rejected_names.update(names)
    targets={};properties={};payload={};counts={}
    for index,(path,_original,source) in enumerate(files):
        try:tree=ast.parse(source)
        except SyntaxError:return files,{'ok':False,'reason':'source_does_not_parse'}
        for name,node in _callables(tree):
            matching={rejected for rejected in rejected_names if name==rejected or '.' not in rejected and node.name==rejected}
            if not matching:continue
            if any(isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and child is not node for child in ast.walk(node)):return files,{'ok':False,'reason':'nested_owner_requires_existing_flow'}
            if node.body[0].lineno==node.lineno:return files,{'ok':False,'reason':'inline_owner_requires_layout_repair'}
            key='D'+str(len(targets)+1);isolated=ast.unparse(node)
            schema=callable_documentation_response_schema(isolated)
            properties[key]=schema['properties'][node.name]
            targets[key]={'index':index,'name':name,'node':node,'source':isolated}
            payload[key]={'file':str(path),'qualified_owner':name,'evidence':callable_documentation_repair_payload(isolated,errors)}
            for rejected in matching:counts[rejected]=counts.get(rejected,0)+1
    if not targets or set(counts)!=rejected_names or any(count>1 for count in counts.values()):return files,{'ok':False,'reason':'missing_or_ambiguous_documentation_owner'}
    if len(targets)>12 or sum(len(item['source']) for item in targets.values())>16000:return files,{'ok':False,'reason':'documentation_batch_too_large'}
    stage=ProjectEditPromptStage(key='callable_documentation',label='Refining native draft documentation',
        system_prompt='Write precise Python docstrings for these exact rejected callable descriptions. Return JSON keyed by every supplied target ID, with summary, parameters, returns and raises as specified. Explain the supplied implementation and original request concretely, including units and meaningful value ranges. Do not write code, signatures, file edits, generic descriptions such as input value or calculated result, or undocumented APIs. Only prose is accepted; executable logic cannot be changed by this action.',
        user_prompt=json.dumps({'original_request':request,'rejected_findings':errors,'targets':payload}),
        response_format={'type':'object','properties':properties,'required':list(properties),'additionalProperties':False},num_ctx=8192,num_predict=2400,metadata={'repair_scope':'documentation_only','disable_thinking':True})
    response,timing=query(stage,selected_model=selected_model,settings=settings,timeout=timeout)
    timing={**timing,'stage':'codex_targeted_documentation_repair','documentation_only':True,'target_count':len(targets)}
    try:answer=json.loads(response)
    except (ValueError,TypeError):return files,{**timing,'ok':False,'reason':'invalid_documentation_json'}
    if not isinstance(answer,dict) or set(answer)!=set(targets):return files,{**timing,'ok':False,'reason':'invalid_documentation_target_ids'}
    edits={}
    for key,spec in targets.items():
        updated=apply_callable_documentation(spec['source'],json.dumps({spec['node'].name:answer[key]}))
        if updated==spec['source']:return files,{**timing,'ok':False,'reason':'documentation_not_repaired'}
        repaired=ast.parse(updated).body[0];documentation=ast.get_docstring(repaired,clean=False)
        if not documentation:return files,{**timing,'ok':False,'reason':'empty_documentation'}
        node=spec['node'];index=spec['index'];lines=files[index][2].splitlines(keepends=True)
        first=node.body[0];has_doc=isinstance(first,ast.Expr) and isinstance(first.value,ast.Constant) and isinstance(first.value.value,str)
        start=first.lineno-1;end=int(first.end_lineno) if has_doc else start
        if has_doc:
            tail=lines[end-1].encode('utf-8')[first.end_col_offset:].decode('utf-8').strip()
            if tail and not tail.startswith('#'):return files,{**timing,'ok':False,'reason':'inline_documentation_statement'}
        indent=re.match(r'\s*',lines[start]).group(0)
        literal=ast.unparse(ast.Module(body=[ast.Expr(value=ast.Constant(value=documentation))],type_ignores=[]))
        replacement=textwrap.indent(literal,indent)+'\n'
        edits.setdefault(index,[]).append((start,end,replacement))
    result=list(files)
    for index,changes in edits.items():
        path,original,source=files[index];lines=source.splitlines(keepends=True)
        for start,end,replacement in sorted(changes,reverse=True):lines[start:end]=[replacement]
        updated=''.join(lines)
        try:unchanged=_logic(source)==_logic(updated)
        except SyntaxError:unchanged=False
        if not unchanged:return files,{**timing,'ok':False,'reason':'executable_syntax_changed'}
        result[index]=(path,original,updated)
    return result,{**timing,'ok':True,'source_logic_unchanged':True}
