"""Durable recovery for newly published Garden files that share one registration transaction."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import warnings
from zipfile import BadZipFile

from tech_connector.services.project_edit.publication import _use_prepared_files
from tech_connector.services.state_inspection import _file_identity, _project_target

from .asset_database_service import _RecoveryBatch
from .asset_operations_service import (
    _ImportState, _directory_id, _import_file, _restore_import_moves, _same_import_file,
)
from .asset_metadata_service import asset_metadata_path


@dataclass(frozen=True)
class StreamedFile:
    """Pin a large source without putting its bytes into a request or undo receipt."""

    path: Path
    identity: tuple
    sha256: str
    cancellation_event: object = field(default=None, compare=False, repr=False)
    progress_callback: object = field(default=None, compare=False, repr=False)

    def stage(self, destination):
        from .asset_operations_service import _copy_file_cancellable

        if _file_identity(self.path) != self.identity or self.path.resolve() != self.path:
            raise OSError("The reviewed source changed before staging.")
        _copy_file_cancellable(self.path, destination, cancellation_event=self.cancellation_event,
                               progress_callback=self.progress_callback)
        if (_file_identity(self.path) != self.identity or self.path.resolve() != self.path
                or _import_file(destination)[1] != self.sha256):
            raise OSError("The staged source does not match the reviewed input.")

    def publish(self, target):
        from tech_connector.services.project_edit import publication

        prepared = publication._prepared_files.get()
        if prepared is None:
            # Embedded registries retain the original exclusive publication contract.
            from .source_asset_service import _copy_file
            _copy_file(self.path, target, cancellation_event=self.cancellation_event,
                       progress_callback=self.progress_callback, expected_sha256=self.sha256)
            return
        stage, identity = prepared[target]
        with publication._hold_source(stage, binary=True) as handle:
            if (not _same_import_file(_import_file(stage), (identity, self.sha256))
                    or not os.path.samestat(os.fstat(handle.fileno()), stage.lstat())
                    or target.resolve() != target):
                raise OSError("The reserved import was replaced.")
            publication._publish_if_vacant(stage, target)
            if not os.path.samestat(os.fstat(handle.fileno()), target.lstat()):
                raise OSError("Another writer acquired the import destination.")


def _verify_vacant(batch, keys, paths):
    for path in paths:
        if batch.asset_for_path(path) or _file_identity(path):
            raise FileExistsError(path)
    for key in keys.values():
        if batch.asset(key) or batch.referencer_edges(key):
            raise FileExistsError(f"Another asset already uses {key}.")


def _inventory(root, registry, directory, contents, keys):
    """Stage each file on the target volume before any visible name is acquired."""
    prepared = {}
    entries = []
    for index, (path, data) in enumerate(contents.items()):
        target = _project_target(root, str(path))
        if target.is_relative_to(root / ".tech_connector") or target.is_relative_to(root / ".git"):
            raise ValueError("Asset sets cannot replace internal project data.")
        target.parent.mkdir(parents=True, exist_ok=True)
        parent = _directory_id(target.parent)
        staged = directory / str(index)
        if isinstance(data, StreamedFile):
            data.stage(staged)
            stamp = staged.lstat()
            digest = data.sha256
        else:
            with staged.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
                stamp = os.fstat(stream.fileno())
            digest = hashlib.sha256(data).hexdigest()
        identity = (stamp.st_dev, stamp.st_ino, stamp.st_size, stamp.st_mtime_ns)
        if not stamp.st_ino or stamp.st_dev != parent[0]:
            raise OSError("Recoverable assets require stable same-volume identities.")
        prepared[path] = staged, identity
        entries.append([str(target), parent, identity, digest])
    intent = json.dumps({
        "version": 1, "registry": registry, "stage": directory.name, "stage_id": _directory_id(directory),
        "documents": {str(path): key for path, key in keys.items()}, "files": entries,
    }, sort_keys=True, separators=(",", ":"))
    return prepared, intent


def _check_reservations(claim, contents, keys):
    reservations = list(claim.pending_asset_sets())
    for _, raw in claim.pending_imports():
        plan = json.loads(raw)
        if "children" in plan:
            reservations.append(plan["children"])
    for _, raw in reservations:
        existing = json.loads(raw)
        if (any(Path(entry[0]) in contents for entry in existing["files"])
                or set(existing["documents"].values()).intersection(keys.values())):
            raise OSError("A pending creation already reserves this destination.")


class PreparedCreation:
    """Make new assets part of an existing document exchange and its crash checkpoint."""

    def __init__(self, marker, documents, sources):
        from .asset_batch_readback import _publication_data, _publication_keys

        self.marker = marker
        self.documents = documents
        self.sources = sources
        self.keys = _publication_keys(marker, documents)
        self.contents, _ = _publication_data(documents, self.keys, sources)

    def stage(self, root, trash, registry):
        self.folder = Path(tempfile.mkdtemp(dir=trash, prefix="set-"))
        self.prepared, intent = _inventory(root, registry, self.folder, self.contents, self.keys)
        for _, metadata, _ in self.documents.values():
            if "import_source" in metadata:
                source = Path(metadata["import_source"])
                metadata["import_source_modified_ns"] = self.prepared[source][1][3]
        return [self.marker, intent]

    def check_vacant(self, batch):
        _verify_vacant(batch, self.keys, self.contents)
        _check_reservations(batch, self.contents, self.keys)

    def publish(self, batch):
        from .asset_batch_readback import _CURRENT, _publish

        if _CURRENT.get() is not None:
            raise ValueError("Cannot combine different publication reviews.")
        with _use_prepared_files(self.prepared):
            _publish(batch, self.documents, self.marker, source_files=self.sources)
        tracked = getattr(batch._capture, "assets", None)
        if tracked is not None:
            for path in self.sources:
                identity, digest = _import_file(path)
                tracked.created_sources[str(path)] = {"sha256": digest, "identity": list(identity)}

    def confirm(self, batch):
        for path, (stage, identity) in self.prepared.items():
            digest = hashlib.sha256(self.contents[path]).hexdigest()
            if stage.exists() or not _same_import_file(_import_file(path), (identity, digest)):
                raise OSError(f"Output differs from its prepared replacement: {path}")
        for path, (doc, metadata, edges) in self.documents.items():
            state = _ImportState.read(batch, path)
            record = state.record
            if (not record or record.asset_id != self.keys[path] or batch.asset(record.asset_id) != record
                    or record.asset_type != doc["type_id"] or record.revision != 1
                    or record.content_hash != state.files[0][1] or record.status != "ready"
                    or state.dependencies[0] != tuple(sorted(edges))
                    or any(record.metadata.get(k) != v for k, v in metadata.items())):
                raise OSError(f"Incorrect registration for {path}")


@contextmanager
def reserve_outputs(database, marker, keys, contents):
    """Reserve the actual file incarnations before the first exclusive move.

    Removing the reservation and registering every output commit together. A
    process death at any earlier move leaves the reservation intact for open.
    """
    folder = database.database_path.parent
    if folder.name != ".tech_connector" or isinstance(database, _RecoveryBatch):
        # An embedded registry or outer transaction has no standalone project
        # reopen boundary. Preserve the original atomic registry transaction.
        with database.recovery_batch() as batch:
            yield batch
        return
    root = folder.parent
    registry = _ImportState.registry_id(database)
    trash = _project_target(root, str(folder / "trash"))
    trash.mkdir(exist_ok=True)
    for path in contents:
        if _file_identity(path):
            raise FileExistsError(path)
    directory = Path(tempfile.mkdtemp(dir=trash, prefix="set-"))
    prepared, intent = _inventory(root, registry, directory, contents, keys)
    with database.recovery_batch() as claim:
        _verify_vacant(claim, keys, contents)
        _check_reservations(claim, contents, keys)
        claim.reserve_asset_set(marker, intent)
    with _use_prepared_files(prepared), database.recovery_batch() as batch:
        if not batch.finish_asset_set(marker, intent) or _ImportState.registry_id(batch) != registry:
            raise OSError("The asset reservation or registry changed before publication.")
        _verify_vacant(batch, keys, contents)
        yield batch
        for path, (stage, expected) in prepared.items():
            data = contents[path]
            digest = data.sha256 if isinstance(data, StreamedFile) else hashlib.sha256(data).hexdigest()
            if stage.exists() or not _same_import_file(_import_file(path), (expected, digest)):
                raise OSError("A published file does not match its reservation.")
    # Only remove an empty staging folder. A cleanup race cannot undo a commit.
    try:
        directory.rmdir()
    except OSError as exc:
        warnings.warn(f"Committed asset set retained staging folder {directory}: {exc}", RuntimeWarning)


def _read_intent(root, batch, marker, raw):
    from .asset_batch_readback import _publication_keys

    plan = json.loads(raw)
    if (not isinstance(plan, dict) or plan.get("version") != 1 or not re.fullmatch("[0-9a-f]{32}", marker)
            or not re.fullmatch("set-[a-z0-9_]+", plan["stage"])
            or list(_ImportState.registry_id(batch)) != plan["registry"]
            or batch.database_path.parent != root / ".tech_connector"):
        raise ValueError("Mismatched project or invalid asset creation reservation.")
    folder = _project_target(root, str(root / ".tech_connector" / "trash" / plan["stage"]))
    if _directory_id(folder) != plan["stage_id"]:
        raise OSError("The private staging folder was replaced.")
    documents = {_project_target(root, p): key for p, key in plan["documents"].items()}
    if not documents or documents != _publication_keys(marker, documents):
        raise ValueError("The reserved asset names no longer match their asset IDs.")
    entries = {}
    identities = set()
    for index, (name, parent, identity, digest) in enumerate(plan["files"]):
        path = _project_target(root, name)
        if (path in entries or path.is_relative_to(root / ".tech_connector") or path.is_relative_to(root / ".git")
                or not isinstance(identity, list) or len(identity) != 4 or not identity[1]
                or not all(type(i) is int for i in identity) or tuple(identity[:2]) in identities
                or not re.fullmatch("[a-f0-9]{64}", digest) or _directory_id(path.parent) != parent):
            raise OSError("An asset or its destination changed since reservation.")
        identities.add(tuple(identity[:2]))
        entries[path] = folder / str(index), (tuple(identity), digest)
    if not all(path in entries and asset_metadata_path(path) in entries for path in documents):
        raise ValueError("Incomplete reservation for a document and sidecar.")
    return folder, documents, entries


def _check_output_owners(journal, marker, documents, entries, loose):
    """Require the actual document and its identity sidecar to explain each loose file."""
    from .asset_metadata_service import ASSET_METADATA_SCHEMA
    from .source_asset_service import INGESTIBLE_SOURCE_TYPES

    def payload(path):
        return path if path.exists() else entries[path][0]

    owners = set()
    pending = {}
    for path, key in documents.items():
        sidecar = json.loads(payload(asset_metadata_path(path)).read_bytes())
        kind = sidecar["type_id"]
        if (sidecar.get("schema") != ASSET_METADATA_SCHEMA or sidecar.get("asset_id") != key
                or sidecar.get("source") != path.name or not isinstance(kind, str) or not kind):
            raise ValueError("A pending sidecar does not describe its reserved document.")
        if not loose:
            continue
        if kind in {"tc.skeletal_mesh", "tc.level", "tc.skin_binding"} or kind in INGESTIBLE_SOURCE_TYPES:
            pending[key] = {"source_path": str(path), "asset_type": kind}
        if kind in INGESTIBLE_SOURCE_TYPES:
            doc = json.loads(payload(path).read_bytes())
            properties = doc["properties"]
            managed = journal._source_path(journal.project_root / properties["managed_source_path"])
            if (doc.get("type_id") == kind and managed in loose
                    and properties.get("source_hash") == entries[managed][1][1]
                    and properties.get("source_size") == entries[managed][1][0][2]
                    and properties.get("source_modified_ns") == entries[managed][1][0][3]):
                owners.add(managed)
        elif kind in {"tc.texture", "tc.static_mesh", "tc.audio_clip"}:
            source = path.parent / "Source" / marker / path.name
            if source in loose and entries[source][1][1] == entries[path][1][1]:
                owners.add(source)
                pending[key] = {"source_path": str(path), "asset_type": kind}
        elif kind == "tc.level":
            bindings, _ = journal._character_bindings(payload(path))
            for name, digest in bindings.items():
                source = Path(name)
                if source in loose and entries[source][1][1] == digest:
                    owners.add(source)
        elif kind == "tc.skeletal_mesh":
            doc = json.loads(payload(path).read_bytes())
            if doc["type_id"] == kind and doc["properties"].get("source_geometry"):
                owners.add(Path(doc["properties"]["source_geometry"]))
        elif kind in {"tc.animation_clip", "tc.blend_space", "tc.animation_mask", "tc.animation_controller"}:
            doc = json.loads(payload(path).read_bytes())
            if doc["type_id"] == kind:
                owners.add(path.parent / "Source" / (marker + ".json"))
    if any(path.name in {"source.json", "report.json"} and path.parent.name == "import_" + marker
           for path in loose):
        from .engine_batch_publication import validate_archives

        def verified_bytes(path):
            if path not in entries:
                raise ValueError("Unexpected engine batch output.")
            return payload(path).read_bytes()

        owners.update(validate_archives(marker, documents, verified_bytes))
    if not loose <= owners:
        raise ValueError("A pending source is not owned by a reserved document.")
    return pending


def _restore_unregistered(root, batch, marker, raw, *, inspect_only=False):
    """Reclaim a complete proven set into private staging. Never overwrite a competing file."""
    folder, documents, entries = _read_intent(root, batch, marker, raw)
    moves = []
    if any(batch.asset(key) or batch.referencer_edges(key) for key in documents.values()):
        raise OSError("A registered asset or reference claims part of the interrupted set.")
    for path, (stage, expected) in entries.items():
        current, pending = _import_file(path), _import_file(stage)
        if (batch.asset_for_path(path) or (current is None) == (pending is None)
                or not _same_import_file(current or pending, expected)):
            raise OSError(f"Changed, missing or multiply owned output: {path}")
        if current:
            moves.append((stage, path, expected))
    loose = entries.keys() - documents.keys() - {asset_metadata_path(p) for p in documents}
    from ..integration.native_editor_undo_service import NativeEditorUndoJournal

    journal = NativeEditorUndoJournal(root, batch)
    pending = _check_output_owners(journal, marker, documents, entries, loose)

    def check_unclaimed(owned=None):
        if any(_file_identity(asset_metadata_path(path)) for path in loose):
            raise OSError("An external sidecar claims a pending source.")
        if loose:
            journal._check_shared_sources(batch, loose, owned or {})

    # Ignore only verified pending owners on the first scan. Once moved,
    # their former names may have been acquired by a different consumer.
    check_unclaimed(pending)
    if inspect_only:
        return folder
    reclaimed = []
    try:
        for source_pass in (False, True):
            for stage, path, expected in reversed(moves):
                if (path in loose) != source_pass:
                    continue
                if source_pass:
                    check_unclaimed()
                _restore_import_moves([(stage, path, expected)], folder / "0", None)
                reclaimed.append((path, stage, expected))
        for path, (stage, expected) in entries.items():
            if _file_identity(path) or not _same_import_file(_import_file(stage), expected):
                raise OSError(f"Unconfirmed interrupted publication recovery at {path}")
        check_unclaimed()
    except Exception as exc:
        # A late change may affect any sibling. Return only files moved here,
        # with exclusive no-replace moves, and keep the reservation pending.
        _restore_import_moves(reclaimed, folder / "0", exc)
        raise
    return folder


def recover_interrupted_creations(root, database):
    """Reconcile under the registry write lock, including loss of the recovery process itself."""
    reports = []
    for marker, intent in database.pending_asset_sets():
        try:
            with database.recovery_batch() as batch:
                if not batch.finish_asset_set(marker, intent):
                    continue
                folder = _restore_unregistered(root, batch, marker, intent)
            reports.append({"publication": marker, "status": "restored", "retained": str(folder)})
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RuntimeError, BadZipFile) as exc:
            reports.append({"publication": marker, "status": "inspection_required", "reason": str(exc)})
    database.creation_recovery_pending = any(item["status"] != "restored" for item in reports)
    return tuple(reports)
