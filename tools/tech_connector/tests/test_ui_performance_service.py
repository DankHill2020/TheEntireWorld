from __future__ import annotations

from pathlib import Path

from tech_connector.services.ui_performance_service import (
    measure_ui_latency,
    observe_ui_latency,
    reset_ui_performance_samples,
    ui_performance_snapshot,
    ui_performance_health,
)
from tech_connector.ui.chat_history_model import select_history_paths


class _CountingCredentialStore:
    def __init__(self, root: Path):
        self.root = root
        self.values = {"openai_api_key": "existing"}
        self.saved = []
        self.deleted = []

    def load(self, key: str) -> str:
        return self.values.get(key, "")

    def save(self, key: str, value: str) -> None:
        self.saved.append((key, value))
        self.values[key] = value

    def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.values.pop(key, None)


def test_ui_performance_snapshot_is_bounded_and_reports_budget_violations():
    reset_ui_performance_samples()
    for value in range(160):
        observe_ui_latency("prompt_context.refresh", value)
    with measure_ui_latency("history.refresh"):
        pass

    snapshot = ui_performance_snapshot()

    assert snapshot["prompt_context.refresh"]["samples"] == 128
    assert snapshot["prompt_context.refresh"]["violations"] > 0
    assert snapshot["history.refresh"]["samples"] == 1


def test_custom_interaction_budget_is_preserved_in_release_health():
    reset_ui_performance_samples()
    observe_ui_latency("custom.first_click", 12.0, budget_ms=10.0)
    observe_ui_latency("custom.first_click", 8.0, budget_ms=10.0)

    health = ui_performance_health()

    assert health["status"] == "over_budget"
    assert health["violating_interaction_count"] == 1
    assert health["interactions"]["custom.first_click"]["budget_ms"] == 10.0


def test_empty_ui_health_is_not_reported_as_passing_evidence():
    reset_ui_performance_samples()

    health = ui_performance_health()

    assert health["status"] == "no_evidence"
    assert health["interaction_count"] == 0


def test_initial_history_selection_keeps_latest_and_every_pinned_chat(tmp_path: Path):
    paths = [tmp_path / f"chat_20260101_{index:06d}_chat.json" for index in range(500)]
    pinned = paths[2]

    selected = select_history_paths(
        paths,
        {pinned.name: {"pinned": True}},
        "",
        warm_limit=20,
    )

    assert len(selected) == 21
    assert pinned in selected
    assert paths[-1] in selected
    assert paths[100] not in selected


def test_history_search_selects_complete_collection(tmp_path: Path):
    paths = [tmp_path / f"chat_{index}.json" for index in range(500)]

    assert select_history_paths(paths, {}, "rigging", warm_limit=20) == paths


def test_repeated_ui_settings_save_does_not_rewrite_unchanged_credentials(
    tmp_path: Path, monkeypatch
):
    from tech_connector.services import settings_service

    store = _CountingCredentialStore(tmp_path / "credentials")
    monkeypatch.setattr(settings_service, "APP_DIR", tmp_path)
    monkeypatch.setattr(settings_service, "SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(settings_service, "_last_settings_payload_text", "")
    settings_service._secret_values_by_store.clear()
    loaded = settings_service.load_settings(credential_store=store)
    store.saved.clear()
    store.deleted.clear()

    loaded["active_file"] = "tool.py"
    settings_service.save_settings(loaded, credential_store=store)
    settings_service.save_settings(loaded, credential_store=store)

    assert store.saved == []
    assert store.deleted == []
    assert (tmp_path / "settings.json").exists()


def test_installed_application_contexts_are_cached(monkeypatch):
    from tech_connector.services import app_context_service
    from tech_connector.services import integration_package_service

    calls = []

    def load_packages():
        calls.append(True)
        return []

    monkeypatch.setattr(
        integration_package_service, "load_integration_packages", load_packages
    )
    monkeypatch.setattr(
        app_context_service, "_installed_context_cache", (0.0, ())
    )

    app_context_service.installed_app_contexts()
    app_context_service.installed_app_contexts()

    assert len(calls) == 1


def test_stale_application_context_cache_refreshes_without_blocking_ui(monkeypatch):
    import threading
    import time

    from tech_connector.services import app_context_service
    from tech_connector.services import integration_package_service

    started = threading.Event()
    release = threading.Event()

    def slow_load_packages():
        started.set()
        release.wait(1.0)
        return []

    monkeypatch.setattr(
        integration_package_service,
        "load_integration_packages",
        slow_load_packages,
    )
    monkeypatch.setattr(
        app_context_service,
        "_installed_context_cache",
        (0.0, app_context_service.BUILTIN_APP_CONTEXTS),
    )
    monkeypatch.setattr(app_context_service, "_installed_context_refreshing", False)

    before = time.perf_counter()
    contexts = app_context_service.installed_app_contexts()
    elapsed = time.perf_counter() - before

    assert contexts
    assert elapsed < 0.05
    assert started.wait(0.5)
    release.set()
    deadline = time.perf_counter() + 1.0
    while app_context_service._installed_context_refreshing and time.perf_counter() < deadline:
        time.sleep(0.005)
    assert app_context_service._installed_context_refreshing is False
