"""Offline catalog and dispatch checks for otherwise unannotated host wrappers."""
import pytest

from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
from tech_connector.services.dcc_argument_schema_service import operation_argument_schema
from tech_connector.services.unreal.unreal_operation_service import (
    UNREAL_OPERATIONS, UnrealOperation, operation_catalog, unreal_operation_payload,
)
from unreal_tools.domain_assets import DOMAIN_ASSET_TYPES


def validate(key, **params):
    return validate_dcc_operation_arguments("unreal", key, params)


@pytest.mark.parametrize("key,path", [
    ("domain_asset.inspect", "asset_path"),
    ("sound_cue.inspect", "asset_path"),
    ("navigation.open_content_browser", "folder_path"),
    ("pcg.inspect_graph", "graph_path"),
    ("skeletal.inspect_bones", "skeletal_mesh_path"),
])
def test_advertised_path_matches_validator_and_dispatch(key, path):
    schema = operation_catalog(operation_key=key)[0]["input_schema"]
    assert schema["properties"][path]["type"] == "string"
    for invalid in ({"path": "/Game/Examples/Scene", "type": "Example"}, ["/Game/Other"], 2, "  "):
        assert validate(key, **{path: invalid})
        with pytest.raises(ValueError, match=path):
            unreal_operation_payload(key, {path: invalid})
    params = {path: "/Game/Examples/Scene"}
    assert not validate(key, **params)
    assert unreal_operation_payload(key, params)["kwargs"][path] == params[path]


def test_domain_type_contracts_match_wrapper_and_accept_optional_inspection():
    path = "/Game/Examples/Scene"
    for key, field in (("domain_asset.create", "asset_type"), ("domain_asset.inspect", "expected_type")):
        choices = UNREAL_OPERATIONS[key].input_schema["properties"][field]["enum"]
        assert set(choices) - {""} == set(DOMAIN_ASSET_TYPES)
    for kind in DOMAIN_ASSET_TYPES:
        assert not validate("domain_asset.create", asset_path=path, asset_type=kind)
        assert not validate("domain_asset.inspect", asset_path=path, expected_type=kind)
    assert not validate("domain_asset.inspect", asset_path=path, expected_type="")
    assert validate("domain_asset.inspect", asset_path=path, expected_type="arbitrary_reflected_type")
    assert validate("domain_asset.create", asset_path=path, asset_type="arbitrary_reflected_type")
    for invalid in ["/Engine/Scene", "/Game/", "/Game/../Scene", {"path": path}]:
        assert validate("domain_asset.create", asset_path=invalid, asset_type="blackboard")
    assert validate("domain_asset.create", asset_path=path, asset_type="blackboard", dry_run="false")


def test_scalar_or_array_and_array_only_wrappers_stay_distinct():
    path = "/Game/Examples/Scene"
    assert not validate("asset.delete", asset_paths=path)
    assert not validate("asset.delete", asset_paths=[path])
    assert validate("asset.delete", asset_paths=[{"path": path}])
    assert not validate("animation.report_pipeline_assets", imported_paths=[path], animation_paths=[])
    assert validate("animation.report_pipeline_assets", imported_paths=path, animation_paths=[])
    assert validate("animation.report_pipeline_assets", imported_paths=[], animation_paths=[2])


def test_bindings_require_a_named_parameter_and_must_resolve_before_dispatch():
    for key in ("domain_asset.inspect", "sound_cue.inspect"):
        ref = {"from_action": "read", "result_path": "result.object_path"}
        assert not validate(key, asset_path=ref)
        assert validate(key, **ref)
        assert validate(key, asset_path={**ref, "from_action": " "})
        assert validate(key, asset_path={**ref, "result_path": {}})
        with pytest.raises(ValueError, match="resolve upstream"):
            unreal_operation_payload(key, {"asset_path": ref})


def test_host_fallback_does_not_supplant_annotations_unions_or_explicit_open_fields():
    op = UnrealOperation("example", "example", "example", required=("asset_path", "other_path", "value"))
    schema = operation_argument_schema(op, signature={})
    assert schema["properties"]["other_path"] == schema["properties"]["value"] == {}
    schema["properties"]["asset_path"].clear()
    assert operation_argument_schema(op, signature={})["properties"]["asset_path"]["type"] == "string"
    union = {"anyOf": [{"type": "string"}, {"type": "object"}]}
    annotated = operation_argument_schema(op, signature={"types": {"asset_path": union}})
    assert annotated["properties"]["asset_path"] == union
    explicit = {"type": "object", "properties": {"asset_path": {}}}
    op = UnrealOperation("example", "example", "example", required=("asset_path",), input_schema=explicit)
    assert operation_argument_schema(op, signature={}) == explicit
    assert UNREAL_OPERATIONS["domain_asset.inspect"].input_schema["properties"]["asset_path"]["type"] == "string"
