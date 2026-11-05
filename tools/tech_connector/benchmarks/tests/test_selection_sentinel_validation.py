"""Check that a preserved None-selection sentinel is not rejected."""

import ast
from pathlib import Path
import unittest

from tech_connector.services.implementation_plan_quality_part_04 import (
    _explicit_boundary_contract_gaps,
)


class SelectionSentinelValidationTests(unittest.TestCase):
    def _gaps(self, source):
        path = str(Path("mobu_pipeline/takes.py").resolve())
        plan = {"chunks": [{
            "kind": "function",
            "owner": "collect_export_takes",
            "path": path,
            "requirements": [{
                "text": "None selection includes all enabled takes; an explicit empty selection returns an empty tuple."
            }],
        }]}
        return _explicit_boundary_contract_gaps(plan, {path: ast.parse(source)})

    def test_preserved_sentinel_is_not_a_collapse(self):
        source = '''def collect_export_takes(takes, selected_names=None):
    include_all = selected_names is None
    if selected_names is None:
        selected_names = []
    requested = set(selected_names)
    return tuple(take for take in takes if include_all or take["name"] in requested)
'''
        self.assertFalse(any("collapsed" in gap for gap in self._gaps(source)))

    def test_unpreserved_none_selection_is_rejected(self):
        source = '''def collect_export_takes(takes, selected_names=None):
    if selected_names is None:
        selected_names = []
    requested = set(selected_names)
    return tuple(take for take in takes if take["name"] in requested)
'''
        self.assertTrue(any("collapsed" in gap for gap in self._gaps(source)))


if __name__ == "__main__":
    unittest.main()
