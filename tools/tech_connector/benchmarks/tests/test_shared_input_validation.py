import copy,unittest
from types import SimpleNamespace
from tech_connector.services.shared_input_validation_service import attach_shared_input_validation

class SharedInputValidationTests(unittest.TestCase):
    def test_exact_shared_parameter_is_attached_without_rewriting_approved_clauses(self):
        original='from helper import validate\ndef consume(health,hits): return ()'
        files=[('helper.py','','def validate(health,damage): return health'),('consumer.py',original,original)]
        workflow=SimpleNamespace(generated_files=files,implementation_plan={'chunks':[{'kind':'function','owner':'validate','requirements':[{'text':'Both arguments must be nonnegative integers excluding bool, otherwise raise ValueError.'}]}]})
        capsule={'requirements':[{'id':'R1','text':'Validate initial health even for no hits.'}]}
        contract={'callable_name':'consume','signature':'def consume(health: int,hits: list) -> tuple:','atomic_owner_capsule_payload':capsule}
        before=copy.deepcopy(capsule);attach_shared_input_validation(workflow,contract)
        self.assertEqual(before,capsule)
        self.assertTrue(any('validate `health` even on empty' in x for x in contract['shared_input_validation_clauses']))
    def test_no_import_provenance_means_no_inherited_constraint(self):
        workflow=SimpleNamespace(generated_files=[('consumer.py','','def consume(health,hits): return ()')],implementation_plan={'chunks':[]})
        contract={'callable_name':'consume','signature':'def consume(health,hits):','atomic_owner_capsule_payload':{'requirements':[{'text':'Validate initial health even for no hits.'}]}}
        attach_shared_input_validation(workflow,contract)
        self.assertNotIn('shared_input_validation_clauses',contract)

    def test_type_identity_bool_rejection_is_not_falsely_rejected(self):
        import ast
        from tech_connector.services.reference_contract_guard_service import reference_contract_guard_errors
        clauses=['Before iterating, validate `health` even on empty inputs using its original shared parameter contract: Nonnegative integers excluding bool, otherwise ValueError.']
        for condition in ['type(health) is bool', 'type(health) == bool', 'not (type(health) is not bool)']:
            source='def consume(health,hits):\n    if not isinstance(health,int) or '+condition+' or health < 0: raise ValueError()\n    return tuple(hits)\n'
            self.assertEqual([],reference_contract_guard_errors(ast.parse(source).body[0],clauses))
            namespace={};exec(source,namespace)
            with self.assertRaises(ValueError):namespace['consume'](True,[])
            self.assertEqual((),namespace['consume'](0,[]))
        bad='def consume(health,hits):\n    if not isinstance(health,int): raise ValueError()\n    return tuple(hits)\n'
        self.assertTrue(reference_contract_guard_errors(ast.parse(bad).body[0],clauses))

    def test_imported_return_contract_is_carried_without_candidate_body(self):
        original='from helper import compute\ndef consume(value): return 0'
        approved='Return one integer value, not a pair.'
        workflow=SimpleNamespace(generated_files=[('helper.py','','def compute(value): return SECRET_IMPLEMENTATION'),('consumer.py',original,original)],implementation_plan={'chunks':[{'kind':'function','owner':'compute','requirements':[{'text':approved}]}]})
        contract={'callable_name':'consume','signature':'def consume(value):','atomic_owner_capsule_payload':{'requirements':[{'text':'Use imported compute.'}]}}
        attach_shared_input_validation(workflow,contract)
        dependency=contract['verified_dependency_contracts'][0]
        self.assertEqual('compute',dependency['name'])
        self.assertEqual([approved],dependency['requirements'])
        self.assertNotIn('SECRET_IMPLEMENTATION',str(contract['verified_dependency_contracts']))
