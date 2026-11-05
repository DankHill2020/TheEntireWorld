"""Reuse the bounded rename editor for candidate-blind reference source."""
import ast,json
from dataclasses import replace
from tech_connector.services.binding_rename_service import binding_rename_spec,apply_binding_rename

def reference_binding_rename_stage(stage,source):
 try:tree=ast.parse(source)
 except SyntaxError:return None
 functions=[n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))]
 if len(functions)!=1 or any(not isinstance(n,(ast.Import,ast.ImportFrom,ast.FunctionDef,ast.AsyncFunctionDef)) for n in tree.body):return None
 spec=binding_rename_spec(ast.unparse(functions[0]))
 if not spec:return None
 current=replace(stage,key='independent_reference_binding_rename',system_prompt='Choose a fresh local result identifier to resolve the exact helper collision in this independent reference. Return JSON with replacement_identifier only. The source editor renames that binding and result uses, preserving the original helper call and every unrelated statement. Do not return code.',user_prompt=json.dumps(spec),response_format={'type':'object','properties':{'replacement_identifier':{'type':'string'}},'required':['replacement_identifier'],'additionalProperties':False},num_predict=96,metadata={**stage.metadata,'disable_thinking':True})
 return current,{'reference_source':source,'binding_spec':spec}

def apply_reference_binding_rename(response,plan):
 updated,errors=apply_binding_rename(response,plan['binding_spec'])
 if errors:return plan['reference_source'],errors
 tree=ast.parse(plan['reference_source']);new=ast.parse(updated).body[0]
 tree.body=[new if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==new.name else n for n in tree.body]
 return ast.unparse(tree)+'\n',[]
