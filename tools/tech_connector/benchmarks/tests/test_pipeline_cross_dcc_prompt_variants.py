"""Natural pipeline prompts must preserve edits, routes, and named assets."""

import unittest

from tech_connector.services.prompt.pipeline_prompt_flow_service import resolve_pipeline_prompt_flow
from tech_connector.scripts.run_official_cross_dcc_ui_flow import build_demo_prompt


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

    def test_host_route_preamble_does_not_hide_blender_processing(self) -> None:
        flow = self._flow(
            "Create a Maya to Blender to Unreal validation pipeline: in Maya "
            "build a simple rigged animated proxy and export FBX to C:/tmp/source.fbx; "
            "in Blender import it, clean mesh names, apply transforms, add a material "
            "slot and one LOD, then export FBX to C:/tmp/processed.fbx; in Unreal "
            "import it as skeletal content into /Game/Demo and validate the asset."
        )

        graph = flow.get("action_graph") or {}
        stages = graph.get("stages") or []
        self.assertTrue(flow.get("ok"), graph.get("capability_gaps"))
        self.assertIn(
            "pipeline.process_meshes_for_transfer",
            [stage.get("operation") for stage in stages],
        )

    def test_official_demo_prompt_uses_run_specific_artifacts(self) -> None:
        first = build_demo_prompt("run-one")
        second = build_demo_prompt("run-two")

        self.assertIn("tc_chain_blender_run_one.fbx", first)
        self.assertIn("/Game/AIStudio/Validation/Chain_run_one", first)
        self.assertNotEqual(first, second)

    def test_route_header_assigns_blender_prop_processing(self) -> None:
        flow = self._flow(
            "Create a Blender to Unreal workflow: bevel the selected prop, "
            "export FBX, import it into /Game/Props, then validate it."
        )
        graph = flow.get("action_graph") or {}
        self.assertTrue(graph.get("success"), graph.get("gaps"))
        self.assertEqual(
            [stage.get("host") for stage in graph.get("stages") or []],
            ["blender", "blender", "unreal", "unreal"],
        )
        self.assertIn(
            "pipeline.process_meshes_for_transfer",
            [stage.get("operation") for stage in graph.get("stages") or []],
        )

    def test_implicit_motionbuilder_animation_handoff_uses_typed_operations(self) -> None:
        flow = self._flow(
            "Create a MotionBuilder to Unreal animation pipeline using "
            "/Game/Characters/Hero/Hero_Skeleton and verify the imported take."
        )
        graph = flow.get("action_graph") or {}
        self.assertTrue(graph.get("success"), graph.get("gaps"))
        self.assertEqual(
            [stage.get("operation") for stage in graph.get("stages") or []],
            [
                "io.export_fbx",
                "asset.import_fbx_verified",
                "unreal_tools.asset_transfer_adapter.registry_readback",
            ],
        )

    def test_route_header_assigns_processing_to_capable_intermediate_host(self) -> None:
        flow = self._flow(
            "Build a Maya to Blender to Unreal validation pipeline with FBX "
            "transfer, applied transforms, one LOD, import, and validation."
        )
        graph = flow.get("action_graph") or {}
        self.assertTrue(graph.get("success"), graph.get("gaps"))
        processors = [
            stage for stage in graph.get("stages") or []
            if stage.get("operation") == "pipeline.process_meshes_for_transfer"
        ]
        self.assertEqual(len(processors), 1)
        self.assertEqual(processors[0].get("host"), "blender")
        self.assertEqual(processors[0].get("params", {}).get("lod_count"), 1)

    def test_houdini_procedural_bake_is_grounded_as_geometry_export(self) -> None:
        flow = self._flow(
            "Make a Houdini to Unreal pipeline that bakes the selected procedural "
            "mesh, exports FBX, imports into /Game/Environment, and validates collision."
        )
        graph = flow.get("action_graph") or {}
        self.assertFalse(graph.get("gaps"), graph.get("gaps"))
        self.assertTrue(graph.get("success") or graph.get("required_inputs"))
        self.assertEqual((graph.get("stages") or [])[0].get("operation"), "geometry.export")
        self.assertTrue(graph.get("required_inputs"))

    def test_substance_texture_set_has_verified_unreal_import(self) -> None:
        flow = self._flow(
            "Create a Substance Painter to Unreal workflow that exports the current "
            "texture set and imports the maps into /Game/Materials."
        )
        graph = flow.get("action_graph") or {}
        self.assertTrue(graph.get("success"), graph.get("gaps"))
        self.assertEqual(
            [stage.get("operation") for stage in graph.get("stages") or []],
            ["textures.export", "asset.import_textures_verified"],
        )
        self.assertEqual(
            (graph.get("stages") or [])[1].get("params", {}).get("destination_path"),
            "/Game/Materials",
        )

    def test_single_host_maya_publish_uses_source_and_artifact_validation(self) -> None:
        flow = self._flow(
            "Create a Maya rig publishing pipeline that validates naming, exports "
            "the selected skinned character, and verifies the FBX artifact."
        )
        graph = flow.get("action_graph") or {}
        self.assertTrue(graph.get("success"), graph.get("gaps"))
        self.assertEqual(
            [stage.get("operation") for stage in graph.get("stages") or []],
            [
                "rigging.validate_publish_source",
                "animation.export",
                "io.validate_export_artifact",
            ],
        )


if __name__ == "__main__":
    unittest.main()
