"""Regression checks for responsive frozen startup and splash playback."""

from __future__ import annotations

import ast
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest


class StartupSplashResponsivenessTests(unittest.TestCase):
    def test_application_does_not_eagerly_import_main_window(self) -> None:
        application_path = Path(__file__).parents[2] / "app" / "application.py"
        module = ast.parse(application_path.read_text(encoding="utf-8"))
        eager_imports = []
        for node in module.body:
            if isinstance(node, ast.ImportFrom) and node.module == "tech_connector.app.main_window":
                eager_imports.append(node.lineno)
        self.assertEqual(eager_imports, [])

    def test_application_does_not_eagerly_import_multimedia_backend(self) -> None:
        application_path = Path(__file__).parents[2] / "app" / "application.py"
        module = ast.parse(application_path.read_text(encoding="utf-8"))
        eager_imports = [
            node.lineno
            for node in module.body
            if isinstance(node, ast.ImportFrom)
            and str(node.module or "").startswith("PySide6.QtMultimedia")
        ]
        self.assertEqual(eager_imports, [])

    def test_smoke_startup_reaches_first_event_turn_quickly(self) -> None:
        environment = dict(os.environ)
        environment["QT_QPA_PLATFORM"] = "offscreen"
        environment["TECH_CONNECTOR_SMOKE_TEST"] = "1"
        started = time.monotonic()
        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                "from tech_connector.app.application import run_application; run_application()",
            ],
            cwd=Path(__file__).parents[3],
            env=environment,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        elapsed = time.monotonic() - started
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertLess(elapsed, 5.0)

    def test_hidden_splash_phase_defers_workspace_hydration(self) -> None:
        source = Path(__file__).parents[2] / "app" / "main_window_core.py"
        module = ast.parse(source.read_text(encoding="utf-8"))
        methods = {
            node.name: node
            for node in ast.walk(module)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        visible_startup = methods.get("start_visible_startup")
        self.assertIsNotNone(visible_startup)
        visible_source = ast.get_source_segment(source.read_text(encoding="utf-8"), visible_startup) or ""
        self.assertIn("run_after_first_paint_startup", visible_source)
        self.assertIn("start_background_release_check", visible_source)
        self.assertNotIn(
            "Garden workspace prewarm",
            source.read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
