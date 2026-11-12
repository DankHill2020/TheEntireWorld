"""Register an existing project for an installed Tech Connector application."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from tech_connector.models.project import set_active_project
from tech_connector.services.settings_service import load_settings, save_settings


PACKAGE_MANIFEST = "PACKAGE_MANIFEST.json"
TOOL_BUNDLE_MANIFEST = "official_tools_bundle.json"


def _safe_relative_path(value: object) -> Path:
    relative = Path(str(value or "").replace("\\", "/"))
    if not str(relative) or relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"Unsafe package path: {value!r}")
    return relative


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def register_bundled_tools(
    tools_root: str,
    *,
    load_settings_fn: Callable[[], dict] = load_settings,
    save_settings_fn: Callable[[dict], None] = save_settings,
) -> Path:
    """Register a packaged Official Tools root without treating it as a project."""

    root = Path(str(tools_root or "").strip()).expanduser().resolve()
    if not (root / TOOL_BUNDLE_MANIFEST).is_file():
        raise ValueError(f"Official Tools manifest is missing: {root}")
    settings = load_settings_fn()
    configured = [str(value) for value in settings.get("tool_bundle_dirs") or [] if value]
    value = str(root)
    settings["tool_bundle_dirs"] = [value, *(item for item in configured if item != value)]
    save_settings_fn(settings)
    return root


def merge_packaged_tools_into_project(
    project_path: str,
    tools_root: str,
    *,
    load_settings_fn: Callable[[], dict] = load_settings,
    save_settings_fn: Callable[[dict], None] = save_settings,
) -> dict[str, object]:
    """Merge the curated package into a project without overwriting user files."""

    project = Path(str(project_path or "").strip()).expanduser().resolve()
    source = Path(str(tools_root or "").strip()).expanduser().resolve()
    if not project.is_dir():
        raise ValueError(f"Project directory does not exist: {project}")
    manifest_path = source / PACKAGE_MANIFEST
    bundle_path = source / TOOL_BUNDLE_MANIFEST
    if not manifest_path.is_file() or not bundle_path.is_file():
        raise ValueError(f"Installed product manifest is missing: {source}")
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if payload.get("tier") != "combined":
        raise ValueError("Only the curated Combined package can be merged into a project.")

    plan: list[tuple[Path, Path, str]] = []
    conflicts: list[str] = []
    for entry in payload.get("files") or []:
        relative = _safe_relative_path(entry.get("path"))
        expected = str(entry.get("sha256") or "").casefold()
        source_file = (source / relative).resolve()
        destination = (project / relative).resolve()
        source_file.relative_to(source)
        destination.relative_to(project)
        if not source_file.is_file() or _sha256(source_file) != expected:
            raise ValueError(f"Installed package file failed integrity verification: {relative.as_posix()}")
        if destination.exists():
            if not destination.is_file() or _sha256(destination) != expected:
                conflicts.append(relative.as_posix())
            continue
        plan.append((source_file, destination, relative.as_posix()))
    if conflicts:
        sample = ", ".join(conflicts[:8])
        raise FileExistsError(
            "The selected folder contains different files at packaged paths. "
            f"Nothing was changed. Conflicts: {sample}"
        )

    created_files: list[Path] = []
    created_directories: list[Path] = []
    receipt: Path | None = None
    try:
        for source_file, destination, _relative in plan:
            missing: list[Path] = []
            parent = destination.parent
            while parent != project and not parent.exists():
                missing.append(parent)
                parent = parent.parent
            for directory in reversed(missing):
                directory.mkdir()
                created_directories.append(directory)
            shutil.copy2(source_file, destination)
            created_files.append(destination)

        receipt_dir = project / ".tech_connector" / "install_receipts"
        receipt_dir.mkdir(parents=True, exist_ok=True)
        receipt = receipt_dir / "combined-package.json"
        receipt.write_text(json.dumps({
            "schema": "tech_connector.project_install.v1",
            "installed_at": datetime.now(timezone.utc).isoformat(),
            "source_manifest_sha256": _sha256(manifest_path),
            "created_files": [path.relative_to(project).as_posix() for path in created_files],
            "unchanged_files": int(len(payload.get("files") or []) - len(created_files)),
        }, indent=2), encoding="utf-8")

        settings = load_settings_fn()
        set_active_project(settings, str(project))
        settings["tools_project_dir"] = str(project)
        configured = [str(value) for value in settings.get("tool_bundle_dirs") or [] if value]
        project_value = str(project)
        # The optional copy is the user's active project, not a separately
        # mounted bundle. Registering it as both caused the licensed-bundle
        # composer to remove the project from the UI tree before access was
        # evaluated. Keep the installed app's bundled tools registrations, but
        # remove this project path if an earlier installer added it.
        settings["tool_bundle_dirs"] = [
            item for item in configured
            if Path(item).expanduser().resolve() != project
        ]
        save_settings_fn(settings)
        return {
            "project": str(project),
            "created_files": len(created_files),
            "unchanged_files": int(len(payload.get("files") or []) - len(created_files)),
            "receipt": str(receipt),
        }
    except Exception:
        if receipt is not None:
            receipt.unlink(missing_ok=True)
        for path in reversed(created_files):
            path.unlink(missing_ok=True)
        for directory in reversed(created_directories):
            try:
                directory.rmdir()
            except OSError:
                pass
        raise


def register_existing_project(
    project_path: str,
    *,
    load_settings_fn: Callable[[], dict] = load_settings,
    save_settings_fn: Callable[[dict], None] = save_settings,
) -> Path:
    """Record an existing directory as the active project without changing it."""
    raw_path = str(project_path or "").strip()
    if not raw_path:
        raise ValueError("An existing project directory is required.")
    project = Path(raw_path).expanduser()
    if not project.is_dir():
        raise ValueError(f"Project directory does not exist: {project}")
    project = project.resolve()
    settings = load_settings_fn()
    set_active_project(settings, str(project))
    settings["tools_project_dir"] = str(project)
    save_settings_fn(settings)
    return project


def handle_installer_command(argv: Sequence[str] | None = None) -> int | None:
    """Handle non-graphical maintenance commands used by the Windows installer."""
    arguments = list(argv if argv is not None else sys.argv)
    if len(arguments) < 2:
        return None
    try:
        if arguments[1] == "--register-project" and len(arguments) == 3:
            register_existing_project(arguments[2])
        elif arguments[1] == "--register-bundled-tools" and len(arguments) == 3:
            register_bundled_tools(arguments[2])
        elif arguments[1] == "--merge-project-tools" and len(arguments) == 4:
            merge_packaged_tools_into_project(arguments[2], arguments[3])
        else:
            return None if arguments[1] not in {
                "--register-project", "--register-bundled-tools", "--merge-project-tools",
            } else 2
    except (OSError, TypeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0
