from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.native_editor_operation_service import (
    native_editor_operation_from_text,
)
from tech_connector.game_engine.integration.runtime_parity_qualification_service import (
    qualify_world_ai_runtime_parity,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    build_unreal_parity_scorecard,
)


def test_world_ai_workloads_promote_only_after_all_suites_pass(tmp_path):
    result = qualify_world_ai_runtime_parity(tmp_path, tmp_path / "receipts")

    assert result["status"] == "passed", result
    assert result["metrics"]["streaming_cell_count"] == 4096
    assert result["metrics"]["navigation_route_count"] == 96
    assert result["metrics"]["navigation_node_count"] >= 5000
    assert result["metrics"]["crowd_agent_count"] == 250
    assert result["metrics"]["ai_decision_count"] == 2048
    assert all(result["checks"].values())
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=[result["receipt"]])
    runtime = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "core_runtime")
    assert next(row for row in runtime["gates"] if row["gate_id"] == "runtime.world_ai")["status"] == "passed"


def test_crowd_prompt_routes_to_the_same_user_tool(tmp_path):
    assert native_editor_operation_from_text("Preview the crowd avoidance for these NPCs") == "native.preview_crowd_steering"
    result = TCEditorAPI(tmp_path).preview_crowd_steering([
        {"character_id": "left", "position": [-0.2, 0, 0], "goal": [5, 0, 0], "preferred_speed": 2},
        {"character_id": "right", "position": [0.2, 0, 0], "goal": [-5, 0, 0], "preferred_speed": 2},
    ])
    assert [row["character_id"] for row in result] == ["left", "right"]
    assert all(row["avoided"] for row in result)
