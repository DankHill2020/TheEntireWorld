"""First-pass reference prompts retain validation obligations without candidate bodies."""
import json
import unittest
from tech_connector.services.executable_reference_service import build_reference_stage
from tech_connector.services.repair_prompt_enforcement_service import _algorithmic_repair_guidance

class ReferencePreconditionTests(unittest.TestCase):
    def test_rough_integer_and_empty_contract_gets_initial_validation_guidance(self):
        result = _algorithmic_repair_guidance(["ticks gotta be nonnegative integers, bool doesn't count; reject invalid ticks even with no entries; validate every later item"])
        self.assertIn('bool is an int subclass', result)
        self.assertIn('before entering a collection loop', result)
        self.assertIn('negative input', result)
        self.assertIn('Do not return early', result)

    def test_reference_protocol_is_contract_grounded_and_candidate_blind(self):
        files=[('task.py','def probe(x): return x','def probe(x): return SECRET_CANDIDATE_BODY')]
        stage=build_reference_stage('Reject invalid x even on empty inputs.',files,'probe',['Reject invalid x even on empty inputs.'],include_original_owner=False)
        self.assertIn('FIRST response',stage.system_prompt)
        self.assertNotIn('SECRET_CANDIDATE_BODY',stage.user_prompt)
        self.assertEqual(['Reject invalid x even on empty inputs.'],json.loads(stage.user_prompt)['owner_requirements'])

    def test_empty_consumer_inherits_only_explicit_shared_scalar_contract(self):
        from tech_connector.services.reference_contract_guard_service import reference_contract_guard_errors
        import ast
        files=[('consumer.py','def consume(health,hits): return ()','def consume(health: int,hits: list) -> tuple: return ()')]
        dependency={'name':'apply_hit','signature':'apply_hit(health, damage, armor=0)','requirements':['health, damage and armor must be nonnegative integers excluding bool, otherwise raise ValueError.']}
        stage=build_reference_stage('Validate initial health even for no hits.',files,'consume',['Validate initial health even for no hits.'],[dependency],include_original_owner=False)
        requirements=json.loads(stage.user_prompt)['owner_requirements']
        self.assertTrue(any('validate `health` even on empty' in x for x in requirements),requirements)
        bad=ast.parse('def consume(health,hits):\n    if not isinstance(health,int): raise ValueError()\n    for damage in hits: apply_hit(health,damage)\n    return ()').body[0]
        self.assertTrue(any('empty input' in e for e in reference_contract_guard_errors(bad,requirements,delegated_names={'apply_hit'})))
        good=ast.parse('def consume(health,hits):\n    apply_hit(health,0)\n    for damage in hits: apply_hit(health,damage)\n    return ()').body[0]
        self.assertEqual([],reference_contract_guard_errors(good,requirements,delegated_names={'apply_hit'}))
        unrelated=build_reference_stage('Validate initial health even for no hits.',files,'consume',['Validate initial health even for no hits.'],[{**dependency,'signature':'apply_hit(value)'}],include_original_owner=False)
        self.assertEqual(1,len(json.loads(unrelated.user_prompt)['owner_requirements']))

    def test_helper_inside_comprehension_does_not_validate_empty_input(self):
        import ast
        from tech_connector.services.reference_contract_guard_service import reference_contract_guard_errors
        clauses=['Before iterating, validate `current` even on empty inputs using its original shared parameter contract: Both arguments must be nonnegative integers excluding bool, otherwise raise ValueError.']
        source='def consume(items,current):\n    if not isinstance(current,int) or current<0: raise ValueError()\n    ready=tuple(name for name,value in items.items() if helper(value,current)==0)\n    return ready'
        errors=reference_contract_guard_errors(ast.parse(source).body[0],clauses,delegated_names={'helper'})
        self.assertTrue(any('empty input' in error for error in errors))
