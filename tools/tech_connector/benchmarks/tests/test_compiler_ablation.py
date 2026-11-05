import unittest
from tech_connector.benchmarks.code_agent.compiler_ablation import disabled_solution_compilers
from tech_connector.services import project_edit_workflow_runtime_repair as runtime
from tech_connector.services import project_edit_workflow_part_03 as compilers
from tech_connector.services import record_contract_service as records

class CompilerAblationTests(unittest.TestCase):
    def test_source_compilers_are_disabled_but_verifiers_retained(self):
        original=compilers._repair_priority_job_queue_contract
        verifier=runtime._verify_event_journal_contract
        files=[('module.py','before','after')]
        with disabled_solution_compilers() as disabled:
            self.assertIn('_repair_priority_job_queue_contract',disabled)
            self.assertIn('compile_record_contract',disabled)
            self.assertIn('_repair_handoff_manifest_contract',disabled)
            self.assertIsNot(original,compilers._repair_priority_job_queue_contract)
            self.assertEqual((files,[]),compilers._repair_priority_job_queue_contract(files,request_prompt='anything'))
            self.assertEqual(('original',[]),records.compile_record_contract('original','request','path','root'))
            self.assertIs(verifier,runtime._verify_event_journal_contract)
        self.assertIs(original,compilers._repair_priority_job_queue_contract)
