"""Inspect and publish one complete, reviewed Garden export package.

Neither the exporter's file list nor its receipt is evidence. Resolve the
requested graph from committed records and independently measure every file.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

from ..integration.manifest_readback import _digest, _project_path, _redirected, _unique_fields
from .asset_conversion_service import plan_asset_conversion
from .asset_database_service import AssetDatabase


_CURRENT = ContextVar("reviewed_asset_export", default=None)
_MANIFEST = "tech_connector_export.json"


def current_export():
    return _CURRENT.get()


def _options(params, operation):
    ids = params["asset_ids"]
    if operation.removeprefix("editor.") == "execute_bulk_asset_operation":
        if params.get("operation") != "export":
            raise ValueError("Only the export branch produces a portable package.")
        params = params.get("options") or {}
    if (not isinstance(ids, (list, tuple)) or not ids or any(
            not isinstance(key, str) or not key.strip() for key in ids)):
        raise ValueError("Review explicit asset IDs for a portable package.")
    return (list(dict.fromkeys(ids)), str(params["destination"]), (params.get("target") or "generic").casefold(),
            params.get("include_dependencies", True), params.get("require_ready", False))


def _ordered_ids(database, selected, include_dependencies):
    """Iterative postorder, checked again inside the full asset snapshot."""
    pending = [(key, False) for key in reversed(selected)]
    seen = set()
    ordered = []
    while pending:
        key, visited = pending.pop()
        if visited:
            ordered.append(key)
        elif key not in seen:
            seen.add(key)
            pending.append((key, True))
            if include_dependencies:
                pending.extend((child, False) for child in reversed(database.dependencies(key)))
    return ordered


def _as_json(value):
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False).replace("\n", os.linesep).encode("utf-8")


def _bytes(data):
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def _requirements(root, options):
    from tech_connector.services.state_inspection import _asset_view, inspect_project_output
    from .asset_export_service import adapter_source

    selected, destination, provider, closed, strict = options
    database = _project_path(root, root / ".tech_connector" / "assets.sqlite3")
    with AssetDatabase.read_only_snapshot(database) as snapshot:
        ordered = _ordered_ids(snapshot, selected, closed)
    files, rows, blockers, revisions = {}, [], [], []
    with _asset_view(database, ordered) as (snapshot, initial):
        if ordered != _ordered_ids(snapshot, selected, closed):
            raise ValueError("Export dependencies changed during review.")
        for key in ordered:
            record, edges, _, sidecar = initial[key]
            source = _project_path(root, record.source_path)
            if source.is_relative_to(destination):
                raise ValueError("An export cannot contain its own source.")
            relative = "Content/" + source.relative_to(root).as_posix()
            result = inspect_project_output(root, str(source))
            if record.content_hash != result["state"].get("sha256"):
                raise ValueError("Refresh the export source before reviewing it.")
            files[relative] = result["state"]
            meta_revision = None
            if sidecar:
                path = _project_path(root, str(source) + ".tcmeta")
                raw = bytearray()
                meta = inspect_project_output(root, str(path), capture=raw)
                identity = json.loads(raw, object_pairs_hook=_unique_fields)
                if identity["asset_id"] != key or identity["type_id"] != record.asset_type:
                    raise ValueError("The export source metadata belongs to another asset.")
                files[relative + ".tcmeta"] = meta["state"]
                meta_revision = meta["revision"]
            elif record.metadata.get("metadata_sidecar"):
                raise ValueError("The registered asset metadata is missing.")
            revisions.append((key, edges, result["revision"], meta_revision))
            plan = plan_asset_conversion(record.asset_type, source, provider)
            if not plan.ready:
                blockers.append(f"{key} ({record.asset_type}): {plan.reason}")
            rows.append({"asset_id": key, "source": relative, "type_id": record.asset_type,
                         "revision": record.revision, "content_hash": record.content_hash,
                         "dependencies": [child for child, _ in edges], "metadata": record.metadata,
                         "interchange_ready": plan.ready and plan.mode == "direct_import",
                         "conversion": plan.to_dict()})

    if strict and blockers:
        raise ValueError("Unresolved conversion requirements in a conversion-ready export.")
    if len(files) != len(rows) + sum(item[3] is not None for item in revisions):
        raise ValueError("Two export inputs share an output.")
    summary = {"ready": len(rows) - len(blockers), "blocked": len(blockers),
               "modes": dict(Counter(row["conversion"]["mode"] for row in rows))}
    manifest = {"schema": "tech_connector.export_package.v2", "target": provider, "project": root.name,
                "requested_asset_ids": selected, "dependency_closed": closed, "conversion_ready": not blockers,
                "conversion_summary": summary, "assets": rows}
    report = {"schema": "tech_connector.asset_export_conversion_report.v1", "target": provider,
              "ready": not blockers, "summary": summary, "blockers": blockers,
              "assets": [{"asset_id": row["asset_id"], **row["conversion"]} for row in rows]}
    files[_MANIFEST] = _bytes(_as_json(manifest))
    files["conversion_report.json"] = _bytes(_as_json(report))
    adapter = adapter_source(provider, rows)
    if adapter:
        name, source_text = adapter
        files[name] = _bytes(source_text.replace("\n", os.linesep).encode("utf-8"))
    if len({name.casefold() for name in files}) != len(files):
        raise ValueError("Ambiguous export paths.")
    return _digest(files), _digest(revisions)


def _directory(path):
    """Capture names and physical file revisions without following links."""
    result = {}
    folders = [path]
    while folders:
        parent = folders.pop()
        info = parent.lstat()
        if _redirected(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError("The export destination is not a regular directory.")
        children = list(parent.iterdir())
        if not children:
            raise ValueError("Unexpected empty directory in export.")
        for child in children:
            info = child.lstat()
            if _redirected(info):
                raise ValueError("An export cannot include links.")
            if stat.S_ISDIR(info.st_mode):
                folders.append(child)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                result[child.relative_to(path).as_posix()] = (
                    info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)
            else:
                raise ValueError("Invalid export package entry.")
    return result


def _observed(root, target):
    from tech_connector.services.state_inspection import inspect_project_output

    identities = _directory(target)
    files = {}
    publication_id = None
    for name in identities:
        data = bytearray() if name == _MANIFEST else None
        row = inspect_project_output(root, str(target / name), capture=data)
        if data is not None:
            manifest = json.loads(data, object_pairs_hook=_unique_fields)
            if data != _as_json(manifest):
                raise ValueError("Export manifest serialization differs from the reviewed format.")
            publication_id = manifest.pop("publication_id", None)
            files[name] = _bytes(_as_json(manifest))
        else:
            files[name] = row["state"]
    if identities != _directory(target):
        raise ValueError("Export files changed while reading them.")
    return _digest(files), publication_id, _digest(identities)


def require_vacant(project_root, params, operation):
    """Refuse an occupied destination before inspecting anyone else's files."""
    root = Path(project_root).resolve(strict=True)
    if os.path.lexists(_project_path(root, _options(params, operation)[1])):
        raise ValueError("Review a new export destination.")


def read(project_root, params, operation):
    root = Path(project_root).resolve(strict=True)
    options = _options(params, operation)
    target = _project_path(root, options[1])
    if not target.parent.is_dir() or not all(type(value) is bool for value in options[3:]):
        raise ValueError("Review the export settings and an existing parent directory.")
    required, sources = _requirements(root, options)
    state = {"path": str(target), "inputs": sources, "required": required, "exists": False,
             "content": None, "publication_id": None, "sha256": None}
    if os.path.lexists(target):
        content, marker, version = _observed(root, target)
        state.update(exists=True, content=content, publication_id=marker, sha256=version)
    return state


def expected(before, publication_id):
    if before["exists"]:
        raise ValueError("A reviewed export requires a new destination. Inspect the existing folder first.")
    return {"path": before["path"], "inputs": before["inputs"], "required": before["required"],
            "exists": True, "content": before["required"], "publication_id": publication_id}


def _publish_directory(stage, destination):
    """The rename itself must refuse even a newly created, empty destination."""
    if os.name == "nt":
        os.rename(stage, destination)
        return
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    src, dest = os.fsencode(stage), os.fsencode(destination)
    if sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        result = libc.renameat2(-100, src, -100, dest, 1)  # RENAME_NOREPLACE
    elif sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        result = libc.renamex_np(src, dest, 4)  # RENAME_EXCL
    else:
        raise OSError("Exclusive directory publication is unavailable.")
    if result:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(destination))


class _Publication:
    def __init__(self, project_root, params, operation, original, publication_id):
        self.root = Path(project_root).resolve(strict=True)
        self.params = params
        self.operation = operation
        self.options = _options(params, operation)
        self.original = original
        self.required = expected(original, publication_id)
        self.used = False

    def require_match(self, method, params):
        if self.operation != "editor." + method or _options(params, self.operation) != self.options:
            raise ValueError("The reviewed package belongs to another operation or request.")

    def publish(self, service, asset_ids, destination, target, closed, strict):
        options = self.options
        values = (list(dict.fromkeys(asset_ids)), str(destination), (target or 'generic').casefold(), closed, strict)
        if (self.used or service.project_root != self.root or values != options
                or service.database.database_path != self.root / ".tech_connector" / "assets.sqlite3"):
            raise ValueError("Attempted to redirect or repeat the reviewed export.")
        self.used = True
        path = _project_path(self.root, destination)
        marker = self.required["publication_id"]
        with tempfile.TemporaryDirectory(prefix=".tc-export-", dir=path.parent) as folder:
            stage = Path(folder) / "payload"
            receipt = service._export_package(options[0], stage, *options[2:], publication_id=marker)
            actual, publication_id, staged_identity = _observed(self.root, stage)
            if actual != self.required["content"] or publication_id != marker:
                raise ValueError("The staged export differs from the reviewed source inventory.")
            if read(self.root, self.params, self.operation) != self.original:
                raise ValueError("Export sources or destination changed before publication.")
            if _digest(_directory(stage)) != staged_identity:
                raise ValueError("The staged export changed during verification.")
            _publish_directory(stage, path)
        return replace(receipt, destination=path, manifest_path=path / _MANIFEST,
                       conversion_report_path=path / "conversion_report.json")

    def confirm(self):
        measured = read(self.root, self.params, self.operation)
        measured.pop("sha256")
        if not self.used or measured != self.required:
            raise ValueError("The published inventory or its source data changed.")


@contextmanager
def guard(project_root, params, operation, original, publication_id):
    if current_export() is not None:
        raise ValueError("An export cannot consume another export's review.")
    token = _CURRENT.set(_Publication(project_root, params, operation, original, publication_id))
    try:
        yield
    finally:
        _CURRENT.reset(token)
