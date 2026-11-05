"""Pipeline stages must surface structured host failures to the runner."""

import unittest
from unittest.mock import patch

from tech_connector.game_engine.integration import pipeline_operation_runtime_service as runtime


class PipelineStructuredFailureTests(unittest.TestCase):
    def test_failed_sequence_result_raises_and_emits_failed_event(self) -> None:
        events = []
        result = {
            "ok": False, "status": "failed", "sequence_path": "",
            "failed": [{"id": "shot_01", "error": "Skeleton could not be loaded"}],
        }
        with patch.object(runtime, "_execute_pipeline_operation_once", return_value=result):
            with self.assertRaisesRegex(RuntimeError, "Skeleton could not be loaded"):
                runtime.execute_pipeline_operation(
                    "unreal", "sequence.create", "unreal_tools.sequence_importer.create_cinematic_sequence_from_json",
                    {}, progress_callback=events.append,
                )
        self.assertEqual(events[-1]["event"], "failed")

    def test_status_only_failure_is_not_a_success(self) -> None:
        with patch.object(runtime, "_execute_pipeline_operation_once",
                          return_value={"status": "failed", "error": "Missing asset"}):
            with self.assertRaisesRegex(RuntimeError, "Missing asset"):
                runtime.execute_pipeline_operation("unreal", "import", "module.call", {})

    def test_successful_result_is_returned(self) -> None:
        result = {"ok": True, "status": "completed", "asset_path": "/Game/Test"}
        with patch.object(runtime, "_execute_pipeline_operation_once", return_value=result):
            self.assertEqual(
                runtime.execute_pipeline_operation("unreal", "import", "module.call", {}),
                result,
            )


if __name__ == "__main__":
    unittest.main()
