import ast,json,unittest
from tech_connector.services.native_documentation_repair_service import repair_native_documentation
SOURCE='# module comment stays\nimport math\n\ndef seconds_to_frame(seconds: float, fps: int) -> int:\n    """Do work.\n\n    :param seconds: Value.\n    :param fps: Value.\n    :return: Value.\n    """\n    if fps <= 0:\n        raise ValueError("fps")\n    return math.floor(seconds * fps + 0.5) # arithmetic comment stays\n\ndef unrelated(value):\n    """Keep this exact existing unrelated documentation."""\n    return value + 7\n'
ERROR='Requested useful docstrings are too vague: seconds_to_frame uses generic parameter or return descriptions'
DOC={'summary':'Quantize a signed time offset to its nearest playback frame, retaining negative pre-roll.','parameters':{'seconds':'Signed time offset in seconds to convert.','fps':'Positive playback rate measured in frames per second.'},'returns':'Signed frame index, rounding halfway values toward positive infinity.','raises':{'ValueError':'When the playback frame rate is zero or negative.'}}
class NativeDocumentationTests(unittest.TestCase):
 def invoke(self,files,errors=None,response=None):
  self.calls=0
  def query(stage,**kwargs):
   self.calls+=1;self.stage=stage
   return json.dumps(response or {'D1':DOC}),{'elapsed_ms':5,'model':'openai:test'}
  return repair_native_documentation(files,errors or [ERROR],request='Add meaningful frame-conversion documentation.',query=query,selected_model='openai:test',settings={},timeout=10)
 def test_doc_fix_preserves_arithmetic_interfaces_comments_and_unrelated_docs(self):
  files,details=self.invoke([('timing.py',SOURCE,SOURCE)])
  self.assertTrue(details['ok'],details);self.assertEqual(1,self.calls);self.assertTrue(details['source_logic_unchanged'])
  updated=files[0][2];self.assertIn('# module comment stays',updated);self.assertIn('# arithmetic comment stays',updated);self.assertIn('Keep this exact existing unrelated documentation.',updated)
  before={};after={};exec(SOURCE,before);exec(updated,after)
  for value in [-.05,0,.25]:self.assertEqual(before['seconds_to_frame'](value,30),after['seconds_to_frame'](value,30))
  self.assertEqual(before['seconds_to_frame'].__annotations__,after['seconds_to_frame'].__annotations__)
  self.assertIn('frames per second',ast.get_docstring(ast.parse(updated).body[1]))
 def test_non_documentation_failure_does_not_call_model(self):
  files,details=self.invoke([('timing.py',SOURCE,SOURCE)],errors=['Undefined names: missing'])
  self.assertFalse(details['ok']);self.assertEqual(0,self.calls);self.assertEqual(SOURCE,files[0][2])
 def test_ambiguous_owner_does_not_rewrite_other_file(self):
  files,details=self.invoke([('one.py',SOURCE,SOURCE),('two.py',SOURCE,SOURCE)])
  self.assertFalse(details['ok']);self.assertEqual(0,self.calls);self.assertEqual(SOURCE,files[1][2])
 def test_wrong_fields_are_rejected_without_source_changes(self):
  files,details=self.invoke([('timing.py',SOURCE,SOURCE)],response={'D1':{'source':'return 999'}})
  self.assertFalse(details['ok']);self.assertEqual(SOURCE,files[0][2])
