"""Find imports and callers in the project index."""

from __future__ import annotations

import re
from pathlib import Path

from .project_search_scope import (
    _active_project_roots,
    _connect_index_readonly,
)


def _dependency_graph_rows(question: str, active_path: str | None = None, limit: int = 80) -> list[dict]:
    try:
        from tech_connector.models.constants import project_index_db_path
        from tech_connector.knowledge.search import extract_code_search_terms
    except Exception:
        return []
    if not project_index_db_path().exists():
        return []

    project_roots = _active_project_roots(active_path)
    terms = extract_code_search_terms(question)
    noise = {
        "dependency", "dependencies", "depend", "depends", "import", "imports",
        "project", "file", "files", "module", "modules", "graph", "show", "find",
        "list", "what", "which",
    }
    targets = [term for term in terms if term.lower() not in noise]
    params: list[object] = []
    where = ["d.is_resolved = 1"]
    if targets:
        term_clauses = []
        for term in targets[:6]:
            like = f"%{term}%"
            term_clauses.append(
                "(d.source_path LIKE ? OR d.source_module LIKE ? OR d.import_name LIKE ? OR d.target_path LIKE ? OR d.target_module LIKE ?)"
            )
            params.extend([like, like, like, like, like])
        where.append("(" + " OR ".join(term_clauses) + ")")
    if project_roots:
        root_clauses = []
        for root in project_roots:
            root_clauses.append("(d.source_path LIKE ?)")
            params.append(str(Path(root)) + "%")
        where.append("(" + " OR ".join(root_clauses) + ")")
    params.append(max(1, min(int(limit or 80), 500)))

    try:
        with _connect_index_readonly(project_index_db_path(), timeout=5) as conn:
            rows = conn.execute(
                f"""
                SELECT d.source_path, d.source_module, d.import_name,
                       d.target_path, d.target_module, d.imported_name,
                       d.used_symbol_count, d.resolution_note
                FROM file_dependencies d
                WHERE {' AND '.join(where)}
                ORDER BY d.source_path, d.import_name, d.target_path
                LIMIT ?
                """,
                params,
            ).fetchall()
            return [dict(row) for row in rows]
    except Exception:
        return []


def answer_project_dependency_question(question: str, active_path: str | None = None, limit: int = 80) -> str | None:
    lower = (question or "").lower()
    if not re.search(r"\b(dependency|dependencies|depends on|imports?|import graph)\b", lower):
        return None
    rows = _dependency_graph_rows(question, active_path=active_path, limit=limit)
    if not rows:
        return (
            "No matching dependency graph rows were found in the project index.\n\n"
            "This is a deterministic index answer. If that seems wrong, rebuild the knowledge index so `file_dependencies` is refreshed."
        )
    lines = [
        "Dependency graph matches from the local project index:",
        "",
    ]
    seen = set()
    shown = 0
    for row in rows:
        key = (row.get("source_path"), row.get("import_name"), row.get("target_path"))
        if key in seen:
            continue
        seen.add(key)
        shown += 1
        lines.append(
            f"[{shown}] {row.get('source_path')}\n"
            f"    imports: {row.get('import_name')}\n"
            f"    target: {row.get('target_path') or row.get('target_module') or '(unresolved)'}\n"
            f"    used symbol count: {row.get('used_symbol_count')}"
        )
        if shown >= 40:
            break
    return "\n".join(lines)
