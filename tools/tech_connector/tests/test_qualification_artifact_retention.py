from pathlib import Path
import os
from types import SimpleNamespace
import time

import pytest

from tech_connector.game_engine.integration.qualification_artifact_retention_service import (
    QualificationStorageBudgetError,
    ensure_qualification_storage_budget,
    prune_stale_qualification_runs,
    qualification_storage_health,
)


def test_retention_removes_only_stale_direct_run_directories(tmp_path):
    runs = tmp_path / "runs"
    active = runs / "run-active"
    stale = runs / "run-stale"
    active.mkdir(parents=True)
    stale.mkdir()
    (active / "keep.bin").write_bytes(b"active")
    (stale / "remove.bin").write_bytes(b"stale")
    report = tmp_path / "qualification.json"
    report.write_text("{}", encoding="utf-8")

    removed = prune_stale_qualification_runs(
        runs, keep_run_names=("run-active",), retain_latest_stale=0,
    )

    assert removed == (str(stale.resolve()),)
    assert active.is_dir()
    assert report.is_file()


def test_retention_keeps_newest_prior_run_until_replacement_succeeds(tmp_path):
    runs = tmp_path / "runs"
    older = runs / "run-older"
    latest = runs / "run-latest"
    older.mkdir(parents=True)
    latest.mkdir()
    (older / "artifact.bin").write_bytes(b"older")
    (latest / "artifact.bin").write_bytes(b"latest")
    now_ns = time.time_ns()
    os.utime(older, ns=(now_ns - 1_000_000_000, now_ns - 1_000_000_000))
    os.utime(latest, ns=(now_ns, now_ns))

    removed = prune_stale_qualification_runs(
        runs, keep_run_names=("run-new",),
    )

    assert removed == (str(older.resolve()),)
    assert latest.is_dir()


def test_retention_refuses_symlinked_run_directory(tmp_path):
    external = tmp_path / "external"
    external.mkdir()
    runs = tmp_path / "runs"
    runs.mkdir()
    linked = runs / "run-linked"
    try:
        linked.symlink_to(external, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks are unavailable in this environment")

    with pytest.raises(RuntimeError, match="symlinked qualification run"):
        prune_stale_qualification_runs(runs)

    assert external.is_dir()


def test_retention_is_a_noop_for_missing_root(tmp_path):
    assert prune_stale_qualification_runs(tmp_path / "missing") == ()


def test_storage_budget_reports_destination_volume(tmp_path):
    result = qualification_storage_health(tmp_path, minimum_free_bytes=1)

    assert result["within_budget"] is True
    assert int(result["free_bytes"]) > 0
    assert result["volume_probe"] == str(tmp_path.resolve())


def test_storage_budget_fails_before_heavy_work_when_space_is_unsafe(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(
        "tech_connector.game_engine.integration.qualification_artifact_retention_service.shutil.disk_usage",
        lambda _path: SimpleNamespace(total=100, used=99, free=1),
    )

    with pytest.raises(QualificationStorageBudgetError, match="safety floor"):
        ensure_qualification_storage_budget(tmp_path, minimum_free_bytes=2)


def test_retention_reclaims_stale_run_before_enforcing_budget(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    stale = runs / "run-stale"
    stale.mkdir(parents=True)
    (stale / "cache.bin").write_bytes(b"stale")
    monkeypatch.setattr(
        "tech_connector.game_engine.integration.qualification_artifact_retention_service.shutil.disk_usage",
        lambda _path: SimpleNamespace(total=100, used=0, free=100),
    )

    removed = prune_stale_qualification_runs(
        runs, retain_latest_stale=0, minimum_free_bytes=2,
    )

    assert removed == (str(stale.resolve()),)
