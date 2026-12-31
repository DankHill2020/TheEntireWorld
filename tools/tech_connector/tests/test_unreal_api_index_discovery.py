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


def test_supplemental_names_are_versioned_and_preserve_parsed_signatures(tmp_path):
    method = resolve_cached_unreal_api_item("unreal.Actor.actor_has_tag")
    assert method["source_kind"] == "official_docs_reference"
    assert method["docs_version"] == "5.8"
    result = resolve_unreal_inventory_item(method["qualified_name"], str(tmp_path))
    assert result["item"]["metadata"]["requires_live_schema"] is True
    assert resolve_cached_unreal_api_item(method["qualified_name"], "0.0") is None
    assert "overwrite_existing" in resolve_cached_unreal_api_item("unreal.AssetTools.create_asset")["signature"]


def test_reflection_keeps_late_members_and_rolls_back_partial_imports(tmp_path, monkeypatch):
    import json
    import sys
    import types

    import pytest

    from tech_connector.services.unreal.reflection_indexer import (
        REFLECTION_SCRIPT,
        persist_reflection_payload,
    )

    fake = types.ModuleType("unreal")
    fake.Large = type("Large", (), {f"field_{i:03}": i for i in range(510)})
    messages = []
    monkeypatch.setitem(sys.modules, "unreal", fake)
    monkeypatch.setenv("TECH_CONNECTOR_INTELLIGENCE_DIR", str(tmp_path))
    exec(REFLECTION_SCRIPT, {"print": messages.append})
    payload = json.loads(messages[0])
    root = str(tmp_path)
    query = "unreal.Large.field_509"
    assert not resolve_unreal_inventory_item(query, root)["ok"]
    with pytest.raises(AttributeError):
        persist_reflection_payload({**payload, "items": [*payload["items"], None]}, root)
    build_unreal_capability_inventory.cache_clear()
    assert not resolve_unreal_inventory_item(query, root)["ok"]
    persist_reflection_payload(payload, root)
    result = resolve_unreal_inventory_item(query, root)
    assert result["item"]["source"] == "unreal_reflection"
    assert result["item"]["metadata"]["default"] == "509"


def test_native_symbol_search_pages_and_schema_follow_project_and_host(tmp_path, monkeypatch):
    from tech_connector.services.unreal.reflection_indexer import persist_reflection_payload
    from tech_connector.services.unreal.unreal_action_surface_service import (
        search_unreal_actions, unreal_action_schema,
    )
    from tech_connector.services.unreal.unreal_capability_inventory_service import unreal_reflection_hints

    monkeypatch.setenv("TECH_CONNECTOR_INTELLIGENCE_DIR", str(tmp_path / "shared"))
    root = str(tmp_path)
    peer = str(tmp_path / "second")
    names = [f"unreal.LocalLens.measure_focus_{i}" for i in range(5)]
    data = [{"qualified_name": name, "kind": "method", "signature": "measure(distance: float)"}
            for name in names]
    # The same member in documentation and reflection must occupy only one row.
    shared = "unreal.Actor.actor_has_tag"
    persist_reflection_payload({"items": [*data, {"qualified_name": shared, "kind": "method"}]}, root)
    persist_reflection_payload({"items": [{"qualified_name": "unreal.LocalLens.measure_hidden"}]}, peer)
    options = {"kinds": ["base_unreal_python_api"], "project_root": root}
    pages = [search_unreal_actions("LocalLens measure", offset=n, limit=2, **options)
             for n in (0, 2, 4, 6)]
    assert all(page["total"] == 5 for page in pages)
    rows = [row for page in pages for row in page["actions"]]
    assert [row["name"] for row in rows] == names
    assert all(row["requires_live_schema"] for row in rows)
    assert unreal_action_schema(rows[-1]["canonical_key"], root)["action"]["signature"] == data[-1]["signature"]
    assert not unreal_action_schema(names[-1], peer)["ok"]
    assert not search_unreal_actions("LocalLens", mutates_project=False, **options)["actions"]
    assert not search_unreal_actions("LocalLens", domain="Other", **options)["actions"]
    common = search_unreal_actions(shared, **options)
    assert sum(action["name"] == shared for action in common["actions"]) == 1
    assert search_unreal_actions("", **options)["total"] == pages[0]["surface"]["native_unreal_python_api"]
    hints = unreal_reflection_hints([], terms=["measure", "focus"], limit=2, project_root=root)
    assert len(hints) == 2 and all(item["name"] in names for item in hints)


def test_prompt_and_followup_preserve_project_signatures_without_authorizing_calls(tmp_path, monkeypatch):
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade
    from tech_connector.services.prompt.capability_discovery import lookup
    from tech_connector.services.prompt.dcc_planner_evidence import _project_dcc_candidates
    from tech_connector.services.unreal.reflection_indexer import persist_reflection_payload

    monkeypatch.setenv("TECH_CONNECTOR_INTELLIGENCE_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    native = "unreal.LocalStage.sample_track"
    signature = "sample_track(self, frame: int) -> float"
    persist_reflection_payload({"items": [
        {"qualified_name": native, "signature": signature, "kind": "method"},
    ]}, str(tmp_path))
    host = HostMcpFacade("unreal", bridge=object())
    wrapper = "unreal_tools.animation.add_anim_notify"
    request = f"Compare {native} with {wrapper} and unreal.LocalStage.missing"
    resolution = host.resolve_api_request(request, progressive=True, limit_per_stage=1)
    follow_up, finding = lookup("unreal", native, request,
                                fallback=lambda _, text, **kw: host.resolve_api_request(text, **kw))
    assert not finding
    for value in (resolution, follow_up):
        row = {"kind": "dcc_api_resolution", "value": value, "source": "planner_api_discovery"}
        projected = _project_dcc_candidates([row], request, focus_properties=False,
                                             project_inventory=None, compact_unreal_context=None)[0]["value"]
        refs = {item["name"]: item for item in projected["native_candidates"]}
        assert refs[native]["source"] == "project_reflection"
        assert refs[native]["requires_live_schema"] and refs[native]["signature"] == signature
        assert "unreal.LocalStage.missing" not in refs
        assert any(item["entry_point"] == wrapper and item["signature"] for item in projected["indexed_wrappers"])
        assert all(op["key"] not in (native, wrapper) for op in projected["internal_operations"])
