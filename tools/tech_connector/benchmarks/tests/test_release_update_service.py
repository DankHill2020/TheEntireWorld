"""Website release discovery and version comparison tests."""

from __future__ import annotations

import io
import json
import unittest

from tech_connector.services.release_update_service import WebsiteReleaseChecker, is_newer_version


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()


class ReleaseUpdateServiceTests(unittest.TestCase):
    def test_prerelease_versions_compare_numerically(self) -> None:
        self.assertTrue(is_newer_version("6.7-beta.10", "v6.7-beta.3"))
        self.assertFalse(is_newer_version("6.7-beta.2", "v6.7-beta.3"))
        self.assertTrue(is_newer_version("6.7", "v6.7-beta.3"))

    def test_website_metadata_reports_notes_and_download(self) -> None:
        payload = {
            "version": "6.7-beta.4",
            "release_notes": ["Faster startup", "Cleaner chat history"],
            "download_page_url": "https://theentireworld.net/download/",
            "commit": "abc123",
        }

        def opener(_request, timeout=0):
            self.assertGreater(timeout, 0)
            return _Response(json.dumps(payload).encode("utf-8"))

        result = WebsiteReleaseChecker(opener=opener).check("v6.7-beta.3")
        self.assertTrue(result.ok)
        self.assertTrue(result.update_available)
        self.assertEqual(result.release.notes, ("Faster startup", "Cleaner chat history"))
        self.assertEqual(result.release.commit, "abc123")

    def test_missing_version_is_a_clear_failure(self) -> None:
        result = WebsiteReleaseChecker(
            opener=lambda *_args, **_kwargs: _Response(b'{"download_ready": true}')
        ).check("v6.7-beta.3")
        self.assertFalse(result.ok)
        self.assertIn("metadata", result.message.lower())


if __name__ == "__main__":
    unittest.main()
