from __future__ import annotations

from collections import OrderedDict
import sqlite3

from reasoning_runtime import SymbolQuery
from tech_connector.knowledge import python_ast
from tech_connector.services import symbol_lookup_service
from tech_connector.services import ollama_service
from tech_connector.services.symbol_lookup_service import TechConnectorSymbolLookupProvider


def test_python_ast_cache_evicts_old_source_under_memory_pressure(monkeypatch) -> None:
    monkeypatch.setattr(python_ast, "_AST_CACHE_MAX_BYTES", 4_000)
    monkeypatch.setattr(python_ast, "_ast_cache", OrderedDict())
    monkeypatch.setattr(python_ast, "_ast_cache_bytes", 0)

    for index in range(20):
        source = f"def function_{index}(value):\n    return value + {index}\n" + ("# padding\n" * 20)
        assert python_ast.extract_python_symbols_from_text(source)[0]["name"] == f"function_{index}"

    stats = python_ast.ast_cache_stats()
    assert stats["estimated_bytes"] <= stats["max_bytes"]
    assert 0 < stats["entries"] < 20


def test_oversized_python_source_is_not_retained(monkeypatch) -> None:
    monkeypatch.setattr(python_ast, "_AST_CACHE_MAX_BYTES", 128)
    monkeypatch.setattr(python_ast, "_ast_cache", OrderedDict())
    monkeypatch.setattr(python_ast, "_ast_cache_bytes", 0)

    symbols = python_ast.extract_python_symbols_from_text(
        "def large_function():\n    return 1\n" + ("# large\n" * 100)
    )

    assert symbols[0]["name"] == "large_function"
    assert python_ast.ast_cache_stats()["entries"] == 0


def _symbol_database(path, name: str) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            f"""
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
            INSERT INTO files VALUES (1, 'C:/project/{name}.py', '{name}.py', 'project');
            INSERT INTO symbols VALUES (1, 1, '{name}', '{name}', 'function', 1, 2);
            INSERT INTO symbol_lookup VALUES ('build', 'token', 10.0, 1);
            """
        )


def test_whole_project_symbol_caches_use_lru_project_limit(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(symbol_lookup_service, "_SYMBOL_CACHES", OrderedDict())
    created = []
    for index in range(symbol_lookup_service._SYMBOL_CACHE_PROJECT_LIMIT + 2):
        database = tmp_path / f"symbols_{index}.sqlite3"
        _symbol_database(database, f"build_asset_{index}")
        provider = TechConnectorSymbolLookupProvider(project_root=str(tmp_path), db_path=database)
        hits = provider.find_symbols(SymbolQuery(query="build asset", limit=10))
        assert hits
        created.append(str(database.resolve()))

    assert len(symbol_lookup_service._SYMBOL_CACHES) == symbol_lookup_service._SYMBOL_CACHE_PROJECT_LIMIT
    assert created[0] not in symbol_lookup_service._SYMBOL_CACHES
    assert created[-1] in symbol_lookup_service._SYMBOL_CACHES


def test_tagged_ollama_model_does_not_probe_server_inventory(monkeypatch) -> None:
    def unexpected_probe(*_args, **_kwargs):
        raise AssertionError("tagged model resolution must not contact Ollama")

    monkeypatch.setattr(ollama_service, "installed_ollama_models", unexpected_probe)
    assert ollama_service.resolve_ollama_model_name("qwen2.5-coder:14b") == "qwen2.5-coder:14b"


def test_unavailable_ollama_inventory_is_negative_cached(monkeypatch) -> None:
    calls = 0

    def unavailable(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise OSError("offline")

    monkeypatch.setattr(ollama_service, "_installed_models_cache", (0.0, ()))
    monkeypatch.setattr(ollama_service.urllib.request, "urlopen", unavailable)

    assert ollama_service.installed_ollama_models(timeout_seconds=0.01) == []
    assert ollama_service.installed_ollama_models(timeout_seconds=0.01) == []
    assert calls == 1
