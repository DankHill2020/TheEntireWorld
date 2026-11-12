"""The Windows package keeps runtime files private and user tools visible."""

from pathlib import Path


ROOT = Path(__file__).parents[1]


def test_installer_uses_a_stable_clean_application_folder() -> None:
    source = (
        ROOT / "packaging" / "windows" / "tech_connector_installer.iss"
    ).read_text(encoding="utf-8")

    assert r"DefaultDirName={autopf}\The Entire World\Tech Connector" in source
    assert "UsePreviousAppDir=no" in source
    assert "TechConnector.exe, bin, and tools" in source
    assert "this does not move the application" in source
    assert "Optional project tools copy - not the app install location" in source
    assert 'Name: "{code:GetProjectShortcutFolder}\\Tech Connector"' in source
    assert "RemoveRecognizedLegacyCoreInstall" in source


def test_frozen_package_enforces_bin_and_tools_layout() -> None:
    source = (
        ROOT / "packaging" / "windows" / "build_windows_package.ps1"
    ).read_text(encoding="utf-8")

    assert '"--contents-directory", "bin"' in source
    assert 'Join-Path $frozenAppDir "tools"' in source
    assert 'Join-Path $frozenAppDir "_internal"' in source
    assert "obsolete _internal runtime folder" in source
    assert "Frozen runtime binary escaped the private bin folder" in source
    assert "Curated tools were duplicated into the private runtime" in source
