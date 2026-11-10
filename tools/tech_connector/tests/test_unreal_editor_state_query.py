from reasoning_runtime.engine.request_context import RequestContext

from tech_connector.game_engine.integration.dcc_execution_service import (
    DccExecutionRequest,
    UnrealExecutionAdapter,
)


def test_editor_state_query_is_constant_cost_and_skips_asset_registry(monkeypatch):
    adapter = UnrealExecutionAdapter(host="unreal")
    captured = {}

    def run(source, _request):
        captured["source"] = source
        return True, {
            "current_level": "/Game/Maps/Demo.Demo:PersistentLevel",
            "selected_actors": ["Hero"],
            "selected_assets": ["/Game/Characters/Hero.Hero"],
            "errors": [],
        }

    monkeypatch.setattr(adapter, "_run_unreal_python", run)
    request = DccExecutionRequest(
        execution_environment="unreal",
        operation_mode="query",
        target_type="dcc_query",
        target_identifier="editor_state",
        mutation_scope="read_only",
        original_prompt="Report the current Unreal level, selected actors, and selected assets.",
    )

    result = adapter.query(request, RequestContext(text=request.original_prompt))

    assert result.status == "completed"
    assert "Demo:PersistentLevel" in result.user_message
    assert "Hero" in result.user_message
    assert "AssetRegistry" not in captured["source"]
    assert "get_assets_by_path" not in captured["source"]
