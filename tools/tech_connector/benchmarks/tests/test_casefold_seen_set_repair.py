"""Make case-insensitive dedup checks and stored keys agree."""

import ast
from pathlib import Path
import unittest

from tech_connector.services.implementation_plan_quality_part_04 import (
    _explicit_boundary_contract_gaps,
)
from tech_connector.services.project_edit_workflow_part_05 import (
    _repair_casefold_seen_sets,
)


class CasefoldSeenSetRepairTests(unittest.TestCase):
    def test_first_spelling_survives_casefold_dedup(self):
        path = str(Path("mobu_pipeline/takes.py").resolve())
        source = '''def collect_export_takes(takes):
    seen = set()
    result = []
    for take in takes:
        name = take["name"].strip()
        if name.casefold() in seen:
            continue
        seen.add(name)
        result.append(name)
    return tuple(result)
'''
        plan = {"chunks": [{
            "kind": "function",
            "owner": "collect_export_takes",
            "path": path,
            "requirements": [{
                "text": "Deduplicate names case-insensitively; the first enabled spelling wins."
            }],
        }]}
        gaps = _explicit_boundary_contract_gaps(plan, {path: ast.parse(source)})
        self.assertTrue(any("casefold dedup key" in gap for gap in gaps))
        repaired, repairs = _repair_casefold_seen_sets([(path, source, source)], gaps)
        self.assertEqual(len(repairs), 1)
        namespace = {}
        exec(repaired[0][2], namespace)
        self.assertEqual(
            namespace["collect_export_takes"]([
                {"name": " Walk "}, {"name": "walk"}, {"name": "Run"}
            ]),
            ("Walk", "Run"),
        )
        self.assertFalse(any(
            "casefold dedup key" in gap
            for gap in _explicit_boundary_contract_gaps(
                plan, {path: ast.parse(repaired[0][2])}
            )
        ))


if __name__ == "__main__":
    unittest.main()
