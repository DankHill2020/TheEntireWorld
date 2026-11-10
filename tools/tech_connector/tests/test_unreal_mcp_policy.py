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
