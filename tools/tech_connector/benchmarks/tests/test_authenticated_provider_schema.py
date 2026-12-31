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


    def test_account_counts_only_usage_events_and_isolates_calls(self):
        from subprocess import CompletedProcess

        rows = [
            {"type": "item.completed", "item": {"type": "agent_message", "text": "ok"},
             "usage": {"input_tokens": 9999}},
            {"type": "turn.completed", "usage": {"input_tokens": 81, "cached_input_tokens": 24,
                                                  "output_tokens": 15, "reasoning_output_tokens": 6}},
        ]
        response = CompletedProcess([], 0, stdout="\n".join(map(json.dumps, rows)))
        with patch.object(provider.subprocess, "run", return_value=response), provider.collect_cloud_usage() as usage:
            self.assertEqual("ok", provider._run_provider(["client"], prompt_input="test", timeout=1))
            self.assertEqual(rows[1]["usage"], usage)
            with provider.collect_cloud_usage() as isolated:
                provider.record_cloud_usage({"usage": {"input_tokens": -1, "output_tokens": True}})
                self.assertEqual({}, isolated)
            self.assertEqual(rows[1]["usage"], usage)

    def test_cloud_adapters_report_observed_counts_only(self):
        samples = [
            ({"usage": {"input_tokens": 15, "output_tokens": 3, "input_tokens_details": {"cached_tokens": 8}}},
             {"input_tokens": 15, "output_tokens": 3, "cached_input_tokens": 8}),
            ({"usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 0, "thoughtsTokenCount": 2}},
             {"input_tokens": 5, "output_tokens": 0, "reasoning_output_tokens": 2}),
            ({"usage": {"input_tokens": 4, "cache_read_input_tokens": 10}},
             {"input_tokens": 4, "cached_input_tokens": 10}),
        ]
        for response, expected in samples:
            with self.subTest(response=response), provider.collect_cloud_usage() as usage:
                provider.record_cloud_usage(response)
                self.assertEqual(expected, usage)


if __name__ == "__main__":
    unittest.main()
