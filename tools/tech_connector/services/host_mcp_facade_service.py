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


def _catalog_page(entries: list, offset: int, limit: int, maximum: int) -> tuple[list, int, int, int | None]:
    """Clamp the requested page and return its entries, bounds and next offset."""
    start = max(0, int(offset))
    size = min(maximum, max(1, int(limit)))
    page = entries[start : start + size]
    end = start + len(page)
    return page, start, size, end if end < len(entries) else None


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
        self._native_catalog_cache: dict[tuple[int | None, str], dict[str, Any]] = {}
        self._native_schema_cache: dict[tuple[int | None, str], dict[str, Any]] = {}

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
            else (verified_ports[0] if verified_ports and self.selected_port is None else None)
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
            cache_key = (self._target_port(), target)
            payload = self._native_catalog_cache.get(cache_key)
            if payload is None:
                raw = self._execute_native_inspection(native_catalog_source(target), timeout)
                payload = parse_native_catalog_output(raw)
                self._native_catalog_cache[cache_key] = dict(payload)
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
        selected, start, maximum, next_offset = _catalog_page(members, offset, limit, 500)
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
            "next_offset": next_offset,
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
            cache_key = (self._target_port(), target)
            payload = self._native_schema_cache.get(cache_key)
            if payload is None:
                raw = self._execute_native_inspection(native_api_schema_source(target), timeout)
                payload = parse_native_api_schema_output(raw)
                self._native_schema_cache[cache_key] = dict(payload)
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

    def project_context(self, query: str = "", *, refresh: bool = False,
                        project_root: str | None = None, stop: bool = False) -> dict[str, Any]:
        """Maintain/read discovery context without granting permission to edit."""
        from tech_connector.services.continuous_project_context_service import project_context_monitor
        try:
            ports = [self.selected_port] if self.selected_port is not None else self._find_ports()
            if len(ports) != 1:
                raise ValueError("Select one connected host session before monitoring project context")
            port = int(ports[0])
            monitor = project_context_monitor()
            if stop:
                monitor.unwatch(self.host, port)
            else:
                monitor.watch(self.host, port, project_root=project_root)
                if refresh:
                    monitor.refresh(self.host, port)
            return {"ok": True, **monitor.status(self.host, port), "context": monitor.context(self.host, port, query)}
        except Exception as exc:
            return {"ok": False, "host": self.host, "error": str(exc)}

    def native_api_schemas(self, paths: list[str], *, timeout: float = 20.0) -> dict[str, Any]:
        """Read exact schemas in bounded pages on one session and one deadline."""
        from tech_connector.services.dcc.native_api_catalog_service import (
            native_api_schemas_source, parse_native_api_schemas_output, validate_native_namespace,
        )
        rounds = 0
        try:
            if not isinstance(paths, list) or not 1 <= len(paths) <= 256:
                raise ValueError("Supply 1 to 256 native API paths")
            targets = list(dict.fromkeys(validate_native_namespace(self.host, path) for path in paths))
            deadline = time.monotonic() + float(timeout)
            if self.selected_port is None:
                ports = self._find_ports()
                if len(ports) != 1:
                    raise ValueError("Select one connected host session before native API inspection")
                bound = self.select_session(ports[0])
                if not bound.get("ok"):
                    raise ValueError(bound.get("error"))
            port = self._target_port()
            pending = [path for path in targets if (port, path) not in self._native_schema_cache]
            entries = {}
            for start in range(0, len(pending), 16):
                page = pending[start:start + 16]
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Native schema discovery exceeded the shared deadline")
                if port != self._target_port():
                    raise ValueError("The selected session changed during native API discovery")
                rounds += 1
                raw = self._execute_native_inspection(native_api_schemas_source(page), remaining)
                payload = parse_native_api_schemas_output(raw)
                if port != self._target_port():
                    raise ValueError("The selected session changed during native API discovery")
                for entry in payload.get("results") or []:
                    path = entry.get("path")
                    if path not in page or path in entries:
                        raise ValueError("Host returned duplicate or unrequested native schema evidence")
                    schema = entry.get("native_api") or {}
                    if entry.get("ok") and (schema.get("path") != path or schema.get("schema") != "tech_connector.native_api_schema.v1"):
                        raise ValueError("Host returned native schema evidence for a different path")
                    entries[path] = entry
                if not all(path in entries for path in page):
                    raise ValueError("Host returned an incomplete native schema batch")
            if pending:
                # Validate every page before publishing anything to the session cache.
                for path, entry in entries.items():
                    if entry.get("ok"):
                        self._native_schema_cache[(port, path)] = dict(entry["native_api"])
            results = []
            for path in targets:
                schema = self._native_schema_cache.get((port, path))
                if schema is None:
                    results.append({"ok": False, "host": self.host, "path": path,
                        "error": str(entries[path].get("error") or "Native schema inspection failed")})
                else:
                    results.append({"ok": True, "host": self.host, "native_api": dict(schema), "invocation": {
                        "tool": f"{self._tool_prefix()}_run_native_api", "path": path, "approval_required": True}})
            return {"schema": "tech_connector.host_mcp_native_api_schemas.v1", "ok": all(row["ok"] for row in results),
                "host": self.host, "session_port": port, "results": results,
                "bridge_round_trips": rounds, "cache_hits": len(targets) - len(pending)}
        except Exception as exc:
            return {"ok": False, "host": self.host, "results": [], "bridge_round_trips": rounds, "error": str(exc)}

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

    def official_api_catalog(self, query: str = "", *, limit: int = 50) -> dict[str, Any]:
        """Search bundled vendor API evidence without connecting to the host."""
        from tech_connector.services.official_api_reference_service import search_official_api_references

        return search_official_api_references(query, host=self.host, limit=limit)

    def resolve_api_request(self, request: str, *, limit_per_stage: int = 8, progressive: bool = False) -> dict[str, Any]:
        """Resolve natural language against typed, indexed, official, and live API layers."""
        from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request

        return resolve_universal_api_request(
            self.host,
            request,
            indexed_tools=self._indexed_tool_rows if progressive else self._indexed_tool_rows(),
            limit_per_stage=limit_per_stage,
            progressive=progressive,
        )

    def api_gateway(
        self,
        operation: str,
        *,
        request: str = "",
        tool: str = "",
        params: dict[str, Any] | None = None,
        steps: list[dict[str, Any]] | None = None,
        approved: bool = False,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """One low-context gateway over the complete progressive API surface."""
        verb = str(operation or "").strip().casefold()
        target = str(tool or "").strip()
        if verb == "search":
            result = self.resolve_api_request(request, limit_per_stage=8)
            stages = result.get("stages") or []
            needs_composition = len(stages) > 1 or any(
                not row.get("candidate") or row.get("requires_workflow_composition") for row in stages
            )
            result["requires_workflow_composition"] = needs_composition
            first = next((row for row in stages if row.get("candidate")), {})
            if first:
                result["next_call"] = {
                    "operation": "describe",
                    "tool": str(first.get("candidate") or ""),
                }
            if needs_composition:
                result["next_action"] = "Inspect candidate schemas and compose all requested outcomes before execution."
            return result
        if verb == "describe":
            typed = dcc_operation_registry(self.host).get(target)
            if typed is not None:
                details = self.operation_catalog(operation_key=target)["operations"][0]
                if details["execution_mode"] == "user_delegated":
                    return {"ok": True, "host": self.host, "kind": "typed_operation",
                            "tool": details, "next_action": "This operation requires an editor handoff."}
                return {
                    "ok": True,
                    "host": self.host,
                    "kind": "typed_operation",
                    "tool": details,
                    "next_call": {
                        "operation": "execute", "tool": target,
                        "params": {name: f"<{name}>" for name in details["required"]},
                        "approved": False,
                    },
                }
            indexed = self.indexed_tool_schema(target)
            if indexed.get("ok"):
                indexed["kind"] = "indexed_wrapper"
                indexed["next_call"] = {"operation": "execute", "tool": target, "params": {}, "approved": False}
                return indexed
            native = self.native_api_schema(target, timeout=min(float(timeout), 20.0))
            if native.get("ok"):
                native["kind"] = "native_api"
                native["next_call"] = {"operation": "execute", "tool": target, "params": {}, "approved": False}
            return native
        if verb == "execute":
            if steps:
                return self.run_native_transaction(steps, approved=approved, timeout=timeout)
            if target in dcc_operation_registry(self.host):
                return self.run_operation(target, params, approved=approved, timeout=timeout)
            indexed = self.indexed_tool_schema(target)
            if indexed.get("ok"):
                values = dict(params or {})
                return self.run_indexed_tool(
                    target,
                    list(values.pop("args", []) or []),
                    dict(values.pop("kwargs", values) or {}),
                    approved=approved,
                    timeout=timeout,
                )
            values = dict(params or {})
            return self.run_native_api(
                target,
                list(values.pop("args", []) or []),
                dict(values.pop("kwargs", values) or {}),
                approved=approved,
                timeout=timeout,
            )
        return {
            "ok": False,
            "host": self.host,
            "error": "Gateway operation must be search, describe, or execute.",
            "next_call": {"operation": "search", "request": str(request or target)},
        }

    def run_native_transaction(
        self,
        steps: list[dict[str, Any]],
        *,
        approved: bool = False,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Run validated native calls/property edits as one host-side transaction.

        Native objects can be retained by step id and referenced later with
        ``{"$ref": "step_id"}``, avoiding lossy JSON round trips between calls.
        """
        if self.host == "photoshop":
            return self._run_photoshop_batch_transaction(
                steps, approved=approved, timeout=timeout,
            )
        from tech_connector.services.dcc.native_api_catalog_service import (
            native_transaction_source,
            parse_native_transaction_output,
            validate_native_transaction,
        )

        try:
            normalized = validate_native_transaction(self.host, steps)
        except (TypeError, ValueError) as exc:
            return {"ok": False, "host": self.host, "error": str(exc)}

        if approved is True and self._enabled(MUTATION_ENV) and self._enabled(RAW_EXECUTION_ENV) and self.selected_port is None:
            ports = self._find_ports()
            if len(ports) > 1:
                return {"ok": False, "status": "session_selection_required", "host": self.host,
                        "available_ports": ports, "error": "Select the intended host session before applying a transaction."}
            if ports:
                self.selected_port = ports[0]
        receipt = self.execute_python(
            native_transaction_source({"steps": normalized}),
            approved=approved,
            timeout=timeout,
        )
        receipt["operation"] = "native_api.transaction"
        receipt["step_count"] = len(normalized)
        receipt["readback_required"] = True
        if receipt.get("status") in {"approval_required", "unsupported"}:
            return receipt
        try:
            execution = parse_native_transaction_output(receipt.get("result") or receipt.get("error"))
        except ValueError as exc:
            receipt.update(ok=False, status="unverified", error=receipt.get("error") or str(exc),
                           requires_reconciliation=True, retryable=False)
            return receipt
        # A nested receipt can supply recovery facts, but cannot reverse a transport failure.
        execution_ok, _ = self._normalize_response(execution, mutating=True)
        receipt["result"] = execution
        receipt["ok"] = receipt.get("ok") is True and execution_ok and execution.get("ok") is True
        receipt["status"] = str(execution.get("status") or "failed")
        if not receipt["ok"]:
            receipt.update(status="failed", requires_reconciliation=True, retryable=False)
        receipt["verification"] = execution.get("verification", {})
        receipt["recovery"] = execution.get("recovery", {})
        receipt["failed_step"] = execution.get("failed_step")
        receipt["error"] = str((execution.get("failed_step") or {}).get("error") or receipt.get("error")
                               or ("" if receipt["ok"] else "Transaction did not confirm success."))
        return receipt

    def _run_photoshop_batch_transaction(
        self,
        steps: list[dict[str, Any]],
        *,
        approved: bool,
        timeout: float,
    ) -> dict[str, Any]:
        """Apply Action Manager descriptors in one Photoshop modal command."""
        if not isinstance(steps, list) or not steps or len(steps) > 100:
            return {"ok": False, "host": self.host, "error": "A transaction needs 1 to 100 steps."}
        if not (approved is True and self._enabled(MUTATION_ENV)):
            return {
                "ok": False,
                "status": "approval_required",
                "host": self.host,
                "operation": "native_api.transaction",
                "required_controls": ["approved=true", f"{MUTATION_ENV}=1"],
                "error": "Photoshop edits require user approval and the mutation policy.",
            }
        descriptors: list[dict[str, Any]] = []
        options: dict[str, Any] = {}
        command_name = "Tech Connector API Transaction"
        try:
            for position, raw in enumerate(steps, start=1):
                step = dict(raw or {})
                action = str(step.get("action") or "batch_play").strip().casefold()
                descriptor = step.get("descriptor")
                if action != "batch_play" or not isinstance(descriptor, dict) or not descriptor:
                    raise ValueError(
                        f"Step {position} must be a non-empty Photoshop batch_play descriptor."
                    )
                descriptors.append(dict(descriptor))
                if position == 1:
                    options = dict(step.get("options") or {})
                    command_name = str(step.get("command_name") or command_name)
        except (TypeError, ValueError) as exc:
            return {"ok": False, "host": self.host, "error": str(exc)}

        started = time.perf_counter()
        try:
            response = self._bound_bridge().execute_command(
                "batch_play",
                {
                    "descriptors": descriptors,
                    "options": options,
                    "commandName": command_name,
                },
            )
            ok, payload = self._normalize_response(response, mutating=True)
            error = "" if ok else str(payload)
        except Exception as exc:
            ok, payload, error = False, None, str(exc)
        return {
            "schema": "tech_connector.host_mcp_operation_receipt.v1",
            "ok": bool(ok),
            "status": "completed" if ok else "failed",
            "host": self.host,
            "session_port": self._target_port(),
            "operation": "native_api.transaction",
            "step_count": len(descriptors),
            "mutates_project": True,
            "transaction_name": command_name,
            "requires_reconciliation": not ok,
            "retryable": False,
            "readback_required": True,
            "result": self._decode(payload) if ok else None,
            "error": error,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
        }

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
            name = str(item.get("name") or "").casefold()
            score = sum(4 if term in name else 1 for term in terms if term in haystack)
            if terms and score <= 0:
                continue
            ranked.append((score, item))
        ranked.sort(key=lambda pair: (-pair[0], str(pair[1].get("entry_point") or "").casefold()))
        selected, start, maximum, next_offset = _catalog_page(ranked, offset, limit, 200)
        return {
            "schema": "tech_connector.host_mcp_indexed_tools.v1",
            "host": self.host,
            "query": str(query or ""),
            "total_indexed": len(tools),
            "matched": len(ranked),
            "offset": start,
            "limit": maximum,
            "tools": [self._compact_indexed_tool(item) for _score, item in selected],
            "next_offset": next_offset,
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
        item = dict(matches[0])
        # Some source wrappers expose extra optional parameters not present
        # in a curated operation. Only reuse an identical calling convention.
        from tech_connector.services.dcc_argument_schema_service import operation_argument_schema, wrapper_signature
        candidates = [op for op in dcc_operation_registry(self.host).values()
                      if op.function == item["entry_point"] and op.execution_mode == "host_native"]
        binding = {}
        if len(candidates) == 1:
            op = candidates[0]
            signature = wrapper_signature(op)
            if signature and not (signature["positional_only"] or signature["var_keywords"] or signature["var_positional"]):
                contract = operation_argument_schema(op, signature=signature)
                if (set(signature["required"]) == set(contract.get("required", ()))
                        and signature["types"].keys() == contract.get("properties", {}).keys()):
                    item["input_schema"] = contract
                    binding = {"operation_key": op.key, "positional": list(signature["positional"])}
        return {
            "ok": True,
            "host": self.host,
            "tool": item,
            "invocation": {
                **binding,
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
        invocation = schema.get("invocation") or {}
        if invocation.get("operation_key"):
            positional = invocation["positional"]
            if ((args is not None and not isinstance(args, (list, tuple)))
                    or (kwargs is not None and not isinstance(kwargs, dict))):
                return {"ok": False, "status": "invalid_arguments", "error": "Expected an argument array and a keyword object."}
            bound = dict(zip(positional, args or []))
            if len(args or []) > len(positional) or bound.keys() & (kwargs or {}).keys():
                return {"ok": False, "status": "invalid_arguments", "error": "Too many or duplicate positional arguments."}
            validation = self.validate_operation(invocation["operation_key"], {**bound, **(kwargs or {})})
            if not validation.get("ok"):
                return {**validation, "status": "invalid_arguments"}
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
            approved is True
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
            ok, payload = self._normalize_response(response, mutating=True)
            error = "" if ok else str(payload)
        except Exception as exc:
            ok, payload, error = False, None, str(exc)
        status = "completed" if ok else "failed"
        if not ok and (
            "does not support Python execution" in error
            or "does not support explicit endpoint execution" in error
        ):
            status = "unsupported"
        decoded = self._decode(payload)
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
            "requires_reconciliation": not ok and status != "unsupported",
            "retryable": False,
            "requires_raw_execution": True,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "result": decoded if ok else None,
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

    def session_at(self, port: int) -> dict[str, Any]:
        """Read one reviewed endpoint without discovery or changing the selected port."""
        if type(port) is not int or not 0 < port <= 65535:
            raise ValueError("Host session port must be between 1 and 65535.")
        inspect = getattr(self.bridge, "session_info", None)
        row = {"ok": False, "error": "Bridge cannot verify a pinned session."}
        if callable(inspect):
            try:
                row = dict(inspect(port=port) or {})
            except Exception as exc:
                row = {"ok": False, "error": str(exc)}
        if row.get("port", port) != port:
            row = {"ok": False, "error": "Bridge returned a different session port."}
        return {**row, "port": port, "selected": port == self.selected_port}

    def sessions(self) -> dict[str, Any]:
        ports = self._find_ports()
        if callable(getattr(self.bridge, "session_info", None)):
            rows = [self.session_at(port) for port in ports]
        else:
            # Discovery can report transport availability without proving identity.
            rows = [{"ok": True, "port": port, "selected": port == self.selected_port} for port in ports]
        return {
            "schema": "tech_connector.host_mcp_sessions.v1",
            "host": self.host,
            "selected_port": self.selected_port,
            "sessions": rows,
        }

    def select_session(self, port: int) -> dict[str, Any]:
        requested = int(port)
        if not 0 < requested < 65536:
            raise ValueError("Host session port must be between 1 and 65535.")
        # An explicit selection is sticky even when unreachable. If a client
        # overlooks this failure receipt, later calls must still target that
        # session, never the previous selection or the first discovered host.
        self.selected_port = requested
        self._native_catalog_cache.clear()
        self._native_schema_cache.clear()
        if callable(getattr(self.bridge, "session_info", None)):
            reachable = self.session_at(requested).get("ok") is True
            ports = [requested] if reachable else []
        else:
            ports = self._find_ports()
        if requested not in ports:
            return {
                "ok": False,
                "host": self.host,
                "requested_port": requested,
                "available_ports": ports,
                "error": "The requested host session is not currently reachable.",
            }
        return {"ok": True, "host": self.host, "selected_port": requested}

    def operation_catalog(self, *, operation_key: str | None = None) -> dict[str, Any]:
        from tech_connector.services.dcc_argument_schema_service import executable_argument_contract
        operations = []
        for key, operation in sorted(dcc_operation_registry(self.host).items()):
            if operation_key is not None and key != operation_key:
                continue
            schema, binding = executable_argument_contract(self.host, operation)
            operations.append({
                "key": key,
                "function": operation.function,
                "execution_host": getattr(operation, "execution_host", self.host),
                **({"delegation": dict(operation.delegation)} if getattr(operation, "delegation", {}) else {}),
                "label": str(getattr(operation, "label", key)),
                "description": str(getattr(operation, "description", "")),
                "required": list(getattr(operation, "required", ()) or ()),
                "optional": dict(getattr(operation, "optional", {}) or {}),
                "mutates_project": bool(getattr(operation, "mutates_project", False)),
                "requires_raw_execution": self._requires_raw_execution(operation),
                "execution_mode": str(getattr(operation, "execution_mode", "host_native")),
                "input_schema": schema,
                "wrapper_binding": binding,
                **({'script_globals': list(operation.script_globals)} if getattr(operation, 'script_globals', None) is not None else {}),
                **({'script_global_modules': dict(operation.script_global_modules)} if getattr(operation, 'script_global_modules', {}) else {}),
                'context_read_safe': bool(getattr(operation, 'context_read_safe', False)),
                "idempotent": bool(getattr(operation, "idempotent", False)),
                "inspection": dict(getattr(operation, "inspection", {}) or {}),
                'preview': dict(getattr(operation, 'preview', {}) or {}),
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
        from tech_connector.game_engine.integration.dcc_capability_manifest_service import community_workflow_requirements
        return {
            "schema": "tech_connector.host_mcp_workflow_catalog.v1",
            "host": self.host,
            "readiness": str(row.get("readiness") or "access_only"),
            "workflows": list(row.get("workflows") or []),
            "community_requirements": community_workflow_requirements(self.host),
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

    def plan_operation(self, operation_key, prompt, *, fields, context=None, constraints=None):
        """Bind one registered operation to a prompt. This method only produces a proposal."""
        import jsonschema
        from tech_connector.services.ollama_service import short_task_models
        from tech_connector.services.llm_router_service import generate_llm_response, LLMProviderRoute

        operation = dcc_operation_registry(self.host).get(operation_key)
        if operation is None or not fields or len(set(fields)) != len(fields):
            raise ValueError("Choose one registered operation and distinct argument names.")
        from tech_connector.services.dcc_argument_schema_service import operation_argument_schema
        if getattr(operation, "execution_mode", "") == "user_delegated":
            raise ValueError("This operation requires an editor handoff.")
        contract = operation_argument_schema(operation)
        properties = contract.get("properties", {})
        if not set(operation.required) <= set(fields) <= properties.keys():
            raise ValueError("The selected fields must cover the operation's required typed arguments.")
        pins = dict(constraints or {})
        if not pins.keys() <= set(fields):
            raise ValueError("A constraint refers to an argument outside this stage.")
        field_schemas = {field:dict(properties[field]) for field in fields}
        for field,value in pins.items():
            jsonschema.validate(value, properties[field])
            field_schemas[field]["const"] = value
        # A downstream stage can already know the names in an open-ended mapping
        # (e.g. movie tracks or joint roles) while its values still need planning.
        mapping_keys = (context or {}).get("mapping_keys", {})
        if not isinstance(mapping_keys, dict):
            raise ValueError("Mapping keys must be grouped by argument name")
        for field,names in mapping_keys.items():
            spec = field_schemas.get(field, {})
            entry = spec.get("additionalProperties")
            if (spec.get("type") != "object" or not isinstance(entry,dict) or not isinstance(names,list)
                    or not names or any(not isinstance(n,str) or not n for n in names) or len(set(names))!=len(names)):
                raise ValueError("Mapping keys must name distinct entries of a requested typed mapping")
            spec.update(properties={n:entry for n in names},required=names,additionalProperties=False)
        schema = {"type": "object", "properties": field_schemas,
                  "required": list(fields), "additionalProperties": False}
        packet = json.dumps({"request": prompt, "operation": operation_key,
                             "description": operation.description, "context": context or {},
                             "fixed_arguments": pins}, ensure_ascii=False)
        attempts = []
        for model in short_task_models("binding"):
            try:
                raw = generate_llm_response(
                    model, packet, system="Fill the requested operation arguments. Use exact identifiers from context. Return JSON.",
                    response_format=schema, provider_route=LLMProviderRoute("ollama", model),
                    options={"num_ctx": 4096, "num_predict": 768, "temperature": 0, "think": False},
                    timeout=90, max_wall_seconds=90,
                )
                params = json.loads(raw)
                jsonschema.validate(params, schema)
                if any(params[k] != value for k, value in pins.items()):
                    raise ValueError("Generated arguments changed a fixed value.")
                validation = self.validate_operation(operation_key, params)
                if not validation.get("ok"):
                    raise ValueError(str(validation.get("errors")))
                return {"ok": True, "model": model, "operation": operation_key,
                        "params": params, "previous_attempts": attempts}
            except (ValueError, RuntimeError, OSError, jsonschema.ValidationError) as exc:
                attempts.append({"model": model, "error": str(exc)[:500]})
        return {"ok": False, "error": "No validated local proposal.", "attempts": attempts}

    def validate_operation(self, operation_key: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        operation = dcc_operation_registry(self.host).get(str(operation_key or "").strip())
        values = {} if params is None else params
        if not isinstance(values, dict):
            return {"ok": False, "host": self.host, "operation": operation_key,
                    "errors": ["DCC parameters must be an object."]}
        if operation is None:
            return {
                "ok": False,
                "host": self.host,
                "operation": operation_key,
                "status": "unregistered_operation",
                "discovery_tool": f"{self._tool_prefix()}_resolve_api_request",
                "errors": ["Operation is not registered for this host."],
            }
        from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
        errors = validate_dcc_operation_arguments(self.host, operation.key, values, allow_result_references=False)
        return {
            "ok": not errors,
            "host": self.host,
            "operation": operation.key,
            "mutates_project": bool(operation.mutates_project),
            "requires_raw_execution": self._requires_raw_execution(operation),
            "errors": errors,
            "warnings": [],
            "resolved_params": {**dict(operation.optional), **values},
        }

    def run_operation(
        self,
        operation_key: str,
        params: dict[str, Any] | None = None,
        *,
        approved: bool = False,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        validation = self.validate_operation(operation_key, params)
        if timeout is None:
            timeout = 180.0 if self.host == "blender" and operation_key.strip() == "render.render_scene" else 60.0
        if not validation.get("ok"):
            return validation
        operation = dcc_operation_registry(self.host)[str(operation_key).strip()]
        mutating = operation.mutates_project or self._requires_raw_execution(operation)
        if mutating and not (approved is True and self._enabled(MUTATION_ENV)):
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
                "mutates_project": bool(mutating),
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
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import (
            host_result_failed, transient_host_failure,
        )
        decoded = self._decode(payload)
        if isinstance(decoded, dict) and host_result_failed(decoded):
            ok = False
            error = str(decoded.get("error") or decoded.get("status") or error or "Host reported operation failure.")
        in_flight = isinstance(decoded, dict) and decoded.get("status") == "execution_continues_in_unreal"
        lost_response = not ok and transient_host_failure(RuntimeError(error))
        unknown = not ok and mutating and (lost_response or in_flight)
        return {
            "schema": "tech_connector.host_mcp_operation_receipt.v1",
            "request_id": request_id,
            "ok": bool(ok),
            "status": "completed" if ok else "outcome_unknown" if unknown else "failed",
            "verification": "reported_by_host" if ok else "unverified",
            "requires_reconciliation": bool(not ok and mutating),
            "retryable": bool(lost_response and not mutating),
            "host": self.host,
            "session_port": self._target_port(),
            "operation": operation.key,
            "mutates_project": bool(mutating),
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "result": decoded if ok else None,
            **({'failure_payload':decoded} if not ok and isinstance(decoded, (dict, list)) else {}),
            "error": error,
        }

    def execute_python(self, code: str, *, approved: bool = False, timeout: float = 30.0) -> dict[str, Any]:
        if not (approved is True and self._enabled(MUTATION_ENV) and self._enabled(RAW_EXECUTION_ENV)):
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
        # The bound Unreal bridge exposes execute_python, while generic
        # PortBoundHostBridge exposes execute. Session binding must not change
        # which transport capability we require from the host.
        execute = getattr(bridge, "execute_python", None) or getattr(bridge, "execute", None)
        if not callable(execute):
            return {"ok": False, "status": "unsupported", "host": self.host, "error": "Bridge has no raw execution endpoint."}
        try:
            response = execute(str(code), timeout=float(timeout))
            ok, payload = self._normalize_response(response, mutating=True)
            return {"ok": ok, "host": self.host, "session_port": self._target_port(),
                    "result": self._decode(payload), "error": "" if ok else str(payload),
                    "requires_reconciliation": not ok, "retryable": False}
        except Exception as exc:
            return {"ok": False, "host": self.host, "error": str(exc),
                    "requires_reconciliation": True, "retryable": False}

    def _execute_operation(self, operation: Any, params: dict[str, Any], timeout: float) -> tuple[bool, Any]:
        mutating = operation.mutates_project or self._requires_raw_execution(operation)

        def normalize(response):
            return self._normalize_response(response, mutating=mutating)

        if operation.function in {"bridge.session_info", "bridge.get_scene_snapshot"}:
            from tech_connector.game_engine.integration.pipeline_operation_runtime_service import run_bridge_read
            return True, run_bridge_read(self.host, operation.key, params, self.selected_port, timeout, bridge=self.bridge)
        if str(getattr(operation, "execution_mode", "host_native")) == "user_delegated":
            return False, "Operation is intentionally user-delegated and cannot run through MCP."
        if self.host == "maya" and str(operation.function).startswith("ai_studio.maya.generated."):
            from tech_connector.game_engine.integration.dcc_operation_service import maya_operation_code

            code = maya_operation_code(operation.key, params)
            return normalize(self._bound_bridge().execute(code, timeout=timeout))
        if self.host == "blender" and str(operation.function).startswith("ai_studio.blender.generated."):
            from tech_connector.game_engine.integration.dcc_operation_service import blender_operation_code

            code = blender_operation_code(operation.key, params)
            return normalize(self._bound_bridge().execute(code, timeout=timeout))
        if self.host == "unity":
            command = str(operation.function).removeprefix("unity.command.")
            return normalize(self.bridge.execute_command(command, params, port=self._target_port(), timeout=timeout))
        if self.host == "gimp":
            command = str(operation.function).removeprefix("gimp.command.")
            return normalize(self.bridge.execute_command(command, params, port=self._target_port()))
        if self.host == "godot":
            command = str(operation.function).removeprefix("godot.command.")
            return normalize(
                self.bridge.execute_command(command, params, port=self._target_port(), timeout=timeout)
            )
        if self.host == "photoshop":
            command = str(operation.function).removeprefix("photoshop.command.")
            if command == "document.batch_play":
                command = "batch_play"
            if self.selected_port is not None:
                payload = json.dumps({"command": command, "params": params})
                return normalize(
                    self.bridge.execute_on_port(payload, port=self.selected_port, timeout=timeout)
                )
            return normalize(self.bridge.execute_command(command, params))
        if self.host == "unreal":
            bridge = self.bridge
            if self.selected_port is not None:
                from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
                bridge = UnrealBridge(forced_port=self.selected_port)
            safe_call = getattr(bridge, "safe_call", None)
            if callable(safe_call):
                return normalize(safe_call(operation.function, kwargs=params, timeout=timeout, label="mcp"))
        bridge = self._bound_bridge()
        return normalize(
            call_python_function_via_execute(
                bridge,
                operation.function,
                kwargs=params,
                sys_paths=getattr(self.bridge, "SYS_PATHS", ()),
                timeout=timeout,
                refresh_stateless_source=bool(not operation.mutates_project and operation.function.rsplit('.',1)[0]
                    in {'blender_tools.development_context','maya_tools.development_context'}),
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
    def _normalize_response(response: Any, *, mutating: bool = False) -> tuple[bool, Any]:
        """Inspect transport and nested receipt flags before unwrapping the host output."""
        from tech_connector.services.execution_contracts import result_problem

        if isinstance(response, tuple) and len(response) == 2:
            if response[0] is not True:
                return False, response[1]
            response = response[1]
        payload = response.get("result", response) if isinstance(response, dict) and "ok" in response else response
        # Keep detailed failed host payloads, including in-flight status after a server timeout.
        # An empty placeholder carries no additional diagnostics over the transport envelope.
        if isinstance(response, dict) and response.get("ok") is False:
            return False, payload or response
        if result_problem(response, mutating=mutating, decode=HostMcpFacade._decode):
            if payload is not response and result_problem(payload, mutating=mutating, decode=HostMcpFacade._decode):
                return False, payload
            return False, response
        return True, payload

    @staticmethod
    def _decode(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        text = value.strip()
        try:
            parsed = json.loads(text)
            # Some bundled *_json callables return JSON text which the bridge
            # serializes once more. Expose their actual object/array result,
            # while preserving quoted scalar strings such as "null" or "123".
            for _ in range(4):
                if not isinstance(parsed, str) or not parsed.lstrip().startswith(("{", "[", '"')):
                    break
                try:
                    nested = json.loads(parsed)
                except (TypeError, ValueError):
                    break
                if not isinstance(nested, (str, dict, list)):
                    break
                parsed = nested
            return parsed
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
            "official_api_catalog", "resolve_api_request", "api_gateway", "project_context",
        ),
        "controlled_tools": ("select_session", "run_operation", "execute_python"),
        "indexed_tool_discovery": (
            "indexed_tool_catalog", "indexed_tool_schema", "run_indexed_tool",
        ),
        "native_api_discovery": (
            "native_api_catalog", "native_api_schema", "native_api_schemas", "run_native_api",
            "run_native_transaction",
        ),
        "individual_operation_tool_count": len(operations),
        "default_tool_profile": "search",
        "full_tool_profile_environment": "TECH_CONNECTOR_MCP_TOOL_PROFILE=full",
        "mutation_policy_environment": MUTATION_ENV,
        "raw_execution_policy_environment": RAW_EXECUTION_ENV,
    }
