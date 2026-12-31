"""Offline preflight across all registered host profiles. No bridge or model calls."""
from __future__ import annotations

import json

import pytest

from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
from tech_connector.services import development_host_tools as tools
from tech_connector.services._result_index import RESULTS


@pytest.mark.parametrize("host", sorted({host for host, _ in RESULTS}))
def test_every_key_is_discoverable_without_an_application(host):
    registry = dcc_operation_registry(host)
    expected = sorted(registry)
    assert expected
    seen = []
    offset = 0
    while offset is not None:
        page = tools.discover(host, "", offset=offset)
        assert page["ok"] and page["live_availability"] == "unknown"
        assert page["total"] == len(expected) and page["offset"] == len(seen)
        for row in page["operations"]:
            name = row["operation"]
            assert row["mutates_project"] is registry[name].mutates_project
            assert not row["context_read_safe"] or not row["requires_approval"]
            assert row["requires_approval"] or not row["mutates_project"]
            seen.append(name)
        offset = page["next_offset"]
        assert offset is None or len(seen) == offset > page["offset"]
    assert seen == expected
    details = tools.describe(host, expected[-1])
    assert details["registered"] and details["ok"]
    assert details["output"]["result_kind"]
    assert details["live_availability"] == "unknown"
    assert json.loads(json.dumps(details, allow_nan=False)) == details
    assert not tools.validate(host, expected[-1], {"invented_keyword": 9})["ok"]


def test_search_prioritizes_exact_keys_and_paginates_ranked_matches():
    host = "the garden"
    operation = "editor.create_effect_system"
    page = tools.discover(host, operation)
    assert page["host"] == "tech_connector"
    assert page["operations"][0]["operation"] == operation
    first = tools.discover(host, "asset")
    second = tools.discover(host, "asset", offset=first["next_offset"])
    assert second["ok"] and first["next_offset"] > 0
    assert first["total"] == second["total"]
    first_page = {r["operation"] for r in first["operations"]}
    assert first_page.isdisjoint(r["operation"] for r in second["operations"])
    assert first == tools.discover(host, "asset")
    assert tools.discover(host, "zzzzzzzzzzzzzzzzzz")["operations"] == []
    assert not tools.describe(host, "no_such_operation_zzzz")["ok"]


@pytest.mark.parametrize("host,query,offset", [
    ("unknown", "", 0), ("garden", {}, 0), ("maya", "", True), ("blender", "", -5),
])
def test_bad_queries_do_not_fall_back_to_another_host(host, query, offset):
    result = tools.discover(host, query, offset=offset)
    assert not result["ok"] and result["errors"]


def test_agent_schemas_match_named_target_validation_and_leave_defaults_untouched():
    name = "modeling.create_primitive"
    details = tools.describe("blender", name)
    assert details["required"] == details["input_schema"]["required"] == ["primitive_type", "name"]
    assert details["defaults"]["scale"] == [1, 1, 1]
    assert details["requires_approval"] and details["mutates_project"]
    assert any(r["registered"] and r["read_only"] for r in details["inspections"])
    details["input_schema"]["required"].clear()
    assert "name" in tools.describe("blender", name)["required"]
    assert not tools.validate("blender", name, {"primitive_type": "torus"})["ok"]
    params = {"primitive_type": "torus", "name": "Ring", "scale": [1, 2.25, 3]}
    assert tools.validate("blender", name, params)["ok"]
    assert set(params) == {"primitive_type", "name", "scale"}
    for bad in ([1, 2], [1, False, 3], [1, "2", 3], [1, float("nan"), 3]):
        assert not tools.validate("blender", name, {**params, "scale": bad})["ok"]


def test_garden_reports_real_defaults_and_archive_requirements():
    row = tools.describe("garden", "editor.convert_engine_asset_batch")
    assert row["defaults"]["folder"] == "Assets/Converted"
    assert row["reviewed_state_options"][0]["reader"] == "garden.creation.v1"
    key = "editor.add_sequence_binding"
    assert tools.describe("garden", key)["input_schema"]["additionalProperties"] is False
    params = {"asset_id": "Scene", "name": "Track"}
    assert tools.validate("garden", key, params)["ok"]
    assert not tools.validate("garden", key, {**params, "invented": True})["ok"]


def test_literal_validation_never_resolves_guesses_or_deferred_inputs():
    valid = {"mesh": "Bridge", "influence": "Span"}
    for wrong in ("not_registered", "inspect_weights", " skin.inspect_weights", None):
        assert not tools.describe("maya", wrong)["ok"]
        assert not tools.validate("maya", wrong, valid)["ok"]
    key = "skin.inspect_weights"
    result = tools.validate("maya", key, valid)
    assert result["ok"] and result["context_read_safe"] and not result["requires_approval"]
    for params in (None, {"mesh": "Bridge"}, {**valid, "mesh": "<guess>"},
                   {**valid, "mesh": {"from_action": "create", "result_path": "mesh"}},
                   {**valid, "components": [{7: 4}]}):
        report = tools.validate("maya", key, params)
        assert report["errors"] and not report["ok"]


def test_manual_and_raw_paths_never_grant_direct_execution():
    operation = "blueprint.set_property"
    row = tools.describe("unreal", operation)
    assert row["execution_mode"] == "user_delegated" and row["requires_approval"]
    call = {"blueprint_path": "/Game/Character", "property_name": "Speed", "value": 1}
    assert not tools.validate("unreal", operation, call)["ok"]
    raw = tools.validate("unreal", "script.run", {"code": "local_value = 1"})
    assert raw["ok"] and raw["requires_raw_execution"] and raw["requires_approval"]
    assert not raw["context_read_safe"]
    assert not tools.validate("unreal", "script.run", {"code": "if ["})["ok"]
    assert not tools.validate("unreal", "rollback.restore_asset_snapshot", {"token": "bad"})["ok"]


def test_binding_and_untyped_fields_remain_visible():
    assert tools.validate("3ds max", "scene.snapshot", {"selected_only": False})["ok"]
    assert not tools.validate("3ds max", "scene.snapshot", {"selected_only": "false"})["ok"]
    row = tools.describe("unity", "assets.import_fbx")
    assert row["wrapper_contract"]["status"] == "transport_bound"
    assert "filepath" not in row["unchecked_parameters"]
    assert row["input_schema"]["properties"]["filepath"]["type"] == "string"
    assert tools.validate("unity", "assets.import_fbx", {"filepath": "mesh.fbx"})["ok"]
    assert not tools.validate("unity", "assets.import_fbx", {"filepath": ["mesh.fbx"]})["ok"]


def test_all_registered_parameters_have_a_constraint_or_identified_runtime_dependency():
    from tech_connector.services.host_parameter_types import _PARAMETERS

    wrappers = set()
    for host in sorted({name for name, _ in RESULTS}):
        for name, operation in dcc_operation_registry(host).items():
            wrappers.add(operation.function)
            schema, _ = tools.executable_argument_contract(host, operation)
            for field, rule in schema.get("properties", {}).items():
                status = rule.get("x-tc-validation")
                if status:
                    assert status in {"requires_context", "native_object_required"}
                    assert rule["x-tc-constraint-source"]
                else:
                    assert rule.keys() - {"default", "title", "description", "examples"}, (host, name, field)
    assert not _PARAMETERS.keys() - wrappers


def test_reviewed_constraints_never_replace_unions_or_reach_unrelated_wrappers():
    from types import SimpleNamespace
    from tech_connector.services.host_parameter_types import complete_argument_schema

    operation = SimpleNamespace(function="unity.command.assets.import_fbx", optional={})
    original = {"properties": {"filepath": {"anyOf": [{"type": "integer"}, {"type": "null"}]}}}
    assert complete_argument_schema(operation, original) == original
    empty = {"properties": {"filepath": {}, "other": {}}}
    assert complete_argument_schema(SimpleNamespace(function="other.import_fbx"), empty) == empty
    first = complete_argument_schema(operation, empty)
    first["properties"]["filepath"]["type"] = "number"
    assert not empty["properties"]["filepath"]
    second = complete_argument_schema(operation, empty)
    assert second["properties"]["filepath"]["type"] == "string"
    assert second["properties"]["other"] == {}
    assert complete_argument_schema(operation, second) == second


@pytest.mark.parametrize("host,operation,base,field,accepted,rejected", [
    ("maya", "scene.move", {"translation": [1, 2, 3]}, "objects", ["Mesh", ["A", "B"]], [3, ["A", 1]]),
    ("maya", "material.set_color", {"material_name": "Eyes"}, "color",
     ["Grey", [0, 0.5, 1]], [None, "bogus", [0, False, 1]]),
    ("maya", "material.inspect_shader", {"material_name": "Eyes"}, "color", [None, "Blue"], [[0, 1]]),
    ("godot", "scene.set_transform", {"node_path": "Root"}, "position", [None, [0, 1, 2]], [0, [0, 1]]),
    ("houdini", "node.set_parm", {"node_path": "/obj/geo", "parm_name": "height"}, "value",
     [True, "text", 2.2], [[], {}, "$F4"]),
    ("blender", "animation.inspect_cache_phases", {"cache_start": 1, "period": 24, "scene_start": 1},
     "phases", [{"Crowd": -2}], [{}, {"Crowd": True}, {"Crowd": 1000001}]),
    ("unreal", "sequencer.create_float_track", {"sequence_path": "/Game/Test", "track_name": "Scale", "save": True},
     "keys", [[[1, 2.0], {"frame": 3, "value": 4}]], [[], [[-1, 2]], [[1, "bad"]]]),
])
def test_literal_types_preflight_the_declared_wire_format(host, operation, base, field, accepted, rejected):
    for value in accepted:
        result = tools.validate(host, operation, {**base, field: value})
        assert result["ok"], result["errors"]
    for value in rejected:
        result = tools.validate(host, operation, {**base, field: value})
        assert not result["ok"] and any(field in error for error in result["errors"])


def test_editor_property_values_remain_dynamic_and_report_their_dependency():
    name = "editor.set_control_rig_default"
    details = tools.describe("garden", name)
    assert details["unchecked_parameters"] == ["value"]
    assert details["parameter_limits"]["value"]["validation"] == "requires_context"
    for value in (1, [0, 1, 2], {"x": 1}, False):
        result = tools.validate("garden", name, {"asset_id": "Asset", "control_id": "Arm", "value": value})
        assert result["ok"] and result["unchecked_parameters"] == ["value"]
        assert result["parameter_limits"] == details["parameter_limits"]
        assert result["status"] == "needs_observation"
        assert not result["arguments_fully_checked"]


def test_native_objects_cannot_be_impersonated_by_json_or_deferred_values():
    name = "editor.sample_ocean_surface"
    details = tools.describe("garden", name)
    assert details["parameter_limits"]["ocean"]["validation"] == "native_object_required"
    for value in ("Handle", {"sample": "method"}, {"from_action": "make", "result_path": "ocean"}):
        params = {"ocean": value, "x": 0, "z": 0}
        assert not tools.validate("garden", name, params)["ok"]
        errors = tools.validate_dcc_operation_arguments("tech_connector", name, params)
        assert any("native" in error for error in errors)

    optional = "editor.create_procedural_graph"
    base = {"name": "Bridge", "folder": "Assets/Procedural"}
    assert tools.validate("garden", optional, base)["ok"]
    assert tools.validate("garden", optional, {**base, "graph": None})["ok"]
    assert not tools.validate("garden", optional, {**base, "graph": {}})["ok"]
