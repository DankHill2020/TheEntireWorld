"""Saved DCC scenes convert without an interactive authoring session."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from tech_connector.game_engine.integration import blender_fbx_extract
from tech_connector.game_engine.scene import offline_scene_conversion_service as offline
from tech_connector.game_engine.scene.native_fbx_service import NATIVE_SCENE_EXTENSIONS


def test_blend_is_a_first_class_native_scene_format():
    assert ".blend" in NATIVE_SCENE_EXTENSIONS
    assert ".blend" in offline.OFFLINE_SCENE_EXTENSIONS


def test_blend_worker_opens_file_instead_of_importing_it():
    calls = []
    bpy = SimpleNamespace(
        ops=SimpleNamespace(
            wm=SimpleNamespace(open_mainfile=lambda **kwargs: calls.append(kwargs) or {"FINISHED"}),
        )
    )

    status = blender_fbx_extract._import_source_scene(bpy, "C:/Scenes/Hero.blend")

    assert status == {"FINISHED"}
    assert calls == [{"filepath": "C:/Scenes/Hero.blend", "load_ui": False}]


def test_saved_blend_converts_and_writes_tcscene_without_live_bridge(monkeypatch):
    asset = object()
    calls = []

    class Result:
        def save(self, path):
            Path(path).write_bytes(b"TC")
            return Path(path)

    monkeypatch.setattr(offline, "import_native_scene", lambda *args, **kwargs: asset)
    monkeypatch.setattr(
        offline,
        "convert_native_scene_asset_to_tc",
        lambda incoming, **kwargs: calls.append((incoming, kwargs)) or Result(),
    )
    progress = []

    with TemporaryDirectory() as directory:
        source = Path(directory) / "Hero.blend"
        source.write_bytes(b"BLENDER")
        output = Path(directory) / "Hero_native.tcscene"
        converted = offline.convert_scene_file_to_tc(
            source,
            output,
            progress_callback=lambda percent, label: progress.append((percent, label)),
        )

        assert converted == output.resolve()
        assert output.read_bytes() == b"TC"
    assert calls[0][0] is asset
    assert calls[0][1]["source_provider"] == "blender"
    assert progress[-1] == (100, "Saved Hero_native.tcscene")


def test_maya_capability_uses_standalone_backend(monkeypatch):
    monkeypatch.setattr(offline, "find_mayapy_executable", lambda: Path("C:/Maya/bin/mayapy.exe"))

    capability = offline.offline_scene_conversion_capabilities()["formats"][".mb"]

    assert capability["available"] is True
    assert capability["backend"] == "maya_standalone"
    assert capability["skinning"] is True


def test_unreal_project_capability_uses_commandlet_backend(monkeypatch):
    monkeypatch.setattr(
        offline,
        "find_unreal_command_executable",
        lambda: Path("C:/Epic/UE/UnrealEditor-Cmd.exe"),
    )

    capability = offline.offline_scene_conversion_capabilities()["formats"][".uproject"]

    assert capability["available"] is True
    assert capability["backend"] == "unreal_commandlet"
    assert capability["hierarchy"] is True
