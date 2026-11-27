"""Contact and loop checks grounded in the starter skeleton's actual proportions."""
import math
import unittest
from tech_connector.game_engine.assets.starter_character_service import _author_starter_locomotion_clips,_refine_starter_grounded_motion
from tech_connector.game_engine.authoring.tc_rig_template_service import expanded_tc_rig_template_joints
from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument

class StarterContactMotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows={row['id']:row for row in expanded_tc_rig_template_joints()}
        cls.document=FederatedSceneDocument()
        cls.document.rig_graph.nodes.update({'tc_starter::'+name:{'kind':'joint'} for name in cls.rows})
        _author_starter_locomotion_clips(cls.document)
        _refine_starter_grounded_motion(cls.document)
        cls.clips=cls.document.rig_graph.animation

    def value(self,take,bone,attribute,frame):
        curve=take['layers']['BaseAnimation']['curves']['tc_starter::'+bone+'.'+attribute]
        return next(key['value'] for key in curve['keys'] if key['frame']==frame)

    def ankle(self,take,side,frame):
        a=math.radians(self.value(take,'tc_'+side+'_thigh','rotateX',frame))
        b=math.radians(self.value(take,'tc_'+side+'_knee','rotateX',frame))
        first=[x*.01 for x in self.rows['tc_'+side+'_knee']['t']]
        second=[x*.01 for x in self.rows['tc_'+side+'_ankle']['t']]
        pelvis=self.value(take,'tc_hips','translateY',frame)+self.rows['tc_'+side+'_thigh']['t'][1]*.01
        y=pelvis+first[1]*math.cos(a)-first[2]*math.sin(a)+second[1]*math.cos(a+b)-second[2]*math.sin(a+b)
        z=first[1]*math.sin(a)+first[2]*math.cos(a)+second[1]*math.sin(a+b)+second[2]*math.cos(a+b)
        return y,z

    def test_running_elbows_do_not_retain_old_mid_cycle_droop(self):
        for name,take in self.clips.items():
            if name.startswith('tc_run'):
                for side,sign in [('l',-1),('r',1)]:
                    curve=take['layers']['BaseAnimation']['curves']['tc_starter::tc_'+side+'_forearm.rotateY']
                    self.assertTrue(all(key['value']==sign*75 for key in curve['keys']))

    def test_all_keys_and_events_within_authored_lengths(self):
        self.assertEqual(59,len(self.clips))
        for take in self.clips.values():
            self.assertGreater(take['end_frame'],take['start_frame'])
            for layer in take['layers'].values():
                for curve in layer.get('curves',{}).values():
                    self.assertTrue(all(take['start_frame']<=key['frame']<=take['end_frame'] for key in curve['keys']))
            self.assertTrue(all(take['start_frame']<=event['frame']<=take['end_frame'] for event in take.get('events',[])))

    def test_loop_endpoints_match(self):
        for name,take in self.clips.items():
            if not take['loop']:continue
            for layer in take['layers'].values():
                for curve in layer.get('curves',{}).values():
                    self.assertAlmostEqual(curve['keys'][0]['value'],curve['keys'][-1]['value'],places=6,msg=name+':'+curve['attribute'])

    def test_every_grounded_gait_plants_actual_unequal_length_leg(self):
        for name,take in self.clips.items():
            if not take.get('reference_speed'):continue
            count=take['end_frame']-1
            stance=take['contact_windows']['left'][1]
            distance=take['reference_speed']*count/take['frame_rate']*stance
            for index in range(count+1):
                for side,offset in [('l',0),('r',.5)]:
                    phase=(index/count+offset)%1
                    if phase>=stance:continue
                    y,z=self.ankle(take,side,index+1)
                    self.assertAlmostEqual(.07,y,places=6,msg=name)
                    self.assertAlmostEqual(distance*(.5-phase/stance),z,places=6,msg=name)

    def test_idle_breathing_and_landing_keep_both_ankles_planted(self):
        for name in ['tc_idle','tc_crouch_idle','tc_crawl_idle','tc_land']:
            take=self.clips[name]
            for frame in range(1,take['end_frame']+1):
                for side in ['l','r']:
                    y,z=self.ankle(take,side,frame)
                    self.assertAlmostEqual(.07,y,places=6,msg=name)
                    self.assertAlmostEqual(0,z,places=6,msg=name)

    def test_all_runs_have_directional_motion_and_speed_contract(self):
        names=['tc_run','tc_run_forward_right','tc_run_right','tc_run_backward_right','tc_run_backward','tc_run_backward_left','tc_run_left','tc_run_forward_left']
        for name in names:
            self.assertEqual(5.5 if name=='tc_run' else 3.5,self.clips[name]['reference_speed'])
            self.assertAlmostEqual(34/60 if name=='tc_run' else .8,(self.clips[name]['end_frame']-1)/self.clips[name]['frame_rate'])
            self.assertEqual(2,len(self.clips[name]['events']))

    def test_crouch_and_crawl_have_full_directional_cycles(self):
        directions={
            'forward_right':45,'right':90,'backward_right':135,'backward':180,
            'backward_left':-135,'left':-90,'forward_left':-45,
        }
        for family in ('crouch','crawl'):
            for suffix,direction in directions.items():
                take=self.clips[f'tc_{family}_{suffix}']
                self.assertEqual(direction,take['direction_degrees'])
                self.assertGreater(take['reference_speed'],0)
                self.assertEqual(2,len(take['events']))

    def test_sprint_has_reachable_plants_and_fast_cadence(self):
        sprint=self.clips['tc_sprint']
        self.assertEqual(7.4,sprint['reference_speed'])
        self.assertAlmostEqual(28/60,(sprint['end_frame']-1)/sprint['frame_rate'])
        self.assertEqual(2,len(sprint['events']))
