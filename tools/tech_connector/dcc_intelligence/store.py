"""Persistence layer for DCC local intelligence."""
from __future__ import annotations

import difflib
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .schema import DDL, INDEXES, SCHEMA_VERSION


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, sort_keys=True)


def _norm_key(value: str) -> str:
    return str(value or "").strip().lower()


@dataclass(frozen=True)
class ProjectRef:
    id: int
    dcc: str
    name: str
    root_path: str


class IntelligenceStore:
    """Small SQLite wrapper intentionally kept dependency-free."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self._in_transaction = False
        self.apply_schema()

    def close(self) -> None:
        self.conn.close()

    def apply_schema(self) -> None:
        needs_fts_rebuild = not self.conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?",
            (SCHEMA_VERSION,),
        ).fetchone() if self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone() else True
        with self.conn:
            for statement in DDL:
                self.conn.execute(statement)
            for statement in INDEXES:
                self.conn.execute(statement)
            if needs_fts_rebuild:
                self.conn.execute("INSERT INTO python_api_fts(python_api_fts) VALUES ('rebuild')")
            self.conn.execute(
                "INSERT OR IGNORE INTO schema_migrations(version, description) VALUES (?, ?)",
                (SCHEMA_VERSION, "add full-text Python API search"),
            )

    @contextmanager
    def transaction(self):
        """Group store writes into a single commit. Nested writes join the outer scope."""
        if self._in_transaction:
            yield
            return
        self._in_transaction = True
        try:
            with self.conn:
                yield
        finally:
            self._in_transaction = False

    def upsert_project(self, dcc: str, name: str, root_path: str | Path) -> ProjectRef:
        root = str(Path(root_path).resolve())
        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO projects(dcc, name, root_path, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(root_path) DO UPDATE SET
                    dcc=excluded.dcc,
                    name=excluded.name,
                    updated_at=CURRENT_TIMESTAMP
                """,
                (dcc, name, root),
            )
        row = self.conn.execute("SELECT * FROM projects WHERE root_path = ?", (root,)).fetchone()
        return ProjectRef(id=row["id"], dcc=row["dcc"], name=row["name"], root_path=row["root_path"])

    def upsert_asset(self, project_id: int, dcc: str, **data: Any) -> None:
        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO assets(project_id, dcc, asset_path, asset_name, asset_type, package_path,
                                   class_name, modified_at, size_bytes, content_hash, metadata_json, indexed_at)
                VALUES (:project_id, :dcc, :asset_path, :asset_name, :asset_type, :package_path,
                        :class_name, :modified_at, :size_bytes, :content_hash, :metadata_json, CURRENT_TIMESTAMP)
                ON CONFLICT(project_id, asset_path) DO UPDATE SET
                    dcc=excluded.dcc,
                    asset_name=excluded.asset_name,
                    asset_type=excluded.asset_type,
                    package_path=excluded.package_path,
                    class_name=excluded.class_name,
                    modified_at=excluded.modified_at,
                    size_bytes=excluded.size_bytes,
                    content_hash=excluded.content_hash,
                    metadata_json=excluded.metadata_json,
                    indexed_at=CURRENT_TIMESTAMP
                """,
                {
                    "project_id": project_id,
                    "dcc": dcc,
                    "asset_path": data["asset_path"],
                    "asset_name": data.get("asset_name") or Path(data["asset_path"]).name,
                    "asset_type": data.get("asset_type"),
                    "package_path": data.get("package_path"),
                    "class_name": data.get("class_name"),
                    "modified_at": data.get("modified_at"),
                    "size_bytes": data.get("size_bytes"),
                    "content_hash": data.get("content_hash"),
                    "metadata_json": _json(data.get("metadata", {})),
                },
            )

    def upsert_function(self, project_id: int, dcc: str, **data: Any) -> None:
        qn = data.get("qualified_name") or data["function_name"]
        with self.transaction():
            self.conn.execute(
                """
                INSERT OR REPLACE INTO functions(project_id, dcc, function_name, qualified_name, source_path,
                                                 class_name, signature, docstring, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, dcc, data["function_name"], qn, data.get("source_path"), data.get("class_name"),
                 data.get("signature"), data.get("docstring"), _json(data.get("metadata", {}))),
            )

    def upsert_class(self, project_id: int, dcc: str, **data: Any) -> None:
        with self.transaction():
            self.conn.execute(
                """
                INSERT OR REPLACE INTO classes(project_id, dcc, class_name, module_name, source_path,
                                               base_class, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    dcc,
                    data["class_name"],
                    data.get("module_name"),
                    data.get("source_path"),
                    data.get("base_class"),
                    _json(data.get("metadata", {})),
                ),
            )

    def upsert_capability(self, project_id: int, dcc: str, **data: Any) -> None:
        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO capabilities(project_id, dcc, name, description, entrypoint, source_path,
                                         risk_level, input_schema_json, output_schema_json, tags_json, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, dcc, name) DO UPDATE SET
                    description=excluded.description,
                    entrypoint=excluded.entrypoint,
                    source_path=excluded.source_path,
                    risk_level=excluded.risk_level,
                    input_schema_json=excluded.input_schema_json,
                    output_schema_json=excluded.output_schema_json,
                    tags_json=excluded.tags_json,
                    metadata_json=excluded.metadata_json
                """,
                (project_id, dcc, data["name"], data.get("description", ""), data.get("entrypoint"),
                 data.get("source_path"), data.get("risk_level", "low"), _json(data.get("input_schema", {})),
                 _json(data.get("output_schema", {})), _json(data.get("tags", [])), _json(data.get("metadata", {}))),
            )

    def upsert_symbol(self, project_id: int, dcc: str, **data: Any) -> None:
        symbol_key = str(data["symbol_key"]).strip()
        source_ref = data.get("source_ref") or ""
        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO symbols(project_id, dcc, symbol_key, symbol_key_norm, symbol_kind,
                                    display_name, qualified_name, source_ref, summary, metadata_json, indexed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(project_id, dcc, symbol_kind, symbol_key_norm, source_ref) DO UPDATE SET
                    symbol_key=excluded.symbol_key,
                    display_name=excluded.display_name,
                    qualified_name=excluded.qualified_name,
                    summary=excluded.summary,
                    metadata_json=excluded.metadata_json,
                    indexed_at=CURRENT_TIMESTAMP
                """,
                (
                    project_id,
                    dcc,
                    symbol_key,
                    _norm_key(symbol_key),
                    data.get("symbol_kind") or "unknown",
                    data.get("display_name"),
                    data.get("qualified_name"),
                    source_ref,
                    data.get("summary"),
                    _json(data.get("metadata", {})),
                ),
            )

    def upsert_python_api(self, project_id: int | None, dcc: str, **data: Any) -> None:
        qualified_name = str(data["qualified_name"]).strip()
        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO python_api(project_id, dcc, qualified_name, object_type,
                                       signature, docstring, source, tags_json, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, dcc, qualified_name) DO UPDATE SET
                    object_type=excluded.object_type,
                    signature=excluded.signature,
                    docstring=excluded.docstring,
                    source=excluded.source,
                    tags_json=excluded.tags_json,
                    metadata_json=excluded.metadata_json
                """,
                (
                    project_id,
                    dcc,
                    qualified_name,
                    data.get("object_type") or "unknown",
                    data.get("signature"),
                    data.get("docstring"),
                    data.get("source"),
                    _json(data.get("tags", [])),
                    _json(data.get("metadata", {})),
                ),
            )

    def add_dependency(self, project_id: int, dcc: str, **data: Any) -> None:
        with self.transaction():
            self.conn.execute(
                """
                INSERT OR IGNORE INTO dependencies(project_id, dcc, source_kind, source_ref, target_kind,
                                                   target_ref, relation, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, dcc, data["source_kind"], data["source_ref"], data["target_kind"],
                 data["target_ref"], data["relation"], _json(data.get("metadata", {}))),
            )

    def add_snapshot(self, project_id: int, dcc: str, **data: Any) -> int:
        with self.transaction():
            cur = self.conn.execute(
                """
                INSERT INTO editor_state_snapshots(project_id, dcc, snapshot_kind, selected_json, open_document,
                                                   active_level, loaded_assets_json, state_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, dcc, data.get("snapshot_kind", "manual"), _json(data.get("selected", [])),
                 data.get("open_document"), data.get("active_level"), _json(data.get("loaded_assets", [])),
                 _json(data.get("state", {}))),
            )
            return int(cur.lastrowid)

    def add_execution(self, project_id: int, dcc: str, **data: Any) -> int:
        with self.transaction():
            cur = self.conn.execute(
                """
                INSERT INTO execution_history(project_id, dcc, request_text, action_name, target_ref, status,
                                              risk_level, summary, result_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, dcc, data["request_text"], data.get("action_name"), data.get("target_ref"),
                 data.get("status", "planned"), data.get("risk_level", "unknown"), data.get("summary"),
                 _json(data.get("result", {}))),
            )
            return int(cur.lastrowid)

    def upsert_semantic_entity(self, project_id: int, dcc: str, **data: Any) -> None:
        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO semantic_entities(
                    project_id, dcc, entity_key, entity_kind, display_name, path,
                    class_name, parent_key, fingerprint, confidence, source,
                    metadata_json, indexed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(project_id, dcc, entity_key) DO UPDATE SET
                    entity_kind=excluded.entity_kind,
                    display_name=excluded.display_name,
                    path=excluded.path,
                    class_name=excluded.class_name,
                    parent_key=excluded.parent_key,
                    fingerprint=excluded.fingerprint,
                    confidence=excluded.confidence,
                    source=excluded.source,
                    metadata_json=excluded.metadata_json,
                    indexed_at=CURRENT_TIMESTAMP
                """,
                (
                    project_id,
                    dcc,
                    data["entity_key"],
                    data["entity_kind"],
                    data.get("display_name"),
                    data.get("path"),
                    data.get("class_name"),
                    data.get("parent_key"),
                    data.get("fingerprint"),
                    float(data.get("confidence", 1.0)),
                    data.get("source"),
                    _json(data.get("metadata", {})),
                ),
            )

    def upsert_semantic_relation(self, project_id: int, dcc: str, **data: Any) -> None:
        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO semantic_relations(
                    project_id, dcc, source_key, relation, target_key,
                    confidence, source, metadata_json, indexed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(project_id, dcc, source_key, relation, target_key) DO UPDATE SET
                    confidence=excluded.confidence,
                    source=excluded.source,
                    metadata_json=excluded.metadata_json,
                    indexed_at=CURRENT_TIMESTAMP
                """,
                (
                    project_id,
                    dcc,
                    data["source_key"],
                    data["relation"],
                    data["target_key"],
                    float(data.get("confidence", 1.0)),
                    data.get("source"),
                    _json(data.get("metadata", {})),
                ),
            )

    def apply_live_project_context(self, project_id: int, dcc: str, scope: str,
                                   records: list[dict], removed: list[str]) -> None:
        """Atomically update one observed stream in the existing semantic index.

        No per-poll snapshot history or second asset database. Relationships for
        updated/deleted sources are replaced, so old dependencies cannot linger.
        """
        source = "live_project_context:" + scope
        def key(path):
            return source + ":" + path
        with self.transaction():
            # Retire the previous scene/process on this endpoint. Never leave
            # its discovery rows searchable after a project switch/restart.
            for table in ("semantic_relations", "semantic_entities"):
                self.conn.execute(f"DELETE FROM {table} WHERE dcc=? AND source=? AND project_id<>?",
                    (dcc, source, project_id))
            for path in removed:
                self.conn.execute("DELETE FROM semantic_entities WHERE project_id=? AND dcc=? AND entity_key=? AND source=?",
                    (project_id, dcc, key(path), source))
                self.conn.execute("DELETE FROM semantic_relations WHERE project_id=? AND dcc=? AND source=? AND (source_key=? OR target_key=?)",
                    (project_id, dcc, source, key(path), key(path)))
            for row in records:
                entity_key = key(row["key"])
                self.conn.execute("""INSERT INTO semantic_entities(project_id,dcc,entity_key,entity_kind,display_name,
                    path,fingerprint,confidence,source,metadata_json,indexed_at) VALUES(?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
                    ON CONFLICT(project_id,dcc,entity_key) DO UPDATE SET entity_kind=excluded.entity_kind,
                    display_name=excluded.display_name,path=excluded.path,fingerprint=excluded.fingerprint,
                    source=excluded.source,metadata_json=excluded.metadata_json,indexed_at=CURRENT_TIMESTAMP""",
                    (project_id, dcc, entity_key, row.get("kind", "asset"), row.get("name", row["key"]),
                     row["key"], row["fingerprint"], 1.0, source, _json(row)))
                self.conn.execute("DELETE FROM semantic_relations WHERE project_id=? AND dcc=? AND source_key=? AND source=?",
                    (project_id, dcc, entity_key, source))
                self.conn.executemany("""INSERT INTO semantic_relations(project_id,dcc,source_key,relation,target_key,
                    confidence,source,metadata_json,indexed_at) VALUES(?,?,?,?,?,1.0,?,'{}',CURRENT_TIMESTAMP)
                    ON CONFLICT(project_id,dcc,source_key,relation,target_key) DO NOTHING""",
                    [(project_id, dcc, entity_key, item.get("relation", "dependency"), key(item["target"]), source)
                     for item in row.get("dependencies", [])])

    def add_semantic_index_run(self, project_id: int, dcc: str, **data: Any) -> int:
        with self.transaction():
            cur = self.conn.execute(
                """
                INSERT INTO semantic_index_runs(
                    project_id, dcc, run_kind, status, coverage_json, errors_json,
                    metadata_json, completed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    dcc,
                    data.get("run_kind", "full"),
                    data["status"],
                    _json(data.get("coverage", {})),
                    _json(data.get("errors", [])),
                    _json(data.get("metadata", {})),
                    data.get("completed_at"),
                ),
            )
            return int(cur.lastrowid)

    def latest_semantic_index_run(self, project_id: int, dcc: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM semantic_index_runs WHERE project_id=? AND dcc=? ORDER BY id DESC LIMIT 1",
            (project_id, dcc),
        ).fetchone()
        return self._row_to_dict(row) if row else None

    def exclude_semantic_path(self, project_id: int, dcc: str, path: str, **data: Any) -> None:
        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO semantic_exclusions(project_id, dcc, entity_path, reason, source, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, dcc, entity_path) DO UPDATE SET
                    reason=excluded.reason,
                    source=excluded.source,
                    metadata_json=excluded.metadata_json,
                    excluded_at=CURRENT_TIMESTAMP
                """,
                (
                    project_id,
                    dcc,
                    path,
                    data.get("reason") or "explicit exclusion",
                    data.get("source") or "unknown",
                    _json(data.get("metadata", {})),
                ),
            )

    def semantic_excluded_paths(self, project_id: int, dcc: str) -> set[str]:
        rows = self.conn.execute(
            "SELECT entity_path FROM semantic_exclusions WHERE project_id=? AND dcc=?",
            (project_id, dcc),
        ).fetchall()
        return {str(row["entity_path"]) for row in rows}

    def add_runtime_observation(self, project_id: int, dcc: str, **data: Any) -> int:
        with self.transaction():
            cur = self.conn.execute(
                """
                INSERT INTO runtime_observations(
                    project_id, dcc, scenario_key, subject_key, status,
                    assertions_json, evidence_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    dcc,
                    data["scenario_key"],
                    data.get("subject_key"),
                    data["status"],
                    _json(data.get("assertions", {})),
                    _json(data.get("evidence", {})),
                ),
            )
            return int(cur.lastrowid)

    def latest_snapshot(self, project_id: int, dcc: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM editor_state_snapshots WHERE project_id=? AND dcc=? ORDER BY id DESC LIMIT 1",
            (project_id, dcc),
        ).fetchone()
        return self._row_to_dict(row) if row else None

    def search_assets(self, project_id: int, query: str, limit: int = 20) -> list[dict[str, Any]]:
        like = f"%{query}%"
        rows = self.conn.execute(
            """
            SELECT * FROM assets
            WHERE project_id=? AND (asset_name LIKE ? OR asset_path LIKE ? OR asset_type LIKE ? OR class_name LIKE ?)
            ORDER BY indexed_at DESC LIMIT ?
            """,
            (project_id, like, like, like, like, limit),
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def search_functions(self, project_id: int, query: str, limit: int = 20, dcc: str | None = None) -> list[dict[str, Any]]:
        like = f"%{query}%"
        if dcc:
            rows = self.conn.execute(
                """
                SELECT * FROM functions
                WHERE project_id=? AND dcc=? AND (function_name LIKE ? OR qualified_name LIKE ? OR docstring LIKE ?)
                LIMIT ?
                """,
                (project_id, dcc, like, like, like, limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """
                SELECT * FROM functions
                WHERE project_id=? AND (function_name LIKE ? OR qualified_name LIKE ? OR docstring LIKE ?)
                LIMIT ?
                """,
                (project_id, like, like, like, limit),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def search_python_api(self, project_id: int, dcc: str, query: str, limit: int = 20) -> list[dict[str, Any]]:
        q = _norm_key(query)
        like = f"%{q}%"
        rows = self.conn.execute(
            """
            SELECT * FROM python_api
            WHERE (project_id=? OR project_id IS NULL) AND dcc=? AND (
                lower(qualified_name) LIKE ? OR
                lower(COALESCE(object_type, '')) LIKE ? OR
                lower(COALESCE(signature, '')) LIKE ? OR
                lower(COALESCE(docstring, '')) LIKE ?
            )
            ORDER BY
                CASE WHEN lower(qualified_name) LIKE ? THEN 0 ELSE 1 END,
                length(qualified_name) ASC
            LIMIT ?
            """,
            (project_id, dcc, like, like, like, like, f"{q}%", limit),
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def search_python_api_names(
        self,
        project_id: int,
        dcc: str,
        query: str,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Fast API candidate retrieval over qualified names only."""
        q = _norm_key(query)
        if not q:
            return []
        like = f"%{q}%"
        rows = self.conn.execute(
            """
            SELECT * FROM python_api
            WHERE (project_id=? OR project_id IS NULL)
              AND dcc=?
              AND lower(qualified_name) LIKE ?
            ORDER BY
                CASE
                    WHEN lower(qualified_name)=? THEN 0
                    WHEN lower(qualified_name) LIKE ? THEN 1
                    ELSE 2
                END,
                length(qualified_name) ASC
            LIMIT ?
            """,
            (project_id, dcc, like, q, f"{q}%", limit),
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_python_api_exact(
        self,
        project_id: int,
        dcc: str,
        qualified_names: list[str],
    ) -> list[dict[str, Any]]:
        """Return exact qualified API rows for one batched validation pass."""

        names = list(dict.fromkeys(
            _norm_key(name) for name in qualified_names if _norm_key(name)
        ))
        if not names:
            return []
        placeholders = ",".join("?" for _name in names)
        rows = self.conn.execute(
            f"""
            SELECT * FROM python_api
            WHERE (project_id=? OR project_id IS NULL)
              AND dcc=?
              AND lower(qualified_name) IN ({placeholders})
            ORDER BY length(qualified_name) ASC
            """,
            (project_id, dcc, *names),
        ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    def search_python_api_fts(
        self,
        project_id: int,
        dcc: str,
        terms: list[str],
        limit: int = 50,
        match_all: bool = False,
    ) -> list[dict[str, Any]]:
        tokens = list(dict.fromkeys(
            token
            for term in terms
            for token in str(term or "").replace("_", " ").split()
            if len(token) > 2
        ))
        if not tokens:
            return []
        operator = " AND " if match_all else " OR "
        match = operator.join(f'"{token.replace(chr(34), chr(34) * 2)}"*' for token in tokens[:12])
        rows = self.conn.execute(
            """
            SELECT p.*, bm25(python_api_fts, 8.0, 1.0, 2.0, 1.0) AS search_rank
            FROM python_api_fts
            JOIN python_api AS p ON p.id=python_api_fts.rowid
            WHERE python_api_fts MATCH ?
              AND (p.project_id=? OR p.project_id IS NULL)
              AND p.dcc=?
            ORDER BY search_rank ASC, length(p.qualified_name) ASC
            LIMIT ?
            """,
            (match, project_id, dcc, limit),
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def python_api_term_frequencies(self, terms: list[str]) -> dict[str, int]:
        normalized = list(dict.fromkeys(_norm_key(term) for term in terms if len(_norm_key(term)) > 2))
        if not normalized:
            return {}
        placeholders = ",".join("?" for _ in normalized)
        rows = self.conn.execute(
            f"SELECT term, doc FROM python_api_fts_vocab WHERE term IN ({placeholders})",
            normalized,
        ).fetchall()
        return {str(row["term"]): int(row["doc"]) for row in rows}

    def suggest_python_api_terms(self, terms: list[str], cutoff: float = 0.78) -> list[str]:
        suggestions = []
        for raw in terms:
            term = _norm_key(raw)
            if len(term) < 5:
                continue
            rows = self.conn.execute(
                """
                SELECT term FROM python_api_fts_vocab
                WHERE term GLOB ?
                  AND length(term) BETWEEN ? AND ?
                ORDER BY doc DESC
                LIMIT 2000
                """,
                (f"{term[0]}*", max(3, len(term) - 2), len(term) + 2),
            ).fetchall()
            match = difflib.get_close_matches(
                term,
                [row["term"] for row in rows],
                n=1,
                cutoff=cutoff,
            )
            if match and match[0] != term:
                suggestions.append(match[0])
        return list(dict.fromkeys(suggestions))

    def get_symbol(self, project_id: int, dcc: str, key: str, limit: int = 20) -> list[dict[str, Any]]:
        key_norm = _norm_key(key)
        rows = self.conn.execute(
            """
            SELECT * FROM symbols
            WHERE project_id=? AND dcc=? AND symbol_key_norm=?
            ORDER BY indexed_at DESC LIMIT ?
            """,
            (project_id, dcc, key_norm, limit),
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def prefix_symbols(self, project_id: int, dcc: str, prefix: str, limit: int = 20) -> list[dict[str, Any]]:
        prefix_norm = _norm_key(prefix)
        rows = self.conn.execute(
            """
            SELECT * FROM symbols
            WHERE project_id=? AND dcc=? AND symbol_key_norm LIKE ?
            ORDER BY symbol_key_norm ASC LIMIT ?
            """,
            (project_id, dcc, f"{prefix_norm}%", limit),
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def search_symbols(self, project_id: int, dcc: str, query: str, limit: int = 20) -> list[dict[str, Any]]:
        q = _norm_key(query)
        prefix_rows = self.prefix_symbols(project_id, dcc, q, limit=limit)
        if len(prefix_rows) >= limit:
            return prefix_rows[:limit]
        like = f"%{q}%"
        rows = self.conn.execute(
            """
            SELECT * FROM symbols
            WHERE project_id=? AND dcc=? AND (
                symbol_key_norm LIKE ? OR
                lower(COALESCE(display_name, '')) LIKE ? OR
                lower(COALESCE(qualified_name, '')) LIKE ? OR
                lower(COALESCE(summary, '')) LIKE ?
            )
            ORDER BY
                CASE WHEN symbol_key_norm LIKE ? THEN 0 ELSE 1 END,
                indexed_at DESC
            LIMIT ?
            """,
            (project_id, dcc, like, like, like, like, f"{q}%", limit),
        ).fetchall()
        combined = prefix_rows + [self._row_to_dict(r) for r in rows]
        seen = set()
        unique = []
        for item in combined:
            marker = item.get("id") or (item.get("symbol_kind"), item.get("symbol_key_norm"), item.get("source_ref"))
            if marker in seen:
                continue
            seen.add(marker)
            unique.append(item)
        return unique[:limit]

    def search_capabilities(self, project_id: int, query: str, limit: int = 20) -> list[dict[str, Any]]:
        terms = [t for t in query.lower().replace("_", " ").split() if len(t) > 2]
        if not terms:
            terms = [query.lower()]
        rows = self.conn.execute("SELECT * FROM capabilities WHERE project_id=?", (project_id,)).fetchall()
        scored: list[tuple[int, dict[str, Any]]] = []
        for row in rows:
            item = self._row_to_dict(row)
            haystack = " ".join(str(item.get(k, "")) for k in ("name", "description", "tags_json", "entrypoint")).lower()
            score = sum(1 for t in terms if t in haystack)
            if score:
                scored.append((score, item))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [x[1] for x in scored[:limit]]

    def search_semantic_entities(
        self, project_id: int, dcc: str, query: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        q = _norm_key(query)
        like = f"%{q}%"
        rows = self.conn.execute(
            """
            SELECT e.*
            FROM semantic_entities AS e
            WHERE e.project_id=? AND e.dcc=?
              AND NOT EXISTS (
                  SELECT 1 FROM semantic_exclusions AS x
                  WHERE x.project_id=e.project_id AND x.dcc=e.dcc AND x.entity_path=e.path
              )
              AND (
                  lower(e.entity_key) LIKE ? OR
                  lower(COALESCE(e.entity_kind, '')) LIKE ? OR
                  lower(COALESCE(e.display_name, '')) LIKE ? OR
                  lower(COALESCE(e.path, '')) LIKE ? OR
                  lower(COALESCE(e.class_name, '')) LIKE ? OR
                  lower(COALESCE(e.metadata_json, '')) LIKE ?
              )
            ORDER BY
                CASE
                    WHEN lower(COALESCE(e.display_name, '')) = ? THEN 0
                    WHEN lower(e.entity_key) LIKE ? THEN 1
                    ELSE 2
                END,
                e.indexed_at DESC
            LIMIT ?
            """,
            (project_id, dcc, like, like, like, like, like, like, q, f"{q}%", limit),
        ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    def semantic_relations_for(
        self, project_id: int, dcc: str, entity_keys: Iterable[str], limit: int = 50
    ) -> list[dict[str, Any]]:
        keys = list(dict.fromkeys(str(key) for key in entity_keys if key))
        if not keys:
            return []
        placeholders = ",".join("?" for _ in keys)
        rows = self.conn.execute(
            f"""
            SELECT * FROM semantic_relations
            WHERE project_id=? AND dcc=?
              AND (source_key IN ({placeholders}) OR target_key IN ({placeholders}))
            ORDER BY id ASC
            LIMIT ?
            """,
            [project_id, dcc, *keys, *keys, limit],
        ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    def related_dependencies(self, project_id: int, refs: Iterable[str], limit: int = 50) -> list[dict[str, Any]]:
        refs = list(refs)
        if not refs:
            return []
        placeholders = ",".join("?" for _ in refs)
        rows = self.conn.execute(
            f"""
            SELECT * FROM dependencies
            WHERE project_id=? AND (source_ref IN ({placeholders}) OR target_ref IN ({placeholders}))
            LIMIT ?
            """,
            [project_id, *refs, *refs, limit],
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        for key, value in list(data.items()):
            if key.endswith("_json") and isinstance(value, str):
                try:
                    data[key[:-5]] = json.loads(value)
                except json.JSONDecodeError:
                    data[key[:-5]] = value
        return data
