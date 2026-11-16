"""Website release discovery and version comparison tests."""

from __future__ import annotations

import io
import json
import unittest

from tech_connector.services.release_update_service import (
    PublishedRelease,
    ReleaseUpdateCheck,
    WebsiteReleaseChecker,
    is_newer_version,
    should_notify_about_release,
)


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

    def test_background_notice_is_emitted_once_per_available_version(self) -> None:
        result = ReleaseUpdateCheck(
            ok=True,
            installed_version="v6.7-beta.16",
            release=PublishedRelease("v6.7-beta.17", (), "https://example.test/download"),
            update_available=True,
        )
        self.assertTrue(should_notify_about_release(result, "v6.7-beta.16"))
        self.assertFalse(should_notify_about_release(result, "v6.7-beta.17"))

    def test_background_notice_ignores_failures_and_current_releases(self) -> None:
        failed = ReleaseUpdateCheck(ok=False, installed_version="v6.7-beta.16")
        current = ReleaseUpdateCheck(
            ok=True,
            installed_version="v6.7-beta.16",
            release=PublishedRelease("v6.7-beta.16", (), "https://example.test/download"),
            update_available=False,
        )
        self.assertFalse(should_notify_about_release(failed))
        self.assertFalse(should_notify_about_release(current))


if __name__ == "__main__":
    unittest.main()
