"""Safe project-file discovery for authenticated remote companion clients."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path, PurePosixPath
import threading
import time
from typing import Any, Callable, Iterable


_SKIP_DIRECTORIES = {
    ".git",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}

_BLOCKED_NAMES = {
    ".env",
    ".env.local",
    ".env.production",
    "credentials.json",
    "secrets.json",
}

_BLOCKED_EXTENSIONS = {
    ".key",
    ".pem",
    ".pfx",
    ".p12",
    ".jks",
    ".keystore",
    ".credential",
}

_FILE_TYPES: dict[str, tuple[str, str, bool]] = {
    ".ma": ("Maya scene", "maya", True),
    ".mb": ("Maya binary", "maya", True),
    ".blend": ("Blender scene", "blender", True),
    ".fbx": ("FBX asset", "motionbuilder", True),
    ".uproject": ("Unreal project", "unreal", True),
    ".umap": ("Unreal map", "unreal", False),
    ".uasset": ("Unreal asset", "unreal", False),
    ".unity": ("Unity scene", "unity", True),
    ".hip": ("Houdini scene", "houdini", True),
    ".hiplc": ("Houdini scene", "houdini", True),
    ".hipnc": ("Houdini scene", "houdini", True),
    ".spp": ("Substance project", "substance_painter", True),
    ".psd": ("Photoshop document", "image", True),
    ".exr": ("EXR image", "image", True),
    ".png": ("PNG image", "image", True),
    ".jpg": ("JPEG image", "image", True),
    ".jpeg": ("JPEG image", "image", True),
    ".tif": ("TIFF image", "image", True),
    ".tiff": ("TIFF image", "image", True),
    ".obj": ("Wavefront asset", "general", True),
    ".abc": ("Alembic cache", "general", True),
    ".usd": ("USD scene", "general", True),
    ".usda": ("USD scene", "general", True),
    ".usdc": ("USD scene", "general", True),
    ".json": ("JSON data", "general", False),
    ".yaml": ("YAML data", "general", False),
    ".yml": ("YAML data", "general", False),
    ".py": ("Python source", "tech_connector", False),
    ".cpp": ("C++ source", "tech_connector", False),
    ".h": ("C/C++ header", "tech_connector", False),
    ".hpp": ("C++ header", "tech_connector", False),
}

_HOST_EXTENSIONS: dict[str, set[str]] = {
    "maya": {".ma", ".mb", ".fbx", ".obj", ".abc", ".usd", ".usda", ".usdc"},
    "unreal": {".uproject", ".umap", ".uasset", ".fbx", ".obj", ".abc", ".usd", ".usda", ".usdc"},
    "blender": {".blend", ".fbx", ".obj", ".abc", ".usd", ".usda", ".usdc"},
    "motionbuilder": {".fbx"},
    "houdini": {".hip", ".hiplc", ".hipnc", ".fbx", ".obj", ".abc", ".usd", ".usda", ".usdc"},
    "unity": {".unity", ".fbx", ".obj"},
    "substance_painter": {".spp", ".fbx", ".obj"},
    "image": {".psd", ".exr", ".png", ".jpg", ".jpeg", ".tif", ".tiff"},
}


def _utc_iso(timestamp: float | None = None) -> str:
    return datetime.fromtimestamp(timestamp or time.time(), timezone.utc).isoformat()


def _opaque_id(prefix: str, value: str) -> str:
    digest = hashlib.sha256(value.encode("utf-8", errors="surrogatepass")).hexdigest()[:24]
    return f"{prefix}_{digest}"


@dataclass(frozen=True)
class ProjectRoot:
    root_id: str
    name: str
    path: Path

    def public_dict(self) -> dict[str, Any]:
        return {"root_id": self.root_id, "name": self.name}


class ProjectLibraryService:
    """Indexes and resolves files without accepting raw remote paths."""

    def __init__(
        self,
        roots_provider: Callable[[], Iterable[str | os.PathLike[str]]],
        *,
        opener: Callable[[Path], bool] | None = None,
        max_files: int = 50_000,
    ):
        self._roots_provider = roots_provider
        self._opener = opener or self._default_open
        self._max_files = max(1, int(max_files))
        self._lock = threading.RLock()
        self._roots: dict[str, ProjectRoot] = {}
        self._files: dict[str, dict[str, Any]] = {}
        self._version = 0
        self._indexed_at = ""
        self._scan_running = False

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "version": self._version,
                "indexed_at": self._indexed_at,
                "file_count": len(self._files),
                "root_count": len(self._roots),
                "scan_running": self._scan_running,
            }

    def refresh(
        self,
        *,
        full: bool = False,
        progress: Callable[[int, int, str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._scan_running:
                raise RuntimeError("A project-library index refresh is already running.")
            self._scan_running = True
        started = time.monotonic()
        try:
            roots = self._approved_roots()
            previous = {} if full else self._files.copy()
            next_files: dict[str, dict[str, Any]] = {}
            scanned = 0
            updated = 0
            truncated = False
            for root in roots.values():
                for directory, child_dirs, filenames in os.walk(root.path, followlinks=False):
                    child_dirs[:] = sorted(
                        name for name in child_dirs
                        if name.lower() not in _SKIP_DIRECTORIES and not name.startswith(".")
                    )
                    for filename in sorted(filenames):
                        if should_stop and should_stop():
                            return {"ok": False, "cancelled": True, "scanned": scanned, "updated": updated}
                        path = Path(directory) / filename
                        record = self._record_for_path(root, path)
                        if record is None:
                            continue
                        scanned += 1
                        if scanned > self._max_files:
                            truncated = True
                            break
                        old = previous.get(record["file_id"])
                        if old and old.get("size") == record["size"] and old.get("modified_at") == record["modified_at"]:
                            record = old
                        else:
                            updated += 1
                        next_files[record["file_id"]] = record
                        if progress and (scanned == 1 or scanned % 100 == 0):
                            progress(scanned, self._max_files, record["relative_path"])
                    if truncated:
                        break
                if truncated:
                    break
            deleted = len(set(previous) - set(next_files))
            with self._lock:
                self._roots = roots
                self._files = next_files
                self._version += 1
                self._indexed_at = _utc_iso()
                version = self._version
            return {
                "ok": True,
                "mode": "full" if full else "incremental",
                "version": version,
                "scanned": scanned,
                "updated": updated,
                "deleted": deleted,
                "truncated": truncated,
                "duration_ms": round((time.monotonic() - started) * 1000),
            }
        finally:
            with self._lock:
                self._scan_running = False

    def browse(
        self,
        *,
        root_id: str = "",
        folder: str = "",
        query: str = "",
        kind: str = "all",
        limit: int = 200,
    ) -> dict[str, Any]:
        self._ensure_index()
        with self._lock:
            roots = list(self._roots.values())
            chosen = self._roots.get(root_id) if root_id else (roots[0] if roots else None)
            records = list(self._files.values())
            status = self.status()
        if chosen is None:
            return {"ok": True, "roots": [], "folders": [], "files": [], "status": status}
        normalized_folder = self._normalize_relative_folder(folder)
        query_l = query.strip().casefold()
        kind_l = kind.strip().casefold()
        folders: set[str] = set()
        files: list[dict[str, Any]] = []
        for record in records:
            if record["root_id"] != chosen.root_id:
                continue
            rel = record["relative_path"]
            if query_l:
                if query_l not in rel.casefold() and query_l not in record["file_type"].casefold():
                    continue
            else:
                parent = record["folder"]
                if normalized_folder:
                    prefix = normalized_folder + "/"
                    if not parent.startswith(prefix) and parent != normalized_folder:
                        continue
                    remainder = parent[len(prefix):] if parent.startswith(prefix) else ""
                else:
                    remainder = parent
                if remainder:
                    folders.add(remainder.split("/", 1)[0])
                    continue
            if kind_l not in {"", "all"}:
                category = self._kind_for_record(record)
                if category != kind_l:
                    continue
            files.append(self._public_record(record))
            if len(files) >= max(1, min(int(limit), 500)):
                break
        return {
            "ok": True,
            "roots": [root.public_dict() for root in roots],
            "root_id": chosen.root_id,
            "folder": normalized_folder,
            "folders": [{"name": name, "folder": "/".join(filter(None, (normalized_folder, name)))} for name in sorted(folders)],
            "files": files,
            "status": status,
        }

    def details(self, file_id: str) -> dict[str, Any]:
        record = self._resolve_record(file_id)
        return {"ok": True, "file": self._public_record(record)}

    def open_file(self, file_id: str) -> dict[str, Any]:
        record = self._resolve_record(file_id)
        if not record["openable"]:
            return {"ok": False, "error": "This file type is view-only in the mobile Project Library."}
        path = self._validated_path(record)
        opened = bool(self._opener(path))
        return {
            "ok": opened,
            "file": self._public_record(record),
            "error": "" if opened else "The desktop could not open this file with a registered application.",
        }

    def preflight(self, file_ids: list[str], pipeline: dict[str, Any]) -> dict[str, Any]:
        unique_ids = list(dict.fromkeys(str(value or "") for value in file_ids if str(value or "")))
        if not unique_ids:
            return {"ok": False, "ready": False, "blockers": ["Select at least one project file."]}
        if len(unique_ids) > 500:
            return {"ok": False, "ready": False, "blockers": ["A mobile batch is limited to 500 files."]}
        host = str(pipeline.get("host") or "general").strip().casefold()
        allowed = _HOST_EXTENSIONS.get(host)
        files: list[dict[str, Any]] = []
        blockers: list[str] = []
        apps: set[str] = set()
        for file_id in unique_ids:
            try:
                record = self._resolve_record(file_id)
                self._validated_path(record)
            except (KeyError, ValueError, FileNotFoundError) as exc:
                blockers.append(str(exc))
                continue
            if allowed is not None and record["extension"] not in allowed:
                blockers.append(f"{record['name']} is not compatible with the {host} pipeline host.")
            if not record["openable"]:
                blockers.append(f"{record['name']} cannot be opened directly by the desktop batch worker.")
            files.append(self._public_record(record))
            apps.add(record["application"])
        ready = bool(files) and not blockers
        return {
            "ok": True,
            "ready": ready,
            "pipeline": {
                "id": str(pipeline.get("id") or ""),
                "name": str(pipeline.get("name") or "Saved pipeline"),
                "host": host or "general",
                "goal": str(pipeline.get("goal") or ""),
            },
            "files": files,
            "file_count": len(files),
            "target_applications": sorted(apps),
            "estimated_steps": len(files),
            "execution_mode": "sequential",
            "blockers": blockers,
            "warnings": ["Files remain on the workstation; mobile receives metadata and job status only."],
        }

    def _approved_roots(self) -> dict[str, ProjectRoot]:
        roots: dict[str, ProjectRoot] = {}
        seen: set[str] = set()
        for value in self._roots_provider() or []:
            try:
                path = Path(value).expanduser().resolve(strict=True)
            except (OSError, RuntimeError):
                continue
            key = os.path.normcase(str(path))
            if key in seen or not path.is_dir():
                continue
            seen.add(key)
            root_id = _opaque_id("root", key)
            roots[root_id] = ProjectRoot(root_id, path.name or str(path), path)
        return roots

    def _record_for_path(self, root: ProjectRoot, path: Path) -> dict[str, Any] | None:
        name_l = path.name.casefold()
        extension = path.suffix.casefold()
        if name_l in _BLOCKED_NAMES or extension in _BLOCKED_EXTENSIONS or path.is_symlink():
            return None
        file_type = _FILE_TYPES.get(extension)
        if file_type is None:
            return None
        try:
            resolved = path.resolve(strict=True)
            resolved.relative_to(root.path)
            stat = resolved.stat()
        except (OSError, RuntimeError, ValueError):
            return None
        relative = resolved.relative_to(root.path).as_posix()
        file_id = _opaque_id("file", f"{root.root_id}:{relative.casefold()}")
        label, application, openable = file_type
        parent = PurePosixPath(relative).parent
        return {
            "file_id": file_id,
            "root_id": root.root_id,
            "name": resolved.name,
            "relative_path": relative,
            "folder": "" if parent.as_posix() == "." else parent.as_posix().strip("/"),
            "extension": extension,
            "file_type": label,
            "application": application,
            "openable": openable,
            "size": int(stat.st_size),
            "modified_at": _utc_iso(stat.st_mtime),
            "_path": str(resolved),
        }

    def _resolve_record(self, file_id: str) -> dict[str, Any]:
        self._ensure_index()
        with self._lock:
            record = self._files.get(str(file_id or ""))
        if record is None:
            raise KeyError("The selected project file is unavailable or the index has changed.")
        return record

    def _validated_path(self, record: dict[str, Any]) -> Path:
        with self._lock:
            root = self._roots.get(record["root_id"])
        if root is None:
            raise ValueError("The selected project root is no longer approved.")
        path = Path(record["_path"])
        try:
            resolved = path.resolve(strict=True)
            resolved.relative_to(root.path)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError("The selected file no longer resolves inside an approved project root.") from exc
        if resolved.is_symlink():
            raise ValueError("Linked files cannot be opened remotely.")
        return resolved

    def _ensure_index(self) -> None:
        with self._lock:
            ready = bool(self._roots) or self._version > 0
        if not ready:
            self.refresh()

    @staticmethod
    def _normalize_relative_folder(folder: str) -> str:
        raw = str(folder or "").replace("\\", "/").strip("/")
        parts = PurePosixPath(raw).parts if raw else ()
        if any(part in {".", ".."} for part in parts):
            raise ValueError("Invalid project folder.")
        return "/".join(parts)

    @staticmethod
    def _kind_for_record(record: dict[str, Any]) -> str:
        app = record["application"]
        if app in {"maya", "blender", "motionbuilder", "houdini", "unity", "unreal", "substance_painter"}:
            return "scenes"
        if app == "image":
            return "textures"
        return "other"

    @staticmethod
    def _public_record(record: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in record.items() if not key.startswith("_")}

    @staticmethod
    def _default_open(path: Path) -> bool:
        if os.name != "nt" or not hasattr(os, "startfile"):
            return False
        os.startfile(str(path))  # type: ignore[attr-defined]
        return True
