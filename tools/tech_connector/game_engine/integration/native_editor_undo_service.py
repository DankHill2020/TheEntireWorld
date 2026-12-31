"""Persistent, validated undo checkpoints for native editor operations."""

from __future__ import annotations

import json
import tempfile
import os
from pathlib import Path
import shutil
import time
import uuid
import zipfile
from typing import Any, Mapping

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase, _file_hash, _metadata_hash
from tech_connector.services.project_edit.publication import write_reviewed_file
from tech_connector.game_engine.assets.asset_operations_service import (
    AssetOperationsService,
)


UNDO_SCHEMA = "tech_connector.native_editor_undo.v1"


class NativeEditorUndoJournal:
    """Store recoverable pre-edit asset state inside one engine project."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.root = self.project_root / ".tech_connector" / "native_undo"

    def begin(
        self,
        operation: str,
        arguments: Mapping[str, Any],
    ) -> str:
        """Capture the pre-edit state needed to undo one native operation."""

        token = f"{time.time_ns()}-{uuid.uuid4().hex[:12]}"
        folder = self._folder(token)
        payload_folder = folder / "assets"
        payload_folder.mkdir(parents=True, exist_ok=False)
        before_ids = list(self.database.asset_ids())
        requested_ids = set()

        def collect(value, key=""):
            if isinstance(value, Mapping):
                for field, nested in value.items():
                    collect(nested, str(field))
            elif isinstance(value, (list, tuple)):
                for nested in value:
                    collect(nested, key)
            elif isinstance(value, str) and key.endswith(("_id", "_ids")):
                requested_ids.add(value)

        collect(arguments)
        # Project-wide refactors select existing files by their authored references,
        # not by asset ID. Bind their pre-edit destinations before dispatch.
        steps = (arguments.get("steps", ()) if operation == "native.operation_sequence"
                 else ({"operation": operation, "arguments": arguments},))
        for step in steps:
            if step.get("operation") == "native.rename_project_symbol":
                from tech_connector.game_engine.assets.asset_references import find_asset_references

                params = step["arguments"]
                if not params.get("asset_ids") and params.get("old_name"):
                    requested_ids.update(row["asset_id"] for row in find_asset_references(
                        self.database, params["old_name"]))
        target_ids = self.database.affected_assets(requested_ids.intersection(before_ids))
        snapshots = [row for asset_id in target_ids
                     if (row := self._capture_record(folder, asset_id, "before"))]
        self._write_manifest(folder, {
            "schema": UNDO_SCHEMA,
            "token": token,
            "status": "pending",
            "operation": str(operation),
            "arguments": dict(arguments),
            "created_ns": time.time_ns(),
            "before_asset_ids": before_ids,
            "created_asset_ids": [],
            "snapshots": snapshots,
        })
        return token

    def baseline(self, token: str) -> dict[str, dict[str, Any]]:
        """Return the protected pre-edit identities recorded before dispatch."""
        manifest = self._read_manifest(self._folder(token))
        return {row["asset_id"]: self._snapshot_state(row) for row in manifest["snapshots"]}

    def _source_path(self, path: Path) -> Path:
        if (not path.is_absolute() or path.is_symlink() or path.resolve() != path
                or not path.is_relative_to(self.project_root) or path.is_relative_to(self.root)):
            raise RuntimeError(f"Asset path is outside the project or redirected: {path}")
        return path

    @staticmethod
    def _snapshot_state(row):
        return {key: row[key] for key in (
            "asset_id", "asset_type", "source_path", "content_hash", "sidecar_hash",
            "revision", "metadata_hash", "dependencies",
        )}

    def _asset_state(self, database, asset_id: str) -> dict[str, Any] | None:
        record = database.asset(asset_id)
        if record is None:
            return None
        source = self._source_path(record.source_path)
        sidecar = self._source_path(source.with_name(source.name + ".tcmeta"))
        if (record.status != "ready" or not source.is_file()
                or _file_hash(source) != record.content_hash):
            raise RuntimeError(f"Asset changed outside the database: {asset_id}")
        return {
            "asset_id": record.asset_id, "asset_type": record.asset_type,
            "source_path": str(source), "content_hash": record.content_hash,
            "sidecar_hash": _file_hash(sidecar) if sidecar.exists() else None,
            "revision": record.revision, "metadata_hash": _metadata_hash(record.metadata),
            "dependencies": [list(edge) for edge in database.dependency_edges(asset_id)],
        }

    def expected_state(self, asset_id: str) -> dict[str, Any] | None:
        """Capture a JSON-safe comparison point, including the sidecar and dependency edges."""
        return self._asset_state(self.database, asset_id)

    def assert_unchanged(self, asset_id: str, expected) -> None:
        if self.expected_state(asset_id) != expected:
            raise RuntimeError(f"Asset changed since the recorded operation: {asset_id}")

    def _source_identity(self, database, target):
        from tech_connector.services.state_inspection import _file_identity
        target = self._source_path(Path(target))
        if (target.is_relative_to(self.project_root / ".tech_connector") or database.asset_for_path(target)
                or _file_identity(target.with_name(target.name + ".tcmeta"))):
            raise RuntimeError(f"A generated source acquired another owner: {target}")
        identity = _file_identity(target)
        return list(identity) if identity else None

    def check_sources(self, sources, *, database=None, absent=False):
        """Only a publisher can claim a new loose file. Recheck bytes, owner and incarnation."""
        db = database or self.database
        for path, evidence in sources.items():
            identity = self._source_identity(db, path)
            if absent:
                if identity is not None:
                    raise RuntimeError(f"Concurrent edit at {path}.")
            elif (not identity or identity != evidence["identity"] or _file_hash(Path(path)) != evidence["sha256"]
                  or identity != self._source_identity(db, path)):
                raise RuntimeError(f"A generated source was replaced or edited: {path}")

    def _record_sources(self, manifest, sources):
        confirmed = manifest.get("created_sources", {})
        if any(sources.get(key) != value for key, value in confirmed.items()):
            raise RuntimeError("A previously confirmed generated source changed.")
        if sources:
            self.check_sources(sources)
            manifest["created_sources"] = sources

    def _character_bindings(self, path):
        """Read actual render inputs and pose bindings, independently of a write receipt."""
        # Inspect the persisted manifest itself. Loading a scene upgrades legacy
        # metadata and can allocate gigabytes of unrelated animation buffers.
        with zipfile.ZipFile(path) as archive:
            entries = [item for item in archive.infolist() if item.filename == "manifest.json"]
            if len(entries) != 1 or entries[0].file_size > 32 * 1024 * 1024:
                raise RuntimeError("Cannot establish unique scene bindings.")
            scene = json.loads(archive.read(entries[0]))
        metadata = scene.get("metadata") or {}
        character = metadata.get("default_character") or {}
        geometry = {character.get("geometry")}
        geometry.update(row.get("geometry") for row in character.get("surface_components", ()))
        runtime = metadata.get("runtime_world") or {}
        meshes, textures = set(), set()
        for entity in runtime.get("entities", ()):
            render = entity.get("render") or {}
            meshes.add(render.get("mesh"))
            textures.update(v for key, v in render.items() if key.endswith("_texture"))
        takes = (scene.get("rig_graph") or {}).get("animation") or []
        motions = {(take.get("pose_cache") or {}).get("source") for take in takes}
        directory = self.project_root / "Assets" / "Characters" / "John"
        bindings = {}
        for name, digest in character.get("runtime_sources", {}).items():
            target = self._source_path(directory / name)
            raw = str(target)
            relative = target.relative_to(directory)
            if (name != relative.as_posix() or not (
                    (relative.parent == Path(".") and name.endswith(".obj") and raw in geometry and raw in meshes)
                    or (relative.parent == Path("Textures") and name.endswith(".bmp") and raw in textures)
                    or (relative.parent == Path("Motions") and name.endswith(".pose.f32") and raw in motions))):
                raise RuntimeError(f"Character source has no matching scene binding: {name}")
            bindings[raw] = digest
        references = {(self.project_root / value).resolve()
                      for value in meshes | geometry | textures | motions if value}
        return bindings, references

    def _check_shared_sources(self, database, sources, after):
        """A later level may reuse these loose files without a database dependency edge."""
        if not sources:
            return
        from ..assets.asset_type_registry import builtin_asset_type_registry
        from ..assets.source_asset_service import INGESTIBLE_SOURCE_TYPES, wrapper_extension

        types = builtin_asset_type_registry()
        wrappers = tuple(wrapper_extension(types.require(k)) for k in INGESTIBLE_SOURCE_TYPES)
        kinds = {"tc.level", "tc.skeletal_mesh", "tc.skin_binding"} | INGESTIBLE_SOURCE_TYPES
        owned = {Path(row["source_path"]) for row in after.values() if row["asset_type"] in kinds}
        targets = set(map(Path, sources))
        records = []
        for record in database.list_assets():
            if record.asset_type in kinds:
                records.append(record)
            if record.asset_id in after:
                continue
            batch = record.metadata.get("engine_batch")
            if isinstance(batch, dict):
                for field in ("source", "report"):
                    if batch.get(field) and (self.project_root / batch[field]).resolve() in targets:
                        raise RuntimeError(f"Another asset uses a conversion archive: {record.asset_id}")
            for field in ("animation_source_archive", "import_source"):
                raw = record.metadata.get(field)
                if raw and (self.project_root / raw).resolve() in targets:
                    raise RuntimeError(f"Another asset uses a generated source: {record.asset_id}")
        paths = {row.source_path for row in records}
        meshes = {row.source_path for row in records if row.asset_type == "tc.skeletal_mesh"}
        bindings = {row.source_path for row in records if row.asset_type == "tc.skin_binding"}
        managed = {row.source_path for row in records if row.asset_type in INGESTIBLE_SOURCE_TYPES}
        # A custom level folder does not have to live under Assets. Skip journals and
        # private staging folders, which can contain a still-unpublished level.
        def cannot_inspect(error):
            raise error

        for parent, children, names in os.walk(self.project_root, onerror=cannot_inspect):
            children[:] = [d for d in children if d not in {".tech_connector", ".git"}
                           and not d.startswith((".tc-level-", ".tc-empty-level-"))]
            paths.update(Path(parent) / name for name in names
                         if name.lower().endswith((".tcscene", ".skmesh.tcasset", ".tcskin", ".tcskin.json", *wrappers)))
        for path in paths - owned:
            self._source_path(path)
            if path in managed or path.name.lower().endswith(wrappers):
                properties = json.loads(path.read_bytes())["properties"]
                for field in ("managed_source_path", "original_source_path"):
                    if properties.get(field) and (self.project_root / properties[field]).resolve() in targets:
                        raise RuntimeError(f"Another wrapper uses a managed source: {path}")
                continue
            if path in bindings or path.name.lower().endswith((".tcskin", ".tcskin.json")):
                topology = json.loads(path.read_bytes())["properties"].get("topology") or {}
                raw = topology.get("source")
                references = {(self.project_root / raw).resolve()} if raw else set()
            elif path in meshes or path.name.lower().endswith(".skmesh.tcasset"):
                properties = json.loads(path.read_bytes())["properties"]
                variants = properties.get("presentation_variants") or {}
                geometry = [properties.get("source_geometry"), *(item.get("mesh") for item in variants.values())]
                references = {(self.project_root / raw).resolve() for raw in geometry if raw}
            else:
                _, references = self._character_bindings(path)
            if targets & references:
                raise RuntimeError(f"Another scene or mesh uses a generated character source, directly or through a skin binding: {path}")

    def _check_shared_versions(self, manifest, database):
        for path, version in manifest.get("shared_sources", {}).items():
            if self._source_identity(database, path) != version:
                raise RuntimeError(f"Shared character source acquired a new owner: {path}")

    def _source_snapshots(self, folder, manifest, after):
        """A new mesh or a bound, fingerprinted character in a new level must own each source."""
        sources = manifest.get("created_sources", {})
        if not sources and not manifest.get("shared_sources") and not any(
                "created_managed_source" in row.get("metadata", {}) for row in after.values()):
            return {}
        owners = set()
        archives = {}
        batches = {}
        for key in manifest["created_asset_ids"]:
            row = after[key]
            metadata = row.get("metadata", {})
            if "engine_batch" in metadata:
                batch = metadata["engine_batch"]
                document = self._source_path(Path(row["published_path"]))
                payload = self._snapshot_file(folder, row, "payload").read_bytes()
                if (not isinstance(batch, dict) or json.loads(payload).get("engine_batch") != batch):
                    raise RuntimeError("Conversion ownership no longer matches the saved document.")
                batches.setdefault(batch["publication"], {})[document] = (key, payload)
            if "created_managed_source" in metadata:
                from ..assets.source_asset_service import INGESTIBLE_SOURCE_TYPES

                doc = json.loads(self._snapshot_file(folder, row, "payload").read_bytes())
                props = doc["properties"]
                path = self._source_path(self.project_root / props["managed_source_path"])
                if row["asset_type"] not in INGESTIBLE_SOURCE_TYPES or row["asset_type"] != doc["type_id"]:
                    raise RuntimeError("Managed source does not match its wrapper type.")
                if metadata["created_managed_source"]:
                    entry = sources.get(str(path))
                    if (not entry or entry["sha256"] != props["source_hash"]
                            or entry["identity"][2:4] != [props["source_size"], props["source_modified_ns"]]):
                        raise RuntimeError("Managed source differs from the registered wrapper.")
                    owners.add(str(path))
                else:
                    from tech_connector.services.state_inspection import _file_identity

                    versions = manifest.setdefault("shared_sources", {})
                    current = _file_identity(path)
                    if not current or _file_hash(path) != props["source_hash"]:
                        raise RuntimeError("A reused managed source was changed.")
                    if manifest["status"] == "pending":
                        versions.setdefault(str(path), list(current))
                    if versions.get(str(path)) != list(current):
                        raise RuntimeError("The reused managed source has been replaced.")
            imported = metadata.get("import_source")
            if imported and imported in sources:
                from ..assets.asset_batch_readback import _publication_keys

                source = self._source_path(Path(imported))
                document = self._source_path(Path(row["published_path"]))
                marker = source.parent.name
                evidence = sources[imported]
                if (row["asset_type"] not in {"tc.texture", "tc.static_mesh", "tc.audio_clip"}
                        or source != document.parent / "Source" / marker / document.name
                        or len(marker) != 32 or set(marker) - set("0123456789abcdef")
                        or _publication_keys(marker, [source])[source] != key
                        or row["content_hash"] != evidence["sha256"]
                        or metadata.get("import_source_modified_ns") != evidence["identity"][3]):
                    raise RuntimeError("Imported media does not own the checkpointed source.")
                owners.add(imported)
            archive = metadata.get("animation_source_archive")
            if archive:
                source = self._source_path(Path(archive))
                document = self._source_path(Path(row["published_path"]))
                if (row["asset_type"] not in {"tc.animation_clip", "tc.blend_space", "tc.animation_mask",
                                              "tc.animation_controller"}
                        or source.parent != document.parent / "Source" or source.suffix != ".json"
                        or len(source.stem) != 32 or set(source.stem) - set("0123456789abcdef")
                        or archive not in sources or metadata.get("animation_source_sha256") != sources[archive]["sha256"]):
                    raise RuntimeError("Animation checkpoint does not own the specified source archive.")
                archives.setdefault(source, {})[document] = key
                owners.add(archive)
            if row["asset_type"] == "tc.skeletal_mesh":
                document = json.loads(self._snapshot_file(folder, row, "payload").read_bytes())
                owners.add(document["properties"].get("source_geometry"))
            elif row["asset_type"] == "tc.level":
                bindings, _ = self._character_bindings(self._snapshot_file(folder, row, "payload"))
                for path, digest in bindings.items():
                    if path in sources:
                        if sources[path]["sha256"] != digest:
                            raise RuntimeError(f"Character checkpoint does not match the level: {path}")
                        owners.add(path)
                    elif not Path(path).is_file() or _file_hash(Path(path)) != digest:
                        raise RuntimeError(f"Shared character source changed: {path}")
                    else:
                        from tech_connector.services.state_inspection import _file_identity
                        versions = manifest.setdefault("shared_sources", {})
                        version = list(_file_identity(Path(path)))
                        if path not in versions and manifest["status"] == "pending":
                            versions[path] = version
                        if versions.get(path) != version:
                            raise RuntimeError(f"Shared character source was replaced: {path}")
        if archives:
            from ..assets.asset_batch_readback import _publication_keys
            for source, mapping in archives.items():
                if _publication_keys(source.stem, mapping) != mapping:
                    raise RuntimeError("Animation source does not match its reserved output identities.")
        if batches:
            from ..assets.engine_batch_publication import validate_archives

            saved = {self._source_path(Path(p)): entry for p, entry in sources.items()}

            def archived_bytes(path):
                if path in group:
                    return group[path][1]
                if path not in saved:
                    raise RuntimeError("Conversion references a source outside its checkpoint.")
                entry = saved[path]
                info = {"payload": entry["payload"], "content_hash": entry["sha256"]}
                return self._snapshot_file(folder, info, "payload").read_bytes()

            for marker, group in batches.items():
                mapping = {path: record[0] for path, record in group.items()}
                verified = validate_archives(marker, mapping, archived_bytes)
                owners.update(str(p) for p in verified)
        if not sources.keys() <= owners:
            raise RuntimeError("A generated source is missing its owning asset.")
        return {path: self._snapshot_file(folder, {"payload": item["payload"], "content_hash": item["sha256"]},
                                          "payload") for path, item in sources.items()}

    def _source_transitions(self, folder, manifest, after, database, redo, resuming, was_applied):
        sources = manifest.get("created_sources", {})
        plans = []
        if not redo:
            self._check_shared_sources(database, sources, after)
        snapshots = self._source_snapshots(folder, manifest, after)
        self._check_shared_versions(manifest, database)
        for raw, saved in snapshots.items():
            target = Path(raw)
            identity = self._source_identity(database, target)
            if identity:
                # A crash can land between an exclusive rename and its final receipt.
                # Reuse only the exact staged file, never a byte-identical replacement.
                item = sources[raw]
                if redo and resuming and item.get("staged_identity") == identity[:4]:
                    item["identity"] = identity
                    del item["staged_identity"]
                self.check_sources({raw: item}, database=database)
            if bool(identity) == redo:
                if not resuming:
                    raise RuntimeError(f"Generated source changed before restoration: {target}")
                continue
            if was_applied:
                raise RuntimeError(f"Generated source changed after recovery commit: {target}")
            plans.append((target, None, saved) if redo else (target, saved, None))
        return plans


    def _restore_source(self, folder, manifest, database, target, saved):
        from tech_connector.services.project_edit.publication import _publish_if_vacant
        from tech_connector.services.state_inspection import _file_identity

        raw = str(target)
        evidence = manifest["created_sources"][raw]
        target.parent.mkdir(parents=True, exist_ok=True)
        stage = folder / "assets" / ("redo-" + uuid.uuid4().hex)
        with stage.open("xb") as stream, saved.open("rb") as original:
            shutil.copyfileobj(original, stream)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            # Source documents pin the managed file's timestamp as well as its bytes.
            os.utime(stage, ns=(stage.stat().st_atime_ns, evidence["identity"][3]))
            staged = list(_file_identity(stage)[:4])
            if not staged[1] or _file_hash(stage) != evidence["sha256"]:
                raise RuntimeError("The generated source snapshot changed before publication.")
            evidence["staged_identity"] = staged
            self._write_manifest(folder, manifest)
            self.check_sources({raw: evidence}, database=database, absent=True)
            _publish_if_vacant(stage, target)
            identity = self._source_identity(database, target)
            if not identity or identity[:4] != staged:
                raise RuntimeError(f"The restored file was replaced: {target}")
            evidence["identity"] = identity
            del evidence["staged_identity"]
            self.check_sources({raw: evidence}, database=database)
        finally:
            stage.unlink(missing_ok=True)

    def start_sequence_step(self, token: str, number: int) -> None:
        """Record the dispatch boundary before entering an editor method."""
        folder = self._folder(token)
        manifest = self._read_manifest(folder)
        if (manifest["operation"] != "native.operation_sequence" or manifest["status"] != "pending"
                or manifest.get("in_flight") or not 0 < number <= len(manifest["arguments"]["steps"])
                or number <= manifest.get("last_confirmed_step", 0)):
            raise RuntimeError("Invalid native sequence checkpoint order.")
        manifest["in_flight"] = number
        self._write_manifest(folder, manifest)

    def finish_sequence_step(self, token: str, number: int, *, created, expected_states, created_sources=None) -> None:
        """This step's durable ownership evidence must precede the next write."""
        folder = self._folder(token)
        manifest = self._read_manifest(folder)
        if (manifest.get("in_flight") != number or manifest["status"] != "pending"
                or manifest["operation"] != "native.operation_sequence"):
            raise RuntimeError("The active native sequence changed.")
        original = set(manifest["before_asset_ids"])
        saved = {row["asset_id"] for row in manifest["snapshots"]}
        if (created & original or not created <= expected_states.keys()
                or expected_states.keys() - created - saved
                or not set(manifest["created_asset_ids"]) <= created
                or not set(manifest.get("confirmed_states", {})) <= expected_states.keys()):
            raise RuntimeError("Native changes have incomplete ownership evidence.")
        for asset_id, state in expected_states.items():
            self.assert_unchanged(asset_id, state)
        self._record_sources(manifest, created_sources or {})
        manifest.update(last_confirmed_step=number, confirmed_states=expected_states,
                        created_asset_ids=sorted(created), in_flight=None)
        self._write_manifest(folder, manifest)

    def inspect_interrupted_sequences(self) -> list[dict[str, Any]]:
        """List pending edits without assuming either execution or authority to undo."""
        from tech_connector.services.execution_journal import hold_targets

        reports = []
        with hold_targets({}, self.project_root):
            for folder in sorted(self.root.glob("*")):
                if not folder.is_dir() or folder.is_symlink():
                    continue
                try:
                    manifest = self._read_manifest(self._folder(folder.name))
                    if manifest["operation"] == "native.operation_sequence" and manifest["status"] == "pending":
                        reports.append(self._inspect_sequence(manifest))
                except (KeyError, TypeError, RuntimeError, OSError, ValueError) as exc:
                    reports.append({"token":folder.name, "status":"inspection_required",
                                    "error":type(exc).__name__, "replay_authorized":False})
        return reports

    def _inspect_sequence(self, manifest):
        token = manifest["token"]
        if manifest["operation"] != "native.operation_sequence" or manifest["status"] != "pending":
            raise ValueError("Expected an interrupted native sequence.")
        self._checked_rows(self._folder(token), manifest["snapshots"])
        expected = manifest.get("confirmed_states", {})
        conflicts = []
        for path, evidence in manifest.get("created_sources", {}).items():
            try:
                self.check_sources({path: evidence})
            except (OSError, RuntimeError, ValueError):
                conflicts.append(path)
        for key, state in {**self.baseline(token), **expected}.items():
            try:
                self.assert_unchanged(key, state)
            except RuntimeError:
                conflicts.append(key)
        status = ("conflict" if conflicts else "inspection_required"
                  if manifest.get("in_flight") or not expected else "confirmed_partial")
        return {"token": token, "status":status, "conflicts":sorted(conflicts),
                "in_flight":manifest.get("in_flight"),
                "last_confirmed_step":manifest.get("last_confirmed_step", 0),
                "confirmed_assets":sorted(expected), "replay_authorized":False}

    def prepare_interrupted_undo(self, token: str) -> dict[str, Any]:
        """Finalize the confirmed prefix only. Restoring files remains a separate decision."""
        from tech_connector.services.execution_journal import hold_targets

        with hold_targets({}, self.project_root):
            manifest = self._read_manifest(self._folder(token))
            if self._inspect_sequence(manifest)["status"] != "confirmed_partial":
                raise RuntimeError("Resolve uncertain dispatches or external changes before restoring.")
            return self.commit(token, created=set(manifest["created_asset_ids"]),
                               expected_states=manifest["confirmed_states"],
                               created_sources=manifest.get("created_sources"))

    def commit(self, token: str, *, created=None, expected_states=None, created_sources=None) -> dict[str, Any]:
        """Commit only the changes attributed to this operation, never an inventory delta."""
        folder = self._folder(token)
        manifest = self._read_manifest(folder)
        if manifest.get("status") != "pending":
            raise RuntimeError(f"Undo checkpoint is not pending: {token}")
        before = set(manifest["before_asset_ids"])
        snapshots = {row["asset_id"]: row for row in manifest["snapshots"]}
        created = set(created or ())
        if created & before:
            raise RuntimeError("A claimed creation existed before the operation.")
        if expected_states is None:
            if set(self.database.asset_ids()) - before - created:
                raise RuntimeError("Unattributed creations require explicit review.")
            expected_states = {key: self.expected_state(key) for key in snapshots.keys() | created}
        touched = set(expected_states)
        if touched - snapshots.keys() - created or not created <= touched:
            raise RuntimeError("Incomplete asset checkpoint. Inspect changes before recovery.")
        originals = [row for key, row in snapshots.items() if key in touched]
        post = []
        deleted = []
        for asset_id, expected in expected_states.items():
            self.assert_unchanged(asset_id, expected)
            if expected is None:
                if asset_id in created:
                    raise RuntimeError(f"New asset missing: {asset_id}")
                deleted.append(asset_id)
                continue
            saved = self._capture_record(folder, asset_id, "after")
            if not saved or self._snapshot_state(saved) != expected:
                raise RuntimeError(f"Asset changed during checkpoint: {asset_id}")
            post.append(saved)
        self._record_sources(manifest, created_sources or {})
        if created_sources or any("created_managed_source" in row.get("metadata", {}) for row in post):
            created_sources = created_sources or {}
            manifest["created_sources"] = {}
            for raw, evidence in created_sources.items():
                name = "geometry-" + uuid.uuid4().hex + ".bin"
                shutil.copyfile(raw, folder / "assets" / name)
                manifest["created_sources"][raw] = {**evidence, "payload": name}
            manifest["created_asset_ids"] = sorted(created)
            self._source_snapshots(folder, manifest, {item["asset_id"]: item for item in post})
            self._check_shared_versions(manifest, self.database)
            self.check_sources(created_sources)
        manifest.pop("in_flight", None)
        manifest.pop("confirmed_states", None)
        manifest.update(snapshots=originals, created_asset_ids=sorted(created),
                        deleted_asset_ids=sorted(deleted), after_snapshots=post,
                        status="committed", committed_ns=time.time_ns())
        self._write_manifest(folder, manifest)
        self._prune()
        return self.describe(token)

    def discard(self, token: str) -> None:
        """Discard an uncommitted checkpoint after a failed edit."""

        folder = self._folder(token)
        if folder.is_dir():
            shutil.rmtree(folder)

    def latest(self) -> dict[str, Any] | None:
        """Return the newest committed checkpoint that has not been undone."""

        candidates = []
        for folder in self.root.glob("*"):
            if not folder.is_dir():
                continue
            try:
                manifest = self._read_manifest(folder)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            if manifest.get("status") in {"committed", "undoing"} and self._has_effect(manifest):
                candidates.append(manifest)
        if not candidates:
            return None
        newest = max(candidates, key=lambda row: int(row.get("committed_ns") or 0))
        return self.describe(str(newest["token"]))

    def latest_undone(self) -> dict[str, Any] | None:
        """Return the newest checkpoint eligible for redo."""

        candidates = []
        for folder in self.root.glob("*"):
            if not folder.is_dir():
                continue
            try:
                manifest = self._read_manifest(folder)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            if manifest.get("status") in {"undone", "redoing"} and self._has_effect(manifest):
                candidates.append(manifest)
        if not candidates:
            return None
        newest = max(candidates, key=lambda row: int(row.get("undone_ns") or 0))
        return self.describe(str(newest["token"]))

    def undo(self, token: str = "latest", *, rollback: bool = False) -> dict[str, Any]:
        """Restore a committed checkpoint or finish an interrupted restore."""
        return self._restore(token, redo=False, rollback=rollback)

    def redo(self, token: str = "latest") -> dict[str, Any]:
        """Reapply a checkpoint only when its restored state still matches."""
        return self._restore(token, redo=True)

    @staticmethod
    def _has_effect(manifest):
        return bool(manifest.get("snapshots") or manifest.get("after_snapshots"))

    @staticmethod
    def _snapshot_file(folder, row, component):
        if not row or not row.get(component):
            return None
        directory = folder / "assets"
        path = directory / row[component]
        if (path.parent != directory or path.resolve() != path or not path.is_file()
                or path.is_symlink() or directory.is_symlink()):
            raise RuntimeError("Missing or redirected native checkpoint file.")
        digest = row.get("content_hash" if component == "payload" else "sidecar_hash")
        if not digest or _file_hash(path) != digest:
            raise RuntimeError("Native checkpoint contents differ from the recorded fingerprint.")
        return path

    def _checked_rows(self, folder, rows):
        results = {}
        for row in rows:
            key = row["asset_id"]
            if key in results or not key:
                raise RuntimeError("Ambiguous asset in native checkpoint.")
            canonical = self._source_path(Path(row["source_path"]))
            if self._source_path(Path(row.get("published_path", canonical))) != canonical:
                raise RuntimeError("The checkpoint names a different destination than the registered asset.")
            sidecar = canonical.with_name(canonical.name + ".tcmeta")
            if self._source_path(Path(row.get("published_sidecar", sidecar))) != sidecar:
                raise RuntimeError("The checkpoint sidecar belongs to a different asset.")
            self._snapshot_file(folder, row, "payload")
            self._snapshot_file(folder, row, "sidecar")
            if (not row.get("payload") or bool(row.get("sidecar")) != bool(row.get("sidecar_hash"))
                    or _metadata_hash(row["metadata"]) != row.get("metadata_hash")):
                raise RuntimeError("Missing checkpoint metadata or integrity evidence.")
            results[key] = row
        return results

    @staticmethod
    def _check_dependency_plan(database, new, removed):
        """Validate the prospective graph before publishing even the first file."""
        edges = {}
        for key, row in new.items():
            deps = [tuple(edge) for edge in row["dependencies"]]
            if (any(len(edge) != 2 or not all(isinstance(part, str) for part in edge) for edge in deps)
                    or len(set(deps)) != len(deps)):
                raise RuntimeError("Invalid dependency snapshot.")
            edges[key] = {asset_id for asset_id, _ in deps}

        # Existing assets can have gained references to a restored owner.
        # Walk only its reachable subgraph, using proposed edges for the batch.
        complete, active = set(), set()
        for root in new:
            stack = [(root, False)]
            while stack:
                key, leaving = stack.pop()
                if leaving:
                    active.remove(key)
                    complete.add(key)
                    continue
                if key in complete:
                    continue
                if key in active:
                    raise RuntimeError(f"Restore would create a dependency cycle at {key}.")
                if key not in edges:
                    if key in removed or not database.asset(key):
                        raise RuntimeError(f"Missing asset required for restore: {key}")
                    edges[key] = set(database.dependencies(key))
                active.add(key)
                stack.append((key, True))
                stack.extend((child, False) for child in edges[key])

    @staticmethod
    def _restored_revisions(database, ids):
        # This table is committed atomically with the asset changes. Never infer
        # a successful restore merely because a foreign edit has matching bytes.
        with database._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS native_restored_revisions(
                asset_id TEXT PRIMARY KEY, checkpoint TEXT NOT NULL, actual TEXT NOT NULL,
                original TEXT NOT NULL)""")
            restored = {}
            for key in ids:
                row = db.execute("SELECT checkpoint,actual,original FROM native_restored_revisions "
                                 "WHERE asset_id=?", (key,)).fetchone()
                if row:
                    restored[key] = tuple(row)
            return restored

    def _db_matches(self, database, asset_id, row, *, check_revision=True, lineage=None):
        from tech_connector.services.execution_journal import fingerprint
        record = database.asset(asset_id)
        if not row or not record:
            return not row and record is None
        if check_revision and record.revision != row["revision"]:
            expected = self._snapshot_state(row)
            # Verify both ends of the revision handoff, including the exact
            # identity, content, sidecar, metadata and dependency list.
            actual = {**expected, "revision":record.revision}
            if lineage is None or lineage[1:] != (fingerprint(actual), fingerprint(expected)):
                return False
        return (str(record.source_path) == row["source_path"]
                and record.asset_type == row["asset_type"] and record.status == "ready"
                and record.content_hash == row["content_hash"]
                and _metadata_hash(record.metadata) == row["metadata_hash"]
                and [list(edge) for edge in database.dependency_edges(asset_id)] == row["dependencies"])

    def _restore(self, token, *, redo, rollback=False):
        if token == "latest":
            latest = self.latest_undone() if redo else self.latest()
            if not latest:
                raise RuntimeError("There is no matching native operation to restore.")
            token = latest["token"]
        folder = self._folder(token)
        source, pending, done = (("undone", "redoing", "committed") if redo else
                                 ("committed", "undoing", "undone"))
        if rollback:
            pending, done = "rolling_back", "rolled_back"
        # Serialize all database checks, file publication and dependency restoration.
        # SQLite rolls back an interrupted batch. The persistent pending state lets a
        # new process complete just the file transitions still at their old hashes.
        with self.database.recovery_batch() as database:
            manifest = self._read_manifest(folder)
            if manifest["status"] not in {source, pending} or not self._has_effect(manifest):
                raise RuntimeError(f"Native checkpoint is unavailable for this operation: {token}")
            resuming = manifest["status"] == pending
            before = self._checked_rows(folder, manifest["snapshots"])
            after = self._checked_rows(folder, manifest["after_snapshots"])
            if (set(manifest["created_asset_ids"]) != after.keys() - before.keys()
                    or set(manifest["deleted_asset_ids"]) != before.keys() - after.keys()):
                raise RuntimeError("Incomplete native checkpoint ownership.")
            old, new = (before, after) if redo else (after, before)

            def check_mesh_outputs():
                # Undo keeps derived files in place. Never restore a profile
                # whose retained outputs went missing or changed ownership.
                from ..assets.mesh_lod_readback import inspect_files

                for target in new.values():
                    if target["asset_type"] != "tc.skeletal_mesh":
                        continue
                    payload = json.loads(self._snapshot_file(folder, target, "payload").read_bytes())
                    values = payload.get("properties", {})
                    if not values.get("lod_artifacts"):
                        continue
                    rows, complete = inspect_files(self.project_root, values)
                    if not complete or any(database.asset_for_path(self.project_root / row["path"]) for row in rows):
                        raise RuntimeError("The retained mesh outputs changed. Inspect the LOD files before restoring.")

            check_mesh_outputs()
            ids = old.keys() | new.keys()
            removed = sorted(old.keys() - new.keys())
            from tech_connector.services.execution_journal import fingerprint
            lineage = self._restored_revisions(database, ids)
            if not resuming:
                manifest["transition_id"] = uuid.uuid4().hex
            transition = manifest.get("transition_id")
            if not transition:
                raise RuntimeError("Interrupted restore has no recorded transaction identity. Inspect before continuing.")
            committed = {key for key in ids if lineage.get(key, (None,))[0] == transition}
            if committed and committed != ids:
                raise RuntimeError("Concurrent edit after recovery commit. Review the original checkpoint.")
            was_applied = bool(committed)
            if was_applied and not all(
                self._db_matches(database, key, new.get(key), lineage=lineage.get(key)) for key in ids
            ):
                raise RuntimeError("Database state changed after recovery commit.")
            self._check_dependency_plan(database, new, set(removed))
            plans = []
            destinations = set()
            for key in sorted(ids):
                left, right = old.get(key), new.get(key)
                if not was_applied and not self._db_matches(database, key, left, lineage=lineage.get(key)):
                    raise RuntimeError(f"Database state changed since checkpoint for {key}.")
                if left and right and right["source_path"] != left["source_path"]:
                    raise RuntimeError("Moved assets require explicit path reconciliation.")
                destination = right or left
                path = Path(destination.get("published_path", destination["source_path"]))
                owner = database.asset_for_path(path)
                if path in destinations or (owner and owner.asset_id != key):
                    raise RuntimeError(f"Conflicting asset owner for {path}")
                destinations.add(path)
                if key in removed and set(database.referencers(key)) - ids:
                    raise RuntimeError(f"New references prevent the removal of {key}.")
                for component, target, field in (
                    ("payload", path, "content_hash"),
                    ("sidecar", self._source_path(Path(destination.get(
                        "published_sidecar", path.with_name(path.name + ".tcmeta")))), "sidecar_hash"),
                ):
                    actual = _file_hash(target) if target.exists() else None
                    origin = (left or {}).get(field)
                    wanted = (right or {}).get(field)
                    # Once SQLite committed, a file at its starting hash is a
                    # *new* edit, even if it happens to match a prior snapshot.
                    if was_applied and actual != wanted:
                        raise RuntimeError(f"Concurrent edit after recovery commit at {target}.")
                    if actual != origin and not (resuming and actual == wanted):
                        raise RuntimeError(f"Concurrent edit at {target}. Preserve it and review the checkpoint.")
                    if actual != wanted:
                        plans.append((target, self._snapshot_file(folder, left, component),
                                      self._snapshot_file(folder, right, component)))
            sources = manifest.get("created_sources", {})
            plans.extend(self._source_transitions(folder, manifest, after, database, redo, resuming, was_applied))
            # Preflight the whole set before the first transition. Each write
            # still rechecks the exact bytes under its own file lock.
            from tech_connector.services.project_edit.publication import _hold_source
            for target, prior, _ in plans:
                if prior:
                    with _hold_source(target, binary=True):
                        pass
            if not resuming:
                manifest["status"] = pending
                self._write_manifest(folder, manifest)
            for target, prior, wanted in plans:
                raw = str(target)
                if raw in sources:
                    self.check_sources({raw: sources[raw]}, database=database, absent=redo)
                if raw in sources and redo:
                    self._restore_source(folder, manifest, database, target, wanted)
                else:
                    write_reviewed_file(target, prior.read_bytes() if prior else None,
                                        wanted.read_bytes() if wanted else None)
            self.check_sources(sources, database=database, absent=not redo)
            if not was_applied:
                for key in old:
                    database.set_dependencies(key, ())
                for key in removed:
                    database.unregister_asset(key)
                for key, row in new.items():
                    database.register_asset(row["source_path"], row["asset_type"],
                                            asset_id=key, metadata=row["metadata"])
                for key, row in new.items():
                    database.set_dependencies(key, [tuple(edge) for edge in row["dependencies"]])
            restored_states = {}
            for key in ids:
                observed = self._asset_state(database, key)
                restored_states[key] = observed
                if key in new:
                    if not observed:
                        raise RuntimeError(f"Missing restored asset: {key}")
                    if observed != {**self._snapshot_state(new[key]), "revision":observed["revision"]}:
                        raise RuntimeError(f"Restored contents or dependencies differ for {key}.")
                else:
                    path = Path(old[key]["source_path"])
                    if observed or path.exists() or path.with_name(path.name + ".tcmeta").exists():
                        raise RuntimeError(f"Removed asset still present: {key}")
            if not was_applied:
                with database._transaction() as db:
                    db.executemany("INSERT OR REPLACE INTO native_restored_revisions VALUES(?,?,?,?)",
                                   [(key, transition, fingerprint(restored_states[key]),
                                     fingerprint(self._snapshot_state(new[key]) if key in new else None))
                                    for key in ids])
        # If interrupted between DB commit and the final receipt, the next attempt
        # rechecks committed data instead of issuing the mutation again.
        with self.database.recovery_batch() as database:
            current = self._read_manifest(folder)
            if current["status"] != pending:
                raise RuntimeError("Another process already reconciled the checkpoint.")
            for key in ids:
                state = self._asset_state(database, key)
                if state != restored_states[key]:
                    raise RuntimeError("Asset changed before the recovery receipt was recorded.")
            check_mesh_outputs()
            self.check_sources(sources, database=database, absent=not redo)
            if sources or manifest.get("shared_sources"):
                self._source_snapshots(folder, manifest, after)
                self._check_shared_versions(manifest, database)
                if redo:
                    current["created_sources"] = sources
            manifest = current
            manifest["status"] = done
            manifest[done + "_ns"] = time.time_ns()
            if redo:
                manifest["redone_ns"] = manifest["committed_ns"]
            self._write_manifest(folder, manifest)
        return {"schema": UNDO_SCHEMA, "token": token, "operation": manifest["operation"],
                "status": "redone" if redo else done, "restored_asset_ids": sorted(new),
                "removed_asset_ids": removed, "verified": True}

    def describe(self, token: str) -> dict[str, Any]:
        manifest = self._read_manifest(self._folder(token))
        return {
            "schema": UNDO_SCHEMA,
            "token": str(manifest.get("token") or token),
            "status": str(manifest.get("status") or ""),
            "operation": str(manifest.get("operation") or ""),
            "created_asset_ids": list(manifest.get("created_asset_ids") or []),
            "snapshot_asset_ids": [
                str(row.get("asset_id") or "")
                for row in manifest.get("snapshots") or []
                if isinstance(row, Mapping)
            ],
            "recoverable": self._has_effect(manifest) and manifest["status"] in {"committed", "undoing"},
            "redo_available": self._has_effect(manifest) and manifest["status"] in {"undone", "redoing"},
        }

    def _capture_record(
        self,
        folder: Path,
        asset_id: str,
        prefix: str,
    ) -> dict[str, Any] | None:
        record = self.database.asset(asset_id)
        if not record or not record.source_path.is_relative_to(self.project_root):
            return None
        state = self.expected_state(asset_id)
        # The registry uses case-folded Windows keys. Capture the on-disk
        # spelling separately so redo preserves portable references.
        source = self._source_path(record.source_path).resolve(strict=True)
        basename = prefix + "-" + uuid.uuid4().hex
        row = {**state, "metadata": dict(record.metadata), "published_path": str(source),
               "payload": basename + ".bin", "sidecar": ""}
        shutil.copyfile(source, folder / "assets" / row["payload"])
        if state["sidecar_hash"]:
            row["sidecar"] = basename + ".tcmeta"
            sidecar = self._source_path(source.with_name(source.name + ".tcmeta")).resolve(strict=True)
            row["published_sidecar"] = str(sidecar)
            shutil.copyfile(sidecar, folder / "assets" / row["sidecar"])
        self._checked_rows(folder, [row])
        return row

    def _folder(self, token: str) -> Path:
        if not token or not all(char.isalnum() or char in "-_" for char in token):
            raise ValueError("Invalid native undo token.")
        folder = self.root / token
        if folder.resolve() != folder or folder.parent != self.root.resolve():
            raise ValueError("Native undo token escapes the journal root.")
        return folder

    @staticmethod
    def _read_manifest(folder: Path) -> dict[str, Any]:
        value = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        if (not isinstance(value, dict) or value.get("schema") != UNDO_SCHEMA
                or value.get("token") != folder.name or (folder / "manifest.json").is_symlink()):
            raise ValueError("Invalid native undo manifest.")
        return value

    @staticmethod
    def _write_manifest(folder: Path, value: Mapping[str, Any]) -> None:
        path = folder / "manifest.json"
        with tempfile.NamedTemporaryFile("w", dir=folder, delete=False, encoding="utf-8") as stream:
            temporary = Path(stream.name)
            try:
                json.dump(dict(value), stream, indent=2, sort_keys=True, default=str)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            except BaseException:
                stream.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _prune(self, limit: int = 50) -> None:
        folders = sorted(
            (folder for folder in self.root.iterdir() if folder.is_dir()),
            key=lambda path: path.stat().st_mtime_ns,
            reverse=True,
        )
        for folder in folders[max(1, int(limit)):]:
            if folder.parent == self.root and folder.resolve() == folder:
                try:
                    if self._read_manifest(folder).get("status") in {"committed", "undone", "rolled_back"}:
                        shutil.rmtree(folder)
                except (OSError, ValueError):
                    continue  # Never discard interrupted or unrecognized history.


__all__ = ["NativeEditorUndoJournal", "UNDO_SCHEMA"]
