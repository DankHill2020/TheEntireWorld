"""Prompt pipelines honor named project functions and explicit rig edits."""

import unittest

from tech_connector.services.action_planner_service import plan_prompt_to_action_graph


class PipelineExplicitProjectCallableTests(unittest.TestCase):
    def test_named_blender_export_uses_project_function(self) -> None:
        graph = plan_prompt_to_action_graph(
            "Build a pipeline using blender_tools.io.export_fbx to export the "
            "selected static prop from Blender as FBX to C:/tmp/prop.fbx, "
            "then import into Unreal at /Game/Test/Prop and verify registry readback.",
            [r"C:\depot\tools"],
        )
        stages = graph.get("stages") or []
        self.assertTrue(graph.get("success"), graph.get("gaps"))
        self.assertEqual(stages[0].get("callable"), "blender_tools.io.export_fbx")

    def test_editable_controls_after_blender_import_are_not_dropped(self) -> None:
        graph = plan_prompt_to_action_graph(
            "Build a pipeline to import C:/tmp/character.fbx into Maya, export its "
            "skeleton and skinned meshes as FBX to C:/tmp/clean.fbx, import that "
            "FBX into Blender, and build editable controls on the imported armature.",
            [r"C:\depot\tools"],
        )
        operations = [stage.get("operation") for stage in graph.get("stages") or []]
        self.assertTrue(graph.get("success"), graph.get("gaps"))
        self.assertIn("io.clean_imported_skeletal_fbx", operations)
        self.assertIn("rigging.build_control_rig_from_import", operations)


if __name__ == "__main__":
    unittest.main()
