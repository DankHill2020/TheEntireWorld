from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

from tech_connector.services.remote_mobile_server import RemoteMobileServer


class _CommandServiceStub:
    def execute(self, command: str, payload=None):
        return {"ok": True, "command": command, "payload": payload or {}}

    def screen_png_bytes(self, _target: str):
        return b""


class RemoteMobilePairingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.apk_path = Path(self.temp_dir.name) / "TechConnector-Mobile.apk"
        self.apk_path.write_bytes(b"official-apk-test-payload")
        self.server = RemoteMobileServer(
            _CommandServiceStub(), host="127.0.0.1", port=0, mobile_apk_path=self.apk_path,
        )
        self.server.start()

    def tearDown(self):
        self.server.stop()
        self.temp_dir.cleanup()

    def _json(self, path: str, *, token: str = "", body=None):
        base = self.server.base_url.rstrip("/")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        if token:
            headers["X-AI-Studio-Token"] = token
        request = Request(f"{base}{path}", data=data, headers=headers)
        with urlopen(request, timeout=3) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_pairing_url_uses_short_lived_code_instead_of_master_token(self):
        parsed = urlparse(self.server.pairing_url)
        query = parse_qs(parsed.query)
        self.assertIn("pair", query)
        self.assertNotIn("token", query)
        self.assertNotIn(self.server.token, self.server.pairing_url)

        with urlopen(self.server.pairing_qr_url, timeout=3) as response:
            pairing_page = response.read().decode("utf-8")
        self.assertIn("Scan this pairing code", pairing_page)
        self.assertIn("/pair.svg?token=", pairing_page)

    def test_discovery_is_public_but_status_requires_authentication(self):
        status, discovery = self._json("/api/discovery")
        self.assertEqual(status, 200)
        self.assertEqual(discovery["service"], "tech-connector")
        with self.assertRaises(HTTPError) as error:
            self._json("/api/status")
        self.assertEqual(error.exception.code, 401)

    def test_mobile_client_exposes_companion_navigation_and_any_network_status(self):
        with urlopen(self.server.base_url, timeout=3) as response:
            page = response.read().decode("utf-8")
        self.assertIn('id="companionShell"', page)
        self.assertIn('data-companion-view="library"', page)
        self.assertIn('id="projectLibraryList"', page)
        self.assertIn('data-action="refresh-library-index"', page)
        self.assertIn('data-companion-view="jobs"', page)
        self.assertIn('data-companion-view="control"', page)
        self.assertIn('data-companion-view="inbox"', page)
        self.assertIn('data-companion-view="devices"', page)
        with urlopen(f"{self.server.base_url}app.js", timeout=3) as response:
            client_script = response.read().decode("utf-8")
        self.assertIn("Available over any internet connection", client_script)

    def test_pairing_code_is_single_use_and_issues_authenticated_session(self):
        pairing_code = parse_qs(urlparse(self.server.pairing_url).query)["pair"][0]
        status, paired = self._json(
            "/api/pairing/exchange",
            body={"pairing_code": pairing_code},
        )
        self.assertEqual(status, 200)
        self.assertTrue(paired["ok"])
        self.assertTrue(paired["token"])

        status, remote_status = self._json("/api/status", token=paired["token"])
        self.assertEqual(status, 200)
        self.assertEqual(remote_status["command"], "retrieve_status")

        with self.assertRaises(HTTPError) as error:
            self._json("/api/pairing/exchange", body={"pairing_code": pairing_code})
        self.assertEqual(error.exception.code, 401)

    def test_download_qr_targets_official_apk_and_apk_requires_authentication(self):
        self.assertIn("TechConnector-Mobile.apk", self.server.download_apk_url)
        with self.assertRaises(HTTPError) as error:
            urlopen(f"{self.server.base_url}download/TechConnector-Mobile.apk", timeout=3)
        self.assertEqual(error.exception.code, 401)

        with urlopen(self.server.download_apk_url, timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get_content_type(), "application/vnd.android.package-archive")
            self.assertEqual(response.read(), b"official-apk-test-payload")

    def test_download_qr_can_target_public_https_apk_on_any_network(self):
        server = RemoteMobileServer(
            _CommandServiceStub(),
            host="127.0.0.1",
            port=0,
            public_mobile_apk_url="https://theentireworld.net/downloads/TechConnector-Mobile.apk",
        )
        server.start()
        try:
            self.assertEqual(
                server.download_apk_url,
                "https://theentireworld.net/downloads/TechConnector-Mobile.apk",
            )
            with urlopen(server.download_qr_url, timeout=3) as response:
                svg = response.read().decode("utf-8")
            self.assertIn("<svg", svg)
        finally:
            server.stop()

    def test_pairing_page_identifies_remote_sessions_as_any_network(self):
        self.server.pairing_target_url = (
            "https://theentireworld.net/m.html#"
            "p=abcdefghijklmnopqrstuv&k=abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNO12"
        )
        with urlopen(self.server.pairing_qr_url, timeout=3) as response:
            page = response.read().decode("utf-8")
        self.assertIn("ANY-NETWORK PAIRING READY", page)
        self.assertIn("different Wi-Fi or cellular connections", page)
        with urlopen(
            f"{self.server.base_url}pair.svg?token={self.server.token}", timeout=3,
        ) as response:
            self.assertIn("<svg", response.read().decode("utf-8"))

    def test_public_apk_url_rejects_non_https_or_credentialed_urls(self):
        for unsafe_url in (
            "http://theentireworld.net/TechConnector-Mobile.apk",
            "https://user:password@theentireworld.net/TechConnector-Mobile.apk",
        ):
            server = RemoteMobileServer(
                _CommandServiceStub(),
                host="127.0.0.1",
                port=0,
                public_mobile_apk_url=unsafe_url,
            )
            self.assertNotEqual(server.download_apk_url, unsafe_url)
            self.assertTrue(server.download_apk_url.startswith("http://127.0.0.1:0/download/"))


if __name__ == "__main__":
    unittest.main()
