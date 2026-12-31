from pathlib import Path

from tech_connector.game_engine.integration.template_runtime_contract_qualification_service import (
    qualify_template_runtime_contracts,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    build_unreal_parity_scorecard,
)


def test_all_template_runtime_contracts_are_native_and_resolvable(tmp_path):
    result = qualify_template_runtime_contracts(tmp_path)

    assert result["status"] == "passed"
    assert result["failed_checks"] == []
    assert result["metrics"]["template_count"] == 20
    assert result["metrics"]["passed_template_count"] == 20
    assert result["metrics"]["device_execution_pending_count"] == 2
    assert result["metrics"]["representative_vertical_slice_count"] == 5
    assert result["metrics"]["catalog_vertical_slice_count"] == 5
    assert result["metrics"]["minimum_viable_template_count"] == 20
    assert result["metrics"]["completed_minimum_viable_template_count"] == 20
    assert result["metrics"]["representative_map_count"] == 5
    assert result["metrics"]["catalog_map_count"] == 20
    assert Path(result["report_path"]).is_file()
    assert Path(result["receipt_path"]).is_file()
    assert all(row["unsupported_operations"] == [] for row in result["templates"])
    assert all(row["dangling_targets"] == [] for row in result["templates"])
    assert result["checks"]["all_first_play_experiences_complete"] is True
    assert result["checks"]["all_minimum_viable_templates_complete"] is True
    assert result["checks"]["all_representative_vertical_slices_complete"] is True
    assert result["checks"]["all_representative_maps_complete"] is True
    assert result["checks"]["all_representative_materials_wired"] is True
    assert result["checks"]["all_representative_presentation_assets_complete"] is True
    assert result["checks"]["all_playable_spawns_supported"] is True
    assert all(row["checks"]["first_play_experience_declared"] for row in result["templates"])
    assert all(row["checks"]["first_play_controls_match_runtime"] for row in result["templates"])
    assert all(row["checks"]["minimum_viable_template_complete"] for row in result["templates"])
    assert all(row["checks"]["representative_map_complete"] for row in result["templates"])
    assert all(row["checks"]["representative_materials_wired"] for row in result["templates"])
    assert all(row["checks"]["representative_presentation_assets_complete"] for row in result["templates"])


def test_fresh_contract_receipt_can_close_automatic_maturity_label_gap(tmp_path):
    result = qualify_template_runtime_contracts(tmp_path / "qualification")
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=(result["receipt"],))
    templates = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "starter_templates")
    gate = next(row for row in templates["gates"] if row["gate_id"] == "templates.runtime_contracts")

    assert gate["status"] == "passed"
    assert gate["evidence"]["benchmark_id"] == "unreal-5.8-template-native-runtime-contracts-v1"
    device_gate = next(row for row in templates["gates"] if row["gate_id"] == "templates.device_matrix")
    assert device_gate["status"] == "blocked"


def test_template_contract_qualification_public_editor_and_prompt_surfaces(tmp_path):
    from tech_connector import api
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation,
        native_editor_operation_from_text,
    )

    assert api.qualify_template_runtime_contracts(tmp_path / "api")["status"] == "passed"
    assert TCEditorAPI(tmp_path).qualify_template_runtime_contracts()["status"] == "passed"
    assert native_editor_operation_from_text(
        "qualify template runtime contracts"
    ) == "native.qualify_template_runtime_contracts"
    assert native_editor_operation("native.qualify_template_runtime_contracts").mutates_project is False
