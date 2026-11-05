"""Imported helper requirements may name a verified module, not its function."""
import ast
import unittest
from tech_connector.services.proof_collaborator_service import imported_helper_shadow_error

class HelperModuleDescriptorTests(unittest.TestCase):
    def finding(self, candidate, original, requirement):
        tree=ast.parse(candidate)
        owner=next(node for node in tree.body if isinstance(node,ast.FunctionDef))
        return imported_helper_shadow_error(tree,owner,original,requirement)

    def test_module_descriptor_detects_copied_calculation(self):
        error=self.finding('def replay(x): return x-1',
            'from game.combat import apply_hit',
            'Use the imported combat helper rather than duplicating its calculation')
        self.assertIn('game.combat.apply_hit',error)

    def test_function_local_import_is_valid(self):
        self.assertEqual('',self.finding('def replay(x):\n from game.combat import apply_hit\n return apply_hit(x,1)',
            'from game.combat import apply_hit','Use the imported combat helper'))

    def test_ambiguous_module_imports_do_not_guess(self):
        self.assertEqual('',self.finding('def replay(x): return x',
            'from game.combat import apply_hit, heal','Use the imported combat helper'))

    def test_named_function_disambiguates_module(self):
        self.assertIn('game.combat.apply_hit',self.finding('def replay(x): return x',
            'from game.combat import apply_hit, heal',
            'Apply apply_hit in order. Use the imported combat helper'))
