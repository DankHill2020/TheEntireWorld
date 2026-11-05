"""Differential proof integrity checks; no model or project writes."""
import ast
import json
import unittest
from tech_connector.services.executable_reference_service import (
    normalize_reference_assertions, reference_fixture_source, build_reference_stage,
    reference_dependency_apis,
)


class ExecutableReferenceTests(unittest.TestCase):
    def run_proof(self, candidate, reference, body):
        tree = ast.parse('class Proof(unittest.TestCase):\n    def test_value(self):\n'
                         + '\n'.join('        '+line for line in body.splitlines()))
        normalize_reference_assertions(tree, {'target':'operation'})
        namespace = {'unittest':unittest,'target':candidate}
        exec('from copy import deepcopy\n'+reference_fixture_source(reference),namespace)
        exec(compile(tree,'<proof>','exec'),namespace)
        result = unittest.TestResult()
        namespace['Proof']('test_value').run(result)
        return result, tree

    def test_correct_candidate_wrong_literal_uses_blind_reference(self):
        result,_ = self.run_proof(lambda x:x*2,'def operation(x): return x+x',
                                 'self.assertEqual(target(3),999)')
        self.assertTrue(result.wasSuccessful())

    def test_wrong_candidate_matching_guess_still_fails(self):
        result,_ = self.run_proof(lambda x:999,'def operation(x): return x+x',
                                 'self.assertEqual(target(3),999)')
        self.assertEqual(len(result.failures),1)

    def test_wrong_reference_never_falls_back_to_candidate(self):
        result,_ = self.run_proof(lambda x:x*2,'def operation(x): return 999',
                                 'actual=target(3)\nself.assertEqual(actual,6)')
        self.assertEqual(len(result.failures),1)

    def test_reference_inputs_copied_before_candidate_mutates(self):
        def candidate(values):
            values.append(4)
            return sum(values)
        result,_ = self.run_proof(candidate,'def operation(values):\n values.append(4)\n return sum(values)',
                                 'values=[1,2]\nactual=target(values)\nself.assertEqual(actual,0)')
        self.assertTrue(result.wasSuccessful())

    def test_snapshot_assertion_still_rejects_mutation(self):
        def candidate(values):
            values.reverse()
            return len(values)
        result,_=self.run_proof(candidate,'def operation(values): return len(values)',
            'values=[1,2]\nsnapshot=values[:]\nresult=target(values)\nself.assertEqual(result,999)\nself.assertEqual(values,snapshot)')
        self.assertEqual(len(result.failures),1)
        self.assertIn('[2, 1] != [1, 2]',result.failures[0][1])

    def test_rejection_tests_remain_real(self):
        def candidate(value):
            raise ValueError('invalid')
        result,tree = self.run_proof(candidate,'def operation(x): raise RuntimeError("reference must not run")',
                                   'with self.assertRaises(ValueError):\n    target(-1)')
        self.assertTrue(result.wasSuccessful())
        self.assertNotIn('_tc_reference_value',ast.unparse(tree))

    def test_normalization_is_idempotent(self):
        _,tree = self.run_proof(lambda x:x*2,'def operation(x): return x+x',
                              'actual=target(3)\nself.assertEqual(actual,6)')
        before=ast.dump(tree)
        normalize_reference_assertions(tree,{'target':'operation'})
        self.assertEqual(ast.dump(tree),before)

    def test_direct_assertion_normalization_is_idempotent(self):
        _,tree=self.run_proof(lambda x:x*2,'def operation(x): return x+x',
                             'self.assertEqual(target(3),6)')
        before=ast.dump(tree)
        for _ in range(5): normalize_reference_assertions(tree,{'target':'operation'})
        self.assertEqual(ast.dump(tree),before)

    def test_prompt_excludes_candidate_body(self):
        stage=build_reference_stage('double input',[('module.py','def operation(x): return x','def operation(x): return 999')],
                                    'operation',['Return twice the input'])
        payload=json.loads(stage.user_prompt)
        self.assertNotIn('999',stage.user_prompt)
        self.assertIn('return x',payload['original_pre_edit_owner'])

    def test_dependency_evidence_excludes_candidate_algorithms(self):
        files=[('game/provider.py','def double(x): return x','def double(x): return 999'),
               ('game/consumer.py','from game.provider import double\ndef run(x): return double(x)',
                'from game.provider import double\ndef run(x): return double(x)')]
        apis=reference_dependency_apis(files,'run',[{'owner':'double','requirements':[{'text':'Return twice x'}]}])
        self.assertEqual(apis,[{'name':'double','signature':'double(x)','requirements':['Return twice x']}])
        self.assertNotIn('999',str(apis))

    def test_scaffold_merge_preserves_both_owners_and_one_reference(self):
        from tech_connector.services.single_body_proof_service import scaffold_test_body
        from tech_connector.services.project_edit_workflow_part_06 import _merge_ephemeral_harness_sources
        reference='def abs(x): return -x if x < 0 else x\ndef len(x): return sum(1 for _ in x)'
        sources=[scaffold_test_body(json.dumps({'body':body}),module='builtins',owner=owner,
                                   test_name=name,reference_source=reference)
                 for owner,name,body in [('abs','test_abs','self.assertEqual(target(-3),999)'),
                                         ('len','test_len','result=target([1,2])\nself.assertEqual(result,999)')]]
        merged=_merge_ephemeral_harness_sources(sources)
        self.assertEqual(merged.count("'<independent_model_reference>'"),1)
        namespace={}; exec(merged,namespace)
        result=unittest.TestResult()
        for name in ('test_abs','test_len'): namespace['GeneratedProof'](name).run(result)
        self.assertTrue(result.wasSuccessful(),str(result.errors)+str(result.failures))
        self.assertEqual(set(namespace['__TECH_CONNECTOR_REFERENCE_TESTS__']),{'test_abs','test_len'})

    def test_echoed_method_really_executes_and_fails(self):
        from tech_connector.services.single_body_proof_service import scaffold_test_body
        source=scaffold_test_body(json.dumps({'body':'def test_echo(self):\n    self.assertEqual(target(-3),999)'}),
                                  module='builtins',owner='abs',test_name='test_exact')
        namespace={}; exec(source,namespace)
        result=unittest.TestResult(); namespace['GeneratedProof']('test_exact').run(result)
        self.assertEqual(len(result.failures),1)
        self.assertNotIn('def test_echo',source)

    def test_uninvoked_nested_helpers_are_rejected(self):
        from tech_connector.services.single_body_proof_service import scaffold_test_body
        source=scaffold_test_body(json.dumps({'body':'x=1\ndef test_hidden(self):\n    self.assertEqual(target(-3),999)'}),
                                  module='builtins',owner='abs',test_name='test_exact')
        self.assertTrue(source.startswith('__TECH_CONNECTOR_PROOF_ERROR__'))

    def test_import_plus_echoed_method_still_executes(self):
        from tech_connector.services.single_body_proof_service import scaffold_test_body
        source=scaffold_test_body(json.dumps({'body':'from copy import deepcopy\ndef test_echo(self):\n    value=deepcopy(-3)\n    self.assertEqual(target(value),999)'}),
                                  module='builtins',owner='abs',test_name='test_exact')
        namespace={}; exec(source,namespace)
        result=unittest.TestResult(); namespace['GeneratedProof']('test_exact').run(result)
        self.assertEqual(len(result.failures),1)

    def test_file_scope_is_not_a_runtime_algorithm(self):
        from tech_connector.services.project_edit_workflow_part_06 import _is_nonbehavioral_scope_clause
        self.assertTrue(_is_nonbehavioral_scope_clause('Only edit those two files'))
        self.assertTrue(_is_nonbehavioral_scope_clause('Modify only the named files.'))
        self.assertFalse(_is_nonbehavioral_scope_clause('Only edit those two files and reject reachable cycles'))
        self.assertFalse(_is_nonbehavioral_scope_clause('Reject reachable cycles with ValueError'))

    def test_empty_initial_validation_retains_explicit_domain(self):
        from tech_connector.services.repair_prompt_enforcement_service import _initial_state_validation_guidance
        owned=['Validate initial state even for no events']
        context=['Inputs must be nonnegative integers excluding bool, otherwise raise ValueError']
        guidance=_initial_state_validation_guidance(owned,context)
        self.assertIn('BEFORE',guidance)
        self.assertIn('Reject bool',guidance)
        self.assertEqual(_initial_state_validation_guidance(['Return an integer'],context),'')
        self.assertEqual(_initial_state_validation_guidance(owned,['Inputs may be arbitrary objects']),'')

    def test_multiple_echoed_methods_all_run_with_separate_local_scopes(self):
        from tech_connector.services.single_body_proof_service import scaffold_test_body
        source=scaffold_test_body(json.dumps({'body':
            'def test_one(self):\n    value=-3\n    self.assertEqual(target(value),3)\n'
            'def test_two(self):\n    self.assertEqual(target(-4),999)'}),
            module='builtins',owner='abs',test_name='test_exact')
        namespace={}; exec(source,namespace)
        result=unittest.TestResult(); namespace['GeneratedProof']('test_exact').run(result)
        self.assertEqual(len(result.failures),1)
        self.assertIn('4 != 999',result.failures[0][1])
        self.assertEqual(result.testsRun,1)

    def test_echoed_method_scopes_do_not_share_fixture_variables(self):
        from tech_connector.services.single_body_proof_service import scaffold_test_body
        source=scaffold_test_body(json.dumps({'body':
            'def test_one(self):\n    value=-3\n    self.assertEqual(target(value),3)\n'
            'def test_two(self):\n    self.assertEqual(target(value),3)'}),
            module='builtins',owner='abs',test_name='test_exact')
        namespace={}; exec(source,namespace)
        result=unittest.TestResult(); namespace['GeneratedProof']('test_exact').run(result)
        self.assertEqual(len(result.errors),1)
        self.assertIn('NameError',result.errors[0][1])

    def test_generator_fixture_is_never_consumed_by_reference(self):
        result,tree=self.run_proof(lambda values:sum(values),'def operation(values): raise RuntimeError("must not run")',
            'values=(value for value in [1,2])\nactual=target(values)\nself.assertEqual(actual,3)')
        self.assertTrue(result.wasSuccessful(),str(result.errors))
        self.assertNotIn('_tc_reference_value',ast.unparse(tree))

    def test_equivalence_assertion_still_compares_both_actual_results(self):
        result,tree=self.run_proof(lambda value:value,'def operation(value): return value',
            'first=target(1)\nsecond=target(2)\nself.assertEqual(first,second)')
        self.assertEqual(len(result.failures),1)
        assertion=next(node for node in ast.walk(tree) if isinstance(node,ast.Call)
                       and isinstance(node.func,ast.Attribute) and node.func.attr=='assertEqual')
        self.assertEqual([arg.id for arg in assertion.args],['first','second'])

    def test_native_python_body_keeps_failing_assertion(self):
        from tech_connector.services.single_body_proof_service import scaffold_test_body
        source=scaffold_test_body('```python\nself.assertEqual(target(-3),999)\n```',
                                  module='builtins',owner='abs',test_name='test_exact',raw_body=True)
        namespace={}; exec(source,namespace)
        result=unittest.TestResult(); namespace['GeneratedProof']('test_exact').run(result)
        self.assertEqual(len(result.failures),1)

    def test_native_unittest_class_runs_all_assertions(self):
        from tech_connector.services.single_body_proof_service import scaffold_test_body
        raw=('import unittest\nclass TestEcho(unittest.TestCase):\n'
             '    def test_good(self): self.assertEqual(target(-3),3)\n'
             '    def test_bad(self): self.assertEqual(target(-4),999)\n'
             'if __name__=="__main__": unittest.main()')
        source=scaffold_test_body(raw,module='builtins',owner='abs',test_name='test_exact',raw_body=True)
        namespace={}; exec(source,namespace)
        result=unittest.TestResult(); namespace['GeneratedProof']('test_exact').run(result)
        self.assertEqual(len(result.failures),1)
        self.assertIn('4 != 999',result.failures[0][1])

    def test_native_zero_argument_pytest_function_runs(self):
        from tech_connector.services.single_body_proof_service import scaffold_test_body
        source=scaffold_test_body('def test_echo():\n    assert target(-3)==999',
            module='builtins',owner='abs',test_name='test_exact',raw_body=True)
        namespace={}; exec(source,namespace)
        result=unittest.TestResult(); namespace['GeneratedProof']('test_exact').run(result)
        self.assertEqual(len(result.failures),1)

    def test_class_setup_is_not_silently_dropped(self):
        from tech_connector.services.single_body_proof_service import scaffold_test_body
        source=scaffold_test_body('class TestEcho:\n    def setUp(self): self.value=3\n    def test_echo(self): self.assertEqual(target(-3),self.value)',
            module='builtins',owner='abs',test_name='test_exact',raw_body=True)
        self.assertTrue(source.startswith('__TECH_CONNECTOR_PROOF_ERROR__'))

    def test_python_equality_uses_independent_reference(self):
        result,_=self.run_proof(lambda x:x*2,'def operation(x): return x+x',
                              'result=target(3)\nassert result == 999')
        self.assertTrue(result.wasSuccessful(),str(result.failures))
        result,_=self.run_proof(lambda x:999,'def operation(x): return x+x',
                              'assert target(3) == 999')
        self.assertEqual(len(result.failures),1)

    def test_cycle_propagation_requires_an_explicit_upstream_exception(self):
        from tech_connector.services.project_edit_workflow_part_06 import _propagated_cycle_exception_types
        clause='Exclusion must not prune traversal or hide cycles'
        contract='Reject reachable cycles with ValueError, but ignore unreachable cycles'
        self.assertEqual(_propagated_cycle_exception_types(clause,contract),['ValueError'])
        self.assertEqual(_propagated_cycle_exception_types(clause,'Return reachable assets'),[])
        self.assertEqual(_propagated_cycle_exception_types('Return a list',contract),[])

    def test_generator_in_guessed_expectation_does_not_disable_reference(self):
        result,_=self.run_proof(lambda values:tuple(value*2 for value in values),
            'def operation(values): return tuple(value+value for value in values)',
            'values=[1,2]\nresult=target(values)\nexpected=tuple(value*999 for value in values)\nassert result==expected')
        self.assertTrue(result.wasSuccessful(),str(result.failures))

    def test_model_subject_stub_and_import_cannot_replace_real_subject(self):
        from tech_connector.services.single_body_proof_service import scaffold_test_body
        raw='from nonexistent_module import target\ndef target(value): return 999\nself.assertEqual(target(-3),999)'
        source=scaffold_test_body(raw,module='builtins',owner='abs',test_name='test_exact',raw_body=True)
        namespace={}; exec(source,namespace)
        result=unittest.TestResult(); namespace['GeneratedProof']('test_exact').run(result)
        self.assertEqual(len(result.failures),1)
        self.assertNotIn('nonexistent_module',source)
        self.assertNotIn('def target',source)

    def test_bare_subject_call_gets_real_differential_assertion(self):
        result,_=self.run_proof(lambda x:x*2,'def operation(x): return x+x','target(3)')
        self.assertTrue(result.wasSuccessful(),str(result.errors))
        result,tree=self.run_proof(lambda x:999,'def operation(x): return x+x','target(3)')
        self.assertEqual(len(result.failures),1)
        before=ast.dump(tree)
        normalize_reference_assertions(tree,{'target':'operation'})
        self.assertEqual(ast.dump(tree),before)


if __name__=='__main__': unittest.main()
