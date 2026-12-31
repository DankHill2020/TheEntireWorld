from __future__ import annotations

"""SQLite-backed canonical registry with deterministic migration and filtering."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
import json
from hashlib import sha256
from pathlib import Path
import re
import sqlite3
from typing import Iterable, Iterator, Mapping

from .spec import CapabilityCompatibility, CapabilityDependency, CapabilityPort, CapabilitySpec, version_key, version_satisfies


NOISE_PARTS = frozenset({
    ".git", ".venv", "venv", "site-packages", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".tech_connector", "build", "dist", "node_modules",
    "generated", "cache", "caches",
})


def is_indexable_source(path: str | Path) -> bool:
    if not str(path):
        return True
    parts = {part.lower() for part in Path(str(path).replace("\\", "/")).parts}
    return not bool(parts & NOISE_PARTS)


@dataclass(frozen=True)
class MigrationReport:
    imported: int = 0
    skipped_noise: int = 0
    invalid: int = 0
    conflicts: int = 0


class CanonicalCapabilityRegistry:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path))
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA journal_mode=WAL")
            return connection
        except sqlite3.Error:
            connection.close()
            raise

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """Commit or roll back before releasing the database and WAL handles."""
        with closing(self._connect()) as connection, connection:
            yield connection

    def _initialize(self) -> None:
        with self._transaction() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS registry_meta (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS capabilities (
                    id TEXT NOT NULL,
                    version TEXT NOT NULL,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    language TEXT NOT NULL,
                    entrypoint TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    enabled INTEGER NOT NULL,
                    spec_json TEXT NOT NULL,
                    PRIMARY KEY (id, version)
                );
                CREATE TABLE IF NOT EXISTS dependencies (
                    capability_id TEXT NOT NULL,
                    capability_version TEXT NOT NULL,
                    dependency_id TEXT NOT NULL,
                    version_constraint TEXT NOT NULL,
                    optional INTEGER NOT NULL,
                    PRIMARY KEY (capability_id, capability_version, dependency_id)
                );
                CREATE INDEX IF NOT EXISTS capabilities_name_idx ON capabilities(name);
                CREATE INDEX IF NOT EXISTS dependencies_target_idx ON dependencies(dependency_id);
            """)
            connection.execute(
                "INSERT OR REPLACE INTO registry_meta(key, value) VALUES('schema', 'tech_connector.capability_registry.v2')"
            )

    def upsert(self, spec: CapabilitySpec) -> bool:
        if spec.entrypoint and not is_indexable_source(spec.entrypoint.split(":", 1)[0]):
            return False
        with self._transaction() as connection:
            self._upsert_connection(connection, spec)
        return True

    @staticmethod
    def _upsert_connection(connection: sqlite3.Connection, spec: CapabilitySpec) -> None:
        connection.execute(
                """INSERT INTO capabilities(id, version, name, category, language, entrypoint, digest, enabled, spec_json)
                   VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id, version) DO UPDATE SET
                     name=excluded.name, category=excluded.category, language=excluded.language,
                     entrypoint=excluded.entrypoint, digest=excluded.digest, enabled=excluded.enabled,
                     spec_json=excluded.spec_json""",
                (spec.id, spec.version, spec.name, spec.category, spec.language, spec.entrypoint,
                 spec.digest, int(spec.enabled), spec.canonical_json()),
        )
        connection.execute(
                "DELETE FROM dependencies WHERE capability_id=? AND capability_version=?",
                (spec.id, spec.version),
        )
        connection.executemany(
                "INSERT INTO dependencies VALUES(?,?,?,?,?)",
                [(spec.id, spec.version, dep.capability_id, dep.version, int(dep.optional))
                 for dep in spec.dependencies],
        )

    def upsert_many(self, specs: Iterable[CapabilitySpec]) -> int:
        imported = 0
        with self._transaction() as connection:
            for spec in specs:
                if spec.entrypoint and not is_indexable_source(spec.entrypoint.split(":", 1)[0]):
                    continue
                self._upsert_connection(connection, spec)
                imported += 1
        return imported

    def get(self, capability_id: str, version: str | None = None) -> CapabilitySpec | None:
        query = "SELECT spec_json FROM capabilities WHERE id=? AND enabled=1"
        params: list[str] = [capability_id]
        constrained = bool(version and any(marker in version for marker in ("*", ">", "^", "~")))
        if version and not constrained:
            query += " AND version=?"
            params.append(version)
        query += " ORDER BY version"
        with self._transaction() as connection:
            rows = connection.execute(query, params).fetchall()
        specs = [CapabilitySpec.from_dict(json.loads(row[0])) for row in rows]
        if not specs:
            return None
        if version and constrained:
            specs = [spec for spec in specs if version_satisfies(spec.version, version)]
        return max(specs, key=lambda item: version_key(item.version)) if specs else None

    def search(self, text: str = "", *, category: str = "", limit: int = 50) -> list[CapabilitySpec]:
        query = "SELECT spec_json FROM capabilities WHERE enabled=1"
        params: list[object] = []
        if text:
            query += " AND (id LIKE ? OR name LIKE ? OR spec_json LIKE ?)"
            token = f"%{text}%"
            params.extend((token, token, token))
        if category:
            query += " AND category=?"
            params.append(category)
        query += " ORDER BY id, version DESC LIMIT ?"
        params.append(max(1, int(limit)))
        with self._transaction() as connection:
            rows = connection.execute(query, params).fetchall()
        return [CapabilitySpec.from_dict(json.loads(row[0])) for row in rows]

    def dependents(self, capability_id: str) -> list[str]:
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT DISTINCT capability_id FROM dependencies WHERE dependency_id=? ORDER BY capability_id",
                (capability_id,),
            ).fetchall()
        return [str(row[0]) for row in rows]

    def iter_specs(self) -> Iterator[CapabilitySpec]:
        with self._transaction() as connection:
            rows = connection.execute("SELECT spec_json FROM capabilities ORDER BY id, version").fetchall()
        for row in rows:
            yield CapabilitySpec.from_dict(json.loads(row[0]))

    def count(self, *, enabled_only: bool = False) -> int:
        query = "SELECT COUNT(*) FROM capabilities"
        if enabled_only:
            query += " WHERE enabled=1"
        with self._transaction() as connection:
            return int(connection.execute(query).fetchone()[0])

    def migrate_legacy_entries(self, entries: Iterable[Mapping[str, object]]) -> MigrationReport:
        imported = skipped = invalid = conflicts = 0
        seen: set[tuple[str, str]] = set()
        specs: list[CapabilitySpec] = []
        for entry in entries:
            source_path = str(entry.get("file_path") or "")
            if source_path and not is_indexable_source(source_path):
                skipped += 1
                continue
            try:
                spec = CapabilitySpec.from_legacy(entry)
            except (KeyError, TypeError, ValueError):
                invalid += 1
                continue
            key = (spec.id, spec.version)
            if key in seen:
                conflicts += 1
                continue
            seen.add(key)
            specs.append(spec)
        imported = self.upsert_many(specs)
        return MigrationReport(imported, skipped, invalid, conflicts)

    def migrate_legacy_json(self, path: str | Path) -> MigrationReport:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(payload, Mapping):
            entries = payload.get("capabilities") or payload.get("entries") or []
        else:
            entries = payload
        return self.migrate_legacy_entries(entries)

    def migrate_project_sqlite(self, path: str | Path) -> MigrationReport:
        """Import the older symbol registry while excluding environments and generated output."""
        imported = skipped = invalid = conflicts = 0
        source = sqlite3.connect(str(path))
        source.row_factory = sqlite3.Row
        try:
            columns = {row[1] for row in source.execute("PRAGMA table_info(capabilities)")}
            if not {"name", "source_file"}.issubset(columns):
                return MigrationReport(invalid=1)
            rows = source.execute("SELECT * FROM capabilities ORDER BY source_file, name").fetchall()
            seen: set[str] = set()
            specs: list[CapabilitySpec] = []
            for row in rows:
                source_file = str(row["source_file"] or "")
                if not is_indexable_source(source_file):
                    skipped += 1
                    continue
                name = str(row["name"] or "").strip()
                if not name:
                    invalid += 1
                    continue
                suffix = sha256(f"{source_file}:{name}".encode("utf-8")).hexdigest()[:12]
                slug = re.sub(r"[^a-z0-9_.-]+", "_", name.lower()).strip("_.-") or "symbol"
                capability_id = f"symbol.{slug}.{suffix}"
                if capability_id in seen:
                    conflicts += 1
                    continue
                seen.add(capability_id)
                try:
                    input_payload = json.loads(row["inputs_json"] or "[]") if "inputs_json" in columns else []
                    output_payload = json.loads(row["outputs_json"] or "[]") if "outputs_json" in columns else []
                    requires = json.loads(row["requires_json"] or "[]") if "requires_json" in columns else []
                    tags = json.loads(row["tags_json"] or "[]") if "tags_json" in columns else []
                    risk = str(row["risk"] or "low") if "risk" in columns else "low"
                    app = str(row["app"] or "General") if "app" in columns else "General"
                    spec = CapabilitySpec(
                        id=capability_id, name=name,
                        description=str(row["docstring"] or "") if "docstring" in columns else "",
                        category="indexed_symbol", entrypoint=source_file,
                        inputs=self._ports_from_legacy(input_payload),
                        outputs=self._ports_from_legacy(output_payload, required=False),
                        dependencies=tuple(CapabilityDependency(str(item)) for item in (requires or []) if str(item)),
                        effects=("read",) if risk == "low" else ("execute",),
                        permissions=() if risk == "low" else ("workspace.write",),
                        tags=tuple(str(item) for item in (tags or [])),
                        compatibility=CapabilityCompatibility(hosts=(app.lower(),)),
                    )
                except (TypeError, ValueError, json.JSONDecodeError):
                    invalid += 1
                    continue
                specs.append(spec)
            imported = self.upsert_many(specs)
        finally:
            source.close()
        return MigrationReport(imported, skipped, invalid, conflicts)

    @staticmethod
    def _ports_from_legacy(payload: object, *, required: bool = True) -> tuple:
        if isinstance(payload, Mapping):
            items = payload.items()
        elif isinstance(payload, list):
            items = ((str(item.get("name", "")), item) if isinstance(item, Mapping) else (str(item), {}) for item in payload)
        else:
            items = ()
        ports = []
        for name, definition in items:
            if not name:
                continue
            definition = definition if isinstance(definition, Mapping) else {}
            ports.append(CapabilityPort(
                name=str(name), type=str(definition.get("type") or "any"),
                required=bool(definition.get("required", required)),
                default=definition.get("default"), description=str(definition.get("description") or ""),
            ))
        return tuple(ports)
