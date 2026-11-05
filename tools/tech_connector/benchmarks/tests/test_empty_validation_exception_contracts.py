"""Explicit empty-input validation uses the original exact exception without broadening positive clauses."""
import unittest
from tech_connector.services.project_edit_workflow_part_06 import _ephemeral_harness_behavior_contract_errors
from tech_connector.services.reference_interface_service import inherited_scalar_validation_requirements

class EmptyValidationExceptionTests(unittest.TestCase):
    def errors(self,clause,prompt,exception='ValueError'):
        source='__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_empty": ["R1_B01"]}\nimport unittest\nfrom task import probe\nclass Proof(unittest.TestCase):\n    def test_empty(self):\n        with self.assertRaises('+exception+'):\n            probe({}, True)\n'
        row={'behavior_id':'R1_B01','test_name':'test_empty','requirement_text':clause,'owner_execution':{'callable_name':'probe'}}
        return _ephemeral_harness_behavior_contract_errors(source,[row],generated_files=[('task.py','','def probe(items,current): return ()')],request_prompt=prompt)
    def test_original_unambiguous_rejection_is_allowed_only_for_empty_validation(self):
        prompt='Ticks must be nonnegative integers excluding bool, otherwise raise ValueError. Validate current even for an empty mapping.'
        self.assertFalse(any('invents assertRaises' in e for e in self.errors('Validate current even for an empty mapping',prompt)))
        self.assertTrue(any('invents assertRaises' in e for e in self.errors('Return ordered items',prompt)))
        self.assertTrue(any('invents assertRaises' in e for e in self.errors('Validate current even for an empty mapping',prompt,'KeyError')))
    def test_ambiguous_global_exception_is_not_guessed(self):
        prompt='Reject invalid ticks with ValueError. Reject invalid names with KeyError.'
        self.assertTrue(any('invents assertRaises' in e for e in self.errors('Validate current even for an empty mapping',prompt)))
    def test_both_arguments_inherits_only_for_two_parameter_dependency(self):
        deps=[{'signature':'remaining(ready,current)','requirements':['Both arguments must be nonnegative integers excluding bool, otherwise raise ValueError.']}]
        clauses=['Validate current even for an empty mapping.']
        self.assertTrue(inherited_scalar_validation_requirements(clauses,deps,{'current','items'}))
        deps[0]['signature']='remaining(ready,current,other)'
        self.assertEqual([],inherited_scalar_validation_requirements(clauses,deps,{'current','items'}))

    def test_oracle_cleanup_keeps_the_original_empty_validation_assertion(self):
        from tech_connector.services.project_edit_workflow_part_06 import _repair_unapproved_ephemeral_rejections
        source='__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_empty": ["R1_B01"]}\nimport unittest\nclass Proof(unittest.TestCase):\n    def test_empty(self):\n        with self.assertRaises(ValueError):\n            probe({},True)\n'
        rows=[{'behavior_id':'R1_B01','operation':'Validate current even for an empty mapping','requirement_text':'Validate current even for an empty mapping','production_owners':[{'callable_name':'probe'}]}, {'behavior_id':'R2_B01','operation':'Reject bad ticks with ValueError','requirement_text':'Reject bad ticks with ValueError','production_owners':[{'callable_name':'helper'}]}]
        result,notes=_repair_unapproved_ephemeral_rejections(source,rows)
        self.assertEqual(source,result);self.assertEqual([],notes)
        unrelated=[{**rows[0],'operation':'Return a tuple','requirement_text':'Return a tuple'},rows[1]]
        result,notes=_repair_unapproved_ephemeral_rejections(source,unrelated)
        self.assertNotIn('self.assertRaises',result);self.assertTrue(notes)
        result,notes=_repair_unapproved_ephemeral_rejections(source.replace('ValueError','KeyError'),rows)
        self.assertNotIn('self.assertRaises',result);self.assertTrue(notes)
