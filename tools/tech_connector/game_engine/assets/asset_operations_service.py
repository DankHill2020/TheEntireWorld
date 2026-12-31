"""Reference-safe project asset creation, import, and relocation operations."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from copy import deepcopy
import json
import mmap
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
from typing import Any, Callable

from .asset_database_service import AssetDatabase, AssetRecord
from .asset_metadata_service import _write_asset_json, asset_metadata_path, read_asset_metadata, write_asset_metadata
from .asset_schema_service import merge_asset_properties, merge_import_settings
from .asset_type_registry import AssetTypeRegistry, builtin_asset_type_registry


def validate_fbx_import(source: Path, type_id: str) -> None:
    """Preflight FBX imports before a raw file is registered as a native asset."""
    if source.suffix.casefold() != ".fbx":
        return
    if type_id in {"tc.skeletal_mesh", "tc.animation_clip"}:
        raise ValueError(
            "Raw FBX cannot be tagged as a native skeletal mesh or animation clip. "
            "Use a verified character/animation converter before engine import."
        )
    if not source.stat().st_size:
        return
    with source.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as content:
        if not any(content.find(marker) >= 0 for marker in (b"LimbNode", b"AnimationCurve", b"Deformer")):
            return
    from tech_connector.game_engine.scene.native_fbx_service import import_native_fbx

    manifest = import_native_fbx(source).manifest
    actions = list(manifest.get("actions") or [])
    skinned = [mesh for mesh in manifest.get("meshes") or []
               if mesh.get("armature_id") and int(mesh.get("influence_count") or 0) > 0]
    if actions or skinned:
        kind = "animation" if actions and not skinned else "skinned character"
        raise ValueError(
            f"FBX contains {kind} data and cannot be imported as {type_id}: {source}. "
            "Use a verified character/animation importer; raw type_id tagging does not convert the asset."
        )


@dataclass(frozen=True)
class AssetOperationReceipt:
    operation: str
    asset_id: str
    type_id: str
    source_path: str
    destination_path: str
    previous_paths: tuple[str, ...] = ()
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AssetReferenceFixupReceipt:
    asset_id: str
    current_path: str
    aliases: tuple[str, ...]
    scanned_assets: int
    updated_assets: tuple[str, ...]
    replacements: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AssetReferenceReplacementPlan:
    asset_id: str
    replacement_asset_id: str
    referencers: tuple[str, ...]
    authored_replacements: int
    blockers: tuple[str, ...] = ()

    @property
    def can_execute(self) -> bool:
        return bool(self.referencers) and not self.blockers

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "can_execute": self.can_execute}


@dataclass(frozen=True)
class AssetReferenceReplacementReceipt:
    asset_id: str
    replacement_asset_id: str
    updated_assets: tuple[str, ...]
    authored_replacements: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AssetDeleteReceipt:
    asset_id: str
    type_id: str
    original_path: str
    trash_path: str
    replaced_referencers: tuple[str, ...] = ()
    replacement_asset_id: str = ""
    recoverable: bool = True


@dataclass(frozen=True)
class AssetValidationIssue:
    severity: str
    code: str
    message: str


@dataclass(frozen=True)
class AssetValidationReport:
    asset_id: str
    valid: bool
    issues: tuple[AssetValidationIssue, ...]


class AssetInUseError(ValueError):
    def __init__(self, asset_id: str, referencers: tuple[str, ...]) -> None:
        self.asset_id = str(asset_id)
        self.referencers = tuple(referencers)
        super().__init__(
            f"Asset is used by {len(self.referencers)} asset(s). Choose a replacement or cancel deletion."
        )


class AssetImportCancelled(RuntimeError):
    """Raised when an import is cancelled before its atomic destination commit."""


class AssetOperationsService:
    def __init__(
        self,
        project_root: str | Path,
        database: AssetDatabase,
        registry: AssetTypeRegistry | None = None,
    ) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.registry = registry or builtin_asset_type_registry()
        self._undo_stack: list[tuple[str, Callable[[], Any]]] = []
        self._undo_groups: list[list[tuple[str, Callable[[], Any]]]] = []
        self._redirector_path = self.project_root / ".tech_connector" / "asset_redirectors.json"
        self._reviewed_reimport = None
        self.import_recovery = ()
        self.creation_recovery = ()
        if getattr(database, "creation_recovery_pending", False):
            self.recover_interrupted_creations()
        if getattr(database, "import_recovery_pending", False):
            self.recover_interrupted_imports()

    def recover_interrupted_creations(self):
        """Restore proven uncommitted sets on writable open without republishing anything."""
        from .asset_batch_recovery import recover_interrupted_creations

        self.creation_recovery = recover_interrupted_creations(self.project_root, self.database)
        return self.creation_recovery

    def recover_interrupted_imports(self):
        """Restore interrupted replacements on writable project open without repeating an import."""
        reports = []
        for canonical, intent in self.database.pending_imports():
            try:
                with self.database.recovery_batch() as batch:
                    # A competing importer may already have committed while we waited.
                    if not batch.finish_import(canonical, intent):
                        continue
                    _recover_import(self.project_root, batch, canonical, intent)
                reports.append({"path": canonical, "status": "restored"})
            except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
                # The reservation remains intact. An unrelated asset can still be opened.
                reports.append({"path": canonical, "status": "inspection_required", "reason": str(exc)})
        self.database.import_recovery_pending = any(r["status"] != "restored" for r in reports)
        self.import_recovery = tuple(reports)
        return self.import_recovery

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def undo_label(self) -> str:
        return self._undo_stack[-1][0] if self._undo_stack else ""

    def undo_last(self) -> Any:
        if self._undo_groups:raise RuntimeError('Finish the active asset transaction before undoing history')
        if not self._undo_stack:
            raise RuntimeError("There is no asset operation to undo.")
        _label, callback = self._undo_stack[-1]
        result = callback()
        self._undo_stack.pop()
        return result

    @contextmanager
    def undo_group(self, label: str):
        """Collapse child operations into one undo and roll all of them back on failure."""
        entries=[]
        self._undo_groups.append(entries)
        try:
            yield
        except BaseException:
            self._undo_groups.pop()
            self._undo_entries(entries)
            raise
        self._undo_groups.pop()
        if entries:
            self._remember_undo(str(label), lambda:self._undo_entries(entries))

    @staticmethod
    def _undo_entries(entries):
        failures=[];results=[]
        for index in range(len(entries) - 1, -1, -1):
            label, callback = entries[index]
            try:results.append(callback())
            except Exception as exc:failures.append(label+': '+str(exc))
            else: del entries[index]  # Retrying a partial undo must not repeat successful children.
        if failures:raise RuntimeError('Asset transaction restoration incomplete: '+'; '.join(failures))
        return tuple(results)

    def create_asset(
        self,
        type_id: str,
        name: str,
        *,
        folder: str | Path = "Assets",
        properties: dict[str, Any] | None = None,
    ) -> AssetOperationReceipt:
        return self._create_document(type_id, name, folder, properties, ())

    def _create_document(self, type_id, name, folder, properties, dependencies):
        descriptor = self.registry.require(type_id)
        if not descriptor.creatable:
            raise ValueError(f"{descriptor.display_name} assets must be imported.")
        authored_properties = merge_asset_properties(descriptor.type_id, properties)
        dependency_edges = list(dependencies)
        if descriptor.type_id == "tc.ui_document":
            from .ui_document_asset_service import UIDocumentAssetService, validate_ui_document

            errors = [item.message for item in validate_ui_document(authored_properties) if item.severity == "error"]
            if errors:
                raise ValueError("Invalid UI document: " + "; ".join(errors))
            dependency_edges = UIDocumentAssetService(self.project_root, self.database)._dependency_edges("", authored_properties)
        extension = descriptor.extensions[0] if descriptor.extensions else ".tcasset"
        safe_name = _safe_asset_name(name)
        destination = self._project_destination(folder, safe_name + extension)
        if destination.exists():
            raise FileExistsError(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if descriptor.type_id == "tc.level":
            from tech_connector.game_engine.scene.federated_scene_service import (
                FederatedSceneDocument,
                save_federated_scene,
            )

            from .asset_batch_readback import publish

            with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".tc-empty-level-") as directory:
                staged = save_federated_scene(Path(directory) / destination.name, FederatedSceneDocument(name=safe_name))
                payload = {"type_id": descriptor.type_id, "source_bytes": staged.read_bytes()}
            record = publish(self.database, {destination: (payload, {}, dependency_edges)})[destination]
        else:
            payload = {
                "schema": f"tech_connector.asset.{descriptor.type_id.removeprefix('tc.')}.v1",
                "type_id": descriptor.type_id,
                "name": safe_name,
                "properties": authored_properties,
            }
            return self._create_documents(folder, [(payload, {}, dependency_edges)])[0]
        return self._creation_receipt(descriptor, record, destination, safe_name)

    def _create_documents(self, folder, documents):
        """Publish fully authored assets once, with all identities and dependency edges."""
        from .asset_batch_readback import publish

        planned = {}
        for payload, metadata, edges in documents:
            descriptor = self.registry.require(payload["type_id"])
            name = payload["name"]
            if not descriptor.creatable or _safe_asset_name(name) != name:
                raise ValueError("Cannot create the proposed asset.")
            ext = descriptor.extensions[0] if descriptor.extensions else ".tcasset"
            path = self._project_destination(folder, name + ext)
            if path in planned:
                raise ValueError("Duplicate document destination.")
            planned[path] = (payload, metadata, edges)
        records = publish(self.database, planned)
        return [self._creation_receipt(self.registry.require(record.asset_type), record,
                                       path, planned[path][0]["name"])
                for path, record in records.items()]

    def _creation_receipt(self, descriptor, record, destination, safe_name):
        self._remember_undo(
            f"Create {safe_name}",
            lambda value=record.asset_id: self.delete_asset(value, _record_undo=False),
        )
        return AssetOperationReceipt(
            "create", record.asset_id, descriptor.type_id, "", str(destination), (),
            f"Created {descriptor.display_name} '{safe_name}'.",
        )

    def import_asset(
        self,
        source_path: str | Path,
        *,
        folder: str | Path = "Assets",
        type_id: str = "",
        importer_settings: dict[str, Any] | None = None,
        conflict_policy: str = "error",
        cancellation_event: Any | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> AssetOperationReceipt:
        source = Path(source_path).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(source)
        descriptor = self.registry.require(type_id) if type_id else self.registry.infer(source)
        if descriptor is None:
            raise ValueError(f"No registered importer recognizes '{source.suffix}'.")
        if not descriptor.importable:
            raise ValueError(f"{descriptor.display_name} does not support source import.")
        from .source_asset_service import INGESTIBLE_SOURCE_TYPES
        if descriptor.type_id in INGESTIBLE_SOURCE_TYPES:
            from .source_asset_service import SourceAssetService

            try:
                source_receipt = SourceAssetService(self.project_root, self.database).ingest(
                    source, type_id=descriptor.type_id, folder=folder,
                    properties=importer_settings, conflict_policy=conflict_policy,
                    cancellation_event=cancellation_event, progress_callback=progress_callback,
                )
            except InterruptedError as exc:
                raise AssetImportCancelled(str(exc)) from exc
            return AssetOperationReceipt(
                "ingest_source", source_receipt.asset_id, source_receipt.type_id,
                source_receipt.source_path, source_receipt.wrapper_path, (),
                f"Ingested {source.name} as {descriptor.display_name} with managed provenance.",
            )
        validate_fbx_import(source, descriptor.type_id)
        resolved_importer_settings = merge_import_settings(descriptor.type_id, importer_settings)
        destination = self._project_destination(folder, source.name)
        policy = str(conflict_policy or "error").strip().casefold()
        if policy not in {"error", "rename", "replace", "skip"}:
            raise ValueError(f"Unknown import conflict policy: {conflict_policy}")
        if self.database.pending_imports(destination):
            raise OSError(f"Inspect the interrupted import before writing {destination}.")
        if destination.exists() and policy == "rename":
            destination = _unique_copy_path(destination)
        if destination.exists() and policy == "skip":
            existing = self.database.asset_for_path(destination)
            return AssetOperationReceipt(
                "skip_import", existing.asset_id if existing else "",
                existing.asset_type if existing else descriptor.type_id,
                str(source), str(destination), (), f"Skipped {source.name}; destination already exists.",
            )
        if policy == "replace" and destination.exists():
            return self._replace_import(source, destination, descriptor, resolved_importer_settings,
                                        cancellation_event, progress_callback)
        if destination.exists() and policy == "error":
            raise FileExistsError(destination)
        from .asset_batch_readback import publish
        from .asset_batch_recovery import StreamedFile
        from tech_connector.services.state_inspection import _file_identity

        if asset_metadata_path(destination).exists() or self.database.asset_for_path(destination):
            raise FileExistsError("An existing asset identity must be reconciled before import.")
        from .source_asset_service import _file_hash
        stamp = _file_identity(source)
        try:
            digest = _file_hash(source, cancellation_event=cancellation_event)
        except InterruptedError as exc:
            raise AssetImportCancelled(f"Import cancelled: {source.name}") from exc
        payload = StreamedFile(source, stamp, digest, cancellation_event, progress_callback)
        metadata = {"import_source": str(source), "import_source_modified_ns": stamp[3],
                    "importer_settings": resolved_importer_settings}
        document = {"type_id": descriptor.type_id, "source_bytes": payload}
        record = publish(self.database, {destination: (document, metadata, [])})[destination]
        self._remember_undo(
            f"Import {source.name}",
            lambda value=record.asset_id: self.delete_asset(value, _record_undo=False),
        )
        return AssetOperationReceipt(
            "import", record.asset_id, descriptor.type_id, str(source), str(destination), (),
            f"Imported {source.name} as {descriptor.display_name}.",
        )

    def _replace_import(self, source, destination, descriptor, settings, cancellation_event, progress_callback,
                        *, reimport=None):
        """Stage without a database lock. Recheck the original before claiming either filename."""
        from .asset_metadata_service import _identity_fields, new_asset_id
        from tech_connector.services.project_edit.publication import write_reviewed_file

        if cancellation_event is not None and cancellation_event.is_set():
            raise AssetImportCancelled(f"Import cancelled: {source.name}")
        # The registry folds case on Windows. Preserve the spelling on disk through
        # publication, undo and recovery, even when the exchange starts from an ID.
        physical = destination.resolve(strict=True)
        if destination != physical or destination.is_symlink():
            raise OSError("The import destination was redirected.")
        destination = physical
        with AssetDatabase.read_only_snapshot(self.database.database_path) as snapshot:
            original = _ImportState.read(snapshot, destination)
        if reimport and original != reimport.before:
            raise OSError("The asset or its dependencies changed before reimport.")
        previous = original.record
        sidecar = read_asset_metadata(destination)
        key = previous.asset_id if previous else sidecar.get("asset_id") or new_asset_id()
        if (self.database.asset(key) != previous
                or (previous and not sidecar)
                or (sidecar and (sidecar["asset_id"] != key
                                 or os.path.normcase(sidecar.get("source", "")) != os.path.normcase(destination.name)
                                 or previous and sidecar.get("type_id") != previous.asset_type))):
            raise ValueError("The existing importer sidecar and asset identities disagree.")
        kind = descriptor.type_id
        incoming = reimport.incoming if reimport else _import_file(source)
        if incoming is None:
            raise FileNotFoundError(source)
        if source.samefile(destination):
            raise ValueError("The import source and destination refer to the same file.")
        if reimport:
            data = asset_metadata_path(destination).read_bytes()
            metadata = {**previous.metadata, "import_source_modified_ns": incoming[0][3]}
        else:
            settings = json.loads(json.dumps(settings, allow_nan=False))
            identity = {**sidecar, **_identity_fields(destination, key, kind, f"builtin:{kind}",
                                                     settings, sidecar.get("previous_paths", ()))}
            data = (json.dumps(identity, sort_keys=True, indent=2) + "\n").encode("utf-8")
            metadata = {**(previous.metadata if previous else {}), "import_source": str(source),
                        "import_source_modified_ns": incoming[0][3], "importer_settings": settings,
                        "identity_schema": identity["schema"], "metadata_sidecar": destination.name + ".tcmeta"}
        from tech_connector.services.state_inspection import _project_target

        trash = _project_target(self.project_root, str(self.project_root / ".tech_connector" / "trash"))
        if destination.is_relative_to(trash.parent):
            raise ValueError("Internal project data cannot be replaced by an asset import.")
        trash.mkdir(parents=True, exist_ok=True)
        directory = Path(tempfile.mkdtemp(dir=trash, prefix=".tc-import-"))
        staged = directory / destination.name
        try:
            _copy_file_cancellable(source, staged, cancellation_event=cancellation_event,
                                   progress_callback=progress_callback)
            write_reviewed_file(asset_metadata_path(staged), None, data)
            files = _import_pair(staged)
            if (_import_file(source) != incoming or not files[0] or files[0][1] != incoming[1]
                    or asset_metadata_path(staged).read_bytes() != data):
                raise OSError("The import source or staged copy changed while importing.")
            if cancellation_event is not None and cancellation_event.is_set():
                raise AssetImportCancelled(f"Import cancelled: {source.name}")
            if reimport and files[1][1] != original.files[1][1]:
                raise OSError("Reimport must preserve the complete original sidecar.")
            saved, backup = self._exchange_import(destination, key, original, staged, files, kind, metadata,
                                                 source_proof=(source, incoming),
                                                 publication=reimport.publication if reimport else None)
        finally:
            # An interrupted rollback needs the stage directory and its file identities.
            # Never recursively remove a private directory another writer has populated.
            if directory.is_dir() and not any(directory.iterdir()) and not self.database.pending_imports(destination):
                directory.rmdir()

        if reimport:
            undo = _ReimportUndo(original, saved, backup)
            self._remember_undo(f"Reimport {destination.name}", lambda: self._restore_payload(destination, undo, key))
            return AssetOperationReceipt("reimport", key, kind, str(source), str(destination), (),
                                         f"Reimported {destination.name} and invalidated affected derived data.")

        def restore():
            self._exchange_import(destination, key, saved, backup, original.files,
                                  previous.asset_type if previous else None, previous.metadata if previous else {})
            return AssetOperationReceipt("undo_import", key, kind, "", str(destination))

        self._remember_undo(f"Import {source.name}", restore)
        return AssetOperationReceipt("import", key, kind, str(source), str(destination), (),
                                     f"{'Replaced' if previous else 'Imported'} {source.name} as {descriptor.display_name}.")

    def _exchange_import(self, destination, key, before, staged, wanted, kind, metadata, *,
                         source_proof=None, publication=None, companions=None, check_inputs=None,
                         dependencies=None, record_evidence=None, children=None):
        """Swap an import and its identity together. Undo uses the same ownership checks."""
        from tech_connector.services.project_edit.publication import RecoveryRequired, _hold_source, _publish_if_vacant
        from tech_connector.services.state_inspection import _project_target

        trash = _project_target(self.project_root, str(self.project_root / ".tech_connector" / "trash"))
        trash.mkdir(parents=True, exist_ok=True)
        # The registry uses case-folded Windows lookup keys. Bind the checkpoint
        # to the actual directory entry before either original is moved away.
        destination = _project_target(self.project_root, str(destination))
        if os.name == "nt":
            destination = destination.resolve(strict=True)
        targets = _saved_names(destination, before)
        backup = Path(tempfile.mkdtemp(dir=trash, prefix="import-")) / destination.name
        reserved = attempted = False
        canonical = os.path.normcase(str(destination))
        try:
            intent = _import_intent(self.project_root, key, destination, backup, staged, before, wanted, companions)
            plan = json.loads(intent)
            if children:
                plan["children"] = children.stage(self.project_root, trash, before.registry)
                intent = json.dumps(plan, sort_keys=True, separators=(",", ":"))
            if _checkpoint_names(destination, plan) != targets or plan["sidecar"] != targets[1].name:
                raise OSError("The import sidecar name changed during staging.")
            with self.database.recovery_batch() as claim:
                if not before.matches_registry(claim, destination) or claim.asset(key) != before.record:
                    raise OSError("The registered import changed during staging.")
                if children:
                    children.check_vacant(claim)
                claim.reserve_import(destination, intent)
            reserved = True
            with ExitStack() as held, self.database.recovery_batch() as batch:
                if not batch.finish_import(canonical, intent):
                    raise OSError("The import reservation changed before publication.")
                for path, versions in ((destination, before.files), (staged, wanted)):
                    for target, version in zip(_import_paths(path), versions):
                        if version:
                            held.enter_context(_hold_source(target, binary=True))
                if (_ImportState.read(batch, destination) != before or batch.asset(key) != before.record
                        or not _same_import_files(_import_pair(staged), wanted)):
                    raise OSError("The saved import or its registration changed during staging.")
                if check_inputs:
                    check_inputs(batch)
                if children:
                    children.check_vacant(batch)
                    attempted = True
                    children.publish(batch)
                outputs = _companion_moves(self.project_root, staged, plan)
                for source, target, version in outputs:
                    held.enter_context(_hold_source(source, binary=True))
                    if _import_file(source) != version or batch.asset_for_path(target) is not None:
                        raise OSError("A prepared output changed before publication.")
                for source, target, version in outputs:
                    attempted = True
                    _publish_if_vacant(source, target)
                # Retain both originals on disk. The backup directory is private and
                # new. Publication into a project filename must always be exclusive.
                for target, prior, version in zip(targets, _import_paths(backup), before.files):
                    if version:
                        attempted = True
                        _publish_if_vacant(target, prior)
                if not _same_import_files(_import_pair(backup), before.files):
                    raise OSError("The original import changed while claiming its filenames.")
                for target, pending, version in zip(targets, _import_paths(staged), wanted):
                    if version:
                        attempted = True
                        _publish_if_vacant(pending, target)
                published = _import_pair(destination)
                if not _same_import_files(published, wanted):
                    raise OSError("A concurrent edit replaced the published import.")
                expected = None
                if kind is None:
                    # Undo of an explicitly replaced, previously unregistered file.
                    batch.unregister_asset(key)
                else:
                    identity = read_asset_metadata(destination)
                    if identity.get("asset_id") != key or identity.get("type_id") != kind:
                        raise ValueError("The published import identity changed.")
                    stamp, digest = wanted[0]
                    revision = (before.record.revision + int(before.record.content_hash != digest)
                                if before.record else 1)
                    expected = AssetRecord(key, destination, kind, digest, stamp[2], stamp[3], revision,
                                           "ready", metadata)
                    # Keep existing dependency rows and never let registration
                    # repair an unexpected sidecar behind the comparison.
                    batch._record_asset(destination, kind, identity, True, key, deepcopy(metadata), ())
                    if dependencies is not None:
                        batch.set_dependencies(key, dependencies)
                if source_proof and _import_file(source_proof[0]) != source_proof[1]:
                    raise OSError("The import source changed during publication.")
                if check_inputs:
                    check_inputs(batch)
                if outputs and _published_companions(self.project_root, staged, plan, batch) != outputs:
                    raise OSError("An output disappeared before the replacement committed.")
                saved = _ImportState.read(batch, destination)
                links = (before.dependencies if dependencies is None
                         else (tuple(sorted(dependencies)), before.dependencies[1]))
                if (saved != _ImportState(before.registry, expected, links, published)
                        or batch.asset(key) != expected):
                    raise OSError("The replacement files or registry differ from the proposed import.")
                if publication:
                    batch.record_publication(publication, _revision_with_outputs(saved, [p for _, p, _ in outputs]))
                    if record_evidence:
                        record_evidence(batch, saved)
                if children:
                    children.confirm(batch)
            with AssetDatabase.read_only_snapshot(self.database.database_path) as check:
                if check_inputs:
                    check_inputs(check)
                if outputs and _published_companions(self.project_root, staged, plan, check) != outputs:
                    raise RecoveryRequired("Replacement outputs changed after commit.")
                if _ImportState.read(check, destination) != saved or check.asset(key) != expected:
                    raise RecoveryRequired("Import changed after commit. Inspect before retrying.")
                if children:
                    children.confirm(check)
            if children and children.folder.is_dir() and not any(children.folder.iterdir()):
                children.folder.rmdir()
            return saved, backup
        except BaseException:
            if reserved:
                with self.database.recovery_batch() as recovery:
                    if not recovery.finish_import(canonical, intent):
                        # Either committed or recovered elsewhere. Never replay these moves.
                        raise
                    if attempted:
                        # A competing writer can replace any member between the
                        # moves and the registry commit. Preflight the entire set
                        # before touching any part, as on restart.
                        try:
                            _recover_import(self.project_root, recovery, canonical, intent)
                        except (OSError, ValueError, KeyError) as conflict:
                            raise RecoveryRequired(
                                f"Import ownership changed. Inspect the originals at {backup.parent}"
                            ) from conflict
            if backup.parent.is_dir() and not any(backup.parent.iterdir()):
                backup.parent.rmdir()
            raise

    def move_asset(
        self, asset_id: str, destination: str | Path, *, _record_undo: bool = True
    ) -> AssetOperationReceipt:
        record = self._require_asset(asset_id)
        source = record.source_path.resolve()
        target = self._resolve_project_path(destination)
        if target.is_dir() or not target.suffix:
            target = target / source.name
        if target.exists():
            raise FileExistsError(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        metadata = read_asset_metadata(source)
        previous_paths = list(metadata.get("previous_paths") or ())
        previous_paths.append(self._project_relative(source))
        source_sidecar = asset_metadata_path(source)
        shutil.move(str(source), str(target))
        target_sidecar = asset_metadata_path(target)
        if source_sidecar.is_file():
            shutil.move(str(source_sidecar), str(target_sidecar))
        write_asset_metadata(
            target,
            asset_id=record.asset_id,
            type_id=record.asset_type,
            importer=str(metadata.get("importer") or ""),
            importer_settings=dict(metadata.get("importer_settings") or {}),
            previous_paths=previous_paths,
        )
        updated = self.database.register_asset(
            target,
            record.asset_type,
            asset_id=record.asset_id,
            metadata={**record.metadata, "previous_paths": previous_paths},
            dependencies=self.database.dependency_edges(record.asset_id),
        )
        self._write_redirector(self._project_relative(source), updated.asset_id, self._project_relative(target))
        if _record_undo:
            self._remember_undo(
                f"Move {source.name}",
                lambda value=updated.asset_id, prior=source: self.move_asset(
                    value, prior, _record_undo=False
                ),
            )
        return AssetOperationReceipt(
            "move", updated.asset_id, updated.asset_type, str(source), str(target), tuple(previous_paths),
            f"Moved {source.name}; UUID references remain valid.",
        )

    def rename_asset(self, asset_id: str, new_name: str) -> AssetOperationReceipt:
        record = self._require_asset(asset_id)
        safe_name = _safe_asset_name(new_name)
        suffix = "".join(record.source_path.suffixes)
        return self.move_asset(asset_id, record.source_path.with_name(safe_name + suffix))

    def duplicate_asset(
        self, asset_id: str, *, destination: str | Path | None = None
    ) -> AssetOperationReceipt:
        record = self._require_asset(asset_id)
        target = self._resolve_project_path(destination) if destination is not None else _unique_copy_path(record.source_path)
        if target.is_dir() or not target.suffix:
            target = _unique_copy_path(target / record.source_path.name)
        if target.exists():
            raise FileExistsError(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(record.source_path, target)
        duplicated = self.database.register_asset(
            target,
            record.asset_type,
            metadata={**record.metadata, "duplicated_from": record.asset_id},
            dependencies=self.database.dependency_edges(record.asset_id),
        )
        self._remember_undo(
            f"Duplicate {record.source_path.name}",
            lambda value=duplicated.asset_id: self.delete_asset(value, _record_undo=False),
        )
        return AssetOperationReceipt(
            "duplicate", duplicated.asset_id, duplicated.asset_type, str(record.source_path), str(target), (),
            f"Duplicated {record.source_path.name} with a new UUID.",
        )

    def review_reimport(self, asset_id: str):
        """Bind source bytes, destination identity and both directions of the reference graph."""
        reservation = _CURRENT_REIMPORT.get()
        review, seal = _read_reimport(self.project_root, self.database.database_path, asset_id,
                                      reservation.publication if reservation else None)
        if reservation and (seal or review != reservation.review):
            raise OSError("The source or its target changed since reimport review.")
        return review

    def reimport_asset(self, asset_id: str) -> AssetOperationReceipt:
        review = self._reviewed_reimport or self.review_reimport(asset_id)
        record = review.before.record
        if record.asset_id != asset_id:
            raise ValueError("Reimport target differs from the reviewed asset.")
        return self._replace_import(review.source, record.source_path, self.registry.require(record.asset_type),
                                    None, None, None, reimport=review)

    def set_asset_tags(
        self, asset_id: str, *, add: tuple[str, ...] = (), remove: tuple[str, ...] = (),
        _record_undo: bool = True,
    ) -> AssetOperationReceipt:
        record = self._require_asset(asset_id); previous = dict(record.metadata)
        tags = {str(value).strip() for value in previous.get("tags") or () if str(value).strip()}
        tags.update(str(value).strip() for value in add if str(value).strip())
        tags.difference_update(str(value).strip() for value in remove if str(value).strip())
        metadata = {**previous, "tags": sorted(tags)}
        updated = self.database.register_asset(
            record.source_path, record.asset_type, asset_id=record.asset_id,
            metadata=metadata, dependencies=self.database.dependency_edges(record.asset_id),
        )
        if _record_undo:
            self._remember_undo(
                f"Tag {record.source_path.name}",
                lambda value=record.asset_id, state=previous: self._restore_metadata(value, state),
            )
        return AssetOperationReceipt(
            "tag", updated.asset_id, updated.asset_type, str(updated.source_path), str(updated.source_path), (),
            f"Updated tags for {updated.source_path.name}.",
        )

    def delete_asset(
        self,
        asset_id: str,
        *,
        replacement_asset_id: str = "",
        _record_undo: bool = True,
    ) -> AssetDeleteReceipt:
        record = self._require_asset(asset_id)
        referencers = self.database.referencers(asset_id)
        replacement = self._require_asset(replacement_asset_id) if replacement_asset_id else None
        if replacement and (replacement.asset_id == record.asset_id or replacement.asset_type != record.asset_type):
            raise ValueError("Choose a different replacement of the same registered type.")
        if referencers and replacement is None:
            raise AssetInUseError(record.asset_id, referencers)

        change = self._change_references(record, replacement, referencers, delete=True)
        if _record_undo:
            self._remember_undo(
                f"Delete {record.source_path.name}", lambda: self._restore_references(change),
            )
        return AssetDeleteReceipt(
            record.asset_id, record.asset_type, str(record.source_path), str(change.trash_path),
            tuple(referencers), replacement.asset_id if replacement else "", True,
        )

    def plan_reference_replacement(
        self, asset_id: str, replacement_asset_id: str, *, owner_asset_ids: tuple[str, ...] = (),
    ) -> AssetReferenceReplacementPlan:
        target = self._require_asset(asset_id)
        replacement = self._require_asset(replacement_asset_id)
        blockers: list[str] = []
        if target.asset_id == replacement.asset_id:
            blockers.append("The replacement must be a different asset.")
        if target.asset_type != replacement.asset_type:
            blockers.append("Replacement assets must have the same registered type.")
        available = set(self.database.referencers(target.asset_id))
        owners = tuple(dict.fromkeys(str(value) for value in owner_asset_ids)) if owner_asset_ids else tuple(sorted(available))
        unknown = sorted(set(owners) - available)
        if unknown:
            blockers.append("These assets do not reference the target: " + ", ".join(unknown))
        replacement_closure = set(self.database.dependency_closure((replacement.asset_id,)))
        risks = sorted(owner for owner in owners if owner == replacement.asset_id or owner in replacement_closure)
        if risks:
            blockers.append("Replacement would create a dependency cycle for: " + ", ".join(risks))
        replacements = 0
        values = {
            target.asset_id.casefold(): replacement.asset_id,
            self._project_relative(target.source_path).casefold(): self._project_relative(replacement.source_path),
            str(target.source_path).replace("\\", "/").casefold(): str(replacement.source_path).replace("\\", "/"),
        }
        for owner_id in owners:
            owner = self.database.asset(owner_id)
            if owner is None or not _is_json_authored_asset(owner.source_path):
                continue
            try:
                authored = json.loads(owner.source_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            _updated, count = _replace_legacy_paths(authored, values)
            replacements += count
        return AssetReferenceReplacementPlan(
            target.asset_id, replacement.asset_id, owners, replacements, tuple(blockers),
        )

    def replace_asset_references(
        self, asset_id: str, replacement_asset_id: str, *, owner_asset_ids: tuple[str, ...] = (),
        _record_undo: bool = True,
    ) -> AssetReferenceReplacementReceipt:
        plan = self.plan_reference_replacement(
            asset_id, replacement_asset_id, owner_asset_ids=owner_asset_ids,
        )
        if plan.blockers:
            raise ValueError(" ".join(plan.blockers))
        target = self._require_asset(plan.asset_id)
        replacement = self._require_asset(plan.replacement_asset_id)
        change = self._change_references(target, replacement, plan.referencers, delete=False)
        if _record_undo and change.owners:
            self._remember_undo(
                f"Replace references to {target.source_path.name}", lambda: self._restore_references(change),
            )
        return AssetReferenceReplacementReceipt(
            target.asset_id, replacement.asset_id, plan.referencers, change.replacements,
        )

    def validate_asset(self, asset_id: str) -> AssetValidationReport:
        record = self._require_asset(asset_id)
        issues: list[AssetValidationIssue] = []
        descriptor = self.registry.descriptor(record.asset_type)
        if descriptor is None:
            issues.append(AssetValidationIssue("error", "unregistered_type", f"Unknown type: {record.asset_type}"))
        if not record.source_path.is_file():
            issues.append(AssetValidationIssue("error", "missing_source", "The authored source file is missing."))
        try:
            metadata = read_asset_metadata(record.source_path)
        except ValueError as exc:
            issues.append(AssetValidationIssue("error", "invalid_metadata", str(exc)))
            metadata = {}
        if not metadata:
            issues.append(AssetValidationIssue("warning", "missing_metadata", "Persistent UUID sidecar is missing."))
        elif metadata.get("asset_id") != record.asset_id:
            issues.append(AssetValidationIssue("error", "identity_mismatch", "Database and sidecar UUIDs differ."))
        for dependency_id in self.database.dependencies(record.asset_id):
            dependency = self.database.asset(dependency_id)
            if dependency is None or dependency.status != "ready":
                issues.append(AssetValidationIssue("error", "missing_dependency", dependency_id))
        import_source = str(record.metadata.get("import_source") or "")
        if import_source and not Path(import_source).is_file():
            issues.append(AssetValidationIssue("warning", "missing_import_source", import_source))
        if record.asset_type == "tc.vehicle_rig" and record.source_path.is_file():
            from ..runtime.tc_vehicle_dynamics_service import normalize_vehicle_rig

            try:
                payload = json.loads(record.source_path.read_text(encoding="utf-8"))
                normalize_vehicle_rig(payload.get("properties") if isinstance(payload, dict) else None)
            except (OSError, ValueError) as exc:
                issues.append(AssetValidationIssue("error", "invalid_vehicle_rig", str(exc)))
        if record.asset_type == "tc.cloth" and record.source_path.is_file():
            from .cloth_asset_service import validate_cloth_properties

            try:
                payload = json.loads(record.source_path.read_text(encoding="utf-8"))
                cloth_properties = dict(payload.get("properties") or {})
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                cloth_properties = {}
                issues.append(AssetValidationIssue("error", "invalid_cloth", "Cloth source is not valid authored JSON."))
            for issue in validate_cloth_properties(cloth_properties):
                issues.append(AssetValidationIssue(issue.severity, issue.code, issue.message))
        if record.asset_type == "tc.ui_document" and record.source_path.is_file():
            from .ui_document_asset_service import UIDocumentAssetService

            issues.extend(UIDocumentAssetService(self.project_root, self.database).validate(asset_id))
        if record.asset_type in {"tc.physics_asset", "tc.physics_constraint"} and record.source_path.is_file():
            from .physics_asset_service import validate_constraint_properties, validate_physics_asset_properties

            try:
                payload = json.loads(record.source_path.read_text(encoding="utf-8"))
                physics_properties = dict(payload.get("properties") or {})
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                physics_properties = {}
                issues.append(AssetValidationIssue("error", "invalid_physics_asset", "Physics source is not valid authored JSON."))
            validator = validate_physics_asset_properties if record.asset_type == "tc.physics_asset" else validate_constraint_properties
            for issue in validator(physics_properties):
                issues.append(AssetValidationIssue(issue.severity, issue.code, issue.message))
        if record.asset_type in {"tc.skeletal_mesh", "tc.skin_binding"} and record.source_path.is_file():
            from .character_asset_service import validate_character_lods, validate_skin_binding_properties

            try:
                payload = json.loads(record.source_path.read_text(encoding="utf-8"))
                character_properties = dict(payload.get("properties") or {})
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                character_properties = {}
                issues.append(AssetValidationIssue("error", "invalid_character_asset", "Character source is not valid authored JSON."))
            validator = validate_character_lods if record.asset_type == "tc.skeletal_mesh" else validate_skin_binding_properties
            for issue in validator(character_properties):
                issues.append(AssetValidationIssue(issue.severity, issue.code, issue.message))
        if record.asset_type in {"tc.control_rig", "tc.ik_rig", "tc.ik_retargeter"} and record.source_path.is_file():
            from .rig_asset_service import (
                validate_control_rig_properties, validate_ik_retargeter_properties, validate_ik_rig_properties,
            )

            try:
                payload = json.loads(record.source_path.read_text(encoding="utf-8"))
                rig_properties = dict(payload.get("properties") or {})
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                rig_properties = {}
                issues.append(AssetValidationIssue("error", "invalid_rig_asset", "Rig source is not valid authored JSON."))
            validator = {"tc.control_rig": validate_control_rig_properties, "tc.ik_rig": validate_ik_rig_properties,
                         "tc.ik_retargeter": validate_ik_retargeter_properties}[record.asset_type]
            for issue in validator(rig_properties):
                issues.append(AssetValidationIssue(issue.severity, issue.code, issue.message))
        if record.asset_type == "tc.geometry_optimization_profile" and record.source_path.is_file():
            from .geometry_optimization_service import validate_geometry_optimization_profile

            try:
                payload = json.loads(record.source_path.read_text(encoding="utf-8"))
                optimization_properties = dict(payload.get("properties") or {})
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                optimization_properties = {}
                issues.append(AssetValidationIssue("error", "invalid_geometry_optimization", "Geometry optimization source is not valid authored JSON."))
            for issue in validate_geometry_optimization_profile(optimization_properties):
                issues.append(AssetValidationIssue(issue.severity, issue.code, issue.message))
        if record.asset_type in {"tc.groom", "tc.groom_binding", "tc.hair_material"} and record.source_path.is_file():
            from .groom_asset_service import (
                validate_groom_binding_properties, validate_groom_properties, validate_hair_material_properties,
            )

            try:
                payload = json.loads(record.source_path.read_text(encoding="utf-8"))
                groom_properties = dict(payload.get("properties") or {})
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                groom_properties = {}
                issues.append(AssetValidationIssue("error", "invalid_groom_asset", "Groom source is not valid authored JSON."))
            validator = {"tc.groom": validate_groom_properties, "tc.groom_binding": validate_groom_binding_properties,
                         "tc.hair_material": validate_hair_material_properties}[record.asset_type]
            for issue in validator(groom_properties):
                issues.append(AssetValidationIssue(issue.severity, issue.code, issue.message))
        if record.asset_type == "tc.level_sequence" and record.source_path.is_file():
            from .sequence_asset_service import SequenceAssetService

            try:
                json.loads(record.source_path.read_text(encoding="utf-8"))
                sequence_issues = SequenceAssetService(self.project_root, self.database).validate(record.asset_id)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                sequence_issues = ()
                issues.append(AssetValidationIssue("error", "invalid_level_sequence", "Level Sequence source is not valid authored JSON."))
            for issue in sequence_issues:
                issues.append(AssetValidationIssue(issue.severity, issue.code, issue.message))
        if record.asset_type in {
            "tc.terrain", "tc.foliage_type", "tc.biome", "tc.navigation_mesh",
            "tc.lighting_scenario", "tc.data_layer", "tc.hlod_layer", "tc.world_partition",
        } and record.source_path.is_file():
            from .world_asset_service import validate_world_asset

            try:
                payload = json.loads(record.source_path.read_text(encoding="utf-8"))
                world_properties = dict(payload.get("properties") or {})
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                world_properties = {}
                issues.append(AssetValidationIssue("error", "invalid_world_asset", "World asset source is not valid authored JSON."))
            for issue in validate_world_asset(record.asset_type, world_properties):
                issues.append(AssetValidationIssue(issue.severity, issue.code, issue.message))
        if record.asset_type == "tc.procedural_graph" and record.source_path.is_file():
            from .procedural_graph_asset_service import ProceduralGraphAssetService

            try:
                procedural_issues = ProceduralGraphAssetService(self.project_root, self.database).validate(record.asset_id)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                procedural_issues = ()
                issues.append(AssetValidationIssue("error", "invalid_procedural_graph", str(exc)))
            for issue in procedural_issues:
                issues.append(AssetValidationIssue(issue.severity, issue.code, issue.message))
        return AssetValidationReport(record.asset_id, not any(i.severity == "error" for i in issues), tuple(issues))

    def validate_all(self) -> tuple[AssetValidationReport, ...]:
        return tuple(self.validate_asset(record.asset_id) for record in self.database.list_assets())

    def move_assets(self, asset_ids: list[str] | tuple[str, ...], destination_folder: str | Path) -> tuple[AssetOperationReceipt, ...]:
        folder = self._resolve_project_path(destination_folder)
        identifiers = tuple(dict.fromkeys(asset_ids)); receipts: list[AssetOperationReceipt] = []
        with self.undo_group(f"Bulk Move ({len(identifiers)} assets)"):
            for asset_id in identifiers:
                receipts.append(self.move_asset(asset_id, folder))
        return tuple(receipts)

    def resolve_redirect(self, previous_path: str | Path) -> AssetRecord | None:
        key = str(previous_path).replace("\\", "/").casefold()
        entry = self._read_redirectors().get(key)
        return self.database.asset(str(entry.get("asset_id") or "")) if isinstance(entry, dict) else None

    def redirector_report(self) -> tuple[dict[str, Any], ...]:
        """Describe every recorded path redirect and whether it still resolves."""

        rows = []
        for previous_path, entry in sorted(self._read_redirectors().items()):
            asset_id = str(entry.get("asset_id") or "") if isinstance(entry, dict) else ""
            record = self.database.asset(asset_id) if asset_id else None
            rows.append({
                "previous_path": previous_path,
                "asset_id": asset_id,
                "current_path": str(entry.get("current_path") or "") if isinstance(entry, dict) else "",
                "resolved_path": self._project_relative(record.source_path) if record else "",
                "valid": bool(record and record.source_path.is_file()),
            })
        return tuple(rows)

    def repair_project_references(self, *, prune_stale_redirectors: bool = True) -> dict[str, Any]:
        """Repair all known legacy path aliases and optionally remove dead redirectors."""

        receipts = []
        for record in self.database.list_assets(status="ready"):
            metadata = read_asset_metadata(record.source_path)
            aliases = metadata.get("previous_paths") or record.metadata.get("previous_paths") or ()
            if aliases:
                receipts.append(self.fix_legacy_path_references(record.asset_id))
        redirectors = self._read_redirectors()
        scanned_redirectors = len(redirectors)
        stale = [
            key for key, entry in redirectors.items()
            if not isinstance(entry, dict) or self.database.asset(str(entry.get("asset_id") or "")) is None
        ]
        if prune_stale_redirectors and stale:
            for key in stale:
                redirectors.pop(key, None)
            self._save_redirectors(redirectors)
        return {
            "schema": "tech_connector.asset_reference_repair.v1",
            "scanned_redirectors": scanned_redirectors,
            "pruned_redirectors": len(stale) if prune_stale_redirectors else 0,
            "scanned_assets": sum(receipt.scanned_assets for receipt in receipts),
            "updated_assets": tuple(sorted({value for receipt in receipts for value in receipt.updated_assets})),
            "replacements": sum(receipt.replacements for receipt in receipts),
        }

    def reference_report(self, asset_id: str) -> dict[str, Any]:
        record = self._require_asset(asset_id)
        dependencies = [self.database.asset(value) for value in self.database.dependencies(asset_id)]
        referencers = [self.database.asset(value) for value in self.database.referencers(asset_id)]
        recursive = [self.database.asset(value) for value in self.database.referencers(asset_id, recursive=True)]

        def summary(value: AssetRecord | None) -> dict[str, str]:
            return {
                "asset_id": value.asset_id,
                "type_id": value.asset_type,
                "path": str(value.source_path),
            } if value is not None else {}

        return {
            "asset": summary(record),
            "dependencies": [summary(value) for value in dependencies if value is not None],
            "referencers": [summary(value) for value in referencers if value is not None],
            "recursive_referencers": [summary(value) for value in recursive if value is not None],
        }

    def fix_legacy_path_references(self, asset_id: str) -> AssetReferenceFixupReceipt:
        target = self._require_asset(asset_id)
        metadata = read_asset_metadata(target.source_path)
        aliases = list(metadata.get("previous_paths") or target.metadata.get("previous_paths") or ())
        current = self._project_relative(target.source_path)
        alias_map = {str(value).replace("\\", "/").casefold(): current for value in aliases if value}
        if not alias_map:
            return AssetReferenceFixupReceipt(asset_id, current, (), 0, (), 0)
        updated_assets: list[str] = []
        replacements = 0
        scanned = 0
        for record in self.database.list_assets(status="ready"):
            if record.asset_id == target.asset_id or not _is_json_authored_asset(record.source_path):
                continue
            try:
                payload = json.loads(record.source_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            scanned += 1
            replaced_payload, count = _replace_legacy_paths(payload, alias_map)
            if count <= 0:
                continue
            record.source_path.write_text(
                json.dumps(replaced_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            edges = list(self.database.dependency_edges(record.asset_id))
            if target.asset_id not in {value for value, _kind in edges}:
                edges.append((target.asset_id, "legacy_path_fixup"))
            self.database.register_asset(
                record.source_path,
                record.asset_type,
                asset_id=record.asset_id,
                metadata=record.metadata,
                dependencies=edges,
            )
            updated_assets.append(record.asset_id)
            replacements += count
        return AssetReferenceFixupReceipt(
            target.asset_id,
            current,
            tuple(str(value) for value in aliases),
            scanned,
            tuple(updated_assets),
            replacements,
        )

    def _require_asset(self, asset_id: str) -> AssetRecord:
        record = self.database.asset(asset_id)
        if record is None:
            raise KeyError(f"Unknown asset: {asset_id}")
        return record

    def _project_destination(self, folder: str | Path, filename: str) -> Path:
        return self._resolve_project_path(folder) / filename

    def _resolve_project_path(self, value: str | Path) -> Path:
        candidate = Path(value).expanduser()
        resolved = candidate.resolve() if candidate.is_absolute() else (self.project_root / candidate).resolve()
        try:
            resolved.relative_to(self.project_root)
        except ValueError as exc:
            raise ValueError(f"Asset destination must stay inside the project: {resolved}") from exc
        return resolved

    def _project_relative(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.project_root).as_posix()
        except ValueError:
            return str(path.resolve())

    def _remember_undo(self, label: str, callback: Callable[[], Any]) -> None:
        if self._undo_groups:
            self._undo_groups[-1].append((str(label),callback))
            return
        self._undo_stack.append((str(label), callback))
        del self._undo_stack[:-50]

    def _restore_payload(self, path: Path, payload: _ReimportUndo, asset_id: str) -> AssetOperationReceipt:
        if not isinstance(payload, _ReimportUndo):
            raise ValueError("Restoring an import needs the original and published identities.")
        original = payload.original.record
        if original.source_path != path or original.asset_id != asset_id:
            raise ValueError("Reimport checkpoint is for a different asset.")
        self._exchange_import(path, asset_id, payload.published, payload.backup, payload.original.files,
                              original.asset_type, original.metadata)
        return AssetOperationReceipt(
            "undo_reimport", asset_id, original.asset_type, "", str(path), (),
            f"Restored the previous content for {path.name}.",
        )

    def _restore_metadata(self, asset_id: str, metadata: dict[str, Any]) -> AssetOperationReceipt:
        record = self._require_asset(asset_id)
        restored = self.database.register_asset(
            record.source_path, record.asset_type, asset_id=record.asset_id,
            metadata=metadata, dependencies=self.database.dependency_edges(record.asset_id),
        )
        return AssetOperationReceipt(
            "undo_metadata", restored.asset_id, restored.asset_type, str(restored.source_path),
            str(restored.source_path), (), f"Restored metadata for {restored.source_path.name}.",
        )

    def _change_references(self, target, replacement, owners, *, delete):
        """Commit the reference graph and its files together. Keep undo payloads on disk."""
        from tech_connector.services.state_inspection import _project_target

        trash = _project_target(self.project_root, str(self.project_root / ".tech_connector" / "trash"))
        trash.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix="references-", dir=trash))
        aliases = {}
        if replacement:
            aliases = {
                target.asset_id.casefold(): replacement.asset_id,
                self._project_relative(target.source_path).casefold(): self._project_relative(replacement.source_path),
                target.source_path.as_posix().casefold(): replacement.source_path.as_posix(),
            }
        with _reference_transaction(self.database, folder) as (batch, move):
            before = _reference_state(self.project_root, batch, target)
            if replacement:
                _reference_state(self.project_root, batch, replacement)
            if delete and tuple(owners) != batch.referencers(target.asset_id):
                raise ValueError("The referring assets changed before deletion. Review them again.")
            changes = []
            replacements = 0
            for index, key in enumerate(owners):
                owner = batch.asset(key)
                state = _reference_state(self.project_root, batch, owner)
                path = owner.source_path.resolve(strict=True)
                backup = None
                if _is_json_authored_asset(path):
                    # A malformed authored document cannot be safely relinked by changing only its index.
                    updated, count = _replace_legacy_paths(json.loads(path.read_bytes()), aliases)
                    if count:
                        replacements += count
                        backup = folder / f"owner-{index}.original"
                        staged = folder / f"owner-{index}.updated"
                        with staged.open("x", encoding="utf-8") as stream:
                            json.dump(updated, stream, indent=2, sort_keys=True, allow_nan=False)
                            stream.write("\n")
                        move(path, backup, state.files[0])
                        move(staged, path, _import_file(staged))
                if not batch.replace_dependency(key, target.asset_id, replacement.asset_id):
                    raise ValueError("A reviewed reference is no longer present.")
                if backup:
                    owner = _reindex_reference(batch, state, batch.dependency_edges(key))
                published = _reference_state(self.project_root, batch, owner)
                if published.files[1] != state.files[1]:
                    raise OSError("Reference owner metadata changed during publication.")
                changes.append((state, published, backup))
            names = _saved_names(target.source_path.resolve(strict=True), before)
            destination = folder / names[0].name if delete else None
            if delete:
                for source, out, version in zip(names, _import_paths(destination), before.files):
                    if version:
                        move(source, out, version)
                batch.unregister_asset(target.asset_id)
            return _ReferenceChange(before, names, destination, tuple(changes), replacements)

    def _restore_references(self, change):
        """Refuse the whole undo when a source, sidecar or dependency has diverged."""
        prior = change.target
        target = prior.record
        trash = change.trash_path
        folder = trash.parent if trash else next(
            (backup.parent for _, _, backup in change.owners if backup), self.project_root,
        )
        with _reference_transaction(self.database, folder) as (batch, move):
            # Validate every writer before restoring even one file.
            for original, published, backup in change.owners:
                _require_reference_version(self.project_root, batch, published)
                if backup and not _same_import_file(_import_file(backup), original.files[0]):
                    raise OSError(f"Reference backup changed at {backup}.")
            if trash:
                if (batch.asset(target.asset_id) or batch.asset_for_path(target.source_path)
                        or any(os.path.lexists(p) for p in _import_paths(target.source_path))):
                    raise FileExistsError(f"The original asset path or identity is occupied: {target.source_path}")
                if not _same_import_files(_import_pair(trash), prior.files):
                    raise OSError(f"The deleted asset or its sidecar changed at {trash}.")
                target.source_path.parent.mkdir(parents=True, exist_ok=True)
                for source, out, version in zip(_import_paths(trash), change.names, prior.files):
                    if version:
                        move(source, out, version)
                _reindex_reference(batch, prior, prior.dependencies[0])
            else:
                _require_reference_version(self.project_root, batch, prior, check_incoming=False)
            for original, published, backup in change.owners:
                path = original.record.source_path.resolve(strict=True)
                if backup:
                    move(path, backup.with_suffix(".updated"), published.files[0])
                    move(backup, path, original.files[0])
                _reindex_reference(batch, original, original.dependencies[0])
        if trash:
            return AssetOperationReceipt(
                "undo_delete", target.asset_id, target.asset_type, str(trash), str(target.source_path), (),
                f"Restored {target.source_path.name} from project trash.",
            )
        return tuple(original.record.asset_id for original, _, _ in change.owners)

    def _read_redirectors(self) -> dict[str, dict[str, str]]:
        if not self._redirector_path.is_file():
            return {}
        try:
            payload = json.loads(self._redirector_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return dict(payload.get("redirectors") or {}) if isinstance(payload, dict) else {}

    def _write_redirector(self, previous_path: str, asset_id: str, current_path: str) -> None:
        redirectors = self._read_redirectors()
        redirectors[str(previous_path).replace("\\", "/").casefold()] = {
            "asset_id": str(asset_id), "current_path": str(current_path),
        }
        self._save_redirectors(redirectors)

    def _save_redirectors(self, redirectors: dict[str, dict[str, str]]) -> None:
        self._redirector_path.parent.mkdir(parents=True, exist_ok=True)
        _write_asset_json(self._redirector_path, {
            "schema": "tech_connector.asset_redirectors.v1", "redirectors": redirectors,
        })


def _safe_asset_name(value: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value).strip()).strip("._")
    if not name:
        raise ValueError("Asset name must contain a letter or number.")
    return name


def _import_paths(path):
    return path, asset_metadata_path(path)


def _import_file(path):
    from tech_connector.services.state_inspection import _file_identity
    from .asset_database_service import _file_hash

    if path.is_symlink() or path.resolve() != path:
        raise OSError("An import path was redirected.")
    original = _file_identity(path)
    if original is None:
        return None
    checksum = _file_hash(path)
    if _file_identity(path) != original:
        raise OSError("An import file changed while it was being read.")
    return original, checksum


def _import_pair(path):
    from tech_connector.services.state_inspection import _file_identity

    paths = _import_paths(path)
    files = tuple(_import_file(target) for target in paths)
    if any(_file_identity(p) != (item[0] if item else None) for p, item in zip(paths, files)):
        raise OSError("The import changed while checking its sidecar.")
    return files


def _same_import_file(actual, expected):
    # Renaming an entry can change its ctime. Require the same file ID, size,
    # modification time and digest across the move, and full identity elsewhere.
    if actual is None or expected is None:
        return actual is expected
    return actual[0][:4] == expected[0][:4] and actual[1] == expected[1]


def _same_import_files(actual, expected):
    return all(_same_import_file(a, b) for a, b in zip(actual, expected))


@dataclass(frozen=True)
class _ImportState:
    registry: tuple
    record: AssetRecord | None
    dependencies: tuple
    files: tuple

    @staticmethod
    def registry_id(database):
        from tech_connector.services.state_inspection import _file_identity

        version = _file_identity(database.database_path)
        if version is None:
            raise FileNotFoundError(database.database_path)
        return version[:2]

    @staticmethod
    def links(database, record):
        if not record:
            return (), ()
        return database.dependency_edges(record.asset_id), database.referencer_edges(record.asset_id)

    def registry_proof(self, key):
        from tech_connector.services.execution_journal import fingerprint

        return fingerprint((self.registry, key, asdict(self.record) if self.record else None, self.dependencies))

    def matches_registry(self, database, destination):
        return (self.registry_id(database) == self.registry and database.asset_for_path(destination) == self.record
                and self.links(database, self.record) == self.dependencies)

    @classmethod
    def read(cls, database, destination):
        registry = cls.registry_id(database)
        record = database.asset_for_path(destination)
        dependencies = cls.links(database, record)
        files = _import_pair(destination)
        if not files[0]:
            raise FileNotFoundError(destination)
        stamp, digest = files[0]
        if record and (record.status != "ready" or record.content_hash != digest
                       or (record.size, record.modified_ns) != stamp[2:4]):
            raise OSError("The destination changed outside the asset registry. Refresh it before importing.")
        state = cls(registry, record, dependencies, files)
        if not state.matches_registry(database, destination):
            raise OSError("The import registry changed during inspection.")
        return state


def _read_asset_document(db, root, key, kind):
    from hashlib import sha256
    from tech_connector.services.state_inspection import _project_target

    record = db.asset(key)
    if record is None or record.asset_type != kind:
        raise ValueError(f"Expected a {kind} asset for {key}.")
    path = _project_target(root, str(record.source_path))
    if (db.pending_imports(path) if isinstance(db, AssetDatabase) else db.has_pending_import(path)):
        raise OSError("Resolve the interrupted import before editing the asset.")
    raw = path.read_bytes()
    state = _ImportState.read(db, path)
    identity = read_asset_metadata(path)
    source = identity.get("source")
    if (identity.get("asset_id") != key or identity.get("type_id") != kind
            or not isinstance(source, str) or os.path.normcase(source) != os.path.normcase(path.name)
            or _import_file(asset_metadata_path(path)) != state.files[1]):
        raise ValueError("The asset identity differs from the registered document.")
    if (state.record != record or not all(state.files)
            or record.content_hash != sha256(raw).hexdigest()
            or record.content_hash != state.files[0][1]):
        raise OSError("The registered asset document changed.")
    document = json.loads(raw)
    if not isinstance(document, dict):
        raise ValueError("Expected a registered asset document.")
    return state, document


@dataclass(frozen=True)
class _ReferenceChange:
    target: _ImportState
    names: tuple[Path, Path]
    trash_path: Path | None
    owners: tuple[tuple[_ImportState, _ImportState, Path | None], ...]
    replacements: int


def _reference_state(root, database, record):
    from tech_connector.services.state_inspection import _project_target

    if record is None:
        raise ValueError("A referenced asset is missing. Review the current references.")
    path = _project_target(root, str(record.source_path))
    state = _ImportState.read(database, path)
    if state.record != record or database.pending_imports(path):
        raise ValueError(f"Asset registration changed or import still pending for {path}.")
    if state.files[1]:
        identity = read_asset_metadata(path)
        if identity.get("asset_id") != record.asset_id or identity.get("type_id") != record.asset_type:
            raise ValueError(f"Asset metadata does not match the registration for {path}.")
    elif record.metadata.get("metadata_sidecar"):
        raise ValueError(f"Missing asset metadata for {path}.")
    return state


def _require_reference_version(root, database, expected, *, check_incoming=True):
    record = database.asset(expected.record.asset_id)
    current = _reference_state(root, database, record)
    # Nested undos can advance the monotonic index revision. They must still
    # restore the very same files, metadata, path and outgoing references.
    if (current.registry != expected.registry or record.source_path != expected.record.source_path
            or record.asset_type != expected.record.asset_type or record.metadata != expected.record.metadata
            or current.dependencies[0] != expected.dependencies[0]
            or (check_incoming and current.dependencies[1] != expected.dependencies[1])
            or not _same_import_files(current.files, expected.files)):
        raise ValueError(f"Asset changed after the operation. Review before undoing: {record.source_path}")


def _reindex_reference(database, state, dependencies):
    record = state.record
    identity = read_asset_metadata(record.source_path) or {"asset_id": record.asset_id}
    if identity.get("asset_id") != record.asset_id or not _same_import_file(
            _import_file(asset_metadata_path(record.source_path)), state.files[1]):
        raise ValueError(f"Asset metadata changed for {record.source_path}.")
    # Index the exact sidecar already checked. Registration must never repair
    # another writer's metadata as a side effect of an undo.
    return database._record_asset(record.source_path, record.asset_type, identity, bool(state.files[1]),
                                  record.asset_id, record.metadata, dependencies)


@contextmanager
def _reference_transaction(database, folder):
    from tech_connector.services.project_edit.publication import _hold_source, _publish_if_vacant

    moves = []

    def move(source, destination, expected):
        if not expected or source.resolve() != source or destination.resolve() != destination:
            raise OSError("A reference file was removed or redirected.")
        held.enter_context(_hold_source(source, binary=True))
        if not _same_import_file(_import_file(source), expected):
            raise OSError(f"Source changed before moving {source}.")
        _publish_if_vacant(source, destination)
        moves.append((source, destination, expected))
        if not _same_import_file(_import_file(destination), expected):
            raise OSError(f"Source changed while moving {source}.")

    try:
        with ExitStack() as held, database.recovery_batch() as batch:
            yield batch, move
            for _, destination, expected in moves:
                if not _same_import_file(_import_file(destination), expected):
                    raise OSError(f"Concurrent change before reference commit at {destination}.")
    except BaseException as exc:
        _restore_import_moves(moves, folder / "references", exc)
        raise


@dataclass(frozen=True)
class _ReimportUndo:
    original: _ImportState
    published: _ImportState
    backup: Path


@dataclass(frozen=True)
class _ReimportReview:
    before: _ImportState
    source: Path
    incoming: tuple
    publication: str | None = None

    def expected_record(self):
        prior = self.before.record
        stamp, digest = self.incoming
        return AssetRecord(prior.asset_id, prior.source_path, prior.asset_type, digest, stamp[2], stamp[3],
                               prior.revision + int(digest != prior.content_hash), "ready",
                               {**prior.metadata, "import_source_modified_ns": stamp[3]})

    def confirm(self, database, key):
        """Compare the observed result to independently captured inputs, including protected data."""
        prior = self.before.record
        expected = self.expected_record()
        with AssetDatabase.read_only_snapshot(database.database_path) as snapshot:
            observed = _ImportState.read(snapshot, prior.source_path)
            if (key != prior.asset_id or snapshot.asset(key) != expected or observed.record != expected
                    or observed.registry != self.before.registry or observed.dependencies != self.before.dependencies
                    or not observed.files[1] or observed.files[1][1] != self.before.files[1][1]
                    or _import_file(self.source) != self.incoming or database.pending_imports(prior.source_path)):
                raise OSError("Reimport does not match its source, identity or protected dependencies.")


_CURRENT_REIMPORT = ContextVar("reviewed_reimport", default=None)


def _reimport_revision(state):
    from tech_connector.services.execution_journal import fingerprint

    return fingerprint(asdict(state))


def _read_reimport(root, database, key, marker):
    from tech_connector.services.state_inspection import _project_target

    with AssetDatabase.read_only_snapshot(database) as snapshot:
        record = snapshot.asset(key)
        if not record:
            raise KeyError(f"Unknown asset: {key}")
        destination = _project_target(root, str(record.source_path))
        if snapshot.has_pending_import(destination):
            raise OSError(f"Inspect the interrupted import before writing {destination}.")
        source = Path(str(record.metadata.get("import_source") or "")).expanduser()
        if not source.is_absolute() or not source.is_file():
            raise FileNotFoundError(f"The original import source is unavailable: {source}")
        source = source.resolve(strict=True)
        incoming = _import_file(source)
        before = _ImportState.read(snapshot, destination)
        if not incoming or before.record != record or not before.files[1]:
            raise OSError("The reimport source, registration or sidecar changed.")
        sidecar = read_asset_metadata(destination)
        if (sidecar.get("asset_id") != key or sidecar.get("type_id") != record.asset_type
                or os.path.normcase(sidecar.get("source", "")) != os.path.normcase(destination.name)
                or source.samefile(destination)):
            raise ValueError("Cannot bind this reimport to its original identity.")
        seal = snapshot.publication_revision(marker) if marker else None
        return _ReimportReview(before, source, incoming, marker), seal


class ReimportPlan:
    """Reconstruct the approved input and expected state without calling an importer."""

    def __init__(self, root, params, publication=None):
        from uuid import uuid4
        from tech_connector.services.state_inspection import _project_target

        self.root = Path(root).resolve(strict=True)
        self.database = _project_target(self.root, str(self.root / ".tech_connector" / "assets.sqlite3"))
        self.key = params["asset_id"]
        self.publication = publication or uuid4().hex
        self.documents = {("reimport", self.key)}
        self.review = None

    @staticmethod
    def _state(review, record, published):
        from tech_connector.services.execution_journal import fingerprint

        before = review.before
        # Compute semantic agreement independently, even if the registry has a seal.
        return {"published": published, "state": fingerprint((
            review.source, review.incoming, before.registry, before.dependencies,
            asdict(record), before.files[1][1],
        ))}

    def require_vacant(self):
        self.review, seal = _read_reimport(self.root, self.database, self.key, self.publication)
        if seal is not None:
            raise ValueError("This publication ID was already used.")

    def vacant(self):
        return {**self._state(self.review, self.review.before.record, False),
                "file_revisions": _reimport_revision(self.review.before)}

    def expected(self):
        return self._state(self.review, self.review.expected_record(), True)

    @contextmanager
    def guard(self):
        if not self.review or self.review.publication != self.publication:
            raise ValueError("Missing reimport review.")
        token = _CURRENT_REIMPORT.set(self)
        try:
            yield
        finally:
            _CURRENT_REIMPORT.reset(token)

    def read(self):
        review, seal = _read_reimport(self.root, self.database, self.key, self.publication)
        revision = _reimport_revision(review.before)
        if seal is not None and seal != revision:
            raise OSError("The committed import or its filesystem identity changed.")
        return {**self._state(review, review.before.record, seal is not None), "file_revisions": revision}


def _revision_with_outputs(state, paths):
    from tech_connector.services.execution_journal import fingerprint

    revision = _reimport_revision(state)
    if not paths:
        return revision
    return fingerprint([revision, [(str(p), _import_file(p)) for p in sorted(paths, key=lambda p: p.name)]])


def _directory_id(path):
    if path.is_symlink() or not path.is_dir() or path.resolve() != path:
        raise OSError("An import directory was moved or redirected.")
    stat = path.stat()
    if not stat.st_ino:
        raise OSError("Cannot identify the directory holding an import.")
    return [stat.st_dev, stat.st_ino]


def _reserve_companions(root, staged, companions):
    """Describe loose, newly created files that must travel with a replacement."""
    from tech_connector.services.state_inspection import _project_target

    destination, versions = companions
    target = _project_target(root, str(destination))
    folder = staged.parent / "derived"
    if (target.name != staged.parent.name or target.is_relative_to(root / ".tech_connector")
            or target.is_relative_to(root / ".git") or not versions or any(target.iterdir())
            or {p.name for p in folder.iterdir()} != set(versions)):
        raise ValueError("A replacement needs a private, vacant output generation.")
    return {"folder": str(target), "ids": [_directory_id(folder), _directory_id(target)],
            "versions": versions}


def _companion_moves(root, staged, plan):
    """Verify the entire set before moving a member, including after a process exit."""
    from tech_connector.services.state_inspection import _project_target

    details = plan.get("companions")
    if details is None:
        return []
    output = _project_target(root, details["folder"])
    folder = staged.parent / "derived"
    if (output.name != staged.parent.name or output.is_relative_to(root / ".tech_connector")
            or output.is_relative_to(root / ".git")
            or details["ids"] != [_directory_id(folder), _directory_id(output)]):
        raise ValueError("A replacement output folder changed or was redirected.")
    moves = []
    names = set()
    for name, version in details["versions"].items():
        if (not name or Path(name).name != name or name in {".", ".."} or ":" in name
                or name.casefold() in names):
            raise ValueError("Invalid replacement output name.")
        names.add(name.casefold())
        expected, _ = _import_versions([version, None])
        moves.append((folder / name, output / name, expected))
    actual = [p.name.casefold() for directory in (folder, output) for p in directory.iterdir()]
    if not moves or set(actual) != names or len(actual) != len(moves):
        raise OSError("The files in a replacement generation changed.")
    return moves


def _published_companions(root, staged, plan, batch):
    published = []
    for source, target, expected in _companion_moves(root, staged, plan):
        if batch.asset_for_path(target) is not None:
            raise OSError("A generated file has another registered owner.")
        active = _import_file(target)
        if active is None:
            if not _same_import_file(_import_file(source), expected):
                raise OSError("A staged replacement output changed.")
        elif not _same_import_file(active, expected) or source.exists():
            raise OSError("A published replacement output changed.")
        else:
            published.append((source, target, expected))
    return published


def _saved_names(destination, before):
    # Older writers replaced the document using the registry's lowercase
    # lookup key. Preserve each actual directory entry independently.
    sidecar = asset_metadata_path(destination)
    if os.name == "nt" and before.files[1]:
        sidecar = sidecar.resolve(strict=True)
    return destination, sidecar


def _checkpoint_names(target, plan):
    metadata = asset_metadata_path(target)
    name = plan.get("sidecar", metadata.name)
    if not isinstance(name, str) or os.path.normcase(name) != os.path.normcase(metadata.name):
        raise ValueError("An import checkpoint cannot redirect the metadata.")
    return target, metadata.with_name(name)


def _import_intent(root, key, destination, backup, staged, before, wanted, companions=None):
    """Persist the two file incarnations, never a command to execute on restart."""
    if not before.files[0] or not wanted[0] or any(
            not f[0][1] for f in (*before.files, *wanted) if f):
        raise OSError("The import requires stable file identities.")
    return json.dumps({
        "schema": 1, "key": key, "root": str(root), "destination": str(destination),
        "sidecar": _saved_names(destination, before)[1].name,
        **({"companions": _reserve_companions(root, staged, companions)} if companions else {}),
        "registry": before.registry_proof(key), "before": before.files, "incoming": wanted,
        "backup": backup.parent.name, "stage": staged.parent.name,
        "folders": [_directory_id(p.parent) for p in (destination, backup, staged)],
    }, sort_keys=True, separators=(",", ":"))


def _import_versions(entries):
    if not isinstance(entries, list) or len(entries) != 2 or not entries[0]:
        raise ValueError("Incomplete import checkpoint.")
    files = []
    for entry in entries:
        if entry is None:
            files.append(None)
            continue
        identity, digest = entry
        if (not isinstance(identity, list) or len(identity) != 5 or not identity[1]
                or not all(type(i) is int for i in identity) or not re.fullmatch(r"[a-f0-9]{64}", digest)):
            raise ValueError("Invalid import checkpoint identity.")
        files.append((tuple(identity), digest))
    return tuple(files)


def _recover_import(root, batch, canonical, intent):
    """Under the registry write lock, preflight the full pair before restoring either file."""
    from tech_connector.services.state_inspection import _project_target

    plan = json.loads(intent)
    if not isinstance(plan, dict) or plan.get("schema") != 1 or Path(plan["root"]) != root:
        raise ValueError("This import checkpoint belongs to a different project.")
    target = _project_target(root, plan["destination"])
    trash = _project_target(root, str(root / ".tech_connector" / "trash"))
    if (os.path.normcase(str(target)) != canonical or target.is_relative_to(trash.parent)
            or not re.fullmatch(r"import-[a-z0-9_]+", plan["backup"])
            or not re.fullmatch(r"(?:\.tc-)?import-[a-z0-9_]+", plan["stage"])
            or plan["backup"] == plan["stage"]):
        raise ValueError("The import checkpoint has invalid destinations.")
    backup = trash / plan["backup"] / target.name
    staged = trash / plan["stage"] / target.name
    if [_directory_id(path.parent) for path in (target, backup, staged)] != plan["folders"]:
        raise OSError("An import directory was replaced.")
    key = plan["key"]
    record = batch.asset_for_path(target)
    before = _ImportState(_ImportState.registry_id(batch), record, _ImportState.links(batch, record),
                          _import_versions(plan["before"]))
    if batch.asset(key) != record or before.registry_proof(key) != plan["registry"]:
        raise OSError("Import registration or dependency ownership changed.")
    incoming = _import_versions(plan["incoming"])
    active, retained, pending = map(_import_pair, (target, backup, staged))
    originals, published = [], []
    for i, (path, prior, candidate) in enumerate(zip(
            _checkpoint_names(target, plan), _import_paths(backup), _import_paths(staged))):
        old, new, current = before.files[i], incoming[i], active[i]
        if pending[i] is not None and not _same_import_file(pending[i], new):
            raise OSError(f"Staged import changed at {candidate}")
        if retained[i] is not None:
            if not _same_import_file(retained[i], old):
                raise OSError(f"Original import changed at {prior}")
            originals.append((path, prior, old))
        elif old is not None:
            if not _same_import_file(current, old):
                raise OSError(f"Missing original or competing edit at {path}")
            continue
        if current is not None:
            if not _same_import_file(current, new) or pending[i] is not None:
                raise OSError(f"Another file occupies {path}")
            published.append((candidate, path, new))
    companions = _published_companions(root, staged, plan, batch)
    if "children" in plan:
        from .asset_batch_recovery import _restore_unregistered

        marker, raw = plan["children"]
        _restore_unregistered(root, batch, marker, raw, inspect_only=True)
    _restore_import_moves(companions + originals + published, backup, None)
    if "children" in plan:
        _restore_unregistered(root, batch, marker, raw)
    if companions and _published_companions(root, staged, plan, batch):
        raise OSError("A companion output was not returned to its private staging directory.")
    observed = _ImportState.read(batch, target)
    if (observed.registry_proof(key) != plan["registry"]
            or not _same_import_files(observed.files, before.files) or any(_import_pair(backup))):
        raise OSError("The original import could not be independently verified.")


def _restore_import_moves(moves, backup, cause):
    """Reverse confirmed moves exclusively, including when a prior recovery itself was interrupted."""
    from tech_connector.services.project_edit.publication import RecoveryRequired, _hold_source, _publish_if_vacant

    conflicts = []
    for origin, current, version in reversed(moves):
        try:
            with _hold_source(current, binary=True):
                if not _same_import_file(_import_file(current), version):
                    raise OSError("The moved import file changed.")
                _publish_if_vacant(current, origin)
                if not _same_import_file(_import_file(origin), version):
                    _publish_if_vacant(origin, current)
                    raise OSError("Another writer owns the destination.")
        except (OSError, ValueError):
            conflicts.append(str(current))
    if conflicts:
        raise RecoveryRequired(f"Import recovery needs inspection at {backup.parent}: {conflicts}") from cause


def _copy_file_cancellable(
    source: Path, destination: Path, *, cancellation_event: Any | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
) -> None:
    """Copy in chunks and atomically publish only a fully completed import."""

    total = int(source.stat().st_size)
    completed = 0
    temporary = destination.with_name(f".{destination.name}.{os.getpid()}.{time.time_ns()}.import")
    try:
        with source.open("rb") as reader, temporary.open("xb") as writer:
            while True:
                if cancellation_event is not None and cancellation_event.is_set():
                    raise AssetImportCancelled(f"Import cancelled: {source.name}")
                chunk = reader.read(1024 * 1024)
                if not chunk:
                    break
                writer.write(chunk)
                completed += len(chunk)
                if progress_callback is not None:
                    progress_callback(completed, total)
            writer.flush()
            os.fsync(writer.fileno())
        if cancellation_event is not None and cancellation_event.is_set():
            raise AssetImportCancelled(f"Import cancelled: {source.name}")
        # Preserve source timestamps without copying a depot checkout's read-only
        # flag to the new project file. Only the temporary copy belongs to us.
        stamp = source.stat()
        os.utime(temporary, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        from tech_connector.services.project_edit.publication import _publish_if_vacant
        _publish_if_vacant(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()


def _unique_copy_path(source: Path) -> Path:
    suffix = "".join(source.suffixes)
    stem = source.name[:-len(suffix)] if suffix else source.name
    candidate = source.with_name(f"{stem}_Copy{suffix}")
    index = 2
    while candidate.exists():
        candidate = source.with_name(f"{stem}_Copy_{index}{suffix}")
        index += 1
    return candidate


def _is_json_authored_asset(path: Path) -> bool:
    suffix = path.suffix.casefold()
    return suffix == ".json" or suffix.startswith(".tc")


def _replace_legacy_paths(value: Any, aliases: dict[str, str]) -> tuple[Any, int]:
    if isinstance(value, str):
        replacement = aliases.get(value.replace("\\", "/").casefold())
        return (replacement, 1) if replacement is not None else (value, 0)
    if isinstance(value, list):
        result = []
        count = 0
        for item in value:
            replaced, changes = _replace_legacy_paths(item, aliases)
            result.append(replaced)
            count += changes
        return result, count
    if isinstance(value, dict):
        result = {}
        count = 0
        for key, item in value.items():
            replaced, changes = _replace_legacy_paths(item, aliases)
            result[key] = replaced
            count += changes
        return result, count
    return value, 0
