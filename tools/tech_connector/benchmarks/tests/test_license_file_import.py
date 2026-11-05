"""Headless checks for the signed license-file import boundary."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from tech_connector.licensing.context import LicensingContext


class LicenseFileImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "grant.tclicense"
        self.context = object.__new__(LicensingContext)
        self.context.cache_verified_token = Mock(return_value="verified claims")

    def test_single_token_uses_existing_verification_and_cache(self) -> None:
        self.path.write_text("header.payload.signature\n", encoding="utf-8")
        self.assertEqual(self.context.import_entitlement_file(self.path), "verified claims")
        self.context.cache_verified_token.assert_called_once_with("header.payload.signature", now=None)

    def test_multiple_tokens_and_oversized_files_are_rejected_before_cache(self) -> None:
        for content in ("first.token.signature\nsecond.token.signature", "x" * (64 * 1024 + 1)):
            with self.subTest(length=len(content)):
                self.path.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.context.import_entitlement_file(self.path)
        self.context.cache_verified_token.assert_not_called()

    def test_signature_failure_is_not_converted_to_success(self) -> None:
        self.path.write_text("untrusted.token.signature", encoding="utf-8")
        self.context.cache_verified_token.side_effect = ValueError("invalid signature")
        with self.assertRaisesRegex(ValueError, "invalid signature"):
            self.context.import_entitlement_file(self.path)


if __name__ == "__main__":
    unittest.main()
