"""Shared, opt-in isolation for tests that save desktop settings."""

from types import SimpleNamespace

import pytest


@pytest.fixture
def temp_settings(tmp_path, monkeypatch):
    """Keep test preferences and credentials away from the user's profile."""
    from tech_connector.services import settings_service

    root = tmp_path / "settings"
    values = {}
    store = SimpleNamespace(
        load=values.get,
        save=values.__setitem__,
        delete=lambda key: values.pop(key, None),
    )
    monkeypatch.setattr(settings_service, "APP_DIR", root)
    monkeypatch.setattr(settings_service, "SETTINGS_PATH", root / "settings.json")
    monkeypatch.setattr(settings_service, "default_credential_store", lambda _root: store)
    monkeypatch.setattr(settings_service, "_last_settings_payload_text", "")
    monkeypatch.setattr(settings_service, "_secret_values_by_store", {})
