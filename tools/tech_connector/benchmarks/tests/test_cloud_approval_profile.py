import tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tech_connector.services.project_edit_workflow_part_10 import _ProjectEditWorkflowRunner


class CloudApprovalProfileTests(unittest.TestCase):
    def test_approved_fast_path_preserves_a_copy_of_execution_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            settings={"code_prompt_depth":"fast","model_source_mode":"auto_with_local_fallback"}
            runner=_ProjectEditWorkflowRunner("Edit task.py",project_root=temp,active_path="",selected_model="openai:gpt-6.1-sol",settings=settings,timeout=90,dry_run=True,max_attempts=2,status_callback=None,approved_plan_id="a"*64,plan_only=False,original_prompt="Edit task.py")
            route=SimpleNamespace(cloud_active=True,provider="openai",transport="account",model="gpt-6.1-sol")
            cached={"implementation_plan":{},"manifest":[{"path":"task.py"}],"requirement_ledger":[]}
            with patch("tech_connector.services.llm_router_service.resolve_llm_provider_route",return_value=route),patch("tech_connector.services.implementation_plan_quality_service.load_approved_plan_candidate",return_value=cached),patch("tech_connector.services.project_edit_codex_preview_service.try_codex_cloud_preview",return_value=None) as preview:
                runner._try_approved_codex_fast_path()
            staged=preview.call_args.args[0]
            self.assertEqual("fast",staged.settings["code_prompt_depth"])
            staged.settings["code_prompt_depth"]="deep"
            self.assertEqual("fast",settings["code_prompt_depth"])
