"""Documentation patches retain executable behavior and reject unknown owners."""
import ast
import json
import unittest
from tech_connector.services.helper_documentation_service import callable_documentation_targets, apply_callable_documentation


class CallableDocumentationTests(unittest.TestCase):
    def test_outer_documentation_cannot_change_algorithm_or_signature(self):
        source='def compute(value: int=1) -> int:\n    """Generic."""\n    if isinstance(value,bool): raise ValueError("bool")\n    return value*2\n'
        self.assertEqual(set(callable_documentation_targets(source)),{'compute'})
        response=json.dumps({'compute':'def compute(value):\n    """Double a validated integer.\n\n    :param value: Integer amount to double.\n    :return: Twice the amount.\n    """\n    return 999'})
        changed=apply_callable_documentation(source,response)
        self.assertIn('isinstance(value, bool)',changed)
        self.assertIn('return value * 2',changed)
        self.assertIn('value: int=1',changed)
        self.assertNotIn('999',changed)

    def test_unknown_documentation_target_keeps_original(self):
        source='def compute(value): return value*2'
        self.assertEqual(apply_callable_documentation(source,json.dumps({'other':'Description'})),source)
from tech_connector.services.helper_documentation_service import (
    missing_helper_documentation, apply_helper_documentation,
    requests_nested_helper_documentation,
)


class HelperDocumentationTests(unittest.TestCase):
    source = 'def outer(value):\n    def double(item):\n        return item * 2\n    return double(value)\n'

    def test_documentation_intent_accepts_professional_and_amateur_phrasing(self):
        for prompt in (
            'Add useful docstrings.',
            'Add useful :param/:return: documentation.',
            'add good type hints and :param / :return: docs',
        ):
            with self.subTest(prompt=prompt):
                self.assertTrue(requests_nested_helper_documentation(prompt))
        self.assertFalse(requests_nested_helper_documentation('Repair the return value.'))
        self.assertFalse(requests_nested_helper_documentation('Update the API docs page.'))

    def test_model_docstrings_cannot_replace_executable_statements(self):
        targets = missing_helper_documentation(self.source)
        self.assertEqual(set(targets), {'outer.double'})
        response = json.dumps({'outer.double':'Multiply an integer by two.\n:param item: Integer operand.\n:return: Doubled operand.'})
        patched = apply_helper_documentation(self.source,response)
        before, after = ast.parse(self.source), ast.parse(patched)
        helper = after.body[0].body[0]
        self.assertIn(':param item:',ast.get_docstring(helper))
        helper.body.pop(0)
        self.assertEqual(ast.dump(before),ast.dump(after))
        namespace = {}; exec(patched,namespace)
        self.assertEqual(namespace['outer'](7),14)

    def test_unknown_empty_or_invalid_response_preserves_source(self):
        for response in ['not json','{}',json.dumps({'outer.fake':'A description'}),
                         json.dumps({'outer.double':''}),json.dumps({'outer.double':42})]:
            self.assertEqual(apply_helper_documentation(self.source,response),self.source)

    def test_partial_existing_helper_docstring_is_replaced_not_duplicated(self):
        source = self.source.replace('        return item * 2',
                                    '        """Double an item."""\n        return item * 2')
        self.assertIn('outer.double',missing_helper_documentation(source))
        patched = apply_helper_documentation(source,json.dumps({
            'outer.double':'Double an integer.\n:param item: Integer operand.\n:return: Twice the operand.'}))
        helper = ast.parse(patched).body[0].body[0]
        self.assertEqual(len(helper.body),2)
        self.assertIn(':param item:',ast.get_docstring(helper))
        self.assertFalse(missing_helper_documentation(patched))

    def test_echoed_function_contributes_only_its_docstring(self):
        echoed = 'def double(item):\n    """Double an integer.\n:param item: Operand.\n:return: Twice the operand.\n"""\n    return 999\n'
        patched = apply_helper_documentation(self.source,json.dumps({'outer.double':echoed}))
        namespace = {}; exec(patched,namespace)
        self.assertEqual(namespace['outer'](3),6)
        self.assertNotIn('999',patched)
        helper = ast.parse(patched).body[0].body[0]
        self.assertFalse(ast.get_docstring(helper).startswith('def '))


if __name__ == '__main__':
    unittest.main()
