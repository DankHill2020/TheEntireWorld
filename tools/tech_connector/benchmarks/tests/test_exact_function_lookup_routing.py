"""Exact callable names in plain Find requests stay on project search."""

from __future__ import annotations

import unittest
from pathlib import Path

from reasoning_runtime.engine.request_context import RequestContext
from tech_connector.engine.request_engine import RequestEngine
from tech_connector.services.project_search_service import _requested_function_name


class ExactFunctionLookupRoutingTests(unittest.TestCase):
    """Recognize names without requiring the word function."""

    def test_find_symbol_with_host_context(self) -> None:
        self.assertEqual(
            _requested_function_name(
                "Find build_control_rig_from_import in Blender. Give path and signature."
            ),
            "build_control_rig_from_import",
        )
        self.assertEqual(
            _requested_function_name(
                "Find _op_retarget_bake in Blender's rigging host adapter."
            ),
            "_op_retarget_bake",
        )

    def test_descriptive_request_has_no_exact_name(self) -> None:
        self.assertEqual(
            _requested_function_name("Which function builds a Blender control rig?"),
            "",
        )

    def test_request_engine_answers_plain_named_lookup_without_model(self) -> None:
        root = Path(__file__).resolve().parents[3]
        prompt = (
            "Find transfer_fbx_animation_to_control_rig in Maya for baking "
            "imported animation onto controls. Give path and signature."
        )
        result = RequestEngine().process(RequestContext(
            text=prompt, project_roots=(str(root),), model="ollama:qwen2.5-coder:7b",
            index_state="ready",
        ))
        self.assertEqual(result.action, "answer")
        self.assertEqual(result.metadata.get("engine_path"), "exact_symbol_lookup")
        self.assertIn("maya_tools", result.text)
        self.assertIn("def transfer_fbx_animation_to_control_rig(", result.text)

    def test_host_hint_selects_same_named_callable(self) -> None:
        root = Path(__file__).resolve().parents[3]
        result = RequestEngine().process(RequestContext(
            text="Find inspect_character in MotionBuilder. Give path and signature.",
            project_roots=(str(root),), model="ollama:qwen2.5-coder:7b",
            index_state="ready",
        ))
        self.assertEqual(result.action, "answer")
        self.assertIn("motionbuilder_tools", result.text.lower())
        self.assertNotIn("unreal_tools", result.text.lower())

    def test_stale_index_uses_verified_project_search(self) -> None:
        root = Path(__file__).resolve().parents[3]
        result = RequestEngine().process(RequestContext(
            text=("Find build_control_rig_from_import in Blender for rebuilding "
                  "controls on imported skeleton and mesh. Give path and signature."),
            project_roots=(str(root),), model="ollama:qwen2.5-coder:7b",
            index_state="ready",
        ))
        self.assertEqual(result.action, "answer")
        self.assertIn("blender_tools", result.text.lower())
        self.assertIn("def build_control_rig_from_import(", result.text)

    def test_duplicate_index_rows_for_one_declaration_are_one_hit(self) -> None:
        root = Path(__file__).resolve().parents[3]
        result = RequestEngine().process(RequestContext(
            text=("Find the review_blender_unreal_prop_publish "
                  "function for the cross-package prop workflow. "
                  "Give its file path and signature."),
            project_roots=(str(root),), model="ollama:qwen2.5-coder:7b",
            index_state="ready",
        ))
        self.assertEqual(result.action, "answer")
        self.assertIn("def review_blender_unreal_prop_publish(", result.text)


if __name__ == "__main__":
    unittest.main()
