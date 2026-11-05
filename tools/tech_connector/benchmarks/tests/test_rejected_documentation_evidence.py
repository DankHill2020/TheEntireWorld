"""Rejected prose must not anchor documentation repair or alter behavior."""
import ast
import json
import unittest
from tech_connector.services.helper_documentation_service import (
    callable_documentation_targets, apply_callable_documentation,
)


class RejectedDocumentationEvidenceTests(unittest.TestCase):
    def test_behavior_evidence_omits_old_prose_without_changing_source(self):
        source='def transform(rows: list) -> list:\n    """Transform rows."""\n    output = rows.copy()\n    output.append(1)\n    return output\n'
        self.assertIn('Transform rows.',callable_documentation_targets(source)['transform'])
        clean=callable_documentation_targets(source,include_existing_docstrings=False)['transform']
        self.assertNotIn('Transform rows.',clean)
        original=ast.parse(source).body[0];original.body.pop(0)
        self.assertEqual(ast.dump(original),ast.dump(ast.parse(clean).body[0]))
        self.assertIn('Transform rows.',source)
        response=json.dumps({'transform':'Copy rows and append a marker.\n:param rows: Caller-owned list.\n:return: A separate list ending in a marker.'})
        output=ast.parse(apply_callable_documentation(source,response)).body[0];output.body.pop(0)
        self.assertEqual(ast.dump(original),ast.dump(output))
    def test_nested_async_callables_and_other_strings_keep_behavior(self):
        source='async def outer():\n    """Old outer."""\n    async def inner():\n        """Old inner."""\n        return "runtime text"\n    return await inner()\n'
        clean=callable_documentation_targets(source,include_existing_docstrings=False)
        self.assertEqual({'outer','outer.inner'},set(clean))
        self.assertTrue(all('Old ' not in value for value in clean.values()))
        self.assertIn('runtime text',clean['outer.inner'])
    def test_docstring_only_evidence_is_valid_python(self):
        clean=callable_documentation_targets('def empty():\n    """Old empty."""\n',include_existing_docstrings=False)['empty']
        self.assertIsInstance(ast.parse(clean).body[0].body[0],ast.Pass)
