"""Regression checks for inexpensive pipeline selection and move undo."""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

from tech_connector.ui.pipeline_node_view import PipelineNodeView


class PipelineClickLatencyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.view = PipelineNodeView()
        symbol = {
            "name": "large_context_node",
            "kind": "function",
            "params": [{"name": "value", "annotation": "str", "required": False}],
            "outputs": [],
            "documentation": "context " * 100_000,
        }
        self.step = {"function": "large_context_node", "symbol": symbol, "literal_values": {}}
        self.view.add_pipeline_step(self.step, symbol["params"], [], push_undo=False)
        self.step_id = str(self.step["graph_step_id"])

    def tearDown(self):
        self.view.close()

    def test_click_without_move_does_not_copy_graph_or_create_undo(self):
        with patch.object(self.view, "_snapshot_state", wraps=self.view._snapshot_state) as snapshot:
            self.view._begin_node_move_undo()
            self.view._commit_node_move_undo()

        snapshot.assert_not_called()
        self.assertFalse(self.view.can_undo())

    def test_move_uses_position_only_undo_and_restores_position(self):
        item = self.view.node_items[self.step_id]
        original = QPointF(item.pos())

        self.view._begin_node_move_undo()
        item.setPos(original.x() + 120.0, original.y() + 80.0)
        self.view._commit_node_move_undo()

        self.assertEqual("node_positions", self.view._undo_stack[-1]["kind"])
        self.assertNotIn("nodes", self.view._undo_stack[-1])
        self.view.undo_last_change()
        self.assertEqual(original, item.pos())


if __name__ == "__main__":
    unittest.main()
