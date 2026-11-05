"""Natural pipeline prompts must preserve edits, routes, and named assets."""

import unittest

from tech_connector.services.prompt.pipeline_prompt_flow_service import resolve_pipeline_prompt_flow


class PipelineCrossDccPromptVariantsTests(unittest.TestCase):
    def _flow(self, prompt: str) -> dict:
        return resolve_pipeline_prompt_flow(prompt, [r"C:\depot\tools"])

    def test_bevel_before_first_host_name_is_a_stage(self) -> None:
        flow = self._flow(
            "Build a pipeline to bevel the selected Blender prop by 0.1 "
            "with three segments, export it to C:/tmp/beveled.fbx, import "
            "it into Maya, export to C:/tmp/from_maya.fbx, and import into "
            "Unreal at /Game/Test/Beveled."
        )
        graph = flow.get("action_graph") or {}
        stages = graph.get("stages") or []
        self.assertEqual((flow.get("route_decision") or {}).get("route"), "pipeline_graph")
        self.assertTrue(graph.get("success"), graph.get("gaps"))
        self.assertEqual(stages[0].get("operation"), "pipeline.process_meshes_for_transfer")
        self.assertEqual(stages[0].get("host"), "blender")
        self.assertEqual(stages[0].get("params", {}).get("bevel_width"), 0.1)
        self.assertEqual(stages[0].get("params", {}).get("bevel_segments"), 3)

    def test_explicit_maya_to_blender_rig_request_is_pipeline(self) -> None:
        flow = self._flow(
            "Build a pipeline to export the selected Maya character skeleton "
            "and skinned meshes to C:/tmp/character.fbx, import it into "
            "Blender, and build a control rig for the imported armature."
        )
        self.assertEqual((flow.get("route_decision") or {}).get("route"), "pipeline_graph")
        stages = (flow.get("action_graph") or {}).get("stages") or []
        self.assertTrue(any(stage.get("host") == "blender" for stage in stages))
        self.assertEqual(stages[0].get("operation"), "animation.export")
        self.assertNotIn("pipeline.create_rigged_proxy",
                         [stage.get("operation") for stage in stages])
        self.assertIn("rigging.build_control_rig_from_import",
                      [stage.get("operation") for stage in stages])

    def test_unreal_skeleton_suffix_is_bound_from_prompt(self) -> None:
        path = "/Game/Characters/Hero/Hero_Skeleton"
        flow = self._flow(
            "Build a pipeline to export the selected MotionBuilder take to "
            "C:/tmp/take.fbx, import its animation into Unreal using "
            f"{path}, then verify the imported asset."
        )
        graph = flow.get("action_graph") or {}
        self.assertTrue(graph.get("success"), graph.get("required_inputs"))
        imports = [stage for stage in graph.get("stages") or []
                   if stage.get("host") == "unreal" and "import_fbx" in str(stage.get("operation"))]
        self.assertEqual(len(imports), 1)
        self.assertEqual(imports[0].get("params", {}).get("skeleton_path"), path)


if __name__ == "__main__":
    unittest.main()
