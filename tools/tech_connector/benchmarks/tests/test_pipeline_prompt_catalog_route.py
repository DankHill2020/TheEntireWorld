"""Behavioral checks for prompt-built graphs and Pipeline function search."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch

from reasoning_runtime.engine.request_context import RequestContext
from reasoning_runtime.engine.progress_events import EngineResult
from tech_connector.app.main_window_workflows import MainWindowWorkflowsMixin
from tech_connector.engine.providers import ActionGraphProvider
from tech_connector.engine.request_engine import RequestEngine
from tech_connector.game_engine.integration.pipeline_requirement_coverage_service import (
    verify_pipeline_requirement_ledger,
)
from tech_connector.game_engine.integration.dynamic_pipeline_compiler_service import (
    infer_dcc_export_scope,
)
from unreal_tools.asset_transfer_adapter import import_fbx_verified
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
from tech_connector.services.prompt.prompt_dispatch_service import (
    CAP_ACTIVE_PROJECT,
    CAP_PROJECT_INDEX,
    PromptDispatchService,
)


PROMPT = (
    "Build a pipeline to export the selected mesh and skeleton hierarchy "
    "from maya , to unreal using our existing functions"
)


class _Combo:
    def __init__(self):
        self.rows = []

    def blockSignals(self, _blocked):
        pass

    def clear(self):
        self.rows.clear()

    def addItem(self, label, data):
        self.rows.append((label, data))

    def setCurrentIndex(self, _index):
        pass


class _TextField:
    def __init__(self, value=""):
        self.value = value

    def text(self):
        return self.value

    def setText(self, value):
        self.value = value


class PipelinePromptCatalogRouteTest(unittest.TestCase):
    def test_explicit_build_request_routes_to_pipeline_graph(self):
        route = classify_prompt_route(PROMPT, project_roots=[r"C:\depot\tools"])
        self.assertEqual(route.route, "pipeline_graph")
        self.assertEqual(route.provider, "action_graph")
        self.assertEqual(route.operation_mode, "compose_pipeline")

    def test_qualified_function_set_up_with_context_uses_pipeline_graph(self):
        prompt = (
            '@maya_tools/Rigging.create_rig.create_rig_from_mapping, '
            'I want a pipeline set up to use that function with Context. '
            'Please name the pipeline "Test Pipe".'
        )

        route = classify_prompt_route(
            prompt,
            project_roots=[r"C:\depot\tools"],
        )

        self.assertEqual(route.route, "pipeline_graph")
        self.assertEqual(route.execution_route, "engine.action_graph")

    def test_request_engine_fast_routes_qualified_context_pipeline(self):
        prompt = (
            '@maya_tools/Rigging.create_rig.create_rig_from_mapping, '
            'set up a pipeline with Context named "Test Pipe".'
        )
        engine = RequestEngine(runtime_kernel=object())
        context = RequestContext(text=prompt, project_roots=(r"C:\depot\tools",))
        with patch.object(
            engine.runtime_preparation,
            "prepare",
            side_effect=AssertionError("generic model preparation should not run"),
        ), patch.object(
            engine,
            "_dispatch_preclassified",
            return_value=EngineResult(action="pipeline_plan", label="Pipeline Graph"),
        ) as dispatch:
            result = engine.process(context)

        self.assertEqual(result.action, "pipeline_plan")
        self.assertEqual(dispatch.call_args.args[0]["route"], "pipeline_graph")

    def test_request_engine_normalizes_rough_pipeline_language_before_routing(self):
        target = "maya_tools.Rigging.create_rig.create_rig_from_mapping"
        prompt = f"Could @{target} become the pipeline version with its surrounding pieces?"
        engine = RequestEngine(runtime_kernel=object())
        context = RequestContext(text=prompt, project_roots=(r"C:\depot\tools",))
        interpreted = {
            "action": "create",
            "target_references": [target],
            "context_policy": "indexed_usage",
            "requested_name": "Rough Request",
            "confidence": 0.93,
        }
        with patch(
            "tech_connector.services.prompt.pipeline_language_intent_service.resolve_pipeline_language_semantics",
            return_value=interpreted,
        ), patch.object(
            engine.runtime_preparation,
            "prepare",
            side_effect=AssertionError("generic model preparation should not run"),
        ), patch.object(
            engine,
            "_dispatch_preclassified",
            return_value=EngineResult(action="pipeline_plan", label="Pipeline Graph"),
        ) as dispatch:
            result = engine.process(context)

        self.assertEqual("pipeline_plan", result.action)
        self.assertEqual("pipeline_graph", dispatch.call_args.args[0]["route"])
        routed_context = dispatch.call_args.args[1]
        self.assertIn('named "Rough Request"', routed_context.text)
        self.assertIn("Add From Context", routed_context.text)
        self.assertEqual(
            prompt,
            routed_context.extras["original_user_prompt"],
        )

    def test_function_question_remains_project_search(self):
        route = classify_prompt_route(
            "Where is the Maya export FBX function?",
            project_roots=[r"C:\depot\tools"],
        )
        self.assertEqual(route.route, "project_search")

    def test_pipeline_provider_returns_plan_without_executing_dcc(self):
        route = classify_prompt_route(PROMPT, project_roots=[r"C:\depot\tools"]).to_dict()
        context = RequestContext(
            text=PROMPT,
            project_roots=(r"C:\depot\tools",),
            extras={"prompt_route_decision": route, "settings": {}},
        )
        flow = {"ok": True, "workflow_plan": {"steps": [{"symbol": {"name": "export_fbx"}}]}}
        with patch(
            "tech_connector.services.prompt.pipeline_prompt_flow_service.resolve_pipeline_prompt_flow",
            return_value=flow,
        ) as resolve:
            result = ActionGraphProvider().handle(context, lambda _event: None)
        self.assertEqual(result.action, "pipeline_plan")
        self.assertEqual(result.metadata["flow"], flow)
        self.assertEqual(resolve.call_count, 1)

    def test_request_engine_skips_generic_model_preparation_for_graph(self):
        engine = RequestEngine(runtime_kernel=object())
        context = RequestContext(text=PROMPT, project_roots=(r"C:\depot\tools",))
        with patch.object(
            engine.runtime_preparation, "prepare",
            side_effect=AssertionError("generic model preparation should not run"),
        ), patch.object(
            engine, "_dispatch_preclassified",
            return_value=EngineResult(action="pipeline_plan", label="Pipeline Graph"),
        ) as dispatch:
            result = engine.process(context)
        self.assertEqual(result.action, "pipeline_plan")
        self.assertEqual(dispatch.call_args.args[0]["route"], "pipeline_graph")

    def test_graph_composition_does_not_require_warm_text_index(self):
        context = RequestContext(
            text=PROMPT,
            project_roots=(r"C:\depot\tools",),
            index_state="missing",
        )
        missing = PromptDispatchService()._missing_capabilities(
            {CAP_ACTIVE_PROJECT, CAP_PROJECT_INDEX},
            {"route": "pipeline_graph"},
            context,
        )
        self.assertEqual(missing, set())

    def test_export_search_keeps_maya_fbx_visible_after_five_matches(self):
        catalog = [{"name": f"export_item_{index}"} for index in range(12)]
        catalog.append({"name": "export_fbx"})
        owner = SimpleNamespace(all_discovered_symbols=catalog, wf_build_func_box=_Combo())
        owner._current_pipeline_dcc_filter = lambda: "maya"
        owner._pipeline_symbol_filter_meta = lambda index, symbol: {
            "dcc_keys": {"maya"},
            "search_text": symbol["name"],
            "name_lower": symbol["name"],
            "label_lower": symbol["name"],
            "path_lower": "maya_tools",
            "priority": 0,
            "display": symbol["name"],
        }
        MainWindowWorkflowsMixin.filter_discovered_symbols(owner, "Export")
        names = [row[1].get("name") for row in owner.wf_build_func_box.rows if isinstance(row[1], dict)]
        self.assertIn("export_fbx", names)
        self.assertGreater(len(names), 5)

    def test_catalog_scans_configured_game_and_art_folders(self):
        owner = SimpleNamespace(
            settings={
                "external_tools_dir": r"C:\missing\external_tools",
                "unreal_uproject_path": r"C:\depot\Time_Fighters 5.8\Time_Fighters.uproject",
            },
            project_roots=lambda: [r"C:\depot\tools"],
        )
        directories = SimpleNamespace(
            tools_project=Path(r"C:\depot\tools"),
            game_project=Path(r"C:\depot\Time_Fighters 5.8"),
            art_source=Path(r"C:\depot\ArtSource"),
        )
        with patch(
            "tech_connector.services.project_directory_service.resolve_project_directories",
            return_value=directories,
        ), patch(
            "tech_connector.services.tool_discovery_service.list_internal_functions",
            return_value=[],
        ) as scan:
            MainWindowWorkflowsMixin.get_all_available_symbols(owner)
        roots = scan.call_args.args[0]
        self.assertIn(str(directories.game_project), roots)
        self.assertIn(str(directories.art_source), roots)
        self.assertIn(str(Path(owner.settings["unreal_uproject_path"]).parent), roots)
        self.assertIsNone(scan.call_args.kwargs["max_files"])

    def test_semantic_critic_cannot_add_unrequested_requirements(self):
        verdict = {
            "status": "mismatch",
            "matches_request": False,
            "missing": [{
                "request_fragment": "preserve custom Maya animation tracks",
                "reason": "extra condition invented by critic",
            }],
            "distorted": [],
            "unsupported_claims": [],
        }
        with patch(
            "tech_connector.services.prompt.prompt_plan_verification_service.verify_prompt_plan_alignment",
            return_value=verdict,
        ):
            checked = verify_pipeline_requirement_ledger(
                PROMPT,
                [{"host": "maya", "operation": "animation.export"}],
            )
        self.assertTrue(checked["matches_request"])
        self.assertEqual(len(checked["semantic_verdict"]["dismissed_inferred_missing"]), 1)

    def test_semantic_critic_keeps_explicit_missing_requirement(self):
        verdict = {
            "status": "mismatch",
            "matches_request": False,
            "missing": [{
                "request_fragment": "export the selected mesh",
                "reason": "no export step",
            }],
            "distorted": [],
            "unsupported_claims": [],
        }
        with patch(
            "tech_connector.services.prompt.prompt_plan_verification_service.verify_prompt_plan_alignment",
            return_value=verdict,
        ):
            checked = verify_pipeline_requirement_ledger(PROMPT, [])
        self.assertFalse(checked["matches_request"])
        self.assertEqual(len(checked["semantic_verdict"]["missing"]), 1)

    def test_selected_skeletal_export_includes_rig_contents(self):
        scope = infer_dcc_export_scope(PROMPT, host="maya", subject="skeletal_mesh")
        self.assertEqual(scope["scope"], "rig_contents")
        self.assertTrue(scope["require_selection"])

    def test_unreal_skeletal_import_proves_mesh_skeleton_link(self):
        class Skeleton:
            def get_path_name(self):
                return "/Game/Test/SK_Figure.SK_Figure"

        class SkeletalMesh:
            def __init__(self, skeleton):
                self.skeleton = skeleton

            def get_editor_property(self, name):
                return self.skeleton if name == "skeleton" else None

        class Properties:
            def set_editor_property(self, _name, _value):
                pass

        class Task(Properties):
            def get_editor_property(self, name):
                return ["/Game/Test/Figure.Figure"] if name == "imported_object_paths" else None

        skeleton = Skeleton()
        mesh = SkeletalMesh(skeleton)
        fake_unreal = SimpleNamespace(
            Skeleton=Skeleton,
            SkeletalMesh=SkeletalMesh,
            FbxImportUI=Properties,
            AssetImportTask=Task,
            FBXImportType=SimpleNamespace(FBXIT_SKELETAL_MESH=1),
            EditorAssetLibrary=SimpleNamespace(
                does_asset_exist=lambda path: path.endswith(".Figure") or path.endswith(".SK_Figure"),
            ),
            AssetToolsHelpers=SimpleNamespace(
                get_asset_tools=lambda: SimpleNamespace(import_asset_tasks=lambda _tasks: None),
            ),
            load_asset=lambda _path: mesh,
        )
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "Figure.fbx"
            source.write_bytes(b"fixture")
            with patch.dict(sys.modules, {"unreal": fake_unreal}):
                result = import_fbx_verified(str(source), "/Game/Test", subject="skeletal_mesh", save=False)
                self.assertEqual(result["skeletal_mesh_links"][0]["skeleton_path"], skeleton.get_path_name())
                mesh.skeleton = None
                with self.assertRaisesRegex(RuntimeError, "has no Skeleton"):
                    import_fbx_verified(str(source), "/Game/Test", subject="skeletal_mesh", save=False)

    def test_precomputed_chat_plan_materializes_visible_unsaved_graph(self):
        tab = SimpleNamespace(current=None)
        tab.setCurrentIndex = lambda index: setattr(tab, "current", index)
        notes = []
        owner = SimpleNamespace(
            wf_build_goal=_TextField(),
            wf_build_name=_TextField(),
            wf_node_view=SimpleNamespace(links=[], focus_all=lambda: None),
            workspace_tabs=tab,
            _workflow_intent_roots=lambda: [],
            start_new_workflow_builder=lambda: None,
            add_builder_step=lambda custom_sym: {"graph_step_id": "node_1", "symbol": custom_sym},
            _apply_workflow_intent_links=lambda _steps, _plan: None,
            update_builder_code_preview=lambda: None,
            _report_workflow_builder_event=notes.append,
            _report_workflow_error=lambda label, exc: self.fail(f"{label}: {exc}"),
        )
        flow = {
            "route_decision": {"route": "pipeline_graph"},
            "understanding_validation": {"valid": True},
            "action_graph": {},
            "workflow_plan": {
                "success": True,
                "steps": [{"symbol": {"name": "export_fbx"}}],
                "data_links": [],
                "flow_links": [],
            },
        }
        receipt = MainWindowWorkflowsMixin.build_pipeline_graph_from_prompt(
            owner, precomputed_flow=flow, prompt_text=PROMPT,
        )
        self.assertTrue(receipt["built"])
        self.assertFalse(receipt["saved"])
        self.assertEqual(tab.current, 3)
        self.assertIn("Unsaved draft", notes[-1])

    def test_prompt_name_replaces_loaded_pipeline_identity_for_new_draft(self):
        tab = SimpleNamespace(current=None)
        tab.setCurrentIndex = lambda index: setattr(tab, "current", index)
        name_field = _TextField("previous_saved_pipeline")
        starts = []

        def start_new():
            starts.append(True)
            name_field.setText("")

        owner = SimpleNamespace(
            wf_build_goal=_TextField(),
            wf_build_name=name_field,
            wf_node_view=SimpleNamespace(
                links=[],
                focus_all=lambda: None,
                context_addition_plans=lambda *_args, **_kwargs: [],
            ),
            workspace_tabs=tab,
            _workflow_intent_roots=lambda: [],
            start_new_workflow_builder=start_new,
            add_builder_step=lambda custom_sym: {"graph_step_id": "node_1", "symbol": custom_sym},
            _apply_workflow_intent_links=lambda _steps, _plan: None,
            update_builder_code_preview=lambda: None,
            _report_workflow_builder_event=lambda _message: None,
            _report_workflow_error=lambda label, exc: self.fail(f"{label}: {exc}"),
        )
        flow = {
            "route_decision": {"route": "pipeline_graph"},
            "understanding_validation": {"valid": True},
            "action_graph": {},
            "pipeline_language_intent": {"requested_name": "Test Pipe"},
            "workflow_plan": {
                "success": True,
                "steps": [{"symbol": {"name": "publish_asset"}}],
                "data_links": [],
                "flow_links": [],
            },
        }

        receipt = MainWindowWorkflowsMixin.build_pipeline_graph_from_prompt(
            owner,
            precomputed_flow=flow,
            prompt_text='Create a pipeline named "Test Pipe" with context.',
        )

        self.assertTrue(receipt["built"])
        self.assertEqual([True], starts)
        self.assertEqual("Test Pipe", name_field.text())


if __name__ == "__main__":
    unittest.main()
