"""Review complete timeline imports and publish each selected set in one transaction."""
from __future__ import annotations

from copy import deepcopy
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Mapping

from tech_connector.services.state_inspection import _project_target

from .asset_batch_readback import (
    Review, _bytes, _conversion_inputs, _hash, _publication_keys, active_review, publish,
)
from .asset_database_service import AssetDatabase
from .asset_operations_service import _safe_asset_name
from .asset_type_registry import builtin_asset_type_registry
from .sequence_asset_service import (
    TRACK_DEFINITIONS, _asset_references, unreal_level_sequence_to_native, validate_sequence,
)


RETRY = "retry_failed_level_sequence_interchange"
IMPORT = "import_level_sequence_interchange"
DEFAULT_FOLDER = "Assets/Cinematics"


def _sources(document):
    rows = document.get("level_sequences", [document])
    if not isinstance(rows, (list, tuple)) or not all(isinstance(row, Mapping) for row in rows):
        raise ValueError("Expected a list of Level Sequence documents.")
    return rows


def failed_ids(previous):
    """Keep a reported name distinct from an external ID with identical spelling."""
    selectors = set()
    for row in previous.get("failed") or ():
        if not isinstance(row, Mapping):
            raise ValueError("A failed entry must identify a sequence.")
        field = "id" if row.get("id") else "name"
        key = row.get(field)
        if not isinstance(key, str) or not key.strip():
            raise ValueError("A failed entry needs a non-empty ID or name.")
        if key != "master_sequence":
            selectors.add((field, key))
    return selectors


def _select(document, retry):
    if retry is None:
        return document
    if not retry:
        raise ValueError("No failed sequences to review.")
    selected = []
    remaining = set(retry)
    for row in _sources(document):
        matches = {(field, str(row.get(field) or "")) for field in ("id", "name")} & retry
        if not matches:
            continue
        if len(matches) != 1 or not matches <= remaining:
            raise ValueError("Each failed selector must identify exactly one source.")
        remaining -= matches
        selected.append(row)
    if remaining:
        raise ValueError("No matching sequence for " + ", ".join(f"{k}={v}" for k, v in sorted(remaining)))
    return {"level_sequences": selected}


def preflight(document):
    """Check the source timeline. Project link checks run against the destination registry."""
    rows = []
    seen = set()
    for index, source in enumerate(_sources(document)):
        values = unreal_level_sequence_to_native(source)
        issues = [{"severity": issue.severity, "code": issue.code, "message": issue.message, "path": issue.path}
                  for issue in validate_sequence(values)]
        identifier = str(source.get("id") or "")
        if identifier and identifier in seen:
            issues.append({"severity": "error", "code": "duplicate_sequence_id",
                           "message": "Sequence IDs must be unique within an import.", "path": "id"})
        seen.add(identifier)
        if not source.keys() & {"tracks", "bindings", "playback_start", "playback_end", "display_rate", "markers", "folders"}:
            issues.append({"severity": "error", "code": "missing_timeline",
                           "message": "No timeline fields in the sequence document.", "path": "level_sequences"})
        for track in values["tracks"]:
            if track["type"] == "camera_cut" and any(
                    not section.get("asset_id") and not track.get("binding_id") for section in track["sections"]):
                issues.append({"severity": "error", "code": "missing_camera_binding",
                               "message": "Camera cuts require a binding.", "path": "tracks"})
        for key in ("tick_resolution", "playback_end"):
            if key in source and int(source[key]) <= 0:
                issues.append({"severity": "error", "code": "invalid_" + key,
                               "message": "Supply a positive tick resolution and playback end.", "path": key})
        rows.append({"index": index, "name": str(source.get("name") or f"ImportedSequence_{index}"),
                     "values": values, "issues": issues,
                     "valid": not any(item["severity"] == "error" for item in issues)})
    return {"schema": "tech_connector.level_sequence_interchange_preflight.v1", "sequences": rows,
            "sequence_count": len(rows), "valid": bool(rows) and all(row["valid"] for row in rows)}


def _external_types(values, local, required):
    """Resolve nested sequences without treating camera binding IDs as project assets."""
    def require(key, types):
        if not key:
            return
        if not isinstance(key, str):
            raise ValueError("Timeline references must be asset IDs.")
        if types:
            required[key] = required.get(key, set(types)).intersection(types)

    for row in values["bindings"]:
        require(row.get("skeleton_asset_id"), {"tc.skeleton"})
    require(values["render_settings"].get("render_queue_preset_asset_id"), {"tc.render_queue_preset"})
    for track in values["tracks"]:
        kind = track["type"]
        if kind == "camera_cut":
            continue
        types = TRACK_DEFINITIONS[kind].get("asset_types", ())
        for section in track.get("sections") or ():
            key = section.get("asset_id")
            if kind == "sub_sequence" and key in local:
                section["asset_id"] = local[key]
            else:
                require(key, types)


class SequenceImportReview(Review):
    """Derive expected files and external revisions without invoking any editor write."""

    def __init__(self, root, method, params, publication=None, database=None):
        self._initialize(root, method, params, publication, database)
        if method not in {IMPORT, RETRY}:
            raise ValueError("Unknown sequence import.")
        retry = failed_ids(self.params["previous_result"]) if method == RETRY else None
        document = _select(self.params["document"], retry)
        preview = preflight(document)
        if not preview["valid"]:
            raise ValueError("Level Sequence interchange preflight failed; no assets were created.")
        folder = self.root / Path(self.params.get("folder", DEFAULT_FOLDER))
        suffix = builtin_asset_type_registry().require("tc.level_sequence").extensions[0]
        paths = [_project_target(self.root, str(folder / (_safe_asset_name(row["name"]) + suffix)))
                 for row in preview["sequences"]]
        if len({str(p).casefold() for p in paths}) != len(paths):
            raise ValueError("Different sequence rows would occupy the same asset path.")
        keys = _publication_keys(self.publication, paths)
        by_key = {key: path for path, key in keys.items()}
        local = {str(row["id"]): keys[path] for row, path in zip(_sources(document), paths)
                 if row.get("id") and not str(row["id"]).startswith("tc.asset.")}
        required = {}
        external = set()
        graph = TopologicalSorter()
        assets = []
        documents = {}
        for row, path in zip(preview["sequences"], paths):
            values = deepcopy(row["values"])
            _external_types(values, local, required)
            references = _asset_references(values)
            external.update(key for key in references if key not in by_key)
            graph.add(path, *(by_key[key] for key in references if key in by_key))
            payload = {"schema": "tech_connector.asset.level_sequence.v1", "type_id": "tc.level_sequence",
                       "name": _safe_asset_name(row["name"]), "properties": values}
            documents[path] = payload, {}, [(key, "sequence_reference") for key in references]
            assets.append({"asset_id": keys[path], "path": str(path), "name": row["name"], "issues": row["issues"]})

        # Preserve request order in the receipt, but persist children before parents.
        self.documents = {path: documents[path] for path in graph.static_order()}
        self.inputs = _conversion_inputs(self.root, self.database, sorted(external | local.keys()))
        with AssetDatabase.read_only_snapshot(self.database) as db:
            if any(self.inputs[key] is not None or db.asset(key) is not None for key in local):
                raise ValueError("A sequence ID is ambiguous with an existing project asset.")
            for key in external:
                record = db.asset(key)
                if self.inputs[key] is None or record is None or record.status != "ready":
                    raise ValueError(f"Unresolved sequence dependency: {key}")
                if key in required and record.asset_type not in required[key]:
                    raise ValueError(f"Incompatible sequence dependency: {key}")
        self.conversion = {"schema": "tech_connector.level_sequence_interchange_import.v1", "status": "created",
                           "asset_ids": [row["asset_id"] for row in assets], "assets": assets, "preflight": preview}
        if retry:
            self.conversion.update(schema="tech_connector.level_sequence_interchange_retry.v1", status="retried",
                                   retried_ids=sorted(str(row.get("id") or row["name"]) for row in _sources(document)))
        self._approved = _hash(_bytes([self.expected(), self.conversion]))


def import_sequences(api, document, folder, previous=None):
    """Assemble the whole batch again from the actual call before acquiring any output."""
    method = IMPORT if previous is None else RETRY
    params = {"document": document, "folder": folder}
    if previous is not None:
        params["previous_result"] = previous
    review = active_review(method, api.project_root)
    batch = SequenceImportReview(api.project_root, method, params, review.publication if review else None,
                                 api.database.database_path)
    if review is None:
        review = batch
    elif review.inputs != batch.inputs or not review.matches_result(batch.conversion):
        raise ValueError("The selected sequence set or its inputs changed after review.")
    with review.guard():
        records = publish(api.database, batch.documents)
    service = api.sequence.operations
    descriptor = service.registry.require("tc.level_sequence")
    with service.undo_group("Import Level Sequences"):
        for path, record in records.items():
            service._creation_receipt(descriptor, record, path, batch.documents[path][0]["name"])
    return batch.conversion
