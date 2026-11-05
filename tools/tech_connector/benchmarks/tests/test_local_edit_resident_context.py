"""Small local edit stages should reuse one GPU-resident context."""

import unittest

from tech_connector.services.project_edit_workflow_part_08 import _resident_local_context


class LocalEditResidentContextTests(unittest.TestCase):
    def test_short_7b_stages_share_8k_context(self) -> None:
        self.assertEqual(_resident_local_context("qwen2.5-coder:7b", 4096, "sys", "task", 800), 8192)
        self.assertEqual(_resident_local_context("ollama:qwen2.5-coder:7b", 16384, "sys", "task", 2400), 8192)

    def test_large_stage_keeps_requested_context(self) -> None:
        self.assertEqual(_resident_local_context("qwen2.5-coder:7b", 16384, "s" * 24000, "task", 2400), 16384)

    def test_other_models_keep_their_context(self) -> None:
        self.assertEqual(_resident_local_context("qwen3.5:9b", 4096, "sys", "task", 800), 4096)
        self.assertEqual(_resident_local_context("openai:gpt-6", 4096, "sys", "task", 800), 4096)


if __name__ == "__main__":
    unittest.main()
