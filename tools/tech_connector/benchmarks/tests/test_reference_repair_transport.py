"""Reference repairs normalize transport wrappers and retain JSON edit mode."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from tech_connector.services.executable_reference_service import generate_workflow_reference

class ReferenceRepairTransportTests(unittest.TestCase):
    def test_fenced_reference_repairs_exact_python_without_native_protocol_leak(self):
        original = "def probe(value):\n    return value\n"
        workflow = SimpleNamespace(implementation_plan={"chunks":[{"kind":"function","owner":"probe","requirements":[{"text":"Return value."}]}]}, generated_files=[("task.py",original,original)], prompt="Return value.", settings={}, timeout=10, timings=[])
        calls=[]
        def query(stage, **kwargs):
            calls.append(stage)
            if len(calls)==1:
                return "```python\n"+original+"```", {}
            payload=json.loads(stage.user_prompt)
            self.assertEqual(original.strip(),payload["reference_under_repair"])
            self.assertTrue(stage.metadata["native_reference_source"])
            self.assertEqual("independent_reference_repair",stage.key)
            return original, {}
        with patch("tech_connector.services.executable_reference_service.parse_reference",side_effect=[("",["source finding"]),(original,[])]), patch("tech_connector.services.executable_reference_service.combine_references",return_value=(original,[])):
            source,errors=generate_workflow_reference(workflow,query,"local")
        self.assertEqual([],errors)
        self.assertEqual(2,len(calls))
        self.assertEqual(original,source)

    def test_direct_none_contract_requires_executable_guard_and_bounded_edit(self):
        original="def probe(value):\n    return value\n"
        rules=[{'clause_id':'R1','parameter':'value','exception':'ValueError','rejected_sentinel':'None'}]
        workflow=SimpleNamespace(implementation_plan={'chunks':[{'kind':'function','owner':'probe','requirements':[{'text':'Reject None with ValueError'}]}]},generated_files=[('task.py',original,original)],prompt='Reject None with ValueError',settings={},timeout=10,timings=[],reference_rejection_parameters={'probe':rules})
        calls=[]
        def query(stage,**kwargs):
            calls.append(stage)
            if len(calls)==1:return original,{}
            self.assertFalse(stage.metadata['native_reference_source'])
            return json.dumps({'edits':[{'old':'    return value','new':'    if value is None: raise ValueError()\n    return value'}]}),{}
        source,errors=generate_workflow_reference(workflow,query,'local')
        self.assertEqual([],errors)
        self.assertEqual(2,len(calls))
        scope={};exec(source,scope)
        self.assertEqual(0,scope['probe'](0))
        with self.assertRaises(ValueError):scope['probe'](None)

    def test_malformed_literal_correction_gets_one_complete_source_fallback(self):
        original='def probe(value):\n    return value\n'
        workflow=SimpleNamespace(implementation_plan={'chunks':[{'kind':'function','owner':'probe','requirements':[{'text':'Reject None with ValueError'}]}]},generated_files=[('task.py',original,original)],prompt='Reject None with ValueError',settings={},timeout=10,timings=[])
        calls=[]
        def query(stage,**kwargs):
            calls.append(stage)
            if len(calls)==1:return original,{}
            if len(calls)==2:return json.dumps({'edits':[{'old':'return value','new':'if value is None: raise ValueError()\nreturn value'}]}),{}
            self.assertIsNone(stage.response_format)
            self.assertIn('def probe(value)',json.loads(stage.user_prompt)['reference_under_repair'])
            return 'def probe(value):\n    if value is None: raise ValueError()\n    return value\n',{}
        source,errors=generate_workflow_reference(workflow,query,'local')
        self.assertEqual([],errors)
        self.assertEqual(3,len(calls))
        scope={};exec(source,scope)
        self.assertEqual(0,scope['probe'](0))
        with self.assertRaises(ValueError):scope['probe'](None)
