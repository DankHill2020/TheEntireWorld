"""Codex login and query must use the same persistent profile."""

import os
from pathlib import Path
import unittest
from unittest.mock import patch

from tech_connector.services import authenticated_provider_service as provider


class AuthenticatedProviderProfileTests(unittest.TestCase):
    def test_default_codex_home_uses_user_profile(self) -> None:
        with patch.dict(os.environ, {"USERPROFILE": r"C:\Users\Example"}, clear=True):
            environment = provider._provider_environment("openai")
        if os.name == "nt":
            self.assertEqual(environment["CODEX_HOME"], r"C:\Users\Example\.codex")
        else:
            self.assertEqual(environment["CODEX_HOME"], str(Path.home() / ".codex"))

    def test_explicit_codex_home_is_preserved(self) -> None:
        with patch.dict(os.environ, {"CODEX_HOME": r"D:\CustomCodex"}):
            self.assertEqual(provider._provider_environment("openai")["CODEX_HOME"],
                             r"D:\CustomCodex")

    def test_status_and_request_share_environment(self) -> None:
        with (
            patch.object(provider, "resolve_provider_executable", return_value="codex"),
            patch.object(provider.subprocess, "run") as run,
        ):
            run.return_value.returncode = 0
            provider.provider_account_status("openai", refresh=True)
            status_home = run.call_args.kwargs["env"]["CODEX_HOME"]
        with (
            patch.object(provider, "resolve_provider_executable", return_value="codex"),
            patch.object(provider, "_run_provider", return_value="{}") as query,
        ):
            provider.query_account_provider("openai", "gpt-6.1-sol", "Plan safely", None,
                                            "json", 5)
            query_home = query.call_args.kwargs["env"]["CODEX_HOME"]
        self.assertEqual(status_home, query_home)


if __name__ == "__main__":
    unittest.main()
