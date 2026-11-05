import importlib.util, unittest
from types import SimpleNamespace
from pathlib import Path
from tech_connector.services import proof_retry_guidance_service as m
class ProofRetryGuidanceTests(unittest.TestCase):
 def test_structured_probe_retry_never_requests_a_python_module(self):
  text=m.proof_retry_guidance(SimpleNamespace(metadata={'fixture_probe_proofs':{'test_x':{}}}))
  self.assertIn('only JSON',text);self.assertNotIn('complete replacement unittest module',text)
  self.assertIn('every required test name',text);self.assertIn('all original preconditions',text)
 def test_raw_body_protocol_remains_distinct(self):
  text=m.proof_retry_guidance(SimpleNamespace(metadata={'single_body_proof':{'raw_body':True}}))
  self.assertIn('raw Python statements',text);self.assertNotIn('only JSON',text)
 def test_ordinary_unittest_protocol_retained(self):
  self.assertIn('complete replacement unittest module',m.proof_retry_guidance(SimpleNamespace(metadata={})))
