import json, unittest
from tech_connector.services.iterator_binding_audit_service import iterator_binding_audit
from tech_connector.services.reference_contract_review_service import review_reference_contract
from tech_connector.services.executable_reference_service import build_reference_stage

class IteratorBindingAuditTests(unittest.TestCase):
    def test_first_read_snapshot(self):
        for constructor in ('list', 'tuple'):
            source = 'def fold(rows):\n    rows = '+constructor+'(rows)\n    return [x for x in rows]\n'
            audit = iterator_binding_audit(source, 'fold')
            self.assertTrue(audit[0]['first_explicit_input_read_snapshot'])
            self.assertFalse(audit[0]['later_rebinding_visible'])
    def test_unrelated_validation_before_snapshot_is_allowed(self):
        audit=iterator_binding_audit('def fold(rows, size):\n    if size <= 0: raise ValueError()\n    rows=list(rows)\n    return rows','fold')
        self.assertTrue(audit[0]['first_explicit_input_read_snapshot'])
    def test_prior_read_or_conditional_is_unknown(self):
        for source in ('def fold(rows):\n    next(rows)\n    rows=list(rows)', 'def fold(rows):\n    if rows:\n        rows=list(rows)'):
            self.assertEqual([], iterator_binding_audit(source,'fold'))
    def test_shadowed_constructor_is_unknown(self):
        for source in ('def fold(rows, list):\n    rows=list(rows)', 'list=lambda x:x\ndef fold(rows):\n    rows=list(rows)', 'from other import list\ndef fold(rows):\n    rows=list(rows)'):
            self.assertEqual([],iterator_binding_audit(source,'fold'))
    def test_later_rebinding_reported_and_source_untouched(self):
        source='def fold(rows):\n    rows=list(rows)\n    rows=other\n    return rows'
        self.assertTrue(iterator_binding_audit(source,'fold')[0]['later_rebinding_visible'])
        self.assertIn('rows=other',source)
    def test_both_review_stages_retain_streaming_clause_and_blindness(self):
        source='def fold(rows):\n    rows=list(rows)\n    return rows'
        files=[('x.py','def fold(rows): pass','def fold(rows): return SECRET_CANDIDATE')]
        clauses=['Consume rows once without materialization; use bounded memory.']
        stage=build_reference_stage(clauses[0],files,'fold',clauses,include_original_owner=False)
        replies=iter([{'issues':['Materialization prohibited.'],'source':''},{'issues':[],'edits':[]}]);calls=[]
        def query(current,**kwargs):
            calls.append(current)
            return json.dumps(next(replies)),{}
        review_reference_contract(stage,source,files,'fold',clauses,query,'local',{},20)
        self.assertEqual(2,len(calls))
        for current in calls:
            self.assertIn('bounded memory',current.user_prompt)
            self.assertIn('snapshot consumes the original iterator once',current.system_prompt)
            self.assertNotIn('SECRET_CANDIDATE',current.user_prompt)
            self.assertTrue(json.loads(current.user_prompt)['iterator_binding_audit'])
