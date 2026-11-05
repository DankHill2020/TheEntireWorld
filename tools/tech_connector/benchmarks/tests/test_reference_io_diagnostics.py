import json,unittest,os
from types import SimpleNamespace
from unittest.mock import patch
from tech_connector.services.executable_reference_service import parse_reference
class ReferenceIoDiagnosticTests(unittest.TestCase):
 def test_forbidden_call_finding_names_the_exact_call_and_line(self):
  source='from pathlib import Path\ndef f(folder):\n    path=Path(folder)\n    path.mkdir(parents=True, exist_ok=True)\n    return str(path / "a.png")\n'
  result,errors=parse_reference(json.dumps({'source':source}),[('m.py','',source)],'f',['Return a lexical path.'])
  self.assertEqual(result,'');self.assertTrue(any('Forbidden call at line 4: path.mkdir' in e for e in errors))
 def test_lexical_path_building_remains_accepted(self):
  source='from pathlib import Path\ndef f(folder):\n    return str(Path(folder) / "a.png")\n'
  result,errors=parse_reference(json.dumps({'source':source}),[('m.py','',source)],'f',['Return a lexical path.'])
  self.assertEqual(errors,[]);self.assertIn('Path(folder)',result)

 def test_bad_oracle_is_repaired_with_one_scoped_edit_query(self):
  from tech_connector.services.executable_reference_service import generate_workflow_reference
  good='from pathlib import Path\ndef f(folder):\n    return str(Path(folder) / "a.png")\n'
  bad='from pathlib import Path\ndef f(folder):\n    path=Path(folder)\n    path.mkdir(parents=True, exist_ok=True)\n    return str(path / "a.png")\n'
  workflow=SimpleNamespace(implementation_plan={'chunks':[{'kind':'function','owner':'f','requirements':[{'id':'R1','text':'Return a lexical path without filesystem access.'}]}]},prompt='Return a lexical path without filesystem access.',generated_files=[('m.py',good,good)],settings={},timeout=20,timings=[])
  calls=[]
  def query(stage,**kwargs):
   calls.append(stage)
   if len(calls)==1:return bad,{'elapsed_ms':1}
   self.assertIn('edits',stage.response_format['properties'])
   self.assertIn('Forbidden call at line 4: path.mkdir',stage.user_prompt)
   return json.dumps({'edits':[{'old':'    path.mkdir(parents=True, exist_ok=True)\n','new':''}]}),{'elapsed_ms':1}
  with patch.dict(os.environ,{'TECH_CONNECTOR_NATIVE_REFERENCE_SOURCE':'1'}):
   source,errors=generate_workflow_reference(workflow,query,'local')
  self.assertEqual(errors,[]);self.assertEqual(len(calls),2);self.assertNotIn('.mkdir(',source)
