import ast,unittest
from tech_connector.services.traversal_source_contract_service import missing_leaf_return_errors

class TraversalSourceContractTests(unittest.TestCase):
    def test_explicit_leaf_contract_rejects_missing_entry_skip(self):
        source='def order(graph,roots):\n    def visit(node):\n        if node not in graph: return\n        return node\n    return tuple(visit(r) for r in roots)'
        function=ast.parse(source).body[0];clauses=['Return depth-first ordered reachable assets. Missing keys are real leaf assets.']
        self.assertTrue(missing_leaf_return_errors(function,clauses))
        self.assertEqual([],missing_leaf_return_errors(function,['Skip missing entries.']))
        self.assertEqual([],missing_leaf_return_errors(ast.parse(source.replace('if node not in graph: return','if node not in graph: return (node,)')).body[0],clauses))
