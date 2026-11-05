"""Reference reviews are contract-blind to candidate bodies and observations."""
import json,unittest
from tech_connector.services.executable_reference_service import build_reference_stage
from tech_connector.services.reference_contract_review_service import review_reference_contract


class ReferenceContractReviewTests(unittest.TestCase):
    def run_review(self, verdict):
        files=[('task.py','def probe(values): return ()','def probe(values):\n    SECRET_CANDIDATE=918273\n    return tuple(values)')]
        requirements=['Return one result per input value.']
        stage=build_reference_stage('Return one result per input value.',files,'probe',requirements,include_original_owner=False)
        calls=[]
        def query(review,**kwargs):
            calls.append(review)
            return json.dumps(verdict),{'elapsed_ms':1}
        result=review_reference_contract(stage,'def probe(values):\n    return (0, *values)\n',files,'probe',requirements,query,'local',{},20)
        return result,calls

    def test_reference_can_be_corrected_from_contract_without_candidate_evidence(self):
        (source,errors,timing),calls=self.run_review({'issues':['Initial seed is not an input result.'],'source':'def probe(values):\n    return tuple(values)\n'})
        self.assertEqual([],errors)
        self.assertIn('return tuple(values)',source)
        self.assertNotIn('918273',calls[0].user_prompt)
        self.assertNotIn('SECRET_CANDIDATE',calls[0].user_prompt)
        self.assertNotIn('original_pre_edit_owner',json.loads(calls[0].user_prompt))
        self.assertTrue(calls[0].metadata['candidate_outputs_excluded'])

    def test_review_cannot_silently_rewrite_behavior_or_add_io(self):
        for verdict in ({'issues':[],'source':'def probe(values): return tuple(values)'},
                        {'issues':['wrong output'],'source':'def probe(values): return open("private")'}):
            (source,errors,_),_=self.run_review(verdict)
            self.assertTrue(errors)
            self.assertIn('(0, *values)',source)

    def test_empty_correction_gets_one_grounded_resolution_without_candidate(self):
        files=[('task.py','def probe(values): return ()','def probe(values): return SECRET_CANDIDATE')]
        stage=build_reference_stage('Return input values.',files,'probe',['Return input values.'],include_original_owner=False)
        replies=[{'issues':['Signature uses object, not int.'],'source':''},{'issues':[],'edits':[]}]
        calls=[]
        def query(current,**kwargs):
            calls.append(current)
            return json.dumps(replies.pop(0)),{'elapsed_ms':2}
        source,errors,timing=review_reference_contract(stage,'def probe(values): return tuple(values)',files,'probe',['Return input values.'],query,'local',{},20)
        self.assertEqual([],errors)
        self.assertEqual(2,len(calls))
        self.assertNotIn('SECRET_CANDIDATE',calls[1].user_prompt)
        self.assertEqual('independent_reference_review_resolution',calls[1].key)
        self.assertEqual(1,len(timing['additional_timings']))
        self.assertIn('tuple(values)',source)

    def test_resolution_cannot_edit_code_after_withdrawing_findings(self):
        files=[('task.py','','def probe(values): return values')]
        stage=build_reference_stage('Return values.',files,'probe',['Return values.'],include_original_owner=False)
        replies=iter([{'issues':['Concern'],'source':''},{'issues':[],'edits':[{'old':'values','new':'[]'}]}])
        source,errors,_=review_reference_contract(stage,'def probe(values): return values',files,'probe',['Return values.'],lambda *a,**k:(json.dumps(next(replies)),{}),'local',{},20)
        self.assertTrue(errors)
        self.assertEqual('def probe(values): return values',source)
