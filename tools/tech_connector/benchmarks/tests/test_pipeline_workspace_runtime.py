"""Regression for generated intermediate paths at live host dispatch."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tech_connector.game_engine.integration import pipeline_operation_runtime_service as runtime


class PipelineWorkspaceRuntimeTest(unittest.TestCase):
    def test_generated_workspace_path_is_resolved_before_host_call(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "outputs"
            with patch.dict(os.environ, {"TECH_CONNECTOR_PIPELINE_WORKSPACE": str(workspace)}), patch.object(
                runtime, "_execute_pipeline_operation_once", return_value={"ok": True, "fbx_path": str(workspace / "Crate_A.fbx")}
            ) as dispatch:
                result = runtime.execute_pipeline_operation(
                    "blender", "blender.export_fbx", "ai_studio.blender.generated.blender_export_fbx",
                    {"output_path": "${pipeline_workspace}/Crate_A.fbx", "settings": {"metadata": ["${pipeline_workspace}/Crate_A.json"]}},
                    session_port=19000,
                )
            params = dispatch.call_args.args[3]
            self.assertEqual(Path(params["output_path"]), workspace / "Crate_A.fbx")
            self.assertEqual(Path(params["settings"]["metadata"][0]), workspace / "Crate_A.json")
            self.assertEqual(result["fbx_path"], str(workspace / "Crate_A.fbx"))


if __name__ == "__main__":
    unittest.main()
