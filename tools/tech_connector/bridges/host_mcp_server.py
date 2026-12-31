"""Launch a standard MCP server for any registered Tech Connector host bridge."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

logging.basicConfig(stream=sys.stderr, level=logging.ERROR)

_ROOT = next(candidate for candidate in Path(__file__).resolve().parents if candidate.name.lower() == "tools")
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tech_connector.services.host_mcp_facade_service import HostMcpFacade, MCP_HOSTS
from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry


def create_host_mcp_server(host: str, *, fastmcp_class: Any | None = None):
    if fastmcp_class is None:
        try:
            from fastmcp import FastMCP as fastmcp_class
        except ImportError as exc:
            raise RuntimeError(
                "FastMCP is required for host MCP servers. Install the packaged runtime requirements."
            ) from exc
    facade = HostMcpFacade(host)
    prefix = facade.host.replace("3dsmax", "max").replace("_", "")
    server = fastmcp_class(f"TechConnector-{facade.host}")

    def register(name: str, function, *, read_only: bool = False):
        function.__name__ = f"{prefix}_{name}"
        annotations = None
        if read_only:
            annotations = {
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
            }
        return server.tool(annotations=annotations)(function)

    def status() -> str:
        """Return bridge reachability, active ports, policy flags, and operation count."""
        return json.dumps(facade.status(), indent=2, default=str)

    def sessions() -> str:
        """List live application sessions and the explicitly selected target session."""
        return json.dumps(facade.sessions(), indent=2, default=str)

    def select_session(port: int) -> str:
        """Pin later tool calls to one verified live application session."""
        return json.dumps(facade.select_session(port), indent=2, default=str)

    def operation_catalog() -> str:
        """List registered typed operations, schemas, descriptions, and mutability."""
        return json.dumps(facade.operation_catalog(), indent=2, default=str)

    def capability_manifest() -> str:
        """Separate official references, native access, workflows, and retained proof."""
        return json.dumps(facade.capability_manifest(), indent=2, default=str)

    def workflow_catalog() -> str:
        """List versioned safe workflows and their independent verification state."""
        return json.dumps(facade.workflow_catalog(), indent=2, default=str)

    def offline_api_qualification() -> str:
        """Test official API, typed schema, safety, and workflow contracts without the app."""
        return json.dumps(facade.offline_api_qualification(), indent=2, default=str)

    def official_api_catalog(query: str = "", limit: int = 50) -> str:
        """Search the bundled official vendor API index without a live application."""
        return json.dumps(facade.official_api_catalog(query, limit=limit), indent=2, default=str)

    def resolve_api_request(request: str, limit_per_stage: int = 8) -> str:
        """Resolve a request across typed tools, wrappers, vendor APIs, and live discovery."""
        return json.dumps(
            facade.resolve_api_request(request, limit_per_stage=limit_per_stage),
            indent=2,
            default=str,
        )

    def api_gateway(
        operation: str,
        request: str = "",
        tool: str = "",
        params: dict | None = None,
        steps: list[dict] | None = None,
        approved: bool = False,
        timeout: float = 120.0,
    ) -> str:
        """Search, describe, or execute any addressable host API through one compact tool.

        Compose every stage when requires_workflow_composition is true. Steps
        follow run_native_transaction: expect postconditions and rollback
        actions are needed to verify outcomes and recover native call effects.
        """
        return json.dumps(
            facade.api_gateway(
                operation,
                request=request,
                tool=tool,
                params=params,
                steps=steps,
                approved=approved,
                timeout=timeout,
            ),
            indent=2,
            default=str,
        )

    def plan_operation(operation_key: str, prompt: str, fields: list[str], context: dict | None = None,
                       constraints: dict | None = None) -> str:
        """Propose arguments for one typed operation using existing scene evidence."""
        return json.dumps(facade.plan_operation(operation_key, prompt, fields=fields, context=context,
                                                constraints=constraints), default=str)

    def validate_operation(operation_key: str, params: dict | None = None) -> str:
        """Validate a typed operation and its parameters without executing it."""
        return json.dumps(facade.validate_operation(operation_key, params), indent=2, default=str)

    def run_operation(operation_key: str, params: dict | None = None, approved: bool = False, timeout: float = 60.0) -> str:
        """Run a registered operation. Mutations also require installation policy opt-in."""
        return json.dumps(facade.run_operation(operation_key, params, approved=approved, timeout=timeout), indent=2, default=str)

    def execute_python(code: str, approved: bool = False, timeout: float = 30.0) -> str:
        """Run raw host code only when raw execution and mutation policies explicitly allow it."""
        return json.dumps(facade.execute_python(code, approved=approved, timeout=timeout), indent=2, default=str)

    def indexed_tool_catalog(query: str = "", limit: int = 50, offset: int = 0) -> str:
        """Search every public project-indexed host function without loading all schemas into context."""
        return json.dumps(
            facade.indexed_tool_catalog(query, limit=limit, offset=offset),
            indent=2,
            default=str,
        )

    def indexed_tool_schema(entry_point: str) -> str:
        """Return the exact signature, documentation, source, and invocation contract for one indexed tool."""
        return json.dumps(facade.indexed_tool_schema(entry_point), indent=2, default=str)

    def run_indexed_tool(
        entry_point: str,
        args: list | None = None,
        kwargs: dict | None = None,
        approved: bool = False,
        timeout: float = 60.0,
    ) -> str:
        """Run a verified project-indexed host function through the controlled invocation gate."""
        return json.dumps(
            facade.run_indexed_tool(
                entry_point,
                args,
                kwargs,
                approved=approved,
                timeout=timeout,
            ),
            indent=2,
            default=str,
        )

    def native_api_catalog(
        namespace: str = "",
        query: str = "",
        limit: int = 100,
        offset: int = 0,
        timeout: float = 20.0,
    ) -> str:
        """Browse all live callables below an approved native Maya/API namespace."""
        return json.dumps(
            facade.native_api_catalog(
                namespace,
                query,
                limit=limit,
                offset=offset,
                timeout=timeout,
            ),
            indent=2,
            default=str,
        )

    def native_api_schema(path: str, timeout: float = 20.0) -> str:
        """Inspect one live native API callable's exact signature and documentation."""
        return json.dumps(facade.native_api_schema(path, timeout=timeout), indent=2, default=str)

    def project_context(query: str = "", refresh: bool = False, stop: bool = False) -> str:
        """Maintain bounded background inventory; exact edit preflight is still required."""
        return json.dumps(facade.project_context(query, refresh=refresh, stop=stop), default=str)

    def native_api_schemas(paths: list[str], timeout: float = 20.0) -> str:
        """Inspect up to 256 native signatures in ordered pages on one bound host session."""
        return json.dumps(facade.native_api_schemas(paths, timeout=timeout), indent=2, default=str)

    def run_native_api(
        path: str,
        args: list | None = None,
        kwargs: dict | None = None,
        approved: bool = False,
        timeout: float = 60.0,
    ) -> str:
        """Invoke a validated native API path through the controlled api.call gate."""
        return json.dumps(
            facade.run_native_api(
                path,
                args,
                kwargs,
                approved=approved,
                timeout=timeout,
            ),
            indent=2,
            default=str,
        )

    def run_native_transaction(
        steps: list[dict] | None = None,
        approved: bool = False,
        timeout: float = 120.0,
    ) -> str:
        """Run calls, methods, property reads/writes, and retained objects in one host transaction.

        Step actions: call, call_method, get, set, check. Retain an object with
        id and reuse it with target_ref or {"$ref": "earlier_id"} inside values.
        Add expect={"op": "equals", "value": ...} to verify a result. Other ops:
        not_equals, is_none, not_none, truthy, falsy, contains, length, approx
        (with optional numeric tolerance). Check uses value and expect.
        Set steps snapshot prior property values for reverse recovery. Calls
        need explicit rollback=[steps] for their side effects; they are not
        automatically atomic. Stop on first failure and inspect failed_step,
        verification, and recovery. executed_unverified is not outcome proof.
        Photoshop uses batch_play descriptors instead of Python steps.
        """
        return json.dumps(
            facade.run_native_transaction(list(steps or []), approved=approved, timeout=timeout),
            indent=2,
            default=str,
        )

    read_only_tools = {
        "status", "sessions", "operation_catalog", "capability_manifest",
        "workflow_catalog", "offline_api_qualification", "plan_operation", "validate_operation",
        "official_api_catalog", "resolve_api_request",
        "indexed_tool_catalog", "indexed_tool_schema",
        "native_api_catalog", "native_api_schema", "native_api_schemas", "project_context",
    }
    for name, function in (
        ("status", status), ("sessions", sessions), ("select_session", select_session),
        ("operation_catalog", operation_catalog), ("capability_manifest", capability_manifest),
        ("workflow_catalog", workflow_catalog), ("offline_api_qualification", offline_api_qualification),
        ("official_api_catalog", official_api_catalog),
        ("resolve_api_request", resolve_api_request),
        ("api_gateway", api_gateway),
        ("plan_operation", plan_operation), ("validate_operation", validate_operation),
        ("run_operation", run_operation), ("execute_python", execute_python),
        ("indexed_tool_catalog", indexed_tool_catalog),
        ("indexed_tool_schema", indexed_tool_schema),
        ("run_indexed_tool", run_indexed_tool),
        ("native_api_catalog", native_api_catalog),
        ("native_api_schema", native_api_schema),
        ("project_context", project_context),
        ("native_api_schemas", native_api_schemas),
        ("run_native_api", run_native_api),
        ("run_native_transaction", run_native_transaction),
    ):
        register(name, function, read_only=name in read_only_tools)

    def operation_wrapper(operation_key: str, description: str):
        def invoke(params: dict | None = None, approved: bool = False, timeout: float = 60.0) -> str:
            return json.dumps(
                facade.run_operation(
                    operation_key,
                    params,
                    approved=approved,
                    timeout=timeout,
                ),
                indent=2,
                default=str,
            )

        invoke.__doc__ = description or f"Run the registered {operation_key} operation."
        return invoke

    tool_profile = str(os.environ.get("TECH_CONNECTOR_MCP_TOOL_PROFILE", "search")).strip().casefold()
    for operation_key, operation in (
        sorted(dcc_operation_registry(facade.host).items()) if tool_profile in {"full", "all", "legacy"} else ()
    ):
        safe_name = re.sub(r"[^A-Za-z0-9_]+", "_", operation_key).strip("_")
        register(
            f"operation_{safe_name}",
            operation_wrapper(operation_key, str(getattr(operation, "description", ""))),
            read_only=not bool(getattr(operation, "mutates_project", False)),
        )
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, choices=MCP_HOSTS)
    args = parser.parse_args(argv)
    create_host_mcp_server(args.host).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
