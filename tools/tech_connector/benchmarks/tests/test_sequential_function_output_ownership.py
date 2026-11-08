"""Keep exact result contracts on their introduced public function."""

import unittest

from tech_connector.services.project_edit_agent_part_04 import (
    build_deterministic_project_edit_chunk_plan,
)


class SequentialFunctionOutputOwnershipTests(unittest.TestCase):
    def test_export_result_does_not_attach_to_selector(self):
        manifest = [
            {
                "path": "mobu_pipeline/takes.py",
                "public_symbols": [{"name": "collect_export_takes", "kind": "function"}],
                "requirement_ids": ["R1", "R2", "R3", "R4", "R5"],
            },
            {
                "path": "mobu_pipeline/export_plan.py",
                "public_symbols": [{"name": "plan_fbx_exports", "kind": "function"}],
                "requirement_ids": ["R3"],
            },
        ]
        ledger = [
            {"id": "R1", "text": "Implement collect_export_takes(takes, selected_names=None)."},
            {"id": "R2", "text": "Return a tuple of dicts with exactly name, start_frame, and end_frame keys."},
            {"id": "R3", "text": "Implement plan_fbx_exports(takes, output_dir, selected_names=None) in export_plan.py using collect_export_takes."},
            {"id": "R4", "text": "Return a tuple of dicts with exactly take, output_path, start_frame, and end_frame keys."},
            {"id": "R5", "text": "Each output_path is the native string form of Path(output_dir) / f'<take>.fbx'."},
        ]
        assignments, unresolved = build_deterministic_project_edit_chunk_plan(
            manifest, ledger
        )
        by_id = {row["requirement_id"]: row["declaration_ids"] for row in assignments}
        self.assertEqual(by_id["R2"], ["D1_1"])
        self.assertEqual(by_id["R4"], ["D2_1"])
        self.assertEqual(by_id["R5"], ["D2_1"])
        self.assertFalse({"R2", "R4", "R5"} & {row["id"] for row in unresolved})

    def test_shared_helper_consumer_and_continuations_resolve_without_model(self):
        manifest = [
            {
                "path": "assets/dependencies.py",
                "public_symbols": [{"name": "dependency_order", "kind": "function", "existing_declaration": True}],
                "requirement_ids": ["R1", "R2", "R3", "R4", "R5", "R6", "R9", "R10", "R11"],
            },
            {
                "path": "assets/publish.py",
                "public_symbols": [{"name": "build_bundle", "kind": "function", "existing_declaration": True}],
                "requirement_ids": ["R1", "R6", "R7", "R8", "R9", "R10", "R11"],
            },
        ]
        ledger = [
            {"id": "R1", "text": "Repair assets/dependencies.py and assets/publish.py only."},
            {"id": "R2", "text": "dependency_order(graph, roots) receives an ordered dependency mapping."},
            {"id": "R3", "text": "Return each reachable asset in dependency-before-owner order."},
            {"id": "R4", "text": "Missing keys are leaf assets."},
            {"id": "R5", "text": "Raise ValueError for reachable cycles."},
            {"id": "R6", "text": "Do not mutate inputs."},
            {"id": "R7", "text": "build_bundle(graph, roots, excluded=()) must call the imported dependency_order."},
            {"id": "R8", "text": "Return a list."},
            {"id": "R9", "text": "dont exclude stuff before traversal and dont hide cycles."},
            {"id": "R10", "text": "Preserve both public names."},
            {"id": "R11", "text": "Add useful type hints and :param/:return: documentation."},
        ]
        assignments, unresolved = build_deterministic_project_edit_chunk_plan(
            manifest, ledger
        )
        by_id = {row["requirement_id"]: row["declaration_ids"] for row in assignments}
        self.assertEqual(["D2_1"], by_id["R7"])
        self.assertEqual(["D2_1"], by_id["R8"])
        self.assertEqual(["D2_1"], by_id["R9"])
        self.assertEqual({"D1_1", "D2_1"}, set(by_id["R10"]))
        self.assertEqual({"D1_1", "D2_1"}, set(by_id["R11"]))
        self.assertEqual(["R1"], [row["id"] for row in unresolved])


if __name__ == "__main__":
    unittest.main()
