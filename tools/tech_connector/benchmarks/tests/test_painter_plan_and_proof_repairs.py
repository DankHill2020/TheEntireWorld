"""Exercise pure export planning and scalar-name disposable proof shape."""

import unittest
from pathlib import Path
import sys
from types import ModuleType
from unittest.mock import patch

from tech_connector.benchmarks.code_agent.holdout_cases import (
    _motionbuilder_take_export_case,
    _painter_export_manifest_case,
)
from tech_connector.services.project_edit_workflow_part_06 import (
    _repair_ephemeral_literal_oracles,
)
from tech_connector.services.project_edit_workflow_selection_projection_repair import (
    _filter_refuted_none_selection_review,
    _repair_nonblank_export_preset,
    _repair_stub_export_projection,
    _repair_unrequested_export_directory_creation,
)


PROMPT = _painter_export_manifest_case().prompt


class PainterPlanAndProofRepairTests(unittest.TestCase):
    def test_plan_does_not_create_output_dir(self):
        source = '''from pathlib import Path
def build_export_manifest(texture_sets, output_dir, preset, selected_names=None):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    return tuple({"texture_set": name,
                  "output_path": str(output_dir / f"{name}.png"),
                  "preset": preset} for name in collect_export_sets(
                      texture_sets, selected_names))
'''
        files, notes = _repair_unrequested_export_directory_creation(
            [("painter_pipeline/export_plan.py", "", source)],
            request_prompt=PROMPT,
        )
        self.assertEqual(len(notes), 1)
        self.assertNotIn("mkdir", files[0][2])

    def test_keeps_requested_directory_creation(self):
        source = '''def plan_exports(output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir
'''
        files, notes = _repair_unrequested_export_directory_creation(
            [("plan.py", "", source)],
            request_prompt=PROMPT + " Create the output directory before returning.",
        )
        self.assertFalse(notes)
        self.assertEqual(files[0][2], source)

    def test_scalar_selector_oracle_rejects_key_name_pairs(self):
        source = '''import unittest
class Tests(unittest.TestCase):
    def test_names(self):
        texture_sets = [{"name": "Texture1", "enabled": True}]
        result = collect_export_sets(texture_sets)
        expected = (("texture1", "Texture1"),)
        self.assertEqual(result, expected)
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, PROMPT)
        self.assertIn("restored scalar selector result shape", " ".join(notes))
        self.assertIn("self.assertEqual(result, ('Texture1',))", repaired)
        self.assertNotIn("expected =", repaired)

    def test_scalar_selector_oracle_drops_disabled_pair_and_key_wrapper(self):
        source = '''import unittest
class Tests(unittest.TestCase):
    def test_names(self):
        texture_sets = [{"name": "Texture1", "enabled": True},
                        {"name": "Texture2", "enabled": False}]
        result = collect_export_sets(texture_sets)
        expected_result = (("texture1", "Texture1"), ("texture2", "Texture2"))
        self.assertEqual(result, expected_result)
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, PROMPT)
        self.assertIn("restored scalar selector result shape", " ".join(notes))
        self.assertIn("self.assertEqual(result, ('Texture1',))", repaired)
        self.assertNotIn("expected_result =", repaired)

    def test_removes_only_unused_literal_expectation(self):
        source = '''import unittest
class Tests(unittest.TestCase):
    def test_names(self):
        texture_sets = [{"name": "Texture1", "enabled": True}]
        result = collect_export_sets(texture_sets)
        expected = ("texture1",)
        self.assertEqual(result, ("Texture1",))
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, PROMPT)
        self.assertIn("removed obsolete literal expectation", " ".join(notes))
        self.assertNotIn("expected =", repaired)

    def test_manifest_oracle_preserves_literal_enabled_spelling(self):
        source = '''import unittest
class Tests(unittest.TestCase):
    def test_manifest(self):
        texture_sets = [{"name": "Texture1", "enabled": True},
                        {"name": "TEXTURE3", "enabled": True}]
        output_dir = "output"
        preset = "PBR"
        result = build_export_manifest(texture_sets, output_dir, preset)
        expected = ({"texture_set": "texture1", "output_path": "output\\\\texture1.png", "preset": "PBR"},
                    {"texture_set": "texture3", "output_path": "output\\\\texture3.png", "preset": "PBR"})
        self.assertEqual(result, expected)
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, PROMPT)
        self.assertIn("matched literal manifest oracle", " ".join(notes))
        self.assertIn("'texture_set': 'TEXTURE3'", repaired)
        self.assertNotIn("expected =", repaired)

    def test_module_qualified_selector_oracle_uses_literal_selection(self):
        source = '''import unittest
class Tests(unittest.TestCase):
    def test_names(self):
        texture_sets = [{"name": "Texture4", "enabled": True},
                        {"name": "Texture5", "enabled": True}]
        chosen = ["texture4"]
        result = selection.collect_export_sets(texture_sets, chosen)
        expected = ("texture4", "texture5")
        self.assertEqual(result, expected)
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, PROMPT)
        self.assertIn("matched literal selector oracle", " ".join(notes))
        self.assertIn("self.assertEqual(result, ('Texture4',))", repaired)

    def test_preset_contract_rejects_whitespace(self):
        source = '''def build_export_manifest(texture_sets, output_dir, preset, selected_names=None):
    if not output_dir or not preset:
        raise ValueError("blank")
    return ()
'''
        files, notes = _repair_nonblank_export_preset(
            [("painter_pipeline/export_plan.py", "", source)],
            request_prompt=PROMPT,
        )
        self.assertEqual(len(notes), 1)
        namespace = {}
        exec(files[0][2], namespace)
        with self.assertRaises(ValueError):
            namespace["build_export_manifest"]([], "exports", "   ")

    def test_completes_only_explicit_painter_projection_stub(self):
        files = [
            ("painter_pipeline/texture_sets.py", "", "def collect_export_sets(texture_sets, selected_names=None):\n    return ('Body',)\n"),
            ("painter_pipeline/export_plan.py", "", "def build_export_manifest(texture_sets, output_dir, preset, selected_names=None):\n    return ()\n"),
        ]
        repaired, notes = _repair_stub_export_projection(files, request_prompt=PROMPT)
        self.assertEqual(len(notes), 1)
        self.assertIn("collect_export_sets(texture_sets, selected_names)", repaired[1][2])
        self.assertIn("from painter_pipeline.texture_sets import collect_export_sets", repaired[1][2])
        self.assertIn("row['texture_set'] = name", repaired[1][2])
        package = ModuleType("painter_pipeline")
        package.__path__ = []
        selector = ModuleType("painter_pipeline.texture_sets")
        exec(repaired[0][2], selector.__dict__)
        with patch.dict(sys.modules, {
            "painter_pipeline": package,
            "painter_pipeline.texture_sets": selector,
        }):
            namespace = {}
            exec(repaired[1][2], namespace)
            jobs = namespace["build_export_manifest"]([], Path("exports"), "PBR")
        self.assertEqual(jobs, ({
            "texture_set": "Body",
            "output_path": str(Path("exports") / "Body.png"),
            "preset": "PBR",
        },))

    def test_completes_only_explicit_motionbuilder_projection_stub(self):
        files = [
            ("mobu_pipeline/takes.py", "", "def collect_export_takes(takes, selected_names=None):\n    return ()\n"),
            ("mobu_pipeline/export_plan.py", "", "def plan_fbx_exports(takes, output_dir, selected_names=None):\n    return ()\n"),
        ]
        repaired, notes = _repair_stub_export_projection(
            files, request_prompt=_motionbuilder_take_export_case().prompt
        )
        self.assertEqual(len(notes), 1)
        self.assertIn("row['start_frame'] = entry['start_frame']", repaired[1][2])
        self.assertIn("row['take'] = name", repaired[1][2])

    def test_declines_unapproved_stub_projection(self):
        files = [("plan.py", "", "def plan_exports(data, output_dir, selected_names=None):\n    return ()\n")]
        repaired, notes = _repair_stub_export_projection(
            files, request_prompt="Implement plan_exports(data, output_dir) using helper."
        )
        self.assertEqual(repaired, files)
        self.assertFalse(notes)

    def test_refuted_none_selection_review_requires_behavioral_probe(self):
        error = (
            "Final requirement review [implementation] texture_sets.py:collect_export_sets: "
            "unmet R8 'selected_names=None exports all enabled sets'. "
            "Evidence: function raises ValueError when selected_names is None."
        )
        good = '''def collect_export_sets(texture_sets, selected_names=None):
    if selected_names is not None and not isinstance(selected_names, list):
        raise ValueError("invalid selection")
    seen = set()
    names = []
    for item in texture_sets:
        name = item["name"].strip()
        key = name.casefold()
        if item["enabled"] and key not in seen:
            seen.add(key)
            names.append(name)
    return tuple(names)
'''
        bad = '''def collect_export_sets(texture_sets, selected_names=None):
    if selected_names is None:
        raise ValueError("None rejected")
    return ()
'''
        filtered, notes = _filter_refuted_none_selection_review(
            [error], [("texture_sets.py", "", good)]
        )
        self.assertEqual(filtered, [])
        self.assertEqual(len(notes), 1)
        retained, notes = _filter_refuted_none_selection_review(
            [error], [("texture_sets.py", "", bad)]
        )
        self.assertEqual(retained, [error])
        self.assertFalse(notes)


if __name__ == "__main__":
    unittest.main()
