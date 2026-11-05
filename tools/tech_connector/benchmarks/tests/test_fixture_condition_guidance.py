import unittest
from tech_connector.services.fixture_condition_guidance_service import rejection_fixture_conditions
class FixtureConditionGuidanceTests(unittest.TestCase):
 def test_separate_named_blank_inputs_are_preserved(self):
  hints,count=rejection_fixture_conditions('Reject a blank destination or label with ValueError.',['rows','destination','label'])
  self.assertEqual(count,2);self.assertIn('destination, label',hints[0]);self.assertNotIn('rows,',hints[0])
 def test_unknown_and_disabled_are_different_states(self):
  hints,count=rejection_fixture_conditions('An unknown or disabled selection raises KeyError.',['entries','selection'])
  self.assertEqual(count,2);self.assertIn('TWO separate',hints[0])
 def test_unrelated_positive_words_do_not_invent_a_blank_condition(self):
  self.assertEqual(rejection_fixture_conditions('Return all nonblank names.',['entries']),([],1))
 def test_parameter_names_are_exact_not_substring_matches(self):
  hints,count=rejection_fixture_conditions('Reject blank names with ValueError.',['name','namesake'])
  self.assertEqual((hints,count),([],1))
