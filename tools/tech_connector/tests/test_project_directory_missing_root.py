"""Missing optional project copies fall back without rewriting user settings."""

from tech_connector.services import project_directory_service


def test_missing_saved_tools_copy_uses_bundled_tools(tmp_path, monkeypatch) -> None:
    bundled = tmp_path / "installed" / "tools"
    bundled.mkdir(parents=True)
    missing = tmp_path / "deleted-project-copy"
    settings = {
        "active_project": str(missing),
        "tools_project_dir": str(missing),
    }
    monkeypatch.setattr(project_directory_service, "TOOLS_ROOT", bundled)

    resolved = project_directory_service.resolve_project_directories(settings)

    assert resolved.tools_project == bundled.resolve()
    assert resolved.game_project == bundled.resolve() / "TCGame"
    assert settings["active_project"] == str(missing)
