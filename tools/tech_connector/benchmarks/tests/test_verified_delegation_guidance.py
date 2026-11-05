import unittest
from tech_connector.services.verified_delegation_guidance_service import required_delegate_names as names
class DelegationGuidanceTests(unittest.TestCase):
 def test_named_helper_is_grounded(self):
  self.assertEqual(names(['Use cell_index for each row.'],'cell_index(position,size) bucket_entities(rows,size)','bucket_entities'),['cell_index'])
 def test_deictic_helper_requires_unique_evidence(self):
  self.assertEqual(names(['Use that helper for each request.'],'consume_stock(stock,item,amount) fulfill_requests(stock,requests)','fulfill_requests'),['consume_stock'])
 def test_unknown_helper_is_not_invented(self):
  self.assertEqual(names(['Use invented for rows.'],'known(x)','owner'),[])
 def test_forbidden_helper_is_not_forced(self):
  self.assertEqual(names(['Do not use known.'],'known(x)','owner'),[])
 def test_ambiguous_deictic_reference_is_not_guessed(self):
  self.assertEqual(names(['Use that helper for rows.'],'first(x) second(x)','owner'),[])
 def test_self_is_not_selected_as_its_own_helper(self):
  self.assertEqual(names(['Use owner for rows.'],'owner(x)','owner'),[])
