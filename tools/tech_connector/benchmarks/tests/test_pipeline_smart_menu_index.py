"""Headless checks for the pipeline Smart menu's full tool inventory."""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tech_connector.game_engine.integration.dcc_smart_search_service import smart_search_suggestions
from tech_connector.ui.pipeline_node_view import PipelineNodeView


class PipelineSmartMenuIndexTest(unittest.TestCase):
    def test_host_alias_finds_function_indexed_from_nested_root(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            package = root / "maya_tools"
            package.mkdir()
            db_path = root / "index.sqlite"
            connection = sqlite3.connect(str(db_path))
            connection.executescript(
                "CREATE TABLE files (id INTEGER PRIMARY KEY, path TEXT, rel_path TEXT, module TEXT);"
                "CREATE TABLE symbols (file_id INTEGER, name TEXT, qualname TEXT, kind TEXT, signature TEXT, docstring TEXT);"
            )
            connection.execute(
                "INSERT INTO files VALUES (?, ?, ?, ?)",
                (1, str(package / "Rigging" / "create_rig.py"), "create_rig.py", "create_rig"),
            )
            connection.execute(
                "INSERT INTO symbols VALUES (?, ?, ?, ?, ?, ?)",
                (1, "create_rig_from_mapping", "create_rig_from_mapping", "function", "(body_joint_map, face_joint_map)", "Build a rig."),
            )
            connection.commit()
            connection.close()

            matches = smart_search_suggestions(
                "Maya.create_rig_from",
                package_dirs=[package],
                db_path=db_path,
            )

            self.assertEqual(1, len(matches))
            self.assertEqual(
                "maya_tools.Rigging.create_rig.create_rig_from_mapping",
                matches[0].value,
            )

    def test_colon_host_scope_does_not_fall_back_to_global_package_search(self):
        with tempfile.TemporaryDirectory() as folder:
            started = __import__("time").perf_counter()
            matches = smart_search_suggestions(
                "Maya:Rigging",
                package_dirs=[],
                db_path=Path(folder) / "missing.sqlite",
            )
            elapsed = __import__("time").perf_counter() - started

        self.assertLess(elapsed, 1.0)
        self.assertIsInstance(matches, list)

    def test_autocomplete_asset_candidates_do_not_probe_live_bridges(self):
        from tech_connector.app.main_window_chat_capability_mixin import (
            MainWindowChatCapabilityMixin,
        )

        class FailOnBridgeAccess:
            def __getattr__(self, name):
                raise AssertionError(f"autocomplete accessed live bridge through {name}")

        window = SimpleNamespace(
            current_session=None,
            unreal_project_snapshot="",
            command_router=FailOnBridgeAccess(),
        )
        matches = MainWindowChatCapabilityMixin._asset_mention_candidates(
            window,
            "Maya:Rigging",
            include_index=False,
            include_live_dcc=False,
            text_context="@Maya:Rigging",
        )

        self.assertEqual([], matches)

    def test_search_cache_includes_every_addable_package_function(self):
        symbols = [
            {
                "name": f"publish_asset_{index}",
                "kind": "function",
                "provider_id": f"package_{index % 4}",
                "file_path": f"C:/depot/tools/package_{index % 4}/publish_{index}.py",
            }
            for index in range(45)
        ]
        symbols.append({
            "name": "publish_remote_asset",
            "kind": "function",
            "provider_id": "remote_package",
            "public_tool": True,
        })
        view = SimpleNamespace(tool_symbols=symbols)

        rows = PipelineNodeView._build_tool_symbol_search_cache(view)
        indexed_names = {row["symbol"]["name"] for row in rows}

        self.assertTrue({symbol["name"] for symbol in symbols}.issubset(indexed_names))

        view._tool_symbol_search_cache = rows
        view._tool_symbol_search_cache_dirty = False
        matches = PipelineNodeView._filtered_tool_symbols_for_context_menu(
            view, "publish_asset", require_query=True, limit=31
        )
        self.assertEqual(31, len(matches))

    def test_same_named_static_methods_in_different_classes_remain_distinct(self):
        symbols = [
            {
                "name": "export_fbx",
                "kind": "function",
                "provider_id": "maya",
                "file_path": "C:/depot/tools/maya_tools/export.py",
                "class_name": class_name,
                "callable_scope": "static_method",
            }
            for class_name in ("CharacterExporter", "PropExporter")
        ]
        view = SimpleNamespace(tool_symbols=symbols)
        rows = PipelineNodeView._build_tool_symbol_search_cache(view)
        methods = [row["symbol"] for row in rows if row["symbol"].get("name") == "export_fbx"]

        self.assertEqual({"CharacterExporter", "PropExporter"}, {row["class_name"] for row in methods})


if __name__ == "__main__":
    unittest.main()
