"""Authenticated localhost bridge for the Godot Editor plugin."""

from __future__ import annotations

import json
import socket
from typing import Any

from tech_connector.bridges.error_detection import bridge_output_has_error
from tech_connector.bridges.host_bridge import HostBridgeInfo
from tech_connector.bridges.session_authorization import bridge_session_token
from tech_connector.bridges.session_discovery import candidate_session_ports, discover_open_ports
from tech_connector.models.constants import APP_DIR, TOOLS_ROOT
from tech_connector.services.modular_provider_utils import DCCBridgeDelegateMixin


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
        return discover_open_ports(candidates, host=host)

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
        target_port = int(port or self.find_port() or 0)
        if not target_port:
            return False, "No Godot bridge found. Install and enable the Tech Connector editor plugin in the project."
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
