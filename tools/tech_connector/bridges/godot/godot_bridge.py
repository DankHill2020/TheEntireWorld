"""Authenticated localhost bridge for the Godot Editor plugin."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import json
from pathlib import Path
import socket
import time
from typing import Any

from tech_connector.bridges.error_detection import bridge_output_has_error
from tech_connector.bridges.host_bridge import HostBridgeInfo
from tech_connector.bridges.session_authorization import bridge_session_token
from tech_connector.bridges.session_discovery import candidate_session_ports, discover_open_ports
from tech_connector.models.constants import APP_DIR, TOOLS_ROOT
from tech_connector.services.modular_provider_utils import DCCBridgeDelegateMixin


_SAVE_PROTOCOL = "scene.save_reviewed.v1"
_SAVE_REVIEW = ContextVar("godot_scene_save_review", default=None)


def _checked_project(project_root):
    root = Path(project_root)
    if not root.is_absolute() or root.resolve(strict=True) != root or not root.is_dir():
        raise ValueError("Godot requires an absolute, unredirected project directory.")
    return root


def _pin_scene(root, session, port, identity):
    """Use independent session metadata and disk bytes, never a save receipt."""
    from tech_connector.services.state_inspection import inspect_project_output

    if (identity.get("ok") is not True or identity.get("scene_save_protocol") != _SAVE_PROTOCOL
            or not identity.get("session_id") or not identity.get("scene_root_id")):
        raise ValueError("Update the Godot plugin and open an existing scene for reviewed saves.")
    if (type(port) is not int or not 1 <= port <= 65535
            or identity.get("active_port") != port or identity.get("port") != port
            or any(session.get(k, port) != port for k in ("port", "active_port"))):
        raise ValueError("Godot bridge port does not match the reviewed session.")
    pid = identity.get("process_id")
    if (type(pid) is not int or pid <= 0 or not ({"process_id", "pid"} & session.keys())
            or any(type(session.get(k, pid)) is not int or session.get(k, pid) != pid for k in ("pid", "process_id"))
            or any(session.get(k, identity[k]) != identity[k] for k in ("session_id", "scene_root_id"))):
        raise ValueError("The reviewed Godot process, session or root instance changed.")
    if (Path(identity.get("project_path") or "") != root or Path(session.get("project_path") or "") != root):
        raise ValueError("The active Godot project differs from the reviewed directory.")
    scene = identity.get("scene")
    if (not isinstance(scene, str) or not scene.startswith("res://")
            or not ({"scene", "scene_path"} & session.keys())
            or any(session.get(k, scene) != scene for k in ("scene", "scene_path"))):
        raise ValueError("The active Godot scene differs from the reviewed scene.")
    parts = scene[6:].split("/")
    if (any(part in ("", ".", "..") or ":" in part or "\\" in part for part in parts)
            or Path(parts[-1]).suffix.lower() not in {".tscn", ".scn"}):
        raise ValueError("Only saved Godot scenes inside the reviewed project can be measured.")
    path = root.joinpath(*parts)
    if "absolute_path" in session and Path(session["absolute_path"]) != path:
        raise ValueError("Godot scene path does not match the reviewed file.")
    measured = inspect_project_output(root, str(path))["state"]
    if not measured.get("sha256"):
        raise ValueError("A reviewed Godot save requires an existing scene file.")
    return {"project_path": str(root), "scene_path": scene, "absolute_path": str(path),
            "process_id": pid, "session_id": identity["session_id"], "scene_root_id": identity["scene_root_id"],
            "port": port, "sha256": measured["sha256"]}


def read_scene_save(project_root, session, port):
    """Resolve the editor's current scene and version without mutating the project."""
    root = _checked_project(project_root)
    if not isinstance(session, dict) or type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("A pinned Godot editor session and bridge port are required.")
    return _pin_scene(root, session, port, GodotBridge().session_info(port=port))


@contextmanager
def guard_scene_save(observed):
    """Bind only this dispatch to the exact editor, root object and project file."""
    review = dict(observed)
    required = {"project_path", "scene_path", "absolute_path", "process_id", "session_id",
                "scene_root_id", "port", "sha256"}
    if set(review) != required or not all(review.values()) or _SAVE_REVIEW.get() is not None:
        raise ValueError("Expected one complete Godot scene review.")
    token = _SAVE_REVIEW.set(review)
    try:
        yield
    finally:
        _SAVE_REVIEW.reset(token)


class GodotBridge(DCCBridgeDelegateMixin):
    """Deterministic communication with the Godot 4 editor plugin."""

    info = HostBridgeInfo(
        id="godot",
        display_name="Godot",
        protocol="socket-json",
        default_port=7071,
        setup_script="installers/Install_Godot_AI_Studio_Bridge.bat",
        supports_direct_execute=False,
        supports_mcp=True,
    )
    PORT_FILES = [str(APP_DIR / "godot_port.txt"), str(TOOLS_ROOT / "godot_port.txt")]
    DEFAULT_PORT = 7071
    MAX_RESPONSE_BYTES = 8 * 1024 * 1024

    def __init__(self) -> None:
        self.init_delegate("godot")

    def find_ports(self, host: str = "127.0.0.1") -> list[int]:
        candidates = candidate_session_ports(
            "godot",
            port_files=self.PORT_FILES,
            environment_variable="GODOT_COMMAND_PORT",
            default_port=self.DEFAULT_PORT,
            scan_count_variable="GODOT_COMMAND_PORT_SCAN_COUNT",
            default_scan_count=20,
        )
        return [port for port in discover_open_ports(candidates, host=host)
                if self.session_info(port=port, timeout=.75).get("ok")]

    def find_port(self, host: str = "127.0.0.1") -> int | None:
        ports = self.find_ports(host=host)
        return ports[0] if ports else None

    def execute_command(
        self,
        command: str,
        params: dict[str, Any] | None = None,
        *,
        port: int | None = None,
        timeout: float = 30.0,
    ) -> tuple[bool, str]:
        command = str(command or "").strip()
        if command == _SAVE_PROTOCOL:
            return False, "Reviewed saves must use the regular scene.save command with a pinned review."
        review = _SAVE_REVIEW.get() if command == "scene.save" else None
        if review is not None and (port != review["port"] or params):
            return False, "Godot save arguments differ from the reviewed session."
        target_port = int(port or self.find_port() or 0)
        if not target_port:
            return False, "No Godot bridge found. Install and enable the Tech Connector editor plugin in the project."
        deadline = time.monotonic() + max(.01, float(timeout))
        if command != "session.info":
            identity = self.session_info(port=target_port, timeout=min(2.0, timeout))
            if not identity.get("ok"):
                return False, str(identity.get("error") or "The selected endpoint is not a verified Godot editor")
            if review is not None:
                try:
                    current = _pin_scene(_checked_project(review["project_path"]), review, target_port, identity)
                except (OSError, ValueError, TypeError) as exc:
                    return False, f"Godot scene could not be confirmed before saving: {exc}"
                if current != review:
                    return False, "The Godot scene file changed after review."
                # Never send scene.save with extra fields. An older plugin would
                # ignore the preconditions and save whichever tab is active.
                command = _SAVE_PROTOCOL
                params = {**review, "project_path": identity["project_path"],
                          "absolute_path": Path(review["absolute_path"]).as_posix(),
                          "process_id": str(review["process_id"])}
            timeout = deadline - time.monotonic()
            if timeout <= 0:
                return False, "Godot session verification exhausted the request timeout"
        payload = {
            "command": str(command or "").strip(),
            "params": dict(params or {}),
            "bridge_session": bridge_session_token("godot"),
        }
        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8") + b"\n"
        try:
            with socket.create_connection(("127.0.0.1", target_port), timeout=timeout) as stream:
                stream.settimeout(timeout)
                stream.sendall(encoded)
                chunks: list[bytes] = []
                total = 0
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False, "Godot bridge reached its request deadline."
                    stream.settimeout(remaining)
                    chunk = stream.recv(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                    if total > self.MAX_RESPONSE_BYTES:
                        return False, "Godot bridge response exceeded the 8 MiB limit."
                    if b"\n" in chunk:
                        break
            raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
            if not raw:
                return False, "Godot bridge returned no response."
            response = json.loads(raw)
            result = response.get("result") if response.get("ok") else response.get("error")
            # An open scan port may belong to another JSON bridge. Require
            # Godot's existing session contract before accepting its response.
            if command == "session.info" and response.get("ok"):
                details = json.loads(result) if isinstance(result, str) and result.startswith("{") else result
                if (not isinstance(details, dict) or not str(details.get("godot_version") or "")
                        or type(details.get("process_id")) is not int or details["process_id"] <= 0
                        or not isinstance(details.get("project_path"), str) or not details["project_path"]):
                    return False, "This endpoint did not return a Godot editor session identity. No development command was sent."
            if review is not None and response.get("ok"):
                if (not isinstance(result, dict) or result.get("saved") is not True
                        or result.get("scene_path") != review["scene_path"]
                        or Path(result.get("absolute_path") or "") != Path(review["absolute_path"])
                        or result.get("protocol") != _SAVE_PROTOCOL):
                    return False, "Unexpected reviewed Godot save response. Inspect the file before retrying."
                result = {key: result[key] for key in ("scene_path", "absolute_path", "saved")}
            if isinstance(result, (dict, list)):
                result = json.dumps(result, sort_keys=True)
            ok = bool(response.get("ok")) and not bridge_output_has_error(result)
            return ok, str(result or "")
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            return False, f"Godot bridge request failed: {exc}"

    def session_info(self, port: int | None = None, timeout: float = 3.0) -> dict[str, Any]:
        target_port = int(port or self.find_port() or 0)
        if not target_port:
            return {"ok": False, "error": "No Godot bridge found."}
        ok, raw = self.execute_command("session.info", port=target_port, timeout=timeout)
        details: dict[str, Any] = {}
        if ok:
            try:
                decoded = json.loads(raw)
                details = dict(decoded) if isinstance(decoded, dict) else {}
            except (TypeError, ValueError, json.JSONDecodeError):
                details = {"scene": str(raw or "")}
        result = {"ok": ok, "port": target_port, **details}
        if not ok:
            result["error"] = raw
        return result

    def sessions(self, host: str = "127.0.0.1") -> list[dict[str, Any]]:
        return [self.session_info(port=port) for port in self.find_ports(host=host)]

    def get_scene_snapshot(self, **kwargs: Any) -> tuple[bool, object]:
        ok, raw = self.execute_command(
            "scene.snapshot",
            {
                "selected_only": bool(kwargs.get("selected_only", False)),
                "limit": max(1, int(kwargs.get("limit", 500))),
            },
            port=kwargs.get("port"),
            timeout=float(kwargs.get("timeout", 30.0)),
        )
        if not ok:
            return False, raw
        try:
            return True, json.loads(raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            return False, "Godot returned invalid scene snapshot JSON."
