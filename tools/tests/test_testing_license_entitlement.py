from datetime import datetime, timezone

from tech_connector.licensing.domain import (
    EntitlementClaims,
    LicenseType,
    PolicyContext,
)
from tech_connector.licensing.policy import evaluate_entitlement
from tech_connector.licensing.products import (
    OFFICIAL_TOOLS_PRODUCT_ID,
    evaluate_product_access,
)


DEVICE_ID = "sha256:" + ("a" * 64)


def _testing_entitlement_payload():
    return {
        "schema_version": 2,
        "iss": "https://license.theentireworld.net",
        "aud": ["tech-connector"],
        "sub": "acct_testing",
        "jti": "ent_testing",
        "iat": "2026-11-11T20:00:00+00:00",
        "nbf": "2026-11-11T20:00:00+00:00",
        "exp": "2027-02-09T20:00:00+00:00",
        "principal": {
            "account_id": "acct_testing",
            "email": "tester@example.test",
            "email_verified": True,
            "organization_id": "",
            "organization_name": "",
            "organization_role": "",
            "studio_size_band": "solo",
        },
        "license": {
            "license_id": "lic_testing",
            "type": "testing",
            "status": "active",
            "grantee_type": "individual",
            "grantee_id": "acct_testing",
            "agreement_version": "tc-beta-testing-v1",
            "accepted_at": "2026-11-11T20:00:00+00:00",
            "market_segment": "custom",
            "offer_id": "beta-testing-2026a",
            "classification_version": "beta-2026a",
        },
        "projects": {
            "registration_required": False,
            "authorization_mode": "any",
            "authorized": [],
        },
        "terms": None,
        "version_entitlement": {
            "product": "tech_connector",
            "perpetual_major_versions": [],
            "updates_through": "2027-02-09T20:00:00+00:00",
        },
        "support": {"level": "community", "expires_at": None},
        "limits": {"seat_count": 1, "device_limit_per_seat": 1},
        "seat_assignment": None,
        "activation": {
            "activation_id": "activation_testing",
            "device_id_hash": DEVICE_ID,
            "active_device_count": 1,
        },
        "offline": {
            "refresh_after": "2026-12-11T20:00:00+00:00",
            "expires_at": "2027-01-10T20:00:00+00:00",
        },
        "capabilities": ["beta_testing", "official_tools_bundle"],
    }


def test_testing_grant_payload_is_supported():
    claims = EntitlementClaims.from_payload(_testing_entitlement_payload())

    assert claims.license.type is LicenseType.TESTING
    assert claims.license.offer_id == "beta-testing-2026a"


def test_testing_grant_authorizes_the_activated_desktop():
    claims = EntitlementClaims.from_payload(_testing_entitlement_payload())

    decision = evaluate_entitlement(
        claims,
        PolicyContext(
            now=datetime(2026, 11, 12, tzinfo=timezone.utc),
            product="tech_connector",
            app_major_version="6",
            device_id_hash=DEVICE_ID,
        ),
    )

    assert decision.allowed is True
    assert decision.code == "allowed"


def test_testing_grant_authorizes_the_bundled_official_tools():
    claims = EntitlementClaims.from_payload(_testing_entitlement_payload())

    decision = evaluate_product_access(claims, OFFICIAL_TOOLS_PRODUCT_ID)

    assert decision.allowed is True
    assert decision.code == "allowed"
