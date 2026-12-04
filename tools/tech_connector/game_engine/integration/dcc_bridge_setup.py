"""Setup helpers for direct DCC app bridges."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tech_connector.models.constants import TOOLS_ROOT

from tech_connector.bridges.blender.blender_bridge import (
    blender_user_root,
    install_to_version,
    select_versions,
    version_needs_install,
)
from tech_connector.bridges.substance_painter.substance_painter_bridge import (
    default_plugin_dir,
    install_to_plugin_dir,
    plugin_needs_install,
)


@dataclass
class DCCSetupResult:
    host: str
    ok: bool
    installed_versions: list[str] = field(default_factory=list)
    current_versions: list[str] = field(default_factory=list)
    message: str = ""
    restart_required: bool = False


def execute_with_bridge_recovery(
    operation: Any,
    reconnect: Any,
    *,
    safe_to_retry: bool,
    attempts: int = 2,
    event_sink: Any = None,
) -> Any:
    """Retry a bridge operation only when replay is explicitly safe.

    Mutating operations must supply an idempotent operation or set
    ``safe_to_retry=False`` so an uncertain response is never replayed.
    """

    maximum_attempts = max(1, min(int(attempts), 3))
    for attempt in range(1, maximum_attempts + 1):
        try:
            return operation()
        except (ConnectionError, TimeoutError, OSError) as exc:
            if callable(event_sink):
                event_sink({
                    "event": "bridge_attempt_failed",
                    "attempt": attempt,
                    "safe_to_retry": bool(safe_to_retry),
                    "error": str(exc),
                })
            if not safe_to_retry or attempt >= maximum_attempts:
                raise
            reconnect()
            if callable(event_sink):
                event_sink({"event": "bridge_reconnected", "attempt": attempt})
    raise RuntimeError("bridge recovery exhausted without a result")


def install_blender_startup_bridge(all_versions=True) -> DCCSetupResult:
    try:
        root = blender_user_root()
        versions = select_versions(root, all_versions=all_versions)
        if not versions:
            return DCCSetupResult(
                host="Blender",
                ok=False,
                message="No Blender user folder found. Open Blender once, then run bridge setup again.",
            )

        installed = []
        current = []
        for version in versions:
            version_root = root / version
            if version_needs_install(version_root):
                install_to_version(version_root)
                installed.append(version)
            else:
                current.append(version)

        if installed:
            return DCCSetupResult(
                host="Blender",
                ok=True,
                installed_versions=installed,
                current_versions=current,
                message="Installed or updated Blender bridge for: " + ", ".join(installed),
                restart_required=True,
            )

        return DCCSetupResult(
            host="Blender",
            ok=True,
            current_versions=current,
            message="Blender bridge startup hook is already installed.",
        )
    except Exception as e:
        return DCCSetupResult(host="Blender", ok=False, message=str(e))


def blender_script_editor_snippet(repo_root=None) -> str:
    root = Path(repo_root or TOOLS_ROOT)
    return f'''# The Entire World Tech Connector Blender bridge setup.
# Paste this into Blender's Scripting workspace and press Run Script.
import sys
from pathlib import Path

repo_root = Path(r"{root}")
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

try:
    import bpy
    from tech_connector.bridges.blender import blender_bridge

    version = "{{}}.{{}}".format(bpy.app.version[0], bpy.app.version[1])
    version_root = blender_bridge.blender_user_root() / version
    blender_bridge.install_to_version(version_root)
    blender_bridge.start_plugin_immediately()
    print("Tech Connector Blender bridge installed for startup and running now. Restart Blender after updates.")
except Exception as exc:
    import traceback
    traceback.print_exc()
    print("Tech Connector Blender bridge setup failed:", exc)
'''


def install_substance_painter_bridge() -> DCCSetupResult:
    try:
        plugin_dir = default_plugin_dir()
        if plugin_needs_install(plugin_dir):
            target = install_to_plugin_dir(plugin_dir)
            return DCCSetupResult(
                host="Substance Painter",
                ok=True,
                installed_versions=[str(target)],
                message="Installed or updated Substance Painter bridge plugin.",
                restart_required=True,
            )

        return DCCSetupResult(
            host="Substance Painter",
            ok=True,
            current_versions=[str(plugin_dir)],
            message="Substance Painter bridge plugin is already installed.",
        )
    except Exception as e:
        return DCCSetupResult(host="Substance Painter", ok=False, message=str(e))


def substance_painter_script_editor_snippet(repo_root=None) -> str:
    root = Path(repo_root or TOOLS_ROOT)
    return f'''# The Entire World Tech Connector Substance Painter bridge setup.
# Paste this into Substance Painter's Python console/script editor and run it.
import sys
from pathlib import Path

repo_root = Path(r"{root}")
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

try:
    from tech_connector.bridges.substance_painter import substance_painter_bridge

    plugin_dir = substance_painter_bridge.default_plugin_dir()
    substance_painter_bridge.install_to_plugin_dir(plugin_dir)
    substance_painter_bridge.start_plugin_immediately()
    print("Tech Connector Substance Painter bridge installed and running now. Restart Painter after updates.")
except Exception as exc:
    import traceback
    traceback.print_exc()
    print("Tech Connector Substance Painter bridge setup failed:", exc)
'''


def install_3dsmax_startup_bridge() -> DCCSetupResult:
    try:
        from tech_connector.bridges.max.max_bridge import (
            PLUGIN_FILENAME,
            PLUGIN_SOURCE_CODE,
            default_startup_dir,
            install_to_startup_dir,
        )

        startup_dir = default_startup_dir()
        target = startup_dir / PLUGIN_FILENAME
        current = target.is_file() and target.read_text(encoding="utf-8") == PLUGIN_SOURCE_CODE
        if current:
            return DCCSetupResult(
                host="3ds Max", ok=True, current_versions=[str(target)],
                message="3ds Max startup bridge is already installed.",
            )
        install_to_startup_dir(startup_dir)
        return DCCSetupResult(
            host="3ds Max", ok=True, installed_versions=[str(target)],
            message=f"Installed the 3ds Max startup bridge to {target}.", restart_required=True,
        )
    except Exception as exc:
        return DCCSetupResult(host="3ds Max", ok=False, message=str(exc))


def max_script_editor_snippet(repo_root=None) -> str:
    root = Path(repo_root or TOOLS_ROOT)
    return f'''# Paste into the 3ds Max Python editor and run.
import sys
repo_root = r"{root}"
if repo_root not in sys.path:
    sys.path.insert(0, repo_root)
from tech_connector.bridges.max import max_bridge
exec(max_bridge.PLUGIN_SOURCE_CODE, globals(), globals())
print("Tech Connector 3ds Max bridge is running for this session.")
'''



def install_gimp_bridge() -> DCCSetupResult:
    """
    Installs the Tech Connector Python-Fu plugin for the current user.

    :return: Result describing the installation outcome.
    """
    try:
        app_data = _roaming_app_data_dir()
        gimp_plugins = app_data / "GIMP" / "2.10" / "plug-ins"
        gimp_plugins.mkdir(parents=True, exist_ok=True)

        from tech_connector.bridges.gimp.gimp_bridge import (
            PLUGIN_FILENAME,
            PLUGIN_SOURCE_CODE,
            default_gimp3_plugin_dir,
            install_gimp3_bridge,
        )
        target_file = gimp_plugins / PLUGIN_FILENAME
        target_file.write_text(PLUGIN_SOURCE_CODE, encoding="utf-8")
        gimp3_target = install_gimp3_bridge(default_gimp3_plugin_dir(app_data))

        return DCCSetupResult(
            host="GIMP",
            ok=True,
            installed_versions=[str(target_file), str(gimp3_target)],
            message=(
                "Installed the GIMP 2.10 and GIMP 3 bridge plug-ins to "
                f"{target_file} and {gimp3_target}."
            ),
            restart_required=True,
        )
    except Exception as exc:
        return DCCSetupResult(host="GIMP", ok=False, message=str(exc))


def install_photoshop_uxp_bridge() -> DCCSetupResult:
    """
    Installs the Tech Connector UXP plugin for the current user.

    :return: Result describing the installation outcome.
    """
    try:
        app_data = _roaming_app_data_dir()
        ps_plugins = app_data / "Adobe" / "UXP" / "Plugins" / "TechConnectorBridge"
        ps_plugins.mkdir(parents=True, exist_ok=True)

        from tech_connector.bridges.photoshop.photoshop_bridge import PLUGIN_JS_SOURCE, PLUGIN_MANIFEST
        (ps_plugins / "manifest.json").write_text(PLUGIN_MANIFEST, encoding="utf-8")
        (ps_plugins / "index.js").write_text(PLUGIN_JS_SOURCE, encoding="utf-8")

        return DCCSetupResult(
            host="Photoshop",
            ok=True,
            message=f"Successfully installed Photoshop UXP bridge to {ps_plugins}",
            restart_required=True,
        )
    except Exception as exc:
        return DCCSetupResult(host="Photoshop", ok=False, message=str(exc))


def _roaming_app_data_dir() -> Path:
    """
    Gets the current user's roaming application-data directory.

    :return: Platform-appropriate roaming application-data directory.
    """

    configured_path = os.environ.get("APPDATA", "").strip()
    if configured_path:
        return Path(configured_path).expanduser()
    return Path.home() / "AppData" / "Roaming"


def auto_reconnect_dcc_bridges(
    bridge_factories: dict[str, Any] | None = None,
    *,
    attempts: int = 2,
) -> dict[str, Any]:
    """Probe DCC bridges and retry safe connection discovery before mutation."""
    results = {}
    if bridge_factories is None:
        from tech_connector.bridges.blender.blender_bridge import BlenderBridge
        from tech_connector.bridges.gimp.gimp_bridge import GimpBridge
        from tech_connector.bridges.houdini.houdini_bridge import HoudiniBridge
        from tech_connector.bridges.max.max_bridge import MaxBridge
        from tech_connector.bridges.maya.maya_bridge import MayaBridge
        from tech_connector.bridges.motionbuilder.motionbuilder_bridge import MotionBuilderBridge
        from tech_connector.bridges.photoshop.photoshop_bridge import PhotoshopBridge
        from tech_connector.bridges.substance_painter.substance_painter_bridge import SubstancePainterBridge
        from tech_connector.bridges.unity.unity_bridge import UnityBridge
        from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge

        bridge_factories = {
            "maya": MayaBridge, "blender": BlenderBridge, "3dsmax": MaxBridge,
            "motionbuilder": MotionBuilderBridge, "houdini": HoudiniBridge,
            "substance_painter": SubstancePainterBridge, "unreal": UnrealBridge,
            "unity": UnityBridge, "photoshop": PhotoshopBridge, "gimp": GimpBridge,
        }

    maximum_attempts = max(1, min(int(attempts), 3))
    for name, bridge_cls in bridge_factories.items():
        try:
            b = bridge_cls()
            port = None
            errors: list[str] = []
            used_attempts = 0
            for attempt in range(1, maximum_attempts + 1):
                used_attempts = attempt
                try:
                    port = b.find_port()
                except Exception as exc:
                    errors.append(str(exc))
                    port = None
                if port is not None:
                    break
                reconnect = getattr(b, "reconnect", None)
                if callable(reconnect) and attempt < maximum_attempts:
                    try:
                        reconnect()
                    except Exception as exc:
                        errors.append(str(exc))
            if name == "unreal" and port is not None and callable(getattr(b, "health_check", None)):
                health = dict(b.health_check(timeout=1.5) or {})
                results[name] = {
                    "connected": bool(health.get("connected")),
                    "port": port,
                    "attempts": used_attempts,
                    "recovered": used_attempts > 1,
                    "identity_readback": bool(health.get("python_available")),
                    "project_name": health.get("project_name"),
                    "loaded_level": health.get("loaded_level"),
                }
            else:
                results[name] = {
                    "connected": port is not None,
                    "port": port,
                    "attempts": used_attempts,
                    "recovered": port is not None and used_attempts > 1,
                }
            if errors:
                results[name]["diagnostics"] = errors[-3:]
            if port is None:
                results[name]["failure_category"] = "bridge_unavailable"
        except Exception as exc:
            results[name] = {
                "connected": False,
                "attempts": 0,
                "recovered": False,
                "failure_category": "bridge_initialization",
                "error": str(exc),
            }

    return results
