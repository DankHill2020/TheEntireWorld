"""Saved paths follow the active package when its folder layout changes."""

from pathlib import Path

from tech_connector.services import settings_service


def test_legacy_frozen_runtime_paths_relocate_to_current_package() -> None:
    old_path = (
        r"C:\Users\Example\AppData\Local\Programs\The Entire World"
        r"\Tech Connector Core\_internal\tech_connector\config\settings.json"
    )

    relocated = settings_service._relocate_legacy_app_path(old_path)

    assert Path(relocated) == settings_service.APP_ROOT / "config" / "settings.json"


def test_current_bin_runtime_paths_relocate_after_moving_the_app() -> None:
    old_path = (
        r"D:\Desktop\Tech Connector\bin\tech_connector\knowledge\index.json"
    )

    relocated = settings_service._relocate_legacy_app_path(old_path)

    assert Path(relocated) == settings_service.APP_ROOT / "knowledge" / "index.json"


def test_unrelated_project_path_is_not_rewritten() -> None:
    project_path = r"D:\Projects\Game\tools\tech_connector\config.json"

    assert settings_service._relocate_legacy_app_path(project_path) == project_path


def test_active_project_is_removed_from_legacy_bundle_registration() -> None:
    project = r"C:\Users\Example\Desktop\Test_Folder"
    installed_bundle = (
        r"C:\Users\Example\AppData\Local\Programs\The Entire World"
        r"\Tech Connector\tools"
    )

    relocated = settings_service._relocate_saved_settings({
        "active_project": project,
        "tool_bundle_dirs": [project, installed_bundle],
    })

    assert relocated["active_project"] == project
    assert relocated["tool_bundle_dirs"] == [installed_bundle]
