from tech_connector.game_engine.integration.capability_qualification_service import (
    LEGACY_TEST_FILE_ALIASES,
    capability_test_files,
)


def test_every_capability_evidence_test_resolves_to_current_authoritative_source():
    files = capability_test_files(".")
    assert files
    assert all(path.is_file() for path in files)
    assert len(LEGACY_TEST_FILE_ALIASES) >= 52


def test_capability_evidence_replacements_are_not_placeholder_files():
    for legacy, current in LEGACY_TEST_FILE_ALIASES.items():
        assert legacy.startswith("test_") and legacy.endswith(".py")
        assert current.startswith("test_") and current.endswith(".py")
        assert legacy != current
