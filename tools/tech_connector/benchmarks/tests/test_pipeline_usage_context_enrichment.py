"""Producer/consumer context must remain grounded, selectable, and inspectable."""

from pathlib import Path
import json
import sqlite3
from tempfile import TemporaryDirectory
import textwrap
import unittest

from tech_connector.services.pipeline_usage_context_service import (
    enrich_symbols_with_project_usage,
    infer_project_usage_context,
)
from tech_connector.services.tool_discovery_service import extract_symbols_from_file
from tech_connector.knowledge.build_knowledge_index_v2 import extract_python_symbols, index_file, init_db
from tech_connector.services.prompt.pipeline_prompt_flow_service import resolve_pipeline_prompt_flow
from tech_connector.services.workflow_service import resolve_workflow_intent


class PipelineUsageContextEnrichmentTest(unittest.TestCase):
    def test_conditional_fallback_import_does_not_hide_native_usage_flow(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            files = {
                "pkg/setup_hik.py": """
                    def create_rig_mapping():
                        return {}, {}
                """,
                "pkg/create_rig.py": """
                    def create_rig_from_mapping(body_joint_map, face_joint_map, mapping_only=False):
                        return body_joint_map, face_joint_map
                """,
                "pkg/ui.py": """
                    if MAYA_HOST:
                        from pkg import setup_hik, create_rig
                    else:
                        from pkg.fallback import setup_hik, create_rig

                    def build_full_rig():
                        body_joint_map, face_joint_map = setup_hik.create_rig_mapping()
                        return create_rig.create_rig_from_mapping(
                            body_joint_map, face_joint_map, mapping_only=True
                        )
                """,
            }
            symbols = []
            for relative, source in files.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(textwrap.dedent(source), encoding="utf-8")
                symbols.extend(extract_symbols_from_file(path))

            target = next(
                symbol for symbol in enrich_symbols_with_project_usage(symbols, [str(root)])
                if symbol.get("name") == "create_rig_from_mapping"
            )

            patterns = target.get("usage_patterns") or []
            self.assertTrue(patterns)
            self.assertEqual(
                "create_rig_mapping",
                patterns[0]["inputs"]["body_joint_map"]["producer_name"],
            )

    def _fixture(self, root: Path) -> list[dict]:
        files = {
            "pkg/producer.py": """
                def create_rig_mapping(root_joint=None):
                    body_joint_map = {"root": root_joint}
                    face_joint_map = {"jaw": "jaw_jnt"}
                    return body_joint_map, face_joint_map
            """,
            "pkg/consumer.py": """
                def create_rig_from_mapping(body_joint_map, face_joint_map):
                    return bool(body_joint_map), bool(face_joint_map)
            """,
            "pkg/workflow_a.py": """
                from pkg import producer, consumer

                def run_primary():
                    body_joint_map, face_joint_map = producer.create_rig_mapping("root")
                    return consumer.create_rig_from_mapping(body_joint_map, face_joint_map)
            """,
            "pkg/workflow_b.py": """
                from pkg import producer, consumer

                def run_preview():
                    body_joint_map, face_joint_map = producer.create_rig_mapping("preview_root")
                    return consumer.create_rig_from_mapping(
                        body_joint_map=body_joint_map,
                        face_joint_map=face_joint_map,
                    )
            """,
            "pkg/hik_ui.py": """
                from pkg import consumer

                class HikUi:
                    def wire(self):
                        self.build_button.clicked.connect(self.build_full_rig)

                    def create_rig_mapping(self):
                        return True

                    def build_full_rig(self):
                        self.create_rig_mapping()
            """,
        }
        symbols: list[dict] = []
        for relative, source in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(source), encoding="utf-8")
            symbols.extend(extract_symbols_from_file(path))
        return symbols

    def test_tuple_returns_bind_both_inputs_and_keep_contexts_separate(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            symbols = enrich_symbols_with_project_usage(self._fixture(root), [str(root)])
            target = next(
                symbol for symbol in symbols
                if symbol.get("function_path") == "pkg.consumer.create_rig_from_mapping"
            )

            patterns = target.get("usage_patterns") or []
            self.assertEqual(2, len(patterns))
            self.assertEqual(
                {"run_primary workflow", "run_preview workflow"},
                {pattern["title"] for pattern in patterns},
            )
            for pattern in patterns:
                self.assertEqual(
                    ["pkg.producer.create_rig_mapping"],
                    pattern["predecessors"],
                )
                self.assertEqual(
                    {
                        "body_joint_map": "body_joint_map",
                        "face_joint_map": "face_joint_map",
                    },
                    {
                        name: binding["output"]
                        for name, binding in pattern["inputs"].items()
                    },
                )
                self.assertEqual(
                    {"pkg.producer.create_rig_mapping"},
                    {binding["producer"] for binding in pattern["inputs"].values()},
                )
                self.assertTrue(pattern["evidence"][0]["file"].endswith(("workflow_a.py", "workflow_b.py")))

            contexts = target.get("project_contexts") or []
            self.assertTrue(any(context.get("handler") == "HikUi.build_full_rig" for context in contexts))
            ui_context = next(context for context in contexts if context.get("handler") == "HikUi.build_full_rig")
            self.assertEqual("ui_workflow_entrypoint", ui_context["kind"])
            self.assertEqual("medium", ui_context["confidence"])
            self.assertTrue(ui_context["signals"][0]["line"] > 0)

    def test_saved_workflow_registers_flat_cross_host_context_without_bridge_nodes(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            workflow_dir = root / "workflows" / "cross_dcc"
            workflow_dir.mkdir(parents=True)
            producer = {
                "name": "export_character",
                "kind": "function",
                "provider_id": "maya",
                "function_path": "maya_tools.export_character",
                "params": [],
                "outputs": [{"name": "character_file", "annotation": "str"}],
            }
            bridge = {
                "name": "dispatch_payload",
                "kind": "function",
                "provider_id": "core",
                "function_path": "tech_connector.bridges.dispatch_payload",
                "context_role": "transport",
                "params": [{"name": "payload"}],
                "outputs": [{"name": "payload"}],
            }
            consumer = {
                "name": "import_character",
                "kind": "function",
                "provider_id": "blender",
                "function_path": "blender_tools.import_character",
                "params": [{"name": "source_file", "annotation": "str"}],
                "outputs": [{"name": "character"}],
            }
            manifest = {
                "schema": "ai_studio.workflow.v1",
                "goal": "Character handoff",
                "steps": [
                    {"step_index": 1, "symbol": producer, "literal_values": {"preset": "hero"}},
                    {"step_index": 2, "symbol": bridge},
                    {"step_index": 3, "symbol": consumer},
                ],
                "data_links": [
                    {
                        "from_step": 1,
                        "from_output": "character_file",
                        "to_step": 2,
                        "to_input": "payload",
                    },
                    {
                        "from_step": 2,
                        "from_output": "payload",
                        "to_step": 3,
                        "to_input": "source_file",
                    },
                ],
                "flow_links": [
                    {"from_step": 1, "to_step": 2},
                    {"from_step": 2, "to_step": 3},
                ],
            }
            manifest_path = workflow_dir / "character_handoff.workflow.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            enriched = enrich_symbols_with_project_usage(
                [producer, bridge, consumer],
                [str(root)],
            )

            target = next(row for row in enriched if row.get("function_path") == consumer["function_path"])
            pattern = next(
                row for row in target.get("usage_patterns") or []
                if row.get("context_source") == "saved_workflow_recipe"
            )
            self.assertEqual([producer["function_path"]], pattern["predecessors"])
            self.assertEqual(producer["function_path"], pattern["inputs"]["source_file"]["producer"])
            self.assertEqual("cross_host", pattern["inputs"]["source_file"]["connection_kind"])
            self.assertNotIn(bridge["function_path"], pattern["predecessors"])

    def test_runtime_usage_inference_understands_tuple_unpacking(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            symbols = enrich_symbols_with_project_usage(self._fixture(root), [str(root)])
            producer = next(
                symbol for symbol in symbols
                if symbol.get("function_path") == "pkg.producer.create_rig_mapping"
            )
            consumer = next(
                symbol for symbol in symbols
                if symbol.get("function_path") == "pkg.consumer.create_rig_from_mapping"
            )
            result = infer_project_usage_context(
                [
                    {"symbol": producer, "params": producer["params"], "outputs": producer["outputs"]},
                    {"symbol": consumer, "params": consumer["params"], "outputs": consumer["outputs"]},
                ],
                [str(root)],
                time_budget_seconds=5.0,
            )

            self.assertEqual(
                {
                    ("body_joint_map", "body_joint_map"),
                    ("face_joint_map", "face_joint_map"),
                },
                {(link["from_output"], link["to_input"]) for link in result["links"]},
            )

    def test_knowledge_index_captures_returns_flows_and_ui_callbacks(self):
        source = textwrap.dedent("""
            def create_rig_mapping():
                body_joint_map = {}
                face_joint_map = {}
                return body_joint_map, face_joint_map

            def build_full_rig(button):
                button.clicked.connect(run_rig)
                body_joint_map, face_joint_map = create_rig_mapping()
                return create_rig_from_mapping(body_joint_map, face_joint_map)
        """)
        symbols = {symbol.name: symbol for symbol in extract_python_symbols(source)}

        producer = symbols["create_rig_mapping"]
        self.assertEqual(
            [("body_joint_map", 0), ("face_joint_map", 1)],
            [(row["name"], row["position"]) for row in producer.return_provenance],
        )
        consumer_owner = symbols["build_full_rig"]
        self.assertEqual(2, len(consumer_owner.data_flows))
        mapping_call = next(call for call in consumer_owner.call_sites if call.name == "create_rig_mapping")
        self.assertEqual(["body_joint_map", "face_joint_map"], mapping_call.assigned_targets)
        ui_call = next(call for call in consumer_owner.call_sites if call.name.endswith(".connect"))
        self.assertEqual("run_rig", ui_call.ui_callback)

    def test_knowledge_database_persists_rich_context_columns(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "flow.py"
            path.write_text(textwrap.dedent("""
                def producer():
                    body = {}
                    face = {}
                    return body, face

                def ui(button):
                    button.clicked.connect(run)
                    body, face = producer()
                    return consume(body, face)
            """), encoding="utf-8")
            connection = sqlite3.connect(":memory:")
            try:
                init_db(connection)
                self.assertTrue(index_file(connection, root, path))
                producer_row = connection.execute(
                    "SELECT return_provenance_json FROM symbols WHERE name = 'producer'"
                ).fetchone()
                ui_row = connection.execute(
                    "SELECT data_flows_json FROM symbols WHERE name = 'ui'"
                ).fetchone()
                call_row = connection.execute(
                    "SELECT assigned_targets_json FROM symbol_calls WHERE call_name = 'producer'"
                ).fetchone()
                callback_row = connection.execute(
                    "SELECT ui_callback FROM symbol_calls WHERE ui_callback <> ''"
                ).fetchone()
                self.assertIn("tuple_position", producer_row[0])
                self.assertIn("consumer_call", ui_row[0])
                self.assertEqual('[\"body\", \"face\"]', call_row[0])
                self.assertEqual("run", callback_row[0])
            finally:
                connection.close()

    def test_tool_catalog_exposes_named_dict_return_keys(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "records.py"
            path.write_text(
                "def inspect_asset():\n    return {'body_joint_map': {}, 'face_joint_map': {}}\n",
                encoding="utf-8",
            )
            symbol = extract_symbols_from_file(path)[0]
            self.assertEqual(
                ["body_joint_map", "face_joint_map"],
                [output["name"] for output in symbol["outputs"]],
            )
            self.assertEqual(
                ["dict_key", "dict_key"],
                [row["kind"] for row in symbol["return_provenance"]],
            )

    def test_named_dict_outputs_flow_through_subscript_access(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            files = {
                "pkg/maps.py": """
                    def inspect_mapping():
                        return {'body_joint_map': {}, 'face_joint_map': {}}
                """,
                "pkg/rig.py": """
                    def create_rig_from_mapping(body_joint_map, face_joint_map):
                        return True
                """,
                "pkg/run.py": """
                    from pkg import maps, rig

                    def run():
                        mapping = maps.inspect_mapping()
                        return rig.create_rig_from_mapping(
                            mapping['body_joint_map'],
                            mapping['face_joint_map'],
                        )
                """,
            }
            symbols = []
            for relative, source in files.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(textwrap.dedent(source), encoding="utf-8")
                symbols.extend(extract_symbols_from_file(path))

            enriched = enrich_symbols_with_project_usage(symbols, [str(root)])
            target = next(
                symbol for symbol in enriched
                if symbol.get("function_path") == "pkg.rig.create_rig_from_mapping"
            )
            pattern = target["usage_patterns"][0]
            self.assertEqual(
                {
                    "body_joint_map": "body_joint_map",
                    "face_joint_map": "face_joint_map",
                },
                {
                    name: binding["output"]
                    for name, binding in pattern["inputs"].items()
                },
            )

    def test_nested_function_returns_do_not_pollute_outer_outputs_or_flows(self):
        source = textwrap.dedent("""
            def outer():
                def inner():
                    hidden_body = {}
                    hidden_face = {}
                    return hidden_body, hidden_face
                visible_result = make_visible()
                consume_visible(visible_result)
                return visible_result
        """)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "nested.py"
            path.write_text(source, encoding="utf-8")
            catalog = {
                symbol["qualified_name"]: symbol
                for symbol in extract_symbols_from_file(path)
            }
        self.assertEqual(
            ["visible_result"],
            [output["name"] for output in catalog["outer"]["outputs"]],
        )
        indexed = {
            symbol.qualname: symbol for symbol in extract_python_symbols(source)
        }
        outer = indexed["outer"]
        self.assertEqual(
            ["visible_result"],
            [row["name"] for row in outer.return_provenance],
        )
        self.assertEqual(
            {"make_visible", "consume_visible"},
            {call.name for call in outer.call_sites},
        )
        self.assertNotIn("hidden_body", str(outer.data_flows))

    def test_unrelated_ui_callback_is_not_attached_as_target_context(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            files = {
                "pkg/producer.py": "def prepare_rig():\n    return {}\n",
                "pkg/consumer.py": "def publish_rig(rig):\n    return rig\n",
                "pkg/workflow.py": """
                    from pkg import producer, consumer
                    def run_publish():
                        rig = producer.prepare_rig()
                        return consumer.publish_rig(rig)
                """,
                "pkg/ui.py": """
                    from pkg import consumer
                    class Window:
                        def wire(self):
                            self.preview.clicked.connect(self.preview_texture)
                        def preview_texture(self):
                            return refresh_thumbnail()
                """,
            }
            symbols = []
            for relative, source in files.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(textwrap.dedent(source), encoding="utf-8")
                symbols.extend(extract_symbols_from_file(path))
            target = next(
                symbol for symbol in enrich_symbols_with_project_usage(symbols, [str(root)])
                if symbol.get("function_path") == "pkg.consumer.publish_rig"
            )
            self.assertFalse(target.get("project_contexts"))

    def test_prompt_pipeline_expands_grounded_mapping_dependency_and_links(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            files = {
                "pkg/setup_hik.py": """
                    def create_rig_mapping(root_joint=None):
                        body_joint_map = {'root': root_joint}
                        face_joint_map = {}
                        return body_joint_map, face_joint_map
                """,
                "pkg/create_rig.py": """
                    def create_rig_from_mapping(body_joint_map, face_joint_map):
                        return True
                """,
                "pkg/hik_ui.py": """
                    from pkg import create_rig
                    class Window:
                        def wire(self):
                            self.build.clicked.connect(self.build_full_rig)
                        def create_rig_mapping(self):
                            return True
                        def build_full_rig(self):
                            self.create_rig_mapping()
                """,
                "pkg/operation.py": """
                    from pkg import setup_hik, create_rig
                    def execute():
                        body_joint_map, face_joint_map = setup_hik.create_rig_mapping()
                        return create_rig.create_rig_from_mapping(
                            body_joint_map, face_joint_map
                        )
                """,
            }
            for relative, source in files.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(textwrap.dedent(source), encoding="utf-8")

            plan = resolve_workflow_intent(
                "Build a pipeline using create_rig_from_mapping",
                [str(root)],
            )

            self.assertTrue(plan["success"], plan.get("diagnostics"))
            self.assertEqual(
                ["create_rig_mapping", "create_rig_from_mapping"],
                [step["symbol"]["name"] for step in plan["steps"]],
            )
            self.assertEqual(
                {
                    (1, "body_joint_map", 2, "body_joint_map"),
                    (1, "face_joint_map", 2, "face_joint_map"),
                },
                {
                    (
                        link["from_step"], link["from_output"],
                        link["to_step"], link["to_input"],
                    )
                    for link in plan["data_links"]
                },
            )
            self.assertFalse(plan.get("capability_gaps"))

    def test_canonical_prompt_flow_materializes_context_expansion(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            producer = root / "setup.py"
            consumer = root / "build.py"
            workflow = root / "run.py"
            producer.write_text(textwrap.dedent("""
                def prepare_asset():
                    asset = {'ready': True}
                    return asset
            """), encoding="utf-8")
            consumer.write_text(textwrap.dedent("""
                def publish_asset(asset):
                    return asset
            """), encoding="utf-8")
            workflow.write_text(textwrap.dedent("""
                import setup, build
                def run():
                    asset = setup.prepare_asset()
                    return build.publish_asset(asset)
            """), encoding="utf-8")

            flow = resolve_pipeline_prompt_flow(
                "Build a pipeline using publish_asset",
                [str(root)],
                host_hint="maya",
            )

            self.assertEqual("pipeline_graph", flow["route_decision"]["route"])
            plan = flow.get("workflow_plan") or {}
            self.assertTrue(plan.get("success"), plan.get("diagnostics"))
            self.assertEqual(
                ["prepare_asset", "publish_asset"],
                [step["symbol"]["name"] for step in plan["steps"]],
            )
            self.assertEqual(1, len(plan["data_links"]))

    def test_prompt_pipeline_does_not_add_unrelated_functions_without_evidence(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tools.py").write_text(textwrap.dedent("""
                def summarize_scene():
                    return 'summary'
                def delete_scene():
                    return True
                def open_widget():
                    return True
            """), encoding="utf-8")

            plan = resolve_workflow_intent(
                "Build a pipeline using summarize_scene",
                [str(root)],
            )

            self.assertTrue(plan["success"], plan.get("diagnostics"))
            self.assertEqual(
                ["summarize_scene"],
                [step["symbol"]["name"] for step in plan["steps"]],
            )
            self.assertFalse(plan["data_links"])

    def test_repository_rig_workflow_uses_setup_hik_and_keeps_hik_ui_as_evidence(self):
        repo = Path(__file__).resolve().parents[3]
        paths = [
            repo / "maya_tools/Rigging/mocap/setup_hik.py",
            repo / "maya_tools/Rigging/create_rig.py",
            repo / "maya_tools/Rigging/mocap/hik_ui.py",
            repo / "tech_connector/game_engine/integration/dcc_operation_service.py",
        ]
        symbols = []
        for path in paths:
            symbols.extend(extract_symbols_from_file(path))

        enriched = enrich_symbols_with_project_usage(symbols, [str(repo)])
        target = next(
            symbol for symbol in enriched
            if symbol.get("function_path")
            == "maya_tools.Rigging.create_rig.create_rig_from_mapping"
        )
        patterns = target.get("usage_patterns") or []
        rig_pattern = next(
            pattern for pattern in patterns
            if set((pattern.get("inputs") or {}))
            == {"body_joint_map", "face_joint_map"}
        )
        self.assertEqual(
            ["maya_tools.Rigging.mocap.setup_hik.create_rig_mapping"],
            rig_pattern["predecessors"],
        )
        self.assertEqual(
            {"body_joint_map", "face_joint_map"},
            {
                binding["output"]
                for binding in rig_pattern["inputs"].values()
            },
        )
        self.assertTrue(
            any(
                context.get("file", "").endswith("hik_ui.py")
                and context.get("handler", "").endswith("build_full_rig")
                for context in target.get("project_contexts") or []
            )
        )
        self.assertNotIn(
            "maya_tools.Rigging.mocap.hik_ui.HikUi.create_rig_mapping",
            rig_pattern["predecessors"],
        )


if __name__ == "__main__":
    unittest.main()
