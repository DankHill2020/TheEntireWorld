"""Ground final-review mechanical presence claims in current Python source."""
import ast,re

def quality_presence_facts(files):
    facts=[]
    for path,_,source in files:
        try:tree=ast.parse(source)
        except SyntaxError:continue
        def visit(body,prefix=''):
            for node in body:
                if isinstance(node,ast.ClassDef):visit(node.body,prefix+node.name+'.')
                if not isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):continue
                args=[*node.args.posonlyargs,*node.args.args,*node.args.kwonlyargs]
                if node.args.vararg:args.append(node.args.vararg)
                if node.args.kwarg:args.append(node.args.kwarg)
                args=[arg for arg in args if arg.arg not in {'self','cls'}]
                doc=ast.get_docstring(node) or ''
                facts.append({'path':str(path).replace('\\','/'),'symbol':prefix+node.name,'complete_type_hints':all(arg.annotation is not None for arg in args) and node.returns is not None,'docstring_present':bool(doc),'documented_parameters':[arg.arg for arg in args if re.search(r':param\s+'+re.escape(arg.arg)+r'\s*:',doc)],'return_field_present':bool(re.search(r':returns?\s*:',doc)),'docstring':doc})
        visit(tree.body)
    return facts

def quality_presence_conflicts(payload,ledger,files):
    if not isinstance(payload,dict) or not isinstance(payload.get('issues'),list):return []
    requirements={str(row.get('id') or row.get('requirement_id') or ''):str(row.get('text') or '') for row in ledger}
    facts=quality_presence_facts(files);errors=[]
    for issue in payload['issues']:
        if not isinstance(issue,dict):continue
        requirement=requirements.get(str(issue.get('requirement_id') or ''),'')
        if not re.search(r'type hints?|annotations?|docstrings?',requirement,re.I):continue
        owner=str(issue.get('owner') or '')
        if ':' not in owner:continue
        path,symbol=owner.rsplit(':',1);path=path.replace('\\','/')
        if '/' not in path and path.endswith('.py'):path=path[:-3].replace('.','/')+'.py'
        matches=[fact for fact in facts if fact['symbol']==symbol and (fact['path']==path or fact['path'].endswith('/'+path))]
        if len(matches)!=1:continue
        fact=matches[0];evidence=str(issue.get('evidence') or '')
        type_absence=bool(re.search(r'\b(?:lacks?|missing|without|no|does not have)\s+(?:(?:any|complete|public)\s+)?(?:type hints?|annotations?)\b',evidence,re.I))
        doc_absence=bool(re.search(r'\b(?:lacks?|missing|without|no|does not have)\s+(?:(?:a|any|public)\s+)?docstrings?\b',evidence,re.I))
        contradicted=(type_absence and fact['complete_type_hints']) or (doc_absence and fact['docstring_present'])
        if contradicted:
            errors.append('Final requirement review supplied ungrounded obligation evidence: '+owner+' has source-verified '+('complete parameter/return annotations' if type_absence and fact['complete_type_hints'] else 'a docstring')+'. Reinspect the supplied exact source; withdraw the false absence claim or identify a specific actual semantic/usefulness defect. No implementation readiness verdict is inferred from presence alone.')
    return errors
