"""General composition checks use unfamiliar functions, not host-specific recipes."""
import unittest,tempfile
from pathlib import Path
from tech_connector.services.workflow_service import (_output_matches_param,_requested_callable_names,_find_adapter_source_for_param,_infer_data_links,resolve_workflow_intent)

class UnseenWorkflowReasoningTests(unittest.TestCase):
 def test_declared_type_conflict_beats_matching_name(self):
  for source,target in [('list','dict'),('str','int'),('ScanPacket','RenderPacket')]:
   with self.subTest(source=source,target=target):
    self.assertFalse(_output_matches_param({'name':'payload','annotation':source},{'name':'payload','annotation':target})[0])
 def test_matching_custom_types_work_without_matching_names(self):
  self.assertTrue(_output_matches_param({'name':'decoded','annotation':'ScanPacket'},{'name':'scan','annotation':'ScanPacket'})[0])
 def test_collection_name_does_not_bind_to_scalar_fragment(self):
  self.assertFalse(_output_matches_param({'name':'source_mesh_by_side','annotation':'Any'},{'name':'side','annotation':'Any'})[0])
 def test_qualified_names_do_not_turn_package_into_requested_function(self):
  self.assertEqual(['plugin_tools.reader.load_scan','plugin_tools.writer.save_scan'],_requested_callable_names('Use plugin_tools.reader.load_scan then plugin_tools.writer.save_scan.'))
 def test_no_invented_dict_keys_or_list_zero(self):
  for annotation in ('dict','list'):
   symbol={'name':'fetch_payload','params':[],'outputs':[{'name':'result','annotation':annotation}]}
   self.assertIsNone(_find_adapter_source_for_param({'name':'mesh'},[symbol],'Use fetch_payload then publish_mesh',set())[2])
 def test_explicit_extraction_preserves_user_index(self):
  symbol={'name':'fetch_payload','params':[],'outputs':[{'name':'result','annotation':'list'}]}
  adapter=_find_adapter_source_for_param({'name':'mesh'},[symbol],'Use fetch_payload()[3] as mesh.',set())[2]
  self.assertEqual(3,adapter['_planner_literal_values']['index'])
 def test_merely_mentioning_two_ports_does_not_connect_them(self):
  steps=[{'symbol':{'outputs':[{'name':'vertices','annotation':'list'}]}},{'symbol':{'params':[{'name':'weights','annotation':'dict'}]}}]
  self.assertEqual([],_infer_data_links(steps,'Review vertices and weights'))
 def test_unseen_source_functions_compose_without_environment_recipes(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);pkg=root/'plugin_tools';pkg.mkdir();(pkg/'__init__.py').write_text('',encoding='utf-8')
   (pkg/'reader.py').write_text('def load_scan() -> ScanPacket:\n    return decoded\n',encoding='utf-8')
   (pkg/'writer.py').write_text('def save_scan(scan: ScanPacket) -> Receipt:\n    return receipt\n',encoding='utf-8')
   plan=resolve_workflow_intent('Build a pipeline using plugin_tools.reader.load_scan then plugin_tools.writer.save_scan.',[str(root)])
   self.assertTrue(plan['success'],plan)
   self.assertEqual(['load_scan','save_scan'],[s['symbol']['name'] for s in plan['steps']])
   self.assertTrue(any(link['to_input']=='scan' for link in plan['data_links']))
 def test_same_named_functions_are_resolved_by_module(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);pkg=root/'plugin_tools';pkg.mkdir();(pkg/'__init__.py').write_text('',encoding='utf-8')
   for module in ('writer','logger'):(pkg/(module+'.py')).write_text('def emit_record():\n    return True\n',encoding='utf-8')
   plan=resolve_workflow_intent('Build a pipeline using plugin_tools.writer.emit_record.',[str(root)])
   self.assertTrue(plan['success'],plan);self.assertEqual(1,len(plan['steps']));self.assertEqual('writer.py',Path(plan['steps'][0]['symbol']['file_path']).name)
   ambiguous=resolve_workflow_intent('Build a pipeline using emit_record.',[str(root)])
   self.assertFalse(ambiguous['success']);self.assertTrue(any('Ambiguous' in x for x in ambiguous['diagnostics']))
 def test_package_scopes_choose_terminal_and_add_verified_prerequisite(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);rig=root/'maya_tools'/'Rigging';mocap=rig/'mocap';mocap.mkdir(parents=True)
   for directory in (root/'maya_tools',rig,mocap):(directory/'__init__.py').write_text('',encoding='utf-8')
   (mocap/'setup_hik.py').write_text(
    "def create_rig_mapping(root_joint='origin'):\n"
    "    body_joint_map = {}\n"
    "    face_joint_map = {}\n"
    "    return body_joint_map, face_joint_map\n",encoding='utf-8')
   (rig/'create_rig.py').write_text(
    "def create_full_rig(body_joint_map=None, face_joint_map=None):\n"
    "    return True\n\n"
    "def create_rig_from_mapping(body_joint_map, face_joint_map):\n"
    "    return create_full_rig(body_joint_map, face_joint_map)\n\n"
    "def hik_map_to_rig_args(body_joint_map, face_joint_map):\n"
    "    return {'body': body_joint_map, 'face': face_joint_map}\n",encoding='utf-8')
   plan=resolve_workflow_intent(
    'Create a pipeline that builds our rig using @Maya.create_rig functions and @maya_tools/Rigging.mocap.setup_hik functions.',
    [str(root)])
   self.assertTrue(plan['success'],plan)
   self.assertEqual(['create_rig_mapping','create_rig_from_mapping'],[s['symbol']['name'] for s in plan['steps']])
   self.assertEqual({'body_joint_map','face_joint_map'},{link['to_input'] for link in plan['data_links']})
 def test_exact_at_callable_references_override_ambiguous_short_names(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);rig=root/'maya_tools'/'Rigging';mocap=rig/'mocap';mocap.mkdir(parents=True)
   for directory in (root/'maya_tools',rig,mocap):(directory/'__init__.py').write_text('',encoding='utf-8')
   (mocap/'setup_hik.py').write_text(
    "def create_rig_mapping(root_joint='origin'):\n"
    "    body_joint_map = {}\n"
    "    face_joint_map = {}\n"
    "    return body_joint_map, face_joint_map\n",encoding='utf-8')
   (mocap/'hik_ui.py').write_text(
    "class HikUi:\n"
    "    def create_rig_mapping(self, refresh_details=True):\n"
    "        return True\n",encoding='utf-8')
   (rig/'create_rig.py').write_text(
    "def create_rig_from_mapping(body_joint_map, face_joint_map):\n"
    "    return True\n",encoding='utf-8')
   prompt=(
    '@maya_tools/Rigging.create_rig.create_rig_from_mapping, create the pipeline '
    'that uses this function and add the context of how it is used (typically using '
    '@maya_tools/Rigging.mocap.setup_hik.create_rig_mapping create_rig_mapping). '
    'Name this pipeline "test"'
   )
   plan=resolve_workflow_intent(prompt,[str(root)])
   self.assertTrue(plan['success'],plan)
   self.assertEqual(
    [
     'maya_tools.Rigging.mocap.setup_hik.create_rig_mapping',
     'maya_tools.Rigging.create_rig.create_rig_from_mapping',
    ],
    [step['symbol']['function_path'] for step in plan['steps']],
   )
 def test_exact_terminal_scope_preserves_observed_context_dependencies(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);pkg=root/'sample_tools';pkg.mkdir();(pkg/'__init__.py').write_text('',encoding='utf-8')
   (pkg/'prepare.py').write_text(
    "def prepare_bundle():\n"
    "    geometry = {}\n"
    "    metadata = {}\n"
    "    return geometry, metadata\n",encoding='utf-8')
   (pkg/'publish.py').write_text(
    "def publish_bundle(geometry, metadata):\n"
    "    return True\n",encoding='utf-8')
   (pkg/'project_ui.py').write_text(
    "from sample_tools.prepare import prepare_bundle\n"
    "from sample_tools.publish import publish_bundle\n\n"
    "def publish_current():\n"
    "    geometry, metadata = prepare_bundle()\n"
    "    return publish_bundle(geometry, metadata)\n",encoding='utf-8')
   wording=(
    'Compose a workflow around @sample_tools.publish.publish_bundle and include '
    'the way the project already uses it.'
   )
   plan=resolve_workflow_intent(wording,[str(root)])
   self.assertTrue(plan['success'],plan)
   self.assertEqual(
    ['sample_tools.prepare.prepare_bundle','sample_tools.publish.publish_bundle'],
    [step['symbol']['function_path'] for step in plan['steps']],
   )
   self.assertEqual(
    {'geometry','metadata'},
    {link['to_input'] for link in plan['data_links']},
   )
 def test_rough_short_names_use_dependency_flow_to_disambiguate_context(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);pkg=root/'maya_tools';pkg.mkdir();(pkg/'__init__.py').write_text('',encoding='utf-8')
   (pkg/'setup_hik.py').write_text(
    "def create_rig_mapping():\n"
    "    body_joint_map = {}\n"
    "    face_joint_map = {}\n"
    "    return body_joint_map, face_joint_map\n",encoding='utf-8')
   (pkg/'hik_ui.py').write_text(
    "class Ui:\n"
    "    def create_rig_mapping(self):\n"
    "        return True\n",encoding='utf-8')
   (pkg/'create_rig.py').write_text(
    "def create_rig_from_mapping(body_joint_map, face_joint_map):\n"
    "    return True\n",encoding='utf-8')
   (pkg/'setup_character.py').write_text(
    "def setup_hik_character(character_name, joint_map):\n"
    "    return True\n",encoding='utf-8')
   plan=resolve_workflow_intent(
    'Build a Maya pipeline using create_rig_mapping then create_rig_from_mapping',
    [str(root)],
   )
   self.assertTrue(plan['success'],plan)
   self.assertEqual(
    ['create_rig_mapping','create_rig_from_mapping'],
    [step['symbol']['name'] for step in plan['steps']],
   )
 def test_rough_module_context_hint_selects_one_terminal_then_dependencies(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);pkg=root/'maya_tools';pkg.mkdir();(pkg/'__init__.py').write_text('',encoding='utf-8')
   (pkg/'setup_hik.py').write_text(
    "def create_rig_mapping():\n"
    "    body_joint_map = {}\n"
    "    face_joint_map = {}\n"
    "    return body_joint_map, face_joint_map\n",encoding='utf-8')
   (pkg/'create_rig.py').write_text(
    "def create_rig_from_mapping(body_joint_map, face_joint_map):\n"
    "    return True\n",encoding='utf-8')
   (pkg/'unrelated.py').write_text(
    "def preview_joint_mapping():\n"
    "    return True\n",encoding='utf-8')
   (pkg/'setup_character.py').write_text(
    "def setup_hik_character(character_name, joint_map):\n"
    "    return True\n",encoding='utf-8')
   plan=resolve_workflow_intent(
    'Make a rig from the joint mapping; use the normal setup_hik context',
    [str(root)],
   )
   self.assertTrue(plan['success'],plan)
   self.assertEqual(
    ['create_rig_mapping','create_rig_from_mapping'],
    [step['symbol']['name'] for step in plan['steps']],
   )
