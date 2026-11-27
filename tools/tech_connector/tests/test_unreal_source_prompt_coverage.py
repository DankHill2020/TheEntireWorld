from tech_connector.services.unreal.unreal_source_prompt_coverage_service import (
    SCHEMA,
    audit_unreal_source_prompt_coverage,
)


def test_unreal_source_prompt_coverage_accounts_for_every_public_callable():
    report = audit_unreal_source_prompt_coverage()

    assert report["schema"] == SCHEMA
    assert report["source_callable_count"] == sum(report["counts"].values())
    assert report["counts"]["registered_user_operation"] >= 1
    assert report["counts"]["unclassified_public_candidate"] == 0
    assert report["unclassified_candidates"] == []
    assert not {
        "unreal_tools.sequence_importer.preflight_sequence_import_from_json",
        "unreal_tools.sequence_importer.create_cinematic_sequence_from_json",
        "unreal_tools.sequence_importer.retry_failed_cinematic_sequence_from_json",
        "unreal_tools.level.resolve_actor",
        "unreal_tools.level.create_validation_map",
    } & {row["function"] for row in report["unclassified_candidates"]}
