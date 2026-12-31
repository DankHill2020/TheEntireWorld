"""First-class DCC source ownership, provenance, references, and deterministic manifests."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil as shutil  # Keep the existing import surface for embedded hosts.
import tempfile
from typing import Any, Callable, Mapping, Sequence

from .asset_metadata_service import _write_asset_json
from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties


SOURCE_ASSET_SCHEMA = "tech_connector.source_asset.v1"
SOURCE_MANIFEST_SCHEMA = "tech_connector.source_manifest.v1"
SOURCE_ASSET_TYPES = frozenset({
    "tc.dcc_scene", "tc.dcc_reference", "tc.usd_stage", "tc.geometry_cache",
    "tc.volume_cache", "tc.dependency_manifest", "tc.usd_layer", "tc.asset_variant_set",
    "tc.point_cache", "tc.material_exchange_package", "tc.animation_take_package",
    "tc.dcc_publish_package",
})
INGESTIBLE_SOURCE_TYPES = SOURCE_ASSET_TYPES - {
    "tc.dcc_reference", "tc.dependency_manifest", "tc.asset_variant_set", "tc.dcc_publish_package",
}


def wrapper_extension(descriptor) -> str:
    """Use the registered document extension even if a raw source suffix sorts first."""
    extensions = [suffix for suffix in descriptor.extensions if suffix.endswith(".tcasset")]
    if len(extensions) != 1:
        raise ValueError("A managed source type needs one unambiguous wrapper extension.")
    return extensions[0]


@dataclass(frozen=True)
class SourceAssetIssue:
    severity: str
    code: str
    message: str
    subject: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SourceIngestReceipt:
    asset_id: str
    type_id: str
    source_path: str
    managed_source_path: str
    wrapper_path: str
    source_hash: str
    source_size: int
    provider: str


def infer_source_type(path: str | Path) -> str:
    extension = Path(path).suffix.casefold()
    if extension == ".mtlx":
        return "tc.material_exchange_package"
    if extension in {".usd", ".usda", ".usdc", ".usdz"}:
        return "tc.usd_stage"
    if extension in {".abc", ".mdd", ".pc2", ".mc", ".mcx"}:
        return "tc.geometry_cache"
    if extension in {".vdb", ".nvdb"}:
        return "tc.volume_cache"
    return "tc.dcc_scene"


def infer_source_provider(path: str | Path) -> str:
    extension = Path(path).suffix.casefold()
    return {
        ".ma": "maya", ".mb": "maya", ".blend": "blender", ".hip": "houdini",
        ".hiplc": "houdini", ".hipnc": "houdini", ".max": "3dsmax",
        ".c4d": "cinema4d", ".fbx": "fbx", ".abc": "alembic", ".mdd": "mdd",
        ".pc2": "point_cache", ".usd": "usd", ".usda": "usd", ".usdc": "usd",
        ".usdz": "usd", ".vdb": "openvdb", ".nvdb": "nanovdb",
    }.get(extension, extension.removeprefix(".") or "unknown")


class SourceAssetService:
    """Own DCC inputs without confusing authoring sources with cooked runtime data."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.operations = AssetOperationsService(self.project_root, database)

    def ingest(
        self,
        source_path: str | Path,
        *,
        type_id: str = "",
        provider: str = "",
        name: str = "",
        source_folder: str | Path = "SourceContent",
        asset_folder: str | Path = "Assets/Source",
        folder: str | Path | None = None,
        properties: Mapping[str, Any] | None = None,
        conflict_policy: str = "rename",
        cancellation_event: Any | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> SourceIngestReceipt:
        source = Path(source_path).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(source)
        resolved_type = str(type_id or infer_source_type(source)).casefold()
        if resolved_type not in INGESTIBLE_SOURCE_TYPES:
            raise ValueError(f"{resolved_type or 'Unknown type'} is not an ingestible source asset type.")
        resolved_provider = str(provider or infer_source_provider(source)).strip().casefold() or "unknown"
        from tech_connector.services.state_inspection import _file_identity

        supplied = deepcopy(dict(properties or {}))
        protected = {"provider", "managed_source_path", "original_source_path", "source_hash",
                     "source_size", "source_modified_ns", "source_format"}
        if protected.intersection(supplied):
            raise ValueError("Managed source provenance cannot be supplied as wrapper properties.")
        original = _file_identity(source)
        source_hash = _file_hash(source, cancellation_event=cancellation_event)
        managed = self._managed_destination(source, Path(source_folder) / resolved_provider, source_hash)
        existing = _file_identity(managed)
        if managed.resolve() != managed or _file_identity(source) != original:
            raise OSError("The input or destination changed during source inspection.")
        from .asset_batch_recovery import StreamedFile
        from .asset_batch_readback import _publish
        from .asset_operations_service import AssetImportCancelled, _safe_asset_name
        from .asset_schema_service import merge_asset_properties

        sources = {}
        shared_inputs = ()
        if existing is None:
            sources[managed] = StreamedFile(source, original, source_hash, cancellation_event, progress_callback)
        else:
            if progress_callback is not None:
                progress_callback(existing[2], existing[2])
            if (managed.resolve() != managed or _file_hash(managed, cancellation_event=cancellation_event) != source_hash
                    or _file_identity(managed) != existing or _file_identity(source) != original):
                raise OSError("Managed contents changed before the wrapper could be registered.")
            shared_inputs = (StreamedFile(source, original, source_hash),
                             StreamedFile(managed, existing, source_hash))
        stamp = existing or original
        values = default_asset_properties(resolved_type)
        values.update({
            "provider": resolved_provider, "managed_source_path": self._relative(managed),
            "original_source_path": str(source), "source_hash": source_hash, "source_size": stamp[2],
            "source_modified_ns": stamp[3], "source_format": source.suffix.casefold().removeprefix("."),
        })
        values.update(supplied)
        target_folder = Path(folder) if folder is not None else Path(asset_folder)
        asset_name = _safe_asset_name(self._wrapper_name(
            resolved_type, name or source.stem, target_folder, conflict_policy=conflict_policy,
        ))
        descriptor = self.operations.registry.require(resolved_type)
        destination = self.operations._project_destination(target_folder, asset_name + wrapper_extension(descriptor))
        if managed in (destination, destination.with_name(destination.name + ".tcmeta")):
            raise ValueError("Managed source overlaps its own wrapper.")
        properties = merge_asset_properties(resolved_type, values)
        document = {"type_id": resolved_type, "name": asset_name, "properties": properties,
                    "schema": f"tech_connector.asset.{resolved_type.removeprefix('tc.')}.v1"}
        edges = sorted(self._dependency_edges("", properties, source_kind=resolved_type))
        if any(self.database.asset(key) is None for key, _ in edges):
            raise ValueError("Unresolved dependency in source wrapper.")
        documents = {destination: (document, {"created_managed_source": bool(sources)}, edges)}
        try:
            records = _publish(self.database, documents, None, source_files=sources, shared_inputs=shared_inputs)
        except AssetImportCancelled as exc:
            raise InterruptedError(f"Source ingestion was cancelled: {source.name}") from exc
        wrapper = records[destination]
        receipt = self.operations._creation_receipt(descriptor, wrapper, destination, asset_name)
        return SourceIngestReceipt(
            asset_id=receipt.asset_id, type_id=resolved_type, source_path=str(source),
            managed_source_path=str(managed), wrapper_path=str(destination),
            source_hash=source_hash, source_size=stamp[2], provider=resolved_provider,
        )

    def create_reference(
        self,
        name: str,
        target_source_asset_id: str,
        *,
        namespace: str = "",
        variant: str = "",
        load_mode: str = "loaded",
        overrides: Mapping[str, Any] | None = None,
        folder: str | Path = "Assets/Source/References",
    ):
        target = self._require(target_source_asset_id)
        if target.asset_type not in {"tc.dcc_scene", "tc.usd_stage"}:
            raise ValueError("DCC references must target a DCC Scene or USD Stage asset.")
        receipt = self.operations.create_asset("tc.dcc_reference", name, folder=folder, properties={
            "target_source_asset_id": target_source_asset_id,
            "namespace": str(namespace), "variant": str(variant),
            "load_mode": str(load_mode), "overrides": deepcopy(dict(overrides or {})),
        })
        self.rebuild_dependencies(receipt.asset_id)
        return receipt

    def create_dependency_manifest(
        self,
        name: str,
        root_asset_ids: Sequence[str],
        *,
        strict: bool = True,
        notes: str = "",
        folder: str | Path = "Assets/Source/Manifests",
    ):
        roots = list(dict.fromkeys(str(value) for value in root_asset_ids if str(value)))
        missing = [value for value in roots if self.database.asset(value) is None]
        if missing:
            raise KeyError("Unknown manifest root asset(s): " + ", ".join(missing))
        receipt = self.operations.create_asset("tc.dependency_manifest", name, folder=folder, properties={
            "root_asset_ids": roots, "entries": [], "strict": bool(strict), "notes": str(notes),
        })
        self.rebuild_dependencies(receipt.asset_id)
        self.refresh_manifest(receipt.asset_id)
        return receipt

    def create_variant_set(
        self, name: str, source_asset_id: str, variants: Sequence[Mapping[str, Any]], *,
        selection: str = "", fallback: str = "", folder: str | Path = "Assets/Source/Variants",
    ):
        self._require(source_asset_id)
        rows = [deepcopy(dict(row)) for row in variants]
        names = [str(row.get("name") or "") for row in rows]
        if not rows or any(not value for value in names) or len(names) != len(set(names)):
            raise ValueError("Variants require unique non-empty names.")
        active = str(selection or names[0])
        if active not in names:
            raise ValueError(f"Unknown active variant: {active}")
        receipt = self.operations.create_asset("tc.asset_variant_set", name, folder=folder, properties={
            "source_asset_id": source_asset_id, "selection": active,
            "variants": rows, "fallback": str(fallback or active),
        })
        self.rebuild_dependencies(receipt.asset_id)
        return receipt

    def create_publish_package(
        self, name: str, root_asset_ids: Sequence[str], *, version: str = "1.0.0",
        status: str = "draft", validation_rule_set_asset_id: str = "",
        folder: str | Path = "Assets/Source/Publishes",
    ):
        roots = list(dict.fromkeys(str(value) for value in root_asset_ids if str(value)))
        if not roots:
            raise ValueError("A publish package requires at least one root asset.")
        missing = [value for value in roots if self.database.asset(value) is None]
        if missing:
            raise KeyError("Unknown publish root asset(s): " + ", ".join(missing))
        receipt = self.operations.create_asset("tc.dcc_publish_package", name, folder=folder, properties={
            "root_asset_ids": roots, "version": str(version), "status": str(status),
            "validation_rule_set_asset_id": str(validation_rule_set_asset_id),
        })
        self.rebuild_dependencies(receipt.asset_id)
        return receipt

    @staticmethod
    def _read_source_wrapper(record) -> dict[str, Any]:
        try:
            payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Source asset wrapper is unreadable: {exc}") from exc
        return payload

    def properties(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id)
        payload = self._read_source_wrapper(record)
        values = default_asset_properties(record.asset_type)
        values.update(deepcopy(dict(payload.get("properties") or {})))
        return values

    def update(self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False) -> dict[str, Any]:
        record = self._require(asset_id)
        previous = self._read_source_wrapper(record)
        properties = default_asset_properties(record.asset_type)
        if not replace:
            properties.update(previous.get("properties") or {})
        properties.update(deepcopy(dict(values or {})))
        payload = {
            "schema": SOURCE_ASSET_SCHEMA,
            "type_id": record.asset_type,
            # The database path is case-normalized and may have a compound extension.
            "name": previous.get("name") or record.source_path.name.split(".", 1)[0],
            "properties": properties,
        }
        _write_asset_json(record.source_path, payload)
        self.database.register_asset(
            record.source_path, record.asset_type, asset_id=record.asset_id,
            metadata=record.metadata, dependencies=self._registered_edges(record.asset_id, properties),
        )
        return properties

    def refresh_source(self, asset_id: str, *, cancellation_event: Any | None = None) -> dict[str, Any]:
        record = self._require(asset_id)
        if record.asset_type not in INGESTIBLE_SOURCE_TYPES:
            raise ValueError("Only ingested source assets can refresh managed source state.")
        values = self.properties(asset_id)
        source = self._resolve_managed(values.get("managed_source_path"))
        source_hash = _file_hash(source, cancellation_event=cancellation_event)
        stat = source.stat()
        return self.update(asset_id, {
            "source_hash": source_hash, "source_size": stat.st_size,
            "source_modified_ns": stat.st_mtime_ns,
        })

    def refresh_manifest(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id)
        if record.asset_type != "tc.dependency_manifest":
            raise ValueError("Asset is not a Dependency Manifest.")
        values = self.properties(asset_id)
        closure = self._dependency_closure(values.get("root_asset_ids") or ())
        entries = [{
            "asset_id": item.asset_id, "type_id": item.asset_type,
            "content_hash": item.content_hash, "revision": item.revision,
            "source_path": self._relative(item.source_path),
        } for item in closure]
        return self.update(asset_id, {"entries": entries})

    def validate(self, asset_id: str, *, deep_hash: bool = False) -> list[SourceAssetIssue]:
        record = self._require(asset_id)
        values = self.properties(asset_id)
        issues: list[SourceAssetIssue] = []
        if record.asset_type in INGESTIBLE_SOURCE_TYPES:
            managed_value = str(values.get("managed_source_path") or "")
            if not managed_value:
                issues.append(SourceAssetIssue("error", "missing_source_path", "Managed source path is empty.", "managed_source_path"))
            else:
                try:
                    source = self._resolve_managed(managed_value)
                except (FileNotFoundError, ValueError) as exc:
                    issues.append(SourceAssetIssue("error", "missing_source", str(exc), managed_value))
                else:
                    stat = source.stat()
                    if int(values.get("source_size") or 0) != stat.st_size or int(values.get("source_modified_ns") or 0) != stat.st_mtime_ns:
                        issues.append(SourceAssetIssue("warning", "source_changed", "Managed source changed; refresh provenance before conversion or cook.", managed_value))
                    if deep_hash and str(values.get("source_hash") or "") != _file_hash(source):
                        issues.append(SourceAssetIssue("error", "source_hash_mismatch", "Managed source content does not match its pinned SHA-256.", managed_value))
        for dependency, kind in self._dependency_edges(asset_id, values):
            if self.database.asset(dependency) is None:
                issues.append(SourceAssetIssue("error", "missing_dependency", f"Missing {kind} asset: {dependency}", dependency))
        if record.asset_type == "tc.dcc_reference" and not str(values.get("target_source_asset_id") or ""):
            issues.append(SourceAssetIssue("error", "missing_reference_target", "Reference target is required.", "target_source_asset_id"))
        if record.asset_type == "tc.dependency_manifest" and not list(values.get("root_asset_ids") or ()):
            issues.append(SourceAssetIssue("error", "missing_manifest_roots", "Dependency manifest requires at least one root asset.", "root_asset_ids"))
        if record.asset_type == "tc.asset_variant_set":
            variants = list(values.get("variants") or ())
            names = [str(row.get("name") or "") for row in variants if isinstance(row, Mapping)]
            if not variants or len(names) != len(variants) or any(not value for value in names):
                issues.append(SourceAssetIssue("error", "invalid_variants", "Variant set requires named variants.", "variants"))
            if str(values.get("selection") or "") not in names:
                issues.append(SourceAssetIssue("error", "invalid_selection", "Active selection must name a variant.", "selection"))
        if record.asset_type == "tc.dcc_publish_package" and not list(values.get("root_asset_ids") or ()):
            issues.append(SourceAssetIssue("error", "missing_publish_roots", "Publish package requires at least one root asset.", "root_asset_ids"))
        return issues

    def cook_manifest(self, asset_id: str, *, platform: str = "editor", quality: str = "source") -> DerivedArtifact:
        record = self._require(asset_id)
        issues = self.validate(asset_id, deep_hash=True)
        errors = [item.message for item in issues if item.severity == "error"]
        if errors:
            raise ValueError("Source asset is not publishable: " + " ".join(errors))
        values = self.properties(asset_id)
        dependencies = self._dependency_closure((asset_id,))
        payload = {
            "schema": SOURCE_MANIFEST_SCHEMA, "asset_id": asset_id, "type_id": record.asset_type,
            "platform": str(platform), "quality": str(quality), "properties": values,
            "dependency_closure": [{
                "asset_id": item.asset_id, "type_id": item.asset_type,
                "content_hash": item.content_hash, "revision": item.revision,
                "source_path": self._relative(item.source_path),
            } for item in dependencies],
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(
            asset_id, f"source_manifest:{platform}:{quality}", encoded,
            metadata={"type_id": record.asset_type, "platform": platform, "quality": quality},
            extension=".tcsource",
        )

    def rebuild_dependencies(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        record = self._require(asset_id)
        properties = self.properties(asset_id)
        edges = self._registered_edges(asset_id, properties)
        self.database.register_asset(
            record.source_path, record.asset_type, asset_id=record.asset_id,
            metadata=record.metadata, dependencies=edges,
        )
        return tuple(edges)

    def _dependency_edges(self, asset_id: str, values: Mapping[str, Any], *, source_kind: str = "") -> list[tuple[str, str]]:
        source_kind = source_kind or self._require(asset_id).asset_type
        candidates: list[tuple[str, str]] = []
        if source_kind == "tc.dcc_reference":
            candidates.append((str(values.get("target_source_asset_id") or ""), "source_reference"))
        if source_kind == "tc.dependency_manifest":
            candidates.extend((str(value), "manifest_root") for value in values.get("root_asset_ids") or ())
        if source_kind == "tc.asset_variant_set":
            candidates.append((str(values.get("source_asset_id") or ""), "variant_source"))
            for row in values.get("variants") or ():
                if isinstance(row, Mapping):
                    candidates.append((str(row.get("asset_id") or ""), "variant_option"))
        if source_kind == "tc.dcc_publish_package":
            candidates.extend((str(value), "publish_root") for value in values.get("root_asset_ids") or ())
            candidates.append((str(values.get("validation_rule_set_asset_id") or ""), "validation_rules"))
        for row in values.get("references") or ():
            if isinstance(row, Mapping):
                candidates.append((str(row.get("asset_id") or row.get("source_asset_id") or ""), str(row.get("kind") or "source_reference")))
            else:
                candidates.append((str(row), "source_reference"))
        for value in values.get("discovered_assets") or ():
            candidate = str((value.get("asset_id") or "") if isinstance(value, Mapping) else value)
            candidates.append((candidate, "canonical_derivative"))
        result: list[tuple[str, str]] = []
        seen: set[str] = set()
        for dependency, kind in candidates:
            if dependency and dependency != asset_id and dependency not in seen:
                seen.add(dependency); result.append((dependency, kind))
        return result

    def _registered_edges(self, asset_id: str, values: Mapping[str, Any]) -> list[tuple[str, str]]:
        return [edge for edge in self._dependency_edges(asset_id, values) if self.database.asset(edge[0]) is not None]

    def _dependency_closure(self, roots: Sequence[str]) -> list[Any]:
        pending = list(dict.fromkeys(str(value) for value in roots if str(value)))
        result = []; visited: set[str] = set()
        while pending:
            asset_id = pending.pop(0)
            if asset_id in visited:
                continue
            visited.add(asset_id)
            record = self.database.asset(asset_id)
            if record is None:
                continue
            result.append(record)
            pending.extend(dependency for dependency, _kind in self.database.dependency_edges(asset_id) if dependency not in visited)
        return sorted(result, key=lambda item: item.asset_id)

    def _managed_destination(self, source: Path, folder: Path, source_hash: str) -> Path:
        root = (self.project_root / folder).resolve()
        if not root.is_relative_to(self.project_root):
            raise ValueError("Managed source folder must stay inside the project.")
        destination = root / source.name
        if destination.is_symlink():
            raise ValueError("A managed source cannot be a symbolic link.")
        if not destination.exists() or _file_hash(destination) == source_hash:
            return destination
        index = 2
        while True:
            candidate = root / f"{source.stem}__{index}{source.suffix}"
            if candidate.is_symlink():
                raise ValueError("A managed source cannot be a symbolic link.")
            if not candidate.exists() or _file_hash(candidate) == source_hash:
                return candidate
            index += 1

    def _wrapper_name(self, type_id: str, name: str, folder: Path, *, conflict_policy: str,
                      publication: str = "") -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name).strip()).strip("._") or "Source"
        extension = wrapper_extension(self.operations.registry.require(type_id))
        root = (self.project_root / folder).resolve()
        if not root.is_relative_to(self.project_root):
            raise ValueError("Source asset folder must stay inside the project.")
        def occupied(path):
            if not path.exists():
                return False
            if publication:
                from .asset_batch_readback import _key
                row = self.database.asset_for_path(path)
                if row and row.asset_id == _key(publication, path):
                    return False
            return True

        destination = root / f"{safe}{extension}"
        if not occupied(destination):
            return safe
        policy = str(conflict_policy or "rename").casefold()
        if policy == "error":
            raise FileExistsError(destination)
        if policy in {"replace", "skip"}:
            raise ValueError(f"Source wrapper conflict policy '{policy}' is not yet supported; use rename or error.")
        index = 2
        while occupied(root / f"{safe}__{index}{extension}"):
            index += 1
        return f"{safe}__{index}"

    def _resolve_managed(self, value: Any) -> Path:
        candidate = Path(str(value or ""))
        resolved = (self.project_root / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()
        if not resolved.is_relative_to(self.project_root):
            raise ValueError("Managed source path escapes the project root.")
        if not resolved.is_file():
            raise FileNotFoundError(f"Managed source is missing: {resolved}")
        return resolved

    def _relative(self, path: str | Path) -> str:
        resolved = Path(path).resolve()
        try:
            return resolved.relative_to(self.project_root).as_posix()
        except ValueError:
            return str(resolved)

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None:
            raise KeyError(f"Unknown asset: {asset_id}")
        if record.asset_type not in SOURCE_ASSET_TYPES:
            raise ValueError(f"Asset is not a source/interchange asset: {record.asset_type}")
        return record


def _cancelled(event: Any | None) -> bool:
    return bool(event is not None and callable(getattr(event, "is_set", None)) and event.is_set())


def _file_hash(path: Path, *, cancellation_event: Any | None = None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            if _cancelled(cancellation_event):
                raise InterruptedError("Source ingestion was cancelled.")
            block = stream.read(1024 * 1024)
            if not block:
                return digest.hexdigest()
            digest.update(block)


def _copy_file(
    source: Path,
    destination: Path,
    *,
    cancellation_event: Any | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
    expected_sha256: str = "",
) -> None:
    """Publish an inspected copy without replacing a concurrently acquired name."""
    from tech_connector.services.project_edit.publication import _hold_source, _publish_if_vacant
    from .asset_operations_service import AssetImportCancelled, _copy_file_cancellable, _directory_id

    destination.parent.mkdir(parents=True, exist_ok=True)
    parent = _directory_id(destination.parent)
    with tempfile.TemporaryDirectory(prefix=".tc-ingest-", dir=destination.parent) as directory:
        private = Path(directory) / "source"
        try:
            _copy_file_cancellable(source, private, cancellation_event=cancellation_event,
                                   progress_callback=progress_callback)
        except AssetImportCancelled as exc:
            raise InterruptedError(f"Source ingestion was cancelled: {source.name}") from exc
        with _hold_source(private, binary=True) as handle:
            if expected_sha256 and _file_hash(private, cancellation_event=cancellation_event) != expected_sha256:
                raise OSError("The staged source does not match the reviewed input.")
            if (_directory_id(destination.parent) != parent
                    or not os.path.samestat(os.fstat(handle.fileno()), private.lstat())):
                raise OSError("The managed source folder changed during import.")
            _publish_if_vacant(private, destination)


__all__ = [
    "INGESTIBLE_SOURCE_TYPES", "SOURCE_ASSET_SCHEMA", "SOURCE_ASSET_TYPES",
    "SOURCE_MANIFEST_SCHEMA", "SourceAssetIssue", "SourceAssetService",
    "SourceIngestReceipt", "infer_source_provider", "infer_source_type",
]
