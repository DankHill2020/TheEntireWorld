import json,unittest
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.project_edit_agent_part_01 import parse_project_edit_chunk_plan
from tech_connector.services.executable_reference_service import parse_reference,reference_dependency_apis
class ExplicitOwnerReferenceTests(unittest.TestCase):
 def test_dependency_name_does_not_override_explicit_file(self):
  stage=ProjectEditPromptStage(key='chunk',label='Plan',system_prompt='',user_prompt='',metadata={'requirements':[{'requirement_id':'R1','text':'In consumer.py return provider(value) only when ready.'}],'declarations':[{'declaration_id':'P','path':'provider.py','owner':'provider','kind':'function'},{'declaration_id':'C','path':'consumer.py','owner':'consume','kind':'function'}]})
  rows,errors=parse_project_edit_chunk_plan(json.dumps({'assignments':[{'requirement_id':'R1','declaration_ids':['P'],'semantic_role':'behavior','depends_on':['P']}]}),stage=stage)
  self.assertEqual([],errors);self.assertEqual(['C'],rows[0]['declaration_ids']);self.assertEqual(['P'],rows[0]['depends_on'])
 def test_evidenced_reference_sibling_echo_is_discarded_not_executed(self):
  files=[('providers.py','','def helper(x): return x+1'),('consumer.py','','def consume(x): return helper(x)')]
  source,errors=parse_reference('def helper(x): return 999\ndef consume(x): return helper(x)',files,'consume',['Call helper.'])
  self.assertEqual([],errors);self.assertNotIn('999',source);namespace={'helper':lambda x:x+1};exec(source,namespace);self.assertEqual(3,namespace['consume'](2))
 def test_unknown_reference_sibling_remains_rejected(self):
  _,errors=parse_reference('def invented(x): return x\ndef consume(x): return invented(x)',[('consumer.py','','def consume(x): return x')],'consume',['Return x.'])
  self.assertTrue(errors)
 def test_extra_candidate_import_is_not_direct_delegation_contract(self):
  files=[('helpers.py','','def direct(x): return x\ndef extra(x): return x'),('consumer.py','','from helpers import direct,extra\ndef consume(x): return direct(extra(x))')]
  chunks=[{'owner':'consume','requirements':[{'text':'Call direct with x.'}]},{'owner':'direct','requirements':[]},{'owner':'extra','requirements':[]}]
  self.assertEqual(['direct'],[r['name'] for r in reference_dependency_apis(files,'consume',chunks)])
