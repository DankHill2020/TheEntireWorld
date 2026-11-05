import unittest
from tech_connector.services.fixture_protocol_selection_service import select_fixture_transport as select
class ProtocolCapabilityTests(unittest.TestCase):
 def test_empty_numeric_validation_uses_typed_json_despite_object_draft_types(self):
  request='rate is a positive integer. records is an ordered iterable of (seconds, name) pairs. Validate rate even when records is empty.'
  self.assertEqual('json_literals',select(request,[['records','rate']],json_requested=True,typed_requested=True)[0])
 def test_opaque_payload_packaging_stays_on_proven_literal_protocol(self):
  request='Build a catalog from ordered (name, payload) pairs. Preserve opaque falsey payloads by identity.'
  self.assertEqual('python_literals',select(request,[['rows']],json_requested=True,typed_requested=True)[0])
 def test_numeric_readiness_bool_output_is_not_an_empty_collection_protocol(self):
  request='Resource is a nonnegative real number. Reject negative cost. Return a bool.'
  self.assertEqual('python_literals',select(request,[['deadline','now','resource','cost']],json_requested=True,typed_requested=True)[0])
 def test_flags_and_unknown_validation_domains_preserve_existing_route(self):
  request='Validate option even when entries is empty.'
  self.assertEqual('python_literals',select(request,[['entries','option']],json_requested=True,typed_requested=True)[0])
  self.assertEqual('json_literals',select(request,[['entries','option']],json_requested=True,typed_requested=False)[0])
  self.assertEqual('python_literals',select(request,[['entries','option']],json_requested=False,typed_requested=True)[0])
