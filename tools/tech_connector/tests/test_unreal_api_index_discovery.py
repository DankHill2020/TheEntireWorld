from __future__ import annotations

from tech_connector.services.unreal.unreal_api_index_service import (
    resolve_cached_unreal_api_item,
    unreal_api_index_status,
)
from tech_connector.services.unreal.unreal_capability_audit_service import (
    format_unreal_capability_audit_report,
)
from tech_connector.services.unreal.unreal_capability_inventory_service import (
    build_unreal_capability_inventory,
    resolve_unreal_inventory_item,
)


def test_checked_in_unreal_58_index_is_canonical_and_discoverable():
    status = unreal_api_index_status("5.8")

    assert status["available"] is True
    assert status["record_count"] > 10_000
    assert status["index_file"].endswith("parsed_index_v1.json")
    assert status["member_file"].endswith("parsed_members_v1.json")


def test_public_api_exposes_unreal_index_status():
    from tech_connector import api

    status = api.unreal_api_index_status()

    assert status["available"] is True
    assert status["version"] == "5.8"


def test_inventory_uses_cached_index_without_project_reflection_database(tmp_path):
    build_unreal_capability_inventory.cache_clear()
    inventory = build_unreal_capability_inventory(str(tmp_path))

    assert inventory["counts"]["base_unreal_python_api"] > 10_000
    provider = inventory["lazy_provider_status"]["unreal_python_api"]
    assert provider["available"] is True
    assert provider["canonical_cache"]["available"] is True


def test_cached_api_exact_lookup_routes_through_canonical_inventory(tmp_path):
    assert resolve_cached_unreal_api_item("unreal.ScopedSlowTask") is not None

    build_unreal_capability_inventory.cache_clear()
    result = resolve_unreal_inventory_item("unreal.ScopedSlowTask", str(tmp_path))

    assert result["ok"] is True
    assert result["section"] == "base_unreal_python_api"
    assert result["item"]["location"] == "canonical_unreal_docs_cache"


def test_human_audit_formatter_accepts_dictionary_provider_gap():
    report = format_unreal_capability_audit_report({
        "ok": False,
        "counts": {},
        "canonical_inventory": {
            "gaps": {
                "base_unreal_python_api_provider": {
                    "available": False,
                    "reason": "example",
                }
            }
        },
    })

    assert "available: False" in report
    assert "reason: example" in report
