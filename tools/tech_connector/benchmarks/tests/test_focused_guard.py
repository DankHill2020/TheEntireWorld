import json,unittest,importlib.util
from pathlib import Path
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services import reference_record_guard_repair_service as module
class FocusedGuardTests(unittest.TestCase):
 def stage(self):return ProjectEditPromptStage(key='independent_executable_reference',label='Reference',system_prompt='',user_prompt=json.dumps({'owner':'group'}),metadata={'reference_independent_of_candidate_body':True})
 def test_exact_guard_and_distinct_fields_are_preserved(self):
  source='def group(rows):\n for identifier,position in rows:\n  if not isinstance(identifier,int) or not isinstance(position,int):\n   raise TypeError()\n return rows'
  stage=self.stage();result=module.record_guard_repair_stage(stage,source,['Unrequested record numeric type rejection: loop field `identifier`'],['Preserve identifiers.'])
  guard=json.loads(result.user_prompt)['edit_targets'][0];self.assertEqual(guard['unsupported_rejection_fields'],['identifier']);self.assertEqual(guard['other_checked_fields_to_preserve'],['position']);self.assertIn(guard['old'],source);self.assertNotIn('new',guard);self.assertEqual(stage.metadata,{'reference_independent_of_candidate_body':True})
 def test_unknown_error_does_not_create_an_edit(self):self.assertIsNone(module.record_guard_repair_stage(self.stage(),'def group(rows): return rows',['Other error'],[]))
 def test_multistatement_branch_is_not_rewritten(self):
  source='def group(rows):\n for identifier,position in rows:\n  if not isinstance(identifier,int):\n   log(identifier)\n   raise TypeError()\n return rows'
  self.assertIsNone(module.record_guard_repair_stage(self.stage(),source,['Unrequested record numeric type rejection: loop field `identifier`'],[]))
 def test_mapping_shape_and_guard_have_separate_bound_targets(self):
  source='def group(rows):\n result={}\n for identifier,position in rows:\n  if not isinstance(identifier,int): raise TypeError()\n  result[position]=[]\n return result'
  result=module.record_guard_repair_stage(self.stage(),source,['Unrequested record numeric type rejection: loop field `identifier`','Explicit mapping value shape mismatch'],['Return a dict mapping each key to a tuple of identifiers.'])
  targets=result.metadata['scoped_reference_targets'];self.assertEqual({t['target_kind'] for t in targets},{'unsupported_numeric_rejection','mapping_value_shape'})
  raw=json.dumps({'replacements':{t['target_id']:('' if t['target_kind']=='unsupported_numeric_rejection' else 'return {key:tuple(values) for key,values in result.items()}') for t in targets}})
  edits,errors=module.scoped_reference_edits(raw,targets);self.assertFalse(errors);self.assertEqual(len(json.loads(edits)['edits']),2)
 def test_unknown_or_missing_target_is_rejected(self):
  self.assertTrue(module.scoped_reference_edits('{"replacements":{"other":"pass"}}',[{'target_id':'guard_1','target_kind':'unsupported_numeric_rejection','old':'    pass'}])[1])
 def test_silent_numeric_filter_is_a_guard_target(self):
  source='def group(rows):\n result=[]\n for identifier,position in rows:\n  if not isinstance(identifier,int): continue\n  result.append(identifier)\n return tuple(result)'
  result=module.record_guard_repair_stage(self.stage(),source,['Unrequested record numeric type rejection: loop field `identifier`'],['Preserve identifiers.'])
  self.assertIsNotNone(result);self.assertIn('continue',result.metadata['scoped_reference_targets'][0]['old'])
 def test_single_pass_precheck_binds_the_later_input_name(self):
  source='def group(rows):\n if not all(x>0 for x in rows): raise ValueError()\n for x in rows: pass\n return 1'
  result=module.record_guard_repair_stage(self.stage(),source,['Explicit single-pass validation consumes input before processing: rows.'],['Consume generator rows once.'])
  self.assertIsNotNone(result);target=result.metadata['scoped_reference_targets'][0];self.assertEqual(target['single_pass_input_parameter'],'rows');self.assertEqual(target['later_consumer_binding'],'rows');self.assertNotIn('new',target)
if __name__=='__main__':unittest.main()
