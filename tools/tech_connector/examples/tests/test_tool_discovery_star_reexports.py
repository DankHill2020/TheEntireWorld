from __future__ import annotations

import os
from pathlib import Path

from tech_connector.services import project_search_service, tool_discovery_service


def _names(path: Path) -> dict[str, dict]:
    return {
        str(symbol.get("name") or ""): symbol
        for symbol in tool_discovery_service.extract_symbols_from_file(path)
    }


def test_star_facade_indexes_public_implementation_symbols(tmp_path: Path) -> None:
    implementation = tmp_path / "implementation.py"
    implementation.write_text(
        "def public_tool(value):\n    return value\n\n"
        "def _private_helper():\n    return None\n",
        encoding="utf-8",
    )
    facade = tmp_path / "facade.py"
    facade.write_text("from implementation import *\n", encoding="utf-8")

    symbols = _names(facade)

    assert "public_tool" in symbols
    assert "_private_helper" not in symbols
    assert symbols["public_tool"]["file_path"] == str(facade.resolve())
    assert symbols["public_tool"]["implementation_file_path"] == str(implementation.resolve())


def test_explicit_all_preserves_private_compatibility_exports(tmp_path: Path) -> None:
    implementation = tmp_path / "implementation.py"
    implementation.write_text(
        "__all__ = ['_compatibility_helper']\n\n"
        "def _compatibility_helper():\n    return 'ok'\n\n"
        "def excluded_public_tool():\n    return 'hidden'\n",
        encoding="utf-8",
    )
    facade = tmp_path / "facade.py"
    facade.write_text("from implementation import *\n", encoding="utf-8")

    symbols = _names(facade)
    assert "_compatibility_helper" in symbols
    assert "excluded_public_tool" not in symbols


def test_facade_cache_invalidates_when_implementation_changes(tmp_path: Path) -> None:
    implementation = tmp_path / "implementation.py"
    implementation.write_text("def first_tool():\n    return 1\n", encoding="utf-8")
    facade = tmp_path / "facade.py"
    facade.write_text("from implementation import *\n", encoding="utf-8")
    assert "first_tool" in _names(facade)

    previous_mtime = implementation.stat().st_mtime
    implementation.write_text("def second_tool():\n    return 2\n", encoding="utf-8")
    os.utime(implementation, (previous_mtime + 2.0, previous_mtime + 2.0))

    symbols = _names(facade)
    assert "second_tool" in symbols
    assert "first_tool" not in symbols


def test_named_compatibility_exports_preserve_index_and_symbol_lookup(tmp_path: Path) -> None:
    implementation = tmp_path / "implementation.py"
    implementation.write_text(
        "__all__ = ['other']\n"
        "def first_tool(): pass\n"
        "def second_tool(): pass\n"
        "def other(): pass\n"
        "def unrelated(): pass\n",
        encoding="utf-8",
    )
    facade = tmp_path / "facade.py"
    facade.write_text(
        "from .implementation import first_tool as first_tool, other\n"
        "from .implementation import second_tool as second_tool\n",
        encoding="utf-8",
    )

    symbols = _names(facade)
    assert set(symbols) == {"first_tool", "second_tool"}
    for name in symbols:
        assert symbols[name]["implementation_file_path"] == str(implementation.resolve())
        result = project_search_service._resolve_explicit_python_symbol(f"facade.{name}", [str(tmp_path)])
        assert result and result[0] == implementation and result[2].name == name
    assert project_search_service._resolve_explicit_python_symbol("facade.unrelated", [str(tmp_path)]) is None


def test_class_reexports_keep_method_owners_and_transitive_cache(tmp_path: Path) -> None:
    implementation = tmp_path / "implementation.py"
    source = (
        "class Reader:\n    def open(self): pass\n    @classmethod\n    def create(cls): pass\n"
        "class Writer:\n    def open(self): pass\n    @staticmethod\n    def flush(): pass\n"
        "class Hidden:\n    def close(self): pass\n"
        "def helper(): pass\n"
    )
    implementation.write_text(source, encoding="utf-8-sig")
    middle = tmp_path / "middle.py"
    middle.write_text("from .implementation import Reader as Reader, Writer as Writer\n", encoding="utf-8")
    facade = tmp_path / "facade.py"
    facade.write_text("from .middle import *\n", encoding="utf-8")

    def indexed():
        return {row["qualified_name"] for row in tool_discovery_service.extract_symbols_from_file(facade)}

    assert indexed() == {"Reader", "Writer", "Reader.open", "Reader.create", "Writer.open", "Writer.flush"}
    resolve = project_search_service._resolve_explicit_python_symbol
    result = resolve("facade.Reader.open", [str(tmp_path)])
    assert result and result[0] == implementation and result[2].lineno == 2
    for name in ("Reader.helper", "Reader.flush", "Hidden.close", "open", "Writer.close"):
        assert resolve("facade." + name, [str(tmp_path)]) is None
    previous = implementation.stat().st_mtime
    implementation.write_text(source.replace("def flush(", "def commit("), encoding="utf-8")
    os.utime(implementation, (previous + 2, previous + 2))
    assert "Writer.commit" in indexed()
    assert "Writer.flush" not in indexed()


def test_catalog_counts_definitions_once_when_reexport_line_numbers_match(tmp_path: Path) -> None:
    from tech_connector.services.api_catalog_service import discover_dcc_api_catalog

    package = tmp_path / "blender_tools"
    package.mkdir()
    (package / "lighting.py").write_text(
        "# Scene lights\ndef add_light(): pass\n", encoding="utf-8"
    )
    facade = package / "scene.py"
    facade.write_text(
        "from .lighting import add_light as add_light\ndef add_camera(): pass\n",
        encoding="utf-8",
    )

    assert set(_names(facade)) == {"add_light", "add_camera"}
    rows = discover_dcc_api_catalog(tools_root=tmp_path, hosts=["blender"])["hosts"]["blender"]
    assert sorted(row["entry_point"] for row in rows) == [
        "blender_tools.lighting.add_light", "blender_tools.scene.add_camera",
    ]
    assert all(not row["ambiguous_name"] for row in rows)
