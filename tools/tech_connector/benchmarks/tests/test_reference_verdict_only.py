import json,os,unittest
from unittest.mock import patch
from tech_connector.services.executable_reference_service import build_reference_stage
from tech_connector.services.reference_contract_review_service import review_reference_contract
class ReferenceVerdictOnlyTests(unittest.TestCase):
    source='def f(value):\n    return value + 1\n'
    def run_review(self,replies):
        files=[('m.py',self.source,self.source)]
        stage=build_reference_stage('Increment the input',files,'f',['Return the input plus two'])
        calls=[]
        def query(stage,**kwargs):
            calls.append(stage)
            return json.dumps(replies[len(calls)-1]),{'elapsed_ms':1}
        with patch.dict(os.environ,{'TECH_CONNECTOR_REFERENCE_VERDICT_ONLY':'1'}):
            result=review_reference_contract(stage,self.source,files,'f',['Return the input plus two'],query,'local',{},10)
        return result,calls
    def test_clean_verdict_preserves_source_and_requests_no_echo(self):
        (source,errors,timing),calls=self.run_review([{'issues':[]}])
        self.assertEqual(source,self.source);self.assertEqual(errors,[]);self.assertEqual(len(calls),1)
        self.assertEqual(set(calls[0].response_format['properties']),{'issues'})
        self.assertLessEqual(calls[0].num_predict,600);self.assertTrue(timing['verdict_only'])
    def test_reported_violation_requires_validated_scoped_repair(self):
        (source,errors,timing),calls=self.run_review([{'issues':['Wrong increment']},{'issues':['Wrong increment'],'edits':[{'old':'value + 1','new':'value + 2'}]}])
        self.assertEqual(errors,[]);self.assertEqual(len(calls),2);self.assertIn('value + 2',source)
    def test_unrequested_source_echo_is_rejected(self):
        (source,errors,timing),calls=self.run_review([{'issues':[],'source':'def f(value): return 999'}])
        self.assertEqual(source,self.source);self.assertTrue(errors)
    def test_unsupported_findings_can_be_withdrawn_without_edits(self):
        (source,errors,timing),calls=self.run_review([{'issues':['Maybe wrong']},{'issues':[],'edits':[]}])
        self.assertEqual(errors,[]);self.assertEqual(source,self.source);self.assertEqual(len(calls),2)
