from __future__ import annotations

from tech_connector.game_engine.integration.dcc_offline_api_qualification_service import (
    OFFLINE_API_QUALIFICATION_SCHEMA,
    qualify_offline_dcc_api_contracts,
)
from tech_connector.game_engine.integration.dcc_capability_audit_service import (
    _callable_contract_exists,
    _unreal_bridge_callable_contracts,
)
from tech_connector.services.host_mcp_facade_service import HostMcpFacade


def test_every_host_passes_offline_official_api_qualification() -> None:
    report = qualify_offline_dcc_api_contracts(checked_at="2026-11-10T12:00:00+00:00")

    assert report["schema"] == OFFLINE_API_QUALIFICATION_SCHEMA
    assert report["live_host_claim"] is False
    assert report["workflow_catalog"]["valid"] is True
    from tech_connector.services.host_mcp_facade_service import MCP_HOSTS
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
    expected_count = sum(len(dcc_operation_registry(host)) for host in MCP_HOSTS)
    assert expected_count >= 476
    assert report["summary"] == {
        "host_count": 11,
        "offline_api_qualified": 11,
        "failed": 0,
        "official_reference_count": 28027 + 216615,
        "typed_operation_count": expected_count,
        "workflow_count": 11,
        "live_host_verified": 0,
    }
    assert sum(row["typed_operation_count"] for row in report["hosts"]) == report["summary"]["typed_operation_count"]
    assert all(row["status"] == "offline_api_qualified" for row in report["hosts"])
    assert all(not row["gates"] for row in report["hosts"])
    assert all(row["reference_samples"] for row in report["hosts"])
    assert all(row["live_host_verified"] is False for row in report["hosts"])


def test_offline_qualification_covers_versions_safety_and_readback() -> None:
    report = qualify_offline_dcc_api_contracts(checked_at="2026-11-10T12:00:00+00:00")

    for host in report["hosts"]:
        assert host["typed_operation_count"] > 0
        assert host["structurally_executable_operation_count"] > 0
        assert host["official_references"]["count"] > 0
        for workflow in host["workflows"]:
            assert workflow["version"] == "1.0.0"
            assert workflow["readback_operations"]
            assert workflow["parity_checks"]
            assert workflow["restoration_requirements"]
            assert "source_link_manifest" in workflow["portable_outputs"]
            if workflow["mutating"]:
                assert workflow["explicit_confirmation_required"] is True


def test_host_mcp_exposes_offline_qualification_without_live_bridge() -> None:
    result = HostMcpFacade("maya", bridge=object(), environment={}).offline_api_qualification()

    assert result["evidence_class"] == "offline_official_api_contract"
    assert result["live_host_claim"] is False
    assert result["host"]["host"] == "maya"
    assert result["host"]["status"] == "offline_api_qualified"


def test_split_unreal_cpp_bridge_contracts_are_verified() -> None:
    expected = {
        "qualify_pose_search_decisions",
        "sample_animation_pose",
        "qualify_chaos_ccd_and_substepping",
        "qualify_control_rig_execution",
    }

    assert expected <= _unreal_bridge_callable_contracts()
    for name in expected:
        assert _callable_contract_exists(
            f"unreal.AIStudioBridgeLibrary.{name}", host="unreal"
        )


def test_offline_qualification_cache_returns_isolated_receipts() -> None:
    first = qualify_offline_dcc_api_contracts(checked_at="first", refresh=True)
    first["hosts"][0]["gates"].append("consumer_mutation")

    second = qualify_offline_dcc_api_contracts(checked_at="second")

    assert second["checked_at"] == "second"
    assert "consumer_mutation" not in second["hosts"][0]["gates"]
