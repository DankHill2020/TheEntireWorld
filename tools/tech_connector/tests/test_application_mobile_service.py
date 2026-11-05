from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from tech_connector.services.application_service import ApplicationService


class ApplicationMobileServiceTests(unittest.TestCase):
    def test_legacy_loopback_setting_is_migrated_for_phone_access(self):
        service = ApplicationService.__new__(ApplicationService)
        service.remote_mobile_server = None
        service.command_service = object()
        service.settings = {
            "remote_mobile_host": "127.0.0.1",
            "remote_mobile_port": 8765,
            "remote_mobile_apk_url": "https://theentireworld.net/downloads/TechConnector-Mobile.apk",
        }
        service.save_settings = MagicMock()

        server = MagicMock()
        server.start.return_value = "http://192.168.1.20:8765/"
        with patch(
            "tech_connector.services.remote_mobile_server.RemoteMobileServer",
            return_value=server,
        ) as server_type:
            url = service.start_remote_mobile_server()

        self.assertEqual(url, "http://192.168.1.20:8765/")
        self.assertEqual(server_type.call_args.kwargs["host"], "0.0.0.0")
        self.assertEqual(service.settings["remote_mobile_host"], "0.0.0.0")
        service.save_settings.assert_called_once_with()

    def test_explicit_loopback_host_is_preserved_for_diagnostics(self):
        service = ApplicationService.__new__(ApplicationService)
        service.remote_mobile_server = None
        service.command_service = object()
        service.settings = {"remote_mobile_host": "0.0.0.0", "remote_mobile_port": 8765}
        service.save_settings = MagicMock()

        server = MagicMock()
        server.start.return_value = "http://127.0.0.1:8765/"
        with patch(
            "tech_connector.services.remote_mobile_server.RemoteMobileServer",
            return_value=server,
        ) as server_type:
            service.start_remote_mobile_server(host="127.0.0.1")

        self.assertEqual(server_type.call_args.kwargs["host"], "127.0.0.1")
        service.save_settings.assert_not_called()

    def test_legacy_relay_hostname_migrates_to_working_https_origin(self):
        service = ApplicationService.__new__(ApplicationService)
        service.remote_mobile_relay = None
        service.remote_mobile_server = None
        service.settings = {
            "remote_mobile_relay_enabled": True,
            "remote_mobile_relay_url": "https://relay.theentireworld.net",
        }
        service.save_settings = MagicMock()

        relay = MagicMock()
        relay.start.return_value = "https://theentireworld.net/mobile/index.html#relay_session=test"
        with patch(
            "tech_connector.services.remote_mobile_relay_client.RemoteMobileRelayClient",
            return_value=relay,
        ) as relay_type:
            pairing_url = service.start_remote_mobile_relay()

        self.assertIn("relay_session=test", pairing_url)
        self.assertEqual(
            relay_type.call_args.kwargs["base_url"],
            "https://theentireworld.net/v1/mobile-relay/index.php",
        )
        self.assertEqual(
            service.settings["remote_mobile_relay_url"],
            "https://theentireworld.net/v1/mobile-relay/index.php",
        )
        service.save_settings.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
