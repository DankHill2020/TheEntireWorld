"""Incremental index workers launch with an import-safe package context."""

from types import SimpleNamespace

from tech_connector.services import project_service


def test_exact_index_worker_uses_package_parent_and_pythonpath(monkeypatch) -> None:
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = list(command)
        captured.update(kwargs)
        return SimpleNamespace(returncode=0, stdout="updated", stderr="")

    monkeypatch.setenv("PYTHONPATH", "C:\\existing\\modules")
    monkeypatch.setattr(project_service.subprocess, "run", fake_run)

    ok, detail = project_service._run_exact_index_command(
        ["pythonw.exe", "-m", "tech_connector.knowledge.build_knowledge_index_v2"],
    )

    expected_parent = project_service.Path(project_service.__file__).resolve().parents[2]
    assert ok is True
    assert detail == "updated"
    assert captured["cwd"] == str(expected_parent)
    assert captured["env"]["PYTHONPATH"].split(project_service.os.pathsep) == [
        str(expected_parent),
        "C:\\existing\\modules",
    ]


def test_both_index_stages_import_the_worker_outside_the_depot(tmp_path, monkeypatch):
    """Exercise real module startup without creating an index or touching user data."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    projects = [tmp_path / "First project", tmp_path / "Other project"]
    files = [str(root / "main.py") for root in projects]
    roots = [str(root) for root in projects]
    monkeypatch.setattr(project_service, "_project_roots", lambda path: [str(project_service.Path(path).parent), roots[0]])
    script = tmp_path / "unused script.py"
    update = project_service._exact_index_command(script, files)
    finalize = project_service._exact_index_finalize_command(script, files)
    worker = "tech_connector.knowledge.build_knowledge_index_v2"
    for command in (update, finalize):
        assert command[command.index("-m") + 1] == worker
        assert command[-4:] == ["--root", roots[0], "--root", roots[1]]
        ok, detail = project_service._run_exact_index_command([*command, "--help"])
        assert ok, detail
    assert update[-8:-4] == ["--file", files[0], "--file", files[1]]
    assert "--graph-only" not in update
    assert "--file" not in finalize
    assert "--graph-only" in finalize


def test_index_worker_shares_an_isolated_desktop_profile(tmp_path, monkeypatch):
    from tech_connector.models.constants import APP_DIR, SETTINGS_PATH

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    assert APP_DIR.name.startswith("tech_connector_test_profile_")
    assert SETTINGS_PATH.parent == APP_DIR
    probe = (
        "from tech_connector.models.constants import SETTINGS_PATH; "
        f"assert str(SETTINGS_PATH) == {str(SETTINGS_PATH)!r}, SETTINGS_PATH"
    )
    ok, detail = project_service._run_exact_index_command(
        [project_service.sys.executable, "-c", probe],
    )
    assert ok, detail
