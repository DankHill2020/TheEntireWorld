"""Model-selected local rename for an exact, statically rejected helper collision."""
import ast,json,keyword,os
from dataclasses import replace

def binding_rename_spec(source):
 try:tree=ast.parse(source)
 except SyntaxError:return None
 if len(tree.body)!=1 or not isinstance(tree.body[0],(ast.FunctionDef,ast.AsyncFunctionDef)):return None
 function=tree.body[0]
 from tech_connector.services.local_callable_shadowing_service import local_callable_shadowing_errors
 if not local_callable_shadowing_errors(function):return None
 candidates=[n for n in ast.walk(function) if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name) and isinstance(n.value,ast.Call) and isinstance(n.value.func,ast.Name) and n.targets[0].id==n.value.func.id]
 if len(candidates)!=1:return None
 assignment=candidates[0];name=assignment.targets[0].id
 stores=[n for n in ast.walk(function) if isinstance(n,ast.Name) and n.id==name and isinstance(n.ctx,ast.Store)]
 if len(stores)!=1:return None
 if any(isinstance(n,(ast.Global,ast.Nonlocal)) for n in ast.walk(function)):return None
 if any(isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)) and n is not function for n in ast.walk(function)):return None
 calls=[n for n in ast.walk(function) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id==name]
 if calls!=[assignment.value]:return None
 if any(isinstance(n,ast.Name) and n.id==name for value in [*assignment.value.args,*[k.value for k in assignment.value.keywords]] for n in ast.walk(value)):return None
 return {'source':source,'owner':function.name,'binding':name,'assignment_line':assignment.lineno}

def prepare_binding_rename(stage):
 if os.environ.get('TECH_CONNECTOR_BINDING_RENAME_TOOL')!='1' or stage.key!='function_repair':return stage
 contract=(stage.metadata or {}).get('canonical_repair_contract') or {}
 source=str(contract.get('rejected_source_under_repair') or '')
 spec=binding_rename_spec(source)
 if not spec:return stage
 metadata={k:v for k,v in stage.metadata.items() if k not in {'literal_function_edit','line_function_edit','complete_validation_repair','final_source_envelope','owner_checklist_ids'}}
 metadata['binding_rename']=spec
 return replace(stage,system_prompt='Choose a fresh local result identifier to resolve this proven helper-name collision. Return JSON with replacement_identifier only. The editor will rename the single result binding and its uses while preserving the original helper call, function signature and all unrelated statements. Choose an identifier absent from the source. Do not return code.',user_prompt=json.dumps(spec),response_format={'type':'object','properties':{'replacement_identifier':{'type':'string'}},'required':['replacement_identifier'],'additionalProperties':False},num_predict=96,metadata=metadata)

def apply_binding_rename(response,spec):
 source=spec['source'];current=binding_rename_spec(source)
 if current!=spec:return source,['Binding rename snapshot is not eligible.']
 try:payload=json.loads(response);name=payload['replacement_identifier']
 except (ValueError,KeyError,TypeError):return source,['Binding rename requires a replacement identifier.']
 tree=ast.parse(source);function=tree.body[0]
 used={n.id for n in ast.walk(function) if isinstance(n,ast.Name)}|{n.arg for n in ast.walk(function) if isinstance(n,ast.arg)}
 if set(payload)!={'replacement_identifier'} or not isinstance(name,str) or not name.isidentifier() or keyword.iskeyword(name) or name in used:return source,['Replacement identifier must be fresh and valid.']
 class Rename(ast.NodeTransformer):
  def visit_Call(self,node):
   if isinstance(node.func,ast.Name) and node.func.id==spec['binding'] and node.lineno==spec['assignment_line']:
    for arg in node.args:self.visit(arg)
    for keyword_arg in node.keywords:self.visit(keyword_arg.value)
    return node
   return self.generic_visit(node)
  def visit_Name(self,node):
   if node.id==spec['binding']:node.id=name
   return node
 Rename().visit(function);ast.fix_missing_locations(tree)
 from tech_connector.services.local_callable_shadowing_service import local_callable_shadowing_errors
 errors=local_callable_shadowing_errors(function)
 return (source,errors) if errors else (ast.unparse(tree)+'\n',[])
