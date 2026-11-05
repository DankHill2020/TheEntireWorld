"""Candidate-blind adjudication of a fixture/reference contradiction."""
from __future__ import annotations
import ast,json,os
from typing import Any
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.reference_repair_context_service import compact_reference_repair_context

def owner_reference_source(source: str, owner: str) -> str:
    """Extract one oracle owner and shared declarations, excluding sibling bodies."""
    tree=ast.parse(source)
    tree.body=[n for n in tree.body if isinstance(n,(ast.Import,ast.ImportFrom,ast.Assign,ast.AnnAssign)) or isinstance(n,ast.FunctionDef) and n.name==owner]
    if sum(isinstance(n,ast.FunctionDef) and n.name==owner for n in tree.body)!=1:raise ValueError('Oracle owner must occur exactly once.')
    return compact_reference_repair_context(ast.unparse(tree)+'\n')

def build_counterexample_review(source: str, owner: str, requirements: list[str], request: str, probes: str, findings: list[str]) -> ProjectEditPromptStage:
    """Ask which authoring artifact violates the original contract; never include production."""
    return ProjectEditPromptStage('independent_reference_counterexample','Checking a disputed test expectation',
        'Diagnose which artifact violates the original request. reference_implementation means the independent function returned or raised incorrectly; test_input_or_assertion means the selected test expectation is not required; unresolved means insufficient evidence. '
        'A missing required exception is a reference_implementation defect. Return only decision and a concrete reason citing the original clause. No production code or outputs are provided.',
        json.dumps({'original_request':request,'owner':owner,'owner_requirements':requirements,
            'model_selected_fixtures':probes,'reference_only_failures':[finding[finding.find('{'):] if '{' in finding else finding.removeprefix('Independent reference fixture preflight:') for finding in findings]}),
        response_format={'type':'object','properties':{'decision':{'type':'string','enum':['reference_implementation','test_input_or_assertion','unresolved']},'reason':{'type':'string','minLength':1}},'required':['decision','reason'],'additionalProperties':False},
        num_ctx=8192,num_predict=300,timeout=45,metadata={'disable_thinking':True,'candidate_body_excluded':True,'candidate_outputs_excluded':True})

def build_counterexample_regeneration(source: str, owner: str, requirements: list[str], request: str, reason: str) -> ProjectEditPromptStage:
    """Regenerate from original requirements without the rejected algorithm or candidate."""
    if os.environ.get('TECH_CONNECTOR_REFERENCE_SNIPPET_REPAIR')=='1':
        return ProjectEditPromptStage('independent_reference_regeneration','Repairing an independent test reference',
            'Repair only the independent reference function using exact literal old/new replacements. Return JSON edits. Do not rewrite documentation or the entire function. '
            'Fix the specific failing input in failure_context. Identify the original clause requiring its exception. Do not alter existing type checks unless that failure implicates them. Preserve unrelated successful branches. Use the original request and observed reference failure to locate missing executable behavior. Preserve existing branches and defaults. Each old snippet must occur exactly once. Include correct indentation. '
            'For a required rejection, add an actual raise on the rejected input; merely filtering it out does not reject it. Do not change test inputs or assertions.',
            json.dumps({'original_request':request,'owner_requirements':requirements,'failure_context':reason,'reference':owner_reference_source(source,owner)}),
            response_format={'type':'object','properties':{'edits':{'type':'array','minItems':1,'maxItems':3,'items':{'type':'object','properties':{'old':{'type':'string','minLength':1},'new':{'type':'string'}},'required':['old','new'],'additionalProperties':False}}},'required':['edits'],'additionalProperties':False},
            num_ctx=8192,num_predict=1000,timeout=45,metadata={'disable_thinking':True,'candidate_body_excluded':True,'candidate_outputs_excluded':True})
    arguments=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name==owner).args
    return ProjectEditPromptStage('independent_reference_regeneration','Repairing an independent test reference',
        'Implement exactly one pure Python reference function from the original request and all owner requirements. Return raw Python source only, containing the complete executable function and necessary imports. No JSON wrapper or Markdown. '
        'Preserve the exact public arguments. Do not return pass, placeholders or explanations instead of code. Do not add sibling functions, filesystem operations or extra rejection rules. '
        'When failure says an expected exception was not raised, identify the exact rejected input condition in the original request and add its executable validation. Filtering out an invalid input is not raising. A docstring change or unchanged function cannot fix this failure. Before the function, write a brief Python comment naming the missing validation and where it must execute. The stated defect must be fixed while preserving every original clause, optional defaults, input ownership, ordering and boundary semantics. '
        'The supplied reference is independently model-written and may be wrong. Repair it conservatively against the original request; retain correct branches rather than replacing its algorithm wholesale. No production implementation or outputs are available. This code will be checked against the disputed test and all previously accepted proofs.',
        json.dumps({'original_request':request,'owner_requirements':requirements,'public_signature':owner+'('+ast.unparse(arguments)+')','identified_reference_defect':reason,'independent_reference_to_repair':owner_reference_source(source,owner)}),
        response_format=None,
        num_ctx=8192,num_predict=1800,timeout=45,metadata={'native_reference_source':True,'disable_thinking':True,'candidate_body_excluded':True,'candidate_outputs_excluded':True})

def apply_counterexample_verdict(response: str, source: str, owner: str, files: list[tuple[str,str,str]], requirements: list[str]) -> tuple[str,str,str,list[str]]:
    """Apply a model-selected edit only to the independent owner, retaining sibling algorithms."""
    from tech_connector.services.literal_source_edit_service import apply_literal_source_edits
    from tech_connector.services.executable_reference_service import parse_reference
    try:
        answer=json.loads(response)
        if isinstance(answer,dict) and 'requirement_plan' in answer:
            plan=answer.pop('requirement_plan')
            if not isinstance(plan,list) or len(plan)<len(requirements) or any(not isinstance(step,str) or not step.strip() for step in plan):raise ValueError('Reference plan must cover all original clauses.')
        if isinstance(answer,dict) and set(answer)=={'decision','reason','source'}:
            if not isinstance(answer['source'],str):raise ValueError('Reference source must be text.')
            proposed=answer.pop('source')
            if answer['decision'] in {'test_input_or_assertion','fixture','unresolved'}:
                if proposed.strip()!='pass':raise ValueError('Non-reference verdict cannot edit the oracle.')
                answer['edits']=[]
            else:answer['edits']=[{'old':owner_reference_source(source,owner),'new':proposed}]
            answer.pop('source',None)
        if isinstance(answer,dict):answer['decision']={'reference_implementation':'reference','test_input_or_assertion':'fixture'}.get(answer.get('decision'),answer.get('decision'))
        if not isinstance(answer,dict) or set(answer)!={'decision','reason','edits'} or answer['decision'] not in {'reference','fixture','unresolved'} or not isinstance(answer['reason'],str) or not answer['reason'].strip() or not isinstance(answer['edits'],list):raise ValueError('Invalid counterexample review shape.')
        decision=answer['decision'];reason=answer['reason'][:1000]
        if decision!='reference':
            if answer['edits']:raise ValueError('Only a reference verdict may edit the oracle.')
            return source,decision,reason,[]
        before=owner_reference_source(source,owner)
        edited,errors=apply_literal_source_edits(before,json.dumps({'edits':answer['edits']}))
        if errors:return source,decision,reason,errors
        old_tree=ast.parse(before);edited_tree=ast.parse(edited)
        old_globals=[ast.dump(n) for n in old_tree.body if not isinstance(n,(ast.FunctionDef,ast.Import,ast.ImportFrom))]
        new_globals=[ast.dump(n) for n in edited_tree.body if not isinstance(n,(ast.FunctionDef,ast.Import,ast.ImportFrom))]
        if old_globals!=new_globals:raise ValueError('Oracle repair cannot alter shared global declarations.')
        if any(isinstance(n,(ast.FunctionDef,ast.ClassDef)) and (not isinstance(n,ast.FunctionDef) or n.name!=owner) for n in edited_tree.body):raise ValueError('Oracle repair cannot introduce sibling definitions.')
        validated,errors=parse_reference(json.dumps({'source':edited}),files,owner,requirements)
        if errors:return source,decision,reason,errors
        replacement=ast.parse(validated);function=next(n for n in replacement.body if isinstance(n,ast.FunctionDef) and n.name==owner)
        def executable_body(node: ast.FunctionDef) -> list[str]:
            body=list(node.body)
            if body and isinstance(body[0],ast.Expr) and isinstance(body[0].value,ast.Constant) and isinstance(body[0].value.value,str):body=body[1:]
            return [ast.dump(statement) for statement in body]
        prior=next(n for n in old_tree.body if isinstance(n,ast.FunctionDef) and n.name==owner)
        if executable_body(prior)==executable_body(function):
            raise ValueError('Reference repair made no executable body change; comments, annotations and docstrings cannot fix a runtime failure.')
        import copy
        old_function=next(n for n in old_tree.body if isinstance(n,ast.FunctionDef) and n.name==owner)
        before_args=copy.deepcopy(old_function.args);after_args=copy.deepcopy(function.args)
        for arguments in (before_args,after_args):
            for argument in [*arguments.posonlyargs,*arguments.args,*arguments.kwonlyargs,*([arguments.vararg] if arguments.vararg else []),*([arguments.kwarg] if arguments.kwarg else [])]:argument.annotation=None;argument.type_comment=None
        if ast.dump(before_args)!=ast.dump(after_args):raise ValueError('Oracle repair must retain the exact public argument shape.')

        original=ast.parse(source);found=False
        for index,node in enumerate(original.body):
            if isinstance(node,ast.FunctionDef) and node.name==owner:original.body[index]=function;found=True
        if not found:raise ValueError('Oracle owner disappeared.')
        imports={ast.dump(n) for n in original.body if isinstance(n,(ast.Import,ast.ImportFrom))}
        extra=[n for n in replacement.body if isinstance(n,(ast.Import,ast.ImportFrom)) and ast.dump(n) not in imports]
        position=0
        while position<len(original.body) and (isinstance(original.body[position],ast.ImportFrom) and original.body[position].module=='__future__' or isinstance(original.body[position],ast.Expr) and isinstance(original.body[position].value,ast.Constant) and isinstance(original.body[position].value.value,str)):position+=1
        original.body[position:position]=extra
        rendered=ast.unparse(ast.fix_missing_locations(original))+'\n'
        compile(rendered,'<independent_reference_repair>','exec')
        return rendered,decision,reason,[]
    except (ValueError,KeyError,TypeError,SyntaxError,StopIteration) as error:
        return source,'unresolved','', ['Counterexample oracle repair rejected: '+str(error)]

def replace_embedded_reference(proof: str, before: str, after: str) -> str:
    """Change only the exact reference compile payload; preserve all test inputs and assertions."""
    from tech_connector.services.executable_reference_service import REFERENCE_NAMESPACE
    tree=ast.parse(proof);changed=False
    for node in ast.walk(tree):
        if not isinstance(node,ast.Call) or not isinstance(node.func,ast.Name) or node.func.id!='exec' or len(node.args)<2 or not isinstance(node.args[1],ast.Name) or node.args[1].id!=REFERENCE_NAMESPACE:continue
        compiled=node.args[0]
        if isinstance(compiled,ast.Call) and isinstance(compiled.func,ast.Name) and compiled.func.id=='compile' and compiled.args and isinstance(compiled.args[0],ast.Constant) and compiled.args[0].value==before:
            compiled.args[0]=ast.Constant(value=after);changed=True
    if not changed:
        if REFERENCE_NAMESPACE in proof:raise ValueError('Existing oracle payload could not be matched exactly.')
        return proof
    return ast.unparse(ast.fix_missing_locations(tree))+'\n'
