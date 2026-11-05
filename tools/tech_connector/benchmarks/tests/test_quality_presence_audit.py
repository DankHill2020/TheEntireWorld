import unittest
from tech_connector.services.quality_presence_audit_service import quality_presence_facts,quality_presence_conflicts
from tech_connector.services.project_edit_workflow_part_07 import _parse_final_requirement_review
import json
class QualityPresenceAuditTests(unittest.TestCase):
 source='def probe(value: int) -> int:\n """Return value unchanged.\n\n :param value: Integer to return.\n :return: The same integer.\n """\n return value'
 ledger=[{'id':'R1','text':'Add useful type hints and public docstrings with :param and :return: fields.'}]
 def issue(self,evidence='The function lacks type hints and docstrings.'):
  return {'ready':False,'coverage':[],'issues':[{'requirement_id':'R1','category':'implementation','owner':'gameplay.module.py:probe','evidence':evidence,'missing_observable':'type hints and public docstrings','repair':'Add missing fields.'}]}
 def test_audit_reports_actual_fields_without_claiming_usefulness(self):
  fact=quality_presence_facts([('gameplay/module.py','',self.source)])[0]
  self.assertTrue(fact['complete_type_hints']);self.assertTrue(fact['docstring_present']);self.assertEqual(['value'],fact['documented_parameters']);self.assertTrue(fact['return_field_present']);self.assertNotIn('useful',fact)
 def test_false_absence_is_a_protocol_conflict_not_automatic_success(self):
  errors=_parse_final_requirement_review(json.dumps(self.issue()),requirement_ledger=self.ledger,generated_files=[('gameplay/module.py','',self.source)])
  self.assertTrue(errors);self.assertIn('supplied ungrounded obligation evidence',errors[0])
 def test_actual_missing_quality_still_reaches_normal_review(self):
  self.assertEqual([],quality_presence_conflicts(self.issue(),self.ledger,[('gameplay/module.py','','def probe(value):return value')]))
 def test_usefulness_and_wrong_type_findings_are_not_suppressed(self):
  for evidence in ('The docstring only repeats the signature and does not explain side effects.','The return annotation contradicts the actual returned container.'):
   self.assertEqual([],quality_presence_conflicts(self.issue(evidence),self.ledger,[('gameplay/module.py','',self.source)]))
 def test_other_owner_is_not_used_to_refute_a_claim(self):
  self.assertEqual([],quality_presence_conflicts(self.issue(),self.ledger,[('other/module.py','',self.source)]))
 def test_missing_return_annotation_is_reported_as_incomplete(self):
  fact=quality_presence_facts([('module.py','',self.source.replace(' -> int',''))])[0];self.assertFalse(fact['complete_type_hints'])
 def test_class_implicit_receiver_does_not_require_a_self_annotation(self):
  facts=quality_presence_facts([('module.py','','class Example:\n def probe(self, value:int)->int:\n  return value')])
  self.assertTrue(facts[0]['complete_type_hints']);self.assertEqual('Example.probe',facts[0]['symbol'])
