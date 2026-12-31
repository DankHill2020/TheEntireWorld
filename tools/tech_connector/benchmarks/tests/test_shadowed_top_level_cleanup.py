"""Cleanup of duplicate top-level definitions preserves Python's effective owner."""

from __future__ import annotations

import ast
import unittest

from tech_connector.services.project_edit_workflow_part_02 import _remove_shadowed_top_level_functions


class ShadowedTopLevelCleanupTests(unittest.TestCase):
    def test_only_earlier_shadowed_function_is_removed(self) -> None:
        source = (
            "def value():\n    return 1\n\n"
            "def unrelated():\n    return 3\n\n"
            "def value():\n    return 2\n"
        )
        cleaned = _remove_shadowed_top_level_functions(source)
        names = [node.name for node in ast.parse(cleaned).body if isinstance(node, ast.FunctionDef)]
        self.assertEqual(names, ["unrelated", "value"])
        namespace: dict = {}
        exec(cleaned, namespace)
        self.assertEqual(namespace["value"](), 2)

    def test_single_definition_stays_byte_identical(self) -> None:
        source = "def value():\n    return 1\n"
        self.assertEqual(_remove_shadowed_top_level_functions(source), source)

    def test_registration_property_and_intervening_uses_are_preserved(self):
        from tech_connector.services.project_edit.source.normalization import _remove_shadowed_class_methods

        for source in (
            "@register\ndef run(): pass\ndef run(): pass\n",
            "def run(): pass\nalias = run\ndef run(): pass\n",
            "def run(): pass\nregister(globals()['run'])\ndef run(): pass\n",
            "def run(first=register()): pass\ndef run(): pass\n",
            "def run(): pass\ndef run(previous=run): pass\n",
        ):
            with self.subTest(source=source):
                self.assertEqual(_remove_shadowed_top_level_functions(source), source)
        source = (
            "class View:\n    @property\n    def label(self): return self._label\n"
            "    @label.setter\n    def label(self, value): self._label = value\n"
        )
        self.assertEqual(_remove_shadowed_class_methods(source), source)

    def test_only_inert_defaults_allow_removing_shadowed_methods(self):
        from tech_connector.services.project_edit.source.normalization import _remove_shadowed_class_methods

        header = "class Brush:\r\n"
        previous = "    def stroke(self, radius=1, *, offset=(-2, 3)): return radius\r\n"
        current = "    def stroke(self, radius=2, *, smooth=True): return radius, smooth\r\n"
        cleaned = _remove_shadowed_class_methods(header + previous + current)
        self.assertEqual(cleaned, header + current)
        for default in ("stroke", "get_setting()", "(0, stroke)", "-'invalid'"):
            with self.subTest(default=default):
                source = header + previous + current.replace("smooth=True", f"smooth={default}")
                self.assertEqual(_remove_shadowed_class_methods(source), source)

    def test_binding_used_in_an_intervening_default_survives(self):
        source = (
            "def render(scale=1): return scale\n"
            "def export(*, draw=render): return draw()\n"
            "def render(scale=2): return scale\n"
        )
        self.assertEqual(_remove_shadowed_top_level_functions(source), source)

    def test_import_cleanup_keeps_distinct_providers_and_rebindings(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from tech_connector.services.project_edit.repair.imports import (
            _remove_generated_self_imports,
            _remove_shadowed_and_duplicate_generated_imports,
        )

        with TemporaryDirectory() as root:
            package = Path(root) / "widgets"
            package.mkdir()
            for name in ("__init__", "buttons", "labels"):
                (package / f"{name}.py").touch()
            path = str(package / "panel.py")
            source = (
                "import widgets.buttons\nimport widgets.labels\n"
                "from other.panel import View\nclass View(View): pass\n"
            )
            self.assertEqual(_remove_generated_self_imports(path, source), source)
            files = [(path, "", source)]
            self.assertEqual(_remove_shadowed_and_duplicate_generated_imports(files, root), files)
            duplicate = "import widgets.buttons\n" + source
            self.assertEqual(_remove_shadowed_and_duplicate_generated_imports(
                [(path, "", duplicate)], root
            ), files)
            self.assertEqual(_remove_generated_self_imports(
                path, "from .panel import View\nclass View: pass\n"
            ), "class View: pass\n")

    def test_editor_cleanup_preserves_literals_imports_and_operators(self):
        from unittest.mock import patch
        from tech_connector.services import editor_code_quality_service as quality

        source = (
            "import register_host\r\n"
            "text = '''x == None  \r\n\tNone != y  \r\n'''\r\n"
            "enabled = proxy == None  # None == proxy   \r\n"
        )
        with patch.object(quality, "_ruff_fix_source", return_value=(None, [])), \
             patch.object(quality, "_black_format_source", return_value=(None, [])):
            result, _ = quality.fix_python_quality_issues(source)
        self.assertEqual(result, source.replace("proxy   \r\n", "proxy\r\n"))
        self.assertEqual(quality._fallback_reformat_source("bad(  "), "bad(  ")
        rows = quality._ast_style_diagnostics("from module import Type\nvalue: Type = missing\n")
        self.assertEqual([item.code for item in rows], ["F821"])


if __name__ == "__main__":
    unittest.main()
