"""Behavior coverage witnesses must observe the actual subject invocation."""
import ast
import unittest
from tech_connector.services.proof_fixture_witness_service import bind_missing_entry_witness, MISSING_ENTRY_GUARD_SOURCE

class FixtureWitnessTests(unittest.TestCase):
    def run_body(self, body, target):
        tree=ast.parse(body)
        errors=bind_missing_entry_witness(tree, {'target'}, ['graph','roots'], 'test_leaf')
        self.assertEqual([],errors)
        namespace={'target':target,'self':self}
        exec(MISSING_ENTRY_GUARD_SOURCE,namespace)
        exec(compile(tree,'<fixture>','exec'),namespace)
        return namespace

    def test_defined_graph_rejected_before_subject(self):
        calls=[]
        with self.assertRaisesRegex(RuntimeError,'every reachable'):
            self.run_body("target({'a': []}, ['a'])",lambda *args:calls.append(args))
        self.assertEqual([],calls)

    def test_missing_root_observed_without_mutation(self):
        calls=[]
        ns=self.run_body("graph={}\nroots=['absent']\ntarget(graph, roots)",lambda *args:calls.append(args))
        self.assertEqual({},ns['graph'])
        self.assertEqual(['absent'],ns['roots'])
        self.assertEqual(1,len(calls))
        self.assertIs(calls[0][0],ns['graph'])

    def test_reachable_missing_dependency(self):
        self.run_body("target({'a':['b']}, ['a'])",lambda *args:None)

    def test_unreachable_missing_dependency_rejected(self):
        with self.assertRaisesRegex(RuntimeError,'every reachable'):
            self.run_body("target({'a':[], 'unused':['missing']}, ['a'])",lambda *args:None)

    def test_keyword_arguments(self):
        self.run_body("target(roots=['missing'], graph={})",lambda **kwargs:None)

    def test_no_subject_invocation_fails(self):
        with self.assertRaisesRegex(AssertionError,'no missing-entry invocation'):
            self.run_body('pass',lambda *args:None)

    def test_instrumentation_idempotent(self):
        tree=ast.parse("target({}, ['missing'])")
        bind_missing_entry_witness(tree,{'target'},['graph','roots'],'test_leaf')
        first=ast.dump(tree)
        bind_missing_entry_witness(tree,{'target'},['graph','roots'],'test_leaf')
        self.assertEqual(first,ast.dump(tree))

    def test_reserved_witness_cannot_be_forged(self):
        errors=bind_missing_entry_witness(ast.parse('_tc_leaf_witness[0]=True'),{'target'},['graph','roots'],'test_leaf')
        self.assertTrue(errors)

    def test_reference_does_not_satisfy_actual_call_witness(self):
        from tech_connector.services.single_body_proof_service import scaffold_test_body
        import sys, types
        module=types.ModuleType('_tc_fixture_sample')
        module.operation=lambda graph, roots: tuple(roots)
        previous=sys.modules.get(module.__name__)
        sys.modules[module.__name__]=module
        try:
            source=scaffold_test_body("self.assertEqual(target({}, ['missing']), ())",
                module=module.__name__,owner='operation',test_name='test_leaf',raw_body=True,
                reference_source='def operation(graph, roots): return tuple(roots)',
                fixture_rule='reachable_missing_entry',fixture_arguments=['graph','roots'])
            self.assertNotIn('__TECH_CONNECTOR_PROOF_ERROR__',source)
            namespace={}
            exec(source,namespace)
            suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(value)
                for value in namespace.values() if isinstance(value,type) and issubclass(value,unittest.TestCase))
            result=unittest.TestResult();suite.run(result)
            self.assertTrue(result.wasSuccessful(),str(result.errors)+str(result.failures))
            self.assertEqual(1,source.count('_tc_require_leaf_fixture({},'))
        finally:
            if previous is None: sys.modules.pop(module.__name__,None)
            else: sys.modules[module.__name__]=previous
