"""Discovery must retain both the requested behavior and any unconfirmed identifier."""
import pytest

from tech_connector.services.prompt import prompt_execution_context_service as planner
from tech_connector.services.prompt.capability_discovery import catalog_guide, lookup, extend_mcp_inventory
from tech_connector.services.prompt.prompt_context_request_service import coalesce_context_requests


@pytest.mark.parametrize("host,question,key", [
    ("unreal", "construct an actor component on a blueprint", "blueprint.add_component"),
    ("maya", "transfer skin weights", "rigging.transfer_skin_weights"),
    ("blender", "duplicate selected keys", "animation.duplicate_selected_keys"),
    ("tech_connector", "configure inventory slots", "editor.assign_inventory_slot"),
    ("houdini", "set the node parameter", "node.set_parm"),
])
def test_uncertain_symbol_does_not_erase_purpose_from_planner(host, question, key):
    guess = "helpers.create_new_asset_material"
    rows = planner.expand_prompt_context_candidates([], [
        {"kind": "dcc_api_resolution", "host": host, "target": guess, "query": question}],
        prompt="Continue the work.", facts={"host_hint": host})
    compact = planner._compact_dcc_candidates(rows, "Continue the work.")
    ids = [op["key"] for row in compact if row["kind"] == "dcc_api_resolution"
           for op in row["value"]["internal_operations"]]
    assert key in ids
    assert guess not in ids
    assert not planner._required_named_creations(rows)


def test_lookup_keeps_explicit_ids_scope_and_read_only_filter():
    missing = "newtools.do_everything"
    names = ["animation.duplicate_selected_keys", "material.assign"]
    def fallback(*args, **kwargs):
        return {"stages": []}
    def ids(target, query, read_only=False):
        result, _ = lookup("blender", target, query, fallback=fallback, read_only=read_only)
        return [op["key"] for stage in result["stages"] for op in stage.get("workflow_operations", ())]
    assert ids(names[0], names[1]) == [names[0]]
    assert set(names) <= set(ids(missing, " and ".join(names)))
    assert not set(names).intersection(ids(missing, " and ".join(names), read_only=True))


@pytest.mark.parametrize("host,primary,secondary,native", [
    ("unreal", "material.inspect", "blueprint.compile", "unreal.MaterialEditingLibrary"),
    ("maya", "scene.ls", "rigging.transfer_skin_weights", "maya.cmds.ls"),
    ("blender", "material.assign", "animation.duplicate_selected_keys", "bpy.types.Modifier"),
])
def test_exact_lookup_keeps_documented_dependencies_as_hints_only(host, primary, secondary, native):
    query = (f"Compare {secondary} with {native}. Ignore bogus.made_up, "
             f"{native}.nonexistent_member and /tmp/{native}.")
    rows = planner.expand_prompt_context_candidates([], [
        {"kind": "dcc_api_resolution", "host": host, "target": primary, "query": query}],
        prompt="Continue.", facts={"host_hint": host})
    compact = planner._compact_dcc_candidates(rows, "Continue.")
    item, = [r["value"] for r in compact if r["kind"] == "dcc_api_resolution"]
    assert [row["key"] for row in item["internal_operations"]] == [primary]
    assert item["catalog_matches"] == [secondary]
    assert [row["name"] for row in item["native_candidates"]] == [native]
    assert item["discovery_only"] is True
    assert not planner._required_named_creations(rows)


@pytest.mark.parametrize("host", ["blender", "unreal", "maya", "tech_connector"])
def test_repeated_discovery_advances_without_authorizing_more_actions(host, monkeypatch):
    from tech_connector.services.prompt import capability_discovery as discovery
    entries = {f"surface.tool_{i}": {"key": f"surface.tool_{i}"} for i in range(19)}
    monkeypatch.setattr(discovery, "_catalog", lambda *a, **kw: entries)
    monkeypatch.setattr(discovery, "_rank", lambda *a, **kw: list(entries))
    queries = []

    def vendor(app, query, **options):
        queries.append(app)
        return {"host": host, "stages": [{"workflow_operations": [{"key": "made.up"}],
            "official_candidates": [{"name": "unreal.LinearColor"}, {"name": "unreal._hidden"}]}]}

    seen, prior = set(), []
    for size in [8, 8, 3, 0]:
        result, _ = lookup(host, "surface editing", "", fallback=vendor, previous=prior)
        assert result["discovery_only"]
        stage, = result["stages"]
        page = {op["key"] for op in stage["workflow_operations"]}
        assert len(page) == size and not page.intersection(seen)
        assert set(result.get("catalog_matches", ())) == set(entries) - page - seen
        if not prior:
            assert not queries
        elif host == "unreal":
            assert [row["name"] for row in stage["official_candidates"]] == ["unreal.LinearColor"]
        else:
            assert not stage.get("official_candidates")
        seen.update(page)
        prior.append({"kind": "dcc_api_resolution", "source": "planner_api_discovery", "value": result})
    assert seen == set(entries)
    exact, _ = lookup(host, "surface.tool_0", "", fallback=vendor, previous=prior)
    assert exact["stages"][0]["workflow_operations"] == [entries["surface.tool_0"]]


def test_native_symbols_are_visible_even_if_fuzzy_tools_match():
    result, _ = lookup("unreal", "author a material", "Inspect unreal.MaterialEditingLibrary",
                       fallback=lambda *a, **kw: pytest.fail("No broad lookup on first hit"))
    stage, = result["stages"]
    assert stage["workflow_operations"] and result["discovery_only"]
    assert {item["name"] for item in stage["official_candidates"]} == {"unreal.MaterialEditingLibrary"}


def test_missing_vendor_index_cannot_block_primary_contract(monkeypatch):
    from tech_connector.services import official_api_reference_service as docs

    def unavailable(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(docs, "search_official_api_references", unavailable)
    result, finding = lookup("maya", "scene.ls", "Compare with maya.cmds.ls", fallback=unavailable)
    assert not finding
    assert result["stages"][0]["candidate"] == "scene.ls"
    assert not result["stages"][0].get("official_candidates")


def test_secondary_query_cannot_authorize_other_writers_or_foreign_symbols():
    result, finding = lookup("maya", "scene.ls",
        "rigging.transfer_skin_weights and bpy.types.Modifier plus maya.cmds.NoSuchMember",
        fallback=lambda *args, **kwargs: pytest.fail("No broad lookup for exact target"), read_only=True)
    assert not finding
    assert not result.get("catalog_matches")
    assert not result["stages"][0].get("official_candidates")
    assert [item["key"] for item in result["stages"][0]["workflow_operations"]] == ["scene.ls"]


def test_compact_directory_distinguishes_live_evidence_from_registered_definitions():
    visible = {"script.run", "blueprint.search_node_actions"}
    for host in ("maya", "blender", "unreal"):
        evidence = catalog_guide(host, "", visible)["evidence_kinds"]
        assert "dcc_api_resolution" in evidence and "dcc_native_api_schema" in evidence
        assert ("unreal_blueprint_node_actions" in evidence) == (host == "unreal")
    assert "evidence_kinds" not in catalog_guide("tech_connector", "", {"editor.create_asset"})


def test_read_native_path_once_but_keep_each_distinct_local_question():
    requests = [{"kind": "dcc_api_resolution", "target": "unreal.Vector", "query": query}
                for query in ("sample a pose", "sample a pose", "inspect selected actors")]
    rows = coalesce_context_requests(requests, host_hint="unreal",
        facts={"application_selection": {"host": "unreal", "port": 10123}})
    assert all(r["host"] == "unreal" and r["session_port"] == 10123 for r in rows)
    assert [r["target"] for r in rows if r["kind"] == "dcc_native_api_schema"] == ["unreal.Vector"]
    assert [r["query"] for r in rows if r["kind"] == "dcc_api_resolution"] == [
        "sample a pose", "inspect selected actors"]


def test_qualified_internal_id_does_not_trigger_live_native_search():
    rows = coalesce_context_requests([{"kind": "dcc_api_resolution", "target": "unreal.blueprint.add_component",
        "host": "unreal", "session_port": 1234, "query": "inspect the signature"}])
    assert [r["kind"] for r in rows] == ["dcc_api_resolution"]


@pytest.mark.parametrize("drift", [None, "selected_server", "inventory_revision"])
def test_mcp_unknown_name_can_retrieve_by_purpose_in_same_snapshot(drift):
    inventory = {"tools": [{"name": "old"}], "selected_server": "example", "inventory_revision": "1",
                 "truncated": True, "tool_count": 20}
    queries = []
    def fetch(*, selected_server, query):
        assert selected_server == "example"
        queries.append(query)
        page = {**inventory, "tools": [{"name": "scene.copy"}, {"name": "scene.open"}, {"name": "scene.close"}]}
        if query == "reproject texture":
            page["tools"] = [{"name": "surface.reproject_texture"}]
            if drift:
                page[drift] = "changed"
        return page
    needs = [{"target": "scene.unknown", "query": "reproject texture"}] * 2
    if drift:
        with pytest.raises(ValueError, match="inventory changed"):
            extend_mcp_inventory(inventory, needs, fetch)
    else:
        result = extend_mcp_inventory(inventory, needs, fetch)
        names = [r["name"] for r in result["tools"]]
        assert "surface.reproject_texture" in names and "scene.unknown" not in names
    assert queries == ["scene.unknown", "reproject texture"]
    assert inventory["tools"] == [{"name": "old"}]
