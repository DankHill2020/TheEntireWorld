"""Asset contracts run without a Blender installation or model worker."""

import copy
from collections import Counter
from types import SimpleNamespace

import pytest

from blender_tools.asset_assembly import _unit_mesh, validate_asset
from tech_connector.game_engine.integration.dcc_operation_service import (
    registered_dcc_operation,
    validate_dcc_operation_arguments,
)
from tech_connector.services.action_execution_engine import ActionExecutionEngine
from tech_connector.services.execution_contracts import describe_operation_contract
from tech_connector.services.host_mcp_facade_service import HostMcpFacade
from tech_connector.services.prompt.dcc_call_preparation import registered_outcome_checks
from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request


@pytest.fixture
def asset():
    return {
        "name": "Track",
        "materials": [{"name": "Steel", "color": [0.7, 0.5, 0.25], "metallic": 0.8,
                       "roughness": 0.3, "bump": 0.2}],
        "parts": [{"name": "Pin", "shape": "cylinder", "size": [0.4, 0.4, 1.2],
                   "location": [0, 0, 1], "rotation": [90, 0, 0], "material": "Steel",
                   "bevel": 0.03, "count": 5, "step": [1, 0, 0]}],
    }


def test_discover_assembly_and_registered_inspection(asset):
    request = "Build a mechanical prop with multiple mesh parts, bevels and PBR materials in Blender."
    stages = resolve_universal_api_request("blender", request, limit_per_stage=3)["stages"]
    assert any(tool["key"] == "modeling.build_asset" for stage in stages for tool in stage["typed_candidates"])
    assert not validate_dcc_operation_arguments("blender", "modeling.build_asset", asset)
    for op in ("modeling.build_asset", "modeling.inspect_asset"):
        info = describe_operation_contract("blender", op)
        assert info["wrapper_contract"]["status"] == "keyword_compatible"
        assert {"materials", "parts", "has_geometry"} <= set(info["output"]["result_fields"])


@pytest.mark.parametrize("field,value", [
    ("size", [1, -1, 1]), ("location", [1, 2]), ("count", True),
    ("material", "missing"), ("bevel", 0.2), ("step", [0, 0, 0]),
    ("rotation", [999, 0, 0]), ("shape", "not-a-mesh"), ("unknown", "key"),
])
def test_planning_and_host_both_reject_invalid_parts(asset, field, value):
    asset["parts"][0][field] = value
    assert validate_dcc_operation_arguments("blender", "modeling.build_asset", asset)
    with pytest.raises(ValueError):
        validate_asset(**asset)


@pytest.mark.parametrize("shape", ["box", "sphere", "torus", "cylinder", "cone"])
def test_meshes_have_unit_extents_and_closed_edges(shape):
    vertices, faces = _unit_mesh(shape)
    assert all(min(axis) == pytest.approx(-0.5) and max(axis) == pytest.approx(0.5)
               for axis in zip(*vertices))
    edges = Counter((a, b) for face in faces for a, b in zip(face, (*face[1:], face[0])))
    assert all(a != b and n == 1 and edges[b, a] == 1 for (a, b), n in edges.items())


def test_independent_checks_resolve_every_record_and_preserve_semantic_types(asset):
    inspection = registered_dcc_operation("blender", "modeling.build_asset").inspection
    checks = registered_outcome_checks(inspection, asset)
    measured = dict(copy.deepcopy(asset), part_count=1, material_count=1, has_geometry=True)

    def verify():
        rows = ActionExecutionEngine._validate_expected_outcomes(
            {"type": "query_dcc"}, {"result": measured}, SimpleNamespace(expected_outcomes=checks))
        return {row["expected"]["path"] for row in rows if not row["passed"]}

    measured["materials"][0]["roughness"] += 1e-7
    assert not verify()
    measured["part_count"] = 2
    measured["materials"][0]["bump"] = 0
    measured["parts"][0]["location"][2] = True
    measured["parts"][0]["material"] = "Copper"
    del measured["parts"][0]["step"]
    assert verify() == {"result.part_count", "result.materials.0.bump", "result.parts.0.location",
                        "result.parts.0.material", "result.parts.0.step"}


def test_private_selection_never_depends_on_published_sessions():
    bridge = SimpleNamespace(session_info=lambda port: {"ok": port == 55123, "port": port},
                             find_ports=lambda: pytest.fail("selection must only query the requested port"))
    facade = HostMcpFacade("blender", bridge=bridge)
    assert facade.select_session(55123)["ok"]
    assert not facade.select_session(55124)["ok"]
    assert facade.selected_port == 55124


@pytest.mark.parametrize("request_text", [
    "In Blender, model a vintage camera with a glowing meter, three brass bars and two black dials.",
    "Make a desk lamp in Blender with a brass base and a smooth shade.",
    "Build a vending machine with PBR materials and beveled parts in Blender.",
])
def test_freeform_request_exposes_the_nested_authoring_schema(request_text):
    from tech_connector.services.dcc_compact_planning_service import build_compact_plan_codec
    from tech_connector.services.prompt.prompt_execution_context_service import (
        _compact_dcc_candidates, _dcc_planning_response_schema,
    )

    candidates = [{"kind": "dcc_api_resolution", "source": "offline_dcc_api_resolver",
                   "value": resolve_universal_api_request("blender", request_text, limit_per_stage=3, progressive=True)}]
    packet = {"raw_prompt": request_text, "context_candidates": _compact_dcc_candidates(candidates, request_text),
              "semantic_hypothesis": {"primary_route": "dcc_execute", "mutation_requested": True,
                                      "host": "blender", "live_host_execution_requested": True}}
    codec = build_compact_plan_codec(packet, _dcc_planning_response_schema(packet),
                                     prefer_guarded=True, prefer_composition=True)
    assert codec.registered_focused
    from tech_connector.services.dcc_compact_planning_service import registered_authoring_request
    system, visible = registered_authoring_request(codec)
    assert ("count for repeated pieces" in system) == ("requested_groups" not in visible)
    tools = {tool["operation"]: tool for tool in codec.packet["tools"]}
    fields = tools["modeling.build_asset"]["argument_contract"]
    assert {"on", "face", "span"} <= fields["details"]["items"]["properties"].keys()
    assert {"bump", "emission", "roughness"} <= fields["body_finish"]["properties"].keys()
    assert codec.expand({"calls": [], "more_tools": True}) == {"_request_full_tools": True}
    finish = dict(srgb_hex="#00ffff", metallic=0.5, roughness=0.3, bump=0.01, emission=0, rounding=0.1)
    design = dict(name="Enclosure", body_size=[2, 0.5, 1], body_finish=finish, details=[
        dict(name="Bars", shape="box", on="Panel", face="front", horizontal="center", vertical="center",
             span=[0.8, 0.6], depth=0.01, count=3, pattern="column", finish=finish),
        dict(name="Panel", shape="box", on="Body", face="front", horizontal="left", vertical="center",
             span=[0.4, 0.8], depth=0.1, count=1, pattern="row", finish=dict(finish, emission=2))])
    if "dials" in fields:
        design["bars"] = design["details"].pop(0)
        del design["bars"]["count"], design["bars"]["name"]
        del design["details"][0]["count"], design["details"][0]["pattern"]
        design["dials"] = dict(shape="cylinder", on="Body", face="right", horizontal="center",
                               vertical="center", span=[0.7, 0.3], depth=0.08, pattern="row", finish=finish)
    response = {"calls": [{"op": tools["modeling.build_asset"]["id"], "args": design}]}
    built = codec.expand(response)["function_calls"][0]["arguments"]["params"]
    assert not validate_dcc_operation_arguments("blender", "modeling.build_asset", built)
    body, panel, bars = built["parts"][:3]
    if "dials" in fields:
        assert visible["unnumbered_descriptions"] == ["glowing meter"]
        flat = copy.deepcopy(response)
        flat["calls"][0]["args"]["details"][0]["finish"]["emission"] = 0
        with pytest.raises(ValueError, match="materials.emission"):
            codec.expand(flat)
        assert built["parts"][-1]["count"] == 2
        assert built["parts"][-1]["rotation"] == [90, 0, 90]
        duplicate = copy.deepcopy(response)
        duplicate["calls"][0]["args"]["details"][0]["name"] = "DiAls"
        with pytest.raises(ValueError, match="DiAls already has a counted slot"):
            codec.expand(duplicate)
        omitted = copy.deepcopy(response)
        del omitted["calls"][0]["args"]["dials"]
        with pytest.raises(ValueError, match="omitted"):
            codec.expand(omitted)
    assert bars["location"][0] == panel["location"][0] < body["location"][0]
    assert bars["location"][1] == pytest.approx(-0.355)
    assert bars["step"] == pytest.approx([0, 0, 0.16])
    assert len(built["materials"]) == 2
    assert built["materials"][1]["emission"] == 2
    assert bars["material"] == body["material"]
    design["details"][-1]["on"] = "Bars"
    with pytest.raises(ValueError, match="cycles"):
        codec.expand(response)


@pytest.mark.parametrize("request_text", [
    "Inspect the selected model and tell me what the shader does in Blender.",
    "Create a material with roughness and bump in Blender.",
])
def test_inspection_or_shader_only_does_not_request_an_assembly(request_text):
    stages = resolve_universal_api_request("blender", request_text)["stages"]
    assert all(op["key"] != "modeling.build_asset" for stage in stages for op in stage.get("workflow_operations", []))


def test_confirm_destination_only_from_a_separate_trusted_scene_read():
    from tech_connector.services.prompt.prompt_context_request_service import confirmed_prerequisites

    value = dict(host="blender", ok=True, read_only=True, safe_to_bind=True, allow_missing=True,
                 session_port=4123, missing_targets=["A"], missing_materials=["B"],
                 fingerprints={"object:A": "absent", "material:B": "absent"})
    candidate = {"kind": "dcc_development_context", "source": "live_dcc_development_context", "value": value}
    assert len(confirmed_prerequisites([candidate, candidate])) == 2
    value["fingerprints"].pop("object:A")
    assert len(confirmed_prerequisites([candidate])) == 1
    value["safe_to_bind"] = False
    assert not confirmed_prerequisites([candidate])


def test_quantity_review_separates_member_counts_from_placement_math():
    from tech_connector.services.prompt.quantity_review_service import collection_review
    from tech_connector.services.prompt.review_evidence import collection_evidence_gap

    parts = [{"name": "MountingRivets", "count": 4}, {"name": "Rail1"}, {"name": "Rail2"}]
    call = {"call_id": "w", "action_type": "execute_dcc", "arguments": {
        "host": "blender", "operation": "modeling.build_asset", "params": {"parts": parts}}}
    compact = {"function_calls": [call]}
    requirements = {"c1": "Model an enclosure with four evenly spaced brass rivets and two black rails."}
    rows = collection_review(requirements, compact)
    assert [row["requested"] for row in rows] == [4, 2]
    assert all(not collection_evidence_gap(row, "") for row in rows)
    parts[0]["count"] = 2
    assert collection_evidence_gap(collection_review(requirements, compact)[0], "four rivets")
    for mixed in [" Each rail is 10 centimeters long.", " Use three meters of wire.", " Add two slots."]:
        assert not collection_review({"c1": requirements["c1"] + mixed}, compact)


def test_model_and_scene_failures_remain_distinguishable():
    from tech_connector.services.prompt.prompt_execution_context_service import _scene_read_failure

    probe = {"kind": "dcc_development_context", "value": {"ok": True, "safe_to_bind": True, "objects": []}}
    assert not _scene_read_failure([probe])
    probe["value"].update(ok=False, errors=["No unique match for Clip"])
    assert "No unique match for Clip" in _scene_read_failure([probe])


def test_repeated_create_tolerates_roundoff_but_blocks_conflicting_designs(asset):
    from tech_connector.services.prompt.dcc_call_preparation import _add_inspections_and_remove_safe_duplicates

    proposal = {"action_type": "execute_dcc", "arguments": {
        "host": "blender", "operation": "modeling.build_asset", "params": asset}}
    repeat = copy.deepcopy(proposal)
    repeat["arguments"]["params"]["parts"][0]["bevel"] = 0.030000000000000002
    plan = {"function_calls": [proposal, repeat]}
    resolved = _add_inspections_and_remove_safe_duplicates(plan)
    assert [call["action_type"] for call in resolved["function_calls"]] == ["execute_dcc", "query_dcc"]
    assert resolved["function_calls"][0]["arguments"]["params"] == asset
    repeat["arguments"]["params"]["parts"][0]["bevel"] = 0.031
    assert "Conflicting creation" in _add_inspections_and_remove_safe_duplicates(plan)["planning_failure"]


def test_zero_radiance_cannot_claim_emission(asset):
    asset["materials"][0].update(color=[0, 0, 0], emission=20)
    assert validate_dcc_operation_arguments("blender", "modeling.build_asset", asset)
    with pytest.raises(ValueError, match="emits no light"):
        validate_asset(**asset)


def test_finish_omission_rejected_even_if_an_external_reviewer_would_approve(asset):
    from tech_connector.services.prompt.prompt_plan_verification_service import verify_prompt_plan_alignment

    plan = {"function_calls": [{"call_id": "planned_1", "action_type": "execute_dcc", "arguments": {
        "host": "blender", "operation": "modeling.build_asset", "params": asset}}]}
    query = lambda *_: pytest.fail("No semantic review needed to detect a missing shader input")
    result = verify_prompt_plan_alignment("Model an emissive fixture with beveled edges.", plan,
                                          model_query=query, fallback_model_query=query)
    assert not result["matches_request"]
    assert len(result["missing"]) == 1
    assert "materials.emission" in result["missing"][0]["reason"]


@pytest.mark.parametrize("face,axis,sign", [
    ("front", 1, -1), ("back", 1, 1), ("top", 2, 1), ("bottom", 2, -1),
    ("left", 0, -1), ("right", 0, 1),
])
def test_mount_is_flush_with_requested_face(face, axis, sign):
    from blender_tools.asset_assembly import compile_surface_layout

    finish = dict(srgb_hex="#808080", metallic=0, roughness=0.5, bump=0, emission=0, rounding=0)
    detail = dict(name="Rivet", shape="cylinder", on="Body", face=face, horizontal="center",
                  vertical="center", span=[0.1, 0.1], depth=0.1, count=1, pattern="row", finish=finish)
    result = compile_surface_layout("Slab", [2, 4, 6], finish, [detail])
    body, rivet = result["parts"]
    offset = rivet["location"][axis] - body["location"][axis]
    assert offset == pytest.approx(sign * (body["size"][axis] + 0.1) / 2)
    assert result["materials"][0]["color"][0] == pytest.approx(0.2158605)
