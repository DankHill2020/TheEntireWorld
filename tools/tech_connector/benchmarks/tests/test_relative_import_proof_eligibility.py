import unittest
from tech_connector.services.project_edit_workflow_part_06 import _is_simple_module_function_proof

class RelativeProofEligibilityTests(unittest.TestCase):
    def test_approved_sibling_imports_keep_independent_reference_route(self):
        files=[('/project/gameplay/names.py','','def normalize(x): return x.strip()'),('/project/gameplay/catalog.py','','from .names import normalize\ndef catalog(rows): return [normalize(x) for x in rows]')]
        self.assertTrue(_is_simple_module_function_proof(files))

    def test_missing_relative_dependency_is_rejected(self):
        files=[('/project/gameplay/catalog.py','','from .external import normalize\ndef catalog(rows): return normalize(rows)')]
        self.assertFalse(_is_simple_module_function_proof(files))

    def test_parent_relative_dependency_must_resolve_to_approved_path(self):
        files=[('/project/shared.py','','def normalize(x): return x'),('/project/gameplay/catalog.py','','from ..shared import normalize\ndef catalog(rows): return normalize(rows)')]
        self.assertTrue(_is_simple_module_function_proof(files))
        files[1]=('/other/gameplay/catalog.py','',files[1][2])
        self.assertFalse(_is_simple_module_function_proof(files))

    def test_external_sdk_stays_in_general_route(self):
        self.assertFalse(_is_simple_module_function_proof([('/project/task.py','','import maya.cmds\ndef run(): return 1')]))
