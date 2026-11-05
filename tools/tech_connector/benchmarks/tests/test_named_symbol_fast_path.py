"""Explicit symbol shortcut must leave descriptive searches to project search."""

from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from reasoning_runtime.engine.request_context import RequestContext
from tech_connector.engine.request_engine import RequestEngine


class NamedSymbolFastPathTests(unittest.TestCase):
    def test_relative_pronoun_is_not_an_identifier(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            request = RequestContext(
                text="Where is the function that exports textures from Substance Painter? Give its file path and signature.",
                project_roots=(temporary,), index_state="ready",
            )
            self.assertIsNone(RequestEngine()._fast_named_symbol_lookup(request))

    def test_exact_name_includes_current_signature(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "export.py"
            source.write_text(
                "def export_textures(path: str, *, preset: str = 'PBR') -> bool:\n"
                "    return bool(path)\n", encoding="utf-8",
            )
            hit = SimpleNamespace(
                name="export_textures", qualname="export_textures", kind="function",
                path=str(source), start_line=80,
            )
            request = RequestContext(
                text="Find the function export_textures and give its signature.",
                project_roots=(temporary,), index_state="ready",
            )
            with patch("tech_connector.services.symbol_lookup_service.find_symbols", return_value=[hit]):
                result = RequestEngine()._fast_named_symbol_lookup(request)
            self.assertIsNotNone(result)
            self.assertEqual(result.action, "answer")
            self.assertIn("export.py:1", result.text)
            self.assertIn("def export_textures(path: str, *, preset: str='PBR') -> bool", result.text)


if __name__ == "__main__":
    unittest.main()
