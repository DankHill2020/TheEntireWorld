"""Interpretation is advisory, complete, request-scoped and source-independent."""
import copy,json,unittest
from types import SimpleNamespace
from unittest.mock import patch
from tech_connector.services.owner_clause_interpretation_service import (
    contract_first_repair_stage,
    interpret_owner_clauses,
    parse_owner_interpretation,
)
from tech_connector.services.helper_documentation_service import callable_documentation_repair_payload
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage


class OwnerClauseInterpretationTests(unittest.TestCase):
    def test_unchanged_owner_uses_contract_first_generation_by_default(self):
        contract = {
            "callable_name": "normalize",
            "symbol": "normalize",
            "signature": "def normalize(value):",
            "source": "def normalize(value):\n    return 'SECRET_DEFECT'\n",
            "all_validation_errors": [
                "executable implementation is unchanged from the original despite approved behavior requirements"
            ],
            "atomic_owner_capsule_payload": {
                "requirements": [
                    {
                        "id": "R1",
                        "text": "Only None is missing; preserve valid falsey values.",
                    }
                ]
            },
        }
        stage = ProjectEditPromptStage(
            key="function_repair",
            label="Repair",
            system_prompt="old",
            user_prompt="old",
            metadata={"canonical_repair_contract": contract},
        )
        updated = contract_first_repair_stage(stage)
        payload = json.loads(updated.user_prompt)
        self.assertTrue(updated.metadata["contract_first_owner"])
        self.assertNotIn("SECRET_DEFECT", updated.user_prompt)
        self.assertEqual(
            {"explicit_none", "falsey_value"},
            {
                row["case"]
                for row in payload["request_grounded_branch_obligations"][0]["cases"]
            },
        )
        self.assertIs(stage, contract_first_repair_stage(stage, enabled=False))

    def test_contract_first_retains_structured_output_compatibility_evidence(self):
        contract = {
            "callable_name": "normalize",
            "symbol": "normalize",
            "signature": "def normalize(value):",
            "source": (
                "def normalize(value):\n"
                "    if not value:\n"
                "        return {'ok': False, 'error': 'empty'}\n"
                "    return {'ok': True, 'value': value}\n"
            ),
            "all_validation_errors": [
                "executable implementation is unchanged from the original despite approved behavior requirements"
            ],
            "atomic_owner_capsule_payload": {
                "requirements": [
                    {"id": "R1", "text": "Only None is missing; falsey values succeed."}
                ]
            },
        }
        stage = ProjectEditPromptStage(
            key="function_repair",
            label="Repair",
            system_prompt="old",
            user_prompt="old",
            metadata={"canonical_repair_contract": contract},
        )

        payload = json.loads(contract_first_repair_stage(stage).user_prompt)

        self.assertEqual(2, len(payload["existing_structured_return_paths"]))
        self.assertIn("'error': 'empty'", payload["existing_structured_return_paths"][0]["structured_return_expression"])
        self.assertIn("guards_may_be_defective", payload["existing_structured_return_paths"][0])
        self.assertIn("Do not paraphrase error/status strings", contract_first_repair_stage(stage).system_prompt)

    def test_contract_first_forbids_discriminator_and_missing_state_inversions(self):
        contract = {
            "callable_name": "normalize",
            "symbol": "normalize",
            "signature": "def normalize(value):",
            "source": "def normalize(value):\n    return {}\n",
            "all_validation_errors": [
                "executable implementation is unchanged from the original despite approved behavior requirements"
            ],
            "atomic_owner_capsule_payload": {
                "requirements": [
                    {
                        "id": "R1",
                        "text": "A mapping with an explicit 'kind' field is an envelope.",
                    },
                    {"id": "R2", "text": "Other values become successful results."},
                    {"id": "R3", "text": "Only None is a missing result."},
                ]
            },
        }
        stage = ProjectEditPromptStage(
            key="function_repair",
            label="Repair",
            system_prompt="old",
            user_prompt="old",
            metadata={"canonical_repair_contract": contract},
        )

        payload = json.loads(contract_first_repair_stage(stage).user_prompt)
        guidance = " ".join(payload["forbidden_inferences"])

        self.assertIn("Do not raise for None", guidance)
        self.assertIn("explicit 'kind' key", guidance)
        self.assertIn("empty mapping", guidance)
        self.assertIn("type check alone is insufficient", guidance)
        self.assertIn("Do not coerce", guidance)

    def test_rejects_changed_numbers_dropped_errors_and_duplicate_ids(self):
        clauses=[{'id':'R1','text':'Reject 0 with ValueError.'}]
        for rows in ([{'id':'R1','interpretation':'Reject 1 with ValueError.'}],
                     [{'id':'R1','interpretation':'Reject 0.'}],
                     [{'id':'R2','interpretation':'Reject 0 with ValueError.'}]):
            self.assertEqual([],parse_owner_interpretation(json.dumps({'clauses':rows}),clauses))
        self.assertEqual([{'id':'R1','interpretation':'Reject 0 with ValueError.'}],parse_owner_interpretation(json.dumps({'clauses':[{'id':'R1','interpretation':'Reject 0 with ValueError.'}]}),clauses))
    def test_cache_and_advisory_proofs_never_replace_original_requirements(self):
        contract={'symbol':'run','path':'module.py','signature':'def run(value):','source':'SECRET_CANDIDATE_BODY',
                  'objective':'if bad ValueError','atomic_owner_capsule_payload':{'requirements':[{'id':'R1','text':'if bad ValueError'}]}}
        original=copy.deepcopy(contract['atomic_owner_capsule_payload'])
        row={'requirement_id':'R1','requirement_text':'if bad ValueError','production_owners':[{'symbol':'run'}]}
        workflow=SimpleNamespace(prompt='if bad ValueError',selected_model='qwen2.5-coder:7b',timeout=90,settings={},timings=[],runtime_behavior_rows=[row])
        calls=[]
        def query(stage,**kwargs):
            self.assertNotIn('SECRET_CANDIDATE_BODY',stage.user_prompt)
            calls.append(stage)
            return json.dumps({'clauses':[{'id':'R1','interpretation':'Raise ValueError when bad.'}]}),{}
        with patch.dict('os.environ',{'TECH_CONNECTOR_INTERPRET_OWNER_CLAUSES':'1'}):
            interpret_owner_clauses(workflow,contract,query)
            interpret_owner_clauses(workflow,contract,query)
        self.assertEqual(1,len(calls));self.assertEqual(1,len(workflow.timings))
        self.assertEqual(original,contract['atomic_owner_capsule_payload'])
        self.assertEqual('if bad ValueError',row['requirement_text'])
        self.assertEqual('Raise ValueError when bad.',row['owner_execution']['clause_interpretation'])
    def test_documentation_retry_contains_rejection_reason_and_clean_code(self):
        source='def record(value):\n    """Record value."""\n    return value + 1\n'
        payload=callable_documentation_repair_payload(source,['record needs a concrete behavioral summary'])
        self.assertEqual(['record'],payload['exact_output_keys'])
        self.assertIn('concrete behavioral summary',payload['validation_findings'][0])
        self.assertNotIn('Record value.',payload['callables']['record'])
        self.assertEqual('Record value.',payload['rejected_summaries_do_not_repeat']['record'])

    def test_repair_subsets_reuse_the_same_owner_interpretation(self):
        contract={'symbol':'run','path':'one.py','signature':'def run(value):','objective':'Keep input and reject bad values.',
                  'atomic_owner_capsule_payload':{'requirements':[{'id':'R1','text':'Keep input unchanged'},{'id':'R2','text':'Reject bad values with ValueError'}]}}
        workflow=SimpleNamespace(prompt=contract['objective'],selected_model='qwen2.5-coder:7b',timeout=90,settings={},timings=[],runtime_behavior_rows=[])
        calls=[]
        def query(stage,**kwargs):
            calls.append(stage)
            return json.dumps({'clauses':[{'id':'R1','interpretation':'Keep input unchanged.'},{'id':'R2','interpretation':'Raise ValueError for bad values.'}]}),{}
        with patch.dict('os.environ',{'TECH_CONNECTOR_INTERPRET_OWNER_CLAUSES':'1'}):
            interpret_owner_clauses(workflow,contract,query)
            smaller=copy.deepcopy(contract)
            smaller['atomic_owner_capsule_payload']['requirements']=smaller['atomic_owner_capsule_payload']['requirements'][:1]
            interpret_owner_clauses(workflow,smaller,query)
        self.assertEqual(1,len(calls))
        self.assertEqual([{'id':'R1','interpretation':'Keep input unchanged.'}],smaller['owner_clause_interpretations'])
