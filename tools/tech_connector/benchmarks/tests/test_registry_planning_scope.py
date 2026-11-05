"""Check local registry cleanup routing and static lookup ownership."""

from __future__ import annotations

import ast
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tech_connector.services.project_edit_workflow_runner_planning import (
    _assign_module_constant_owner,
    _is_file_scope_requirement,
    _is_local_code_cleanup_request,
    _is_local_registry_cleanup_request,
    _is_module_constant_requirement,
    _is_public_surface_requirement,
    _registry_lookup_owner,
)
from tech_connector.services.implementation_plan_quality_part_04 import (
    validate_generated_files_against_implementation_plan,
)
from tech_connector.services.project_edit_workflow_runner_attempt_finalize import (
    _repair_focused_python_contract_surface,
)
from tech_connector.services.project_edit_workflow_part_02 import (
    _repair_requested_python_contract_surface,
)
from tech_connector.services.project_edit_agent_part_03 import (
    _incomplete_generated_type_hints,
)


class RegistryPlanningScopeTests(unittest.TestCase):
    """Preserve direct owner resolution for registry cleanup prompts."""

    def test_cleanup_file_is_scope(self) -> None:
        self.assertTrue(_is_file_scope_requirement("Clean up connector/actions/registry.py"))
        self.assertFalse(_is_file_scope_requirement("Clean up the registry behavior"))

    def test_registry_entry_and_public_preservation_roles(self) -> None:
        self.assertTrue(_is_module_constant_requirement(
            "Remove unused imports and the duplicate blender.export_fbx registry entry"
        ))
        self.assertTrue(_is_module_constant_requirement(
            "ACTIONS must contain exactly two registered actions"
        ))
        self.assertTrue(_is_public_surface_requirement(
            "Keep export_fbx and resolve_action public"
        ))
        assignment = {"declaration_ids": ["D1_1", "D1_2"]}
        _assign_module_constant_owner(assignment)
        self.assertEqual(assignment["declaration_ids"], ["D1_MODULE"])
        mixed = {"declaration_ids": ["D1_1", "D2_1"]}
        _assign_module_constant_owner(mixed)
        self.assertEqual(mixed["declaration_ids"], ["D1_1", "D2_1"])

    def test_registry_keys_do_not_trigger_host_grounding(self) -> None:
        prompt = (
            "Clean up connector/actions/registry.py; remove the duplicate "
            "blender.export_fbx entry and keep resolve_action public."
        )
        self.assertTrue(_is_local_registry_cleanup_request(prompt))
        self.assertFalse(_is_local_registry_cleanup_request(
            "Clean up registry.py and call the existing Blender API"
        ))

    def test_asset_catalog_cleanup_is_self_contained(self) -> None:
        self.assertTrue(_is_local_code_cleanup_request(
            "Clean up connector/assets/catalog.py. It has two shadowing "
            "definitions of active_asset_names and unused imports."
        ))
        self.assertFalse(_is_local_code_cleanup_request(
            "Clean up connector/assets/catalog.py using the installed Maya API"
        ))

    def test_unique_registry_reader_owns_lookup_rules(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "registry.py"
            path.write_text(
                "ACTIONS = {}\n"
                "def export_fbx(path):\n    return path\n"
                "def resolve_action(name):\n    return ACTIONS.get(name)\n",
                encoding="utf-8",
            )
            rows = [
                {"owner": "export_fbx", "path": str(path), "declaration_id": "D1"},
                {"owner": "resolve_action", "path": str(path), "declaration_id": "D2"},
            ]
            self.assertEqual(
                _registry_lookup_owner("raise KeyError for unknown action names", rows),
                "D2",
            )
            self.assertEqual(
                _registry_lookup_owner("Do not mutate ACTIONS during lookup", rows),
                "D2",
            )
            self.assertEqual(_registry_lookup_owner("change exporter behavior", rows), "")

    def test_ambiguous_registry_readers_remain_unresolved(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "registry.py"
            path.write_text(
                "ACTIONS = {}\n"
                "def resolve_action(name):\n    return ACTIONS.get(name)\n"
                "def find_action(name):\n    return ACTIONS.get(name)\n",
                encoding="utf-8",
            )
            rows = [
                {"owner": "resolve_action", "path": str(path), "declaration_id": "D1"},
                {"owner": "find_action", "path": str(path), "declaration_id": "D2"},
            ]
            self.assertEqual(_registry_lookup_owner("lookup unknown action", rows), "")

    def test_module_registry_binding_is_available_to_callable(self) -> None:
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "registry.py")
            source = (
                "ACTIONS = {'a': lambda: 1}\n"
                "def resolve_action(name):\n    return ACTIONS.get(name)\n"
            )
            errors = validate_generated_files_against_implementation_plan(
                {}, [(path, "", source)]
            )
            self.assertFalse(any("callable roots" in error for error in errors), errors)
            bad = "def resolve_action(name):\n    return MISSING.get(name)\n"
            errors = validate_generated_files_against_implementation_plan(
                {}, [(path, "", bad)]
            )
            self.assertTrue(any("MISSING" in error for error in errors), errors)

    def test_focused_contract_repair_preserves_sibling_declarations(self) -> None:
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "registry.py")
            before = (
                "def export_fbx(path):\n    return path\n"
                "def resolve_action(name):\n    return ACTIONS.get(name)\n"
            )
            broad_repair = (
                "def export_fbx(path):\n    \"\"\"New docstring.\"\"\"\n    return path\n"
                "def resolve_action(name):\n    return ACTIONS[name]\n"
            )
            with patch(
                "tech_connector.services.project_edit_workflow_runner_attempt_finalize."
                "_deps._repair_requested_python_contract_surface",
                return_value=([(path, before, broad_repair)], ["changed"]),
            ):
                repaired, _notes = _repair_focused_python_contract_surface(
                    [(path, before, before)], path, "resolve_action", [], "repair"
                )
            self.assertIn("return ACTIONS[name]", repaired[0][2])
            self.assertNotIn("New docstring", repaired[0][2])

    def test_named_docstring_request_does_not_rewrite_sibling(self) -> None:
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "registry.py")
            source = (
                "def export_fbx(path):\n    return path\n"
                "def resolve_action(name):\n    return name\n"
            )
            repaired, _notes = _repair_requested_python_contract_surface(
                [(path, source, source)], [],
                request_prompt="Add a useful docstring on resolve_action.",
            )
            self.assertIn("def export_fbx(path):\n    return path", repaired[0][2])
            self.assertIn(":param name:", repaired[0][2])
            self.assertNotIn(":param path:", repaired[0][2])

    def test_named_type_hint_check_ignores_unrequested_sibling(self) -> None:
        tree = ast.parse(
            "def export_fbx(path):\n    return path\n"
            "def resolve_action(name: str) -> str:\n    return name\n"
        )
        self.assertEqual(
            _incomplete_generated_type_hints(tree, only_names={"resolve_action"}),
            [],
        )
        self.assertTrue(_incomplete_generated_type_hints(tree))


if __name__ == "__main__":
    unittest.main()
