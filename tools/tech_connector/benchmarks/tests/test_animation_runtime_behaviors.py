"""Behavior checks for animation editor evaluation and scripting-runtime IK."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from copy import deepcopy
from PySide6.QtWidgets import QApplication
from tech_connector.game_engine.assets.animation_asset_service import evaluate_animation_controller, evaluate_blend_space, _unity_transition
from tech_connector.game_engine.assets.motion_matching_service import select_motion_frame
from tech_connector.game_engine.runtime.tc_procedural_animation_service import GroundIKSettings, ProceduralAnimationRuntime
from tech_connector.ui.game_engine.asset_specialized_editors import AnimationControllerDebuggerWidget


def controller():
    return {"parameters":{"jump":{"type":"trigger","default":False}},"layers":[{"id":"base","state_machine":{"entry_state":"idle","states":[{"id":"idle"},{"id":"jump"}],"transitions":[{"id":"takeoff","from":"idle","to":"jump","conditions":[{"parameter":"jump","operator":"triggered"}],"exit_time":1.2}]}}]}


class AnimationRuntimeBehaviors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_blend_brackets_sparse_speed_samples(self):
        values={"dimensions":1,"samples":[{"id":str(x),"position":[x]} for x in [0,1,10]]}
        self.assertEqual({"1":5/9,"10":4/9},evaluate_blend_space(values,x=5))

    def test_blend_clamps_outside_authored_range(self):
        values={"dimensions":1,"samples":[{"id":"walk","position":[2]},{"id":"run","position":[5]}]}
        self.assertEqual({"walk":1},evaluate_blend_space(values,x=-10))
        self.assertEqual({"run":1},evaluate_blend_space(values,x=10))

    def test_blend_repeated_clip_aggregates_weights(self):
        values={"dimensions":1,"samples":[{"clip_asset_id":"same","position":[0]},{"clip_asset_id":"same","position":[1]}]}
        self.assertEqual({"same":1},evaluate_blend_space(values,x=.4))

    def test_trigger_consumed_only_when_transition_commits(self):
        values=controller();before=deepcopy(values)
        blocked=evaluate_animation_controller(values,parameter_values={"jump":True},normalized_time=.5)
        self.assertFalse(blocked["transitioned"]);self.assertTrue(blocked["parameters"]["jump"])
        result=evaluate_animation_controller(values,parameter_values={"jump":True},normalized_time=1.3)
        self.assertTrue(result["transitioned"]);self.assertFalse(result["parameters"]["jump"])
        self.assertEqual(["jump"],result["consumed_triggers"]);self.assertEqual(before,values)

    def test_unity_regular_transition_preserves_source(self):
        self.assertEqual("idle",_unity_transition({"from":"idle","to":"run"},0)["from"])
        self.assertEqual("any",_unity_transition({"from":"idle","to":"run","any_state":True},0)["from"])

    def test_debugger_reaches_exit_after_one_cycle_and_clears_trigger(self):
        widget=AnimationControllerDebuggerWidget();widget.load_settings(controller())
        try:
            widget.parameters.item(0,1).setText("true")
            for _ in range(14):widget._tick()
            self.assertEqual("jump",widget.preview_state()["state"])
            self.assertEqual("false",widget.parameters.item(0,1).text())
        finally:widget.timer.stop();widget.close();widget.deleteLater();self.app.processEvents()

    def library(self):
        return {"clips":{"walk":{"frames":30,"fps":30,"loop":True,"pose_features":[{"frame":i,"pelvis_height":1,"joints":{}} for i in range(30)]}}}

    def test_motion_continuity_uses_elapsed_time(self):
        result=select_motion_frame(self.library(),stance="stand",desired_velocity=(0,2.2),current_clip="walk",current_frame=2,elapsed_seconds=.2)
        self.assertEqual(8,result.frame)

    def test_motion_continuity_wraps_and_zero_time_holds(self):
        for elapsed,expected in [(.2,4),(0,28)]:
            self.assertEqual(expected,select_motion_frame(self.library(),stance="stand",desired_velocity=(0,2.2),current_clip="walk",current_frame=28,elapsed_seconds=elapsed).frame)

    def test_motion_rejects_nonfinite_query(self):
        with self.assertRaises(ValueError):select_motion_frame(self.library(),stance="stand",desired_velocity=(float("nan"),0))
        with self.assertRaises(ValueError):select_motion_frame(self.library(),stance="stand",desired_velocity=(0,0),elapsed_seconds=-1)

    def ik(self):
        return ProceduralAnimationRuntime(),{"left":GroundIKSettings("hip","knee","foot")},{"hip":(0,1.6,0),"knee":(.2,.8,.1),"foot":(0,.1,0)}

    def test_zero_ik_weight_preserves_exact_authored_pose(self):
        runtime,settings,bones=self.ik()
        def forbidden(*args):raise AssertionError("Disabled IK must not query ground")
        result=runtime.step_ground_ik(settings,bones,forbidden,delta_time=.016,weight=0)
        self.assertEqual(bones["knee"],result.limbs["left"].joint_position)
        self.assertEqual(bones["foot"],result.limbs["left"].end_position)
        self.assertEqual(0,result.pelvis_offset)

    def test_airborne_releases_anchor_and_landing_replants_at_new_location(self):
        runtime,settings,bones=self.ik()
        def ground(origin,*args):return {"hit":True,"point":(origin[0],0,origin[2]),"normal":(0,1,0)}
        runtime.step_ground_ik(settings,bones,ground,delta_time=.1,foot_contacts={"left":True})
        self.assertIn("left",runtime._plant_targets)
        airborne=runtime.step_ground_ik(settings,bones,ground,delta_time=.1,is_grounded=False)
        self.assertEqual({},runtime._plant_targets);self.assertFalse(airborne.limbs["left"].planted)
        moved={key:(value[0]+3,value[1],value[2]) for key,value in bones.items()}
        landed=runtime.step_ground_ik(settings,moved,ground,delta_time=.1,foot_contacts={"left":True})
        self.assertTrue(landed.limbs["left"].planted);self.assertAlmostEqual(3,runtime._plant_targets["left"][0])
