import ast
import unittest

from tech_connector.services.workflow_service import extract_python_code, first_function_name


class TestPipelinePythonPasteSafety(unittest.TestCase):
    def test_markdown_fenced_pipeline_code_is_safe_to_compile(self) -> None:
        pasted = '''```python
"""Generated pipeline.
Goal: pasted from chat
"""

def pasted_pipeline(step1_value=None):
    return {"value": step1_value}
```'''

        cleaned = extract_python_code(pasted)

        self.assertFalse(cleaned.lstrip().startswith("```"))
        ast.parse(cleaned)
        self.assertEqual("pasted_pipeline", first_function_name(cleaned))

    def test_saving_pipeline_preserves_private_helper_and_entry(self):
        from tempfile import TemporaryDirectory
        from tech_connector.services.workflow_service import rename_first_function, save_composed_workflow

        source = (
            "# Keep the helper private.\n"
            "def _convert(value):\n    return value + 1\n\n"
            "def publish():\n    return _convert(4)\n"
        )
        with TemporaryDirectory() as root:
            saved = save_composed_workflow(root, source, "Publish", host="maya")
            actual = saved.module_path.read_text(encoding="utf-8")
        self.assertEqual(actual, source)
        namespace = {}
        exec(actual, namespace)
        self.assertEqual(namespace[saved.function_name](), 5)
        renamed = ast.parse(rename_first_function(source, "deliver"))
        self.assertEqual([fn.name for fn in renamed.body], ["_convert", "deliver"])


if __name__ == "__main__":
    unittest.main()
