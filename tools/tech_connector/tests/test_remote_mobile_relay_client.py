from __future__ import annotations

import base64
import unittest

from tech_connector.services.remote_mobile_relay_client import AESGCM, RemoteMobileRelayClient


class _CommandService:
    def __init__(self):
        self.calls = []

    def execute(self, command, payload=None):
        self.calls.append((command, payload or {}))
        return {"ok": True, "command": command, "payload": payload or {}}

    def screen_png_bytes(self, target):
        return b"png:" + target.encode("utf-8")


class _AppService:
    def __init__(self):
        self.command_service = _CommandService()


class RemoteMobileRelayClientTests(unittest.TestCase):
    def setUp(self):
        self.app = _AppService()
        self.client = RemoteMobileRelayClient(
            self.app, base_url="https://relay.example.test",
        )

    def test_rejects_insecure_relay_url(self):
        with self.assertRaises(ValueError):
            RemoteMobileRelayClient(self.app, base_url="http://relay.example.test")

    def test_dispatches_status_and_command_through_existing_command_service(self):
        status = self.client._dispatch({"method": "GET", "path": "/api/status"})
        command = self.client._dispatch({
            "method": "POST",
            "path": "/api/command",
            "body": {"command": "list_jobs", "payload": {"limit": 5}},
        })

        self.assertEqual(status["status"], 200)
        self.assertEqual(status["body"]["command"], "retrieve_status")
        self.assertEqual(command["body"]["command"], "list_jobs")
        self.assertIn(("list_jobs", {"limit": 5}), self.app.command_service.calls)

    def test_dispatches_screen_capture_as_base64_without_writing_to_disk(self):
        response = self.client._dispatch({
            "method": "GET", "path": "/api/screen.png?target=maya",
        })

        self.assertEqual(response["content_type"], "image/png")
        self.assertEqual(base64.b64decode(response["body"]), b"png:maya")

    def test_end_to_end_envelope_authenticates_and_hides_payload(self):
        if AESGCM is None:
            self.skipTest("cryptography is not installed in this lightweight test interpreter")
        self.client._encryption_key = b"k" * 32
        source = {"method": "GET", "path": "/api/status", "body": None}

        encrypted = self.client._encrypt(source)

        self.assertNotIn("/api/status", encrypted["ciphertext"])
        self.assertEqual(self.client._decrypt(encrypted), source)
        replacement = "A" if encrypted["ciphertext"][-1] != "A" else "B"
        encrypted["ciphertext"] = encrypted["ciphertext"][:-1] + replacement
        with self.assertRaises(RuntimeError):
            self.client._decrypt(encrypted)


if __name__ == "__main__":
    unittest.main()
