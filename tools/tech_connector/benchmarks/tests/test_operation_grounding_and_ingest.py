"""Behavioral controls for grounded operations and repository ingest."""
import tempfile,unittest,json
from pathlib import Path
from unittest.mock import patch,Mock
from tech_connector.services.action_execution_engine import _handle_github_ingest,_register_ingested_repository,ExecutionContext
from tech_connector.services.action_planner_service import plan_prompt_to_action_graph
from tech_connector.services.external_tool_service import verify_external_tool_for_pipeline
from tech_connector.game_engine.integration.dynamic_pipeline_compiler_service import extract_explicit_operation_mentions
from tech_connector.services.prompt.pipeline_prompt_flow_service import resolve_pipeline_prompt_flow
class OperationGroundingIngestTests(unittest.TestCase):
 def test_unquoted_using_unknown_function_is_not_silently_ignored(self):
  prompt='Export from Maya using our internal maya_tools.exporters.imaginary_publish and import into Blender.'
  _,missing=extract_explicit_operation_mentions(prompt,['maya','blender']);self.assertIn('maya_tools.exporters.imaginary_publish',missing)
 def test_unknown_requested_function_blocks_pipeline_readiness(self):
  f=resolve_pipeline_prompt_flow('Build a pipeline to export the selected Maya mesh to C:/tmp/test.fbx using maya_tools.exporters.imaginary_publish and import that FBX into Blender.',['C:/depot/tools'])
  self.assertFalse(f['action_graph'].get('execution_ready'));self.assertTrue(f['action_graph']['unresolved_function_requests'])
 def test_readme_and_fabricated_index_row_cannot_create_callable(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);p=root/'tool.py';p.write_text('def actual(path):return path');(root/'README.md').write_text('super_export is ready to run!')
   r=verify_external_tool_for_pipeline(root,'export',symbols=[{'name':'super_export','kind':'function','file_path':str(p),'signature':'super_export(path)'}]);self.assertFalse(r['ok']);self.assertEqual([],r['candidates']);self.assertTrue(r['rejected_symbols'])
 def test_current_source_refreshes_signature_without_importing_module(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);p=root/'tool.py';p.write_text('raise RuntimeError("do not import me")\ndef export_asset(path: str, selected_only=True):return path\n')
   r=verify_external_tool_for_pipeline(root,'export',symbols=[{'name':'export_asset','kind':'function','file_path':str(p),'signature':'export_asset(WRONG)','params':[]}]);self.assertEqual(1,len(r['candidates']));c=r['candidates'][0];self.assertIn('selected_only',c['signature']);self.assertNotIn('WRONG',c['signature']);self.assertTrue(c['verification']['source_verified']);self.assertFalse(c['verification']['import_tested']);self.assertFalse(r['execution_ready'])
 def test_outside_repository_definition_is_not_registered(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);repo=root/'repo';repo.mkdir();p=root/'outside.py';p.write_text('def exported():pass');registry=Mock()
   r=_register_ingested_repository(repo,ExecutionContext(services={'capability_registry':registry}),symbols=[{'name':'exported','kind':'function','file_path':str(p)}]);self.assertEqual([],r);registry.register_ingested_tool.assert_not_called()
 def test_exact_repository_bypasses_search_but_unnamed_ingest_does_not_guess(self):
  p=plan_prompt_to_action_graph('Ingest https://github.com/acme/tool/tree/release/v2 from GitHub.');self.assertEqual(['github_ingest'],[a['type'] for a in p['actions']]);self.assertEqual('https://github.com/acme/tool/tree/release/v2',p['actions'][0]['args']['url'])
  p=plan_prompt_to_action_graph('Find and ingest a GitHub tool for mesh export.');self.assertEqual('github_search',p['actions'][0]['type'])
 def test_branch_tag_and_commit_are_forwarded_without_ref_loss(self):
  for suffix in ('tree/release/v2','releases/tag/v2.1','commit/0123456789abcdef'):
   with self.subTest(suffix=suffix),tempfile.TemporaryDirectory() as folder:
    root=Path(folder);url='https://github.com/acme/tool/'+suffix
    with patch('tech_connector.services.github_ingest_service.download_and_extract_repo',return_value=root) as download,patch('tech_connector.services.tool_discovery_service.list_ingested_tools',return_value=[]),patch('tech_connector.services.action_execution_engine._register_ingested_repository',return_value=[]):
     r=_handle_github_ingest({'args':{'url':url}},ExecutionContext(project_root=folder,approved=True));self.assertEqual(url,download.call_args.args[1]);self.assertFalse(r['execution_ready']);self.assertFalse(r['pipeline_import_verification']['ok'])
 def test_valid_named_project_functions_remain_exact_and_ordered(self):
  rows,missing=extract_explicit_operation_mentions('Export Maya using maya_tools.Animation.anim_export.bridge_export.export_fbx then import into Blender using blender_tools.io.import_fbx.',['maya','blender']);self.assertFalse(missing);self.assertEqual([('maya','animation.export'),('blender','io.import_fbx')],[(r['contract'].host,r['contract'].operation) for r in rows])

class IngestUxTruthfulnessTests(unittest.TestCase):
 def test_dry_run_never_claims_live_execution(self):
  from tech_connector.services.chat_report_service import format_action_plan_chat_report
  for simple in (True,False):
   text=format_action_plan_chat_report({'actions':[{'id':'a','type':'github_ingest'}]},{'status':'dry_run','status_counts':{'completed':1}},simple=simple);self.assertIn('No files or connected hosts were changed',text);self.assertNotIn('executed successfully',text)
 def test_ingest_receipt_separates_source_from_runtime(self):
  from tech_connector.services.chat_report_service import format_action_plan_chat_report
  plan={'actions':[{'id':'a','type':'github_ingest'}]};report={'status':'completed','status_counts':{'completed':1},'results':{'a':{'ok':True,'raw_result':{'ok':True,'repository_root':'C:/scratch/tool','requested_ref':'release/v2','execution_ready':False,'pipeline_import_verification':{'candidate_count':1}}}}}
  for simple in (True,False):
   text=format_action_plan_chat_report(plan,report,simple=simple);self.assertIn('release/v2',text);self.assertIn('C:/scratch/tool',text);self.assertIn('execution have not been verified',text)
 def generated_methods(self):
  import ast
  from tech_connector.engine.providers import TargetDiscoveryEditProvider
  provider=object.__new__(TargetDiscoveryEditProvider);lines,_=provider._synthesize_dynamic_sketch_and_plan('Create class ImageRigStudio(QtWidgets.QDialog) for an image to mesh rig pipeline studio.','studio.py');tree=ast.parse('\n'.join(lines));scope={'__file__':str(Path(tempfile.gettempdir())/'pkg/ui/studio.py')}
  for node in tree.body[0].body:
   if isinstance(node,ast.FunctionDef):exec(compile(ast.fix_missing_locations(ast.Module(body=[node],type_ignores=[])),'generated.py','exec'),scope)
  return scope,'\n'.join(lines)
 def test_generated_reconstruction_does_not_fabricate_geometry(self):
  scope,source=self.generated_methods();self.assertNotIn("f.write('v 0",source);self.assertNotIn('ingest_github_repository',source);self.assertNotIn('pallets/click',source)
  with tempfile.TemporaryDirectory() as folder:
   image=Path(folder)/'input.png';image.write_bytes(b'fixture')
   with self.assertRaisesRegex(RuntimeError,'No validated image-to-mesh runner'):scope['step1b_generate_mesh_file'](None,str(image),folder)
   self.assertEqual(['input.png'],[p.name for p in Path(folder).iterdir()])
 def test_generated_ingest_returns_actual_path_and_surfaces_failures(self):
  from types import SimpleNamespace
  scope,_=self.generated_methods();owner=SimpleNamespace(update_ingest_progress=Mock())
  with patch('tech_connector.services.github_ingest_service.download_and_extract_repo',return_value=Path('C:/scratch/actual_tool')):
   self.assertEqual(str(Path('C:/scratch/actual_tool')),scope['step1a_ingest_model_repo'](owner,'image.png','TripoSR'))
  with patch('tech_connector.services.github_ingest_service.download_and_extract_repo',side_effect=OSError('offline')):
   with self.assertRaisesRegex(RuntimeError,'offline'):scope['step1a_ingest_model_repo'](owner,'image.png','TripoSR')
 def test_generated_run_stops_and_explains_missing_runner(self):
  from types import SimpleNamespace
  scope,_=self.generated_methods();owner=SimpleNamespace(image_picker=SimpleNamespace(path=lambda:'image.png'),model_combo=SimpleNamespace(currentText=lambda:'TripoSR'),status_label=Mock(),step1a_ingest_model_repo=Mock(return_value='C:/scratch/repo'),step1b_generate_mesh_file=Mock(side_effect=RuntimeError('runner not configured')),step1c_import_mesh_to_maya=Mock())
  self.assertFalse(scope['run_full_pipeline'](owner));owner.step1c_import_mesh_to_maya.assert_not_called();self.assertIn('runner not configured',owner.status_label.setText.call_args.args[0])


class ActualPromptIngestRouteTests(unittest.TestCase):
 def test_explicit_ingest_skips_generic_model_preparation_on_both_routes(self):
  from tech_connector.engine.request_engine import RequestEngine
  from reasoning_runtime.engine.request_context import RequestContext
  for route,model in [('local_only','ollama:qwen2.5-coder:7b'),('cloud_locked','openai:gpt-6.1-sol')]:
   with self.subTest(route=route):
    engine=RequestEngine()
    with patch.object(engine.runtime_preparation,'prepare',side_effect=AssertionError('Explicit ingest must not use generic model preparation')):
     result=engine.process(RequestContext(text='Ingest https://github.com/octocat/Hello-World/tree/master from GitHub into the external tools library.',project_roots=('C:/depot/tools',),model=model,extras={'model_source_mode':route}))
    self.assertEqual('action_plan',result.metadata['result_type'])
    self.assertEqual(['github_ingest'],[a['type'] for a in result.metadata['plan']['actions']])
    self.assertEqual('https://github.com/octocat/Hello-World/tree/master',result.metadata['plan']['actions'][0]['args']['url'])
    self.assertTrue(result.metadata['approval']['approval_required'])

 def test_single_host_named_roundtrip_has_only_requested_stages(self):
  graph=plan_prompt_to_action_graph('Build a pipeline to export selected Blender meshes to C:/tmp/roundtrip.fbx using blender_tools.io.export_fbx, then import that FBX into Blender using blender_tools.io.import_fbx.',['C:/depot/tools'])
  self.assertTrue(graph.get('execution_ready'),graph.get('gaps'))
  self.assertEqual(['io.export_fbx','io.import_fbx'],[s['operation'] for s in graph['stages']])
  self.assertFalse(graph.get('unresolved_function_requests'))

class PromptProviderLockTests(unittest.TestCase):
 def test_explicit_request_route_wins_over_saved_defaults(self):
  from types import SimpleNamespace
  from tech_connector.services.llm_router_service import lock_llm_provider_for_prompt
  from reasoning_runtime.models import ModelProviderRoute
  @lock_llm_provider_for_prompt
  def run(owner,context):
   return SimpleNamespace(metadata={})
  for model,mode,provider in [('ollama:qwen2.5-coder:7b','local_only','ollama'),('openai:gpt-6.1-sol','cloud_locked','openai')]:
   route=ModelProviderRoute(provider,model.split(':',1)[1])
   with self.subTest(model=model),patch('tech_connector.services.settings_service.load_settings',return_value={'model':'qwen3.5:4b'}),patch('tech_connector.services.llm_router_service.resolve_llm_provider_route',return_value=route) as resolve:
    run(SimpleNamespace(settings={}),SimpleNamespace(model=model,extras={'model_source_mode':mode}))
    self.assertEqual(model,resolve.call_args.args[0]);self.assertEqual(mode,resolve.call_args.args[1]['model_source_mode'])
 def test_prefixed_local_model_retains_requested_name(self):
  from tech_connector.services.llm_router_service import resolve_llm_provider_route
  with patch('tech_connector.services.ollama_service.resolve_ollama_model_name',side_effect=lambda value:value):
   route=resolve_llm_provider_route('ollama:qwen2.5-coder:7b',{'model_source_mode':'local_only','general_model':'qwen3.5:4b'})
  self.assertEqual('qwen2.5-coder:7b',route.model)


class PipelineCriticGroundingTests(unittest.TestCase):
 def test_registered_callable_is_present_in_critic_evidence(self):
  from tech_connector.game_engine.integration.pipeline_requirement_coverage_service import verify_pipeline_requirement_ledger
  stage={'host':'blender','operation':'io.export_fbx','callable':'blender_tools.io.export_fbx','params':{'filepath':'C:/tmp/out.fbx'}}
  with patch('tech_connector.services.prompt.prompt_plan_verification_service.verify_prompt_plan_alignment',return_value={'matches_request':True,'status':'verified'}) as verify:
   result=verify_pipeline_requirement_ledger('Export using blender_tools.io.export_fbx',[stage])
  self.assertIn('registered_project_callable=blender_tools.io.export_fbx',verify.call_args.args[1]['operation_plan']['steps'][0])
  self.assertTrue(result['matches_request'])
 def test_critic_gap_cannot_leave_execution_ready_true(self):
  from tech_connector.services.prompt.pipeline_prompt_flow_service import resolve_pipeline_prompt_flow
  with patch('tech_connector.game_engine.integration.pipeline_requirement_coverage_service.verify_pipeline_requirement_ledger',return_value={'verification_available':False,'matches_request':False,'semantic_verdict':{}}):
   flow=resolve_pipeline_prompt_flow('Build a pipeline to export selected Blender meshes to C:/tmp/out.fbx using blender_tools.io.export_fbx.',['C:/depot/tools'],decision_facts={'planning_preferences':{'semantic_verification':True}})
  self.assertFalse(flow['ok']);self.assertFalse(flow['action_graph']['execution_ready'])
  self.assertTrue(flow['action_graph']['capability_gaps'])


class ActualExecutionReceiptTests(unittest.TestCase):
 def test_receipts_require_successful_host_execution_and_exclude_dry_runs(self):
  from tech_connector.services.chat_report_service import format_action_plan_chat_report
  plan={'actions':[{'id':'export','type':'execute_dcc'},{'id':'import','type':'execute_dcc'}]}
  completed={'ok':True,'raw_result':{'ok':True,'status':'completed','host':'blender','operation':'io.export_fbx','result':{'filepath':'C:/tmp/out.fbx','objects':['Crate_A']}}}
  report={'status':'completed','status_counts':{'completed':1},'results':{'export':completed,'import':{'ok':False,'raw_result':{'ok':False}}}}
  text=format_action_plan_chat_report(plan,report,simple=True)
  self.assertIn('Ran `blender:io.export_fbx`',text);self.assertIn('Crate_A',text);self.assertNotIn('io.import_fbx',text)
  report['status']='dry_run';self.assertNotIn('Ran `',format_action_plan_chat_report(plan,report,simple=True))


class NamedPipelinePreparationTests(unittest.TestCase):
 def test_named_operations_keep_critic_without_duplicate_understanding(self):
  from tech_connector.engine.providers import ActionGraphProvider
  from reasoning_runtime.engine.request_context import RequestContext
  context=RequestContext(text='Build a pipeline to export selected Blender meshes to C:/tmp/a.fbx using blender_tools.io.export_fbx, then import using blender_tools.io.import_fbx.',project_roots=('C:/depot/tools',),extras={'prompt_route_decision':{'route':'pipeline_graph'}})
  with patch('tech_connector.services.prompt.pipeline_prompt_flow_service.resolve_pipeline_prompt_flow',return_value={'ok':True,'workflow_plan':{'steps':[]}}) as resolve:
   ActionGraphProvider().handle(context,lambda event:None)
  prefs=resolve.call_args.kwargs['decision_facts']['planning_preferences']
  self.assertFalse(prefs['semantic_understanding']);self.assertTrue(prefs['semantic_verification'])


class BoundedPipelineCriticTests(unittest.TestCase):
 def test_negative_compact_verdict_without_missing_list_blocks_execution(self):
  from tech_connector.services.prompt.pipeline_prompt_flow_service import resolve_pipeline_prompt_flow
  with patch('tech_connector.game_engine.integration.pipeline_requirement_coverage_service.verify_pipeline_requirement_ledger',return_value={'verification_available':True,'matches_request':False,'semantic_verdict':{'reason':'Import step is absent','missing':[]}}):
   flow=resolve_pipeline_prompt_flow('Build a pipeline to export selected Blender meshes to C:/tmp/out.fbx using blender_tools.io.export_fbx.',['C:/depot/tools'],decision_facts={'planning_preferences':{'semantic_verification':True}})
  self.assertFalse(flow['ok']);self.assertFalse(flow['action_graph']['execution_ready']);self.assertEqual('semantic_plan_mismatch',flow['action_graph']['capability_gaps'][0]['kind'])
 def test_compact_critic_keeps_bounded_schema_and_generation_budget(self):
  from tech_connector.services.prompt.prompt_plan_verification_service import query_bounded_pipeline_alignment
  with patch('tech_connector.services.llm_router_service.generate_llm_response',return_value='{"match":false,"reason":"Missing import"}') as generate:
   query_bounded_pipeline_alignment('system','request and candidate')
  args=generate.call_args.kwargs
  self.assertEqual(128,args['options']['num_predict']);self.assertEqual(['match','reason'],args['response_format']['required']);self.assertIn('every explicit requested outcome',args['system'])

 def test_bounded_critic_honors_locked_local_model(self):
  from tech_connector.services.prompt.prompt_plan_verification_service import query_bounded_pipeline_alignment
  from tech_connector.services.llm_router_service import LLMProviderRoute
  route=LLMProviderRoute('ollama','qwen2.5-coder:7b')
  with patch('tech_connector.services.llm_router_service.current_llm_provider_route',return_value=route),patch('tech_connector.services.llm_router_service.generate_llm_response',return_value='{"match":true,"reason":"Matches"}') as generate:
   query_bounded_pipeline_alignment('system','request')
  self.assertEqual(route,generate.call_args.kwargs['provider_route']);self.assertEqual('qwen2.5-coder:7b',generate.call_args.kwargs['model'])
