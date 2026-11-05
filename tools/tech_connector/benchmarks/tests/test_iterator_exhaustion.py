import ast
import unittest
from tech_connector.services.iterator_exhaustion_service import iterator_exhaustion_errors


class IteratorExhaustionTests(unittest.TestCase):
    def test_default_next_cannot_drive_except_stop_iteration(self):
        source = 'def consume(values):\n    iterator=iter(values)\n    try:\n        while True:\n            value=next(iterator,None)\n            if value is not None:\n                print(value)\n    except StopIteration:\n        pass\n'
        self.assertTrue(iterator_exhaustion_errors(ast.parse(source).body[0]))

    def test_explicit_exit_and_throwing_next_are_not_rejected(self):
        for body in ('value=next(iterator)\n            if value is not None:\n                print(value)',
                     'value=next(iterator,None)\n            if value is None:\n                break',
                     'value=next(iterator,None)\n            if value is not None:\n                print(value)\n            else:\n                break'):
            source = 'def consume(iterator):\n    while True:\n            ' + body + '\n'
            self.assertEqual([], iterator_exhaustion_errors(ast.parse(source).body[0]))

    def test_unbound_reference_names_are_repaired_before_fixture_queries(self):
        from tech_connector.services.executable_reference_service import parse_reference
        files = [('task.py', '', 'def consume(values):\n    pass\n')]
        bad = 'def consume(values):\n    if not isinstance(values, Iterable):\n        raise ValueError()\n    return tuple(values)\n'
        _, errors = parse_reference(bad, files, 'consume', ['Consume an iterable.'])
        self.assertTrue(any('undefined runtime names' in error for error in errors), errors)
        fixed = 'from collections.abc import Iterable\n' + bad
        _, errors = parse_reference(fixed, files, 'consume', ['Consume an iterable.'])
        self.assertEqual([], errors)
        annotations_only = 'def consume(values: Iterable) -> Iterable:\n    return tuple(values)\n'
        _, errors = parse_reference(annotations_only, files, 'consume', ['Consume an iterable.'])
        self.assertEqual([], errors)
