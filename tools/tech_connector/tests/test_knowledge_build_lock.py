"""Knowledge index lock recovery on project switches."""

import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tech_connector.knowledge import build_knowledge_index_v2 as indexer


class KnowledgeBuildLockTests(unittest.TestCase):
    def test_reused_pid_does_not_hold_old_lock(self):
        with TemporaryDirectory() as temporary:
            lock = Path(temporary) / "index.build.lock"
            lock.write_text("12345", encoding="utf-8")
            old_time = time.time() - 60
            os.utime(lock, (old_time, old_time))
            with patch.object(indexer, "LOCK_PATH", lock), patch.object(
                indexer, "_process_is_alive", return_value=True
            ), patch.object(indexer, "_windows_process_start_time", return_value=time.time()):
                self.assertTrue(indexer._remove_stale_build_lock())
            self.assertFalse(lock.exists())

    def test_current_owner_keeps_lock(self):
        with TemporaryDirectory() as temporary:
            lock = Path(temporary) / "index.build.lock"
            lock.write_text("12345", encoding="utf-8")
            with patch.object(indexer, "LOCK_PATH", lock), patch.object(
                indexer, "_process_is_alive", return_value=True
            ), patch.object(
                indexer, "_windows_process_start_time", return_value=time.time() - 60
            ):
                self.assertFalse(indexer._remove_stale_build_lock())
            self.assertTrue(lock.exists())


if __name__ == "__main__":
    unittest.main()
