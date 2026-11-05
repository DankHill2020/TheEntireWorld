import ast
import json
import unittest
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.reference_diagnostic_edit_service import diagnostic_edit_stage,apply_diagnostic_edit

class ReferenceDiagnosticEditTests(unittest.TestCase):
    source="def select(items):\n    for item in items:\n        if not item: raise ValueError(f'Invalid entry: {missing_name}')\n    return tuple(items)\n"
    errors=['Independent reference has undefined runtime names: missing_name. Import required approved standard-library names inside the reference owner; never assume production globals are available in its isolated namespace.']
    def stage(self): return ProjectEditPromptStage('reference','reference','','')

    def test_only_model_message_changes_and_all_decisions_are_preserved(self):
        stage,plan=diagnostic_edit_stage(self.stage(),self.source,self.errors,['Reject invalid entries with ValueError.'])
        self.assertEqual(stage.key,'independent_reference_diagnostic')
        fixed,errors=apply_diagnostic_edit(self.source,plan,json.dumps({'message':'An invalid entry was supplied.'}))
        self.assertEqual(errors,[])
        before=ast.parse(self.source);after=ast.parse(fixed)
        for tree in (before,after):
            node=next(n for n in ast.walk(tree) if isinstance(n,ast.Raise));node.exc.args[0]=ast.Constant(value='DIAGNOSTIC_ONLY')
        self.assertEqual(ast.dump(before),ast.dump(after))
        scope={};exec(fixed,scope)
        self.assertEqual(scope['select']([1,2]),(1,2))
        with self.assertRaisesRegex(ValueError,'An invalid entry'):scope['select']([None])

    def test_algorithm_unknowns_and_explicit_message_contracts_are_ineligible(self):
        self.assertIsNone(diagnostic_edit_stage(self.stage(),self.source+'\nother = missing_name\n',self.errors,['Reject invalid entries with ValueError.']))
        for requirement in ('Raise ValueError with message "Invalid entry".', 'raise ValueError("Invalid entry")'):
            self.assertIsNone(diagnostic_edit_stage(self.stage(),self.source,self.errors,[requirement]))

    def test_source_edits_and_unknown_targets_are_rejected(self):
        _,plan=diagnostic_edit_stage(self.stage(),self.source,self.errors,['Reject invalid entries with ValueError.'])
        for response in ('{"source":"return None"}','{"message":""}'):
            fixed,errors=apply_diagnostic_edit(self.source,plan,response)
            self.assertTrue(errors);self.assertEqual(fixed,self.source)


class DiagnosticReviewEchoTests(unittest.TestCase):
    def test_no_issues_diagnostic_echo_retains_runtime_shape(self):
        from tech_connector.services.reference_diagnostic_edit_service import differs_only_in_unconstrained_diagnostics
        before='def probe(value):\n    if not value: raise ValueError("bad value")\n    return value\n'
        after='def probe(value):\n    if not value: raise ValueError(f"invalid: {value}")\n    return value\n'
        self.assertTrue(differs_only_in_unconstrained_diagnostics(before,after,['Reject invalid values with ValueError.']))
        self.assertFalse(differs_only_in_unconstrained_diagnostics(before,after,['Use the exact message "bad value".']))
        self.assertFalse(differs_only_in_unconstrained_diagnostics(before,after.replace('return value','return 9'),['Reject invalid values with ValueError.']))
        self.assertFalse(differs_only_in_unconstrained_diagnostics(before,after.replace('raise ValueError','raise TypeError'),['Reject invalid values with ValueError.']))


class DiagnosticReviewIntegrationTests(unittest.TestCase):
    def test_review_diagnostic_echo_never_replaces_original_reference(self):
        from tech_connector.services.reference_contract_review_service import review_reference_contract
        before='def probe(value):\n    if not value: raise ValueError("bad value")\n    return value\n'
        after=before.replace('"bad value"','f"invalid: {value}"')
        stage=ProjectEditPromptStage('reference','reference','',json.dumps({'owner_requirements':['Reject invalid values with ValueError.'],'public_interfaces':[]}))
        calls=[]
        def query(current,**kwargs):
            calls.append(current)
            self.assertNotIn('return 999',current.user_prompt)
            return json.dumps({'issues':[],'source':after}),{}
        result,errors,timing=review_reference_contract(stage,before,[('task.py','','def probe(value): return 999')],'probe',['Reject invalid values with ValueError.'],query,'local',{},30)
        self.assertEqual(result,before);self.assertEqual(errors,[])
        self.assertEqual(len(calls),1)
        self.assertTrue(timing['ignored_unconstrained_diagnostic_echo'])
