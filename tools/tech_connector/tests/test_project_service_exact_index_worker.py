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
