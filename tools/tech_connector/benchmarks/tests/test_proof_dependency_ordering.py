import unittest
from pathlib import Path
from tech_connector.services.dependency_proof_order_service import dependency_ordered_proof_batches as order
from tech_connector.services.project_edit_workflow_runner_attempt_prepare import _needs_independent_proof_audit
class ProofDependencyOrderTests(unittest.TestCase):
 def batch(self,path,name):return [{'test_name':'test_'+name,'production_owners':[{'path':str(Path(path).resolve()),'callable_name':name}]}]
 def test_helpers_are_authored_before_consumers_without_dropping_rows(self):
  caller=self.batch('game/caller.py','caller');helper=self.batch('game/helper.py','helper')
  files=[('game/caller.py','','from game.helper import helper as calculate\ndef caller(x): return calculate(x)'),('game/helper.py','','def helper(x): return x')]
  result=order([caller,helper],files)
  self.assertIs(helper,result[0]);self.assertIs(caller,result[1])
  self.assertEqual(2,sum(len(batch) for batch in result))
 def test_function_local_imports_and_separate_helper_batches(self):
  caller=self.batch('game/caller.py','caller');one=self.batch('game/helper.py','helper');two=self.batch('game/helper.py','helper')
  files=[('game/caller.py','','def caller(x):\n from game.helper import helper\n return helper(x)'),('game/helper.py','','def helper(x): return x')]
  self.assertEqual([one,two,caller],order([caller,one,two],files))
 def test_cycles_keep_all_original_obligations(self):
  one=self.batch('game/one.py','one');two=self.batch('game/two.py','two')
  files=[('game/one.py','','from game.two import two\ndef one(x):return two(x)'),('game/two.py','','from game.one import one\ndef two(x):return one(x)')]
  self.assertEqual([one,two],order([one,two],files))
 def test_unrelated_batches_keep_stable_order(self):
  rows=[self.batch('a.py','a'),self.batch('b.py','b')]
  self.assertEqual(rows,order(rows,[('a.py','','def a():pass'),('b.py','','def b():pass')]))
 def test_framework_proof_does_not_trigger_free_source_rewrite(self):
  files=[('task.py','','def probe(value): return value')]
  self.assertFalse(_needs_independent_proof_audit(proof_failed=True,already_audited=False,generated_files=files,explicit_proof_model=True,framework_fixture_verified=True))
  self.assertTrue(_needs_independent_proof_audit(proof_failed=True,already_audited=False,generated_files=files,explicit_proof_model=True))
