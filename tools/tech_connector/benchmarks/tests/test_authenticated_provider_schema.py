"""Account-backed models receive the same structured response contract."""

import json
import unittest
from unittest.mock import patch

from tech_connector.services import authenticated_provider_service as provider


class AuthenticatedProviderSchemaTests(unittest.TestCase):
    def test_codex_cli_prompt_contains_required_json_schema(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "root_cause": {"type": "string"},
                "algorithm_steps": {"type": "array", "items": {"type": "string"}},
                "postconditions": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["root_cause", "algorithm_steps", "postconditions"],
            "additionalProperties": False,
        }
        with (
            patch.object(provider, "resolve_provider_executable", return_value="codex"),
            patch.object(provider, "_run_provider", return_value="{}") as run,
        ):
            provider.query_account_provider(
                "openai", "gpt-6.1-sol", "Diagnose bake_frames.",
                "Return a bounded repair plan.", schema, 60,
            )
        prompt = run.call_args.kwargs["prompt_input"]
        self.assertIn("Required JSON schema", prompt)
        self.assertIn(json.dumps(schema, separators=(",", ":")), prompt)
        self.assertIn("Do not edit files or run tools", prompt)
        self.assertIn("Diagnose bake_frames.", prompt)


if __name__ == "__main__":
    unittest.main()
