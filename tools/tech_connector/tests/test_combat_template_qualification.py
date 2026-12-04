from __future__ import annotations

from tech_connector.game_engine.integration.combat_template_qualification_service import (
    COMBAT_TEMPLATE_CONTRACTS,
    qualify_combat_templates,
)
from tech_connector.game_engine.integration.native_editor_operation_service import (
    native_editor_operation_catalog,
    native_editor_operation_from_text,
)
from tech_connector.game_engine.integration.template_playtest_evaluation_service import (
    COMBAT_PLAYTEST_REQUIREMENTS,
    complete_playtest_session,
    create_combat_playtest_campaign,
    create_playtest_session,
    evaluate_combat_playtests,
    record_playtest_event,
)


def test_combat_template_contracts_are_complete_and_fast(tmp_path):
    report = qualify_combat_templates(tmp_path)

    assert report["status"] == "passed"
    assert report["metrics"]["template_count"] == len(COMBAT_TEMPLATE_CONTRACTS)
    assert report["metrics"]["total_inspection_ms"] < 250.0
    assert all(row["metrics"]["inspection_ms"] < 100.0 for row in report["templates"])
    assert all(row["status"] == "passed" for row in report["templates"])
    assert (tmp_path / "combat_template_qualification.json").is_file()
    assert (tmp_path / "templates.combat_runtime.json").is_file()


def test_combat_playtest_evaluation_fails_closed_without_real_sessions(tmp_path):
    campaign = create_combat_playtest_campaign(tmp_path, sessions_per_template=5)
    report = evaluate_combat_playtests(tmp_path)

    assert campaign["required_session_count"] == 5 * len(COMBAT_PLAYTEST_REQUIREMENTS)
    assert campaign["required_observations"]
    assert report["status"] == "blocked"
    assert report["accepted_combat_observation_session_count"] == 0


def test_combat_playtest_requires_every_observation_per_accepted_session(tmp_path):
    template_id = "third_person/combat"
    session = create_playtest_session(tmp_path, template_id, player_id="human-1")
    for event_type in sorted(COMBAT_PLAYTEST_REQUIREMENTS[template_id] - {"player_respawned"}):
        record_playtest_event(session["session_path"], event_type, 10.0)
    complete_playtest_session(
        session["session_path"], completed=True, duration_seconds=300.0,
        fun_rating=5, clarity_rating=5, feel_rating=5,
    )

    report = evaluate_combat_playtests(tmp_path, minimum_sessions=1)
    row = next(value for value in report["templates"] if value["template_id"] == template_id)
    assert row["status"] == "blocked"
    assert row["checks"]["combat_observations_complete"] is False
    assert "player_respawned" in next(iter(row["missing_observations_by_session"].values()))


def test_combat_qualification_and_playtest_prompts_route_directly():
    catalog = native_editor_operation_catalog()
    assert catalog["native.qualify_combat_templates"].mutates_project is False
    assert catalog["native.create_combat_playtest_campaign"].mutates_project is True
    assert catalog["native.evaluate_combat_playtests"].mutates_project is False
    assert native_editor_operation_from_text("Qualify combat templates") == "native.qualify_combat_templates"
    assert native_editor_operation_from_text("Plan combat playtests") == "native.create_combat_playtest_campaign"
    assert native_editor_operation_from_text("Evaluate combat playtests") == "native.evaluate_combat_playtests"
