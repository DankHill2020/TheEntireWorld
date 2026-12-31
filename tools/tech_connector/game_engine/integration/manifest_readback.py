"""Measure manifest source files independently and publish only reviewed edits."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import stat


_SHIPPING = "create_shipping_package_manifest"
_SYMBOLS = "create_symbol_manifest"
_RELEASE = "create_release_channel_manifest"
_SCHEMAS = {
    _SHIPPING: "tech_connector.shipping_package_manifest.v1",
    _SYMBOLS: "tech_connector.symbol_manifest.v1",
    _RELEASE: "tech_connector.release_channel_manifest.v1",
}
OPERATIONS = frozenset(_SCHEMAS)
_REVIEW = ContextVar("reviewed_manifest_publication", default=None)


def _operation(name):
    key = name.removeprefix("editor.")
    if key not in _SCHEMAS:
        raise ValueError("Unsupported manifest operation.")
    return key


def _digest(document):
    encoded = json.dumps(document, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _unique_fields(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate JSON fields in a manifest.")
    return result


def _document(data, op):
    document = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)
    if not isinstance(document, dict) or document.get("schema") != _SCHEMAS[op]:
        raise ValueError("The target is not a supported manifest of the requested type.")
    timestamp = document.pop("created_at", None)
    if not isinstance(timestamp, str) or datetime.fromisoformat(timestamp).utcoffset() != timedelta(0):
        raise ValueError("Missing or invalid UTC creation time.")
    return document


def _redirected(info):
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _project_path(root, value):
    path = Path(value)
    if (not path.is_absolute() or ".." in path.parts or not path.is_relative_to(root)
            or path == root or path.drive.startswith("\\\\")
            or (os.name == "nt" and ":" in str(path)[len(path.anchor):])):
        raise ValueError("Manifest paths must be absolute local project paths.")
    current = root
    for part in path.relative_to(root).parts:
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            break
        if _redirected(info):
            raise ValueError("Manifest paths cannot use links or reparse points.")
    if path.resolve() != path:
        raise ValueError("Manifest path was redirected.")
    return path


def _file(root, path, capture=None):
    from tech_connector.services.state_inspection import inspect_project_output

    measured = inspect_project_output(root, str(path), capture=capture)
    if measured["state"].get("exists") is False:
        raise FileNotFoundError(path)
    return measured["state"]


def _inventory(root, directory, target, *, symbols=False):
    """Enumerate independently of both writers. A failed directory scan is not an empty package."""
    paths = []
    pending = [directory]
    while pending:
        folder = pending.pop()
        for path in folder.iterdir():
            info = path.lstat()
            if _redirected(info):
                raise ValueError("Manifest inputs cannot contain links or reparse points.")
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
            elif not stat.S_ISREG(info.st_mode):
                raise ValueError("Manifest inputs must be regular files.")
            elif path != target and (not symbols or path.suffix.casefold() in {
                    ".pdb", ".sym", ".map", ".dwarf", ".dbg"}):
                paths.append(path.relative_to(directory))
    paths.sort(key=lambda path: (str(path) if symbols else path.as_posix()).casefold())
    if len({path.as_posix().casefold() for path in paths}) != len(paths):
        raise ValueError("Ambiguous file names in the source directory.")
    return [{"path": path.as_posix(), **_file(root, directory / path)} for path in paths]


def _channel_policy(root, params, source, target):
    from .release_channel_service import _CHANNELS, _version_key

    if target.is_relative_to(source.parent):
        raise ValueError("Publishing inside the shipping package would invalidate its file inventory.")
    data = bytearray()
    measured = _file(root, source, data)
    package = _document(data, _SHIPPING)
    rows = _inventory(root, source.parent, source)
    if _digest(rows) != package.get("content_sha256") or _digest(rows) != _digest(package.get("files")):
        raise ValueError("The shipping manifest does not match the package files.")
    channel = params["channel"].casefold()
    salt = params["rollout_salt"].strip()
    percent = float(params.get("rollout_percent", 100.0))
    minimum = params.get("minimum_supported_version", "0.0.0")
    if (channel not in _CHANNELS or not 0 <= percent <= 100 or len(salt) < 16
            or _version_key(minimum) > _version_key(package["version"])):
        raise ValueError("Invalid release policy.")
    return measured, {
        "schema": _SCHEMAS[_RELEASE], "shipping_manifest": str(source),
        "channel": channel, "minimum_supported_version": minimum, "rollout_percent": percent,
        "rollout_salt_sha256": hashlib.sha256(salt.encode("utf-8")).hexdigest(),
        "product_id": package["product_id"], "version": package["version"],
        "content_sha256": package["content_sha256"],
        "authenticity": {"established": False, "require_verified_shipping_package_before_activation": True},
    }


def _required_document(root, params, op):
    if op == _RELEASE:
        source = _project_path(root, params["package_manifest"])
        default = root / ".tech_connector" / "release_channels" / f"{params['channel']}.json"
        target = _project_path(root, params.get("output_path") or default)
        measured, document = _channel_policy(root, params, source, target)
        return target, source, measured, document
    if op == _SYMBOLS:
        source = _project_path(root, params["build_directory"])
        build_id = params["build_id"]
        if not build_id or Path(build_id).name != build_id:
            raise ValueError("A build ID must not be a path.")
        default = root / ".tech_connector" / "symbols" / f"{build_id}.symbols.json"
        target = _project_path(root, params.get("output_path") or default)
        rows = _inventory(root, source, target, symbols=True)
        document = {
            "schema": _SCHEMAS[op], "build_id": build_id, "product_id": params["product_id"],
            "version": params["version"], "symbols": rows, "symbol_count": len(rows),
            "upload": {"attempted": False, "requires_explicit_destination": True},
        }
    else:
        from .shipping_package_service import DEFAULT_MANIFEST_NAME, _version_key

        source = _project_path(root, params["package_directory"])
        target = _project_path(root, source / DEFAULT_MANIFEST_NAME)
        product = params["product_id"].strip()
        if not product or len(product) > 128:
            raise ValueError("Invalid shipping product ID.")
        _version_key(params["version"])
        rows = _inventory(root, source, target)
        document = {
            "schema": _SCHEMAS[op], "product_id": product, "version": params["version"],
            "content_sha256": _digest(rows), "files": rows,
        }
    return target, source, _digest(rows), document


def _inspect(project_root, params, op):
    root = Path(project_root).resolve(strict=True)
    target, source, measured, document = _required_document(root, params, op)
    required = _digest(document)
    before = None
    sha256 = content = ""
    try:
        info = target.lstat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("The manifest output must be a single regular file.")
        data = bytearray()
        sha256 = _file(root, target, data)["sha256"]
        before = bytes(data)
        try:
            content = _digest(_document(before, op))
        except ValueError:
            # Preserve raw evidence of interrupted or foreign content. Never overwrite it.
            content = ""
    return {
        "path": str(target), "exists": before is not None, "sha256": sha256,
        "inputs": _digest([str(source), measured, required]), "content": content, "required": required,
    }, before


def read(project_root, params, operation):
    """Fingerprint actual bytes and content without trusting the operation return value."""
    return _inspect(project_root, params, _operation(operation))[0]


def expected(before, params, operation):
    """Project the independent pre-write source measurement, omitting the volatile raw output hash."""
    _operation(operation)
    return {"path": before["path"], "exists": True, "inputs": before["inputs"],
            "content": before["required"], "required": before["required"]}


@contextmanager
def guard(project_root, params, operation, baseline):
    """Bind the reviewed state to exactly one publication in this execution context."""
    from tech_connector.services.project_edit.publication import write_reviewed_file

    op = _operation(operation)
    reviewed = dict(baseline)
    arguments = dict(params)
    if reviewed.get("exists") and not reviewed.get("content"):
        raise ValueError("Refusing to replace an unrelated or incomplete manifest.")
    active = _REVIEW.get()
    if active is not None and (active[0] != op or active[1] != reviewed):
        raise ValueError("A nested manifest operation cannot replace the outer review.")
    if read(project_root, arguments, op) != reviewed:
        raise ValueError("Manifest source or output changed since review.")
    if active is not None:
        # Native and controller dispatch may both guard the same write. Retain
        # the original single-use publication even on re-entry.
        yield
        return
    used = False

    def commit(target, data):
        nonlocal used
        if used or Path(reviewed["path"]) != target or _digest(_document(data, op)) != reviewed["required"]:
            raise ValueError("Unexpected manifest destination, payload or repeated publication.")
        current, original = _inspect(project_root, arguments, op)
        if current != reviewed:
            raise ValueError("Manifest source or destination changed before publication.")
        used = True
        write_reviewed_file(target, original, data)

    token = _REVIEW.set((op, reviewed, commit))
    try:
        yield
    finally:
        _REVIEW.reset(token)


def publish(target, manifest):
    """Keep standalone writer behavior while routing controlled edits through reviewed file publication."""
    payload = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    active = _REVIEW.get()
    if active is not None:
        active[2](target, payload.replace("\n", os.linesep).encode("utf-8"))
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload, encoding="utf-8")


# These documents start a collection workflow. Verification proves creation of
# the empty record only. No human observation or evaluation is implied.
_TEMPLATE_PLAN = "create_template_playtest_campaign"
_COMBAT_PLAN = "create_combat_playtest_campaign"
_PLAY_SESSION = "create_template_playtest_session"
_FX_SESSION = "create_animation_fx_human_review"
_ACTIVE_PLAN = ContextVar("reviewed_collection_plan", default=None)
COLLECTION_PLANS = frozenset((_TEMPLATE_PLAN, _COMBAT_PLAN, _PLAY_SESSION, _FX_SESSION))


def _collection_document(op, args, publication):
    """Project the complete empty session or campaign, independent of the generators."""
    directory = Path(".tech_connector/playtests/starter_templates")
    if op == _PLAY_SESSION:
        key = "playtest-" + publication
        if not args["template_id"].strip() or not args["player_id"].strip():
            raise ValueError("Supply a player and template for a playtest.")
        return directory / (key + ".json"), "session_path", {
            "schema": "tech_connector.template_playtest_session.v1", "session_id": key,
            "template_id": args["template_id"], "player_id": args["player_id"], "status": "running", "events": [],
        }
    if op == _FX_SESSION:
        key = "afx_" + publication
        values = {k: args[k].strip() for k in ("participant_id", "build_id", "scenario")}
        if not all(values.values()):
            raise ValueError("Supply a participant, build ID and scenario.")
        return Path(".tech_connector/quality/animation_fx/sessions") / (key + ".json"), "path", {
            "schema": "tech_connector.animation_fx_human_evaluation.v1", "session_id": key, **values,
            "status": "awaiting_human_review", "reviewer_id": args.get("reviewer_id", "").strip(),
            "participant_attestation": False, "duration_seconds": 0.0, "ratings": {}, "critical_issues": [],
            "notes": "", "completed_at": "",
        }
    from .template_playtest_evaluation_service import (
        COMBAT_PLAYTEST_REQUIREMENTS, REQUIRED_CATALOG_TEMPLATES, CAMPAIGN_INSTRUCTIONS, COMBAT_INSTRUCTION,
    )
    count = args.get("sessions_per_template", 5)
    if type(count) is not int or count < 1:
        raise ValueError("Sessions per template must be a positive integer.")
    combat = op == _COMBAT_PLAN
    templates = tuple(COMBAT_PLAYTEST_REQUIREMENTS) if combat else REQUIRED_CATALOG_TEMPLATES
    document = {
        "schema": "tech_connector." + ("combat" if combat else "template") + "_playtest_campaign.v1",
        "scope": "custom" if combat else "catalog", "sessions_per_template": count,
        "templates": [{"template_id": key, "required_sessions": count} for key in templates],
        "required_session_count": len(templates) * count, "instructions": list(CAMPAIGN_INSTRUCTIONS),
        "publication_id": publication,
    }
    if combat:
        directory = directory.with_name("combat_templates")
        document["required_observations"] = {k: sorted(v) for k, v in COMBAT_PLAYTEST_REQUIREMENTS.items()}
        document["instructions"].append(COMBAT_INSTRUCTION)
    return directory / "playtest_campaign.json", "campaign_path", document


class CollectionPlan:
    """Allocate an identity before dispatch. Reopen only this reserved destination."""

    def __init__(self, root, method, params, publication=None):
        from uuid import uuid4

        if method not in COLLECTION_PLANS:
            raise ValueError("Unknown collection operation.")
        self.root = Path(root).resolve(strict=True)
        self.method = method
        self.params = dict(params)
        self.publication = publication or uuid4().hex
        self.saved = None

    @property
    def target(self):
        relative, field, expected = _collection_document(self.method, self.params, self.publication)
        return _project_path(self.root, self.root / relative), field, expected

    @property
    def documents(self):
        return (self.target[0],)

    def vacant(self):
        return {"path": str(self.target[0]), "content": None}

    def expected(self):
        path, _, expected = self.target
        return {"path": str(path), "content": _digest(expected)}

    def read(self):
        path, _, _ = self.target
        data = bytearray()
        try:
            info = path.lstat()
        except FileNotFoundError:
            return self.vacant()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("The collection record must be one local file.")
        from tech_connector.services.state_inspection import _file_identity
        before = _file_identity(path)
        source = _file(self.root, path, data)
        if before is None or _file_identity(path) != before:
            raise ValueError("Collection file changed during inspection.")
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)
        if not isinstance(value, dict):
            raise ValueError("Invalid collection document.")
        stamp = value.pop("started_at" if self.method == _PLAY_SESSION else "created_at", None)
        if not isinstance(stamp, str) or datetime.fromisoformat(stamp).utcoffset() != timedelta(0):
            raise ValueError("A collection record requires a UTC start time.")
        return {"path": str(path), "content": _digest(value), "sha256": source["sha256"],
                "file_revisions": list(before)}

    def require_vacant(self):
        if self.read() != self.vacant():
            raise FileExistsError("A collection record already occupies the reviewed destination.")

    def commit(self, path, document):
        from tech_connector.services.project_edit.publication import write_reviewed_file

        target, _, expected = self.target
        field = "started_at" if self.method == _PLAY_SESSION else "created_at"
        value = dict(document)
        stamp = value.pop(field, None)
        if (self.saved is not None or target != path or _digest(value) != _digest(expected)
                or not isinstance(stamp, str) or datetime.fromisoformat(stamp).utcoffset() != timedelta(0)):
            raise ValueError("The proposed collection differs from the reviewed document.")
        data = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")
        from tech_connector.services.state_inspection import _file_identity
        write_reviewed_file(target, None, data)
        self.saved = {"path": str(target), "content": _digest(expected), "sha256": hashlib.sha256(data).hexdigest(),
                      "file_revisions": list(_file_identity(target) or ())}

    def confirm(self, result=None):
        if not self.saved or self.read() != self.saved:
            raise ValueError("The new collection document was not preserved.")
        if result is not None:
            target, field, _ = self.target
            body = dict(result)
            if body.pop(field, None) != str(target):
                raise ValueError("The returned collection path does not match the reviewed document.")
            data = (json.dumps(body, indent=2, sort_keys=True) + "\n").encode("utf-8")
            if self.saved["sha256"] != hashlib.sha256(data).hexdigest():
                raise ValueError("The returned record does not match the saved collection.")

    @contextmanager
    def guard(self):
        active = _ACTIVE_PLAN.get()
        if active is self:
            yield
            return
        if active or self.saved is not None:
            raise ValueError("Collection reviews cannot be reused.")
        self.require_vacant()
        token = _ACTIVE_PLAN.set(self)
        try:
            yield
            self.confirm()
        finally:
            _ACTIVE_PLAN.reset(token)


def collection_plan(root, method, params):
    active = _ACTIVE_PLAN.get()
    if active and (active.method != method or active.root != Path(root).resolve() or active.params != params):
        raise ValueError("Unexpected collection request inside a reviewed operation.")
    return active or CollectionPlan(root, method, params)


def reserved_session_id(default):
    active = _ACTIVE_PLAN.get()
    return active.target[2]["session_id"] if active else default


def publish_collection(target, document, standalone_writer):
    active = _ACTIVE_PLAN.get()
    if not active:
        standalone_writer(target, document)
        return
    if active.method in (_TEMPLATE_PLAN, _COMBAT_PLAN):
        document["publication_id"] = active.publication
    active.commit(target, document)
