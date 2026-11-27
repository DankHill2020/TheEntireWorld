from tech_connector.game_engine.integration.cross_platform_network_qualification_service import (
    _marker,
    validate_cross_platform_network_qualification,
)


def test_marker_parses_network_summary_and_quoted_scene() -> None:
    parsed = _marker(
        'noise\nTC_ROOT_MOTION_CLIENT_OK packets=216 corrections=110 authenticated=1 '
        'scene_id="scene one" replicated_state_hash=6465559496799070059\n',
        "TC_ROOT_MOTION_CLIENT_OK",
    )

    assert parsed == {
        "packets": 216,
        "corrections": 110,
        "authenticated": 1,
        "scene_id": "scene one",
        "replicated_state_hash": 6465559496799070059,
    }


def test_marker_fails_closed_when_marker_is_absent() -> None:
    assert _marker("TC_PLAYER_OK frames=300", "TC_ROOT_MOTION_CLIENT_OK") == {}


def test_validator_fails_closed_for_missing_report(tmp_path) -> None:
    result = validate_cross_platform_network_qualification(
        tmp_path / "missing.json", source_root=tmp_path,
    )

    assert result == {"valid": False, "gates": ["report"]}
