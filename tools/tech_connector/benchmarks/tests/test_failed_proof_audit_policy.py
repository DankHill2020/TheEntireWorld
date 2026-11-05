"""Prevent generated-test failures from being assigned blindly to production."""
import json,tempfile,unittest
from pathlib import Path
from tech_connector.services.project_edit_workflow_runner_attempt_prepare import _needs_independent_proof_audit
from tech_connector.services.project_edit_workflow_part_07 import _build_ephemeral_harness_audit_stage,_parse_ephemeral_harness_audit


class FailedProofAuditPolicyTests(unittest.TestCase):
    def files(self):return [("task.py","def run(rows): pass\n","def run(rows):\n    sentinel_implementation = 876543\n    return rows\n")]
    def test_assertion_failure_gets_one_audit_without_a_special_proof_model(self):
        self.assertTrue(_needs_independent_proof_audit(proof_failed=True,already_audited=False,generated_files=self.files()))
        self.assertFalse(_needs_independent_proof_audit(proof_failed=True,already_audited=True,generated_files=self.files()))
    def test_multifile_audit_requires_explicit_proof_role_after_regression(self):
        files=self.files()+[("other.py","def other(): pass\n","def other(): return 1\n")]
        self.assertFalse(_needs_independent_proof_audit(proof_failed=True,already_audited=False,generated_files=files))
        self.assertTrue(_needs_independent_proof_audit(proof_failed=True,already_audited=False,generated_files=files,explicit_proof_model=True))
    def test_passing_proof_and_unsupported_shapes_do_not_trigger_calls(self):
        self.assertFalse(_needs_independent_proof_audit(proof_failed=False,already_audited=False,generated_files=self.files()))
        self.assertFalse(_needs_independent_proof_audit(proof_failed=True,already_audited=False,generated_files=[]))
        files=[("task.py","","class Owner:\n    pass\n")]
        self.assertFalse(_needs_independent_proof_audit(proof_failed=True,already_audited=False,generated_files=files))
    def test_audit_has_original_request_and_interfaces_but_no_candidate_body(self):
        with tempfile.TemporaryDirectory() as temp:
            path=str(Path(temp)/"task.py");files=[(path,self.files()[0][1],self.files()[0][2])]
            stage=_build_ephemeral_harness_audit_stage(behavior_rows=[{"test_name":"test_run_001","requirement_text":"Keep input unchanged","production_owners":[{"path":path,"symbol":"run"}]}],generated_files=files,harness_source="import unittest\nclass Proof(unittest.TestCase):\n    def test_run_001(self):\n        self.assertEqual(1,2)\n",known_issues=["AssertionError test_run_001"],request_prompt="Return the rows without mutating caller input.")
            payload=json.loads(stage.user_prompt)
            self.assertEqual("Return the rows without mutating caller input.",payload["original_request"])
            self.assertNotIn("876543",stage.user_prompt)
            self.assertIn("def run",payload["public_interfaces"][0]["interface"])
            self.assertIn("Never propose production changes",stage.system_prompt)
    def test_no_proven_test_error_produces_no_repair(self):
        issues,repairs=_parse_ephemeral_harness_audit('{"valid":true,"issues":[]}')
        self.assertEqual([],issues);self.assertEqual([],repairs)
    def test_malformed_audit_is_failure_not_success(self):
        issues,repairs=_parse_ephemeral_harness_audit('not json')
        self.assertTrue(issues);self.assertEqual([],repairs)

    def test_syntax_failed_function_batch_retries_groups_instead_of_omitting_them(self):
        from tech_connector.services.project_edit_workflow_runner_attempt_prepare import _can_salvage_behavior_batch,_salvage_behavior_proof_batch
        response="import unittest\nclass Proof(unittest.TestCase):\n    def test_run_001(self):\n        value = \"broken'\n"
        self.assertTrue(_can_salvage_behavior_batch("",response,self.files()))
        rows=[{"test_name":"test_run_001","behavior_id":"R1_B01"},{"test_name":"test_run_002","behavior_id":"R2_B01"}]
        with tempfile.TemporaryDirectory() as temp:
            accepted,retry=_salvage_behavior_proof_batch(response,rows,self.files(),request_prompt="Return input",project_root=temp)
        self.assertEqual([],accepted)
        self.assertEqual({"R1_B01","R2_B01"},{row["behavior_id"] for group in retry for row in group})
    def test_empty_response_and_class_fallback_do_not_fan_out(self):
        from tech_connector.services.project_edit_workflow_runner_attempt_prepare import _can_salvage_behavior_batch
        self.assertFalse(_can_salvage_behavior_batch("","",self.files()))
        self.assertFalse(_can_salvage_behavior_batch("","malformed",[("owner.py","","class Owner:\n    pass\n")]))
