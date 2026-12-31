import ast,unittest
from unittest.mock import patch
from tech_connector.services.preview_presentation_service import equivalent_preview_presentation

class PreviewPresentationTests(unittest.TestCase):
    def test_long_boolean_and_generator_keep_the_same_ast(self):
        source='import math\n\ndef valid(value):\n    return isinstance(value, (int, float)) and (not isinstance(value, bool)) and math.isfinite(value) and value >= 0\n\ndef collect(values):\n    return tuple(value for value in values if value >= 0 and value <= 100 and isinstance(value, int) and not isinstance(value, bool))\n'
        files,notes=equivalent_preview_presentation([('module.py','',source)])
        self.assertTrue(notes)
        self.assertEqual(ast.dump(ast.parse(source),include_attributes=False),ast.dump(ast.parse(files[0][2]),include_attributes=False))
        self.assertLessEqual(max(map(len,files[0][2].splitlines())),100)
    def test_behavioral_rewrites_are_never_accepted_as_formatting(self):
        source='def probe():\n    return 1\n'
        with patch('tech_connector.services.project_edit.source.formatting.format_project_edit_generated_python',return_value=([('module.py','',source.replace('return 1','return 2'))],['changed'])):
            files,_=equivalent_preview_presentation([('module.py','',source)])
        self.assertEqual(source,files[0][2])
    def test_import_order_is_preserved(self):
        source='import zzz\nimport aaa\n\ndef probe():\n    return 1\n'
        files,_=equivalent_preview_presentation([('module.py','',source)])
        self.assertEqual(ast.dump(ast.parse(source),include_attributes=False),ast.dump(ast.parse(files[0][2]),include_attributes=False))

    def test_conditional_generator_is_wrapped_without_changing_execution(self):
        source='def clean(text):\n    invalid_characters = "<>:/"\n    normalized = "".join("_" if character in invalid_characters or ord(character) < 32 else character for character in text)\n    return normalized\n'
        files,notes=equivalent_preview_presentation([('module.py','',source)])
        self.assertTrue(notes)
        self.assertEqual(ast.dump(ast.parse(source),include_attributes=False),ast.dump(ast.parse(files[0][2]),include_attributes=False))
        self.assertLessEqual(max(map(len,files[0][2].splitlines())),100)
        first={};second={};exec(source,first);exec(files[0][2],second)
        self.assertEqual(first['clean']('héllo/\x00'),second['clean']('héllo/\x00'))
    def test_only_plain_prose_doc_whitespace_can_change(self):
        source='def probe():\n    """Return the original value."""\n    return "data  spacing"\n'
        changed=source.replace('Return the original value.','Return the\n    original value.')
        with patch('tech_connector.services.project_edit.source.formatting.format_project_edit_generated_python',return_value=([('module.py','',changed)],['reflow'])):
            files,_=equivalent_preview_presentation([('module.py','',source)])
        self.assertEqual(changed,files[0][2])
        with patch('tech_connector.services.project_edit.source.formatting.format_project_edit_generated_python',return_value=([('module.py','',changed.replace('data  spacing','data spacing'))],['bad'])):
            files,_=equivalent_preview_presentation([('module.py','',source)])
        self.assertEqual(source,files[0][2])

    def test_doc_examples_are_not_changed_by_prose_reflow(self):
        source='def probe():\n    """Example.\n\n    >>> value = 1\n    """\n    return 1\n'
        changed=source.replace('value = 1','value=1')
        with patch('tech_connector.services.project_edit.source.formatting.format_project_edit_generated_python',return_value=([('module.py','',changed)],['bad reflow'])):
            files,_=equivalent_preview_presentation([('module.py','',source)])
        self.assertEqual(source,files[0][2])
