from __future__ import annotations

import sqlite3

from reasoning_runtime import SymbolQuery
from tech_connector.services import symbol_lookup_service
from tech_connector.services.symbol_lookup_service import TechConnectorSymbolLookupProvider


def test_exact_name_lookup_does_not_build_whole_index_cache(tmp_path) -> None:
    database = tmp_path / "symbols.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE files (
                id INTEGER PRIMARY KEY, path TEXT, rel_path TEXT, source_scope TEXT
            );
            CREATE TABLE symbols (
                id INTEGER PRIMARY KEY, file_id INTEGER, name TEXT, qualname TEXT,
                kind TEXT, start_line INTEGER, end_line INTEGER
            );
            CREATE TABLE symbol_lookup (
                key TEXT, match_kind TEXT, weight REAL, symbol_id INTEGER
            );
            INSERT INTO files VALUES (1, 'C:/project/module.py', 'module.py', 'project');
            INSERT INTO symbols VALUES (1, 1, 'build_asset', 'build_asset', 'function', 3, 5);
            INSERT INTO symbol_lookup VALUES ('build_asset', 'exact', 100.0, 1);
            """
        )
    symbol_lookup_service._SYMBOL_CACHES.clear()
    provider = TechConnectorSymbolLookupProvider(project_root=str(tmp_path), db_path=database)

    hits = provider.find_symbols(SymbolQuery(query="build_asset", limit=10))

    assert [hit.name for hit in hits] == ["build_asset"]
    assert symbol_lookup_service._SYMBOL_CACHES == {}
