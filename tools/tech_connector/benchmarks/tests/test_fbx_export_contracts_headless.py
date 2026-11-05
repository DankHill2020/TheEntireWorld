"""Headless contract checks for host FBX export backends."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from blender_tools.io import export_fbx_file
from max_tools.operations import export_file_checked
from maya_tools.Animation.anim_export.fbx_export_core import export_fbx_with_settings
from motionbuilder_tools.io import save_fbx_checked
from utilities.rig_naming import sanitize_rig_name
from utilities.sequence_workspace import get_shot_name_from_path


class FbxExportContractsTest(unittest.TestCase):
    def test_blender_requires_finished_and_nonempty_output(self) -> None:
        with TemporaryDirectory() as directory:
            destination = Path(directory) / "nested" / "asset.fbx"
            calls = []

            def export(*, filepath, **options):
                calls.append(options)
                Path(filepath).write_bytes(b"fbx")
                return {"FINISHED"}

            bpy = SimpleNamespace(ops=SimpleNamespace(export_scene=SimpleNamespace(fbx=export)))
            self.assertEqual(export_fbx_file(str(destination), bpy_module=bpy, use_selection=True), destination)
            self.assertEqual(calls, [{"use_selection": True}])
            bpy.ops.export_scene.fbx = lambda **_options: {"CANCELLED"}
            with self.assertRaisesRegex(RuntimeError, "did not finish"):
                export_fbx_file(str(destination), bpy_module=bpy)

    def test_max_preserves_selected_exporter(self) -> None:
        with TemporaryDirectory() as directory:
            destination = Path(directory) / "asset.fbx"
            calls = []

            def export(filepath, prompt, **options):
                calls.append((prompt, options))
                Path(filepath).write_bytes(b"fbx")

            runtime = SimpleNamespace(name=lambda value: value, exportFile=export)
            self.assertEqual(
                export_file_checked(str(destination), selected_only=True, runtime=runtime, exporter="FBX"),
                destination,
            )
            self.assertEqual(calls, [("noPrompt", {"selectedOnly": True, "using": "FBX"})])

    def test_motionbuilder_does_not_accept_false_success(self) -> None:
        with TemporaryDirectory() as directory:
            destination = Path(directory) / "asset.fbx"

            class App:
                def FileSave(self, filepath, _options):
                    Path(filepath).write_bytes(b"fbx")
                    return True

            sdk = SimpleNamespace(FBApplication=App)
            self.assertEqual(save_fbx_checked(str(destination), object(), sdk_module=sdk), destination)
            sdk.FBApplication = lambda: SimpleNamespace(FileSave=lambda *_args: False)
            with self.assertRaisesRegex(RuntimeError, "could not export"):
                save_fbx_checked(str(destination), object(), sdk_module=sdk)

    def test_maya_preserves_caller_settings_and_verifies_file(self) -> None:
        with TemporaryDirectory() as directory:
            destination = Path(directory) / "asset.fbx"
            commands = []
            loaded = []

            def evaluate(command):
                commands.append(command)
                if command.startswith("FBXExport -f"):
                    destination.write_bytes(b"fbx")

            cmds = SimpleNamespace(pluginInfo=lambda *_args, **_kwargs: False,
                                   loadPlugin=lambda name: loaded.append(name))
            mel = SimpleNamespace(eval=evaluate)
            self.assertEqual(
                export_fbx_with_settings(destination, settings=["FBXExportSkins -v true"],
                                         cmds_module=cmds, mel_module=mel),
                destination,
            )
            self.assertEqual(loaded, ["fbxmaya"])
            self.assertEqual(commands[:2], ["FBXResetExport", "FBXExportSkins -v true"])
            self.assertTrue(commands[-1].endswith(' -s'))

    def test_shared_rig_name(self) -> None:
        self.assertEqual(sanitize_rig_name("SKM_123 hero"), "Rig_123_hero")
        with self.assertRaises(ValueError):
            sanitize_rig_name("___")

    def test_shared_shot_name_handles_terminal_token(self) -> None:
        self.assertEqual(get_shot_name_from_path("/exports/Shot_01.fbx"), "Shot_01.fbx")
        self.assertEqual(get_shot_name_from_path("/exports/Shot"), "Shot")


if __name__ == "__main__":
    unittest.main()
