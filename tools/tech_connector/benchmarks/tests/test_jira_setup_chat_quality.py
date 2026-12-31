"""Regression coverage for secure, concise Jira setup from chat."""

from unittest import TestCase
from unittest.mock import MagicMock, patch

from reasoning_runtime.engine.request_context import RequestContext
from tech_connector.app.main_window_chat_capability_mixin import MainWindowChatCapabilityMixin
from tech_connector.app.main_window_chat_runtime import MainWindowChatRuntimeMixin
from tech_connector.engine.request_engine import RequestEngine


class JiraSetupChatQualityTest(TestCase):
    def test_setup_request_opens_login_without_asking_for_chat_credentials(self):
        engine = RequestEngine(runtime_kernel=object(), settings={})

        result = engine._fast_atlassian_setup_request(
            RequestContext(text="@Jira. set up")
        )

        self.assertIsNotNone(result)
        self.assertEqual("answer", result.action)
        self.assertEqual("atlassian", result.metadata["open_connected_account"])
        self.assertIn("opened Jira sign-in settings", result.text)
        self.assertNotIn("password", result.text.casefold())
        self.assertNotIn("provide", result.text.casefold())
        self.assertNotIn("paste", result.text.casefold())

    def test_jira_url_prefills_site_and_project_then_opens_missing_login(self):
        url = (
            "https://theentireworldstudios.atlassian.net/jira/software/"
            "projects/KAN/list?jql=project%20%3D%20KAN"
        )
        engine = RequestEngine(runtime_kernel=object(), settings={})
        saved = {}

        with patch(
            "tech_connector.services.settings_service.load_settings",
            return_value={},
        ), patch(
            "tech_connector.services.settings_service.save_settings",
            side_effect=lambda values: saved.update(values),
        ):
            result = engine._fast_atlassian_url_setup(RequestContext(text=url))

        self.assertEqual("KAN", result.metadata["project_key"])
        self.assertEqual(
            "https://theentireworldstudios.atlassian.net",
            result.metadata["site_url"],
        )
        self.assertEqual("KAN", saved["jira_project_key"])
        self.assertEqual("atlassian", result.metadata["open_connected_account"])
        self.assertNotIn("credentials", result.text.casefold())

    def test_connected_account_skips_login_window_for_url_setup(self):
        engine = RequestEngine(
            runtime_kernel=object(),
            settings={
                "atlassian_email": "artist@example.com",
                "atlassian_api_token": "stored-locally",
            },
        )
        with patch(
            "tech_connector.services.settings_service.load_settings",
            return_value={},
        ), patch("tech_connector.services.settings_service.save_settings"):
            result = engine._fast_atlassian_url_setup(
                RequestContext(text="Connect Jira using https://studio.atlassian.net/browse/ART-12")
            )

        self.assertEqual("", result.metadata["open_connected_account"])
        self.assertIn("ready", result.text.casefold())

    def test_connected_account_skips_login_window_for_setup_command(self):
        engine = RequestEngine(
            runtime_kernel=object(),
            settings={
                "atlassian_site_url": "https://studio.atlassian.net",
                "atlassian_email": "artist@example.com",
                "atlassian_api_token": "stored-locally",
            },
        )

        result = engine._fast_atlassian_setup_request(
            RequestContext(text="@Jira set up")
        )

        self.assertEqual("", result.metadata["open_connected_account"])
        self.assertIn("already connected", result.text.casefold())

    def test_ui_action_prefills_settings_and_opens_dialog_on_qt_queue(self):
        class Harness(MainWindowChatCapabilityMixin):
            pass

        harness = Harness()
        harness.settings = {}
        harness.service = MagicMock()
        harness.show_atlassian_settings_dialog = MagicMock()

        with patch(
            "tech_connector.app.main_window_chat_capability_mixin.QTimer.singleShot",
            side_effect=lambda _delay, callback: callback(),
        ):
            harness._apply_engine_ui_action({
                "open_connected_account": "atlassian",
                "atlassian_prefill": {
                    "atlassian_site_url": "https://studio.atlassian.net",
                    "jira_project_key": "ART",
                },
            })

        self.assertEqual("ART", harness.settings["jira_project_key"])
        harness.service.save_settings.assert_called_once_with(harness.settings)
        harness.show_atlassian_settings_dialog.assert_called_once_with()

    def test_background_observer_stays_out_of_chat_when_details_are_hidden(self):
        class Harness(MainWindowChatRuntimeMixin):
            def show_activity_details_enabled(self):
                return False

        harness = Harness()
        harness._prompt_progress_observers = {
            "main": {
                "active": True,
                "started_at": 1.0,
                "stage_started_at": 1.0,
                "last_event_at": 1.0,
                "last_chat_update_at": 0.0,
                "last_message": "Understanding your request",
                "last_human_stage": "",
                "label": "prompt request",
            }
        }
        harness.append = MagicMock()

        with patch(
            "tech_connector.app.main_window_chat_runtime.time.time",
            return_value=100.0,
        ):
            harness._tick_prompt_progress_observers()

        harness.append.assert_not_called()


if __name__ == "__main__":
    import unittest

    unittest.main()
