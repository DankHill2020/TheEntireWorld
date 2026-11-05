import ast
import unittest
from tech_connector.services.project_edit_agent_part_03 import _generated_docstring_contract_issues
from tech_connector.services.project_edit_workflow_part_02 import _repair_requested_python_contract_surface
from tech_connector.services.requirement_runtime_text_service import requires_structured_return_field

class StructuredNoneReturnTests(unittest.TestCase):
    source='def enqueue(value: int) -> None:\n    """Record a validated value for later processing.\n\n    :param value: Integer record to append to the pending work.\n    """\n    print(value)\n'
    def test_void_return_is_checked_when_structured_docs_requested(self):
        node=ast.parse(self.source).body[0]
        self.assertIn('enqueue is missing :return:',_generated_docstring_contract_issues('enqueue',node,require_return_field=True))
        self.assertNotIn('enqueue is missing :return:',_generated_docstring_contract_issues('enqueue',node))
        self.assertTrue(requires_structured_return_field('add useful reStructuredText-style docstrings'))

    def test_surface_repair_documents_none_without_changing_execution(self):
        repaired,notes=_repair_requested_python_contract_surface([('task.py','',self.source)],['Requested useful docstrings are too vague: enqueue is missing :return:'],request_prompt='add useful reStructuredText-style docstrings')
        self.assertTrue(notes)
        before=ast.parse(self.source).body[0];after=ast.parse(repaired[0][2]).body[0]
        self.assertIn(':return: None.',ast.get_docstring(after))
        before.body=before.body[1:];after.body=after.body[1:]
        self.assertEqual(ast.dump(before),ast.dump(after))
