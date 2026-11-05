"""Portable, inspectable Community workflow bundles with no automatic execution."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import tempfile
import zipfile


MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_BUNDLE_BYTES = 20 * 1024 * 1024
_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_SECRET = re.compile(
    r"(?i)(?:\b(?:api[_-]?key|access[_-]?token|private[_-]?key|password)\b\s*[:=]\s*['\"]?\S+|\b(?:sk-|ghp_|github_pat_|AKIA)[A-Za-z0-9_-]{12,})"
)
_LOCAL_PATH = re.compile(r"(?i)(?:[A-Z]:\\|/Users/|/home/|\\\\[^\s]+\\)")


def _bytes(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"Missing, linked, or oversized workflow file: {path.name}")
    return path.read_bytes()


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _name(manifest_path: Path) -> str:
    if not manifest_path.name.endswith(".workflow.json"):
        raise ValueError("Select a .workflow.json pipeline manifest.")
    name = manifest_path.name.removesuffix(".workflow.json")
    if not _SAFE_NAME.fullmatch(name):
        raise ValueError("The workflow name contains unsupported characters.")
    return name


def review_workflow(manifest_path: Path) -> dict:
    """Report exactly which source files enter the bundle and possible private text."""
    manifest_path = Path(manifest_path)
    name = _name(manifest_path)
    script_path = manifest_path.with_name(name + ".py")
    manifest_bytes, script_bytes = _bytes(manifest_path), _bytes(script_path)
    try:
        json.loads(manifest_bytes.decode("utf-8"))
        script_bytes.decode("utf-8")
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Workflow files must be UTF-8 and the manifest must be valid JSON.") from exc
    sources = [(manifest_path.name, manifest_bytes), (script_path.name, script_bytes)]
    notices = []
    for filename, data in sources:
        text = data.decode("utf-8")
        if _SECRET.search(text):
            raise ValueError(f"{filename} appears to contain a credential. Remove it before sharing.")
        if _LOCAL_PATH.search(text):
            notices.append(f"{filename} contains a local path. Recipients may need to rebind it.")
    return {
        "name": name,
        "files": [{"name": filename, "size": len(data), "sha256": _digest(data)} for filename, data in sources],
        "notices": notices,
    }


def export_workflow_bundle(manifest_path: Path, destination: Path) -> dict:
    review = review_workflow(manifest_path)
    manifest_path = Path(manifest_path)
    name = review["name"]
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(f"Bundle already exists: {destination.name}")
    files = {manifest_path.name: _bytes(manifest_path), name + ".py": _bytes(manifest_path.with_name(name + ".py"))}
    if any(_digest(files[item["name"]]) != item["sha256"] for item in review["files"]):
        raise ValueError("A workflow file changed during review. Review it again before sharing.")
    metadata = {
        "schema_version": 1,
        "kind": "tech_connector.workflow",
        "name": name,
        "files": review["files"],
        "execution": "manual_import_only",
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(metadata, sort_keys=True, indent=2))
        for filename, data in files.items():
            archive.writestr(filename, data)
    if destination.stat().st_size > MAX_BUNDLE_BYTES:
        destination.unlink()
        raise ValueError("The bundle exceeds the 20 MB share limit.")
    return review


def inspect_workflow_bundle(path: Path) -> dict:
    path = Path(path)
    if not path.is_file() or path.stat().st_size > MAX_BUNDLE_BYTES:
        raise ValueError("The bundle is missing or too large.")
    with zipfile.ZipFile(path, "r") as archive:
        if len(archive.infolist()) != 3 or len(set(archive.namelist())) != 3 or "manifest.json" not in archive.namelist():
            raise ValueError("Unexpected bundle contents.")
        info = archive.getinfo("manifest.json")
        if info.file_size > 64 * 1024:
            raise ValueError("The bundle manifest is too large.")
        metadata = json.loads(archive.read("manifest.json"))
        if metadata.get("schema_version") != 1 or metadata.get("kind") != "tech_connector.workflow" or metadata.get("execution") != "manual_import_only":
            raise ValueError("Unsupported workflow bundle.")
        name = metadata.get("name")
        if not isinstance(name, str) or not _SAFE_NAME.fullmatch(name):
            raise ValueError("Invalid workflow name.")
        expected = {name + ".workflow.json", name + ".py"}
        if set(archive.namelist()) != expected | {"manifest.json"}:
            raise ValueError("The bundle contains unexpected paths.")
        declared = metadata.get("files")
        if not isinstance(declared, list) or len(declared) != 2:
            raise ValueError("The bundle manifest is incomplete.")
        for entry in declared:
            filename = entry.get("name") if isinstance(entry, dict) else None
            if filename not in expected or entry.get("size") != archive.getinfo(filename).file_size or archive.getinfo(filename).file_size > MAX_FILE_BYTES:
                raise ValueError("The file manifest does not match the bundle.")
            data = archive.read(filename)
            if _digest(data) != entry.get("sha256"):
                raise ValueError("A workflow file failed its checksum.")
        if {entry["name"] for entry in declared} != expected:
            raise ValueError("The file manifest contains duplicate entries.")
    return metadata


def import_workflow_bundle(path: Path, destination_dir: Path) -> dict:
    """Extract verified source files into a chosen directory; never execute them."""
    metadata = inspect_workflow_bundle(path)
    destination_dir = Path(destination_dir)
    if not destination_dir.is_dir():
        raise ValueError("Choose an existing destination folder.")
    names = [entry["name"] for entry in metadata["files"]]
    if any((destination_dir / name).exists() for name in names):
        raise FileExistsError("A workflow with this name already exists in that folder.")
    staged = []
    installed = []
    try:
        with zipfile.ZipFile(path, "r") as archive:
            for entry in metadata["files"]:
                name = entry["name"]
                if archive.getinfo(name).file_size != entry["size"] or entry["size"] > MAX_FILE_BYTES:
                    raise ValueError("The bundle changed after inspection.")
                data = archive.read(name)
                if _digest(data) != entry["sha256"]:
                    raise ValueError("The bundle changed after inspection.")
                with tempfile.NamedTemporaryFile(dir=destination_dir, prefix=".tcshare_", delete=False) as handle:
                    temp = Path(handle.name)
                    staged.append(temp)
                    handle.write(data)
        for name, temp in zip(names, staged):
            target = destination_dir / name
            with target.open("xb") as handle:
                installed.append(target)
                handle.write(temp.read_bytes())
    except Exception:
        for target in installed:
            target.unlink(missing_ok=True)
        raise
    finally:
        for temp in staged:
            temp.unlink(missing_ok=True)
    return metadata
