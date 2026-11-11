"""Direct Unity socket bridge."""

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


def _unity_named_values(values: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name, value in dict(values or {}).items():
        row: dict[str, Any] = {"name": str(name), "kind": "null", "numbers": [], "text": "", "boolean": False}
        if isinstance(value, bool):
            row.update(kind="bool", boolean=value)
        elif isinstance(value, (int, float)):
            row.update(kind="number", numbers=[float(value)])
        elif isinstance(value, str):
            row.update(kind="string", text=value)
        elif isinstance(value, (list, tuple)):
            row.update(kind="vector", numbers=[float(item) for item in value])
        rows.append(row)
    return rows


def _unity_topology_mesh(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    return {
        "positions": [component for point in value.get("positions") or [] for component in point[:3]],
        "indices": list(value.get("indices") or []),
        "face_sizes": list(value.get("face_sizes") or []),
        "normals": [component for point in value.get("normals") or [] for component in point[:3]],
        "uvs": [component for point in value.get("uvs") or [] for component in point[:2]],
        "submesh_face_counts": list(value.get("submesh_face_counts") or []),
        "expected_topology_sha256": str(value.get("expected_topology_sha256") or ""),
    }


def _unity_solver_sample_operations(channels: Any, bindings: dict[str, str]) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}

    def visit(value: Any, identity: str = "") -> None:
        if isinstance(value, dict):
            explicit_id = str(value.get("source_native_id") or value.get("native_id") or value.get("id") or "")
            native_id = explicit_id or identity
            target = str(bindings.get(native_id) or "")
            if target:
                changes = found.setdefault(target, {})
                if isinstance(value.get("world_matrix"), list):
                    changes["world_matrix"] = value["world_matrix"]
                if isinstance(value.get("translation"), list):
                    changes["translation"] = value["translation"]
                positions = value.get("positions") or value.get("vertices")
                if isinstance(positions, list) and positions and isinstance(positions[0], (list, tuple)):
                    changes["topology_positions"] = positions
            for key, child in value.items():
                visit(child, native_id if explicit_id else str(key))
        elif isinstance(value, list):
            for child in value:
                visit(child, identity)

    visit(channels)
    return [
        {"source_native_id": target, "changes": changes}
        for target, changes in found.items() if changes
    ]


class UnityBridge(DCCBridgeDelegateMixin):
    """Deterministic Unity communication via a small in-Unity Editor socket server."""

    def __init__(self):
        self.init_delegate("unity")

    info = HostBridgeInfo(
        id="unity",
        display_name="Unity",
        protocol="socket-json",
        default_port=7041,
        setup_script="installers/Install_Unity_AI_Studio_Bridge.bat",
        supports_direct_execute=True,
        supports_mcp=True,
    )
    PORT_FILES = [
        str(APP_DIR / "unity_port.txt"),
        str(TOOLS_ROOT / "unity_port.txt"),
    ]
    DEFAULT_PORT = 7041
    MAX_PAYLOAD_BYTES = 64 * 1024 * 1024
    MAX_RESPONSE_BYTES = 8 * 1024 * 1024

    def _candidate_ports(self) -> list[int]:
        return candidate_session_ports(
            "unity",
            port_files=self.PORT_FILES,
            environment_variable="UNITY_COMMAND_PORT",
            default_port=self.DEFAULT_PORT,
            scan_count_variable="UNITY_COMMAND_PORT_SCAN_COUNT",
        )

    def find_ports(self, host="127.0.0.1") -> list[int]:
        return discover_open_ports(self._candidate_ports(), host=host)

    def find_port(self, host="127.0.0.1"):
        ports = self.find_ports(host=host)
        return ports[0] if ports else None

    def execute(self, code: str, timeout: float = 10) -> tuple[bool, str]:
        port = self.find_port()
        if not port:
            return False, "No Unity bridge found. Run Install_Unity_AI_Studio_Bridge.bat once, then restart Unity."
        return self.execute_on_port(code, port=port, timeout=timeout)

    def execute_on_port(self, code: str, *, port: int, timeout: float = 10) -> tuple[bool, str]:
        return self._send_payload({"code": code}, port=int(port), timeout=timeout)

    def execute_command(
        self,
        command: str,
        params: dict[str, Any] | None = None,
        *,
        port: int | None = None,
        timeout: float = 120.0,
    ) -> tuple[bool, str]:
        target_port = int(port or self.find_port() or 0)
        if not target_port:
            return False, "No Unity bridge found. Install the Editor bridge in the target project."
        payload = {"command": str(command or "").strip()}
        payload.update(dict(params or {}))
        return self._send_payload(payload, port=target_port, timeout=timeout)

    @staticmethod
    def _send_payload(payload: dict[str, Any], *, port: int, timeout: float) -> tuple[bool, str]:
        try:
            authorized_payload = dict(payload)
            authorized_payload["bridge_session"] = bridge_session_token("unity")
            encoded = json.dumps(authorized_payload).encode("utf-8") + b"\n"
            if len(encoded) > UnityBridge.MAX_PAYLOAD_BYTES:
                return False, "Unity bridge request exceeded the 1 MiB limit."

            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                s.connect(("127.0.0.1", port))
                s.sendall(encoded)

                chunks = []
                received = 0
                while True:
                    data = s.recv(4096)
                    if not data:
                        break
                    received += len(data)
                    if received > UnityBridge.MAX_RESPONSE_BYTES:
                        return False, "Unity bridge response exceeded the 8 MiB limit."
                    chunks.append(data.decode("utf-8", errors="replace"))
                    if "\n" in chunks[-1]:
                        break

            raw = "".join(chunks).strip()
            if not raw:
                return True, "Unity returned no output."

            try:
                parsed = json.loads(raw)
                result = parsed.get("result") if parsed.get("ok", True) else parsed.get("error")
                if result is None:
                    result = raw
                if isinstance(result, (dict, list)):
                    result = json.dumps(result)
                ok = bool(parsed.get("ok", True)) and not bridge_output_has_error(result)
                return ok, str(result).strip() or "Unity returned no output."
            except Exception:
                return (False, raw) if bridge_output_has_error(raw) else (True, raw)
        except Exception as e:
            return False, str(e)

    def session_info(self, port: int | None = None, timeout: float = 3.0) -> dict:
        port = int(port or self.find_port() or 0)
        if not port:
            return {"ok": False, "error": "No Unity bridge found."}
        ok, raw = self.execute_command("session.info", port=port, timeout=timeout)
        details: dict[str, Any] = {}
        if ok:
            try:
                decoded = json.loads(raw)
                details = dict(decoded) if isinstance(decoded, dict) else {}
            except (TypeError, ValueError, json.JSONDecodeError):
                details = {"scene": str(raw or "")}
        result = {"ok": bool(ok), "port": port, **details}
        result.setdefault("scene", "")
        if not ok:
            result["error"] = str(raw)
        return result

    def export_animation_controller(
        self, asset_path: str, *, port: int | None = None, timeout: float = 30.0,
    ) -> tuple[bool, dict[str, Any] | str]:
        """Export a Unity AnimatorController as versioned, converter-ready reflection data."""
        ok, raw = self.execute_command(
            "animation.export_controller", {"filepath": str(asset_path)}, port=port, timeout=timeout,
        )
        if not ok:
            return False, raw
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            return False, "Unity returned invalid animation export JSON."
        return True, payload if isinstance(payload, dict) else "Unity animation export was not an object."

    def apply_round_trip_patch(
        self,
        operations: list[dict[str, Any]],
        *,
        source_path: str,
        expected_fingerprint: dict[str, Any] | None = None,
        transaction_id: str = "",
        port: int | None = None,
        timeout: float = 60.0,
    ) -> tuple[bool, str]:
        """Apply an approved mapped patch through Unity's typed Undo transaction."""
        payload_operations = []
        for operation in operations:
            changes = dict(operation.get("changes") or {})
            unsupported = sorted(set(changes).difference({
                "translation", "world_matrix", "visible", "animation_curves", "animation_layers",
                "material_parameters", "material_graph", "rig_attributes", "rig_graph",
                "topology_positions", "topology_mesh",
            }))
            if unsupported:
                return False, "Unity round-trip patch does not support: " + ", ".join(unsupported)
            payload_operations.append({
                "source_native_id": str(operation.get("source_native_id") or ""),
                "changes": {
                    "has_translation": "translation" in changes,
                    "translation": list(changes.get("translation") or []),
                    "has_world_matrix": "world_matrix" in changes,
                    "world_matrix": list(changes.get("world_matrix") or []),
                    "has_visible": "visible" in changes,
                    "visible": bool(changes.get("visible", True)),
                    "has_topology_positions": "topology_positions" in changes,
                    "topology_positions": [value for point in changes.get("topology_positions") or [] for value in point],
                    "animation_curves": [
                        {
                            "clip_path": str(curve.get("clip_path") or ""),
                            "relative_path": str(curve.get("relative_path") or ""),
                            "component_type": str(curve.get("component_type") or "UnityEngine.Transform"),
                            "attribute": str(curve.get("attribute") or ""),
                            "layer": str(curve.get("layer") or ""),
                            "pre_wrap_mode": str(curve.get("pre_wrap_mode") or "Default"),
                            "post_wrap_mode": str(curve.get("post_wrap_mode") or "Default"),
                            "keys": [
                                {
                                    "frame": float(key.get("frame", 0.0)),
                                    "value": float(key.get("value", 0.0)),
                                    "in_tangent": float(key.get("in_tangent", 0.0)),
                                    "out_tangent": float(key.get("out_tangent", 0.0)),
                                    "in_weight": float(key.get("in_weight", 0.0)),
                                    "out_weight": float(key.get("out_weight", 0.0)),
                                }
                                for key in curve.get("keys") or []
                            ],
                        }
                        for curve in (changes.get("animation_curves") or []) + (changes.get("animation_layers") or [])
                    ],
                    "material_parameters": _unity_named_values(changes.get("material_parameters")),
                    "rig_attributes": _unity_named_values(changes.get("rig_attributes")),
                    "material_graph_json": json.dumps(changes.get("material_graph"), separators=(",", ":")) if "material_graph" in changes else "",
                    "rig_graph_json": json.dumps(changes.get("rig_graph"), separators=(",", ":")) if "rig_graph" in changes else "",
                    "has_topology_mesh": "topology_mesh" in changes,
                    "topology_mesh": _unity_topology_mesh(changes.get("topology_mesh")),
                },
            })
        fingerprint = dict(expected_fingerprint or {})
        return self.execute_command(
            "scene.apply_round_trip_patch",
            {
                "source_path": str(source_path or ""),
                "expected_source_size": int(fingerprint.get("size", 0) or 0),
                "transaction_id": str(transaction_id or ""),
                "operations": payload_operations,
            },
            port=port,
            timeout=timeout,
        )

    def reconstruct_procedural_feature(
        self,
        operation: dict[str, Any],
        *,
        port: int | None = None,
        timeout: float = 120.0,
    ) -> tuple[bool, str]:
        """Route an approved native graph payload to a registered Unity graph handler."""
        return self.execute_command(
            "scene.reconstruct_procedural_feature",
            {
                "source_native_id": str(operation.get("source_native_id") or ""),
                "feature": str(operation.get("feature") or ""),
                "native_payload_json": json.dumps(operation.get("native_payload"), separators=(",", ":")),
            },
            port=port,
            timeout=timeout,
        )

    def apply_solver_capsule_sample(
        self,
        sample: dict[str, Any],
        *,
        bindings: dict[str, str],
        port: int | None = None,
        timeout: float = 120.0,
    ) -> tuple[bool, str]:
        """Replay recognized evaluated transform and vertex samples through Unity Undo."""
        operations = _unity_solver_sample_operations(sample.get("channels"), bindings)
        if not operations:
            return False, "The solver sample contains no bound Unity transform or deformation results."
        return self.apply_round_trip_patch(
            operations,
            source_path="",
            transaction_id=f"solver-replay-{sample.get('sampled_frame', 0)}",
            port=port,
            timeout=timeout,
        )

    def sessions(self, host="127.0.0.1") -> list[dict]:
        return [self.session_info(port=port) for port in self.find_ports(host=host)]

    def get_selection_code(self) -> str:
        return "Selection.activeGameObject != null ? Selection.activeGameObject.name : \"No Selection\""

    def get_current_file_code(self) -> str:
        return "EditorSceneManager.GetActiveScene().path"

    def get_scene_objects_code(self) -> str:
        return "string.Join(\", \", Array.ConvertAll(GameObject.FindObjectsOfType<GameObject>(), go => go.name))"

    def get_scene_snapshot_code(self, *, selected_only: bool = False, limit: int = 500, **_kwargs) -> str:
        from tech_connector.game_engine.integration.scene_snapshot_provider import unity_scene_snapshot_code

        return unity_scene_snapshot_code(selected_only=selected_only, limit=limit)

    def get_scene_snapshot(
        self,
        *,
        selected_only: bool = False,
        include_geometry: bool = True,
        include_materials: bool = True,
        limit: int = 500,
        **_kwargs,
    ) -> tuple:
        from tech_connector.game_engine.integration.scene_snapshot_provider import parse_scene_snapshot_output

        port = _kwargs.get("port")
        ok, raw = self.execute_command(
            "scene.snapshot",
            {
                "selected_only": bool(selected_only),
                "include_geometry": bool(include_geometry),
                "include_materials": bool(include_materials),
                "limit": max(1, int(limit)),
            },
            port=int(port) if port is not None else None,
        )
        if not ok:
            return False, raw
        return parse_scene_snapshot_output(raw, "unity")
