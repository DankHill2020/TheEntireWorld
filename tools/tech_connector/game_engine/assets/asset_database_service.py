"""Persistent asset database with dependency-aware derived-data invalidation."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import hashlib
import json
import os
import re
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Callable, Iterable, Iterator

from .asset_metadata_service import ASSET_METADATA_SCHEMA, ensure_asset_metadata


SCHEMA_VERSION = 1
_HASH_CHUNK_SIZE = 1024 * 1024


class _RegistrationLog(dict):
    """Keep exclusively published sources separate from registered asset IDs."""

    def __init__(self):
        super().__init__()
        self.created_sources = {}
        self.versions = {}

    @staticmethod
    def file_versions(path):
        from tech_connector.services.state_inspection import _file_identity

        return _file_identity(path), _file_identity(path.with_name(path.name + ".tcmeta"))

    def matches_files(self, key):
        return self.versions.get(key) == self.file_versions(Path(self[key]["source_path"]))

    def include(self, registrations):
        self.update(registrations)
        self.created_sources.update(registrations.created_sources)
        self.versions.update(registrations.versions)


class _AutoClosingConnection(sqlite3.Connection):
    """Commit or roll back a context, then release its SQLite file handle."""

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> bool | None:
        try:
            return super().__exit__(exc_type, exc, traceback)
        finally:
            self.close()


@dataclass(frozen=True)
class AssetRecord:
    asset_id: str
    source_path: Path
    asset_type: str
    content_hash: str
    size: int
    modified_ns: int
    revision: int
    status: str
    metadata: dict[str, Any]


@dataclass(frozen=True)
class AssetChange:
    sequence: int
    kind: str
    asset_id: str
    affected_assets: tuple[str, ...]
    previous_hash: str = ""
    content_hash: str = ""


@dataclass(frozen=True)
class DerivedArtifact:
    asset_id: str
    key: str
    source_hash: str
    content_hash: str
    path: Path
    metadata: dict[str, Any]


def stable_asset_id(asset_type: str, source_path: str | Path) -> str:
    canonical = _canonical_path(source_path)
    digest = hashlib.sha256(f"{asset_type.casefold()}\0{canonical}".encode("utf-8")).hexdigest()[:24]
    return f"tc.asset.{digest}"


def _assets_for_prompt(connection, prompt: str, size: int, named_only: bool):
    """Rank exact names and IDs, then their ready dependencies, in one transaction."""
    folded = prompt.casefold()

    def mentioned(name):
        return name and name.casefold() in folded and re.search(
            r"(?<!\w)" + re.escape(name) + r"(?!\w)", prompt, re.IGNORECASE
        )

    ids = []
    by_id, by_name = [], []
    for key, source in connection.execute(
        "SELECT asset_id,source_path FROM assets WHERE status='ready' ORDER BY asset_id"
    ):
        ids.append(key)
        if mentioned(key):
            by_id.append(key)
            continue
        filename = source.replace("\\", "/").rsplit("/", 1)[-1]
        stem = filename.rsplit(".", 1)[0]
        if mentioned(stem) or mentioned(stem.split(".", 1)[0]):
            by_name.append(key)
    selected = dict.fromkeys((by_id + by_name)[:size])
    if selected and len(selected) < size:
        placeholders = ",".join("?" for _ in selected)
        edges = connection.execute(
            "SELECT DISTINCT d.dependency_id FROM dependencies d "
            "JOIN assets a ON a.asset_id=d.dependency_id AND a.status='ready' "
            f"WHERE d.asset_id IN ({placeholders}) ORDER BY d.dependency_id",
            tuple(selected),
        )
        for (target,) in edges:
            selected[target] = None
            if len(selected) == size:
                break
    if not named_only and len(selected) < size:
        for key in ids:
            selected[key] = None
            if len(selected) == size:
                break
    return ids, list(selected)


class AssetDatabase:
    """Owns canonical source identities and every artifact derived from them."""

    @staticmethod
    def read_context_batch(database_path, *, cursor=0, batch_size=128):
        """Read bounded live inventory using one read-only consistent snapshot."""
        return AssetDatabase._read_snapshot(database_path, cursor, batch_size)

    @staticmethod
    def read_prompt_context(database_path, prompt: str, *, named_only=False, batch_size=128):
        """Find requested assets across the whole catalog before bounding model input."""
        return AssetDatabase._read_snapshot(database_path, 0, batch_size, prompt, named_only)

    @staticmethod
    @contextmanager
    def read_only_snapshot(database_path: str | Path, *, cache_root: str | Path | None = None) -> Iterator[_AssetSnapshot]:
        """Inspect existing asset records without opening an editor or creating a registry."""
        path = Path(database_path).resolve()
        if not path.is_file():
            raise FileNotFoundError("Select an indexed native-engine project first")
        connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            yield _AssetSnapshot(path, connection, Path(cache_root).expanduser().resolve() if cache_root is not None else None)
        finally:
            connection.close()

    @staticmethod
    def _read_snapshot(database_path, cursor, batch_size, prompt=None, named_only=False):
        start, size = max(0, int(cursor)), max(1, min(256, int(batch_size)))
        with AssetDatabase.read_only_snapshot(database_path) as snapshot:
            connection = snapshot._connection
            path = snapshot.database_path
            if prompt is None:
                ids = [row[0] for row in connection.execute(
                    "SELECT asset_id FROM assets WHERE status='ready' ORDER BY asset_id"
                )]
                selected = ids[start:start + size]
            else:
                ids, selected = _assets_for_prompt(connection, prompt, size, named_only)
            placeholders = ",".join("?" for _ in selected)
            rows = connection.execute(f"SELECT * FROM assets WHERE asset_id IN ({placeholders}) ORDER BY asset_id", selected).fetchall() if selected else []
            dependencies = {}
            if selected:
                for owner, target, kind in connection.execute(
                        f"SELECT asset_id,dependency_id,kind FROM dependencies WHERE asset_id IN ({placeholders}) ORDER BY asset_id,dependency_id", selected):
                    dependencies.setdefault(owner, []).append({"target": target, "relation": kind})
            if prompt is not None:
                order = {key: index for index, key in enumerate(selected)}
                rows.sort(key=lambda row: order[row["asset_id"]])
            records = [{"key": row["asset_id"], "native_name": row["asset_id"], "name": Path(row["source_path"]).stem, "kind": row["asset_type"],
                "properties": {"source_path": row["source_path"], "revision": row["revision"]},
                "dependencies": dependencies.get(row["asset_id"], [])[:64],
                "fingerprint": hashlib.sha256(json.dumps([row["content_hash"], row["revision"], dependencies.get(row["asset_id"], [])]).encode()).hexdigest()}
                for row in rows]
            return {"ok": True, "host": "tech_connector", "identity": {"project": str(path.parent.parent), "database_identity": path.stat().st_ino},
                "cursor": start, "next_cursor": start + len(records), "complete": start + len(records) >= len(ids),
                "catalog_revision": hashlib.sha256(json.dumps(ids).encode()).hexdigest(), "records": records,
                "coverage": "Canonical native-engine asset revisions and first 64 registered dependencies per asset; external edits require asset-index refresh.",
                "read_only": True, "authorizes_edits": False}

    def __init__(self, database_path: str | Path, cache_root: str | Path | None = None) -> None:
        self.database_path = Path(database_path).expanduser().resolve()
        self.cache_root = (
            Path(cache_root).expanduser().resolve()
            if cache_root is not None
            else self.database_path.parent / "derived_data"
        )
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_root.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.RLock()
        self._capture = threading.local()
        self._configure_database()
        self._initialize_schema()

    @contextmanager
    def recovery_batch(self) -> Iterator[AssetDatabase]:
        """Read, compare and restore through the usual API under one SQLite write lock."""
        tracked = getattr(self._capture, "assets", None)
        with self._transaction() as connection:
            batch = _RecoveryBatch(self, connection)
            if tracked is None:
                yield batch
                return
            with batch.track_registrations() as changes:
                yield batch
        # Share only committed registrations with the calling undo journal.
        for key, row in changes.items():
            if tracked.get(key, {}).get("created"):
                row["created"] = True
            tracked[key] = row
            tracked.versions[key] = changes.versions[key]
        tracked.created_sources.update(changes.created_sources)

    @contextmanager
    def track_registrations(self) -> Iterator[dict[str, dict[str, Any]]]:
        """Record identities actually registered on this thread by this database instance."""
        previous = getattr(self._capture, "assets", None)
        self._capture.assets = _RegistrationLog()
        try:
            yield self._capture.assets
        finally:
            self._capture.assets = previous

    def write_properties(
        self, record: AssetRecord, properties: dict[str, Any], *, schema: str | None = None,
    ) -> None:
        """Change only the properties of the registered version of an authored asset.

        The caller remains responsible for registering the resulting dependencies.
        A moved asset, newer registration or unindexed disk edit must be inspected
        before it can be safely changed.
        """
        from tech_connector.services.project_edit.publication import write_reviewed_file

        source = record.source_path
        before = source.read_bytes()
        if hashlib.sha256(before).hexdigest() != record.content_hash or self.asset(record.asset_id) != record:
            raise ValueError("The saved asset changed. Refresh the document before editing.")
        document = json.loads(before)
        if document.get("type_id") != record.asset_type or not isinstance(document.get("properties"), dict):
            raise ValueError("The saved asset is not the expected editable document.")
        if schema is not None:
            document["schema"] = schema
        document["properties"] = properties
        content = json.dumps(document, indent=2, sort_keys=True, allow_nan=False) + "\n"
        write_reviewed_file(source, before, content.encode("utf-8"))

    def register_asset(
        self,
        source_path: str | Path,
        asset_type: str,
        *,
        asset_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        dependencies: Iterable[str | tuple[str, str]] = (),
    ) -> AssetRecord:
        source = Path(source_path).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(source)
        existing_path_record = self.asset_for_path(source)
        preferred_id = str(asset_id or (existing_path_record.asset_id if existing_path_record else ""))
        try:
            identity = ensure_asset_metadata(source, str(asset_type), preferred_asset_id=preferred_id)
            sidecar_persisted = True
        except OSError:
            # Read-only external source roots remain indexable. Project imports
            # should be writable and therefore receive the persistent sidecar.
            identity = {
                "schema": ASSET_METADATA_SCHEMA,
                "asset_id": preferred_id or stable_asset_id(asset_type, source),
                "type_id": str(asset_type),
            }
            sidecar_persisted = False
        return self._record_asset(source, asset_type, identity, sidecar_persisted, asset_id,
                                  metadata, dependencies)

    def _record_asset(self, source, asset_type, identity, sidecar_persisted, asset_id, metadata, dependencies):
        """Index an established identity without writing or repairing its sidecar."""
        canonical = _canonical_path(source)
        resolved_id = str(identity["asset_id"])
        existing_identity_record = self.asset(resolved_id)
        if (
            existing_identity_record is not None
            and _canonical_path(existing_identity_record.source_path) != canonical
            and not asset_id
        ):
            raise ValueError(
                f"Duplicate asset UUID {resolved_id} is assigned to both "
                f"'{existing_identity_record.source_path}' and '{source}'. Import as a new asset or repair its .tcmeta sidecar."
            )
        stat = source.stat()
        content_hash = _file_hash(source)
        record_metadata = dict(metadata or {})
        record_metadata.setdefault("identity_schema", identity.get("schema"))
        record_metadata.setdefault("metadata_sidecar", source.name + ".tcmeta" if sidecar_persisted else "")
        metadata_json = _json(record_metadata)
        tracked = getattr(self._capture, "assets", None)
        with self._transaction() as connection:
            existing = connection.execute(
                "SELECT content_hash, revision FROM assets WHERE asset_id = ?", (resolved_id,)
            ).fetchone()
            revision = int(existing[1]) + int(existing[0] != content_hash) if existing else 1
            connection.execute(
                """
                INSERT INTO assets(asset_id, source_path, asset_type, content_hash, size, modified_ns,
                                   revision, status, metadata_json)
                VALUES(?, ?, ?, ?, ?, ?, ?, 'ready', ?)
                ON CONFLICT(asset_id) DO UPDATE SET
                    source_path=excluded.source_path, asset_type=excluded.asset_type,
                    content_hash=excluded.content_hash, size=excluded.size,
                    modified_ns=excluded.modified_ns, revision=excluded.revision,
                    status='ready', metadata_json=excluded.metadata_json
                """,
                (resolved_id, canonical, str(asset_type), content_hash, stat.st_size, stat.st_mtime_ns, revision, metadata_json),
            )
            self._append_event(
                connection, "registered" if existing is None else "reindexed", resolved_id,
                {"hash": content_hash, "revision": revision},
            )
            if tracked is not None:
                sidecar = source.with_name(source.name + ".tcmeta")
                tracked.versions[resolved_id] = tracked.file_versions(source)
                tracked[resolved_id] = {
                    "created": existing is None or tracked.get(resolved_id, {}).get("created", False),
                    "content_hash": content_hash, "source_path": canonical, "revision": revision,
                    "asset_type": str(asset_type), "metadata_hash": _metadata_hash(record_metadata),
                    "sidecar_hash": _file_hash(sidecar) if sidecar.is_file() else None,
                    "dependencies": [list(edge) for edge in _AssetSnapshot(
                        self.database_path, connection).dependency_edges(resolved_id)],
                }
        if dependencies:
            self.set_dependencies(resolved_id, dependencies)
        record = self.asset(resolved_id)
        if record is None:
            raise RuntimeError(f"Asset registration did not persist: {resolved_id}")
        return record

    def asset(self, asset_id: str) -> AssetRecord | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM assets WHERE asset_id = ?", (str(asset_id),)).fetchone()
        return _asset_record(row) if row else None

    def asset_for_path(self, source_path: str | Path) -> AssetRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM assets WHERE source_path = ?", (_canonical_path(source_path),)
            ).fetchone()
        return _asset_record(row) if row else None

    def list_assets(self, *, status: str | None = None) -> list[AssetRecord]:
        with self._connect() as connection:
            if status is None:
                rows = connection.execute("SELECT * FROM assets ORDER BY asset_id").fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM assets WHERE status = ? ORDER BY asset_id", (str(status),)
                ).fetchall()
        return [_asset_record(row) for row in rows]

    def asset_ids(self) -> tuple[str, ...]:
        """Read identities without decoding every asset's metadata and paths."""
        with self._connect() as connection:
            return tuple(row[0] for row in connection.execute('SELECT asset_id FROM assets ORDER BY asset_id'))

    def set_dependencies(self, asset_id: str, dependencies: Iterable[str | tuple[str, str]]) -> None:
        owner = str(asset_id)
        normalized = [
            (str(value[0]), str(value[1])) if isinstance(value, tuple) else (str(value), "source")
            for value in dependencies
        ]
        if any(dependency == owner for dependency, _kind in normalized):
            raise ValueError("An asset cannot depend on itself.")
        with self._transaction() as connection:
            known = {
                row[0]
                for row in connection.execute(
                    "SELECT asset_id FROM assets WHERE asset_id IN ({})".format(
                        ",".join("?" for _item in [owner, *normalized])
                    ),
                    (owner, *(item[0] for item in normalized)),
                )
            } if normalized else {row[0] for row in connection.execute("SELECT asset_id FROM assets WHERE asset_id = ?", (owner,))}
            missing = sorted({owner, *(item[0] for item in normalized)} - known)
            if missing:
                raise KeyError("Unknown asset dependency IDs: " + ", ".join(missing))
            connection.execute("DELETE FROM dependencies WHERE asset_id = ?", (owner,))
            connection.executemany(
                "INSERT INTO dependencies(asset_id, dependency_id, kind) VALUES(?, ?, ?)",
                ((owner, dependency, kind) for dependency, kind in normalized),
            )
            if owner in self._dependency_closure(connection, [dependency for dependency, _kind in normalized]):
                raise ValueError(f"Asset dependency cycle detected at {owner}.")
            self._append_event(connection, "dependencies_changed", owner, {"dependencies": normalized})
            tracked = getattr(self._capture, "assets", None)
            if tracked is not None and owner in tracked:
                tracked[owner]["dependencies"] = [list(edge) for edge in sorted(normalized)]

    def dependencies(self, asset_id: str) -> tuple[str, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT dependency_id FROM dependencies WHERE asset_id = ? ORDER BY dependency_id", (str(asset_id),)
            ).fetchall()
        return tuple(row[0] for row in rows)

    def dependency_edges(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT dependency_id, kind FROM dependencies WHERE asset_id = ? ORDER BY dependency_id",
                (str(asset_id),),
            ).fetchall()
        return tuple((str(row[0]), str(row[1])) for row in rows)

    def referencers(self, asset_id: str, *, recursive: bool = False) -> tuple[str, ...]:
        target = str(asset_id)
        found: set[str] = set()
        pending = [target]
        with self._connect() as connection:
            while pending:
                current = pending.pop()
                rows = connection.execute(
                    "SELECT asset_id FROM dependencies WHERE dependency_id = ? ORDER BY asset_id",
                    (current,),
                ).fetchall()
                for row in rows:
                    value = str(row[0])
                    if value in found:
                        continue
                    found.add(value)
                    if recursive:
                        pending.append(value)
                if not recursive:
                    break
        return tuple(sorted(found))

    def referencer_edges(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT asset_id, kind FROM dependencies WHERE dependency_id = ? ORDER BY asset_id",
                (str(asset_id),),
            ).fetchall()
        return tuple((str(row[0]), str(row[1])) for row in rows)

    def replace_dependency(self, owner_asset_id: str, old_asset_id: str, new_asset_id: str) -> bool:
        """Replace one dependency while retaining its relationship kind."""
        owner = str(owner_asset_id)
        old = str(old_asset_id)
        new = str(new_asset_id)
        if old == new:
            return False
        with self._transaction() as connection:
            known = {
                str(row[0])
                for row in connection.execute(
                    "SELECT asset_id FROM assets WHERE asset_id IN (?, ?, ?)", (owner, old, new)
                )
            }
            missing = {owner, old, new} - known
            if missing:
                raise KeyError("Unknown asset IDs: " + ", ".join(sorted(missing)))
            row = connection.execute(
                "SELECT kind FROM dependencies WHERE asset_id = ? AND dependency_id = ?", (owner, old)
            ).fetchone()
            if row is None:
                return False
            kind = str(row[0])
            connection.execute(
                "DELETE FROM dependencies WHERE asset_id = ? AND dependency_id = ?", (owner, old)
            )
            connection.execute(
                "INSERT OR REPLACE INTO dependencies(asset_id, dependency_id, kind) VALUES(?, ?, ?)",
                (owner, new, kind),
            )
            if owner in self._dependency_closure(connection, [new]):
                raise ValueError(f"Asset dependency cycle detected at {owner}.")
            self._append_event(
                connection, "dependency_replaced", owner,
                {"previous_dependency": old, "dependency": new, "kind": kind},
            )
        return True

    def unregister_asset(self, asset_id: str) -> AssetRecord:
        """Remove an unreferenced asset record after its source has been safely relocated."""
        record = self.asset(asset_id)
        if record is None:
            raise KeyError(f"Unknown asset: {asset_id}")
        referencers = self.referencers(asset_id)
        if referencers:
            raise ValueError(
                f"Cannot unregister {asset_id}; it is referenced by {len(referencers)} asset(s)."
            )
        with self._transaction() as connection:
            connection.execute("DELETE FROM assets WHERE asset_id = ?", (str(asset_id),))
            self._append_event(
                connection, "unregistered", str(asset_id), {"source_path": str(record.source_path)}
            )
        return record

    def dependency_closure(self, asset_ids: Iterable[str]) -> tuple[str, ...]:
        roots = tuple(dict.fromkeys(str(value) for value in asset_ids))
        if not roots:
            return ()
        with self._connect() as connection:
            return tuple(sorted(self._dependency_closure(connection, roots)))

    def affected_assets(self, asset_ids: Iterable[str]) -> tuple[str, ...]:
        roots = tuple(dict.fromkeys(str(value) for value in asset_ids))
        if not roots:
            return ()
        with self._connect() as connection:
            values = ", ".join("(?)" for _value in roots)
            rows = connection.execute(
                f"""
                WITH RECURSIVE affected(asset_id) AS (
                    SELECT column1 FROM (VALUES {values})
                    UNION
                    SELECT dependencies.asset_id
                    FROM dependencies
                    JOIN affected ON dependencies.dependency_id = affected.asset_id
                )
                SELECT asset_id FROM affected
                """,
                roots,
            ).fetchall()
        return tuple(sorted(str(row[0]) for row in rows))

    def scan_changes(self) -> list[AssetChange]:
        changes: list[AssetChange] = []
        for record in self.list_assets():
            source = record.source_path
            if not source.is_file():
                if record.status != "missing":
                    changes.append(self._record_change(record, "missing", ""))
                continue
            stat = source.stat()
            if stat.st_size == record.size and stat.st_mtime_ns == record.modified_ns and record.status == "ready":
                continue
            current_hash = _file_hash(source)
            kind = "restored" if record.status == "missing" else "changed"
            if current_hash == record.content_hash and record.status == "ready":
                with self._transaction() as connection:
                    connection.execute(
                        "UPDATE assets SET size = ?, modified_ns = ? WHERE asset_id = ?",
                        (stat.st_size, stat.st_mtime_ns, record.asset_id),
                    )
                continue
            changes.append(self._record_change(record, kind, current_hash, stat=stat))
        return changes

    def store_derived(
        self,
        asset_id: str,
        key: str,
        payload: bytes,
        *,
        metadata: dict[str, Any] | None = None,
        extension: str = ".bin",
    ) -> DerivedArtifact:
        source = self.asset(asset_id)
        if source is None or source.status != "ready":
            raise KeyError(f"Cannot derive an unavailable asset: {asset_id}")
        artifact_hash = hashlib.sha256(payload).hexdigest()
        suffix = extension if extension.startswith(".") else f".{extension}"
        destination = self.cache_root / artifact_hash[:2] / f"{artifact_hash}{suffix}"
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            temporary = destination.with_name(f".{destination.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            temporary.write_bytes(payload)
            os.replace(temporary, destination)
        with self._transaction() as connection:
            connection.execute(
                """
                INSERT INTO derived_artifacts(asset_id, artifact_key, source_hash, content_hash, path, metadata_json, valid)
                VALUES(?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(asset_id, artifact_key) DO UPDATE SET
                    source_hash=excluded.source_hash, content_hash=excluded.content_hash,
                    path=excluded.path, metadata_json=excluded.metadata_json, valid=1
                """,
                (source.asset_id, str(key), source.content_hash, artifact_hash, str(destination), _json(metadata or {})),
            )
            self._append_event(connection, "derived_ready", source.asset_id, {"key": key, "hash": artifact_hash})
        result = self.derived(asset_id, key)
        if result is None:
            raise RuntimeError("Derived artifact did not persist.")
        return result

    def derived(self, asset_id: str, key: str) -> DerivedArtifact | None:
        source = self.asset(asset_id)
        if source is None:
            return None
        with self._connect() as connection:
            row = connection.execute(
                """SELECT asset_id, artifact_key, source_hash, content_hash, path, metadata_json, valid
                   FROM derived_artifacts WHERE asset_id = ? AND artifact_key = ?""",
                (str(asset_id), str(key)),
            ).fetchone()
        if row is None or not row[6] or row[2] != source.content_hash or not Path(row[4]).is_file():
            return None
        return DerivedArtifact(row[0], row[1], row[2], row[3], Path(row[4]), _dict(row[5]))

    def derived_artifacts(self, asset_id: str, *, include_invalid: bool = False) -> tuple[DerivedArtifact, ...]:
        """Return the persisted derived-data inventory for one source asset."""

        source = self.asset(asset_id)
        if source is None:
            return ()
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT asset_id, artifact_key, source_hash, content_hash, path, metadata_json, valid
                   FROM derived_artifacts WHERE asset_id = ? ORDER BY artifact_key""",
                (str(asset_id),),
            ).fetchall()
        artifacts = []
        for row in rows:
            valid = bool(row[6]) and str(row[2]) == source.content_hash and Path(row[4]).is_file()
            if valid or include_invalid:
                artifacts.append(DerivedArtifact(row[0], row[1], row[2], row[3], Path(row[4]), _dict(row[5])))
        return tuple(artifacts)

    def assets_with_valid_derived_data(self) -> tuple[str, ...]:
        """Return asset IDs with at least one current on-disk derived artifact."""

        with self._connect() as connection:
            rows = connection.execute(
                """SELECT DISTINCT d.asset_id, d.source_hash, d.path, a.content_hash
                   FROM derived_artifacts d JOIN assets a ON a.asset_id = d.asset_id
                   WHERE d.valid = 1 ORDER BY d.asset_id"""
            ).fetchall()
        return tuple(
            str(row[0]) for row in rows
            if str(row[1]) == str(row[3]) and Path(row[2]).is_file()
        )

    def asset_events(self, asset_id: str, *, limit: int = 100) -> tuple[dict[str, Any], ...]:
        """Return newest-first revision and lifecycle events for an asset."""

        with self._connect() as connection:
            rows = connection.execute(
                """SELECT sequence, kind, asset_id, created_ns, payload_json FROM events
                   WHERE asset_id = ? ORDER BY sequence DESC LIMIT ?""",
                (str(asset_id), max(1, min(1000, int(limit)))),
            ).fetchall()
        return tuple(
            {"sequence": row[0], "kind": row[1], "asset_id": row[2],
             "created_ns": row[3], "payload": _dict(row[4])}
            for row in rows
        )

    def poll_events(self, after_sequence: int = 0, *, limit: int = 1000) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT sequence, kind, asset_id, created_ns, payload_json FROM events WHERE sequence > ? ORDER BY sequence LIMIT ?",
                (max(0, int(after_sequence)), max(1, min(10000, int(limit)))),
            ).fetchall()
        return [
            {"sequence": row[0], "kind": row[1], "asset_id": row[2], "created_ns": row[3], "payload": _dict(row[4])}
            for row in rows
        ]

    def _record_change(
        self,
        record: AssetRecord,
        kind: str,
        content_hash: str,
        *,
        stat: os.stat_result | None = None,
    ) -> AssetChange:
        affected = self.affected_assets([record.asset_id])
        with self._transaction() as connection:
            connection.execute(
                """UPDATE assets SET content_hash = ?, size = ?, modified_ns = ?, revision = revision + 1,
                                     status = ? WHERE asset_id = ?""",
                (
                    content_hash,
                    int(stat.st_size) if stat else 0,
                    int(stat.st_mtime_ns) if stat else 0,
                    "ready" if content_hash else "missing",
                    record.asset_id,
                ),
            )
            connection.executemany(
                "UPDATE derived_artifacts SET valid = 0 WHERE asset_id = ?", ((asset_id,) for asset_id in affected)
            )
            sequence = self._append_event(
                connection,
                kind,
                record.asset_id,
                {"previous_hash": record.content_hash, "content_hash": content_hash,
                 "affected_assets": affected, "revision": record.revision + 1},
            )
        return AssetChange(sequence, kind, record.asset_id, affected, record.content_hash, content_hash)

    @staticmethod
    def _dependency_closure(connection: sqlite3.Connection, roots: Iterable[str]) -> set[str]:
        root_values = tuple(dict.fromkeys(str(value) for value in roots))
        if not root_values:
            return set()
        values = ", ".join("(?)" for _value in root_values)
        rows = connection.execute(
            f"""
            WITH RECURSIVE closure(asset_id) AS (
                SELECT column1 FROM (VALUES {values})
                UNION
                SELECT dependencies.dependency_id
                FROM dependencies
                JOIN closure ON dependencies.asset_id = closure.asset_id
            )
            SELECT asset_id FROM closure
            """,
            root_values,
        ).fetchall()
        return {str(row[0]) for row in rows}

    def _configure_database(self) -> None:
        """Apply persistent SQLite settings once instead of on every read."""

        with sqlite3.connect(
            self.database_path, timeout=30.0, factory=_AutoClosingConnection,
        ) as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.execute("PRAGMA busy_timeout = 30000")

    def pending_asset_sets(self) -> list[tuple[str, str]]:
        """Durable file reservations whose registration transaction has not committed."""
        with self._connect() as connection:
            return list(connection.execute(
                "SELECT publication,intent FROM pending_asset_sets ORDER BY publication"
            ))

    def pending_imports(self, destination: Path | None = None) -> list[tuple[str, str]]:
        """Return only durable, unfinished file exchanges. Read-only snapshots never recover."""
        with self._connect() as connection:
            if destination is not None:
                rows = connection.execute(
                    "SELECT destination,intent FROM pending_imports WHERE destination=?",
                    (_canonical_path(destination),),
                )
            else:
                rows = connection.execute("SELECT destination,intent FROM pending_imports ORDER BY destination")
            return [(row[0], row[1]) for row in rows]

    def _initialize_schema(self) -> None:
        with self._transaction() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_info(version INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS pending_asset_sets(
                    publication TEXT PRIMARY KEY, intent TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pending_imports(
                    destination TEXT PRIMARY KEY, intent TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS assets(
                    asset_id TEXT PRIMARY KEY, source_path TEXT NOT NULL UNIQUE, asset_type TEXT NOT NULL,
                    content_hash TEXT NOT NULL, size INTEGER NOT NULL, modified_ns INTEGER NOT NULL,
                    revision INTEGER NOT NULL, status TEXT NOT NULL, metadata_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS dependencies(
                    asset_id TEXT NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
                    dependency_id TEXT NOT NULL REFERENCES assets(asset_id) ON DELETE RESTRICT,
                    kind TEXT NOT NULL, PRIMARY KEY(asset_id, dependency_id)
                );
                CREATE INDEX IF NOT EXISTS dependencies_reverse ON dependencies(dependency_id);
                CREATE TABLE IF NOT EXISTS derived_artifacts(
                    asset_id TEXT NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
                    artifact_key TEXT NOT NULL, source_hash TEXT NOT NULL, content_hash TEXT NOT NULL,
                    path TEXT NOT NULL, metadata_json TEXT NOT NULL, valid INTEGER NOT NULL,
                    PRIMARY KEY(asset_id, artifact_key)
                );
                CREATE TABLE IF NOT EXISTS events(
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, asset_id TEXT NOT NULL,
                    created_ns INTEGER NOT NULL, payload_json TEXT NOT NULL
                );
                """
            )
            self.import_recovery_pending = connection.execute("SELECT 1 FROM pending_imports LIMIT 1").fetchone() is not None
            self.creation_recovery_pending = connection.execute(
                "SELECT 1 FROM pending_asset_sets LIMIT 1"
            ).fetchone() is not None
            row = connection.execute("SELECT version FROM schema_info LIMIT 1").fetchone()
            if row is None:
                connection.execute("INSERT INTO schema_info(version) VALUES(?)", (SCHEMA_VERSION,))
            elif int(row[0]) != SCHEMA_VERSION:
                raise RuntimeError(f"Unsupported TC asset database schema: {row[0]}")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path, timeout=30.0, factory=_AutoClosingConnection,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _transaction(self) -> Iterator[sqlite3.Connection]:
        return _DatabaseTransaction(self)

    @staticmethod
    def _append_event(connection: sqlite3.Connection, kind: str, asset_id: str, payload: dict[str, Any]) -> int:
        cursor = connection.execute(
            "INSERT INTO events(kind, asset_id, created_ns, payload_json) VALUES(?, ?, ?, ?)",
            (str(kind), str(asset_id), time.time_ns(), _json(payload)),
        )
        return int(cursor.lastrowid)


@dataclass(frozen=True)
class _AssetSnapshot:
    """A view of one SQLite transaction. No asset or sidecar write methods are exposed."""

    database_path: Path
    _connection: sqlite3.Connection
    _cache_root: Path | None = None

    @property
    def cache_root(self) -> Path:
        return self._cache_root or self.database_path.parent / "derived_data"

    def _connect(self):
        return nullcontext(self._connection)

    def has_pending_import(self, destination):
        if not self._connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_imports'"
        ).fetchone():
            return False
        return self._connection.execute(
            "SELECT 1 FROM pending_imports WHERE destination=?", (_canonical_path(destination),)
        ).fetchone() is not None

    def publication_revision(self, marker: str) -> str | None:
        """Read the committed file identities without upgrading an older registry."""
        if not self._connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reviewed_publications'"
        ).fetchone():
            return None
        row = self._connection.execute(
            "SELECT revision FROM reviewed_publications WHERE marker=?", (marker,)
        ).fetchone()
        return row[0] if row else None

    pending_asset_sets = AssetDatabase.pending_asset_sets
    pending_imports = AssetDatabase.pending_imports
    asset = AssetDatabase.asset
    asset_for_path = AssetDatabase.asset_for_path
    asset_ids = AssetDatabase.asset_ids
    asset_events = AssetDatabase.asset_events
    _dependency_closure = staticmethod(AssetDatabase._dependency_closure)
    dependency_closure = AssetDatabase.dependency_closure
    affected_assets = AssetDatabase.affected_assets
    referencer_edges = AssetDatabase.referencer_edges
    list_assets = AssetDatabase.list_assets
    dependencies = AssetDatabase.dependencies
    derived = AssetDatabase.derived
    derived_artifacts = AssetDatabase.derived_artifacts
    referencers = AssetDatabase.referencers
    dependency_edges = AssetDatabase.dependency_edges


class _RecoveryBatch(AssetDatabase):
    """Use one transaction for restores, including all dependency and metadata checks."""

    def __init__(self, database: AssetDatabase, connection: sqlite3.Connection) -> None:
        self.database_path = database.database_path
        self.cache_root = database.cache_root
        self._connection = connection
        self._capture = threading.local()

    def _connect(self):
        return nullcontext(self._connection)

    def _transaction(self):
        return nullcontext(self._connection)

    publication_revision = _AssetSnapshot.publication_revision

    def reserve_asset_set(self, marker, intent):
        if self._connection.execute(
            "INSERT OR IGNORE INTO pending_asset_sets(publication,intent) VALUES(?,?)",
            (marker, intent),
        ).rowcount != 1:
            raise OSError("This publication already has an unfinished reservation.")

    def finish_asset_set(self, marker, intent):
        return self._connection.execute(
            "DELETE FROM pending_asset_sets WHERE publication=? AND intent=?", (marker, intent)
        ).rowcount == 1

    def reserve_import(self, destination, intent):
        # This short transaction must commit before any filesystem move.
        cursor = self._connection.execute(
            "INSERT OR IGNORE INTO pending_imports(destination,intent) VALUES(?,?)",
            (_canonical_path(destination), intent),
        )
        if cursor.rowcount != 1:
            raise OSError(f"An unfinished import already owns {destination}.")

    def finish_import(self, canonical, intent):
        # A crash rolls this deletion back together with the asset registration.
        return self._connection.execute(
            "DELETE FROM pending_imports WHERE destination=? AND intent=?", (canonical, intent)
        ).rowcount == 1

    def record_publication(self, marker: str, revision: str) -> None:
        """Commit the independently measured file identities with the registrations."""
        self._connection.execute(
            "CREATE TABLE IF NOT EXISTS reviewed_publications("
            "marker TEXT PRIMARY KEY, revision TEXT NOT NULL)"
        )
        self._connection.execute(
            "INSERT INTO reviewed_publications(marker,revision) VALUES(?,?)", (marker, revision)
        )


class _DatabaseTransaction:
    def __init__(self, owner: AssetDatabase) -> None:
        self.owner = owner
        self.connection: sqlite3.Connection | None = None

    def __enter__(self) -> sqlite3.Connection:
        self.owner._write_lock.acquire()
        try:
            self.connection = self.owner._connect()
            self.connection.execute("BEGIN IMMEDIATE")
            return self.connection
        except BaseException:
            try:
                if self.connection is not None:
                    self.connection.close()
            finally:
                self.owner._write_lock.release()
            raise

    def __exit__(self, exception_type: Any, exception: Any, traceback: Any) -> None:
        assert self.connection is not None
        try:
            self.connection.rollback() if exception_type else self.connection.commit()
        finally:
            self.connection.close()
            self.owner._write_lock.release()


class AssetWatchService:
    """Polls source metadata off the UI thread and emits dependency-closed changes."""

    def __init__(
        self,
        database: AssetDatabase,
        callback: Callable[[list[AssetChange]], None],
        *,
        interval_seconds: float = 0.5,
    ) -> None:
        self.database = database
        self.callback = callback
        self.interval_seconds = max(0.05, float(interval_seconds))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_error: Exception | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="tc-asset-watch", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(max(0.0, float(timeout)))
        self._thread = None

    def _run(self) -> None:
        while not self._stop.wait(self.interval_seconds):
            try:
                changes = self.database.scan_changes()
                if changes:
                    self.callback(changes)
                self.last_error = None
            except Exception as exc:
                self.last_error = exc


def _canonical_path(value: str | Path) -> str:
    return os.path.normcase(str(Path(value).expanduser().resolve()))


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(_HASH_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _metadata_hash(metadata: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(metadata, sort_keys=True).encode("utf-8")).hexdigest()


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _dict(value: str) -> dict[str, Any]:
    parsed = json.loads(value or "{}")
    return dict(parsed) if isinstance(parsed, dict) else {}


def _asset_record(row: sqlite3.Row) -> AssetRecord:
    return AssetRecord(
        row["asset_id"], Path(row["source_path"]), row["asset_type"], row["content_hash"],
        int(row["size"]), int(row["modified_ns"]), int(row["revision"]), row["status"],
        _dict(row["metadata_json"]),
    )
