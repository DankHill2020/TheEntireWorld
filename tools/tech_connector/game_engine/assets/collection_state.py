"""Guard and independently observe the project-scoped Content Browser document."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path


CONTENT_BROWSER_STATE_SCHEMA = "tech_connector.content_browser_state.v1"
SAVE = "save_content_browser_collection"
DELETE = "delete_content_browser_collection"
OPERATIONS = frozenset({SAVE, DELETE})
_REVIEW = ContextVar("garden_collection_review", default=None)


def _location(project_root):
    path = Path(project_root).expanduser().resolve() / ".tech_connector" / "content_browser.json"
    if path.resolve() != path or path.is_symlink() or path.parent.is_symlink():
        raise ValueError("The collection document path was redirected.")
    return path


def _version(data):
    return sha256(data).hexdigest() if data is not None else ""


def _unique_keys(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Ambiguous keys in the collection document.")
    return fields


def _validate(document):
    if (not isinstance(document, dict) or document.get("schema") != CONTENT_BROWSER_STATE_SCHEMA
            or not isinstance(document.get("collections"), list)):
        raise ValueError("Unknown collection document. Review the file before updating it.")
    seen = set()
    for row in document["collections"]:
        name = row.get("name") if isinstance(row, dict) else None
        if (not isinstance(name, str) or not name.strip() or name.casefold() in seen
                or row.get("kind", "static") not in ("static", "dynamic")
                or not isinstance(row.get("query", ""), str)
                or not isinstance(row.get("asset_ids", []), list)
                or not all(isinstance(item, str) and item for item in row.get("asset_ids", []))):
            raise ValueError("Malformed or ambiguous saved collection.")
        seen.add(name.casefold())


def _encode(document):
    return (json.dumps(document, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def load_document(project_root):
    """Read one exact version, distinguishing absent, empty and damaged files."""
    try:
        data = _location(project_root).read_bytes()
    except FileNotFoundError:
        return None, {"schema": CONTENT_BROWSER_STATE_SCHEMA, "collections": []}
    document = json.loads(data, object_pairs_hook=_unique_keys)
    _validate(document)
    return data, document


def read(project_root, params, *, database=None):
    """Observe all persisted fields, including those the writer must leave intact."""
    data, document = load_document(project_root)
    ids = params.get("asset_ids", ())
    if ids:
        if not isinstance(ids, (list, tuple)) or not all(isinstance(key, str) and key for key in ids):
            raise ValueError("Collection members require explicit asset IDs.")
        if database is None:
            from .asset_database_service import AssetDatabase
            with AssetDatabase.read_only_snapshot(_location(project_root).parent / "assets.sqlite3") as snapshot:
                missing = [key for key in set(ids) if snapshot.asset(key) is None]
        else:
            missing = [key for key in set(ids) if database.asset(key) is None]
        if missing:
            raise ValueError("Unknown collection members: " + ", ".join(sorted(missing)))
    return {"exists": data is not None, "sha256": _version(data), "document": document}


def expected(before, params, operation):
    """Compute the requested row delta independently of the browser and its response."""
    method = operation.removeprefix("editor.")
    inputs = {"name", "kind", "asset_ids", "query"} if method == SAVE else {"name"}
    name = params.get("name")
    if (method not in OPERATIONS or set(params) - inputs
            or not isinstance(name, str) or not name.strip()):
        raise ValueError("Unknown or ambiguous collection edit.")
    name = name.strip()
    result = deepcopy(before["document"])
    _validate(result)
    rows = result["collections"]
    index = next((i for i, value in enumerate(rows) if value["name"].casefold() == name.casefold()), None)
    if method == DELETE:
        if index is None:
            raise ValueError("The requested collection does not exist.")
        rows.pop(index)
    else:
        kind = params.get("kind", "static").casefold()
        query = params.get("query", "").strip()
        if kind not in ("static", "dynamic") or (kind == "dynamic" and not query):
            raise ValueError("A valid collection kind and a query for dynamic collections are required.")
        members = params.get("asset_ids", ())
        if not isinstance(members, (list, tuple)) or any(not isinstance(key, str) or not key for key in members):
            raise ValueError("Collection members must be a list of asset IDs.")
        if index is None:
            index = len(rows)
            rows.append({})
        rows[index].update(name=name, kind=kind, query=query, asset_ids=list(dict.fromkeys(members)))
    return {"exists": True, "sha256": _version(_encode(result)), "document": result}


@contextmanager
def guard(project_root, expected_sha256):
    """Bind dispatch to its reviewed version. Nested calls may not replace that version."""
    reviewed = (_location(project_root), expected_sha256)
    parent = _REVIEW.get()
    if parent is not None and reviewed != parent:
        raise ValueError("Collection target changed after review.")
    token = _REVIEW.set(reviewed)
    try:
        yield
    finally:
        _REVIEW.reset(token)


def publish(project_root, before, document):
    """Publish only against the document inspected by the caller, then verify disk bytes."""
    from tech_connector.services.project_edit.publication import write_reviewed_file

    path = _location(project_root)
    reviewed = _REVIEW.get()
    if reviewed is not None and reviewed != (path, _version(before)):
        raise ValueError("Collection changed after review. Refresh it before editing.")
    _validate(document)
    after = _encode(document)
    if before != after:
        write_reviewed_file(path, before, after)
    if _location(project_root).read_bytes() != after:
        raise ValueError("The saved collection document changed during publication.")
