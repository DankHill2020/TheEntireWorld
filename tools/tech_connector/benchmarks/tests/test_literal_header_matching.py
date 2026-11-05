import json,unittest
from tech_connector.services.literal_source_edit_service import apply_literal_source_edits
class HeaderMatchingTests(unittest.TestCase):
 def test_unique_equivalent_parentheses_match(self):
  source="if value is not None and (not valid):\n    reject()\n"
  fixed,errors=apply_literal_source_edits(source,json.dumps({'edits':[{'old':'if value is not None and not valid:','new':'if not valid:'}]}))
  self.assertEqual(errors,[]);self.assertIn('if not valid:',fixed)
 def test_ambiguous_header_is_rejected_atomically(self):
  source="if valid:\n    first()\nif valid:\n    second()\n"
  fixed,errors=apply_literal_source_edits(source,json.dumps({'edits':[{'old':'if (valid):','new':'if other:'}]}))
  self.assertEqual(fixed,source);self.assertTrue(errors)
 def test_different_condition_is_not_matched(self):
  source="if value > 0:\n    accept()\n"
  fixed,errors=apply_literal_source_edits(source,json.dumps({'edits':[{'old':'if value >= 0:','new':'if other:'}]}))
  self.assertEqual(fixed,source);self.assertTrue(errors)
