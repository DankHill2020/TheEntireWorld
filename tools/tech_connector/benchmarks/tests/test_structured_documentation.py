"""Structured documentation is model-authored prose and syntax-only scaffolding."""
import ast,json,unittest
from tech_connector.services.helper_documentation_service import (
    callable_documentation_response_schema, apply_callable_documentation,
)
from tech_connector.services.project_edit_agent_part_03 import _generated_docstring_is_useful

class StructuredDocumentationTests(unittest.TestCase):
    source='def add_marker(rows):\n    """Old prose."""\n    if rows is None:\n        raise ValueError("missing")\n    return rows + [1]\n'
    def record(self):return {'summary':'Return a separate list with a marker appended.','parameters':{'rows':'Caller-owned input list.'},'returns':'A separate list ending in the marker.','raises':{'ValueError':'No input list was supplied.'}}
    def test_schema_uses_real_parameter_and_raise_names(self):
        fields=callable_documentation_response_schema(self.source)['properties']['add_marker']['properties']
        self.assertEqual(['rows'],fields['parameters']['required'])
        self.assertEqual(['ValueError'],fields['raises']['required'])
        self.assertEqual(32,fields['summary']['minLength'])
    def test_prose_scaffolding_preserves_executable_syntax(self):
        result=apply_callable_documentation(self.source,json.dumps({'add_marker':self.record()}))
        before=ast.parse(self.source).body[0];before.body.pop(0)
        after=ast.parse(result).body[0];after.body.pop(0)
        self.assertEqual(ast.dump(before),ast.dump(after))
        self.assertIn(':param rows:',result);self.assertIn(':raises ValueError:',result)
    def test_unknown_fields_are_rejected_and_vague_summaries_still_fail(self):
        record=self.record();record['parameters']={'invented':'Not a real parameter.'}
        self.assertEqual(self.source,apply_callable_documentation(self.source,json.dumps({'add_marker':record})))
        record=self.record();record['summary']='Add marker.'
        result=apply_callable_documentation(self.source,json.dumps({'add_marker':record}))
        self.assertFalse(_generated_docstring_is_useful('add_marker',ast.parse(result).body[0]))
