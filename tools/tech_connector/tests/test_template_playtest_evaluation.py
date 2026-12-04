import pytest

from tech_connector.game_engine.integration.template_playtest_evaluation_service import (
    REQUIRED_CATALOG_TEMPLATES,
    REQUIRED_REPRESENTATIVE_TEMPLATES,
    complete_playtest_session,
    create_playtest_campaign,
    create_playtest_session,
    evaluate_template_playtests,
    record_playtest_event,
)


def test_campaign_creates_empty_truthful_collection_plan(tmp_path):
    campaign = create_playtest_campaign(tmp_path)
    assert campaign["required_session_count"] == 100
    assert len(campaign["templates"]) == 20
    assert campaign["scope"] == "catalog"
    assert list(tmp_path.glob("playtest-*.json")) == []
    result = evaluate_template_playtests(tmp_path)
    assert result["status"] == "blocked"
    assert result["remaining_session_count"] == 100


def test_fun_parity_requires_enough_successful_high_quality_human_sessions(tmp_path):
    for template_id in REQUIRED_CATALOG_TEMPLATES:
        for index in range(5):
            session = create_playtest_session(
                tmp_path, template_id, player_id=f"{template_id}-player-{index}",
            )
            record_playtest_event(session["session_path"], "objective_progress", 90.0)
            complete_playtest_session(
                session["session_path"], completed=True, duration_seconds=275.0,
                fun_rating=4, clarity_rating=5, feel_rating=4,
            )
    result = evaluate_template_playtests(tmp_path)
    assert result["status"] == "passed"
    assert result["template_count"] == 20
    assert all(row["completion_rate"] == 1.0 for row in result["templates"])
    assert all(row["distinct_player_count"] == 5 for row in result["templates"])


def test_fun_parity_fails_closed_for_sparse_or_low_rated_evidence(tmp_path):
    session = create_playtest_session(tmp_path, "vehicle/time_trial")
    record_playtest_event(session["session_path"], "stuck", 45.0)
    complete_playtest_session(
        session["session_path"], completed=False, duration_seconds=70.0,
        fun_rating=2, clarity_rating=2, feel_rating=2,
    )
    result = evaluate_template_playtests(tmp_path)
    assert result["status"] == "blocked"
    vehicle = next(row for row in result["templates"] if row["template_id"] == "vehicle/time_trial")
    assert vehicle["friction_event_count"] == 1


def test_fun_parity_cannot_pass_with_only_one_qualified_template(tmp_path):
    for index in range(5):
        session = create_playtest_session(tmp_path, "third_person/none", player_id=f"player-{index}")
        complete_playtest_session(
            session["session_path"], completed=True, duration_seconds=300.0,
            fun_rating=5, clarity_rating=5, feel_rating=5,
        )
    result = evaluate_template_playtests(tmp_path)
    assert result["status"] == "blocked"
    assert sum(row["status"] == "passed" for row in result["templates"]) == 1


def test_completed_playtest_sessions_are_immutable(tmp_path):
    session = create_playtest_session(tmp_path, "fighting/versus")
    complete_playtest_session(
        session["session_path"], completed=True, duration_seconds=300.0,
        fun_rating=4, clarity_rating=4, feel_rating=4,
    )
    with pytest.raises(RuntimeError):
        record_playtest_event(session["session_path"], "retry", 301.0)
