from __future__ import annotations

import json

from tech_connector.services.host_mcp_facade_service import HostMcpFacade
from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request


def test_assembly_hints_require_declared_nested_parts_and_only_link_real_peers():
    from tech_connector.services.universal_dcc_api_service import _assembly_authors, _linked_contracts

    owner = {"key": "layout.compose", "mutates_project": True, "invocation_contract": {
        "assembly": {"authoring_subjects": ["floor plan"], "part_subjects": ["reading nook"],
                     "related_operations": ["layout.attach", "layout.inspect", "missing", "script.run"]}}}
    catalog = [owner, {"key": "layout.attach", "mutates_project": True},
               {"key": "layout.inspect", "mutates_project": False},
               {"key": "script.run", "mutates_project": True},
               {"key": "text.save", "mutates_project": True, "description": "A reading nook or floor plan."}]
    for request in ("Construct a floor plan with a balcony and an atrium.",
                    "Make a bookshop containing wood shelves and a reading nook."):
        owners = _assembly_authors(request, catalog)
        assert owners == ["layout.compose"]
        assert set(_linked_contracts(catalog, [], owners, (), assemblies=owners)) == {"layout.attach", "layout.inspect"}
    assert not _linked_contracts(catalog, [], [owner["key"]], ())
    for request in ("Make a floor plan.", "Add a reading nook to the selected layout.",
                    "Build a display with the existing reading nook.", "Make a page without a reading nook.",
                    "Build a sign with a field named ReadingNook.", "Create a facade from a room with a reading nook.",
                    "Make a page and inspect the gallery with a reading nook.",
                    "Inspect a floor plan with a balcony and an atrium.",
                    "Do not build a cafe with a reading nook.", 'Create a sign with the text "reading nook".'):
        assert not _assembly_authors(request, catalog), request


def test_nested_part_authoring_reaches_the_compact_model_as_options():
    from tech_connector.services.dcc_compact_planning_service import build_compact_plan_codec
    from tech_connector.services.prompt.prompt_execution_context_service import (
        _compact_dcc_candidates, _dcc_planning_response_schema, _required_named_creations,
    )
    for request in ("Assemble a reusable actor with a collision box and an audio component.",
                    "Make a weather station containing an instrument and a camera component.",
                    "Build a reusable Blueprint called BP_Signpost with a fixed stand and a rotating dial."):
        resolution = resolve_universal_api_request("unreal", request, progressive=True, limit_per_stage=1)
        assert all(not stage["outcome_coverage_verified"] for stage in resolution["stages"])
        candidates = [{"kind": "dcc_api_resolution", "source": "offline_dcc_api_resolver", "value": resolution}]
        assert not _required_named_creations(candidates)
        packet = {"raw_prompt": request, "semantic_hypothesis": {"host": "unreal", "mutation_requested": True},
                  "context_candidates": _compact_dcc_candidates(candidates, request)}
        codec = build_compact_plan_codec(packet, _dcc_planning_response_schema(packet), prefer_guarded=True)
        tools = {t["operation"] for t in codec.packet["tools"]}
        assert {"blueprint.create_from_template", "blueprint.add_component", "blueprint.development_context"} <= tools
        assert not codec.required_calls


def test_resolver_uses_progressive_disclosure_for_complex_blender_request():
    result = resolve_universal_api_request(
        "blender",
        "create a mesh; then add an armature modifier; then parent it to the rig",
        limit_per_stage=5,
    )

    assert result["ok"] is True
    assert len(result["stages"]) == 3
    assert result["coverage"]["official_reference_count"] > 3000
    assert result["coverage"]["public_api_strategy"] == "progressive_disclosure"
    assert result["execution_contract"]["retain_native_objects_inside_host"] is True


def test_resolver_reuses_internal_stage_without_selecting_unrelated_api_for_the_gap():
    result = resolve_universal_api_request(
        "blender", "create a procedural wall; then add damage physics"
    )

    assert result["stages"][0]["candidate"] == "modeling.create_procedural_wall"
    assert result["stages"][1]["candidate"] == ""
    assert result["stages"][1]["requires_live_schema"] is True
    assert result["stages"][1]["outcome_contract"]["requested_outcome"] == "add damage physics"


def test_resolver_preserves_newline_stage_boundaries():
    result = resolve_universal_api_request("blender", "create a mesh\nadd an armature modifier")

    assert len(result["stages"]) == 2


def test_native_catalog_and_schema_are_cached_per_session():
    class Bridge:
        def __init__(self):
            self.calls = 0

        def find_ports(self):
            return []

        def execute(self, code, timeout=0):
            self.calls += 1
            if "native_api_schema.v1" in code:
                return True, json.dumps({
                    "schema": "tech_connector.native_api_schema.v1",
                    "path": "maya.cmds.polyCube",
                    "name": "polyCube",
                    "kind": "callable",
                    "callable": True,
                    "signature": "(*args, **kwargs)",
                    "documentation": "Create a cube.",
                })
            return True, json.dumps({
                "schema": "tech_connector.native_api_catalog.v1",
                "namespace": "maya.cmds",
                "total": 1,
                "members": [{"name": "polyCube", "path": "maya.cmds.polyCube", "kind": "callable"}],
            })

    bridge = Bridge()
    facade = HostMcpFacade("maya", bridge=bridge, environment={})
    facade.native_api_catalog("maya.cmds", "cube")
    facade.native_api_catalog("maya.cmds", "poly")
    facade.native_api_schema("maya.cmds.polyCube")
    facade.native_api_schema("maya.cmds.polyCube")

    assert bridge.calls == 2


def test_structured_transaction_validates_references_before_execution():
    facade = HostMcpFacade("blender", bridge=object(), environment={})

    invalid = facade.run_native_transaction([
        {"id": "modifier", "action": "call_method", "target_ref": "missing", "member": "new"},
    ], approved=True)

    assert invalid["ok"] is False
    assert "unavailable earlier result" in invalid["error"]

    self_reference = facade.run_native_transaction([
        {"id": "modifier", "action": "get", "target_ref": "modifier", "member": "name"},
    ], approved=True)

    assert self_reference["ok"] is False
    assert "unavailable earlier result" in self_reference["error"]


def test_structured_transaction_retains_objects_in_one_host_script():
    class Bridge:
        def __init__(self):
            self.source = ""

        def find_ports(self):
            return []

        def execute_python(self, source, timeout=0):
            self.source = source
            return {"ok": True, "result": {"schema": "tech_connector.native_api_transaction_receipt.v1", "ok": True, "status": "executed_unverified", "steps": []}}

    bridge = Bridge()
    facade = HostMcpFacade(
        "blender",
        bridge=bridge,
        environment={
            "TECH_CONNECTOR_MCP_ALLOW_MUTATION": "1",
            "TECH_CONNECTOR_MCP_ALLOW_RAW_EXECUTION": "1",
        },
    )
    result = facade.run_native_transaction([
        {"id": "cube", "action": "call", "path": "bpy.data.objects.new", "args": ["Cube", None]},
        {"id": "name", "action": "get", "target_ref": "cube", "member": "name"},
        {"action": "set", "target_ref": "cube", "member": "name", "value": "Hero"},
    ], approved=True)

    assert result["ok"] is True
    assert result["operation"] == "native_api.transaction"
    assert result["step_count"] == 3
    assert "_tc_refs" in bridge.source
    assert "call_method" in bridge.source


def test_compact_gateway_returns_executable_next_call():
    facade = HostMcpFacade("maya", bridge=object(), environment={})

    search = facade.api_gateway("search", request="list the selected scene objects")
    described = facade.api_gateway("describe", tool="scene.ls")

    assert search["ok"] is True
    assert search.get("next_call", {}).get("operation") == "describe"
    assert described["ok"] is True
    assert described["kind"] == "typed_operation"
    assert described["next_call"]["operation"] == "execute"


def test_non_python_structured_adapter_is_reported_without_false_reflection_claim():
    result = resolve_universal_api_request("photoshop", "apply a camera raw filter")

    assert result["coverage"]["live_native_roots"] == []
    assert result["coverage"]["structured_transaction_available"] is True
    assert result["coverage"]["structured_api_adapter"]["kind"] == "action_manager_batch_play"
    assert result["limitations"] == []


def test_photoshop_descriptors_execute_as_one_approved_modal_transaction():
    class Bridge:
        def __init__(self):
            self.command = ""
            self.params = {}

        def find_ports(self):
            return []

        def execute_command(self, command, params):
            self.command = command
            self.params = params
            return True, '[{"_obj":"make"},{"_obj":"set"}]'

    bridge = Bridge()
    facade = HostMcpFacade(
        "photoshop",
        bridge=bridge,
        environment={"TECH_CONNECTOR_MCP_ALLOW_MUTATION": "1"},
    )
    result = facade.run_native_transaction([
        {"action": "batch_play", "descriptor": {"_obj": "make"}},
        {"action": "batch_play", "descriptor": {"_obj": "set"}},
    ], approved=True)

    assert result["ok"] is True
    assert result["step_count"] == 2
    assert bridge.command == "batch_play"
    assert [row["_obj"] for row in bridge.params["descriptors"]] == ["make", "set"]
