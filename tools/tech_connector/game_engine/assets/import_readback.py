"""Compare new raw and managed imports with the exact source and project state reviewed."""

from __future__ import annotations

from pathlib import Path

from tech_connector.services.state_inspection import _file_identity, _project_target, inspect_project_output

from .asset_batch_readback import Review, _conversion_inputs, _key
from .asset_batch_recovery import StreamedFile
from .asset_database_service import AssetDatabase
from .asset_metadata_service import asset_metadata_path
from .asset_operations_service import _safe_asset_name, validate_fbx_import
from .asset_schema_service import default_asset_properties, merge_asset_properties, merge_import_settings
from .asset_type_registry import builtin_asset_type_registry
from .source_asset_service import INGESTIBLE_SOURCE_TYPES, SourceAssetService, infer_source_provider, infer_source_type, wrapper_extension


class ImportReview(Review):
    """Predict the persisted copy, wrapper, sidecar and links without invoking an importer."""

    def __init__(self, root, method, params, publication=None):
        options = {k: v for k, v in params.items() if k not in {"progress_callback", "cancellation_event"}}
        self._initialize(root, method, options, publication)
        self.shared = None
        self.managed = None
        source = Path(self.params["source_path"]).expanduser()
        if not source.is_absolute():
            source = source.resolve(strict=True)
        source = _project_target(source.parent, str(source))
        self.origin = inspect_project_output(source.parent, str(source))
        stamp = _file_identity(source)
        if stamp is None:
            raise FileNotFoundError(source)
        stream = StreamedFile(source, stamp, self.origin["state"]["sha256"])
        kind = self.params.get("type_id")
        types = builtin_asset_type_registry()
        if method == "ingest_source_asset":
            kind = str(kind or infer_source_type(source)).casefold()
            if kind not in INGESTIBLE_SOURCE_TYPES:
                raise ValueError("The source needs a registered wrapper type.")
        elif method == "import_asset":
            descriptor = types.require(kind) if kind else types.infer(source)
            if descriptor is None or not descriptor.importable:
                raise ValueError("No supported importer for the selected source.")
            kind = descriptor.type_id
        else:
            raise ValueError("Unrecognized import method.")
        self.kind = kind
        if kind in INGESTIBLE_SOURCE_TYPES:
            self._wrapper(stream, wrapper_extension(types.require(kind)))
        else:
            validate_fbx_import(source, kind)
            folder = self.params.get("folder", "Assets")
            self.destination = _project_target(self.root, str(self.root / folder / source.name))
            settings = merge_import_settings(kind, self.params.get("importer_settings") or {})
            metadata = {"import_source": str(source), "import_source_modified_ns": stamp[3], "importer_settings": settings}
            self.documents[self.destination] = ({"type_id": kind, "source_bytes": stream}, metadata, [])
        if self.destination == source or asset_metadata_path(self.destination) == source:
            raise ValueError("The source overlaps the reviewed asset.")
        self.asset_id = _key(self.publication, self.destination)

    def _wrapper(self, stream, extension):
        source = stream.path
        explicit = self.method == "ingest_source_asset"
        folder = Path("Assets/Source" if explicit else self.params.get("folder", "Assets"))
        provider = str(self.params.get("provider") or infer_source_provider(source)).strip().casefold() or "unknown"
        self.provider = provider
        with AssetDatabase.read_only_snapshot(self.database) as db:
            service = SourceAssetService(self.root, db)
            managed = service._managed_destination(source, Path("SourceContent") / provider, stream.sha256)
            self.managed = _project_target(self.root, str(managed))
            name = service._wrapper_name(self.kind, self.params.get("name") or source.stem, folder,
                                         conflict_policy="rename" if explicit else "error", publication=self.publication)
            name = _safe_asset_name(name)
            self.destination = _project_target(self.root, str(self.root / folder / (name + extension)))
            record = db.asset_for_path(self.destination)
            owned = (record is not None and record.asset_id == _key(self.publication, self.destination)
                     and record.metadata.get("created_managed_source") is True)
            if self.managed == self.destination or self.managed == asset_metadata_path(self.destination):
                raise ValueError("A source cannot also be its own wrapper or sidecar.")
            if not self.managed.exists() or owned:
                self.sources[self.managed] = stream
                modified = stream.identity[3]
            else:
                self.shared = inspect_project_output(self.root, str(self.managed))
                if self.shared["state"].get("sha256") != stream.sha256:
                    raise ValueError("The pre-existing managed file has different bytes.")
                modified = self.managed.stat().st_mtime_ns
            properties = default_asset_properties(self.kind)
            evidence = {"provider": provider, "managed_source_path": self.managed.relative_to(self.root).as_posix(),
                        "original_source_path": str(source), "source_hash": stream.sha256,
                        "source_size": stream.identity[2], "source_modified_ns": modified,
                        "source_format": source.suffix.casefold().removeprefix(".")}
            additions = self.params.get("properties" if explicit else "importer_settings") or {}
            if evidence.keys() & additions.keys():
                raise ValueError("Managed source provenance cannot be overridden.")
            properties.update(evidence)
            properties.update(additions)
            properties = merge_asset_properties(self.kind, properties)
            edges = sorted(service._dependency_edges("", properties, source_kind=self.kind))
        self.inputs = _conversion_inputs(self.root, self.database, (key for key, _ in edges))
        if any(value is None for value in self.inputs.values()):
            raise ValueError("Unresolved source wrapper dependency.")
        document = {"schema": f"tech_connector.asset.{self.kind.removeprefix('tc.')}.v1",
                    "type_id": self.kind, "name": name, "properties": properties}
        self.documents[self.destination] = document, {"created_managed_source": bool(self.sources)}, edges

    def vacant(self):
        result = super().vacant()
        if self.shared is not None:
            result["shared"] = self.shared
        return result

    def check_inputs(self):
        path = Path(self.origin["target"])
        if inspect_project_output(path.parent, str(path)) != self.origin:
            raise ValueError("The import source changed after review.")
        if self.shared is not None and inspect_project_output(self.root, str(self.managed)) != self.shared:
            raise ValueError("The reused source changed after review.")
        if _conversion_inputs(self.root, self.database, self.inputs) != self.inputs:
            raise ValueError("An import dependency changed after review.")

    def matches_result(self, result):
        if not isinstance(result, dict):
            return False
        expected = {"asset_id": self.asset_id, "type_id": self.kind, "source_path": self.origin["target"]}
        if self.method == "ingest_source_asset":
            expected.update(provider=self.provider, source_hash=self.origin["state"]["sha256"],
                            source_size=self.origin["state"]["size"], managed_source_path=str(self.managed),
                            wrapper_path=str(self.destination))
        else:
            expected.update(operation="ingest_source" if self.managed else "import",
                            destination_path=str(self.destination))
        return all(result.get(key) == value for key, value in expected.items())
