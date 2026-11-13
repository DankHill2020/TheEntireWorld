"""Regression checks for the pipeline graph's Add with Context action."""

import os
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import textwrap
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QLabel

from tech_connector.ui.pipeline_node_view import ContextPatternDialog, PipelineGraphLink, PipelineNodeView
from tech_connector.ui.pipeline_attribute_editor import PipelineAttributeEditor
from tech_connector.ui.pipeline_node_types import display_param_default
from tech_connector.app.main_window_workflow_authoring_mixin import MainWindowWorkflowAuthoringMixin
from tech_connector.app.main_window_workflows import MainWindowWorkflowsMixin
from tech_connector.services.tool_discovery_service import extract_symbols_from_file
from tech_connector.services.workflow_codegen_service import generate_pipeline_code_from_graph
from tech_connector.services.workflow_service import parse_slots, save_composed_workflow


def _symbol(name, *, input_name="", output_name="", predecessors=()):
    params = []
    if input_name:
        params.append({"name": input_name, "annotation": "Asset", "python_type": "Asset", "required": True})
    outputs = []
    if output_name:
        outputs.append({"name": output_name, "annotation": "Asset", "python_type": "Asset"})
    return {
        "name": name,
        "kind": "function",
        "provider_id": "maya",
        "file_path": f"C:/depot/tools/maya_tools/{name}.py",
        "params": params,
        "outputs": outputs,
        "common_predecessors": list(predecessors),
    }


class PipelineAutoContextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.load = _symbol("load_model", output_name="model")
        self.rig = _symbol("rig_model", input_name="model", output_name="rig", predecessors=("load_model",))
        self.animate = _symbol("animate_rig", input_name="rig", output_name="animation", predecessors=("rig_model",))
        self.export = _symbol("export_animation", input_name="animation", predecessors=("animate_rig",))
        self.view = PipelineNodeView()
        self.view.set_tool_symbols([self.load, self.rig, self.animate, self.export])

    def tearDown(self):
        self.view.close()

    def test_add_with_context_imports_and_connects_transitive_dependencies(self):
        plan = self.view.context_addition_plan(self.export)

        self.assertEqual(
            ["load_model", "rig_model", "animate_rig"],
            [symbol["name"] for symbol in plan["available"]],
        )

        self.view.add_tool_node_with_context(self.export, plan)

        ordered_names = [self.view.nodes[step_id].symbol["name"] for step_id in self.view.execution_order()]
        self.assertEqual(
            ["load_model", "rig_model", "animate_rig", "export_animation"],
            ordered_names,
        )
        data_links = {
            (
                self.view.nodes[link.from_step].symbol["name"],
                link.from_output,
                self.view.nodes[link.to_step].symbol["name"],
                link.to_input,
            )
            for link in self.view.links
            if link.link_type == "data"
        }
        self.assertEqual(
            {
                ("load_model", "model", "rig_model", "model"),
                ("rig_model", "rig", "animate_rig", "rig"),
                ("animate_rig", "animation", "export_animation", "animation"),
            },
            data_links,
        )
        flow_links = {
            (self.view.nodes[link.from_step].symbol["name"], self.view.nodes[link.to_step].symbol["name"])
            for link in self.view.links
            if link.link_type == "flow"
        }
        self.assertEqual(
            {
                ("load_model", "rig_model"),
                ("rig_model", "animate_rig"),
                ("animate_rig", "export_animation"),
            },
            flow_links,
        )
        self.assertFalse(self.view.validate_data_flow())

    def test_prompt_context_request_uses_same_chooser_for_multiple_patterns(self):
        first = _symbol("prepare_first", output_name="model")
        first["function_path"] = "maya.first.prepare_first"
        second = _symbol("prepare_second", output_name="model")
        second["function_path"] = "maya.second.prepare_second"
        target = _symbol("consume_model", input_name="model")
        target["usage_patterns"] = [
            {
                "title": "First project workflow",
                "predecessors": [first["function_path"]],
                "inputs": {"model": {"producer": first["function_path"], "output": "model"}},
            },
            {
                "title": "Second project workflow",
                "predecessors": [second["function_path"]],
                "inputs": {"model": {"producer": second["function_path"], "output": "model"}},
            },
        ]
        self.view.set_tool_symbols([first, second, target])
        choices = self.view.context_addition_plans(target)
        selected = choices[1]
        signal = SimpleNamespace(connect=lambda _callback: None)
        dialog = SimpleNamespace(
            sourceRequested=signal,
            selected_plan=selected,
            exec=lambda: QDialog.Accepted,
        )
        owner = SimpleNamespace(
            wf_node_view=self.view,
            _prompt_requests_usage_context=MainWindowWorkflowsMixin._prompt_requests_usage_context,
            _open_or_focus_file_at_line=lambda *_args: None,
        )

        with patch(
            "tech_connector.app.main_window_workflows.ContextPatternDialog",
            return_value=dialog,
        ) as chooser:
            result = MainWindowWorkflowsMixin._select_prompt_usage_context(
                owner,
                "Build consume_model and add how it is used in context",
                {"steps": [{"symbol": target}]},
            )

        self.assertEqual(2, result["choice_count"])
        self.assertIs(result["selected"], selected)
        chooser.assert_called_once()

    def test_twenty_prompt_built_pipelines_select_multi_step_project_context(self):
        prompt_templates = (
            'Create a pipeline named "{name}" using @{target} with added context.',
            'Build a pipline from @{target} as "{name}" and include how the project uses it.',
            'Compose "{name}" around @{target}; Add From Context.',
            'Make a workfow called "{name}" for @{target} with its prerequisites.',
            'Set up @{target} with the existing project usage and name it "{name}".',
        )
        for case_index in range(20):
            with self.subTest(case=case_index):
                view = PipelineNodeView()
                try:
                    contexts = []
                    catalog = []
                    for context_index in range(2):
                        recipe = f"recipe_{case_index}_{context_index}"
                        source = _symbol(
                            f"load_case_{case_index}_{context_index}",
                            output_name=f"raw_{case_index}",
                        )
                        source["function_path"] = (
                            f"sample_tools.case_{case_index}.context_{context_index}.load"
                        )
                        prepare = _symbol(
                            f"prepare_case_{case_index}_{context_index}",
                            input_name=f"raw_{case_index}",
                            output_name=f"prepared_{case_index}",
                        )
                        prepare["function_path"] = (
                            f"sample_tools.case_{case_index}.context_{context_index}.prepare"
                        )
                        prepare["usage_patterns"] = [{
                            "title": f"Context {context_index} preparation",
                            "recipe_id": recipe,
                            "predecessors": [source["function_path"]],
                            "inputs": {
                                f"raw_{case_index}": {
                                    "producer": source["function_path"],
                                    "output": f"raw_{case_index}",
                                },
                            },
                        }]
                        contexts.append((recipe, source, prepare))
                        catalog.extend((source, prepare))

                    target = _symbol(
                        f"publish_case_{case_index}",
                        input_name=f"prepared_{case_index}",
                    )
                    target["function_path"] = f"sample_tools.case_{case_index}.publish"
                    target["usage_patterns"] = [
                        {
                            "title": f"Project context {context_index}",
                            "recipe_id": recipe,
                            "predecessors": [prepare["function_path"]],
                            "inputs": {
                                f"prepared_{case_index}": {
                                    "producer": prepare["function_path"],
                                    "output": f"prepared_{case_index}",
                                },
                            },
                        }
                        for context_index, (recipe, _source, prepare) in enumerate(contexts)
                    ]
                    bridge = _symbol(f"bridge_transport_{case_index}")
                    bridge["function_path"] = f"sample_tools.case_{case_index}.bridge_transport"
                    view.set_tool_symbols([*catalog, target, bridge])

                    name = f"Context Pipeline {case_index + 1}"
                    prompt = prompt_templates[case_index % len(prompt_templates)].format(
                        name=name,
                        target=target["function_path"],
                    )
                    harness = MainWindowWorkflowsMixin()
                    harness.wf_node_view = view
                    flow = harness._explicit_context_pipeline_flow(prompt)
                    self.assertIsNotNone(flow)
                    self.assertEqual(name, harness._pipeline_name_from_prompt(prompt))

                    choices = view.context_addition_plans(target, include_existing=False)
                    self.assertEqual(2, len(choices))
                    selected_index = case_index % 2
                    selected = choices[selected_index]
                    self.assertEqual(2, len(selected["available"]))
                    view.add_tool_node_with_context(target, selected)

                    ordered_paths = [
                        view.nodes[step_id].symbol.get("function_path")
                        for step_id in view.execution_order()
                    ]
                    _recipe, expected_source, expected_prepare = contexts[selected_index]
                    self.assertEqual(
                        [
                            expected_source["function_path"],
                            expected_prepare["function_path"],
                            target["function_path"],
                        ],
                        ordered_paths,
                    )
                    self.assertNotIn(bridge["function_path"], ordered_paths)
                    self.assertEqual(
                        2,
                        len([link for link in view.links if link.link_type == "data"]),
                    )
                    self.assertEqual(
                        2,
                        len([link for link in view.links if link.link_type == "flow"]),
                    )
                    self.assertFalse(view.validate_data_flow())
                finally:
                    view.close()

    def test_selected_context_can_satisfy_preliminary_required_input_gaps(self):
        target = _symbol("consume_model", input_name="model")
        selected = {
            "pattern": {
                "inputs": {
                    "model": {"producer": "maya.prepare_model", "output": "model"},
                },
            },
        }
        plan = {
            "success": False,
            "capability_gaps": [
                {
                    "kind": "missing_required_argument",
                    "callable": "consume_model",
                    "argument": "model",
                },
            ],
        }

        self.assertTrue(
            MainWindowWorkflowsMixin._context_selection_satisfies_plan_gaps(
                plan,
                {"selected": selected, "target_symbol": target},
            )
        )

    def test_context_does_not_hide_unrelated_capability_gap(self):
        target = _symbol("consume_model", input_name="model")
        plan = {
            "success": False,
            "capability_gaps": [
                {
                    "kind": "missing_callable",
                    "callable": "publish_model",
                    "argument": "model",
                },
            ],
        }
        selected = {"pattern": {"inputs": {"model": {"producer": "maya.prepare_model"}}}}

        self.assertFalse(
            MainWindowWorkflowsMixin._context_selection_satisfies_plan_gaps(
                plan,
                {"selected": selected, "target_symbol": target},
            )
        )

    def test_pipeline_name_is_read_from_quoted_prompt_name(self):
        self.assertEqual(
            "Test Pipeline",
            MainWindowWorkflowsMixin._pipeline_name_from_prompt(
                'Create a pipeline named "Test Pipeline" that adds from context.'
            ),
        )

    def test_pipeline_name_is_read_after_context_modifier(self):
        self.assertEqual(
            "Test_Pipe",
            MainWindowWorkflowsMixin._pipeline_name_from_prompt(
                'I want a pipeline with context using that function named "Test_Pipe".'
            ),
        )

    def test_pipeline_name_is_read_from_trailing_pronoun_phrase(self):
        self.assertEqual(
            "Test Pipe",
            MainWindowWorkflowsMixin._pipeline_name_from_prompt(
                'Create a pipeline from @sample_tools.rig with added context, and name that "Test Pipe".'
            ),
        )

    def test_saved_cross_host_recipe_recreates_functions_but_not_bridge_helpers(self):
        producer = _symbol("export_character", output_name="character_file")
        producer["provider_id"] = "maya"
        producer["function_path"] = "maya_tools.export_character"
        producer["common_predecessors"] = ["unrelated_setup"]
        consumer = _symbol("import_character", input_name="source_file")
        consumer["provider_id"] = "blender"
        consumer["function_path"] = "blender_tools.import_character"
        recipe_id = "C:/project/workflows/character_handoff.workflow.json"
        consumer["usage_patterns"] = [{
            "title": "Character handoff saved pipeline",
            "predecessors": [producer["function_path"]],
            "inputs": {
                "source_file": {
                    "producer": producer["function_path"],
                    "output": "character_file",
                    "connection_kind": "cross_host",
                },
            },
            "recipe_id": recipe_id,
            "context_id": recipe_id + "#step3",
            "context_source": "saved_workflow_recipe",
        }]
        bridge = _symbol("dispatch_payload", input_name="payload", output_name="payload")
        bridge.update({
            "provider_id": "core",
            "function_path": "tech_connector.bridges.dispatch_payload",
            "context_role": "transport",
            "public_tool": True,
        })
        unrelated = _symbol("unrelated_setup", output_name="setup")
        self.view.set_tool_symbols([producer, bridge, consumer, unrelated])

        plan = self.view.context_addition_plan(consumer, consumer["usage_patterns"][0])
        self.assertEqual([producer["function_path"]], [row["function_path"] for row in plan["available"]])

        self.view.add_tool_node_with_context(consumer, plan)

        names = [node.symbol["name"] for node in self.view.nodes.values()]
        self.assertEqual(["export_character", "import_character"], names)
        self.assertNotIn("dispatch_payload", names)
        data_links = [link for link in self.view.links if link.link_type == "data"]
        self.assertEqual(1, len(data_links))
        self.assertEqual(("character_file", "source_file"), (data_links[0].from_output, data_links[0].to_input))
        self.assertEqual(1, len([link for link in self.view.links if link.link_type == "flow"]))

    def test_find_uses_reports_current_logical_pipeline_node(self):
        symbol = _symbol("stage_02_import_fbx_verified", input_name="source_file")
        symbol.update({
            "provider_id": "unreal",
            "function_path": "unreal_tools.asset_transfer_adapter.import_fbx_verified",
        })
        step = {"symbol": symbol}
        self.view.add_pipeline_step(step, symbol["params"], symbol["outputs"])
        harness = MainWindowWorkflowAuthoringMixin()
        harness.wf_node_view = self.view

        results = harness._pipeline_graph_uses_results("import_fbx_verified")

        self.assertEqual(1, len(results))
        self.assertEqual("pipeline_graph_use", results[0]["kind"])
        self.assertEqual(step["graph_step_id"], results[0]["graph_step_id"])
        self.assertIn(symbol["function_path"], results[0]["text"])

    def test_add_with_context_reuses_existing_node_and_preserves_its_links(self):
        load_step = {"symbol": dict(self.load)}
        self.view.add_pipeline_step(load_step, self.load["params"], self.load["outputs"])
        audit = _symbol("audit_model", input_name="model")
        audit_step = {"symbol": audit}
        self.view.add_pipeline_step(audit_step, audit["params"], audit["outputs"])
        existing_link = PipelineGraphLink(
            load_step["graph_step_id"], "model", audit_step["graph_step_id"], "model", "data"
        )
        self.view.links.append(existing_link)

        plan = self.view.context_addition_plan(self.export)
        self.view.add_tool_node_with_context(self.export, plan)

        names = [node.symbol["name"] for node in self.view.nodes.values()]
        self.assertEqual(1, names.count("load_model"))
        self.assertEqual(5, len(names))
        self.assertIn(existing_link, self.view.links)
        self.assertTrue(
            any(
                link.from_step == load_step["graph_step_id"]
                and link.from_output == "model"
                and link.link_type == "data"
                for link in self.view.links
            )
        )

    def test_context_chooser_keeps_multiple_options_and_opens_selected_evidence(self):
        plans = [
            {
                "title": "Primary workflow",
                "summary": "Production path",
                "evidence": [{"file": "C:/project/primary.py", "line": 41, "owner": "run_primary"}],
            },
            {
                "title": "Preview workflow",
                "summary": "Preview path",
                "evidence": [{"file": "C:/project/preview.py", "line": 88, "owner": "run_preview"}],
            },
        ]
        dialog = ContextPatternDialog(self.view, self.export, plans)
        opened = []
        dialog.sourceRequested.connect(opened.append)
        dialog.list_widget.setCurrentRow(1)

        self.assertEqual(2, dialog.list_widget.count())
        self.assertEqual("Preview workflow", dialog.selected_plan["title"])
        self.assertEqual(
            {"path": "C:/project/preview.py", "line": 88},
            dialog._source_location(),
        )
        dialog._view_source()
        self.assertEqual([{"path": "C:/project/preview.py", "line": 88}], opened)
        dialog.close()

    def test_indexed_binding_uses_executable_producer_not_same_named_ui_method(self):
        executable = {
            "name": "create_rig_mapping",
            "qualified_name": "create_rig_mapping",
            "function_path": "pkg.setup_hik.create_rig_mapping",
            "kind": "function",
            "provider_id": "maya",
            "file_path": "C:/project/pkg/setup_hik.py",
            "params": [{"name": "root_joint", "default": None}],
            "outputs": [
                {"name": "body_joint_map", "annotation": "dict"},
                {"name": "face_joint_map", "annotation": "dict"},
            ],
        }
        ui_method = {
            "name": "create_rig_mapping",
            "qualified_name": "HikUi.create_rig_mapping",
            "function_path": "pkg.hik_ui.HikUi.create_rig_mapping",
            "kind": "function",
            "provider_id": "maya",
            "file_path": "C:/project/pkg/hik_ui.py",
            "params": [{"name": "refresh_details", "default": True}],
            "outputs": [{"name": "result", "annotation": "bool"}],
        }
        consumer = {
            "name": "create_rig_from_mapping",
            "function_path": "pkg.create_rig.create_rig_from_mapping",
            "kind": "function",
            "provider_id": "maya",
            "file_path": "C:/project/pkg/create_rig.py",
            "params": [
                {"name": "body_joint_map", "annotation": "dict", "required": True},
                {"name": "face_joint_map", "annotation": "dict", "required": True},
            ],
            "outputs": [{"name": "result"}],
            "usage_patterns": [{
                "title": "Build rig workflow",
                "predecessors": ["pkg.setup_hik.create_rig_mapping"],
                "inputs": {
                    "body_joint_map": {
                        "producer": "pkg.setup_hik.create_rig_mapping",
                        "output": "body_joint_map",
                    },
                    "face_joint_map": {
                        "producer": "pkg.setup_hik.create_rig_mapping",
                        "output": "face_joint_map",
                    },
                },
            }],
        }
        view = PipelineNodeView()
        try:
            # Put the UI method first to guard against ambiguous short-name
            # lookup accidentally promoting callback plumbing into the graph.
            view.set_tool_symbols([ui_method, executable, consumer])
            plan = view.context_addition_plan(consumer)
            self.assertEqual(
                ["pkg.setup_hik.create_rig_mapping"],
                [item["function_path"] for item in plan["available"]],
            )

            view.add_tool_node_with_context(consumer, plan)

            names = [node.symbol.get("function_path") for node in view.nodes.values()]
            self.assertEqual(
                [
                    "pkg.setup_hik.create_rig_mapping",
                    "pkg.create_rig.create_rig_from_mapping",
                ],
                names,
            )
            data_links = {
                (link.from_output, link.to_input)
                for link in view.links if link.link_type == "data"
            }
            self.assertEqual(
                {
                    ("body_joint_map", "body_joint_map"),
                    ("face_joint_map", "face_joint_map"),
                },
                data_links,
            )
            self.assertEqual(
                1,
                len([link for link in view.links if link.link_type == "flow"]),
            )
            self.assertFalse(view.validate_data_flow())
        finally:
            view.close()

    def test_explicit_qualified_context_prompt_uses_indexed_fast_flow(self):
        producer = {
            "name": "create_rig_mapping",
            "function_path": "maya_tools.Rigging.mocap.setup_hik.create_rig_mapping",
            "kind": "function",
            "provider_id": "maya",
            "params": [{"name": "root_joint", "default": "origin", "has_default": True}],
            "outputs": [
                {"name": "body_joint_map"},
                {"name": "face_joint_map"},
            ],
        }
        consumer = {
            "name": "create_rig_from_mapping",
            "function_path": "maya_tools.Rigging.create_rig.create_rig_from_mapping",
            "kind": "function",
            "provider_id": "maya",
            "params": [
                {"name": "body_joint_map", "required": True},
                {"name": "face_joint_map", "required": True},
            ],
            "outputs": [],
            "usage_patterns": [{
                "title": "HIKDefinitionUI.build_full_rig workflow",
                "predecessors": [producer["function_path"]],
                "inputs": {
                    "body_joint_map": {
                        "producer": producer["function_path"],
                        "output": "body_joint_map",
                    },
                    "face_joint_map": {
                        "producer": producer["function_path"],
                        "output": "face_joint_map",
                    },
                },
            }],
        }
        view = PipelineNodeView()
        try:
            view.set_tool_symbols([producer, consumer])
            harness = MainWindowWorkflowsMixin()
            harness.wf_node_view = view

            flow = harness._explicit_context_pipeline_flow(
                '@maya_tools/Rigging.create_rig.create_rig_from_mapping, '
                'set up a pipeline with Context named "Test Pipe".'
            )

            self.assertEqual("explicit_indexed_context", flow["fast_path"])
            plan = flow["workflow_plan"]
            self.assertEqual(
                "create_rig_from_mapping",
                plan["steps"][0]["symbol"]["name"],
            )
            self.assertEqual(
                {"body_joint_map", "face_joint_map"},
                {gap["argument"] for gap in plan["capability_gaps"]},
            )
        finally:
            view.close()

    def test_ambiguous_short_predecessor_is_not_guessed(self):
        first = _symbol("prepare", output_name="asset")
        first["function_path"] = "maya.first.prepare"
        second = _symbol("prepare", output_name="asset")
        second["function_path"] = "maya.second.prepare"
        target = _symbol("consume", input_name="asset", predecessors=("prepare",))
        self.view.set_tool_symbols([first, second, target])

        plan = self.view.context_addition_plan(target)

        self.assertFalse(plan["available"])
        self.assertEqual(["prepare"], plan["missing"])

    def test_full_path_predecessor_selects_correct_provider_and_callable(self):
        maya_prepare = _symbol("prepare", output_name="asset")
        maya_prepare["function_path"] = "maya.pipeline.prepare"
        blender_prepare = dict(maya_prepare)
        blender_prepare["provider_id"] = "blender"
        blender_prepare["function_path"] = "blender.pipeline.prepare"
        target = _symbol("consume", input_name="asset", predecessors=("maya.pipeline.prepare",))
        target["function_path"] = "maya.pipeline.consume"
        self.view.set_tool_symbols([blender_prepare, maya_prepare, target])

        plan = self.view.context_addition_plan(target)

        self.assertEqual(
            ["maya.pipeline.prepare"],
            [symbol["function_path"] for symbol in plan["available"]],
        )

    def test_repeated_context_addition_reuses_dependency_without_duplicate_links(self):
        plan = self.view.context_addition_plan(self.export)
        self.view.add_tool_node_with_context(self.export, plan)
        first_links = list(self.view.links)

        second_plan = self.view.context_addition_plan(self.export)
        self.view.add_tool_node_with_context(self.export, second_plan)

        names = [node.symbol["name"] for node in self.view.nodes.values()]
        self.assertEqual(1, names.count("load_model"))
        self.assertEqual(1, names.count("rig_model"))
        self.assertEqual(1, names.count("animate_rig"))
        self.assertEqual(2, names.count("export_animation"))
        self.assertTrue(all(link in self.view.links for link in first_links))
        link_keys = {
            (link.from_step, link.from_output, link.to_step, link.to_input, link.link_type)
            for link in self.view.links
        }
        self.assertEqual(len(link_keys), len(self.view.links))
        self.assertFalse(self.view.validate_data_flow())

    def test_signature_defaults_are_visible_but_remain_implicit(self):
        params = [
            {"name": "root_joint", "annotation": "str", "default": "origin", "required": False, "has_default": True},
            {"name": "retries", "annotation": "int", "default": 3},
            {"name": "enabled", "annotation": "bool", "default": False},
            {"name": "label", "annotation": "str", "default": "'hero'"},
        ]
        symbol = {
            "name": "create_rig_mapping",
            "kind": "function",
            "provider_id": "maya",
            "params": params,
            "outputs": [{"name": "result"}],
        }
        step = {"symbol": symbol, "params": params, "outputs": symbol["outputs"]}
        self.view.add_pipeline_step(step, params, symbol["outputs"])
        item = self.view.node_items[step["graph_step_id"]]

        self.assertEqual("root_joint: origin", item._literal_label_text("root_joint", "str"))
        self.assertEqual("retries: 3", item._literal_label_text("retries", "int"))
        self.assertEqual("enabled: False", item._literal_label_text("enabled", "bool"))
        self.assertEqual("label: hero", item._literal_label_text("label", "str"))
        self.assertFalse(item._input_is_missing("root_joint"))
        self.assertEqual({}, step.get("literal_values") or {})
        values, provenance = self.view.literal_values_for_tool_symbol(symbol)
        self.assertEqual({}, values)
        self.assertEqual({}, provenance)

        editor = PipelineAttributeEditor()
        try:
            editor.set_node(step)
            self.assertEqual("origin", editor.param_widgets["root_joint"].text())
            self.assertEqual("3", editor.param_widgets["retries"].text())
            self.assertEqual("False", editor.param_widgets["enabled"].text())
            self.assertIn(
                "FUNCTION DEFAULT",
                editor.param_status_labels["root_joint"].text(),
            )
            self.assertEqual({}, step.get("literal_values") or {})
        finally:
            editor.close()

        step.setdefault("literal_values", {})["root_joint"] = "pelvis"
        step.setdefault("literal_value_provenance", {})["root_joint"] = "user_edited"
        self.assertEqual(
            "root_joint: pelvis",
            item._literal_label_text("root_joint", "Any"),
        )

    def test_default_display_preserves_signature_expressions(self):
        self.assertEqual("None", display_param_default({"default": None}))
        self.assertEqual("True", display_param_default({"default": True}))
        self.assertEqual("''", display_param_default({"default": ""}))
        self.assertEqual("hero", display_param_default({"default": "'hero'"}))
        self.assertEqual("DEFAULT_ROOT", display_param_default({"default": "DEFAULT_ROOT"}))

    def test_indexed_defaults_are_typed_and_compiler_preserves_default_vs_explicit_none(self):
        with TemporaryDirectory() as folder:
            source_path = Path(folder) / "mapping_fixture.py"
            source_path.write_text(textwrap.dedent("""
                def create_rig_mapping(root_joint="origin", enabled=True, retries=3, options=None):
                    return root_joint

                def required_mapping(root_joint):
                    return root_joint
            """), encoding="utf-8")
            symbols = extract_symbols_from_file(source_path)
            symbol = next(row for row in symbols if row["name"] == "create_rig_mapping")
            required = next(row for row in symbols if row["name"] == "required_mapping")
            params = {row["name"]: row for row in symbol["params"]}

            self.assertEqual("origin", params["root_joint"]["default"])
            self.assertIs(True, params["enabled"]["default"])
            self.assertEqual(3, params["retries"]["default"])
            self.assertIsNone(params["options"]["default"])
            self.assertTrue(all(row["has_default"] for row in params.values()))
            self.assertNotIn("default", required["params"][0])
            self.assertFalse(required["params"][0]["has_default"])

            step = {"symbol": symbol, "params": symbol["params"], "outputs": symbol["outputs"], "literal_values": {}}
            generated = generate_pipeline_code_from_graph("default_runtime", "", [step])
            self.assertNotIn("step1_root_joint", generated)
            namespace = {}
            exec(compile(generated, "<default-runtime>", "exec"), namespace)
            self.assertEqual("origin", namespace["default_runtime"]())

            step["literal_values"]["root_joint"] = None
            edited = generate_pipeline_code_from_graph("explicit_none_runtime", "", [step])
            self.assertIn("root_joint=None", edited)
            namespace = {}
            exec(compile(edited, "<explicit-none-runtime>", "exec"), namespace)
            self.assertIsNone(namespace["explicit_none_runtime"]())

    def test_attribute_edit_updates_graph_model_and_generated_call_immediately(self):
        params = [{"name": "root_joint", "annotation": "str", "default": "origin", "has_default": True}]
        symbol = {
            "name": "create_rig_mapping",
            "kind": "function",
            "file_path": "C:/project/setup_hik.py",
            "params": params,
            "outputs": [{"name": "result"}],
        }
        step = {"symbol": symbol, "params": params, "outputs": symbol["outputs"], "literal_values": {}}
        self.view.add_pipeline_step(step, params, symbol["outputs"])

        class EditHarness(MainWindowWorkflowAuthoringMixin):
            pass

        harness = EditHarness()
        harness.wf_node_view = self.view
        harness.wf_builder_steps = [step]
        editor = PipelineAttributeEditor()
        harness.wf_attribute_editor = editor
        editor.literalChanged.connect(harness._handle_pipeline_attribute_literal_changed)
        try:
            editor.set_node(step)
            editor.param_widgets["root_joint"].setText("pelvis")
            item = self.view.node_items[step["graph_step_id"]]
            self.assertEqual("pelvis", step["literal_values"]["root_joint"])
            self.assertEqual("root_joint: pelvis", item._literal_label_text("root_joint", "str"))
            generated = generate_pipeline_code_from_graph("edited_runtime", "", [step], view=self.view)
            self.assertIn("root_joint='pelvis'", generated)
        finally:
            editor.close()

    def test_edited_literal_survives_save_manifest_reload_and_execution(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source_path = root / "mapping_fixture.py"
            source_path.write_text(
                'def create_rig_mapping(root_joint="origin"):\n    return root_joint\n',
                encoding="utf-8",
            )
            symbol = next(
                row for row in extract_symbols_from_file(source_path)
                if row["name"] == "create_rig_mapping"
            )
            step = {
                "symbol": symbol,
                "params": symbol["params"],
                "outputs": symbol["outputs"],
                "literal_values": {"root_joint": "pelvis"},
                "literal_value_provenance": {"root_joint": "user_edited"},
            }
            self.view.add_pipeline_step(step, step["params"], step["outputs"])
            code = generate_pipeline_code_from_graph("saved_mapping", "", [step], view=self.view)
            saved = save_composed_workflow(
                root,
                code,
                "mapping regression",
                slots_text="",
                host="maya",
                selected_items=[symbol],
            )

            harness = MainWindowWorkflowAuthoringMixin()
            harness.wf_builder_steps = [step]
            harness.wf_node_view = self.view
            harness._persist_pipeline_graph_manifest(saved.manifest_path)
            manifest = json.loads(saved.manifest_path.read_text(encoding="utf-8"))
            self.assertEqual("pelvis", manifest["steps"][0]["literal_values"]["root_joint"])
            self.assertEqual(
                "functional_steps_only",
                manifest["context_recipe"]["node_policy"],
            )
            self.assertEqual(
                "edge_metadata_only",
                manifest["context_recipe"]["infrastructure_policy"],
            )
            self.assertEqual({}, manifest["slots"])
            self.assertEqual(
                "pelvis",
                manifest["steps"][0]["literal_values"]["root_joint"],
            )

            namespace = {}
            exec(compile(saved.module_path.read_text(encoding="utf-8"), str(saved.module_path), "exec"), namespace)
            self.assertEqual("pelvis", namespace[saved.function_name]())

    def test_slot_parser_preserves_none_strings_and_other_literal_types(self):
        self.assertEqual(
            {
                "missing": None,
                "label": "None",
                "enabled": False,
                "count": 3,
                "items": ["a"],
            },
            parse_slots(
                "missing=None\nlabel='None'\nenabled=False\ncount=3\nitems=['a']"
            ),
        )

    def test_save_uses_visible_graph_nodes_when_legacy_step_list_is_empty(self):
        step = {"symbol": self.load, "params": self.load["params"], "outputs": self.load["outputs"]}
        self.view.add_pipeline_step(step, self.load["params"], self.load["outputs"])

        class SaveHarness(MainWindowWorkflowAuthoringMixin):
            def _ensure_pipeline_composer_unlocked(self, _message):
                return True

            def _builder_output_validation_errors(self):
                return []

            def _refresh_pipeline_data_flow_warnings(self):
                return []

            def project_roots(self):
                return []

        harness = SaveHarness()
        harness.wf_builder_steps = []
        harness.wf_node_view = self.view
        harness.wf_build_name = SimpleNamespace(text=lambda: "rig_pipeline")
        harness.wf_build_goal = SimpleNamespace(text=lambda: "Build a rig")
        harness._infer_pipeline_host_from_builder = lambda: "maya"

        with patch(
            "tech_connector.app.main_window_workflow_authoring_mixin.QMessageBox.information"
        ) as information:
            harness.save_new_workflow()

        self.assertEqual([step], harness.wf_builder_steps)
        messages = [call.args[2] for call in information.call_args_list]
        self.assertNotIn("Please add at least one step.", messages)
        self.assertIn("Please load a project before saving pipelines.", messages)

    def test_large_tool_catalog_is_indexed_only_when_search_is_requested(self):
        symbols = [
            {"name": f"tool_{index}", "kind": "function", "params": [], "outputs": []}
            for index in range(501)
        ]
        with patch.object(self.view, "_schedule_tool_symbol_search_cache_build") as schedule:
            self.view.set_tool_symbols(symbols)

        self.assertEqual(501, len(self.view.tool_symbols))
        self.assertTrue(self.view._tool_symbol_search_cache_dirty)
        schedule.assert_not_called()

    def test_bulk_literal_refresh_validates_graph_once(self):
        first = {"symbol": self.load}
        second = {"symbol": self.rig}
        self.view.add_pipeline_step(first, self.load["params"], self.load["outputs"])
        self.view.add_pipeline_step(second, self.rig["params"], self.rig["outputs"])

        with patch.object(self.view, "validate_data_flow", wraps=self.view.validate_data_flow) as validate:
            self.view.refresh_all_node_literals(emit_signal=False)

        validate.assert_called_once_with()

    def test_live_connection_clears_stale_missing_state_and_simplifies_editor(self):
        producer = _symbol("create_rig_mapping", output_name="body_joint_map")
        producer["outputs"][0]["annotation"] = "dict"
        consumer = _symbol(
            "create_rig_from_mapping",
            input_name="body_joint_map",
        )
        consumer["params"][0]["annotation"] = "Any"
        producer_step = {
            "symbol": producer,
            "params": producer["params"],
            "outputs": producer["outputs"],
        }
        consumer_step = {
            "symbol": consumer,
            "params": consumer["params"],
            "outputs": consumer["outputs"],
            "literal_value_details": {
                "body_joint_map": {"missing": True, "source": "required_user_input"},
            },
            "context_addition_details": {
                "connections": [
                    "create_rig_mapping.body_joint_map → create_rig_from_mapping.body_joint_map",
                    "create_rig_mapping.body_joint_map → create_rig_from_mapping.body_joint_map",
                ],
                "evidence": [{
                    "file": "C:/project/hik_ui.py",
                    "line": 42,
                    "owner": "HikUi.build_full_rig",
                    "kind": "generated_project_call_site",
                }],
            },
        }
        self.view.add_pipeline_step(producer_step, producer["params"], producer["outputs"])
        self.view.add_pipeline_step(consumer_step, consumer["params"], consumer["outputs"])
        self.view.links.append(PipelineGraphLink(
            producer_step["graph_step_id"],
            "body_joint_map",
            consumer_step["graph_step_id"],
            "body_joint_map",
            "data",
        ))

        self.view.refresh_links(rebuild=True)

        item = self.view.node_items[consumer_step["graph_step_id"]]
        self.assertFalse(item._input_is_missing("body_joint_map"))
        self.assertEqual(
            "body_joint_map: <- create_rig_mapping.body_joint_map",
            item._literal_label_text("body_joint_map", "Any"),
        )
        self.assertNotIn("MISSING", item.literal_labels["body_joint_map"].text())

        consumer_step["_connected_inputs"] = self.view.connected_input_sources(consumer_step)
        consumer_step["_connected_input_details"] = self.view.connected_input_details(consumer_step)
        editor = PipelineAttributeEditor()
        try:
            editor.set_node(consumer_step)
            self.assertEqual(
                "Driven by create_rig_mapping.body_joint_map",
                editor.param_widgets["body_joint_map"].text(),
            )
            self.assertEqual(
                "CONNECTED • create_rig_mapping.body_joint_map",
                editor.param_status_labels["body_joint_map"].text(),
            )
            self.assertNotIn("body_joint_map", editor.context_buttons)
            visible_text = "\n".join(label.text() for label in editor.findChildren(QLabel))
            self.assertEqual(
                1,
                visible_text.count(
                    "create_rig_mapping.body_joint_map → create_rig_from_mapping.body_joint_map"
                ),
            )
            self.assertIn(
                "hik_ui.py:42 • HikUi.build_full_rig • generated project call site",
                visible_text,
            )
            self.assertNotIn("{'file':", visible_text)
        finally:
            editor.close()


if __name__ == "__main__":
    unittest.main()

