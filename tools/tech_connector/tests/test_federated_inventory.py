import sqlite3

import pytest

from tech_connector.api import capability_inventory
from tech_connector.services.official_api_reference_service import (
    iter_api_references, official_api_index_status, search_official_api_references,
)


@pytest.mark.parametrize("host,member", [
    ("blender", "bpy.types.Object.select_set"), ("unreal", "unreal.Actor.get_actor_location"),
    ("maya", "maya.api.OpenMaya.MFnMesh.getPoints"), ("unity", "Transform.Translate"),
    ("gimp", "Gimp.Image.get_width"), ("3dsmax", "INode::GetNodeTM"),
    ("motionbuilder", "pyfbsdk.FBModel.SetVector"), ("godot", "Node2D.apply_scale"),
    ("houdini", "hou.Node.createNode"), ("photoshop", "Document.saveAs"),
])
def test_member_evidence_not_execution_authority(host, member):
    results = search_official_api_references(member, host=host, limit=1)["results"]
    assert results[0]["name"] == member
    assert results[0]["execution"]["call"] == ""
    assert results[0]["requires_live_schema"]
    assert not search_official_api_references(member + "UnavailableProbe", host=host)["total"]


def test_inspection_candidates_only_on_exact_current_callable():
    row, = capability_inventory(host="houdini", layers="wrappers", exact=True,
                                query="houdini_tools.operations.scene_select")["rows"]
    assert row["same_callable"] == ["scene.select"]
    assert row["registered_candidates"][0]["inspection_candidates"] == ["scene.inspect_selection"]
    assert row["registered_candidates"][0]["requires_contract_validation"]
    listing = {"server":"h","ok":True,"tools":[{"name":row["name"],"inputSchema":{"type":"object"}}]}
    external, = capability_inventory(layers="mcp", mcp_listings={"h":listing})["rows"]
    assert not external["registered_candidates"]
    assert external["recovery"] == "requires_explicit_evidence"


def test_all_references_traversable():
    from collections import Counter
    counts = Counter(item["host"] for item in iter_api_references())
    assert counts == {h: row["reference_count"] for h, row in official_api_index_status()["hosts"].items()}
    assert sum(counts.values()) == 244642


def test_explicit_members_survive_fuzzy_budget():
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request
    methods = ["unreal.Actor.get_actor_location", "unreal.Actor.get_actor_rotation"]
    result = resolve_universal_api_request("unreal", "Inspect " + " and ".join(methods),
                                           limit_per_stage=1, progressive=True)
    assert {name for stage in result["stages"] for name in stage.get("explicit_references", [])} == set(methods)
    assert all(stage["requires_live_schema"] for stage in result["stages"] if stage.get("explicit_references"))


def test_project_changes_and_pagination(tmp_path):
    from tech_connector.models.constants import project_index_db_path
    database = project_index_db_path(tmp_path)
    database.parent.mkdir(parents=True)
    file = tmp_path / "tools.py"
    file.write_text("raise AssertionError('never import')", encoding="utf8")
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE files(id,path,module,size,mtime);
            CREATE TABLE symbols(file_id,qualname,signature,kind,start_line,id);
            INSERT INTO symbols VALUES(1,'A.go','go(self)','method',1,1),(1,'B.go','go(self)','method',9,2);
        """)
        db.execute("INSERT INTO files VALUES(1,?,?,?,?)", (str(file), "tools", file.stat().st_size, file.stat().st_mtime))
    db.close()
    page = capability_inventory(layers="project", project_root=tmp_path, limit=1)
    assert page["next_offset"] == 1 and page["source_states"] == {"project.present": 2}
    file.write_text("changed", encoding="utf8")
    row = capability_inventory(layers="project", project_root=tmp_path, offset=1)["rows"][0]
    assert row["name"] == "tools.B.go" and row["route"] == "refresh_required"


def test_mcp_scope_and_incomplete_listings():
    tool = {"name": "paint", "inputSchema": {"type": "object"}}
    listing = {"server": "one", "ok": True, "tools": [tool]}
    audit = capability_inventory(layers="mcp", mcp_listings={
        "one": listing, "two": listing, "three": dict(listing, server="three", nextCursor="more"),
        "four": dict(listing, server="four", tools=[tool, tool])})
    assert audit["matched_records"] == 1 and audit["rows"][0]["host"] == "mcp:one"
    assert set(audit["issues"]) == {"mcp:two", "mcp:three", "mcp:four"}
    assert not audit["execution_authority"] and not audit["live_verified"]


def test_stale_symbols_not_trusted(tmp_path):
    from tech_connector.services.capability_platform import CapabilityPlatform
    from tech_connector.services.capability_platform.spec import CapabilitySpec
    platform = CapabilityPlatform(tmp_path / ".tech_connector" / "capability-platform")
    source = tmp_path / "operators.py"
    platform.registry.upsert(CapabilitySpec(id="example.paint", name="paint",
        category="indexed_symbol", entrypoint=str(source), description="paint"))
    assert not platform.discovery.suggest("paint")
    source.write_text("def paint(): pass", encoding="utf8")
    suggestion, = platform.discovery.suggest("paint")
    assert suggestion.trust == "review_required" and suggestion.requires_approval

