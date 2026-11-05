"""Generic probe execution checks real code without model-written test syntax."""
import ast,json,sys,types,unittest
from unittest.mock import patch
from tech_connector.services.fixture_probe_proof_service import validate_fixture_expression,scaffold_fixture_probes
from tech_connector.services.reference_fixture_preflight_service import reference_fixture_preflight


class FixtureProbeProofTests(unittest.TestCase):
    def specification(self, parameters=('value',), reference='def probe(value):\n    return value\n', exceptions=('ValueError',)):
        return {'test_probe':{'module':'fixture_subject','owner':'probe','test_name':'test_probe',
            'reference_source':reference,'parameters':list(parameters),'positional_only':[],
            'exceptions':list(exceptions),'collaborator_bindings':[]}}

    def probe(self, arguments, **changes):
        return {'arguments':arguments,'raises':'','unchanged':[],'fresh_from':[],'same_as':[],
                'observe_helper':False,**changes}

    def execute(self, source, function):
        module=types.ModuleType('fixture_subject');module.probe=function;namespace={}
        with patch.dict(sys.modules,{'fixture_subject':module}):exec(compile(source,'<probe>','exec'),namespace)
        result=unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromTestCase(namespace['GeneratedProof']).run(result)
        return result

    def test_literal_and_iterator_grammar_rejects_arbitrary_code(self):
        for expression in ('0'," '   ' ",'False','None','{}','()','[1, (2, 3)]',"'line\\nline'",'iter([0, 1])','single_pass([1, 2])','range(3)'):
            self.assertTrue(validate_fixture_expression(expression),expression)
        for expression in ("__import__('os').system('whoami')",'target(0)','x.y','[0] * 10000000','range(10000000)','range(0,2,0)','lambda: 1'):
            self.assertFalse(validate_fixture_expression(expression),expression)

    def test_positive_probe_fails_wrong_implementation(self):
        source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[self.probe({'value':'0'})]}}),self.specification())
        ast.parse(source)
        self.assertTrue(self.execute(source,lambda value:value).wasSuccessful())
        self.assertFalse(self.execute(source,lambda value:value+1).wasSuccessful())

    def test_named_rejection_and_freshness_and_state_are_executed(self):
        reference='def probe(mapping, value):\n    if value is None: raise ValueError()\n    return {**mapping, "new":value}\n'
        rows=[self.probe({'mapping':'{}','value':'0'},unchanged=['mapping'],fresh_from=['mapping']),
              self.probe({'mapping':'{}','value':'None'},raises='ValueError',unchanged=['mapping'])]
        spec=self.specification(('mapping','value'),reference)
        source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':rows}}),spec)
        scope={};exec(reference,scope)
        self.assertTrue(self.execute(source,scope['probe']).wasSuccessful())
        self.assertFalse(self.execute(source,lambda mapping,value:mapping).wasSuccessful())
        files=[('fixture_subject.py','',reference)]
        self.assertEqual([],reference_fixture_preflight(source,files))

    def test_single_pass_inputs_are_independently_constructed_for_reference(self):
        spec=self.specification(('values',),'def probe(values):\n    return tuple(values)\n')
        source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[self.probe({'values':'single_pass([1, 2])'})]}}),spec)
        self.assertTrue(self.execute(source,lambda values:tuple(values)).wasSuccessful())
        def consumes_twice(values):
            result=tuple(values)
            tuple(values)
            return result
        self.assertFalse(self.execute(source,consumes_twice).wasSuccessful())

    def test_unapproved_exception_and_unsafe_argument_are_not_compiled(self):
        for row in (self.probe({'value':'0'},raises='KeyError'),self.probe({'value':'target(0)'}),
                    self.probe({'value':'None'},raises='ValueError',fresh_from=['value'])):
            source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[row]}}),self.specification())
            self.assertTrue(source.startswith('__TECH_CONNECTOR_PROOF_ERROR__'),source)

    def test_fixture_reuse_keeps_only_accepted_positive_inputs_and_no_outputs(self):
        from tech_connector.services.fixture_probe_proof_service import accepted_probe_examples
        specs=self.specification()
        specs['test_bad']={**specs['test_probe'],'test_name':'test_bad'}
        payload={'probes':{'test_probe':[self.probe({'value':'0'}),self.probe({'value':'None'},raises='ValueError')],
                           'test_bad':[self.probe({'value':'999'})]}}
        accepted=['class Proof:\n    def test_probe(self):\n        pass\n']
        examples=accepted_probe_examples(json.dumps(payload),accepted,specs)
        self.assertEqual({'fixture_subject.probe':[{'value':'0'}]},examples)
        self.assertEqual({},accepted_probe_examples(json.dumps(payload),[],specs))

    def test_none_rule_cannot_be_violated_by_an_unrelated_probe(self):
        spec=self.specification()
        spec['test_probe'].update(none_rules=[{'clause_id':'R7','parameter':'value','exception':'ValueError'}],bound_ids={'R10'})
        source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[self.probe({'value':'None'},raises='ValueError')]}}),spec)
        self.assertIn('Argument value must not be None',source)
        spec['test_probe']['bound_ids']={'R7'}
        source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[self.probe({'value':'None'},raises='ValueError')]}}),spec)
        ast.parse(source)

    def test_separately_compiled_owner_proofs_merge_without_alias_or_helper_order_collisions(self):
        from tech_connector.services.project_edit_workflow_part_06 import _merge_ephemeral_harness_sources
        reference='def probe(value):\n    return value\n\ndef other(values):\n    return tuple(values)\n'
        first={'test_first':{**self.specification(reference=reference)['test_probe'],'test_name':'test_first'}}
        second={'test_second':{'module':'fixture_other','owner':'other','test_name':'test_second',
            'reference_source':reference,'parameters':['values'],'positional_only':[],'exceptions':[],'collaborator_bindings':[]}}
        a=scaffold_fixture_probes(json.dumps({'probes':{'test_first':[self.probe({'value':'7'})]}}),first)
        b=scaffold_fixture_probes(json.dumps({'probes':{'test_second':[self.probe({'values':'single_pass([1, 2])'})]}}),second)
        merged=_merge_ephemeral_harness_sources([a,b])
        one=types.ModuleType('fixture_subject');one.probe=lambda value:value
        two=types.ModuleType('fixture_other');two.other=lambda values:tuple(values)
        namespace={}
        with patch.dict(sys.modules,{'fixture_subject':one,'fixture_other':two}):exec(compile(merged,'<merged>','exec'),namespace)
        result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(namespace['GeneratedProof']).run(result)
        self.assertEqual(2,result.testsRun)
        self.assertTrue(result.wasSuccessful(),str(result.errors)+str(result.failures))
        self.assertEqual([],reference_fixture_preflight(merged,[('fixture_subject.py','','def probe(value): return value'),
            ('fixture_other.py','','def other(values): return tuple(values)')]))

    def test_missing_entry_clause_requires_actual_reachable_absence(self):
        spec=self.specification(('graph','roots'),'def probe(graph, roots):\n    return tuple(roots)\n')
        spec['test_probe']['fixture_rule']='reachable_missing_entry'
        def source(graph):
            return scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[self.probe({'graph':graph,'roots':"['leaf']"})]}}),spec)
        self.assertTrue(self.execute(source('{}'),lambda graph,roots:tuple(roots)).wasSuccessful())
        self.assertFalse(self.execute(source("{'leaf': []}"),lambda graph,roots:tuple(roots)).wasSuccessful())
        self.assertFalse(self.execute(source("{'unused': ['missing'], 'leaf': []}"),lambda graph,roots:tuple(roots)).wasSuccessful())
        self.assertFalse(self.execute(source('{}'),lambda graph,roots:()).wasSuccessful())

    def test_one_invalid_fixture_does_not_discard_valid_sibling_tests(self):
        spec=self.specification()
        spec['test_invalid']={**spec['test_probe'],'test_name':'test_invalid'}
        rows={'test_probe':[self.probe({'value':'7'})], 'test_invalid':[self.probe({'value':"open('private')"})]}
        source=scaffold_fixture_probes(json.dumps({'probes':rows}),spec)
        self.assertFalse(source.startswith('__TECH_CONNECTOR_PROOF_ERROR__'))
        result=self.execute(source,lambda value:value)
        self.assertEqual(2,result.testsRun)
        self.assertEqual(1,len(result.errors))
        self.assertIn('test_invalid',result.errors[0][0].id())
        self.assertIn('safe literal',result.errors[0][1])
        self.assertEqual([],result.failures)

    def test_outer_expression_whitespace_preserves_inner_string_whitespace(self):
        spec=self.specification(('value',),'def probe(value):\n    return value\n')
        source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[self.probe({'value':"  '   '  "})]}}),spec)
        self.assertTrue(self.execute(source,lambda value:value).wasSuccessful())
        self.assertFalse(self.execute(source,lambda value:value.strip()).wasSuccessful())

    def test_each_integer_parameter_needs_an_isolated_bool_rejection(self):
        reference='def probe(a,b):\n    if type(a) is not int or type(b) is not int or a<0 or b<0: raise ValueError()\n    return a+b\n'
        spec=self.specification(('a','b'),reference)
        spec['test_probe'].update(bool_rejection_parameters=['a','b'],nonnegative_bool_fixture=True)
        def source(rows):return scaffold_fixture_probes(json.dumps({'probes':{'test_probe':rows}}),spec)
        negative=[self.probe({'a':'-1','b':'0'},raises='ValueError')]
        self.assertIn('bool-rejection',source(negative))
        both=[self.probe({'a':'True','b':'False'},raises='ValueError')]
        self.assertIn('bool-rejection',source(both))
        rows=[self.probe({'a':'True','b':'0'},raises='ValueError'),self.probe({'a':'0','b':'False'},raises='ValueError')]
        scope={};exec(reference,scope)
        self.assertTrue(self.execute(source(rows),scope['probe']).wasSuccessful())
        def permissive(a,b):
            if not isinstance(a,int) or not isinstance(b,int) or a<0 or b<0:raise ValueError()
            return a+b
        self.assertFalse(self.execute(source(rows),permissive).wasSuccessful())

    def test_initial_bool_validation_must_use_empty_collection(self):
        reference='def probe(entries,tick):\n    if type(tick) is not int: raise ValueError()\n    return tuple(entries)\n'
        spec=self.specification(('entries','tick'),reference)
        spec['test_probe'].update(bool_rejection_parameters=['tick'],empty_validation_parameters=['entries'])
        nonempty=[self.probe({'entries':"{'a': 0}",'tick':'False'},raises='ValueError')]
        source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':nonempty}}),spec)
        self.assertIn('bool-rejection',source)
        empty=[self.probe({'entries':'{}','tick':'False'},raises='ValueError')]
        source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':empty}}),spec)
        scope={};exec(reference,scope)
        self.assertTrue(self.execute(source,scope['probe']).wasSuccessful())
