"""Authorized negative tests should execute rather than fail query-name lint."""
import json
from pathlib import Path
import tempfile
import unittest
from tech_connector.services.project_edit_agent_service import preview_project_edit_agent_response


class DisposableRejectionContextTests(unittest.TestCase):
    def test_valid_cycle_test_runs_and_still_detects_broken_production(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            test_source = ('import unittest\nfrom graph import dependency_order\n'
                           'class Proof(unittest.TestCase):\n'
                           '    def test_order_cycle(self):\n'
                           '        with self.assertRaises(ValueError):\n'
                           '            dependency_order({"x":["x"]},["x"])\n')
            request = ('Run the supplied disposable unittest module as an authoritative '
                       'validation harness. It is not an output artifact. Reject malformed '
                       'inputs only where the bound original behavior contract explicitly requires it.')
            for source, should_pass in [
                ('def dependency_order(graph,roots):\n    raise ValueError("cycle")\n',True),
                ('def dependency_order(graph,roots):\n    return tuple(roots)\n',False),
            ]:
                source = source.replace(
                    'def dependency_order(graph,roots):\n',
                    'def dependency_order(graph: dict[str, list[str]], roots: list[str]) -> tuple[str, ...]:\n'
                    '    """Order asset dependencies and reject a reachable cycle.\n\n'
                    '    :param graph: Ordered dependency names for each asset.\n'
                    '    :param roots: Starting asset names to traverse.\n'
                    '    :return: Asset names after their required dependencies.\n'
                    '    """\n')
                candidate = json.dumps({'changes':[
                    {'action':'create','path':str(root/'graph.py'),'new_content':source},
                    {'action':'create','path':str(root/'test_graph.py'),'new_content':test_source},
                ]})
                preview = preview_project_edit_agent_response(
                    candidate, project_root=folder, request_prompt=request)
                self.assertEqual(preview.ok, should_pass, preview.errors)
                self.assertFalse(any('query/report behavior' in str(error)
                                     for error in preview.errors), preview.errors)


if __name__ == '__main__': unittest.main()
