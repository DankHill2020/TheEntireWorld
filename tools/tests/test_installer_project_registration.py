import pytest

from tech_connector.installers.project_registration import register_existing_project


def test_register_existing_project_merges_local_settings_without_writing_project(tmp_path):
    project = tmp_path / "Existing Project"
    project.mkdir()
    marker = project / "user-file.txt"
    marker.write_text("unchanged", encoding="utf-8")
    original = {"recent_projects": [str(tmp_path / "Older")], "theme": "dark"}
    saved = []

    result = register_existing_project(
        str(project),
        load_settings_fn=lambda: dict(original),
        save_settings_fn=lambda settings: saved.append(dict(settings)),
    )

    assert result == project.resolve()
    assert saved[0]["active_project"] == str(project.resolve())
    assert saved[0]["tools_project_dir"] == str(project.resolve())
    assert saved[0]["recent_projects"][0] == str(project.resolve())
    assert saved[0]["theme"] == "dark"
    assert marker.read_text(encoding="utf-8") == "unchanged"
    assert list(project.iterdir()) == [marker]


def test_register_existing_project_rejects_a_missing_directory(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        register_existing_project(
            str(tmp_path / "missing"),
            load_settings_fn=dict,
            save_settings_fn=lambda _settings: None,
        )
