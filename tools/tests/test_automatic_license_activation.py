from datetime import timezone

import pytest

from tech_connector.licensing.activation_client import LicensingActivationClient


class _Gateway:
    def __init__(self, payload):
        self.payload = payload

    def list_licenses(self, access_token):
        assert access_token == "desktop-access"
        return self.payload


def _client(payload):
    client = object.__new__(LicensingActivationClient)
    client.gateway = _Gateway(payload)
    client._valid_access_token = lambda: "desktop-access"
    return client


def test_available_licenses_returns_safe_typed_choices():
    choices = _client({
        "licenses": [
            {
                "license_id": "lic_plus",
                "display_name": "Community Plus",
                "plan": "community_plus",
                "market_segment": "community",
                "grant_model": "community",
                "offer_id": "community-plus-2026a",
                "expires_at": None,
            },
            {
                "license_id": "lic_annual",
                "display_name": "Indie",
                "plan": "indie",
                "market_segment": "indie",
                "grant_model": "annual",
                "offer_id": "indie-annual-2026a",
                "expires_at": "2027-11-03T12:00:00+00:00",
            },
        ]
    }).available_licenses()

    assert [choice.license_id for choice in choices] == ["lic_plus", "lic_annual"]
    assert choices[0].display_name == "Community Plus"
    assert choices[0].expires_at is None
    assert choices[1].expires_at.tzinfo == timezone.utc


def test_available_licenses_rejects_malformed_server_data():
    with pytest.raises(ValueError, match="license list response is invalid"):
        _client({"licenses": {}}).available_licenses()

