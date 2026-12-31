"""Project-local Unreal rollback receipts and non-destructive asset recovery.

The journal is an index, not an undo command. A write first reserves its
inputs on disk. Only an observed save earns a separate completion record.
An interrupted reservation never authorizes another save.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from uuid import uuid4


def _root(paths, name):
    value = getattr(paths, name)()
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Unreal did not supply a project directory.")
    if not Path(value).is_absolute():
        value = paths.convert_relative_path_to_full(value)
    path = Path(os.path.abspath(value))
    if path.resolve() != path or path.is_symlink():
        raise ValueError("The project directory was redirected.")
    return path


def _journal_path() -> Path:
    import unreal

    path = _root(unreal.Paths, "project_saved_dir") / "AIStudioBridge" / "rollback_journal.jsonl"
    if path.resolve() != path or path.is_symlink():
        raise ValueError("The rollback journal was redirected.")
    return path


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _token():
    return f"rollback:{_utc_timestamp()}:{uuid4().hex[:8]}"


def _encode(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _digest(value):
    return hashlib.sha256(_encode(value)).hexdigest()


def _append(entry: dict) -> dict:
    payload = {
        **entry,
        "token": entry.get("token") or _token(),
        "created_at": entry.get("created_at") or datetime.now(timezone.utc).isoformat(),
    }
    path = _journal_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    row = _encode(payload) + b"\n"
    with path.open("ab", buffering=0) as handle:
        if handle.write(row) != len(row):
            raise OSError("Incomplete rollback journal write.")
        os.fsync(handle.fileno())
    if _entry(payload["token"]) != payload:
        raise OSError("Rollback journal changed during registration.")
    return payload


def _read_entries() -> list[dict]:
    path = _journal_path()
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            item = None
        if not isinstance(item, dict):
            raise ValueError("Corrupt rollback journal. Inspect the saved entries before retrying.")
        rows.append(item)
    return rows


def _entry(token):
    if not isinstance(token, str) or not re.fullmatch(r"rollback:[0-9]{8}T[0-9]{6}Z:[0-9a-f]{8}", token):
        raise ValueError("An explicit rollback journal token is required.")
    matches = [row for row in _read_entries() if row.get("token") == token]
    if len(matches) != 1:
        raise ValueError("No unique journal entry for that token.")
    return matches[0]


def _claim_path(name):
    path = _journal_path().parent / "RollbackEvidence" / name
    if path.resolve() != path or path.is_symlink():
        raise ValueError("Rollback evidence was redirected.")
    return path


def _new_file(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(_encode(value))
        stream.flush()
        os.fsync(stream.fileno())


def _verify_claim(path, value):
    if path.resolve() != path or path.is_symlink() or path.read_bytes() != _encode(value):
        raise OSError("Rollback evidence changed during publication.")


def _sealed(row):
    path = _claim_path(_digest(row["token"]) + ".commit")
    _verify_claim(path, {"entry": _digest(row)})
    claim = _claim_path(_digest(row["request"]) + ".intent")
    _verify_claim(claim, {"token": row["token"], "request": row["request"]})


def latest():
    """Read the journal. A seal records a past commit, never the current asset state."""
    try:
        entries = _read_entries()
        path = str(_journal_path())
        if not entries:
            return json.dumps({"ok": False, "journal_path": path, "lookup_only": True,
                               "status": "no_rollback_journal",
                               "message": "No rollback journal entries are available for this project."}, indent=2)
        row = entries[-1]
        try:
            _sealed(row)
            committed = _entry(row["token"]) == row
        except (KeyError, ValueError, OSError, TypeError):
            committed = False
        return json.dumps({"ok": True, "journal_path": path, "status": "latest_rollback_entry",
                           "lookup_only": True, "entry": row, "committed": committed}, indent=2)
    except (ImportError, OSError, ValueError, AttributeError, RuntimeError, TypeError) as exc:
        return json.dumps({"ok": False, "status": "inspection_required", "error": str(exc)}, indent=2)

def _package(value):
    if not isinstance(value, str):
        raise ValueError("A project asset path is required.")
    package, dot, suffix = value.partition(".")
    if (not re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+", package)
            or dot and suffix != package.rsplit("/", 1)[1]):
        raise ValueError("Expected a single /Game package or matching object path.")
    return package


def _file(ue, package):
    root = _root(ue.Paths, "project_content_dir")
    path = root.joinpath(*_package(package).split("/")[2:]).with_suffix(".uasset")
    if not root.is_dir() or path.resolve() != path or path.is_symlink():
        raise ValueError("Expected an unredirected content path.")
    for suffix in (".umap", ".uexp", ".ubulk", ".uptnl"):
        companion = path.with_suffix(suffix)
        if companion.exists() or companion.is_symlink():
            raise ValueError("Only standalone asset packages are supported.")
    return path


def _file_version(path):
    def stamp(info):
        if not stat.S_ISREG(info.st_mode) or not info.st_ino or not info.st_size or info.st_nlink != 1:
            raise ValueError("The asset needs a unique, nonempty package file.")
        return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]

    before = stamp(path.lstat())
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        # On Windows the handle's ctime can denote last change while a path
        # stat returns creation time. Check both independently across the read.
        opened = stamp(os.fstat(stream.fileno()))
        if opened[:4] != before[:4]:
            raise OSError("Asset changed before reading.")
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        if stamp(os.fstat(stream.fileno())) != opened or stamp(path.lstat()) != before:
            raise OSError("Asset changed while reading.")
    return {"stamp": before, "sha256": digest.hexdigest()}


def _class_path(asset, path):
    name = path.rsplit("/", 1)[1]
    if not asset or asset.get_name() != name or asset.get_path_name() != path + "." + name:
        raise ValueError("Unreal resolved a different object or a redirector.")
    kind = asset.get_class().get_path_name()
    if not kind or kind.endswith((".ObjectRedirector", ".World")):
        raise ValueError("Unsupported snapshot class.")
    return kind


def _measure(ue, path, expected=None):
    library = ue.EditorAssetLibrary
    file = _file(ue, path)
    if not file.is_file() or library.does_asset_exist(path) is not True:
        raise ValueError(f"Missing saved package or registration for {path}.")
    asset = library.load_asset(path)
    kind = _class_path(asset, path)
    if expected is not None and asset is not expected:
        raise ValueError("The asset handle changed during the operation.")
    package = asset.get_outermost()
    if package.get_name() != path:
        raise ValueError("The object belongs to a different package.")
    if hasattr(package, "is_dirty"):
        clean = package.is_dirty() is False
    else:
        dirty = ue.EditorLoadingAndSavingUtils.get_dirty_content_packages()
        clean = dirty is not None and all(item.get_path_name() != path for item in dirty)
    if not clean:
        raise ValueError("Save the existing asset before requesting rollback protection.")
    return asset, {"package": path, "class": kind, "file": str(file), **_file_version(file)}


def _vacant(ue, target):
    if _file(ue, target).exists() or ue.EditorAssetLibrary.does_asset_exist(target) is not False:
        raise FileExistsError("Destination occupied. Existing work will not be replaced.")


def _duplicate(ue, source, target, check):
    """Use Unreal's duplicate-to-vacancy API. Never remove a destination to make room."""
    library = ue.EditorAssetLibrary
    check()
    _vacant(ue, target)
    copy = library.duplicate_asset(source["package"], target)
    if _class_path(copy, target) != source["class"]:
        raise ValueError("Unexpected duplicate class.")
    check()
    file = _file(ue, target)
    if file.exists():
        raise FileExistsError("A file appeared before save. Inspect the destination.")
    if library.load_asset(target) is not copy:
        raise ValueError("Unreal no longer owns the prepared duplicate.")
    if file != _file(ue, target) or file.exists():
        raise FileExistsError("Destination changed during the ownership check.")
    if library.save_asset(target, only_if_is_dirty=False) is not True:
        raise OSError("Unreal could not save the duplicate. Inspect the destination before retrying.")
    proof = _measure(ue, target, copy)[1]
    check()
    return copy, proof


def _publish(ue, request, source, asset, target, fields, verify_origin):
    """The exclusive intent survives loss of the connection and blocks unsafe replay."""
    claim = _claim_path(_digest(request) + ".intent")
    token = _token()
    owner = {"token": token, "request": request}
    if any(row.get("token") == token for row in _read_entries()):
        raise ValueError("Rollback token is already in use.")
    _vacant(ue, target)
    _new_file(claim, owner)

    def check():
        if (claim != _claim_path(claim.name) or _measure(ue, source["package"], asset)[1] != source):
            raise ValueError("The active project or the source changed during duplication.")
        _verify_claim(claim, owner)
        if verify_origin:
            verify_origin()

    copy, proof = _duplicate(ue, source, target, check)
    if _measure(ue, target, copy)[1] != proof:
        raise ValueError("A competing edit changed the duplicate.")
    row = _append({**fields, "token": token, "request": request, "observed": proof})
    check()
    if _measure(ue, target, copy)[1] != proof:
        raise ValueError("The saved package changed while recording the operation.")
    _new_file(_claim_path(_digest(token) + ".commit"), {"entry": _digest(row)})
    _sealed(row)
    return row


def _prior_publication(ue, request, asset, target_key):
    """Reconcile a lost response from both saved packages. A claim alone cannot pass."""
    claim = _claim_path(_digest(request) + ".intent")
    if not claim.exists():
        return None
    row = _entry(json.loads(claim.read_bytes())["token"])
    _sealed(row)
    prior = request["source"]
    target = _package(row[target_key])
    if (row["request"] != request or _measure(ue, target)[1] != row["observed"]
            or _measure(ue, prior["package"], asset)[1] != prior):
        raise ValueError("A package changed since the prior publication.")
    if claim != _claim_path(claim.name) or _entry(row["token"]) != row:
        raise ValueError("The project or journal changed while reconciling the saved copy.")
    _sealed(row)
    return row

def record_asset_snapshot(asset_path, reason="", operation="", metadata=None):
    try:
        import unreal

        path = _package(asset_path)
        if path.casefold().startswith("/game/aistudio/rollback/"):
            raise ValueError("Cannot snapshot the rollback archive.")
        asset, prior = _measure(unreal, path)
        if not isinstance(reason, str) or not isinstance(operation, str) or (
                metadata is not None and not isinstance(metadata, dict)):
            raise ValueError("Expected a textual operation and reason with JSON object metadata.")
        fields = {"kind": "asset_snapshot", "asset_path": path, "reason": reason,
                  "operation": operation, "metadata": json.loads(_encode(metadata or {}))}
        request = {**fields, "source": prior}
        row = _prior_publication(unreal, request, asset, "snapshot_path")
        if row is None:
            name = path.rsplit("/", 1)[1]
            target = f"/Game/AIStudio/Rollback/{name}_{_utc_timestamp()}_{uuid4().hex[:8]}"
            row = _publish(unreal, request, prior, asset, target, {**fields, "snapshot_path": target}, None)
        return json.dumps({"ok": True, "status": "asset_snapshot_recorded",
                           "journal_path": str(_journal_path()), "entry": row}, indent=2)
    except (ImportError, KeyError, OSError, ValueError, AttributeError, RuntimeError, TypeError) as exc:
        return json.dumps({"ok": False, "status": "inspection_required", "error": str(exc)}, indent=2)


def restore_asset_snapshot(token=""):
    """Recover a missing standalone asset. Existing content requires a separate reviewed edit."""
    try:
        import unreal

        row = _entry(token)
        if row.get("kind") != "asset_snapshot":
            raise ValueError("The token does not identify an asset snapshot.")
        _sealed(row)
        path = _package(row["asset_path"])
        snapshot = _package(row["snapshot_path"])
        if not snapshot.startswith("/Game/AIStudio/Rollback/") or path == snapshot:
            raise ValueError("The journal entry does not identify an owned snapshot.")
        asset, source = _measure(unreal, snapshot)
        if source != row["observed"]:
            raise ValueError("The saved snapshot changed.")
        fields = {"kind": "asset_restore", "operation": "rollback.restore_asset_snapshot",
                  "restored_from_token": token, "asset_path": path, "snapshot_path": snapshot}

        def verify_origin():
            if _entry(token) != row:
                raise ValueError("The source journal entry changed.")
            _sealed(row)

        request = {**fields, "source": source}
        restored = _prior_publication(unreal, request, asset, "asset_path")
        if restored is None:
            restored = _publish(unreal, request, source, asset, path, fields, verify_origin)
            status = "asset_snapshot_restored"
        else:
            verify_origin()
            status = "asset_snapshot_already_restored"
        return json.dumps({"ok": True, "status": status, "replayed": False,
                           "journal_path": str(_journal_path()), "source_entry": row,
                           "restore_entry": restored}, indent=2)
    except (ImportError, KeyError, OSError, ValueError, AttributeError, RuntimeError, TypeError) as exc:
        return json.dumps({"ok": False, "status": "inspection_required", "error": str(exc)}, indent=2)
