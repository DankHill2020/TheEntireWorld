"""Register an existing project for an installed Tech Connector application."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable, Sequence

from tech_connector.models.project import set_active_project
from tech_connector.services.settings_service import load_settings, save_settings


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
    if len(arguments) < 2 or arguments[1] != "--register-project":
        return None
    if len(arguments) != 3:
        return 2
    try:
        register_existing_project(arguments[2])
    except (OSError, TypeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0
