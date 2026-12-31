from __future__ import annotations


def test_dcc_health_distinguishes_user_handoffs_from_missing_callables():
    from tech_connector.services.dcc_api_health_service import dcc_api_health_status

    dcc_api_health_status.cache_clear()
    report = dcc_api_health_status()
    unreal = report["hosts"]["unreal"]
    painter = report["hosts"]["substance_painter"]

    from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS
    assert len(UNREAL_OPERATIONS) >= 245
    assert unreal["declared_operation_count"] == len(UNREAL_OPERATIONS)
    assert unreal["executable_operation_count"] == len(UNREAL_OPERATIONS) - unreal["user_delegated_operation_count"]
    assert unreal["user_delegated_operation_count"] == 4
    assert unreal["missing_operation_count"] == 0
    assert unreal["covered_operation_count"] == unreal["declared_operation_count"]
    assert unreal["operation_status"] == "translated_with_user_handoffs"
    assert painter["user_delegated_operation_count"] == 1
    assert painter["missing_operation_count"] == 0
    assert painter["covered_operation_count"] == painter["declared_operation_count"]
    assert report["summary"]["missing_operation_count"] == 0
    assert report["summary"]["covered_operation_count"] == report["summary"]["declared_operation_count"]
