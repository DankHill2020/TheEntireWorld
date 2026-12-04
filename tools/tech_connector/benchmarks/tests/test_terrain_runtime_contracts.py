"""Native terrain opt-in and saved starter contact contracts."""
import tempfile
import unittest
from pathlib import Path
from tech_connector.game_engine.runtime.tc_player_build_service import _graph_arguments,compile_tcscene_for_runtime
from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene
from tech_connector.game_engine.assets import TCEditorAPI

class TerrainArgumentTests(unittest.TestCase):
    def test_legacy_move_keeps_six_ports(self):
        self.assertEqual(6,len(_graph_arguments('character.move',{'inputs':{}})))

    def test_step_opt_in_defaults_are_explicit(self):
        args=_graph_arguments('character.move',{'inputs':{'step_height':{'literal':.2}}})
        self.assertEqual([.2,'0.25','45.0'],args[6:])

    def test_explicit_zero_disables_terrain_and_preserves_zero_limits(self):
        args=_graph_arguments('character.move',{'inputs':{name:{'literal':0} for name in ['step_height','ground_snap','maximum_slope']}})
        self.assertEqual([0,0,0],args[6:])

class SavedTerrainStarterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix='tc_terrain_contract_')
        cls.api=TCEditorAPI(cls.temp.name)
        result=cls.api.create_game_project_from_template(template_id='third_person',project_name='TerrainContract')
        cls.scene=cls.api.database.asset(result['level_asset_id']).source_path
        cls.document,_=load_federated_scene(cls.scene)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_public_project_enables_bounded_terrain_support(self):
        move=next(row for row in self.document.metadata['runtime_world']['tick'] if row['operation']=='character.move')
        self.assertEqual([.25,.3,45.0,'directional'],move['arguments'][6:])
        locomotion=next(row for row in self.document.metadata['runtime_world']['tick'] if row['operation']=='animation.locomotion')
        self.assertEqual(2.4,locomotion['arguments'][14])
        collider=next(row['collider'] for row in self.document.metadata['runtime_world']['entities'] if row['name']=='Player')
        self.assertEqual([0.0,.9,0.0],collider['center_offset'])

    def test_compiled_cycles_keep_contact_fraction_and_reference_speed(self):
        receipt=compile_tcscene_for_runtime(self.scene,Path(self.temp.name)/'Build/main.tcruntime')
        clips={row[1]:row for line in receipt.runtime_manifest.read_text(encoding='utf-8').splitlines() if (row:=line.split('\t'))[0]=='ANIMATION'}
        self.assertAlmostEqual(.54,float(clips['tc_walk'][10]))
        self.assertAlmostEqual(.28,float(clips['tc_run'][10]))
        self.assertAlmostEqual(1.356/1.333,float(clips['tc_walk'][8]))
        # The production John caches replace the procedural preview timings at
        # compile time with straight-travel UAL cycles sampled at 30 Hz.
        self.assertAlmostEqual(32/30,(float(clips['tc_walk'][5])-float(clips['tc_walk'][4]))/float(clips['tc_walk'][6]))
        self.assertAlmostEqual(22/30,(float(clips['tc_run'][5])-float(clips['tc_run'][4]))/float(clips['tc_run'][6]))

class GeneratedSoleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tech_connector.game_engine.assets.starter_character_service import generate_starter_mannequin_geometry
        cls.geometry=generate_starter_mannequin_geometry()

    def test_bottom_patch_has_no_shin_blending(self):
        for vertex,influences in zip(self.geometry.vertices,self.geometry.influences):
            if vertex[1]<.045:
                expected='tc_l_ankle' if vertex[0]>=0 else 'tc_r_ankle'
                self.assertEqual(((self.geometry.joint_ids.index(expected),1.0),),influences)

    def test_heel_and_forefoot_have_matching_rest_contact_heights(self):
        for sign in [-1,1]:
            foot=[v for v in self.geometry.vertices if v[0]*sign>0 and v[1]<.045]
            heel=[v[1] for v in foot if v[2]<.02]
            forefoot=[v[1] for v in foot if v[2]>.12]
            self.assertTrue(heel and forefoot)
            self.assertLess(abs(min(heel)-min(forefoot)),.003)
