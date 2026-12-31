import json
import sys
from types import SimpleNamespace


class _FakeFastMCP:
    def __init__(self, *_args, **_kwargs):
        pass

    def tool(self):
        return lambda function: function


sys.modules.setdefault("fastmcp", SimpleNamespace(FastMCP=_FakeFastMCP))

from tech_connector.bridges.unreal import unreal_mcp_server
from tech_connector.services.host_mcp_facade_service import MUTATION_ENV, RAW_EXECUTION_ENV


def test_unreal_raw_tools_require_both_policies(monkeypatch):
    monkeypatch.delenv(MUTATION_ENV, raising=False)
    monkeypatch.delenv(RAW_EXECUTION_ENV, raising=False)

    call = json.loads(unreal_mcp_server.unreal_call("unreal.SystemLibrary.collect_garbage"))
    execute = json.loads(unreal_mcp_server.unreal_execute_python("print('unsafe')"))

    assert call["status"] == "approval_required"
    assert execute["status"] == "approval_required"
    assert f"{RAW_EXECUTION_ENV}=1" in call["required_controls"]


def test_unreal_mutating_typed_operation_requires_policy(monkeypatch):
    monkeypatch.delenv(MUTATION_ENV, raising=False)

    result = json.loads(
        unreal_mcp_server.unreal_run_operation(
            "gameplay.create_stamina_component",
            {},
            approved=True,
        )
    )

    assert result["status"] == "approval_required"


def test_unreal_cpp_preview_remains_available_without_mutation_policy(monkeypatch, tmp_path):
    monkeypatch.delenv(MUTATION_ENV, raising=False)

    result = json.loads(
        unreal_mcp_server.unreal_create_cpp_python_wrapper(
            str(tmp_path),
            "Expose a safe asset query",
            apply=True,
        )
    )

    assert result["status"] == "approval_required"


def test_unreal_operation_search_and_schema_cover_full_typed_surface():
    search = json.loads(unreal_mcp_server.unreal_operation_search(
        query="compile errors", category="blueprint", mutates_project=False,
    ))
    schema = json.loads(unreal_mcp_server.unreal_operation_schema(
        "blueprint.apply_graph_spec"
    ))

    assert search["ok"] is True
    assert any(row["key"] == "blueprint.get_compile_errors" for row in search["operations"])
    assert schema["ok"] is True
    assert schema["operation"]["mutates_project"] is True
    assert schema["operation"]["required"]


def test_unreal_action_surface_exposes_more_than_the_typed_registry():
    surface = json.loads(unreal_mcp_server.unreal_action_surface())
    search = json.loads(unreal_mcp_server.unreal_action_search(
        query="pose search", domain="motion_matching", limit=20,
    ))
    schema = json.loads(unreal_mcp_server.unreal_action_schema(
        "animation.sample_pose"
    ))

    assert surface["typed_operations"] >= 208
    assert surface["verified_unreal_tools"] >= 293
    assert surface["native_unreal_python_api"] >= 12000
    assert surface["total_callable_surface"] > 12000
    assert search["total"] >= 8
    assert any(row["kind"] == "operation" for row in search["actions"])
    assert any(row["kind"] == "unreal_tools_function" for row in search["actions"])
    assert schema["ok"] is True
    assert schema["execution_route"] == "unreal_run_operation"


def test_unified_action_runner_keeps_mutations_behind_policy(monkeypatch):
    monkeypatch.delenv(MUTATION_ENV, raising=False)

    result = json.loads(unreal_mcp_server.unreal_run_action(
        "gameplay.create_stamina_component",
        params={},
        approved=True,
    ))

    assert result["status"] == "approval_required"


def test_epic_proxy_limits_unapproved_calls_to_declared_read_only_tools(monkeypatch):
    calls = []

    class Client:
        def list_tools(self, *_args, **_kwargs):
            return {"ok": True, "tools": []}

        def call_tool(self, server, tool, arguments, **kwargs):
            calls.append((server, tool, arguments, kwargs))
            return {"ok": True}

    monkeypatch.setattr(unreal_mcp_server, "_epic_client", Client())

    result = json.loads(unreal_mcp_server.unreal_epic_mcp_call(
        "describe_toolsets", {}, approved=False,
    ))

    assert result["ok"] is True
    assert calls[0][3]["require_read_only"] is True


def test_epic_proxy_mutation_requires_installation_policy(monkeypatch):
    monkeypatch.delenv(MUTATION_ENV, raising=False)

    result = json.loads(unreal_mcp_server.unreal_epic_mcp_call(
        "call_tool", {"name": "spawn_actor"}, approved=True,
    ))

    assert result["status"] == "approval_required"


def test_truthy_non_boolean_input_cannot_authorize_a_write(monkeypatch):
    monkeypatch.setenv(MUTATION_ENV, "1")
    monkeypatch.setenv(RAW_EXECUTION_ENV, "1")
    monkeypatch.setattr(unreal_mcp_server, "_epic_client", None)
    monkeypatch.setattr(unreal_mcp_server, "_bridge", None)
    for value in ("false", "true", 1):
        for method in (unreal_mcp_server.unreal_call, unreal_mcp_server.unreal_epic_mcp_call):
            assert json.loads(method("do_work", approved=value))["status"] == "approval_required"


def test_unreal_raw_nested_failure_requires_inspection(monkeypatch):
    monkeypatch.setenv(MUTATION_ENV, "1")
    monkeypatch.setenv(RAW_EXECUTION_ENV, "1")
    monkeypatch.setattr(unreal_mcp_server, "_bridge", SimpleNamespace(
        safe_call=lambda *a, **kw: {"ok": True, "result": {"status": "queued"}}))
    result = json.loads(unreal_mcp_server.unreal_call("do_work", approved=True))
    assert not result["ok"] and result["requires_reconciliation"] and not result["retryable"]
