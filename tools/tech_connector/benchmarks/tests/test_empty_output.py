import ast
import unittest
from tech_connector.services.empty_output_service import unpopulated_collection_error


class EmptyOutputTests(unittest.TestCase):
    def finding(self,source,requirement='Return a tuple with each reachable item once'):
        return unpopulated_collection_error(ast.parse(source).body[0],requirement)

    def test_missing_accumulator_write_is_flagged(self):
        self.assertIn('remains empty',self.finding('def collect(items):\n result=[]\n for item in items: print(item)\n return tuple(result)'))

    def test_nested_helper_append_is_preserved(self):
        self.assertFalse(self.finding('def collect(items):\n result=[]\n def visit(item): result.append(item)\n for item in items: visit(item)\n return tuple(result)'))

    def test_external_helper_might_populate_result(self):
        self.assertFalse(self.finding('def collect(items):\n result=[]\n fill(result,items)\n return tuple(result)'))

    def test_reassignment_is_not_provably_empty(self):
        self.assertFalse(self.finding('def collect(items):\n result=[]\n result=list(items)\n return tuple(result)'))

    def test_explicit_empty_contract_is_not_rejected(self):
        self.assertFalse(self.finding('def collect(items):\n result=[]\n return tuple(result)','Return an empty tuple'))

    def test_empty_fallback_with_other_return_is_not_rejected(self):
        self.assertFalse(self.finding('def collect(items):\n result=[]\n if items: return tuple(items)\n return tuple(result)'))
