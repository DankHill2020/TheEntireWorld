import importlib.util,json,unittest
from pathlib import Path
from tech_connector.services import owner_contract_prompt_service as m
class CompactPromptTests(unittest.TestCase):
 def test_unknown_feedback_unchanged(self):
  for text in ['RuntimeError: bad','APPROVED BEHAVIOR CONTRACTS FOR THIS OWNER: invalid','APPROVED BEHAVIOR CONTRACTS FOR THIS OWNER: {}']:
   self.assertEqual(m.compact_owner_behavior_feedback(text),text)
 def test_only_exact_generated_repetition_is_removed(self):
  prefix='APPROVED BEHAVIOR CONTRACTS FOR THIS OWNER: ';operation='Preserve all keys'
  row={'operation':operation,'requirement_text':operation,'expected_observations':['zero survives'],'execution_steps':[{'phase':'setup','instruction':'Construct the caller-visible inputs needed to prove this exact approved operation without invoking it: '+operation,'assertions':[]},{'phase':'action','instruction':'Invoke the approved callable with inputs that exercise this exact operation and retain its result: '+operation+' Apply these approved mechanics: Copy before writing.'},{'phase':'observation','instruction':'Custom assertion: retain zero and missing keys.','assertions':['zero survives']}]}
  out=json.loads(m.compact_owner_behavior_feedback(prefix+json.dumps([row]))[len(prefix):])[0]
  self.assertEqual(out['operation'],operation);self.assertEqual(out['expected_observations'],['zero survives']);self.assertEqual(out['execution_steps'][1]['instruction'],'Copy before writing.');self.assertEqual(out['execution_steps'][2]['instruction'],'Custom assertion: retain zero and missing keys.');self.assertNotIn('requirement_text',out)
if __name__=='__main__':unittest.main()
