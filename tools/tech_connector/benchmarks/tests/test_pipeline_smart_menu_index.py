"""Headless checks for the pipeline Smart menu's full tool inventory."""

import unittest
from types import SimpleNamespace

from tech_connector.ui.pipeline_node_view import PipelineNodeView


class PipelineSmartMenuIndexTest(unittest.TestCase):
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
