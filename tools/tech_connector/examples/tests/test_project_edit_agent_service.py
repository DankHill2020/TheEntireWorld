from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# Keep the historical service imports available to callers of this test module.
from tech_connector.services.change_history_service import load_change_session, undo_change_session
from tech_connector.services.project_edit_agent_service import (
    apply_project_edit_agent_response,
    apply_project_edit_generated_symbol_repair,
    apply_project_edit_missing_symbol,
    apply_project_edit_syntax_repair,
    build_code_agent_adaptive_plan,
    build_project_edit_agent_request,
    build_project_edit_artifact_file_stages,
    build_project_edit_artifact_manifest_stage,
    build_project_edit_cross_file_failure_notes,
    build_project_edit_requirement_coverage,
    build_project_edit_function_repair_contract,
    build_project_edit_function_repair_plan_stage,
    build_project_edit_function_repair_stage,
    build_project_edit_leaf_candidate,
    build_project_edit_leaf_stage,
    build_project_edit_plan_from_leaf_work_units,
    build_project_edit_model_stages,
    build_project_edit_multi_file_candidate,
    build_project_edit_missing_symbol_stage,
    build_project_edit_repair_stage,
    build_project_edit_syntax_repair_stage,
    compile_project_edit_leaf_work_units,
    complete_project_edit_integration_contract_response,
    compose_project_edit_incremental_manifest_response,
    enforce_project_edit_explicit_cleanup,
    enforce_project_edit_requested_test_contracts,
    extract_project_edit_artifact_requirements,
    format_project_edit_generated_python,
    inspect_project_edit_structured_syntax,
    infer_project_edit_generated_dependencies,
    isolate_project_edit_generated_test_fixture,
    model_for_project_edit_stage,
    normalize_project_edit_async_test_lifecycle,
    parse_project_edit_leaf_source,
    parse_project_edit_artifact_manifest,
    parse_project_edit_generated_file,
    parse_project_edit_function_repair_plan,
    ProjectEditPlan,
    preview_project_edit_agent_response,
    project_edit_artifact_architecture_requires_coder,
    project_edit_file_worker_profile,
    project_edit_file_worker_model_override,
    project_edit_plan_fingerprint,
    project_edit_validation_failure_signature,
    project_edit_leaf_work_units_handoff,
    project_edit_has_core_contract_failure,
    project_edit_preview_error_score,
    render_code_agent_expert_context,
    render_code_agent_adaptive_plan,
    render_grounded_project_edit_handoff,
    render_project_edit_artifact_architecture,
    restore_project_edit_leaf_work_units,
    resolve_project_edit_cross_file_symbols,
    resolve_project_edit_failure_symbol,
    resolve_project_edit_standard_library_symbols,
    remove_project_edit_unused_imports,
    repair_project_edit_duplicate_dependency_symbols,
    select_code_agent_experts,
    ensure_project_edit_requested_docstrings,
    stabilize_project_edit_import_cycles,
    summarize_project_edit_generated_interface,
    validate_project_edit_generated_module_graph,
    validate_project_edit_integration_contract_response,
    render_project_edit_agent_report,
    validate_project_edit_plan_output,
    validate_project_edit_paths,
)
from tech_connector.services.project_service import (
    build_project_edit_target_prompt,
    discover_edit_targets,
    format_edit_target_context,
)

from tech_connector.examples.tests._project_edit_manifest_cases import _ArtifactManifestChecks
from tech_connector.examples.tests._project_edit_source_cases import _GeneratedSourceChecks
from tech_connector.examples.tests._project_edit_repair_cases import _ScopedRepairChecks
from tech_connector.examples.tests._project_edit_preview_cases import _ChangePreviewChecks


class TestProjectEditAgentService(
    _ArtifactManifestChecks,
    _GeneratedSourceChecks,
    _ScopedRepairChecks,
    _ChangePreviewChecks,
    unittest.TestCase,
):
    """Plan edits, select targets, and expose all project-edit checks under their original IDs."""

    ACTIVE_UI_FILE = "C:/depot/tools/custom_qt/custom_widgets.py"

    def _plan_preview_edit(self, request: str) -> ProjectEditPlan:
        """Use the real preview source without depending on a developer's saved index."""
        from functools import partial

        from tech_connector.services.file_index_service import file_index_service

        source = Path(render_project_edit_agent_report.__code__.co_filename).resolve()
        read_snapshot = partial(
            file_index_service.get_bounded_python_snapshot, project_roots=[str(source.parent)]
        )
        index = patch.object(file_index_service, "get_file_snapshot", side_effect=read_snapshot)
        index.start()
        self.addCleanup(index.stop)
        plan = build_project_edit_agent_request(request, active_path=str(source))
        self.assertEqual("explicit_index_snapshot", plan.discovery["evidence_mode"])
        self.assertEqual(source, Path(plan.discovery["best_target"]["path"]).resolve())
        return plan

    def test_explicit_active_edit_reuses_index_snapshot_without_deep_intelligence(self) -> None:
        active = str(Path(__file__).resolve().parents[2] / "services" / "project_edit_agent_service.py")
        snapshot = {
            "path": active,
            "root": str(Path(active).parents[1]),
            "sha1": "a" * 40,
            "symbols": [{
                "kind": "function",
                "name": "preview_project_edit_agent_response",
                "qualname": "preview_project_edit_agent_response",
                "start_line": 100,
                "end_line": 120,
                "source": "def preview_project_edit_agent_response():\n    return None",
            }],
        }
        with patch(
            "tech_connector.services.file_index_service.file_index_service.get_file_snapshot",
            return_value=snapshot,
        ), patch(
            "tech_connector.services.project_edit.generation.requests._build_project_edit_intelligence_packet"
        ) as deep_intelligence:
            plan = build_project_edit_agent_request(
                "In project_edit_agent_service.py, update the preview function and add focused tests.",
                active_path=active,
            )

        deep_intelligence.assert_not_called()
        self.assertEqual("explicit_index_snapshot", plan.discovery["evidence_mode"])
        self.assertEqual("reuse_target_discovery", plan.intelligence_packet["mode"])
        self.assertEqual("a" * 40, plan.discovery["index_revision"])

    def test_build_project_edit_agent_request_includes_adaptive_success_contract(self) -> None:
        plan = build_project_edit_agent_request(
            "Add missing docstrings to rig helper functions",
            active_path="C:/depot/tools/maya_tools/Rigging/create_rig.py",
        )

        self.assertIn("adaptive_planning", [stage["key"] for stage in plan.stages])
        self.assertIn("code_intelligence", [stage["key"] for stage in plan.stages])
        self.assertIn("expert_selection", [stage["key"] for stage in plan.stages])
        self.assertEqual("adaptive_code_agent_v1", plan.adaptive_plan["framework"])
        self.assertTrue(plan.intelligence_packet)
        self.assertTrue(plan.domain_experts)
        self.assertTrue(plan.success_contract)
        self.assertIn("Adaptive code agent execution plan:", plan.model_prompt)
        self.assertIn("Code intelligence packet:", plan.model_prompt)
        self.assertIn("Deterministic IDE-agent steps before model synthesis:", plan.model_prompt)
        self.assertIn("Code/domain expert advisory context:", plan.model_prompt)
        self.assertIn("Reuse existing project functions, classes, services, and helpers", plan.model_prompt)
        self.assertIn("validate, repair, and report", plan.model_prompt)

    def test_project_edit_model_stages_split_plan_and_patch_generation(self) -> None:
        plan = build_project_edit_agent_request(
            "Find a Maya rigging function and build a UI around it.",
            active_path="C:/depot/tools/maya_tools/Rigging/create_rig.py",
        )

        stages = build_project_edit_model_stages(plan)

        self.assertEqual(["target_selection_plan", "patch_generation"], [stage.key for stage in stages])
        self.assertIn("Do not emit XML patches", stages[0].user_prompt)
        self.assertIn("approval-ready implementation plan", stages[0].user_prompt)
        self.assertIn('"changes": [', stages[1].user_prompt)
        self.assertEqual("object", stages[1].response_format["type"])
        self.assertIn("new_content", stages[1].response_format["properties"]["changes"]["items"]["required"])
        self.assertIn("replace_symbol", stages[1].response_format["properties"]["changes"]["items"]["properties"]["action"]["enum"])
        self.assertIn("insert_after_symbol", stages[1].response_format["properties"]["changes"]["items"]["properties"]["action"]["enum"])
        self.assertLessEqual(len(stages[0].user_prompt), 7000)
        self.assertLessEqual(len(stages[1].user_prompt), 12000)
        self.assertEqual("local_model_serial", stages[0].resource_lane)
        self.assertEqual(4096, stages[0].num_ctx)
        self.assertEqual("local_plan", stages[0].model_tier)
        self.assertFalse(stages[0].prefer_coder)
        self.assertEqual("local_code", stages[1].model_tier)
        self.assertTrue(stages[1].prefer_coder)
        self.assertEqual("micro", stages[1].coder_preference)

    def test_project_edit_model_stages_skip_patch_for_plan_only_request(self) -> None:
        plan = build_project_edit_agent_request(
            "Find a Maya rigging function and explain how you would build a UI around it. Do not edit anything.",
            active_path="C:/depot/tools/maya_tools/Rigging/create_rig.py",
        )

        stages = build_project_edit_model_stages(plan)

        self.assertEqual(["target_selection_plan"], [stage.key for stage in stages])
        self.assertNotIn("<modify_file path=", stages[0].user_prompt)

    def test_plan_only_new_artifact_keeps_disposable_architecture_scope(self) -> None:
        prompt = (
            "Build a multi-file Python task scheduler with dependency-cycle detection, "
            "bounded parallel workers, cancellation, and atomic checkpoints. "
            "Plan only and do not edit live project files."
        )

        plan = build_project_edit_agent_request(
            prompt,
            active_path="C:/depot/tools",
        )

        self.assertEqual(
            "generated_artifact_scope",
            plan.discovery["evidence_mode"],
        )
        self.assertEqual("C:\\depot\\tools", plan.discovery["best_target"]["path"])
        self.assertIsNotNone(build_project_edit_artifact_manifest_stage(plan))
        self.assertEqual(
            ["target_selection_plan", "patch_generation"],
            [stage.key for stage in build_project_edit_model_stages(plan)],
        )
        requirements = extract_project_edit_artifact_requirements(prompt)
        self.assertEqual("workflow", requirements[-1]["scope"])

    def test_project_edit_stage_models_reuse_existing_router_settings(self) -> None:
        plan = build_project_edit_agent_request(
            "Find a Maya rigging function and build a UI around it.",
            active_path="C:/depot/tools/maya_tools/Rigging/create_rig.py",
        )
        stages = build_project_edit_model_stages(plan)
        settings = {
            "router_local_plan": "qwen3:8b",
            "router_local_code_micro": "qwen2.5-coder:1.5b",
            "model": "ollama:qwen3:14b",
        }

        self.assertEqual("qwen3:8b", model_for_project_edit_stage(stages[0], settings))
        self.assertEqual("qwen2.5-coder:1.5b", model_for_project_edit_stage(stages[1], settings))

    def test_project_edit_plan_output_requires_target_and_verification_evidence(self) -> None:
        plan = self._plan_preview_edit(
            "Add a helper and focused tests in the project edit service (preview.py).",
        )
        valid = """Intent: implement the requested helper.
Best target: preview.py based on the active file and indexed service symbols.
Reuse preview_project_edit_agent_response and the existing validation helpers rather than duplicating them.
Generate a focused patch, then compile the module, verify imports, and run focused unittest tests.
Block if the target signature or required call site cannot be established from project evidence.
Plan self-check: target, test scope, and verification all match the objective.
"""

        self.assertEqual([], validate_project_edit_plan_output(plan, valid))

    def test_project_edit_plan_output_rejects_detached_code_and_renders_grounded_fallback(self) -> None:
        plan = self._plan_preview_edit(
            "Add a helper and focused tests in the project edit service (preview.py).",
        )
        detached = """Here is the implementation:
```python
class ReplacementEditor:
    def run(self):
        return True
```
This should solve the request without any other changes or tests.
"""

        errors = validate_project_edit_plan_output(plan, detached)
        fallback = render_grounded_project_edit_handoff(plan, rejected_plan_errors=errors)

        self.assertTrue(any("implementation code" in error for error in errors))
        self.assertTrue(any("target file" in error for error in errors))
        self.assertTrue(any("indexed existing symbol" in error for error in errors))
        self.assertIn("preview.py", fallback)
        self.assertIn("Completion gates:", fallback)

    def test_project_edit_patch_stage_includes_exact_source_and_preview_contract(self) -> None:
        plan = self._plan_preview_edit(
            "In preview.py, add summarize_validation_failures and reuse it for validation errors. Preview only; do not apply changes.",
        )

        patch_stage = build_project_edit_model_stages(plan)[1]

        self.assertIn("Focused exact source excerpts:", patch_stage.user_prompt)
        self.assertIn("def render_project_edit_agent_report", patch_stage.user_prompt)
        self.assertIn("A preview still requires a complete structured change payload", patch_stage.user_prompt)
        self.assertLessEqual(len(patch_stage.user_prompt), 13000)

    def test_project_edit_repairs_refine_context_and_escalate_one_tier_at_a_time(self) -> None:
        plan = self._plan_preview_edit(
            "In preview.py, add summarize_validation_failures and focused tests.",
        )
        candidate = "<modify_file path=\"preview.py\">\ninvalid candidate\n</modify_file>"
        stages = [
            build_project_edit_repair_stage(
                plan,
                candidate,
                ["Generated Python did not parse."],
                attempt=attempt,
                approved_plan="Approved plan: update the service and focused tests.",
            )
            for attempt in (1, 2, 3, 4, 5)
        ]

        self.assertEqual(["small", "standard", "standard", "standard", "standard"], [stage.coder_preference for stage in stages])
        self.assertEqual([135, 180, 180, 180, 180], [stage.timeout for stage in stages])
        self.assertTrue(all("Focus only on the listed failures" in stage.user_prompt for stage in stages))
        self.assertTrue(all("Current exact source excerpts:" in stage.user_prompt for stage in stages))
        self.assertTrue(all("Approved plan: update the service" in stage.user_prompt for stage in stages))
        self.assertTrue(all("Syntax reset:" in stage.user_prompt for stage in stages))
        self.assertTrue(all(stage.timeout < 300 for stage in stages))

        implementation_reset = build_project_edit_repair_stage(
            plan,
            candidate,
            ["Candidate did not implement requested public symbols: summarize_validation_failures"],
            attempt=1,
            approved_plan="Approved plan: define and reuse the helper with tests.",
        )
        self.assertIn("Implementation reset:", implementation_reset.user_prompt)
        self.assertIn("Never import", implementation_reset.user_prompt)
        self.assertNotIn("invalid candidate", implementation_reset.user_prompt)

        completion_focus = build_project_edit_repair_stage(
            plan,
            candidate,
            ["New public callables need useful docstrings: summarize_validation_failures"],
            attempt=3,
            approved_plan="Approved plan: define and reuse the helper with tests.",
        )
        self.assertIn("Completion focus:", completion_focus.user_prompt)

    def test_project_edit_plan_fingerprint_detects_stale_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "target.py"
            target.write_text("VALUE = 1\n", encoding="utf-8")
            plan = ProjectEditPlan(
                prompt="Update VALUE.",
                discovery={"best_target": {"path": str(target)}},
                discovery_context="",
                model_prompt="",
                active_path=str(target),
            )

            before = project_edit_plan_fingerprint(plan)
            target.write_text("VALUE = 2\n", encoding="utf-8")

            self.assertNotEqual(before, project_edit_plan_fingerprint(plan))

    def test_code_agent_selects_existing_domain_experts(self) -> None:
        maya_experts = select_code_agent_experts(
            "Create a Maya UI for an existing rigging function.",
            discovery={
                "best_target": {"path": "C:/depot/tools/maya_tools/Rigging/create_rig.py"},
                "project_roots": ["C:/depot/tools"],
            },
        )
        maya_domains = {expert["domain"] for expert in maya_experts}
        self.assertIn("maya.rigging", maya_domains)
        self.assertIn("python.code", maya_domains)
        self.assertIn("Code/domain expert advisory context:", render_code_agent_expert_context(maya_experts))

    def test_code_agent_selects_ui_and_validation_experts_for_maya_ui_work(self) -> None:
        experts = select_code_agent_experts(
            "Create a Maya Qt UI for an existing rigging function, validate inputs, add tests, and compile modified files.",
            discovery={
                "best_target": {"path": "C:/depot/tools/maya_tools/Rigging/create_rig.py"},
                "project_roots": ["C:/depot/tools"],
            },
            limit=8,
        )

        domains = {expert["domain"] for expert in experts}
        self.assertIn("maya.rigging", domains)
        self.assertIn("python.ui_integration", domains)
        self.assertIn("python.testing_validation", domains)

    def test_code_agent_selects_unreal_graph_expert_for_graph_code_request(self) -> None:
        experts = select_code_agent_experts(
            "Improve Unreal Blueprint graph planning code and validation.",
            discovery={
                "best_target": {
                    "path": "C:/depot/tools/tech_connector/services/unreal/semantic_graph_service.py"
                },
                "project_roots": ["C:/depot/tools/tech_connector"],
            },
        )
        domains = {expert["domain"] for expert in experts}
        self.assertIn("unreal.blueprint_graph", domains)
        self.assertIn("python.code", domains)

    def test_code_agent_selects_responsiveness_and_index_experts_for_freeze_work(self) -> None:
        experts = select_code_agent_experts(
            "Fix the UI freeze while project indexing and long prompts stream; keep chat updates responsive.",
            discovery={
                "best_target": {
                    "path": "C:/depot/tools/tech_connector/app/main_window_editor.py"
                },
                "project_roots": ["C:/depot/tools/tech_connector"],
            },
            limit=8,
        )

        domains = {expert["domain"] for expert in experts}
        self.assertIn("python.async_responsiveness", domains)
        self.assertIn("python.index_search", domains)
        self.assertIn("python.ui_integration", domains)

    def test_adaptive_plan_requires_successful_output_and_fallbacks(self) -> None:
        plan = build_code_agent_adaptive_plan(
            "Implement a reusable stamina system and connect it to sprinting",
            discovery={
                "confidence": "low",
                "best_target": {},
            },
        )
        text = render_code_agent_adaptive_plan(plan)

        self.assertTrue(plan["requires_confirmation"])
        self.assertIn("successful output", text)
        self.assertIn("repo map, symbol lookup, references, usages", text)
        self.assertIn("build_code_intelligence_packet", text)
        self.assertIn("Do not fabricate missing APIs or paths.", text)
        self.assertIn("Capability gaps", text)

    def test_target_discovery_uses_subsystem_paths_over_active_file_for_indexing(self) -> None:
        discovery = discover_edit_targets(
            "Indexing says ready while still running; find that progress bug and fix it.",
            active_path=self.ACTIVE_UI_FILE,
            limit=5,
        )

        paths = [str(item.get("path") or "").replace("\\", "/") for item in discovery["candidates"]]
        self.assertTrue(any("knowledge_background_service.py" in path or "main_window_core.py" in path for path in paths))
        self.assertFalse(str((discovery["best_target"] or {}).get("path") or "").endswith("custom_widgets.py"))

    def test_target_discovery_uses_prompt_thread_paths_for_freeze_work(self) -> None:
        discovery = discover_edit_targets(
            "Troubleshoot why the app freezes during long prompts and patch the likely main-thread issue.",
            active_path=self.ACTIVE_UI_FILE,
            limit=5,
        )

        paths = [str(item.get("path") or "").replace("\\", "/") for item in discovery["candidates"]]
        self.assertTrue(
            any(
                marker in path
                for path in paths
                for marker in (
                    "main_window_chat_runtime.py",
                    "prompt_dispatch_service.py",
                    "prompt_progress_service.py",
                )
            )
        )
        self.assertFalse(str((discovery["best_target"] or {}).get("path") or "").endswith("custom_widgets.py"))

    def test_target_discovery_uses_parser_paths_for_xml_patch_work(self) -> None:
        discovery = discover_edit_targets(
            "Find the parser for XML patches and make errors more actionable.",
            active_path=self.ACTIVE_UI_FILE,
            limit=5,
        )

        paths = [str(item.get("path") or "").replace("\\", "/") for item in discovery["candidates"]]
        self.assertTrue(any("project_edit_agent_service.py" in path or "knowledge/search.py" in path for path in paths))
        self.assertFalse(str((discovery["best_target"] or {}).get("path") or "").replace("\\", "/").startswith("tests/"))

    def test_target_discovery_uses_pipeline_paths_for_node_graph_work(self) -> None:
        discovery = discover_edit_targets(
            "When I right click in pipeline node view the filter is slow. Find the code path and improve it.",
            active_path=self.ACTIVE_UI_FILE,
            limit=5,
        )

        paths = [str(item.get("path") or "").replace("\\", "/") for item in discovery["candidates"]]
        self.assertTrue(any("pipeline_node_view.py" in path or "node_search_dialog.py" in path for path in paths))
        self.assertFalse(str((discovery["best_target"] or {}).get("path") or "").endswith("custom_widgets.py"))

    def test_target_discovery_uses_code_agent_paths_for_adaptive_planning(self) -> None:
        discovery = discover_edit_targets(
            "Which service should own adaptive code-agent planning?",
            active_path=self.ACTIVE_UI_FILE,
            limit=5,
        )

        paths = [str(item.get("path") or "").replace("\\", "/") for item in discovery["candidates"]]
        self.assertTrue(any("project_edit_agent_service.py" in path or "code_intelligence_service.py" in path for path in paths))

    def test_target_discovery_uses_maya_rigging_paths_for_docstring_work(self) -> None:
        discovery = discover_edit_targets(
            "Add missing docstrings and missing param entries to existing Maya rigging functions, but inspect the project first.",
            active_path=self.ACTIVE_UI_FILE,
            limit=5,
        )

        paths = [str(item.get("path") or "").replace("\\", "/") for item in discovery["candidates"]]
        self.assertTrue(any("maya_tools/Rigging/create_rig.py" in path for path in paths))
        self.assertFalse(str((discovery["best_target"] or {}).get("path") or "").endswith("custom_widgets.py"))

    def test_project_edit_contract_requires_create_plan_for_missing_targets(self) -> None:
        context = format_edit_target_context(
            {
                "question": "Create missing function launch_rig_mapping_wizard in the Maya UI layer.",
                "project_roots": ["C:/depot/tools"],
                "active_path": self.ACTIVE_UI_FILE,
                "terms": ["launch", "rig", "mapping", "wizard"],
                "scope": None,
                "confidence": "none",
                "best_target": None,
                "candidates": [],
            }
        )
        prompt = build_project_edit_target_prompt(
            "Create missing function launch_rig_mapping_wizard in the Maya UI layer.",
            context,
            active_path=self.ACTIVE_UI_FILE,
        )

        self.assertIn("verify that the target exists", prompt)
        self.assertIn("how to create it", prompt)
        self.assertIn("how it would be implemented", prompt)
        self.assertIn("ask for approval before emitting a create-file or create-symbol patch", prompt)
        self.assertIn("creation plan and implementation plan", prompt)


if __name__ == "__main__":
    unittest.main()
