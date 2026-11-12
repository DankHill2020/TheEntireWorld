"""The published desktop build must prove its bundled Qt runtime starts."""

from pathlib import Path


ROOT = Path(__file__).parents[1]


def _build_script_source() -> str:
    return (
        Path(__file__).parents[1]
        / "packaging"
        / "windows"
        / "build_windows_package.ps1"
    ).read_text(encoding="utf-8")


def test_frozen_build_bundles_and_smoke_tests_matched_qt_runtime():
    source = _build_script_source()
    assert "PySide6.__version__ == shiboken6.__version__" in source
    assert '"--collect-all", "PySide6"' not in source
    assert '"--collect-all", "shiboken6"' not in source
    for module in (
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtQuick3D",
    ):
        assert f'"{module}"' in source
    assert '"--contents-directory", "bin"' in source
    assert "bin\\PySide6\\Qt6Core.dll" in source
    assert '$foreignIcu = Join-Path $frozenBinDir "icuuc.dll"' in source
    assert source.index('$foreignIcu = Join-Path $frozenBinDir "icuuc.dll"') < source.index('$env:TECH_CONNECTOR_SMOKE_TEST = "ui"')
    assert '$env:TECH_CONNECTOR_SMOKE_TEST = "ui"' in source
    assert '$env:AI_STUDIO_APP_DIR = $smokeAppDir' in source
    assert source.index('$env:TECH_CONNECTOR_SMOKE_TEST = "ui"') < source.index("Portable zip:")


def test_ui_smoke_constructs_the_main_window() -> None:
    source = (ROOT / "app" / "application.py").read_text(encoding="utf-8")

    assert 'smoke_mode in {"ui", "full"}' in source
    assert "win = MainWindow(" in source
    assert "win.ensurePolished()" in source


def test_main_window_ui_imports_os_for_windows_defaults() -> None:
    source = (ROOT / "app" / "main_window_ui.py").read_text(encoding="utf-8")

    assert "import os" in source
    assert 'self.use_pty_checkbox.setChecked(os.name == "nt")' in source


def test_frozen_launcher_prioritizes_its_own_qt_dlls():
    source = _build_script_source()
    assert 'root / "PySide6"' in source
    assert "os.add_dll_directory" in source
    assert "_tc_dll_directories" in source


def test_offline_dcc_workers_are_bundled_as_external_process_scripts():
    source = _build_script_source()
    assert "blender_fbx_extract.py;tech_connector\\game_engine\\integration" in source
    assert "maya_offline_scene_extract.py;tech_connector\\game_engine\\integration" in source
