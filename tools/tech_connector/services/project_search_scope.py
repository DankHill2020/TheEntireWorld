"""Find the active project folders and open the project index for reading."""

from __future__ import annotations

from contextlib import contextmanager
import os
import sqlite3
from pathlib import Path


@contextmanager
def _connect_index_readonly(db_path: Path, timeout: int | float = 5):
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, timeout=timeout, uri=True)
    try:
        conn.execute("PRAGMA query_only = ON")
        conn.row_factory = sqlite3.Row
        yield conn
    finally:
        conn.close()


def _active_project_roots(active_path: str | None = None) -> list[str]:
    roots: list[str] = []
    authoritative_root = ""
    configured_root = str(os.environ.get("TECH_CONNECTOR_PROJECT_ROOT") or "").strip()
    if configured_root:
        try:
            resolved_configured_root = Path(configured_root).expanduser().resolve()
            if resolved_configured_root.is_dir():
                authoritative_root = str(resolved_configured_root)
                roots.append(authoritative_root)
        except (OSError, RuntimeError, ValueError):
            pass
    try:
        from tech_connector.services.settings_service import load_settings
        from tech_connector.models.project import project_roots
        settings = load_settings()
        roots.extend(project_roots(settings))
    except Exception:
        pass

    if active_path:
        try:
            p = Path(active_path).expanduser().resolve()
            start = p.parent if p.is_file() else p
            probe = start
            while probe != probe.parent:
                if (
                    (probe / ".git").exists()
                    or (probe / "app").exists()
                    or (probe / "pyproject.toml").exists()
                    or (probe / ".uproject").exists()
                    or any(probe.glob("*.uproject"))
                ):
                    val = str(probe)
                    if val not in roots:
                        roots.insert(0, val)
                    break
                probe = probe.parent
        except Exception:
            pass
    try:
        from tech_connector.models.constants import TOOLS_ROOT

        tools_root = str(Path(TOOLS_ROOT).resolve())
        if Path(tools_root).is_dir() and tools_root not in roots:
            roots.append(tools_root)
    except Exception:
        pass
    if authoritative_root in roots:
        roots.remove(authoritative_root)
        roots.insert(0, authoritative_root)
    return roots


def detect_search_scope(question: str) -> str:
    lower = (question or "").lower()
    if any(x in lower for x in ("everything", "all indexed", "entire indexed", "global search", "including stdlib", "including engine", "including unreal", "including maya")):
        return "all"
    if any(x in lower for x in ("unreal engine", "engine source")):
        return "engine"
    if any(x in lower for x in (" in unreal", " for unreal", "unreal project", "ue5", "ue4")):
        return "unreal_project"
    if "maya install" in lower or "maya installation" in lower:
        return "maya"
    if any(x in lower for x in (" in maya", " for maya", "maya project")):
        return "maya_project"
    return "project"
