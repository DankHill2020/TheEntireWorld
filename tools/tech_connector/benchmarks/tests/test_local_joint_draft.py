import importlib.util,json,os,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tech_connector.services import local_joint_owner_draft_service as joint
class JointDraftTests(unittest.TestCase):
 def workflow(self,root):
  a=Path(root)/'a.py';b=Path(root)/'b.py';a.write_text('def double(value):\n return 0\n');b.write_text('def total(value):\n return 0\n')
  chunks=[{'path':str(a),'owner':'double','kind':'function','requirements':[{'text':'Return twice value.'}]},{'path':str(b),'owner':'total','kind':'function','requirements':[{'text':'Use double and add one.'}]}]
  return SimpleNamespace(root=root,selected_model='ollama:qwen2.5-coder:7b',implementation_plan={'chunks':chunks},prompt='In a.py implement double(value) returning twice value. In b.py total(value) uses double and adds one.',settings={},timeout=10,timings=[],status_callback=None)
 def test_model_authors_both_owners_but_live_files_remain_unchanged(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{'TECH_CONNECTOR_LOCAL_JOINT_OWNER_DRAFT':'1'}):
   workflow=self.workflow(root)
   def query(stage,**kwargs):
    return json.dumps({'replacements':{'O1':'def double(value: int) -> int:\n """Double input.\n :param value: Input number.\n :return: Twice value.\n """\n return value*2','O2':'def total(value: int) -> int:\n """Add one to double.\n :param value: Input number.\n :return: Doubled value plus one.\n """\n from a import double\n return double(value)+1'}}),{'elapsed_ms':1}
   files,accepted=joint.try_local_joint_owner_draft(workflow,query)
   self.assertEqual(2,len(accepted));self.assertEqual('def double(value):\n return 0\n',(Path(root)/'a.py').read_text())
   namespace={};exec(files[0][2],namespace);self.assertEqual(6,namespace['double'](3))
 def test_unknown_or_missing_owner_ids_do_not_create_candidate(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{'TECH_CONNECTOR_LOCAL_JOINT_OWNER_DRAFT':'1'}):
   workflow=self.workflow(root)
   self.assertIsNone(joint.try_local_joint_owner_draft(workflow,lambda *a,**k:('{"replacements":{"NEW":"def malicious(): pass"}}',{})))
 def test_cloud_route_does_not_use_local_draft(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{'TECH_CONNECTOR_LOCAL_JOINT_OWNER_DRAFT':'1'}):
   workflow=self.workflow(root);workflow.selected_model='openai:gpt-6.1-sol'
   self.assertIsNone(joint.try_local_joint_owner_draft(workflow,lambda *a,**k:self.fail('No model call expected')))

 def test_inferred_stub_return_type_does_not_force_real_arithmetic_to_int(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{'TECH_CONNECTOR_LOCAL_JOINT_OWNER_DRAFT':'1'}):
   workflow=self.workflow(root)
   response=json.dumps({'replacements':{'O1':'def double(value: float) -> float:\n return value*2','O2':'def total(value: float) -> float:\n from a import double\n return double(value)+1'}})
   files,accepted=joint.try_local_joint_owner_draft(workflow,lambda *a,**k:(response,{}))
   self.assertEqual(2,len(accepted));namespace={};exec(files[0][2],namespace);self.assertEqual(1.5,namespace['double'](.75))
 def test_original_explicit_numeric_annotation_remains_authoritative(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{'TECH_CONNECTOR_LOCAL_JOINT_OWNER_DRAFT':'1'}):
   workflow=self.workflow(root);(Path(root)/'a.py').write_text('def double(value: int) -> int:\n return 0\n')
   response=json.dumps({'replacements':{'O1':'def double(value: float) -> float:\n return value*2','O2':'def total(value: int) -> int:\n from a import double\n return double(value)+1'}})
   files,accepted=joint.try_local_joint_owner_draft(workflow,lambda *a,**k:(response,{}))
   self.assertNotIn('double',[name for _,name in accepted]);self.assertTrue(workflow.timings[-1]['rejected_owners'])

 def test_oversized_context_falls_back_without_truncation_or_model_call(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{'TECH_CONNECTOR_LOCAL_JOINT_OWNER_DRAFT':'1'}):
   workflow=self.workflow(root);workflow.prompt='large contract '*20000
   self.assertIsNone(joint.try_local_joint_owner_draft(workflow,lambda *a,**k:self.fail('No oversized model call')))
 def test_host_sdk_scope_retains_established_flow(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{'TECH_CONNECTOR_LOCAL_JOINT_OWNER_DRAFT':'1'}):
   workflow=self.workflow(root);(Path(root)/'a.py').write_text('import maya.cmds\ndef double(value):\n return 0\n')
   self.assertIsNone(joint.try_local_joint_owner_draft(workflow,lambda *a,**k:self.fail('No SDK draft without API context')))
