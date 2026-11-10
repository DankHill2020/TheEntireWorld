from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil


def install_godot_bridge(project_path: str | Path) -> Path:
    project = Path(project_path).expanduser().resolve()
    if not (project / "project.godot").is_file():
        raise ValueError(f"Not a Godot project directory: {project}")
    source = Path(__file__).resolve().parents[1] / "bridges" / "godot"
    destination = project / "addons" / "tech_connector"
    destination.mkdir(parents=True, exist_ok=True)
    for filename in ("plugin.cfg", "tech_connector_bridge.gd"):
        shutil.copy2(source / filename, destination / filename)
    return destination


def main() -> int:
    parser = argparse.ArgumentParser(description="Install the Tech Connector editor bridge in a Godot project.")
    parser.add_argument("project", nargs="?", default=os.environ.get("GODOT_PROJECT_PATH", ""))
    args = parser.parse_args()
    project = str(args.project or "").strip() or input("Godot project directory: ").strip().strip('"')
    try:
        destination = install_godot_bridge(project)
    except Exception as exc:
        print(f"Godot bridge install failed: {exc}")
        return 1
    print(f"Installed Godot bridge: {destination}")
    print("Enable Tech Connector Bridge under Project > Project Settings > Plugins, then restart the editor.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
