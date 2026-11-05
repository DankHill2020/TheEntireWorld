import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tech_connector import studio_main


@unittest.skipUnless(os.name == "nt", "Windows launcher behavior")
class StudioMainWindowedLaunchTests(unittest.TestCase):
    def test_console_python_resolves_adjacent_pythonw(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            python = Path(folder) / "python.exe"
            pythonw = Path(folder) / "pythonw.exe"
            python.touch()
            pythonw.touch()

            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(
                    studio_main._windowed_python_executable(python),
                    pythonw.resolve(),
                )

    def test_console_opt_out_preserves_debug_launch(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            python = Path(folder) / "python.exe"
            (Path(folder) / "pythonw.exe").touch()

            with patch.dict(
                os.environ,
                {studio_main._ALLOW_CONSOLE_ENV: "1"},
                clear=True,
            ):
                self.assertIsNone(studio_main._windowed_python_executable(python))

    def test_relaunch_uses_windowed_python_and_suppresses_stdio(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            python = Path(folder) / "python.exe"
            pythonw = Path(folder) / "pythonw.exe"
            python.touch()
            pythonw.touch()

            with (
                patch.dict(os.environ, {}, clear=True),
                patch.object(studio_main.sys, "executable", str(python)),
                patch.object(studio_main.sys, "argv", ["studio_main.py"]),
                patch.object(studio_main.subprocess, "Popen") as popen,
            ):
                self.assertTrue(studio_main._relaunch_windowed_if_needed())

            command = popen.call_args.args[0]
            options = popen.call_args.kwargs
            self.assertEqual(command[:3], [str(pythonw.resolve()), "-m", "tech_connector.studio_main"])
            self.assertIs(options["stdin"], studio_main.subprocess.DEVNULL)
            self.assertIs(options["stdout"], studio_main.subprocess.DEVNULL)
            self.assertIs(options["stderr"], studio_main.subprocess.DEVNULL)
            self.assertEqual(options["env"][studio_main._WINDOWED_RELAUNCH_ENV], "1")


if __name__ == "__main__":
    unittest.main()
