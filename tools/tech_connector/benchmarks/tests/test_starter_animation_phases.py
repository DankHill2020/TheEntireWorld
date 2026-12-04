import unittest
from tech_connector.game_engine.assets.locomotion_service import locomotion_preset, validate_locomotion_controller, compile_locomotion_payload
from tech_connector.game_engine.assets.starter_character_service import (
    _author_starter_locomotion_clips,
    _capsule_distance,
    _prepare_capsules,
    _prepared_capsule_distance,
)
from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument
from tech_connector.game_engine.runtime.tc_player_build_service import _graph_arguments

class StarterAnimationPhaseTests(unittest.TestCase):
    def test_prepared_capsule_distance_preserves_geometry_field(self):
        primitive = ((0.1, 0.2, -0.3), (0.7, 1.1, 0.4), (0.2, 0.3, 0.4), "joint")
        prepared = _prepare_capsules((primitive,))[0]
        for point in ((0.0, 0.0, 0.0), (0.4, 0.6, 0.1), (1.2, -0.2, 0.7)):
            expected = _capsule_distance(point, primitive[0], primitive[1], primitive[2])
            self.assertAlmostEqual(expected, _prepared_capsule_distance(point, prepared), places=12)

    def test_airborne_clip_is_authored_loop_with_matching_endpoints(self):
        doc=FederatedSceneDocument()
        from tech_connector.game_engine.authoring.tc_rig_template_service import expanded_tc_rig_template_joints
        doc.rig_graph.nodes.update({"tc_starter::"+row["id"]:{"kind":"joint"} for row in expanded_tc_rig_template_joints()})
        _author_starter_locomotion_clips(doc)
        clips=doc.rig_graph.animation
        self.assertIn('tc_jump_loop',clips)
        self.assertTrue(clips['tc_jump_loop']['loop'])
        self.assertFalse(clips['tc_jump']['loop'])
        self.assertFalse(clips['tc_jump_start']['loop'])
        self.assertLessEqual((clips['tc_jump_start']['end_frame']-clips['tc_jump_start']['start_frame'])/24,0.13)
        self.assertTrue(clips['tc_fall']['loop'])
        self.assertNotEqual(clips['tc_jump_loop'],clips['tc_jump'])
        curves=clips['tc_jump_loop']['layers']['BaseAnimation']['curves']
        self.assertTrue(curves)
        for curve in curves.values():
            self.assertEqual(curve['keys'][0]['value'],curve['keys'][-1]['value'])

    def test_preset_supports_walking_off_ledge_and_landing(self):
        preset=locomotion_preset()
        self.assertEqual([],validate_locomotion_controller(preset))
        edges={(x['from'],x['to']) for x in preset['state_machine']['transitions']}
        self.assertTrue({('idle','fall'),('walk_run','fall'),('airborne','fall'),('fall','land')}<=edges)
        compile_locomotion_payload(preset,platform='windows',quality='high')

    def test_unbound_fall_cannot_cook(self):
        preset=locomotion_preset();del preset['animation_slots']['fall']
        with self.assertRaisesRegex(ValueError,'unassigned animation slot'):
            compile_locomotion_payload(preset,platform='windows',quality='high')

    def test_unknown_blend_space_cannot_cook(self):
        preset=locomotion_preset();preset['blend_spaces']=[]
        self.assertIn('missing_blend_space',{i.code for i in validate_locomotion_controller(preset)})

    def test_optional_graph_ports_preserve_legacy_arguments(self):
        legacy=_graph_arguments('animation.locomotion',{'inputs':{'jump':{'literal':'legacy_jump'}}})
        self.assertEqual(20,len(legacy))
        modern=_graph_arguments('animation.locomotion',{'inputs':{'jump':{'literal':'air'},'fall':{'literal':'fall'}}})
        self.assertEqual(['air','fall'],modern[20:])

class StarterAnimationProjectTests(unittest.TestCase):
    def test_public_project_saved_clips_and_runtime_bindings(self):
        import tempfile, json
        from pathlib import Path
        from tech_connector.game_engine.assets import TCEditorAPI
        from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene
        from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
        with tempfile.TemporaryDirectory(prefix='tc_animation_baseline_') as directory:
            api=TCEditorAPI(directory)
            receipt=api.create_game_project_from_template(template_id='third_person',project_name='AnimationBaseline')
            self.assertTrue(receipt['ready_to_play'])
            scene=api.database.asset(receipt['level_asset_id']).source_path
            document,_=load_federated_scene(scene)
            controller=json.loads(api.database.asset(receipt['locomotion_controller_asset_id']).source_path.read_text())['properties']
            self.assertTrue(set(controller['animation_slots'].values()) <= set(document.rig_graph.animation))
            self.assertEqual(7.4, controller['movement']['sprint_speed'])
            self.assertEqual('tc_sprint', controller['animation_slots']['sprint_forward'])
            self.assertEqual('tc_melee', controller['animation_slots']['melee'])
            runtime=document.metadata['runtime_world']
            self.assertEqual('john', runtime['default_character_id'])
            self.assertTrue(document.metadata['default_character']['ready_for_runtime'])
            self.assertEqual(241, document.metadata['default_character']['joint_count'])
            motion_library=document.metadata['default_character']['motion_library']
            self.assertEqual('tech_connector.pose_cache.v1', motion_library['pose_cache_storage']['schema'])
            self.assertEqual('materialize_selected_clips_only', motion_library['pose_cache_storage']['runtime_policy'])
            self.assertIn('CC0-1.0', motion_library['license'])
            self.assertIn('CC BY 3.0', motion_library['license'])
            self.assertIn('kinemiq.app/sources', motion_library['source_url'])
            credited_roles={role for row in motion_library['attributions'] for role in row['roles']}
            self.assertTrue({'idle','walk','run','sprint','crouch_idle','crouch_walk',
                             'crawl_idle','crawl','jump_start','jump_loop','land','melee'} <= credited_roles)
            motion_sources={row['source_url'] for row in document.metadata['default_character']['motion_library']['sources']}
            self.assertTrue(any('quaternius.com' in value for value in motion_sources))
            self.assertTrue(any('accad.osu.edu' in value for value in motion_sources))
            player=next(row for row in runtime['entities'] if row['name']=='Player')
            self.assertEqual('john', player['render']['presentation_variant'])
            self.assertEqual('john::Armature::combined', player['render']['skin_binding'])
            self.assertTrue(player['collider']['world_up'])
            self.assertIn('john::Armature::combined', document.rig_graph.skins)
            self.assertTrue(any('surface_' in skin for skin in document.rig_graph.skins))
            self.assertTrue(all(
                curve['node_id'].startswith('john::native_fbx::Armature::')
                for take in document.rig_graph.animation.values()
                for layer in take['layers'].values()
                for curve in layer['curves'].values()
            ))
            self.assertEqual({'CTRL','SHIFT','F'}, {runtime['input_bindings'][key] for key in ('walk','sprint','melee')})
            motion_clips={row['clip_id'] for row in runtime['motion_database']['frames']}
            self.assertTrue({'tc_walk','tc_run','tc_sprint','tc_crouch_walk','tc_crawl_walk',
                             'tc_jump_start','tc_jump_loop','tc_land'} <= motion_clips)
            args=next(row['arguments'] for row in document.metadata['runtime_world']['tick'] if row['operation']=='animation.locomotion')
            self.assertEqual('tc_jump_loop',args[11])
            self.assertEqual(['tc_jump_start','tc_fall'],args[20:22])
            self.assertEqual(['tc_sprint',6.25,'tc_melee'],args[29:32])
            self.assertEqual(0.22,args[15])
            build=compile_tcscene_for_runtime(scene,Path(directory)/'Build/main.tcruntime')
            self.assertTrue(build.runtime_manifest.is_file())
            manifest=build.runtime_manifest.read_text(encoding='utf-8')
            self.assertIn('INPUTBIND\tsprint\t16',manifest)
            self.assertIn('INPUTBIND\twalk\t17',manifest)
            self.assertIn('INPUTBIND\tmelee\t70',manifest)
            self.assertIn('ROLE\tPlayer\tplayer',manifest)
            self.assertIn('ROLE\tKillVolume\treset_volume',manifest)
            self.assertIn('MOTIONFRAME\ttc_sprint\t',manifest)
            self.assertIn('SKELETON\tjohn.skeleton\t241',manifest)
            self.assertIn('SKIN\tjohn::Armature::combined\tjohn::combined\tjohn.skeleton\t',manifest)
            self.assertIn('ANIMPOSE\ttc_walk\t',manifest)
            self.assertIn('ANIMPOSE\ttc_crawl_walk\t',manifest)

if __name__=='__main__':unittest.main()
