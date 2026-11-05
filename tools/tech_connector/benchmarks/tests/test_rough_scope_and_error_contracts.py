"""Rough scope and negative requirements remain distinct and executable."""
import unittest
from tech_connector.services.project_edit_workflow_runner_planning import _is_file_scope_requirement
from tech_connector.services.implementation_plan_quality_part_01 import _mechanics, _observable_actions

class RoughScopeContractTests(unittest.TestCase):
    def test_polite_scope_is_not_an_extra_module_behavior(self):
        self.assertTrue(_is_file_scope_requirement('fix asset publishing in assets/dependencies.py and assets/publish.py only pls'))
        self.assertTrue(_is_file_scope_requirement('combat damage is busted can u fix game/combat.py + game/replay.py only'))
        self.assertTrue(_is_file_scope_requirement('ability cooldowns are wonky pls fix gameplay/cooldowns.py + gameplay/abilities.py only'))
        self.assertTrue(_is_file_scope_requirement('Fix the combat bug across game/combat.py and game/replay.py'))
        self.assertFalse(_is_file_scope_requirement('fix return values in a.py'))
        self.assertFalse(_is_file_scope_requirement('fix a.py to return a list'))

    def test_rough_negative_clauses_have_real_observable_obligations(self):
        steps=_mechanics("dont exclude stuff before traversal and dont hide cycles", [], 'R7')
        actions=_observable_actions('R7',steps,[])
        self.assertTrue(any('Propagate' in x['mechanic'] for x in actions))
        self.assertTrue(any('full requested traversal' in x['mechanic'] for x in actions))
        self.assertTrue(all(x['kind'] for x in actions))

    def test_name_preservation_uses_only_unique_exact_approved_owners(self):
        from tech_connector.services.project_edit_workflow_runner_planning import _explicit_preserved_owner_ids
        rows=[{'owner':'alpha','declaration_id':'D1_1'},{'owner':'beta','declaration_id':'D2_1'}]
        self.assertEqual(['D1_1','D2_1'],_explicit_preserved_owner_ids('keep names alpha and beta',rows))
        self.assertEqual([],_explicit_preserved_owner_ids('keep names alpha and beta and return zero',rows))
        self.assertEqual([],_explicit_preserved_owner_ids('keep names alpha and beta',rows+[{'owner':'alpha','declaration_id':'D3_1'}]))

    def test_scope_role_synonym_needs_a_pure_original_file_directive(self):
        from tech_connector.services.file_scope_requirement_service import canonical_requirement_role
        self.assertEqual('structure',canonical_requirement_role({'semantic_role':'scope','text':'fix asset publishing in assets/dependencies.py and assets/publish.py only pls'}))
        self.assertEqual('scope',canonical_requirement_role({'semantic_role':'scope','text':'delete assets and return zero'}))
        self.assertEqual('structure',canonical_requirement_role({'semantic_role':'behavior','text':'fix a.py'}))
        self.assertEqual('structure',canonical_requirement_role({'semantic_role':'scope_constraint','text':'fix a.py'}))
