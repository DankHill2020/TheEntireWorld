"""Contract and query plan tests for editor source lookups on existing indexes."""
from contextlib import closing
import sqlite3

import pytest

from tech_connector.knowledge.build_knowledge_index_v2 import ensure_snapshot_indexes, init_db
from tech_connector.services.file_index_service import FileIndexService


@pytest.fixture(scope="module")
def index(tmp_path_factory):
    db = tmp_path_factory.mktemp("snapshots") / "fixture.db"
    with closing(sqlite3.connect(db)) as con:
        init_db(con)
        for i, (root, relative) in enumerate([
            ("C:/one", "pkg/Lib/path_a.py"),
            ("C:/two", "pkg/Lib/path_a.py"),
            ("D:/three", "core/Lib/pathta.py"),
            ("D:/three", "core/Lib/only.py"),
        ], 1):
            path = (root + "/" + relative).replace("/", "\\")
            con.execute("INSERT INTO files(id,root,path,rel_path) VALUES (?,?,?,?)",
                        (i, root, path, relative))
        for row in [(4, "later", 20), (4, "first", 2), (4, "second", 2), (1, "wrong", 1)]:
            con.execute("INSERT INTO symbols(file_id,name,start_line,qualname,kind) VALUES (?,?,?,?,'function')",
                        (*row, row[1]))
            con.execute("INSERT INTO imports(file_id,import_name,lineno) VALUES (?,?,?)", row)
        con.commit()
    return FileIndexService(db)


def test_snapshot_identity_order_limits_and_legacy_migration(index, tmp_path):
    with closing(sqlite3.connect(index.db_path)) as src, closing(sqlite3.connect(tmp_path/"old.db")) as dst:
        src.backup(dst)
    index = FileIndexService(tmp_path/"old.db")
    def snapshot():
        exact = index.get_file_snapshot(r"D:\three\core\Lib\only.py", symbol_limit=2)
        assert [s["name"] for s in exact["symbols"]] == ["first", "second"]
        assert [i["import_name"] for i in exact["imports"]] == ["first", "second", "later"]
        for name in ("d:/THREE/core/lib/only.py", "core/Lib/ONLY.py", r"lib\only.py"):
            assert index.get_file_snapshot(name, symbol_limit=2) == exact
        return exact

    expected = snapshot()
    with closing(sqlite3.connect(index.db_path)) as con:
        for key in ("files_snapshot_path", "files_snapshot_relative", "symbols_file_line", "imports_file_line"):
            con.execute("DROP INDEX idx_" + key)
        con.commit()
    assert snapshot() == expected
    with closing(sqlite3.connect(index.db_path)) as con:
        ensure_snapshot_indexes(con)
        ensure_snapshot_indexes(con)
        assert con.total_changes == 0
        con.commit()
    assert snapshot() == expected


@pytest.mark.parametrize("request_path", [
    "C:/other/core/Lib/only.py", "/other/Lib/only.py", r"\\server\share\Lib\only.py",
    "missing/Lib/only.py", "pkg/Lib/path_a.py", "Lib/path_a.py", "Lib/only%.py",
    "Lib/patht_.py", "Lib/%a.py", "../Lib/only.py",
])
def test_snapshot_never_guesses_an_unrelated_file(index, request_path):
    assert index.get_file_snapshot(request_path) is None


def test_actual_lookup_queries_seek_by_key_without_sorting(index, monkeypatch):
    statements = []
    connect = sqlite3.connect

    def traced(*args, **kwargs):
        con = connect(*args, **kwargs)
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(sqlite3, "connect", traced)
    assert index.get_file_snapshot("D:/three/core/lib/only.py")
    assert index.get_file_snapshot("core/lib/only.py")
    assert index.get_file_snapshot("C:/missing/more/other.py") is None
    with closing(connect(index.db_path)) as con:
        plans = [r[3] for query in statements if query.lstrip().upper().startswith("SELECT")
                 for r in con.execute("EXPLAIN QUERY PLAN " + query)]
    assert plans and all("SCAN " not in p and "TEMP B-TREE" not in p for p in plans), plans
    for name in ("files_snapshot_path", "files_snapshot_relative", "symbols_file_line", "imports_file_line"):
        assert any("idx_" + name in p for p in plans), plans


def test_readers_use_committed_journal_while_indexer_is_open(tmp_path, monkeypatch):
    from tech_connector.knowledge import search
    from tech_connector.services import project_search_service, symbol_lookup_service

    db = tmp_path / "live.sqlite"
    monkeypatch.setattr(search, "_index_db_path", lambda *_: db)
    provider = symbol_lookup_service.TechConnectorSymbolLookupProvider(db_path=db)
    with closing(sqlite3.connect(db)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        init_db(writer)
        writer.commit()
        plan = writer.execute(
            "EXPLAIN QUERY PLAN SELECT text FROM chunks WHERE file_id = ? ORDER BY chunk_index", (1,)
        ).fetchall()
        assert any("idx_chunks_file_order" in row[3] for row in plan)
        assert all("SCAN " not in row[3] and "TEMP B-TREE" not in row[3] for row in plan)
        writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        writer.execute("INSERT INTO files(root,path,rel_path) VALUES ('root','root/current.py','current.py')")
        writer.commit()
        writer.execute("INSERT INTO files(root,path,rel_path) VALUES ('root','root/pending.py','pending.py')")
        assert db.with_name(db.name + "-wal").stat().st_size > 0
        readers = (
            FileIndexService(db)._connect(),
            project_search_service._connect_index_readonly(db),
            search._connect_index(),
            provider._connect(),
        )
        for reader in readers:
            with reader as con:
                assert [row[0] for row in con.execute("SELECT rel_path FROM files")] == ["current.py"]
                with pytest.raises(sqlite3.OperationalError, match="readonly"):
                    con.execute("DELETE FROM files")
        query = symbol_lookup_service.SymbolQuery(query="current file")
        assert symbol_lookup_service._cached_symbol_rows(db, query, ["current"]) is None


def test_repo_map_uses_requested_or_active_project_index(tmp_path, monkeypatch):
    from tech_connector.models.constants import project_index_db_path
    from tech_connector.services.repo_map_service import build_repo_map

    for name in ("outer", "other"):
        root = tmp_path / name
        db = project_index_db_path(root)
        db.parent.mkdir(parents=True)
        with closing(sqlite3.connect(db)) as con:
            init_db(con)
            con.execute("INSERT INTO files(root,path,rel_path) VALUES (?,?,?)",
                        (str(root), str(root / (name + ".py")), name + ".py"))
            con.commit()
    monkeypatch.setenv("TECH_CONNECTOR_PROJECT_ROOT", str(tmp_path / "outer"))
    assert build_repo_map()["file_count"] == 1
    assert build_repo_map(project_root=str(tmp_path / "other"))["file_count"] == 1
    assert build_repo_map(project_root=str(tmp_path / "absent"))["file_count"] == 0
