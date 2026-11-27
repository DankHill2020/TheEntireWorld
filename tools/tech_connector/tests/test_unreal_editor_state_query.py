from reasoning_runtime.engine.request_context import RequestContext

from tech_connector.game_engine.integration.dcc_execution_service import (
    DccExecutionRequest,
    UnrealExecutionAdapter,
    build_dcc_execution_request,
)
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route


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


def test_character_blueprint_ability_assessment_routes_to_contextual_read_only_scan():
    prompt = "in unreal i'd like to assess what Time based abilities we have in our character blueprint"

    decision = classify_prompt_route(prompt)

    assert decision.route == "unreal_capability"
    assert decision.operation_mode == "query"
    assert decision.mutation_scope == "read_only"
    assert decision.requires_confirmation is False
    assert decision.target_identifier == "blueprint.assess_features"
    assert decision.callable_name.endswith("assess_blueprint_features")
    assert decision.keyword_args["asset_path"] == ""
    assert decision.keyword_args["feature_query"] == prompt
    assert decision.missing_info == []
    assert "connect_node_pins" not in decision.callable_name


def test_read_only_execution_boundary_replaces_mutating_unreal_callable():
    prompt = "in unreal assess what abilities we have in our character blueprint"
    request = build_dcc_execution_request(
        {
            "execution_environment": "unreal",
            "operation_mode": "query",
            "target_type": "dcc_scene_query",
            "target_identifier": "blueprint",
            "callable_name": "unreal_tools.blueprint.connect_node_pins",
            "mutation_scope": "read_only",
        },
        RequestContext(text=prompt),
    )

    assert request.target_identifier == "blueprint.scan"
    assert request.callable_name.endswith("scan_blueprint_by_query")
    assert "connect_node_pins" not in request.callable_name


def test_contextual_blueprint_scan_uses_relationship_assessment(monkeypatch):
    adapter = UnrealExecutionAdapter(host="unreal")
    calls = []

    class Bridge:
        def call(self, function, **kwargs):
            calls.append((function, kwargs))
            if function.endswith("scan_blueprint_by_query"):
                return True, '{"asset_path":"/Game/BP_Hero"}'
            return True, (
                '{"details":[{"asset_path":"/Game/BP_Hero","parent_class":"/Script/Engine.Character",'
                '"graphs":[{"name":"EventGraph","nodes":[{"title":"Get BP_AbilityPersonalRewind",'
                '"pins":[{"name":"BP_AbilityPersonalRewind","value":""}]}]}]}]}'
            )

    monkeypatch.setattr(adapter, "_unreal_bridge", lambda: Bridge())

    request = DccExecutionRequest(
        execution_environment="unreal",
        operation_mode="query",
        target_type="dcc_callable",
        target_identifier="blueprint.assess_features",
        callable_name="tech_connector.bridges.unreal.unreal_blueprint_inspection.assess_blueprint_features",
        keyword_args={"asset_path": "", "feature_query": "Assess time based abilities"},
        mutation_scope="read_only",
        original_prompt="Assess time based abilities in our character blueprint",
    )

    result = adapter.query(
        request,
        RequestContext(text=request.original_prompt),
    )

    assert result.status == "completed"
    assert calls[0][0].endswith("scan_blueprint_by_query")
    assert calls[1][0].endswith("collect_semantic_project_batch")
    assert result.structured_data["operation"] == "blueprint.assess_features"
    assert "Unreal Blueprint feature assessment" in result.user_message
    assert "`BP_AbilityPersonalRewind`" in result.user_message
