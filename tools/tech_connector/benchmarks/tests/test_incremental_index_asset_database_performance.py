from __future__ import annotations

import sqlite3
import time
from collections import OrderedDict

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.knowledge import build_knowledge_index_v2 as indexer
from tech_connector.services import workflow_service


def test_python_index_uses_one_source_snapshot_for_hash_and_parse(tmp_path, monkeypatch) -> None:
    source = tmp_path / "sample.py"
    source.write_text("def build_asset(value):\n    return value + 1\n", encoding="utf-8")
    connection = sqlite3.connect(":memory:")
    indexer.init_db(connection)
    original_read = type(source).read_bytes
    reads = 0

    def counted_read(path):
        nonlocal reads
        reads += 1
        return original_read(path)

    def unexpected_second_hash(_path):
        raise AssertionError("indexing should hash the source snapshot already used for parsing")

    monkeypatch.setattr(type(source), "read_bytes", counted_read)
    monkeypatch.setattr(indexer, "file_hash", unexpected_second_hash)
    try:
        assert indexer.index_file(connection, tmp_path, source)
        assert reads == 1
        assert connection.execute("SELECT COUNT(*) FROM symbols").fetchone()[0] >= 1
    finally:
        connection.close()


def test_index_reads_imports_once_even_without_symbols_or_imports(tmp_path, monkeypatch) -> None:
    import ast
    from contextlib import closing

    # A file can import tools without defining anything. Conversely, functions
    # without imports must not trigger a second parse to find an empty list.
    sources = (
        ("from .artist import paint as brush, shade\n", ["artist.paint", "artist.shade"]),
        ("class Asset:\n    def name(self): return 'asset'\n", []),
        ("import os\n" + "".join(f"def build_{i}(): pass\n" for i in range(8)), ["os"]),
        ("def unfinished(\n", []),
    )
    original_parse = ast.parse
    parsed = []

    def count_parse(text, *args, **kwargs):
        parsed.append(text)
        return original_parse(text, *args, **kwargs)

    monkeypatch.setattr(indexer, "_CAP_REGISTRY_AVAILABLE", False)
    monkeypatch.setattr(indexer.ast, "parse", count_parse)
    with closing(sqlite3.connect(":memory:")) as connection:
        indexer.init_db(connection)
        for number, (source, expected) in enumerate(sources):
            path = tmp_path / f"module_{number}.py"
            path.write_bytes(source.encode("utf-8"))
            parsed.clear()
            assert indexer.index_file(connection, tmp_path, path)
            assert parsed.count(source) == 1
            rows = connection.execute(
                "SELECT import_name FROM imports WHERE file_id = "
                "(SELECT id FROM files WHERE path = ?) ORDER BY import_name",
                (str(path),),
            )
            assert [row[0] for row in rows] == expected


def test_index_file_can_participate_in_a_batched_transaction(tmp_path) -> None:
    source = tmp_path / "rollback.py"
    source.write_text("def temporary():\n    return True\n", encoding="utf-8")
    connection = sqlite3.connect(":memory:")
    indexer.init_db(connection)
    try:
        assert indexer.index_file(connection, tmp_path, source, commit=False)
        assert connection.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 1
        connection.rollback()
        assert connection.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
    finally:
        connection.close()


def _large_asset_graph(database: AssetDatabase, count: int) -> None:
    rows = [
        (
            f"asset-{index}",
            str(database.database_path.parent / f"asset-{index}.tcasset"),
            "tc.test",
            str(index),
            1,
            index,
            1,
            "ready",
            "{}",
        )
        for index in range(count)
    ]
    edges = [(f"asset-{index}", f"asset-{index + 1}", "hard") for index in range(count - 1)]
    with database._transaction() as connection:
        connection.executemany(
            """
            INSERT INTO assets(
                asset_id, source_path, asset_type, content_hash, size,
                modified_ns, revision, status, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        connection.executemany(
            "INSERT INTO dependencies(asset_id, dependency_id, kind) VALUES (?, ?, ?)",
            edges,
        )


def test_large_dependency_closure_and_reverse_impact_are_single_query_operations(tmp_path) -> None:
    database = AssetDatabase(tmp_path / "assets.sqlite3")
    _large_asset_graph(database, 10_000)

    started = time.perf_counter()
    closure = database.dependency_closure(("asset-0",))
    affected = database.affected_assets(("asset-9999",))
    elapsed = time.perf_counter() - started

    assert len(closure) == 10_000
    assert len(affected) == 10_000
    assert closure[0] == "asset-0"
    assert "asset-9999" in closure
    assert affected[0] == "asset-0"
    assert elapsed < 2.0


def test_dependency_queries_terminate_on_cycles_and_dedupe_multiple_roots(tmp_path) -> None:
    database = AssetDatabase(tmp_path / "assets.sqlite3")
    _large_asset_graph(database, 4)
    with database._transaction() as connection:
        connection.execute(
            "INSERT INTO dependencies(asset_id, dependency_id, kind) VALUES (?, ?, ?)",
            ("asset-3", "asset-0", "cycle"),
        )

    assert database.dependency_closure(("asset-0", "asset-2", "asset-0")) == (
        "asset-0", "asset-1", "asset-2", "asset-3"
    )
    assert database.affected_assets(("asset-1", "asset-1")) == (
        "asset-0", "asset-1", "asset-2", "asset-3"
    )


def test_workflow_discovery_caches_evict_old_project_scopes() -> None:
    cache = OrderedDict()
    for index in range(workflow_service._DISCOVER_SYMBOLS_CACHE_MAX_PROJECTS + 3):
        workflow_service._bounded_cache_put(cache, (f"project-{index}",), (float(index), []))

    assert len(cache) == workflow_service._DISCOVER_SYMBOLS_CACHE_MAX_PROJECTS
    assert ("project-0",) not in cache
    assert (f"project-{workflow_service._DISCOVER_SYMBOLS_CACHE_MAX_PROJECTS + 2}",) in cache


def test_direct_scope_reference_skips_repository_wide_fallback(tmp_path, monkeypatch) -> None:
    folder = tmp_path / "package"
    folder.mkdir()
    source = folder / "target.py"
    source.write_text("def target():\n    return True\n", encoding="utf-8")

    def unexpected_rglob(_path, _pattern):
        raise AssertionError("a valid direct scope must not scan the whole repository")

    monkeypatch.setattr(type(tmp_path), "rglob", unexpected_rglob)
    assert workflow_service._resolve_scope_paths("fix @package/target.py", [str(tmp_path)]) == [
        source.resolve()
    ]
