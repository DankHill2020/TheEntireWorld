"""Frozen builds use the clean visible tools tree beside the executable."""

from pathlib import Path

from tech_connector.models import constants


def test_frozen_package_detects_sibling_tools_folder(tmp_path, monkeypatch) -> None:
    executable = tmp_path / "TechConnector.exe"
    executable.touch()
    tools = tmp_path / "tools"
    tools.mkdir()
    monkeypatch.setattr(constants.sys, "frozen", True, raising=False)
    monkeypatch.setattr(constants.sys, "executable", str(executable))
    monkeypatch.delenv("TOOLSROOT", raising=False)
    monkeypatch.delenv("AI_STUDIO_TOOLS_ROOT", raising=False)

    assert constants._detect_tools_root() == Path(tools)
