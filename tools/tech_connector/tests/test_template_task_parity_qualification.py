from __future__ import annotations

from tech_connector.game_engine.authoring.game_template_service import available_game_templates
from tech_connector.game_engine.integration.template_task_parity_qualification_service import (
    TASK_CONTRACTS,
    _state_changed,
)


def test_template_task_contracts_cover_every_catalog_variant():
    expected = {str(row["qualified_id"]) for row in available_game_templates()}
    assert set(TASK_CONTRACTS) == expected
    assert all(set(contract) == {"actions", "operations"} for contract in TASK_CONTRACTS.values())


def test_template_task_state_comparison_detects_variables_entities_and_motion():
    baseline = {"variables": {"ammo": 30}, "entities": [{"name": "Player", "position": [0, 1, 0]}]}
    assert not _state_changed(baseline, baseline)
    assert _state_changed(baseline, {"variables": {"ammo": 29}, "entities": baseline["entities"]})
    assert _state_changed(baseline, {"variables": baseline["variables"], "entities": [
        {"name": "Player", "position": [1, 1, 0]},
    ]})
    assert _state_changed(baseline, {"variables": baseline["variables"], "entities": [
        *baseline["entities"], {"name": "Projectile", "position": [0, 1, 1]},
    ]})


def test_template_task_qualification_is_prompt_accessible():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )
    operation = native_editor_operation_catalog()["native.qualify_template_task_parity"]
    assert operation.mutates_project is False
    assert native_editor_operation_from_text(
        "qualify template task parity"
    ) == "native.qualify_template_task_parity"
