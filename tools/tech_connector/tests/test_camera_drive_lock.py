"""Headless checks for continuous DCC camera drive scheduling."""

import unittest

from tech_connector.ui.dcc_viewer.camera_adapter_code_service import camera_drive_needs_update


class CameraDriveLockTests(unittest.TestCase):
    def test_camera_motion_sends_without_waiting_for_keepalive(self):
        self.assertTrue(camera_drive_needs_update("old", "new", 10.0, 10.1, 1.5))

    def test_unchanged_camera_waits_until_keepalive(self):
        self.assertFalse(camera_drive_needs_update("same", "same", 10.0, 11.4, 1.5))
        self.assertTrue(camera_drive_needs_update("same", "same", 10.0, 11.5, 1.5))

    def test_new_connection_is_sent_even_without_prior_timestamp(self):
        self.assertTrue(camera_drive_needs_update("same", "same", 0.0, 1.0, 1.5))


if __name__ == "__main__":
    unittest.main()
