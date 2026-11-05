import importlib.util,json,unittest
from pathlib import Path
from tech_connector.services import binding_rename_service as module
class BindingRenameTests(unittest.TestCase):
 def test_preserves_call_and_updates_result_uses(self):
  source='def collect(rows):\n result=[]\n for row in rows:\n  helper=helper(row)\n  result.append(helper)\n return result\n'
  source,errors=module.apply_binding_rename(json.dumps({'replacement_identifier':'value'}),module.binding_rename_spec(source))
  self.assertEqual([],errors);namespace={'helper':lambda x:x*2};exec(source,namespace)
  self.assertEqual([2,4],namespace['collect']([1,2]))
 def test_rejects_collision_or_non_identifier(self):
  source='def collect(x):\n helper=helper(x)\n return helper'
  for name in ['x','helper','return','a b']:
   updated,errors=module.apply_binding_rename(json.dumps({'replacement_identifier':name}),module.binding_rename_spec(source));self.assertTrue(errors);self.assertEqual(source,updated)
 def test_refuses_ambiguous_scopes_and_subsequent_call(self):
  for source in ['def f(x):\n helper=helper(x)\n return helper()','def f(x):\n helper=helper(helper)\n return helper','def f(x):\n helper=helper(x)\n def nested(): return helper\n return nested()']:
   self.assertIsNone(module.binding_rename_spec(source))
