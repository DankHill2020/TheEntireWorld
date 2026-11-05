"""Exercise an approved sibling selector through an existing result projection."""

from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

from tech_connector.services.project_edit_workflow_selection_projection_repair import (
    _repair_selected_projection_delegation,
)


HELPER = '''def collect_export_takes(takes, selected_names=None):
    if selected_names is None:
        selected_names = [take["name"] for take in takes if take["enabled"]]
    enabled = {name.casefold() for name in selected_names}
    return tuple({"name": take["name"], "start_frame": take["start_frame"],
                  "end_frame": take["end_frame"]} for take in takes
                 if take["enabled"] and take["name"].casefold() in enabled)
'''
PLANNER = '''from pathlib import Path
def plan_fbx_exports(takes, output_dir, selected_names=None):
    if selected_names is None:
        selected_names = []
    enabled_takes = [take for take in takes if take["enabled"]]
    jobs = []
    if isinstance(output_dir, str) and not output_dir.strip():
        raise ValueError("blank output directory")
    for name in selected_names:
        for take in enabled_takes:
            if take["name"].casefold() == name.casefold():
                jobs.append({"take": take["name"],
                             "output_path": Path(output_dir) / f"{take['name']}.fbx",
                             "start_frame": take["start_frame"],
                             "end_frame": take["end_frame"]})
                break
    return tuple(jobs)
'''


class SelectedProjectionDelegationRepairTests(unittest.TestCase):
    def fixture(self, planner=PLANNER, prompt="Each output_path is the native string form of the path"):
        root = Path("mobu_pipeline").resolve()
        files = [
            (str(root / "takes.py"), "", HELPER),
            (str(root / "export_plan.py"), "", planner),
        ]
        errors = [
            f"{root / 'export_plan.py'}:plan_fbx_exports: approved `using "
            "collect_export_takes` dependency is never called by the public "
            "owner or its nested helpers."
        ]
        return _repair_selected_projection_delegation(
            files, errors, request_prompt=prompt
        )

    def test_projects_helper_result_in_order_and_preserves_none(self):
        files, notes = self.fixture()
        self.assertEqual(len(notes), 1)
        source = files[1][2]
        self.assertIn("from mobu_pipeline.takes import collect_export_takes", source)
        helper_module = types.ModuleType("mobu_pipeline.takes")
        exec(HELPER, helper_module.__dict__)
        package = types.ModuleType("mobu_pipeline")
        package.__path__ = []
        with patch.dict(sys.modules, {
            "mobu_pipeline": package,
            "mobu_pipeline.takes": helper_module,
        }):
            namespace = {}
            exec(source, namespace)
            plan = namespace["plan_fbx_exports"]
            takes = [
                {"name": "Walk", "enabled": True, "start_frame": 1, "end_frame": 8},
                {"name": "Run", "enabled": True, "start_frame": 9, "end_frame": 16},
            ]
            self.assertEqual(
                [job["take"] for job in plan(takes, "out")],
                ["Walk", "Run"],
            )
            self.assertEqual(plan(takes, "out", []), ())
            self.assertEqual(plan(takes, "out", ["run"])[0]["output_path"],
                             str(Path("out") / "Run.fbx"))

    def test_does_not_rewrite_projection_that_uses_outer_selection(self):
        unsafe = PLANNER.replace('"take": take["name"]', '"take": name')
        files, notes = self.fixture(unsafe)
        self.assertFalse(notes)
        self.assertEqual(files[1][2], unsafe)

    def test_does_not_drop_side_effect_inside_old_selection_loop(self):
        unsafe = PLANNER.replace(
            "for name in selected_names:\n",
            "for name in selected_names:\n        audit_selection(name)\n",
        )
        files, notes = self.fixture(unsafe)
        self.assertFalse(notes)
        self.assertEqual(files[1][2], unsafe)


if __name__ == "__main__":
    unittest.main()
