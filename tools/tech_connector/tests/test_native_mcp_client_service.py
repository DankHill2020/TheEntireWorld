import pytest
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

from tech_connector.services.action_execution_engine import (
    ActionExecutionEngine,
    ExecutionContext,
    default_action_handler_registry,
)
from tech_connector.services.native_mcp_client_service import NativeMcpClientService
from tech_connector.services.prompt.prompt_execution_context_service import (
    _action_catalog,
    _validate_planning_result,
)


class FakeTool:
    def __init__(self, name, *, read_only=False):
        self.name = name
        self.annotations = {"readOnlyHint": read_only}

    def model_dump(self, **_kwargs):
        return {
            "name": self.name,
            "inputSchema": {"type": "object"},
            "annotations": self.annotations,
        }


class FakeContent:
    def model_dump(self, **_kwargs):
        return {"type": "text", "text": "connected"}


class FakeSession:
    def __init__(self):
        self.tools = [FakeTool("status", read_only=True), FakeTool("modify")]
        self.calls = []

    async def list_tools(self):
        return SimpleNamespace(tools=self.tools)

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return SimpleNamespace(
            isError=False,
            content=[FakeContent()],
            structuredContent={"connected": True},
        )


def _service(tmp_path):
    config = tmp_path / "mcp.json"
    config.write_text(json.dumps({"mcpServers": {"demo": {"command": "demo-server"}}}))
    session = FakeSession()

    @asynccontextmanager
    async def connector(_spec):
        yield session

    return NativeMcpClientService(config, connector=connector), session


def test_native_client_lists_and_calls_read_only_tool(tmp_path):
    service, session = _service(tmp_path)

    listing = service.list_tools("demo")
    receipt = service.call_tool("demo", "status", {}, require_read_only=True)

    assert listing["ok"] is True
    assert listing["tool_count"] == 2
    assert receipt["ok"] is True
    assert receipt["read_only"] is True
    assert receipt["structured_content"] == {"connected": True}
    assert session.calls == [("status", {})]


def test_native_receipt_redacts_sensitive_arguments_without_changing_call(tmp_path):
    service, session = _service(tmp_path)
    arguments = {"name": "demo", "api_key": "secret-value", "nested": {"access_token": "token"}}

    receipt = service.call_tool("demo", "modify", arguments)

    assert session.calls == [("modify", arguments)]
    assert receipt["arguments"] == {
        "name": "demo",
        "api_key": "[REDACTED]",
        "nested": {"access_token": "[REDACTED]"},
    }


def test_read_only_path_rejects_unannotated_mutating_tool(tmp_path):
    service, session = _service(tmp_path)

    receipt = service.call_tool("demo", "modify", {"value": 1}, require_read_only=True)

    assert receipt["ok"] is False
    assert receipt["status"] == "approval_required"
    assert session.calls == []


def test_mcp_mutation_action_requires_action_graph_approval():
    registry = default_action_handler_registry()
    engine = ActionExecutionEngine(registry)
    plan = {
        "plan_id": "mcp_approval",
        "actions": [{
            "id": "external",
            "type": "mcp_call_tool",
            "args": {"server": "demo", "tool": "modify", "arguments": {}},
        }],
    }

    report = engine.execute_plan(plan, ExecutionContext(approved=False))

    assert registry.require("mcp_list_tools").mutability == "read_only"
    assert registry.require("mcp_read_tool").mutability == "read_only"
    assert registry.require("mcp_call_tool").approval_policy == "explicit"
    assert report["status"] == "approval_required"


def test_compact_inventory_discovers_named_server_once_and_uses_cache(tmp_path):
    service, session = _service(tmp_path)
    calls = 0
    original = session.list_tools

    async def counted_list_tools():
        nonlocal calls
        calls += 1
        return await original()

    session.list_tools = counted_list_tools

    unrelated = service.compact_inventory("Explain dependency graphs")
    first = service.compact_inventory("Check demo through MCP")
    second = service.compact_inventory("Show demo MCP status")

    assert unrelated["tools"] == []
    assert first["selected_server"] == "demo"
    assert [item["name"] for item in first["tools"]] == ["status", "modify"]
    assert first["tools"][0]["read_only"] is True
    assert second["discovery_status"] == "cached"
    assert calls == 1


def test_compact_inventory_discovers_host_named_vendor_server_without_mcp_word(tmp_path):
    config = tmp_path / "mcp.json"
    config.write_text(json.dumps({"mcpServers": {"third_party_unreal": {"command": "demo-server"}}}))
    session = FakeSession()

    @asynccontextmanager
    async def connector(_spec):
        yield session

    service = NativeMcpClientService(config, connector=connector)
    packet = service.compact_inventory("In Unreal, add a variable to this Blueprint")

    assert packet["selected_server"] == "third_party_unreal"
    assert packet["discovery_status"] == "completed"
    assert packet["tools"]


def test_compact_inventory_treats_ludus_as_an_unreal_provider(tmp_path):
    config = tmp_path / "mcp.json"
    config.write_text(json.dumps({"mcpServers": {"ludus-mcp": {"command": "demo-server"}}}))
    session = FakeSession()

    @asynccontextmanager
    async def connector(_spec):
        yield session

    service = NativeMcpClientService(config, connector=connector)
    generic = service.compact_inventory("In Unreal, build the complete Blueprint graph")
    generic_mcp = service.compact_inventory("Use MCP in Unreal to build the complete Blueprint graph")
    packet = service.compact_inventory("Use Ludus to build the complete Unreal Blueprint graph")

    assert generic["selected_server"] == ""
    assert generic["tools"] == []
    assert generic_mcp["selected_server"] == ""
    assert generic_mcp["tools"] == []
    assert packet["selected_server"] == "ludus-mcp"
    assert packet["discovery_status"] == "completed"
    assert packet["tools"]


def test_default_mcp_transport_reuses_session_and_inventory(tmp_path, monkeypatch):
    config = tmp_path / "persistent.json"
    config.write_text(json.dumps({"mcpServers": {"persistent_demo": {"command": "demo-server"}}}))
    session = FakeSession()
    opened = 0

    @asynccontextmanager
    async def connector(_spec):
        nonlocal opened
        opened += 1
        yield session

    monkeypatch.setattr(
        NativeMcpClientService,
        "_default_connector",
        staticmethod(connector),
    )
    service = NativeMcpClientService(config)

    first = service.list_tools("persistent_demo")
    second = service.list_tools("persistent_demo")
    receipt = service.call_tool("persistent_demo", "status", {}, require_read_only=True)

    assert first["ok"] is True
    assert second["cache_hit"] is True
    assert receipt["ok"] is True
    assert receipt["connection_reused"] is True
    assert opened == 1


def test_amateur_mcp_prompt_selects_native_read_only_status_tool():
    result = _validate_planning_result(
        {"primary_route": "chat", "function_calls": [], "confidence": 0.7},
        _action_catalog(),
        {},
        original_prompt="Can you check Maya through MCP?",
        mcp_context={
            "configured": True,
            "selected_server": "maya",
            "tools": [{"name": "maya_status", "description": "Check connection status", "read_only": True}],
        },
    )

    assert result["primary_route"] == "mcp_native"
    assert result["function_calls"] == [{
        "action_type": "mcp_read_tool",
        "arguments": {"server": "maya", "tool": "maya_status", "arguments": {}},
        "reason": "Use the configured native MCP capability selected from live tool discovery.",
    }]
    assert result["mutation_requested"] is False


def test_precise_mutating_mcp_prompt_keeps_arguments_and_approval_path():
    result = _validate_planning_result(
        {
            "primary_route": "chat",
            "function_calls": [{
                "action_type": "mcp_call_tool",
                "arguments": {
                    "server": "demo",
                    "tool": "modify",
                    "arguments": {"value": 3},
                },
            }],
            "confidence": 0.8,
        },
        _action_catalog(),
        {},
        original_prompt="Use demo MCP modify with value 3",
        mcp_context={
            "configured": True,
            "selected_server": "demo",
            "tools": [{"name": "modify", "description": "Change a value", "read_only": False}],
        },
    )

    call = result["function_calls"][0]
    assert call["action_type"] == "mcp_call_tool"
    assert call["arguments"]["arguments"] == {"value": 3}
    assert result["mutation_requested"] is True


def test_native_mcp_plan_survives_route_and_provider_compilation():
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.providers import ActionGraphProvider
    from tech_connector.services.prompt.prompt_intent_service import (
        understand_prompt_request_deterministic,
    )
    from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
    from tech_connector.services.prompt.prompt_task_splitter_service import build_request_task_graph

    prompt = "Can you check Maya through MCP?"
    understanding = understand_prompt_request_deterministic(prompt, host="maya")
    task_graph = build_request_task_graph(prompt, host="maya", understanding=understanding)
    execution_context = {
        "request_understanding": understanding.to_dict(),
        "task_graph": task_graph,
        "planning_result": {
            "function_calls": [{
                "action_type": "mcp_read_tool",
                "arguments": {"server": "maya", "tool": "maya_status", "arguments": {}},
                "reason": "Check the configured Maya MCP connection.",
            }],
        },
    }

    decision = classify_prompt_route(prompt, execution_context=execution_context)
    plan = ActionGraphProvider()._plan_from_route_decision(
        RequestContext(text=prompt, extras={"prompt_route_decision": decision.to_dict()}),
        decision.to_dict(),
    )

    assert decision.route == "action_graph"
    assert decision.provider == "action_graph"
    assert decision.requires_confirmation is False
    assert plan["actions"][0]["type"] == "mcp_read_tool"
    assert plan["actions"][0]["args"]["tool"] == "maya_status"


def test_host_mcp_compact_profile_keeps_full_api_behind_one_gateway(monkeypatch):
    from tech_connector.bridges.host_mcp_server import create_host_mcp_server
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry

    class FakeFastMcp:
        def __init__(self, _name):
            self.tools = []

        def tool(self, **options):
            def decorate(function):
                self.tools.append((function.__name__, options))
                return function

            return decorate

    monkeypatch.delenv("TECH_CONNECTOR_MCP_TOOL_PROFILE", raising=False)
    server = create_host_mcp_server("maya", fastmcp_class=FakeFastMcp)
    names = {name for name, _options in server.tools}

    assert "maya_indexed_tool_catalog" in names
    assert "maya_indexed_tool_schema" in names
    assert "maya_run_indexed_tool" in names
    assert "maya_native_api_catalog" in names
    assert "maya_native_api_schema" in names
    assert "maya_native_api_schemas" in names
    assert "maya_run_native_api" in names
    assert "maya_run_native_transaction" in names
    assert "maya_official_api_catalog" in names
    assert "maya_resolve_api_request" in names
    assert "maya_api_gateway" in names
    assert "maya_operation_scene_ls" not in names
    assert "maya_operation_rigging_create_rig" not in names
    operation_tools = {
        name
        for name in names
        if name.startswith("maya_operation_") and name != "maya_operation_catalog"
    }
    assert len(operation_tools) == 0
    assert "maya_project_context" in names
    assert len(names) == 23

    monkeypatch.setenv("TECH_CONNECTOR_MCP_TOOL_PROFILE", "full")
    full_server = create_host_mcp_server("maya", fastmcp_class=FakeFastMcp)
    full_names = {name for name, _options in full_server.tools}
    assert "maya_operation_scene_ls" in full_names
    assert names <= full_names
    assert len(full_names - names) == len(dcc_operation_registry("maya"))


def test_every_host_mcp_exposes_shared_discovery_and_control_tools(monkeypatch):
    from tech_connector.bridges.host_mcp_server import create_host_mcp_server
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
    from tech_connector.services.host_mcp_facade_service import MCP_HOSTS

    class FakeFastMcp:
        def __init__(self, _name):
            self.tools = []

        def tool(self, **options):
            def decorate(function):
                self.tools.append((function.__name__, options))
                return function

            return decorate

    monkeypatch.delenv("TECH_CONNECTOR_MCP_TOOL_PROFILE", raising=False)
    for host in MCP_HOSTS:
        server = create_host_mcp_server(host, fastmcp_class=FakeFastMcp)
        prefix = host.replace("3dsmax", "max").replace("_", "")
        names = {name for name, _options in server.tools}
        assert f"{prefix}_indexed_tool_catalog" in names
        assert f"{prefix}_run_indexed_tool" in names
        assert f"{prefix}_native_api_catalog" in names
        assert f"{prefix}_run_native_api" in names
        assert f"{prefix}_run_native_transaction" in names
        assert f"{prefix}_official_api_catalog" in names
        assert f"{prefix}_resolve_api_request" in names
        assert f"{prefix}_api_gateway" in names
        assert f"{prefix}_operation_catalog" in names
        assert f"{prefix}_project_context" in names
        assert len(names) == 23


def test_indexed_maya_project_tools_are_searchable_and_controlled(monkeypatch):
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade

    monkeypatch.setattr(
        "tech_connector.services.api_catalog_service.discover_dcc_api_catalog",
        lambda **_kwargs: {
            "hosts": {
                "maya": [{
                    "host": "maya",
                    "name": "build_character_rig",
                    "entry_point": "maya_tools.rigging.build_character_rig",
                    "signature": "build_character_rig(character_name, scale=1.0)",
                    "params": [],
                    "outputs": [],
                    "docstring": "Build a production character rig.",
                    "file_path": "maya_tools/rigging.py",
                    "line": 42,
                    "api_names": ["build_character_rig"],
                }],
            },
        },
    )
    facade = HostMcpFacade("maya", bridge=object(), environment={})

    catalog = facade.indexed_tool_catalog("character rig")
    schema = facade.indexed_tool_schema("build_character_rig")
    blocked = facade.run_indexed_tool(
        "maya_tools.rigging.build_character_rig",
        kwargs={"character_name": "Hero"},
        approved=True,
    )

    assert catalog["total_indexed"] == 1
    assert catalog["tools"][0]["entry_point"] == "maya_tools.rigging.build_character_rig"
    assert schema["ok"] is True
    assert schema["invocation"]["approval_required"] is True
    assert blocked["status"] == "approval_required"
    assert facade.status()["indexed_tool_count"] >= len(catalog["tools"])


def test_python_capable_hosts_can_run_exact_indexed_project_tools(monkeypatch):
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade

    monkeypatch.setattr(
        "tech_connector.services.api_catalog_service.discover_dcc_api_catalog",
        lambda **_kwargs: {
            "hosts": {
                "motionbuilder": [{
                    "host": "motionbuilder",
                    "name": "build_take",
                    "entry_point": "motionbuilder_tools.animation.build_take",
                    "signature": "build_take(name)",
                    "docstring": "Build a MotionBuilder take.",
                    "file_path": "motionbuilder_tools/animation.py",
                    "line": 8,
                }],
            },
        },
    )

    class PythonBridge:
        info = SimpleNamespace(supports_direct_execute=True)
        SYS_PATHS = ("C:/depot/tools",)

        def __init__(self):
            self.source = ""

        def execute(self, source, timeout=0):
            self.source = source
            return True, json.dumps({"take": "Demo"})

        def find_ports(self):
            return []

    bridge = PythonBridge()
    facade = HostMcpFacade(
        "motionbuilder",
        bridge=bridge,
        environment={
            "TECH_CONNECTOR_MCP_ALLOW_MUTATION": "1",
            "TECH_CONNECTOR_MCP_ALLOW_RAW_EXECUTION": "1",
        },
    )
    result = facade.run_indexed_tool(
        "motionbuilder_tools.animation.build_take",
        args=["Demo"],
        approved=True,
    )

    assert result["ok"] is True
    assert result["operation"] == "indexed_tool.call"
    assert result["result"] == {"take": "Demo"}
    assert "motionbuilder_tools.animation.build_take" in bridge.source
    assert "C:/depot/tools" in bridge.source


def test_unreal_native_api_uses_controlled_python_execution_without_api_call_operation():
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade

    class UnrealPythonBridge:
        def __init__(self):
            self.source = ""

        def execute_python(self, source, timeout=0):
            self.source = source
            return {"ok": True, "result": json.dumps({"asset": "/Game/Demo"})}

        def find_ports(self):
            return []

    bridge = UnrealPythonBridge()
    facade = HostMcpFacade(
        "unreal",
        bridge=bridge,
        environment={
            "TECH_CONNECTOR_MCP_ALLOW_MUTATION": "true",
            "TECH_CONNECTOR_MCP_ALLOW_RAW_EXECUTION": "true",
        },
    )
    result = facade.run_native_api(
        "unreal.EditorAssetLibrary.load_asset",
        args=["/Game/Demo"],
        approved=True,
    )

    assert result["ok"] is True
    assert result["operation"] == "native_api.call"
    assert result["result"] == {"asset": "/Game/Demo"}
    assert "unreal.EditorAssetLibrary.load_asset" in bridge.source


def test_live_native_maya_api_is_browsable_schema_checked_and_controlled():
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade

    class NativeBridge:
        def find_ports(self):
            return [7001]

        def execute(self, code, timeout=0):
            if "tech_connector.native_api_schema.v1" in code:
                return True, json.dumps({
                    "schema": "tech_connector.native_api_schema.v1",
                    "path": "maya.cmds.polyCube",
                    "name": "polyCube",
                    "kind": "callable",
                    "callable": True,
                    "signature": "(*args, **kwargs)",
                    "documentation": "Create a polygonal cube.",
                })
            return True, json.dumps({
                "schema": "tech_connector.native_api_catalog.v1",
                "namespace": "maya.cmds",
                "total": 2,
                "members": [
                    {"name": "polyCube", "path": "maya.cmds.polyCube", "kind": "callable"},
                    {"name": "polySphere", "path": "maya.cmds.polySphere", "kind": "callable"},
                ],
            })

    facade = HostMcpFacade("maya", bridge=NativeBridge(), environment={})

    catalog = facade.native_api_catalog("maya.cmds", "cube")
    schema = facade.native_api_schema("maya.cmds.polyCube")
    blocked = facade.run_native_api("maya.cmds.polyCube", kwargs={"name": "Demo"}, approved=True)
    rejected = facade.native_api_schema("os.system")

    assert catalog["ok"] is True
    assert catalog["total_in_namespace"] == 2
    assert catalog["members"] == [
        {"name": "polyCube", "path": "maya.cmds.polyCube", "kind": "callable"}
    ]
    assert schema["native_api"]["signature"] == "(*args, **kwargs)"
    assert schema["invocation"]["approval_required"] is True
    assert blocked["status"] == "approval_required"
    assert "outside the supported maya API roots" in rejected["error"]


def test_host_mcp_status_distinguishes_open_port_from_authenticated_session():
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade

    class StaleBridge:
        def find_ports(self):
            return [7001]

        def session_info(self, port=None):
            return {
                "ok": False,
                "port": port,
                "error": "A valid local Tech Connector bridge session is required.",
            }

    status = HostMcpFacade("maya", bridge=StaleBridge(), environment={}).status()

    assert status["transport_reachable"] is True
    assert status["connected"] is False
    assert status["ports"] == [7001]
    assert status["verified_ports"] == []
    assert status["selected_port"] is None
    assert "valid local Tech Connector bridge session" in status["session_errors"]["7001"]

def _approval_fixture(transport):
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade, MUTATION_ENV, RAW_EXECUTION_ENV

    bridge = SimpleNamespace(safe_call=transport, execute=transport, execute_command=transport)
    return HostMcpFacade("unreal", bridge=bridge, environment={MUTATION_ENV: "1", RAW_EXECUTION_ENV: "1"})


def _apply_asset_edit(facade, approval):
    return facade.run_operation("asset.rename", {"asset_path": "/Game/Source", "new_name": "Result"},
                                approved=approval)


@pytest.mark.parametrize("approval", ["false", "true", 1, {"accepted": True}])
def test_only_boolean_approval_can_dispatch_mutations(approval):
    def unexpected(*args, **kwargs):
        pytest.fail("No host writes before approval")

    facade = _approval_fixture(unexpected)
    assert _apply_asset_edit(facade, approval)["status"] == "approval_required"
    assert facade.execute_python("pass", approved=approval)["status"] == "approval_required"
    assert facade.run_native_api("unreal.EditorAssetLibrary.load_asset", approved=approval)["status"] == "approval_required"
    facade.host = "photoshop"
    assert facade.run_native_transaction([{"descriptor": {"_obj": "make"}}],
                                         approved=approval)["status"] == "approval_required"


def test_suggested_call_requires_a_separate_approval():
    facade = _approval_fixture(lambda *args, **kwargs: pytest.fail("Discovery must not authorize execution"))
    details = facade.api_gateway("describe", tool="asset.rename")
    assert not details["next_call"].get("approved")


@pytest.mark.parametrize("reply", [
    (True, False), (True, None), ("false", {"ok": True}),
    {"ok": "false", "result": {"ok": True}},
    {"ok": True, "verified": False, "result": {"ok": True}},
    {"ok": True, "exit_code": 4, "result": {"ok": True}},
    (True, {"status": "queued"}),
    (True, {"ok": True, "result": json.dumps({"dry_run": True})}),
    (True, {"result": {"ok": True}, "data": {"success": False}}),
])
def test_unconfirmed_writes_keep_reconciliation_evidence(reply):
    facade = _approval_fixture(lambda *args, **kwargs: reply)
    for result in (_apply_asset_edit(facade, True), facade.execute_python("pass", approved=True)):
        assert result["ok"] is False
        assert result["requires_reconciliation"] is True
        assert result["retryable"] is False


def test_read_only_false_values_remain_data():
    facade = _approval_fixture(lambda *args, **kwargs: (True, False))
    receipt = facade.run_operation("level.scan_loaded")
    assert receipt["ok"] is True and receipt["result"] is False
    assert _apply_asset_edit(_approval_fixture(lambda *a, **kw: (True, {"path": "/Game/Result"})), True)["ok"]


def test_successful_nested_transaction_cannot_override_failed_transport():
    response = {"ok": False, "result": {"schema": "tech_connector.native_api_transaction_receipt.v1",
                                         "ok": True, "status": "completed", "steps": []}}
    facade = _approval_fixture(lambda *args, **kwargs: response)
    facade.host = "blender"
    result = facade.run_native_transaction([{"action": "get", "path": "bpy", "member": "data"}], approved=True)
    assert not result["ok"] and result["status"] != "completed"
    assert result["requires_reconciliation"] and not result["retryable"]


@pytest.mark.parametrize("structured", [{"status": "queued"}, {"ok": "false"}, {"ok": True, "verified": False},
                                         {"exit_code": 5}, False, None])
def test_native_mcp_mutations_reject_ambiguous_tool_replies(tmp_path, structured):
    service, session = _service(tmp_path)

    async def send(name, args):
        session.calls.append((name, args))
        return SimpleNamespace(isError=False, structuredContent=structured, content=[])

    session.call_tool = send
    receipt = service.call_tool("demo", "modify", {})
    assert receipt["ok"] is False
    assert receipt["requires_reconciliation"] and not receipt["retryable"]
    assert len(session.calls) == 1
