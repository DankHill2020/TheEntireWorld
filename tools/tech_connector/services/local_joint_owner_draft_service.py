"""Optional joint authoring of approved small multi-file function edits.

The model sees the whole task once, but every edit is spliced through the existing
exact-owner editor. The ordinary syntax, scope, quality and behavioral gates still
run afterward. This is candidate authoring, never completion or project apply.
"""
import ast,json,os,re
from pathlib import Path
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage

def try_local_joint_owner_draft(workflow,query):
    if os.environ.get('TECH_CONNECTOR_LOCAL_JOINT_OWNER_DRAFT')!='1':return None
    model=str(workflow.selected_model or '')
    if model.startswith(('openai:','anthropic:','google:','claude:','gemini:','x:','grok:')):return None
    root=Path(workflow.root).resolve();chunks=list(workflow.implementation_plan.get('chunks') or [])
    if any(c.get('kind')=='class' for c in chunks):return None
    owners=[c for c in chunks if c.get('kind')=='function' and not str(c.get('owner') or '').startswith('_')]
    paths=list(dict.fromkeys(str(Path(c['path']).resolve()) for c in owners))
    if not 2<=len(paths)<=6 or not 2<=len(owners)<=12:return None
    files=[]
    for raw in paths:
        path=Path(raw)
        try:path.relative_to(root);source=path.read_text(encoding='utf-8');tree=ast.parse(source)
        except (OSError,ValueError,SyntaxError):return None
        if any(isinstance(n,ast.ClassDef) for n in tree.body):return None
        if any((isinstance(node,ast.Import) and any(alias.name.split('.')[0] in {'bpy','maya','unreal','pyfbsdk','substance_painter','PySide2','PySide6'} for alias in node.names)) or (isinstance(node,ast.ImportFrom) and (node.module or '').split('.')[0] in {'bpy','maya','unreal','pyfbsdk','substance_painter','PySide2','PySide6'}) for node in ast.walk(tree)):return None
        files.append((raw,source,source))
    if sum(len(row[2]) for row in files)>16000:return None
    original_files=list(files)
    from tech_connector.services.project_edit.source.normalization import _normalize_generated_files
    files=_normalize_generated_files(files,project_root=str(root),request_prompt=workflow.prompt)
    rows={}
    for index,chunk in enumerate(owners,1):
        source=next(s for p,_,s in files if Path(p).resolve()==Path(chunk['path']).resolve())
        nodes=[n for n in ast.parse(source).body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==chunk['owner']]
        if len(nodes)!=1:return None
        original_source=next(original for path,original,_source in original_files if Path(path).resolve()==Path(chunk['path']).resolve())
        original_nodes=[node for node in ast.parse(original_source).body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name==chunk['owner']]
        if not original_nodes:return None
        original_node=original_nodes[-1]
        if not isinstance(original_node,ast.FunctionDef) or original_node.decorator_list:return None
        clauses=[str(row.get('text') or '') for row in chunk.get('requirements') or []]
        from tech_connector.services.requested_callable_signature_service import explicit_requested_signature
        requested=explicit_requested_signature(chunk['owner'],clauses)
        api_signature=requested or ast.unparse(original_node).splitlines()[0]
        requested_node=ast.parse(api_signature.rstrip(':')+':\n pass').body[0]
        requested_args={argument.arg:argument for argument in [*requested_node.args.posonlyargs,*requested_node.args.args,*requested_node.args.kwonlyargs]}
        original_args={argument.arg:argument for argument in [*original_node.args.posonlyargs,*original_node.args.args,*original_node.args.kwonlyargs]}
        rows['O'+str(index)]={'path':str(Path(chunk['path']).resolve()),'owner':chunk['owner'],'signature':api_signature,
            'requirements':clauses,'allow_return_annotation_repair':original_node.returns is None or bool(requested) and requested_node.returns is not None,
            'allow_parameter_annotation_repair':[name for name,argument in original_args.items() if argument.annotation is None or bool(requested) and name in requested_args and requested_args[name].annotation is not None]}
    from tech_connector.services.verified_project_delegate_service import verified_project_delegate_apis
    from tech_connector.services.executable_reference_service import reference_dependency_apis
    from tech_connector.services.reference_interface_service import inherited_scalar_validation_requirements
    source_trees={path:ast.parse(source) for path,_original,source in original_files}
    for spec in rows.values():
        dependencies=verified_project_delegate_apis(source_trees,spec['owner'],spec['requirements'])
        spec['verified_project_helpers']=[{'name':item['name'],'signature':item['signature'],'module':'.'.join(Path(item['path']).relative_to(root).with_suffix('').parts)} for item in dependencies]
        signature_node=ast.parse(spec['signature'].rstrip(':')+':\n pass').body[0]
        parameters={argument.arg for argument in [*signature_node.args.posonlyargs,*signature_node.args.args,*signature_node.args.kwonlyargs]}
        inherited=inherited_scalar_validation_requirements(spec['requirements'],reference_dependency_apis(original_files,spec['owner'],chunks),parameters)
        spec['requirements']=list(dict.fromkeys([*spec['requirements'],*inherited]))
    stage=ProjectEditPromptStage(key='local_joint_owner_draft',label='Drafting approved multi-file edits',
        system_prompt='Implement the complete approved task across these existing Python functions. Return JSON with replacements: every exact owner ID mapped to one complete raw Python function. See the whole task and all supplied files together, so direct helpers and wrappers compose correctly. Each replacement must retain that functions exact name, parameter names, defaults and decorators. Follow original declared or requested types; do not coerce correct real arithmetic to fit annotations inferred from broken stubs. Add substantive type hints and public docstrings with :param and :return: fields. Put needed verified project or standard-library imports INSIDE that function. Use Python 3.9 compatible annotations. Do not return module-level imports, sibling definitions, tests, whole files, Markdown, invented APIs or extra JSON fields. Preserve unrelated working behavior. When filtering records, preserve complete records unless the request explicitly projects a field. Every helper explicitly required for a caller must execute with all required arguments from its supplied verified signature, including context parameters. Consume its returned records before applying caller-owned filtering; do not pre-filter by duplicating the helpers conversion. Every helper explicitly required for a caller must execute; do not substitute equivalent-looking arithmetic or a partial readiness condition. Follow direct helper delegation; do not run a helper and then redundantly run its transitive dependencies over the same one-shot input. Input types are preconditions unless rejection is explicitly requested. Required argument validation, including empty-input validation, must execute when the function is called; a yield anywhere in that function defers its entire body. Preserve the required concrete return shape and use eager collections when required; do not turn a tuple-returning API into a lazy generator.',
        user_prompt=json.dumps({'approved_request':workflow.prompt,'owners':{key:{**spec,'path':str(Path(spec['path']).relative_to(root))} for key,spec in rows.items()},'approved_file_sources':[{ 'path':str(Path(p).relative_to(root)),'source':s} for p,_,s in original_files]}),
        response_format={'type':'object','properties':{'replacements':{'type':'object','properties':{key:{'type':'string'} for key in rows},'required':list(rows),'additionalProperties':False}},'required':['replacements'],'additionalProperties':False},
        num_ctx=8192,num_predict=4000,metadata={'disable_thinking':True})
    estimated_tokens=(len(stage.system_prompt)+len(stage.user_prompt)+2)//3+stage.num_predict+384
    if estimated_tokens>stage.num_ctx:
        workflow.timings.append({'stage':'local_joint_owner_draft_setup','model':'deterministic','elapsed_ms':0.0,'draft_rejected':'Joint context exceeds bounded local draft budget.','estimated_tokens':estimated_tokens})
        return None
    response,timing=query(stage,selected_model=model,settings=workflow.settings,timeout=workflow.timeout)
    timing.update(stage='local_joint_owner_draft',owner_count=len(rows),file_count=len(files))
    try:payload=json.loads(response);replacements=payload['replacements'];valid=isinstance(payload,dict) and set(payload)=={'replacements'} and isinstance(replacements,dict) and set(replacements)==set(rows) and all(isinstance(s,str) for s in replacements.values())
    except (ValueError,KeyError,TypeError):valid=False
    if not valid:
        workflow.timings.append({**timing,'draft_rejected':'Invalid replacement schema.'});return None
    from tech_connector.services.project_edit.repair.symbols import apply_project_edit_generated_symbol_repair
    from tech_connector.services.repair_prompt_enforcement_service import normalize_repair_response
    accepted=[];rejected=[]
    for key,spec in rows.items():
        repair_stage=ProjectEditPromptStage(key='function_repair',label='Normalize owner draft',system_prompt='',user_prompt='',metadata={'canonical_repair_contract':{'callable_name':spec['owner']}})
        replacement,_=normalize_repair_response(repair_stage,replacements[key])
        from tech_connector.services.owner_stdlib_import_service import restore_requested_stdlib_imports
        original_module=next(source for path,_original,source in files if str(Path(path).resolve())==spec['path'])
        replacement,restored_imports=restore_requested_stdlib_imports(replacement,original_module,workflow.prompt)
        if restored_imports:timing.setdefault('restored_requested_stdlib_imports',[]).append({'owner':spec['owner'],'modules':restored_imports})
        updated,errors=apply_project_edit_generated_symbol_repair(files,path=spec['path'],symbol=spec['owner'],replacement_response=replacement,forbidden_names=[],approved_signature=spec['signature'],allow_return_annotation_repair=spec['allow_return_annotation_repair'],allow_parameter_annotation_repair=set(spec['allow_parameter_annotation_repair']))
        if errors:rejected.append({'owner':spec['owner'],'errors':errors});continue
        if updated!=files:accepted.append((spec['path'],spec['owner']))
        files=updated
    timing.update(accepted_owners=[name for _,name in accepted],rejected_owners=rejected)
    workflow.timings.append(timing)
    if not accepted:return None
    if re.search(r'\bdocstrings?\b', workflow.prompt, re.I):
        from tech_connector.services.native_documentation_repair_service import repair_native_documentation
        documentation_findings=['Requested docstrings are missing: '+owner for _,owner in accepted]
        documented,doc_timing=repair_native_documentation(files,documentation_findings,request=workflow.prompt,query=query,selected_model=model,settings=workflow.settings,timeout=workflow.timeout)
        doc_timing['stage']='local_joint_documentation'
        workflow.timings.append(doc_timing)
        if doc_timing.get('ok'):files=documented
    if workflow.status_callback:workflow.status_callback('Joint multi-file draft accepted as an unverified candidate; ordinary validation and behavioral proof remain required.')
    return files,accepted
