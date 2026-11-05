import sys
import types
import unittest
from unittest.mock import patch
from tech_connector.services.record_validation_proof_service import repair_record_validation_proofs

class RecordValidationProofTests(unittest.TestCase):
    def test_valid_legacy_input_does_not_become_a_fixture_repair(self):
        from tech_connector.services.project_edit_workflow_part_06 import _runtime_expected_error_test_targets
        request=self.request+' Version 1 uses coins instead of gold.'
        source="import unittest\nfrom app import normalize\nclass Proof(unittest.TestCase):\n def test_old(self):\n  data={'version':1,'player':'A','coins':0}\n  normalize(data)\n  with self.assertRaises(ValueError): normalize(None)\n"
        error='Disposable generated-patch validation failed:\nERROR: test_old (Proof.test_old)\n-----\nTraceback (most recent call last):\n  File "test_record.py", line 6, in test_old\n    normalize(data)\nValueError: missing gold\n====='
        self.assertFalse(_runtime_expected_error_test_targets([('test_record.py','',source)],[error],request))
        invalid=source.replace("'coins':0","'coins':None")
        self.assertTrue(_runtime_expected_error_test_targets([('test_record.py','',invalid)],[error],request))

    request=('Implement normalize(data). Accept a mapping with version 1 or 2 (strict integer excluding bool), player a nonblank string, and gold a nonnegative strict integer. Reject malformed input with ValueError. Return a fresh dictionary. Inventory defaults to [] and must be a list of strings.')
    source='import unittest\nfrom record_module import normalize\nclass Proof(unittest.TestCase):\n def test_schema(self):\n  self.assertTrue(True)\n'
    rows=[{'test_name':'test_schema','requirement_text':'Accept a mapping with version 1 or 2, player a nonblank string, and gold a nonnegative strict integer; inventory must be a list of strings'}]

    def test_generated_checks_accept_validated_implementation_and_reject_permissive_one(self):
        source,notes=repair_record_validation_proofs(self.source,self.request,self.rows)
        self.assertTrue(notes)
        self.assertFalse(repair_record_validation_proofs(source,self.request,self.rows)[1])
        def correct(data):
            if not isinstance(data,dict): raise ValueError()
            if type(data.get('version')) is not int or data['version'] not in (1,2): raise ValueError()
            if not isinstance(data.get('player'),str) or not data['player'].strip(): raise ValueError()
            if type(data.get('gold')) is not int or data['gold']<0: raise ValueError()
            inventory=data.get('inventory',[])
            if not isinstance(inventory,list) or any(not isinstance(x,str) for x in inventory): raise ValueError()
            return dict(data)
        for implementation,expected in [(correct,True),(lambda data:dict(data),False)]:
            module=types.ModuleType('record_module')
            module.normalize=implementation
            namespace={}
            with patch.dict(sys.modules,{'record_module':module}): exec(source,namespace)
            result=unittest.TestResult()
            namespace['Proof']('test_schema').run(result)
            self.assertEqual(result.wasSuccessful(),expected)

    def test_unsupported_request_is_untouched(self):
        self.assertEqual(repair_record_validation_proofs(self.source,'Validate an unknown schema',self.rows),(self.source,[]))
