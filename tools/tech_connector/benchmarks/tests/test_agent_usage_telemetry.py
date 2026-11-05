import unittest
from tech_connector.services.project_edit_codex_preview_service import _agent_usage


class AgentUsageTelemetryTests(unittest.TestCase):
    def test_reported_usage_survives_and_malformed_events_are_ignored(self):
        text='not json\n{"type":"item.completed","item":{"text":"private prompt"}}\n{"type":"turn.completed","usage":{"input_tokens":120,"cached_input_tokens":70,"output_tokens":22}}'
        self.assertEqual({"input_tokens":120,"cached_input_tokens":70,"output_tokens":22},_agent_usage(text))
    def test_unknown_or_invalid_counters_are_not_estimated(self):
        self.assertEqual({},_agent_usage('{"type":"turn.completed","usage":{"input_tokens":true,"output_tokens":-1,"private":"data"}}'))
