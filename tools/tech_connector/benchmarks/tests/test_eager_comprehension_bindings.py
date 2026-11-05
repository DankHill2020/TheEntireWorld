"""Generated eager validation cannot read later loop locals."""
import ast,unittest
from tech_connector.services.eager_comprehension_binding_service import eager_comprehension_binding_errors

class EagerBindingTests(unittest.TestCase):
    def errors(self,source):return eager_comprehension_binding_errors(ast.parse(source).body[0])
    def test_later_loop_binding_does_not_initialize_eager_validation(self):
        source='def probe(hits):\n    if not all(isinstance(damage,int) for pair in hits): raise ValueError()\n    for damage,armor in hits: pass\n'
        self.assertIn('damage before binding',self.errors(source)[0])
    def test_generator_bindings_parameters_and_explicit_initialization_are_allowed(self):
        for source in ['def probe(hits): return all(isinstance(damage,int) for damage,armor in hits)', 'def probe(hits,damage): return all(damage for pair in hits)', 'def probe(hits):\n    damage=0\n    return all(damage for pair in hits)']:
            self.assertEqual([],self.errors(source))
    def test_deferred_generators_and_nested_scopes_are_not_guessed(self):
        self.assertEqual([],self.errors('def probe(hits):\n    pending=(damage for pair in hits)\n    for damage in hits: pass\n    return pending'))

    def test_shadowed_consumers_and_nested_lambda_parameters_are_not_rejected(self):
        self.assertEqual([],self.errors('def probe(hits):\n    result=all((lambda damage: damage) for pair in hits)\n    for damage in hits: pass\n    return result'))
        self.assertEqual([],self.errors('def probe(hits,all):\n    result=all(damage for pair in hits)\n    for damage in hits: pass\n    return result'))
