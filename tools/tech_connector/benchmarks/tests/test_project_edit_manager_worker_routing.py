"""An optional manager model routes only reasoning stages."""

import unittest
import tempfile
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch
from types import SimpleNamespace

from reasoning_runtime.engine.request_context import RequestContext
from tech_connector.engine.providers import TargetDiscoveryEditProvider
from tech_connector.app.main_window_chat_capability_mixin import MainWindowChatCapabilityMixin
from tech_connector.services.project_edit_agent_service import (
    ProjectEditPromptStage,
    model_for_project_edit_stage,
)
from tech_connector.services.project_edit.workflow import model_requests as workflow
from tech_connector.services import llm_router_service as router


def stage(tier: str) -> ProjectEditPromptStage:
    return ProjectEditPromptStage(
        key="routing_probe",
        label="Routing probe",
        system_prompt="Answer briefly.",
        user_prompt="Respond with ok.",
        model_tier=tier,
    )


class ProjectEditManagerWorkerRoutingTests(unittest.TestCase):
    def test_composer_opt_in_is_carried_across_preparation_then_reset(self) -> None:
        window = MainWindowChatCapabilityMixin()
        window.codex_manager_for_prompt_checkbox = MagicMock()
        window.codex_manager_for_prompt_checkbox.isChecked.return_value = True
        window.set_live_process = MagicMock()
        window._log_ui_diagnostic = MagicMock()
        window.handle_engine_activity = MagicMock()
        window._append_runtime_error = MagicMock()
        window.on_intelligence_engine_result = MagicMock()
        worker = MagicMock()
        base_context = RequestContext(text="Fix code")
        with (
            patch("tech_connector.engine.snapshot_from_window", return_value=base_context),
            patch("tech_connector.engine.RequestPreparationWorker", return_value=worker) as create,
        ):
            window.start_intelligence_engine_request("Fix code")
            first_context = create.call_args.args[0]
            self.assertTrue(first_context.extras["codex_manager_for_request"])
            window.codex_manager_for_prompt_checkbox.setChecked.assert_called_once_with(False)
            window.codex_manager_for_prompt_checkbox.isChecked.return_value = False
            window.start_intelligence_engine_request("Fix code", {"provider": "target_discovery"})
            resumed_context = create.call_args.args[0]
            self.assertTrue(resumed_context.extras["codex_manager_for_request"])
            window.start_intelligence_engine_request("Another request")
            next_context = create.call_args.args[0]
            self.assertNotIn("codex_manager_for_request", next_context.extras)

    def test_one_prompt_opt_in_reaches_project_edit_without_saving(self) -> None:
        fake_workflow = SimpleNamespace(
            ok=True, status="preview_ok", approval_id="", implementation_plan={}, timings=[],
            candidate="", errors=[], preview=None,
            readiness_snapshot=lambda: {"ready": True, "summary": "Ready"},
        )
        with tempfile.TemporaryDirectory() as root:
            context = RequestContext(
                text="Fix the selected function", project_roots=(root,),
                current_file_path=str(Path(root) / "example.py"),
                model="ollama:qwen2.5-coder:7b",
                extras={"codex_manager_for_request": True},
            )
            saved_settings = {"project_edit_manager_model": ""}
            with (
                patch(
                    "tech_connector.services.settings_service.load_settings",
                    return_value=saved_settings,
                ),
                patch(
                    "tech_connector.services.project_edit_workflow_service."
                    "run_multi_file_project_edit_workflow",
                    return_value=fake_workflow,
                ) as run_workflow,
            ):
                TargetDiscoveryEditProvider().handle(context, lambda *_args: None)
        self.assertEqual(
            run_workflow.call_args.kwargs["settings"]["project_edit_manager_model"],
            "openai:gpt-6.1-sol",
        )
        self.assertEqual(saved_settings["project_edit_manager_model"], "")
        self.assertEqual(
            run_workflow.call_args.kwargs["selected_model"],
            "ollama:qwen2.5-coder:7b",
        )

    def test_opt_in_manager_keeps_local_code_worker(self) -> None:
        settings = {
            "project_edit_manager_model": "anthropic:claude-example",
            "model_source_mode": "local_only",
        }
        self.assertEqual(
            model_for_project_edit_stage(
                stage("local_reasoning"), settings,
                selected_model="ollama:qwen2.5-coder:7b",
            ),
            "anthropic:claude-example",
        )
        self.assertEqual(
            model_for_project_edit_stage(
                stage("local_code"), settings,
                selected_model="ollama:qwen2.5-coder:7b",
            ),
            "qwen2.5-coder:7b",
        )

    def test_default_keeps_selected_model_for_every_stage(self) -> None:
        self.assertEqual(
            model_for_project_edit_stage(
                stage("local_reasoning"), {},
                selected_model="ollama:qwen2.5-coder:7b",
            ),
            "qwen2.5-coder:7b",
        )

    def test_local_manager_uses_explicit_local_route(self) -> None:
        settings = {"project_edit_manager_model": "ollama:qwen3.5:4b"}
        with patch.object(workflow, "generate_llm_response", return_value="ok") as generate:
            workflow._query_stage(
                stage("local_plan"),
                selected_model="ollama:qwen2.5-coder:7b",
                settings=settings,
                timeout=20,
            )
        self.assertEqual(generate.call_args.kwargs["model"], "qwen3.5:4b")
        self.assertEqual(generate.call_args.kwargs["provider_route"].provider, "ollama")

    def test_cloud_manager_uses_cloud_route_without_calling_provider(self) -> None:
        settings = {
            "project_edit_manager_model": "anthropic:claude-example",
            "model_source_mode": "local_only",
        }
        route = workflow.LLMProviderRoute(
            provider="anthropic", model="claude-example",
            cloud_active=True, transport="api",
        )
        with (
            patch.object(workflow, "resolve_llm_provider_route", return_value=route) as resolve,
            patch.object(workflow, "generate_llm_response", return_value="ok") as generate,
        ):
            workflow._query_stage(
                stage("local_reasoning"),
                selected_model="ollama:qwen2.5-coder:7b",
                settings=settings,
                timeout=20,
            )
        self.assertEqual(resolve.call_args.args[0], "anthropic:claude-example")
        self.assertEqual(resolve.call_args.args[1]["model_source_mode"], "cloud_locked")
        self.assertEqual(settings["model_source_mode"], "local_only")
        self.assertEqual(generate.call_args.kwargs["model"], "anthropic:claude-example")
        self.assertIs(generate.call_args.kwargs["provider_route"], route)
        self.assertTrue(generate.call_args.kwargs["allow_cloud_fallback"])
        self.assertEqual(
            generate.call_args.kwargs["local_fallback_model"],
            "qwen2.5-coder:7b",
        )

    def test_unconnected_cloud_manager_runs_selected_local_worker(self) -> None:
        settings = {
            "project_edit_manager_model": "anthropic:claude-example",
            "model_source_mode": "local_only",
        }
        fallback = workflow.LLMProviderRoute(
            provider="ollama", model="qwen3.5:4b", cloud_active=False,
        )
        with (
            patch.object(workflow, "resolve_llm_provider_route", return_value=fallback),
            patch.object(workflow, "generate_llm_response", return_value="ok") as generate,
        ):
            response, timing = workflow._query_stage(
                stage("local_plan"),
                selected_model="ollama:qwen2.5-coder:7b",
                settings=settings,
                timeout=20,
            )
        self.assertEqual(response, "ok")
        self.assertEqual(timing["model"], "qwen2.5-coder:7b")
        self.assertEqual(timing["manager_fallback_reason"], "manager_not_connected")
        self.assertEqual(timing["call_error"], "")
        self.assertEqual(generate.call_args.kwargs["model"], "qwen2.5-coder:7b")
        self.assertEqual(generate.call_args.kwargs["provider_route"].provider, "ollama")
        self.assertFalse(generate.call_args.kwargs["allow_cloud_fallback"])

    def test_connected_manager_transport_failure_falls_back_to_local(self) -> None:
        cloud_route = router.LLMProviderRoute(
            provider="openai", model="gpt-6.1-sol",
            cloud_active=True, transport="account",
        )
        def local_answer(model, *_args, **_kwargs):
            router._INFERENCE_METRICS_BY_THREAD[threading.get_ident()] = {
                "model": model,
            }
            return "local answer"

        with (
            patch(
                "tech_connector.services.settings_service.load_settings",
                return_value={"fallback_general_model": "qwen3.5:4b"},
            ),
            patch(
                "tech_connector.services.authenticated_provider_service.query_account_provider",
                side_effect=OSError("network unavailable"),
            ),
            patch.object(router, "_query_ollama", side_effect=local_answer) as local,
        ):
            response = router.generate_llm_response(
                "openai:gpt-6.1-sol", "Respond with ok.",
                provider_route=cloud_route, allow_cloud_fallback=True,
                local_fallback_model="qwen2.5-coder:7b",
                timeout=20, _queue_bypass=True,
            )
        self.assertEqual(response, "local answer")
        self.assertEqual(local.call_args.args[0], "qwen2.5-coder:7b")
        metrics = router.pop_last_inference_metrics()
        self.assertEqual(metrics["model"], "qwen2.5-coder:7b")
        self.assertEqual(metrics["fallback_from"], "openai:gpt-6.1-sol")

    def test_manager_timing_names_actual_local_model_after_cloud_failure(self) -> None:
        route = workflow.LLMProviderRoute(
            provider="openai", model="gpt-6.1-sol",
            cloud_active=True, transport="account",
        )
        with (
            patch.object(workflow, "resolve_llm_provider_route", return_value=route),
            patch.object(workflow, "generate_llm_response", return_value="READY"),
            patch.object(
                router, "pop_last_inference_metrics",
                return_value={
                    "model": "qwen2.5-coder:7b",
                    "fallback_from": "openai:gpt-6.1-sol",
                },
            ),
        ):
            response, timing = workflow._query_stage(
                stage("local_plan"),
                selected_model="ollama:qwen2.5-coder:7b",
                settings={"project_edit_manager_model": "openai:gpt-6.1-sol"},
                timeout=20,
            )
        self.assertEqual(response, "READY")
        self.assertEqual(timing["model"], "qwen2.5-coder:7b")
        self.assertEqual(timing["manager_fallback_reason"], "manager_transport_failure")


if __name__ == "__main__":
    unittest.main()
