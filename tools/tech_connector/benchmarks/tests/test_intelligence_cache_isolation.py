"""Keep runtime intelligence data outside disposable benchmark sources."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tech_connector.bridges.unreal.unreal_intelligence import resolve_db_path


class IntelligenceCacheIsolationTests(unittest.TestCase):
    """An explicit runtime cache location must win over the project default."""

    def test_override_keeps_database_outside_project(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            cache = root / "attempt" / "runtime_intelligence"
            with patch.dict(os.environ, {"TECH_CONNECTOR_INTELLIGENCE_DIR": str(cache)}):
                path = resolve_db_path(str(project))
            self.assertEqual(path, cache / "dcc_local_intelligence.sqlite")
            self.assertFalse(str(path).startswith(str(project)))

    def test_default_remains_project_local(self) -> None:
        with TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"TECH_CONNECTOR_INTELLIGENCE_DIR": ""}):
                path = resolve_db_path(directory)
            self.assertEqual(
                path,
                Path(directory) / ".ai_studio" / "intelligence"
                / "dcc_local_intelligence.sqlite",
            )


if __name__ == "__main__":
    unittest.main()
