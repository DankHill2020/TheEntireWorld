"""Behavioral checks for custom FBX-to-Maya-control prompt routing."""

import unittest
from unittest.mock import patch

from tech_connector.game_engine.integration import dcc_operation_service as operations
from tech_connector.game_engine.integration.dcc_execution_service import RequestContext, build_dcc_execution_request
from tech_connector.game_engine.integration.dcc_operation_service import build_dcc_operation_params
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route


BASE = (
    "Retarget animation FBX C:/clips/walk.fbx onto Maya control rig "
    "C:/rig/hero.ma using target HIK FBX C:/rig/hero_mocap.fbx and "
    "sister source HIK FBX C:/clips/walk_mocap.fbx, then bake controls and "
)


class MayaControlPromptVariantsTest(unittest.TestCase):
    def test_save_as_output_scene_is_bound(self):
        decision = classify_prompt_route(BASE + "save as C:/out/hero_walk.ma")
        self.assertEqual(decision.route, "dcc_execute")
        self.assertEqual(decision.target_identifier, "animation.fbx_to_control_rig")
        self.assertEqual(decision.keyword_args["output_scene"], "C:/out/hero_walk.ma")
        self.assertFalse(decision.missing_info)
        self.assertTrue(decision.requires_confirmation)

    def test_short_save_output_scene_is_bound(self):
        decision = classify_prompt_route(BASE + "save C:/out/hero_walk.ma")
        self.assertEqual(decision.keyword_args["output_scene"], "C:/out/hero_walk.ma")
        self.assertFalse(decision.missing_info)

    def test_reversed_and_verb_bound_roles_are_resolved(self):
        prompt = (
            "Import C:/clips/walk.fbx onto C:/rig/hero.ma using "
            "C:/rig/hero_mocap.fbx as target HIK skeleton and "
            "C:/clips/walk_mocap.fbx as sister source HIK; "
            "bake onto Maya controls and save C:/out/hero_walk.ma"
        )
        decision = classify_prompt_route(prompt)
        self.assertEqual(decision.route, "dcc_execute")
        self.assertEqual(decision.target_identifier, "animation.fbx_to_control_rig")
        self.assertEqual(decision.keyword_args, {
            "animation_fbx": "C:/clips/walk.fbx",
            "rig_scene": "C:/rig/hero.ma",
            "target_hik_fbx": "C:/rig/hero_mocap.fbx",
            "source_hik_fbx": "C:/clips/walk_mocap.fbx",
            "output_scene": "C:/out/hero_walk.ma",
        })
        self.assertFalse(decision.missing_info)
        self.assertFalse(decision.can_execute_directly)

    def test_ambiguous_target_role_stays_missing(self):
        prompt = (
            "Retarget animation FBX C:/clips/walk.fbx onto Maya control rig "
            "C:/rig/hero.ma using C:/rig/a.fbx as target HIK and "
            "C:/rig/b.fbx as target HIK; bake and save C:/out/hero_walk.ma"
        )
        decision = classify_prompt_route(prompt)
        self.assertNotIn("target_hik_fbx", decision.keyword_args)
        self.assertIn("target_hik_fbx", decision.missing_info)

    def test_conflicting_file_roles_block_dispatch_in_either_word_order(self):
        for key, original, other in (
            ("target_hik_fbx", "target HIK FBX C:/rig/hero_mocap.fbx", "C:/rig/b.fbx as target HIK"),
            ("source_hik_fbx", "sister source HIK FBX C:/clips/walk_mocap.fbx", "C:/rig/b.fbx as source HIK"),
        ):
            for pair in ((original, other), (other, original)):
                with self.subTest(key=key, pair=pair):
                    prompt = BASE.replace(original, " and ".join(pair)) + "save C:/out/walk.ma"
                    decision = classify_prompt_route(prompt)
                    self.assertEqual(decision.missing_info, [key])
                    self.assertNotIn(key, decision.keyword_args)
                    self.assertFalse(decision.can_execute_directly)
                    request = build_dcc_execution_request(decision.to_dict(), RequestContext(text=prompt))
                    self.assertIn(key, request.missing_slots)
                    self.assertNotIn(key, request.keyword_args)
                    self.assertEqual(request.keyword_args["output_scene"], "C:/out/walk.ma")

    def test_repeated_identical_path_in_both_orders_is_unambiguous(self):
        prompt = BASE.replace("and sister", 'and "C:/rig/hero_mocap.fbx" as target HIK and sister')
        decision = classify_prompt_route(prompt + "save C:/out/walk.mb")
        self.assertFalse(decision.missing_info)
        self.assertEqual(decision.keyword_args["target_hik_fbx"], "C:/rig/hero_mocap.fbx")
        self.assertTrue(decision.requires_confirmation)

    def test_explicit_arguments_cannot_mask_conflicting_prose(self):
        prompt = BASE + 'save C:/out/walk.ma {"target_hik_fbx": "C:/rig/other.fbx"}'
        params = build_dcc_operation_params("maya", "animation.fbx_to_control_rig", prompt)
        self.assertNotIn("target_hik_fbx", params)
        self.assertEqual(params["rig_scene"], "C:/rig/hero.ma")

    def test_additional_repeated_or_reordered_actions_keep_their_stages(self):
        lead = BASE.partition(", then")[0]
        for tail in (
            "bake controls and save C:/out/walk.ma, then verify the pose",
            "save C:/out/walk.ma, then bake controls",
            "bake controls, then bake controls and save C:/out/walk.ma",
            "bake controls and save C:/out/walk.ma and rename the rig",
        ):
            with self.subTest(tail=tail):
                prompt = lead + ", then " + tail
                self.assertGreater(len(operations.dcc_request_stages(prompt, host="maya")), 1)
                self.assertIsNone(operations.dcc_prompt_to_operation(
                    "maya", prompt, problem_formulation={"action_mode": "execute"}
                ))

    def test_one_registry_snapshot_covers_split_selection_and_validation(self):
        with patch.object(operations, "dcc_operation_registry", wraps=operations.dcc_operation_registry) as registry:
            key = operations.dcc_prompt_to_operation(
                "maya", BASE + "save C:/out/walk.ma", problem_formulation={"action_mode": "execute"}
            )
        self.assertEqual(key, "animation.fbx_to_control_rig")
        registry.assert_called_once_with("maya")

    def test_changed_tool_wording_invalidates_protected_phrases(self):
        label = "Gather and Rotate"
        registry = {"test": operations.DccOperation("test", label, "test")}
        with patch.object(operations, "dcc_operation_registry", return_value=registry):
            self.assertEqual(operations.dcc_request_stages(label, host="maya"), [label])
            registry["test"] = operations.DccOperation("test", "Collect", "test")
            self.assertEqual(operations.dcc_request_stages(label, host="maya"), ["Gather", "Rotate"])

    def test_quoted_paths_with_spaces(self):
        prompt = (
            'Import "C:/My Clips/walk.fbx" onto "C:/My Rig/hero.ma" using '
            '"C:/My Rig/hero mocap.fbx" as target HIK and '
            '"C:/My Clips/walk mocap.fbx" as sister source HIK; '
            'bake onto Maya controls and save as "C:/My Output/hero walk.ma"'
        )
        decision = classify_prompt_route(prompt)
        self.assertEqual(decision.keyword_args["animation_fbx"], "C:/My Clips/walk.fbx")
        self.assertEqual(decision.keyword_args["rig_scene"], "C:/My Rig/hero.ma")
        self.assertEqual(decision.keyword_args["target_hik_fbx"], "C:/My Rig/hero mocap.fbx")
        self.assertEqual(decision.keyword_args["source_hik_fbx"], "C:/My Clips/walk mocap.fbx")
        self.assertEqual(decision.keyword_args["output_scene"], "C:/My Output/hero walk.ma")
        self.assertFalse(decision.missing_info)

    def test_no_output_path_stays_missing(self):
        decision = classify_prompt_route(BASE + "save the result")
        self.assertNotIn("output_scene", decision.keyword_args)
        self.assertIn("output_scene", decision.missing_info)

    def test_read_only_question_does_not_execute(self):
        decision = classify_prompt_route(
            "How would I retarget animation FBX to a Maya control rig?"
        )
        self.assertNotEqual(decision.route, "dcc_execute")

    def test_cross_host_request_does_not_collapse_to_maya_operation(self):
        decision = classify_prompt_route(
            BASE + "save C:/out/hero_walk.ma, then export to Unreal"
        )
        self.assertNotEqual(decision.route, "dcc_execute")

    def test_engine_export_keeps_all_file_roles(self):
        prompt = (
            "Import C:/clips/walk.fbx onto C:/rig/hero.ma using "
            "C:/rig/hero_mocap.fbx as target HIK skeleton and "
            "C:/clips/walk_mocap.fbx as sister source HIK; "
            "bake onto Maya controls, save C:/out/hero_walk.ma, "
            "and export baked skeleton FBX C:/out/hero_walk.fbx for Unreal"
        )
        params = build_dcc_operation_params("maya", "animation.fbx_to_engine", prompt)
        self.assertEqual(params, {
            "animation_fbx": "C:/clips/walk.fbx",
            "rig_scene": "C:/rig/hero.ma",
            "target_hik_fbx": "C:/rig/hero_mocap.fbx",
            "source_hik_fbx": "C:/clips/walk_mocap.fbx",
            "output_scene": "C:/out/hero_walk.ma",
            "output_fbx": "C:/out/hero_walk.fbx",
        })


if __name__ == "__main__":
    unittest.main()
