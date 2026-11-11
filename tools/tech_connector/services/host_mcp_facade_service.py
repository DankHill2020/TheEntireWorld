"""Shared MCP-facing facade over Tech Connector's deterministic host bridges."""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from typing import Any, Callable

from tech_connector.bridges.host_bridge import (
    PortBoundHostBridge,
    call_python_function_via_execute,
)
from tech_connector.game_engine.integration.dcc_host_qualification_service import (
    HOST_ROLE_PROFILES,
    bridge_for_host,
)
from tech_connector.game_engine.integration.dcc_operation_service import (
    dcc_operation_registry,
)


MCP_HOSTS = (
    "maya", "unreal", "blender", "houdini", "unity", "motionbuilder",
    "3dsmax", "substance_painter", "photoshop", "gimp", "godot",
)
MUTATION_ENV = "TECH_CONNECTOR_MCP_ALLOW_MUTATION"
RAW_EXECUTION_ENV = "TECH_CONNECTOR_MCP_ALLOW_RAW_EXECUTION"


class HostMcpFacade:
    """Expose one host through stable, structured, least-authority operations."""

    def __init__(
        self,
        host: str,
        *,
        bridge: Any | None = None,
        bridge_factory: Callable[[str], Any] = bridge_for_host,
        environment: dict[str, str] | None = None,
    ) -> None:
        key = str(host or "").strip().casefold()
        if key == "max":
            key = "3dsmax"
        if key not in MCP_HOSTS:
            raise ValueError(f"Unsupported MCP host: {host}")
        self.host = key
        self.bridge = bridge if bridge is not None else bridge_factory(key)
        self.environment = environment if environment is not None else os.environ
        self.selected_port: int | None = None
        self._indexed_tools: list[dict[str, Any]] | None = None

    def status(self) -> dict[str, Any]:
        started = time.perf_counter()
        ports = self._find_ports()
        session_info = getattr(self.bridge, "session_info", None)
        verified_ports: list[int] = []
        session_errors: dict[str, str] = {}
        if callable(session_info):
            for port in ports:
                try:
                    row = dict(session_info(port=port) or {})
                except Exception as exc:
                    row = {"ok": False, "error": str(exc)}
                if row.get("ok"):
                    verified_ports.append(port)
                else:
                    session_errors[str(port)] = str(row.get("error") or "Session verification failed.")
        else:
            verified_ports = list(ports)
        selected = (
            self.selected_port
            if self.selected_port in verified_ports
            else (verified_ports[0] if verified_ports else None)
        )
        from tech_connector.services.api_catalog_service import count_dcc_api_functions
        from tech_connector.services.dcc.native_api_catalog_service import NATIVE_API_ROOTS

        indexed_tool_count = count_dcc_api_functions(self.host)
        return {
            "schema": "tech_connector.host_mcp_status.v1",
            "host": self.host,
            "connected": bool(verified_ports),
            "transport_reachable": bool(ports),
            "ports": ports,
            "verified_ports": verified_ports,
            "selected_port": selected,
            "session_errors": session_errors,
            "operation_count": len(dcc_operation_registry(self.host)),
            "indexed_tool_count": indexed_tool_count,
            "indexed_tool_discovery": "indexed_tool_catalog",
            "native_api_roots": list(NATIVE_API_ROOTS.get(self.host, ())),
            "native_api_discovery": "native_api_catalog",
            "mutation_enabled": self._enabled(MUTATION_ENV),
            "raw_execution_enabled": self._enabled(RAW_EXECUTION_ENV),
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
        }

    def native_api_catalog(
        self,
        namespace: str = "",
        query: str = "",
        *,
        limit: int = 100,
        offset: int = 0,
        timeout: float = 20.0,
    ) -> dict[str, Any]:
        """Browse every live callable under an approved native API namespace."""
        from tech_connector.services.dcc.native_api_catalog_service import (
            native_catalog_source,
            parse_native_catalog_output,
            validate_native_namespace,
        )

        try:
            target = validate_native_namespace(self.host, namespace)
            raw = self._execute_native_inspection(native_catalog_source(target), timeout)
            payload = parse_native_catalog_output(raw)
        except Exception as exc:
            return {
                "ok": False,
                "host": self.host,
                "namespace": str(namespace or ""),
                "error": str(exc),
            }
        needle = str(query or "").strip().casefold()
        members = [
            dict(item)
            for item in payload.get("members") or []
            if not needle
            or needle in str(item.get("name") or "").casefold()
            or needle in str(item.get("path") or "").casefold()
        ]
        start = max(0, int(offset))
        maximum = min(500, max(1, int(limit)))
        selected = members[start : start + maximum]
        return {
            "schema": "tech_connector.host_mcp_native_api_catalog.v1",
            "ok": True,
            "host": self.host,
            "namespace": target,
            "query": str(query or ""),
            "total_in_namespace": int(payload.get("total") or len(payload.get("members") or [])),
            "matched": len(members),
            "offset": start,
            "limit": maximum,
            "members": selected,
            "next_offset": start + len(selected) if start + len(selected) < len(members) else None,
            "schema_tool": f"{self._tool_prefix()}_native_api_schema",
            "invocation_tool": f"{self._tool_prefix()}_run_native_api",
        }

    def native_api_schema(self, path: str, *, timeout: float = 20.0) -> dict[str, Any]:
        """Return a live native callable's exact signature and documentation."""
        from tech_connector.services.dcc.native_api_catalog_service import (
            native_api_schema_source,
            parse_native_api_schema_output,
            validate_native_namespace,
        )

        try:
            target = validate_native_namespace(self.host, path)
            raw = self._execute_native_inspection(native_api_schema_source(target), timeout)
            payload = parse_native_api_schema_output(raw)
            return {
                "ok": True,
                "host": self.host,
                "native_api": payload,
                "invocation": {
                    "tool": f"{self._tool_prefix()}_run_native_api",
                    "path": target,
                    "approval_required": True,
                },
            }
        except Exception as exc:
            return {
                "ok": False,
                "host": self.host,
                "path": str(path or ""),
                "error": str(exc),
            }

    def run_native_api(
        self,
        path: str,
        args: list[Any] | None = None,
        kwargs: dict[str, Any] | None = None,
        *,
        approved: bool = False,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Invoke one validated native API path through the controlled api.call gate."""
        from tech_connector.services.dcc.native_api_catalog_service import validate_native_namespace

        try:
            target = validate_native_namespace(self.host, path)
        except Exception as exc:
            return {"ok": False, "host": self.host, "path": str(path or ""), "error": str(exc)}
        operation = dcc_operation_registry(self.host).get("api.call")
        if operation is not None:
            return self.run_operation(
                "api.call",
                {"function": target, "args": list(args or []), "kwargs": dict(kwargs or {})},
                approved=approved,
                timeout=timeout,
            )
        return self._run_controlled_python_callable(
            target,
            args=args,
            kwargs=kwargs,
            approved=approved,
            timeout=timeout,
            operation="native_api.call",
        )

    def _execute_native_inspection(self, code: str, timeout: float) -> Any:
        bridge = self._bound_bridge()
        execute = getattr(bridge, "execute_python", None) or getattr(bridge, "execute", None)
        if not callable(execute):
            raise RuntimeError("The connected host bridge does not support native API inspection.")
        response = execute(str(code), timeout=float(timeout))
        ok, payload = self._normalize_response(response)
        if not ok:
            raise RuntimeError(str(payload))
        return self._decode(payload)

    def indexed_tool_catalog(
        self,
        query: str = "",
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Search every public project-indexed function for this host."""
        tools = self._indexed_tool_rows()
        terms = {
            token
            for token in re.findall(r"[a-z0-9_]+", str(query or "").casefold())
            if len(token) > 1
        }
        ranked: list[tuple[int, dict[str, Any]]] = []
        for item in tools:
            haystack = " ".join(
                str(item.get(key) or "")
                for key in ("name", "entry_point", "signature", "docstring")
            ).casefold()
            score = sum(4 if term in str(item.get("name") or "").casefold() else 1 for term in terms if term in haystack)
            if terms and score <= 0:
                continue
            ranked.append((score, item))
        ranked.sort(key=lambda pair: (-pair[0], str(pair[1].get("entry_point") or "").casefold()))
        start = max(0, int(offset))
        maximum = min(200, max(1, int(limit)))
        selected = [item for _score, item in ranked[start : start + maximum]]
        return {
            "schema": "tech_connector.host_mcp_indexed_tools.v1",
            "host": self.host,
            "query": str(query or ""),
            "total_indexed": len(tools),
            "matched": len(ranked),
            "offset": start,
            "limit": maximum,
            "tools": [self._compact_indexed_tool(item) for item in selected],
            "next_offset": start + len(selected) if start + len(selected) < len(ranked) else None,
            "invocation_tool": f"{self._tool_prefix()}_run_indexed_tool",
        }

    def indexed_tool_schema(self, entry_point: str) -> dict[str, Any]:
        """Return the complete indexed signature and source evidence for one tool."""
        requested = str(entry_point or "").strip()
        exact = [
            row
            for row in self._indexed_tool_rows()
            if requested == str(row.get("entry_point") or "")
        ]
        matches = exact or [
            row
            for row in self._indexed_tool_rows()
            if requested == str(row.get("name") or "")
            or requested in {str(value) for value in row.get("api_names") or []}
        ]
        if not matches:
            return {
                "ok": False,
                "host": self.host,
                "entry_point": requested,
                "error": "The requested function is not present in the project DCC index.",
            }
        if len(matches) > 1:
            return {
                "ok": False,
                "host": self.host,
                "entry_point": requested,
                "status": "ambiguous",
                "matches": [str(row.get("entry_point") or "") for row in matches[:20]],
                "error": "The indexed function name is ambiguous; use one complete entry point.",
            }
        item = matches[0]
        return {
            "ok": True,
            "host": self.host,
            "tool": dict(item),
            "invocation": {
                "tool": f"{self._tool_prefix()}_run_indexed_tool",
                "entry_point": item["entry_point"],
                "approval_required": True,
            },
        }

    def run_indexed_tool(
        self,
        entry_point: str,
        args: list[Any] | None = None,
        kwargs: dict[str, Any] | None = None,
        *,
        approved: bool = False,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Execute one source-indexed host function through the typed tool.call gate."""
        schema = self.indexed_tool_schema(entry_point)
        if not schema.get("ok"):
            return schema
        resolved = str((schema.get("tool") or {}).get("entry_point") or "")
        operation = dcc_operation_registry(self.host).get("tool.call")
        if operation is not None:
            return self.run_operation(
                "tool.call",
                {"function": resolved, "args": list(args or []), "kwargs": dict(kwargs or {})},
                approved=approved,
                timeout=timeout,
            )
        return self._run_controlled_python_callable(
            resolved,
            args=args,
            kwargs=kwargs,
            approved=approved,
            timeout=timeout,
            operation="indexed_tool.call",
        )

    def _run_controlled_python_callable(
        self,
        function_path: str,
        *,
        args: list[Any] | None,
        kwargs: dict[str, Any] | None,
        approved: bool,
        timeout: float,
        operation: str,
    ) -> dict[str, Any]:
        """Invoke an already validated callable through a Python-capable host bridge."""
        required = ["approved=true", f"{MUTATION_ENV}=1", f"{RAW_EXECUTION_ENV}=1"]
        if not (
            approved
            and self._enabled(MUTATION_ENV)
            and self._enabled(RAW_EXECUTION_ENV)
        ):
            return {
                "ok": False,
                "status": "approval_required",
                "host": self.host,
                "operation": operation,
                "required_controls": required,
                "error": "Callable execution is disabled until user approval and both installation policies allow it.",
            }
        bridge_info = getattr(self.bridge, "info", None)
        if bridge_info is not None and not bool(
            getattr(bridge_info, "supports_direct_execute", False)
        ):
            return {
                "ok": False,
                "status": "unsupported",
                "host": self.host,
                "operation": operation,
                "error": "This bridge exposes typed commands but does not support Python execution.",
            }
        request_id = str(uuid.uuid4())
        started = time.perf_counter()
        try:
            response = call_python_function_via_execute(
                self._bound_bridge(),
                function_path,
                args=list(args or []),
                kwargs=dict(kwargs or {}),
                sys_paths=getattr(self.bridge, "SYS_PATHS", ()),
                timeout=timeout,
            )
            ok, payload = self._normalize_response(response)
            error = "" if ok else str(payload)
        except Exception as exc:
            ok, payload, error = False, None, str(exc)
        status = "completed" if ok else "failed"
        if not ok and (
            "does not support Python execution" in error
            or "does not support explicit endpoint execution" in error
        ):
            status = "unsupported"
        return {
            "schema": "tech_connector.host_mcp_operation_receipt.v1",
            "request_id": request_id,
            "ok": bool(ok),
            "status": status,
            "host": self.host,
            "session_port": self._target_port(),
            "operation": operation,
            "function": function_path,
            "mutates_project": True,
            "requires_raw_execution": True,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "result": self._decode(payload) if ok else None,
            "error": error,
        }

    def _indexed_tool_rows(self) -> list[dict[str, Any]]:
        if self._indexed_tools is None:
            from tech_connector.services.api_catalog_service import discover_dcc_api_catalog

            catalog = discover_dcc_api_catalog(hosts=(self.host,))
            self._indexed_tools = [
                dict(item) for item in (catalog.get("hosts") or {}).get(self.host, [])
            ]
        return self._indexed_tools

    @staticmethod
    def _compact_indexed_tool(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "name": str(item.get("name") or ""),
            "entry_point": str(item.get("entry_point") or ""),
            "signature": str(item.get("signature") or ""),
            "description": " ".join(str(item.get("docstring") or "").split())[:320],
            "api_names": list(item.get("api_names") or []),
            "source": f"{item.get('file_path', '')}:{item.get('line', 0)}",
            "approval_required": True,
        }

    def sessions(self) -> dict[str, Any]:
        ports = self._find_ports()
        rows = []
        session_info = getattr(self.bridge, "session_info", None)
        for port in ports:
            if callable(session_info):
                try:
                    row = dict(session_info(port=port) or {})
                except Exception as exc:
                    row = {"ok": False, "port": port, "error": str(exc)}
            else:
                row = {"ok": True, "port": port}
            row.setdefault("port", port)
            row["selected"] = port == self.selected_port
            rows.append(row)
        return {
            "schema": "tech_connector.host_mcp_sessions.v1",
            "host": self.host,
            "selected_port": self.selected_port,
            "sessions": rows,
        }

    def select_session(self, port: int) -> dict[str, Any]:
        requested = int(port)
        ports = self._find_ports()
        if requested not in ports:
            return {
                "ok": False,
                "host": self.host,
                "requested_port": requested,
                "available_ports": ports,
                "error": "The requested host session is not currently reachable.",
            }
        self.selected_port = requested
        return {"ok": True, "host": self.host, "selected_port": requested}

    def operation_catalog(self) -> dict[str, Any]:
        operations = []
        for key, operation in sorted(dcc_operation_registry(self.host).items()):
            operations.append({
                "key": key,
                "label": str(getattr(operation, "label", key)),
                "description": str(getattr(operation, "description", "")),
                "required": list(getattr(operation, "required", ()) or ()),
                "optional": dict(getattr(operation, "optional", {}) or {}),
                "mutates_project": bool(getattr(operation, "mutates_project", False)),
                "requires_raw_execution": self._requires_raw_execution(operation),
                "execution_mode": str(getattr(operation, "execution_mode", "host_native")),
            })
        profile = HOST_ROLE_PROFILES.get(self.host)
        return {
            "schema": "tech_connector.host_mcp_operation_catalog.v1",
            "host": self.host,
            "role": str(getattr(profile, "role", "")),
            "operations": operations,
        }

    def capability_manifest(self) -> dict[str, Any]:
        """Return official references, native access, workflows, and proof state."""
        from tech_connector.game_engine.integration.dcc_capability_manifest_service import (
            build_dcc_capability_manifest,
        )

        return build_dcc_capability_manifest(host=self.host)

    def workflow_catalog(self) -> dict[str, Any]:
        """Return versioned, safety-described workflows for this host."""
        manifest = self.capability_manifest()
        row = dict((manifest.get("hosts") or {}).get(self.host) or {})
        return {
            "schema": "tech_connector.host_mcp_workflow_catalog.v1",
            "host": self.host,
            "readiness": str(row.get("readiness") or "access_only"),
            "workflows": list(row.get("workflows") or []),
        }

    def offline_api_qualification(self) -> dict[str, Any]:
        """Run official API and workflow-contract checks without a live host."""
        from tech_connector.game_engine.integration.dcc_offline_api_qualification_service import (
            qualify_offline_dcc_api_contracts,
        )

        report = qualify_offline_dcc_api_contracts()
        row = next(item for item in report["hosts"] if item["host"] == self.host)
        return {
            "schema": report["schema"],
            "checked_at": report["checked_at"],
            "evidence_class": report["evidence_class"],
            "live_host_claim": False,
            "host": row,
            "limitations": list(report["limitations"]),
        }

    def validate_operation(self, operation_key: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        operation = dcc_operation_registry(self.host).get(str(operation_key or "").strip())
        values = dict(params or {})
        if operation is None:
            return {
                "ok": False,
                "host": self.host,
                "operation": operation_key,
                "errors": ["Operation is not registered for this host."],
            }
        missing = [name for name in operation.required if name not in values or values.get(name) in (None, "")]
        known = set(operation.required) | set(operation.optional)
        unknown = sorted(set(values) - known)
        errors = [f"Missing required parameter: {name}" for name in missing]
        return {
            "ok": not errors,
            "host": self.host,
            "operation": operation.key,
            "mutates_project": bool(operation.mutates_project),
            "requires_raw_execution": self._requires_raw_execution(operation),
            "errors": errors,
            "warnings": [f"Unrecognized parameter will be forwarded: {name}" for name in unknown],
            "resolved_params": {**dict(operation.optional), **values},
        }

    def run_operation(
        self,
        operation_key: str,
        params: dict[str, Any] | None = None,
        *,
        approved: bool = False,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        validation = self.validate_operation(operation_key, params)
        if not validation.get("ok"):
            return validation
        operation = dcc_operation_registry(self.host)[str(operation_key).strip()]
        if operation.mutates_project and not (approved and self._enabled(MUTATION_ENV)):
            return {
                "ok": False,
                "status": "approval_required",
                "host": self.host,
                "operation": operation.key,
                "mutates_project": True,
                "required_controls": ["approved=true", f"{MUTATION_ENV}=1"],
                "error": "MCP mutation is disabled until both user approval and installation policy allow it.",
            }
        if self._requires_raw_execution(operation) and not self._enabled(RAW_EXECUTION_ENV):
            return {
                "ok": False,
                "status": "approval_required",
                "host": self.host,
                "operation": operation.key,
                "mutates_project": bool(operation.mutates_project),
                "requires_raw_execution": True,
                "required_controls": ["approved=true", f"{MUTATION_ENV}=1", f"{RAW_EXECUTION_ENV}=1"],
                "error": "This registered operation can execute arbitrary host code and raw execution is disabled.",
            }
        request_id = str(uuid.uuid4())
        started = time.perf_counter()
        try:
            ok, payload = self._execute_operation(operation, validation["resolved_params"], float(timeout))
            error = "" if ok else str(payload)
        except Exception as exc:
            ok, payload, error = False, None, str(exc)
        return {
            "schema": "tech_connector.host_mcp_operation_receipt.v1",
            "request_id": request_id,
            "ok": bool(ok),
            "status": "completed" if ok else "failed",
            "host": self.host,
            "session_port": self._target_port(),
            "operation": operation.key,
            "mutates_project": bool(operation.mutates_project),
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "result": self._decode(payload) if ok else None,
            "error": error,
        }

    def execute_python(self, code: str, *, approved: bool = False, timeout: float = 30.0) -> dict[str, Any]:
        if not (approved and self._enabled(MUTATION_ENV) and self._enabled(RAW_EXECUTION_ENV)):
            return {
                "ok": False,
                "status": "approval_required",
                "host": self.host,
                "required_controls": ["approved=true", f"{MUTATION_ENV}=1", f"{RAW_EXECUTION_ENV}=1"],
                "error": "Raw host execution is disabled. Prefer a registered typed operation.",
            }
        bridge_info = getattr(self.bridge, "info", None)
        if bridge_info is not None and not bool(getattr(bridge_info, "supports_direct_execute", False)):
            return {
                "ok": False,
                "status": "unsupported",
                "host": self.host,
                "error": "This bridge exposes typed commands but does not support raw host execution.",
            }
        bridge = self._bound_bridge()
        execute = getattr(bridge, "execute", None) if self.selected_port is not None else (
            getattr(bridge, "execute_python", None) or getattr(bridge, "execute", None)
        )
        if not callable(execute):
            return {"ok": False, "status": "unsupported", "host": self.host, "error": "Bridge has no raw execution endpoint."}
        try:
            response = execute(str(code), timeout=float(timeout))
            ok, payload = self._normalize_response(response)
            return {"ok": ok, "host": self.host, "session_port": self._target_port(), "result": self._decode(payload) if ok else None, "error": "" if ok else str(payload)}
        except Exception as exc:
            return {"ok": False, "host": self.host, "error": str(exc)}

    def _execute_operation(self, operation: Any, params: dict[str, Any], timeout: float) -> tuple[bool, Any]:
        if str(getattr(operation, "execution_mode", "host_native")) == "user_delegated":
            return False, "Operation is intentionally user-delegated and cannot run through MCP."
        if self.host == "maya" and str(operation.function).startswith("ai_studio.maya.generated."):
            from tech_connector.game_engine.integration.dcc_operation_service import maya_operation_code

            code = maya_operation_code(operation.key, params)
            return self._normalize_response(self._bound_bridge().execute(code, timeout=timeout))
        if self.host == "blender" and str(operation.function).startswith("ai_studio.blender.generated."):
            from tech_connector.game_engine.integration.dcc_operation_service import blender_operation_code

            code = blender_operation_code(operation.key, params)
            return self._normalize_response(self._bound_bridge().execute(code, timeout=timeout))
        if self.host == "unity":
            command = str(operation.function).removeprefix("unity.command.")
            return self._normalize_response(self.bridge.execute_command(command, params, port=self._target_port(), timeout=timeout))
        if self.host == "gimp":
            command = str(operation.function).removeprefix("gimp.command.")
            return self._normalize_response(self.bridge.execute_command(command, params, port=self._target_port()))
        if self.host == "godot":
            command = str(operation.function).removeprefix("godot.command.")
            return self._normalize_response(
                self.bridge.execute_command(command, params, port=self._target_port(), timeout=timeout)
            )
        if self.host == "photoshop":
            command = str(operation.function).removeprefix("photoshop.command.")
            if command == "document.batch_play":
                command = "batch_play"
            if self.selected_port is not None:
                payload = json.dumps({"command": command, "params": params})
                return self._normalize_response(
                    self.bridge.execute_on_port(payload, port=self.selected_port, timeout=timeout)
                )
            return self._normalize_response(self.bridge.execute_command(command, params))
        if self.host == "unreal":
            bridge = self.bridge
            if self.selected_port is not None:
                from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
                bridge = UnrealBridge(forced_port=self.selected_port)
            safe_call = getattr(bridge, "safe_call", None)
            if callable(safe_call):
                return self._normalize_response(safe_call(operation.function, kwargs=params, timeout=timeout, label="mcp"))
        bridge = self._bound_bridge()
        return self._normalize_response(
            call_python_function_via_execute(
                bridge,
                operation.function,
                kwargs=params,
                sys_paths=getattr(self.bridge, "SYS_PATHS", ()),
                timeout=timeout,
            )
        )

    def _bound_bridge(self) -> Any:
        if self.selected_port is None:
            return self.bridge
        if self.host == "unreal":
            from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge

            return UnrealBridge(forced_port=self.selected_port)
        return PortBoundHostBridge(self.bridge, self.selected_port)

    def _find_ports(self) -> list[int]:
        finder = getattr(self.bridge, "find_ports", None)
        if callable(finder):
            try:
                return [int(value) for value in finder()]
            except Exception:
                return []
        single = getattr(self.bridge, "find_port", lambda: None)()
        return [int(single)] if single else []

    def _target_port(self) -> int | None:
        if self.selected_port is not None:
            return self.selected_port
        ports = self._find_ports()
        return ports[0] if ports else None

    def _enabled(self, name: str) -> bool:
        return str(self.environment.get(name, "")).strip().casefold() in {"1", "true", "yes", "on"}

    def _tool_prefix(self) -> str:
        return self.host.replace("3dsmax", "max").replace("_", "")

    @staticmethod
    def _requires_raw_execution(operation: Any) -> bool:
        key = str(getattr(operation, "key", "")).casefold()
        return key.endswith("script.run") or key.endswith("api.call")

    @staticmethod
    def _normalize_response(response: Any) -> tuple[bool, Any]:
        if isinstance(response, tuple) and len(response) == 2:
            return bool(response[0]), response[1]
        if isinstance(response, dict) and "ok" in response:
            return bool(response.get("ok")), response.get("result", response)
        return True, response

    @staticmethod
    def _decode(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        text = value.strip()
        try:
            return json.loads(text)
        except (TypeError, ValueError, json.JSONDecodeError):
            return text


def facade_contract(host: str) -> dict[str, Any]:
    """Return a non-live MCP contract for setup and unit qualification."""
    key = "3dsmax" if str(host).casefold() == "max" else str(host).casefold()
    operations = dcc_operation_registry(key)
    return {
        "schema": "tech_connector.host_mcp_contract.v1",
        "host": key,
        "supported": key in MCP_HOSTS,
        "operation_count": len(operations),
        "read_tools": (
            "status", "sessions", "operation_catalog", "capability_manifest",
            "workflow_catalog", "offline_api_qualification", "validate_operation",
        ),
        "controlled_tools": ("select_session", "run_operation", "execute_python"),
        "indexed_tool_discovery": (
            "indexed_tool_catalog", "indexed_tool_schema", "run_indexed_tool",
        ),
        "native_api_discovery": (
            "native_api_catalog", "native_api_schema", "run_native_api",
        ),
        "individual_operation_tool_count": len(operations),
        "mutation_policy_environment": MUTATION_ENV,
        "raw_execution_policy_environment": RAW_EXECUTION_ENV,
    }
