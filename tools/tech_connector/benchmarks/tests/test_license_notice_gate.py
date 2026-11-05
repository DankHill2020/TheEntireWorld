"""Headless coverage for Community-only startup notice routing."""

from __future__ import annotations

import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tech_connector.app.licensing_gate import ensure_desktop_preflight
from tech_connector.licensing.domain import LicenseMarketSegment


def evaluation(segment=None, *, allowed=True, status="active"):
    claims = (
        SimpleNamespace(license=SimpleNamespace(market_segment=segment, status=status))
        if segment is not None else None
    )
    return SimpleNamespace(
        claims=claims,
        decision=SimpleNamespace(allowed=allowed, reason="test decision", warnings=()),
    )


class FakeService:
    def __init__(self, initial, after_activation=None):
        self.initial = initial
        self.after_activation = after_activation
        self.activated = False
        self.recorded = []
        self.authorized = []
        self.settings = {}

    def development_entitlement_bypass_allowed(self):
        return False

    def evaluate_current_entitlement(self, **_kwargs):
        return self.after_activation if self.activated else self.initial

    def licensing_activation_client(self):
        return object()

    def record_license_acceptance(self, item):
        self.recorded.append(item)

    def authorize_host_bridges(self, item):
        self.authorized.append(item)


class LicenseNoticeGateTests(unittest.TestCase):
    def run_gate(self, service, *, accepts=True):
        prompts = []
        notice = types.ModuleType("tech_connector.app.tos_dialog")
        notice.ensure_tos_accepted = lambda _parent: prompts.append(True) or accepts
        activation = types.ModuleType("tech_connector.app.license_activation_dialog")
        activation.ensure_license_activated = lambda *_args: setattr(service, "activated", True) or True
        with patch.dict(sys.modules, {
            notice.__name__: notice,
            activation.__name__: activation,
        }):
            result = ensure_desktop_preflight(service)
        return result, prompts

    def test_paid_segments_skip_community_notice(self):
        for segment in (
            LicenseMarketSegment.INDIE,
            LicenseMarketSegment.ENTERPRISE,
            LicenseMarketSegment.CUSTOM,
        ):
            with self.subTest(segment=segment):
                service = FakeService(evaluation(segment))
                result, prompts = self.run_gate(service)
                self.assertTrue(result[0])
                self.assertEqual(prompts, [])
                self.assertEqual(len(service.recorded), 1)
                self.assertEqual(len(service.authorized), 1)

    def test_community_notice_precedes_authorization(self):
        service = FakeService(evaluation(LicenseMarketSegment.COMMUNITY))
        result, prompts = self.run_gate(service, accepts=False)
        self.assertFalse(result[0])
        self.assertEqual(len(prompts), 1)
        self.assertEqual(service.recorded, [])
        self.assertEqual(service.authorized, [])

    def test_activation_uses_new_signed_segment(self):
        for segment, prompt_count in (
            (LicenseMarketSegment.INDIE, 0),
            (LicenseMarketSegment.COMMUNITY, 1),
        ):
            with self.subTest(segment=segment):
                service = FakeService(evaluation(allowed=False), evaluation(segment))
                result, prompts = self.run_gate(service)
                self.assertTrue(result[0])
                self.assertEqual(len(prompts), prompt_count)
                self.assertEqual(len(service.authorized), 1)

    def test_active_license_denied_for_project_does_not_reopen_signup(self):
        service = FakeService(evaluation(LicenseMarketSegment.INDIE, allowed=False))
        result, prompts = self.run_gate(service)
        self.assertFalse(result[0])
        self.assertFalse(service.activated)
        self.assertEqual(prompts, [])

    def test_inactive_license_can_open_fallback(self):
        service = FakeService(
            evaluation(LicenseMarketSegment.INDIE, allowed=False, status="inactive"),
            evaluation(LicenseMarketSegment.INDIE),
        )
        result, prompts = self.run_gate(service)
        self.assertTrue(result[0])
        self.assertTrue(service.activated)
        self.assertEqual(prompts, [])


if __name__ == "__main__":
    unittest.main()
