import pytest

from tech_connector.game_engine.integration.animation_fx_human_evaluation_service import (
    RATING_FIELDS,
    complete_animation_fx_review_session,
    create_animation_fx_review_session,
    evaluate_animation_fx_human_reviews,
)


def _ratings(value=4.5):
    return {field: value for field in RATING_FIELDS}


def test_human_quality_evaluation_fails_closed_without_real_sessions(tmp_path):
    result = evaluate_animation_fx_human_reviews(tmp_path)
    assert result["qualified"] is False
    assert result["accepted_unique_sessions"] == 0
    assert result["claim"] == "no human quality parity claim"
    assert "25 additional" in result["failures"][0]


def test_session_cannot_be_completed_without_attestation_or_full_review(tmp_path):
    session = create_animation_fx_review_session(
        tmp_path, participant_id="participant-1", build_id="beta-42", scenario="locomotion and combat FX",
    )
    with pytest.raises(ValueError, match="attest"):
        complete_animation_fx_review_session(
            session["path"], ratings=_ratings(), duration_seconds=300,
            participant_attestation=False,
        )
    with pytest.raises(ValueError, match="three minutes"):
        complete_animation_fx_review_session(
            session["path"], ratings=_ratings(), duration_seconds=30,
            participant_attestation=True,
        )


def test_unique_attested_sessions_can_qualify_and_open_issues_block(tmp_path):
    for index in range(2):
        session = create_animation_fx_review_session(
            tmp_path, participant_id=f"participant-{index}", build_id="beta-42", scenario="full review",
        )
        complete_animation_fx_review_session(
            session["path"], ratings=_ratings(), duration_seconds=240,
            participant_attestation=True,
            critical_issues=["foot sliding"] if index == 0 else [],
        )
    blocked = evaluate_animation_fx_human_reviews(tmp_path, minimum_sessions=2)
    assert blocked["qualified"] is False
    assert blocked["critical_issue_count"] == 1

    replacement = create_animation_fx_review_session(
        tmp_path, participant_id="participant-0-fixed", build_id="beta-43", scenario="full review",
    )
    complete_animation_fx_review_session(
        replacement["path"], ratings=_ratings(), duration_seconds=240,
        participant_attestation=True,
    )
    qualified = evaluate_animation_fx_human_reviews(tmp_path, minimum_sessions=2)
    assert qualified["accepted_unique_sessions"] == 3
    assert qualified["qualified"] is False  # Earlier critical evidence remains visible until resolved.
