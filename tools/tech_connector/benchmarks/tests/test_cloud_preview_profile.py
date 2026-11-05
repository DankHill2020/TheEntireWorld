"""Cloud project edits must honor the visible depth preset without changing model."""
import json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tech_connector.services import project_edit_codex_preview_service as service


class CloudPreviewProfileTests(unittest.TestCase):
    def test_depth_mapping_matches_existing_router_profiles(self):
        for depth,effort in [("fast","low"),("balanced","medium"),("deep","high"),("maximum","max")]:
            self.assertEqual(effort,service._preview_reasoning_options({"code_prompt_depth":depth})["reasoning_effort"])
    def test_agent_command_forwards_effort_and_records_turn_time(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);owner=root/"task.py";owner.write_text("def count():\n    return 1\n")
            executable=root/"codex.exe";executable.write_text("fake")
            workflow=SimpleNamespace(root=str(root),manifest=[{"path":"task.py"}],dry_run=True,approved_plan_id="ok",approval_id="ok",resolved_route=SimpleNamespace(provider="openai",transport="account",cloud_active=True,model="gpt-6.1-sol"),requirement_ledger=[],user_prompt="Change count to return 2",timeout=10,timings=[],implementation_plan={},settings={"code_prompt_depth":"fast"})
            def run(command,**kwargs):
                self.assertIn('model_reasoning_effort="low"',command)
                self.assertEqual("gpt-6.1-sol",command[command.index("--model")+1])
                staged=Path(command[command.index("-C")+1]);(staged/"task.py").write_text("def count() -> int:\n    return 2\n")
                return SimpleNamespace(returncode=0,stdout=json.dumps({"type":"turn.completed"}),stderr="")
            with patch.object(service,"resolve_provider_executable",return_value=str(executable)),patch.object(service,"_provider_environment",return_value={}),patch.object(service.subprocess,"run",side_effect=run):
                result=service.try_codex_cloud_preview(workflow)
            self.assertTrue(result.ok)
            timing=result.timings[-1]
            self.assertEqual("fast",timing["depth"]);self.assertEqual("low",timing["reasoning_effort"])
            self.assertGreaterEqual(timing["agent_turn_ms"],0);self.assertGreaterEqual(timing["staging_ms"],0)
            self.assertEqual("def count():\n    return 1\n",owner.read_text())
