import json,unittest
from tech_connector.services.project_edit_agent_part_01 import parse_project_edit_chunk_plan
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
class MixedOwnerTests(unittest.TestCase):
 def parse(self,text,decls,owners,role='behavior'):
  stage=ProjectEditPromptStage(key='test',label='test',system_prompt='',user_prompt='',metadata={'requirements':[{'requirement_id':'R1','text':text}],'declarations':decls})
  return parse_project_edit_chunk_plan(json.dumps({'assignments':[{'requirement_id':'R1','declaration_ids':owners,'semantic_role':role}]}),stage=stage)
 def test_mixed_callable_constraints_resolve_unique_same_file_owner(self):
  d=[{'declaration_id':'M','kind':'module','path':'a.py'},{'declaration_id':'F','kind':'function','path':'a.py'},{'declaration_id':'G','kind':'function','path':'b.py'}]
  rows,errors=self.parse('Do not duplicate helper logic',d,['M','G']);self.assertEqual([],errors);self.assertEqual(['F','G'],rows[0]['declaration_ids'])
 def test_ambiguous_function_owner_is_not_guessed(self):
  d=[{'declaration_id':'M','kind':'module','path':'a.py'},{'declaration_id':'F','kind':'function','path':'a.py'},{'declaration_id':'G','kind':'function','path':'a.py'}]
  rows,errors=self.parse('Do not duplicate helper logic',d,['M']);self.assertEqual([],errors);self.assertEqual(['M'],rows[0]['declaration_ids'])
 def test_module_operation_remains_module_owned(self):
  d=[{'declaration_id':'M','kind':'module','path':'a.py'},{'declaration_id':'F','kind':'function','path':'a.py'}]
  rows,errors=self.parse('Configure the module entry point',d,['M']);self.assertEqual([],errors);self.assertEqual(['M'],rows[0]['declaration_ids'])

 def test_deterministic_planner_mixed_assignments_use_shared_recovery(self):
  from tech_connector.services.project_edit_workflow_runner_planning import _recover_unique_callable_owner_assignments as recover
  declarations=[{'declaration_id':'M','owner':'<module>','path':'a.py'},{'declaration_id':'F','owner':'helper','path':'a.py'},{'declaration_id':'G','owner':'wrapper','path':'b.py'}]
  assignments=[{'requirement_id':'R1','semantic_role':'behavior','declaration_ids':['M','G']}]
  self.assertEqual(['R1'],recover(assignments,declarations,{'R1':'Do not duplicate helper logic'}));self.assertEqual(['F','G'],assignments[0]['declaration_ids'])
 def test_deterministic_recovery_preserves_module_operations_and_ambiguity(self):
  from tech_connector.services.project_edit_workflow_runner_planning import _recover_unique_callable_owner_assignments as recover
  declarations=[{'declaration_id':'M','owner':'<module>','path':'a.py'},{'declaration_id':'F','owner':'helper','path':'a.py'}]
  assignments=[{'requirement_id':'R1','semantic_role':'behavior','declaration_ids':['M']}]
  self.assertEqual([],recover(assignments,declarations,{'R1':'Configure the module entry point'}))
  declarations.append({'declaration_id':'G','owner':'other','path':'a.py'})
  self.assertEqual([],recover(assignments,declarations,{'R1':'Do not duplicate helper logic'}));self.assertEqual(['M'],assignments[0]['declaration_ids'])
