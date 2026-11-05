import unittest
from tech_connector.services.numeric_domain_clause_service import has_non_bool_integer_domain
from tech_connector.services.implementation_plan_quality_part_01 import _mechanics,_observable_actions

class NumericDomainPlanningTests(unittest.TestCase):
    def test_parenthesized_integer_pair_is_not_a_collection_filter(self):
        text='frame_range must be None for static meshes, or a two-integer tuple (excluding bool) with end >= start for skeletal meshes'
        self.assertTrue(has_non_bool_integer_domain(text))
        steps=_mechanics(text,[],'R8')
        self.assertTrue(any('Reject bool' in step for step in steps))
        self.assertFalse(any('canonical semantic unit' in step for step in steps))
        self.assertTrue(_observable_actions('R8',steps,['Assert both original branches and invalid endpoints.']))
    def test_existing_integer_domains_and_real_filters_remain_distinct(self):
        for text in ['integers excluding bool','int other than bool','integers (excluding bool)','integer pair excluding bool']:
            self.assertTrue(has_non_bool_integer_domain(text))
        self.assertFalse(has_non_bool_integer_domain('Exclude folders matching this name.'))
        steps=_mechanics('Exclude folders by exact canonical name.',[],'R1')
        self.assertTrue(any('canonical semantic unit' in step for step in steps))
        self.assertTrue(_observable_actions('R1',steps,['Check selected folders.']))
