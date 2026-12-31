from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest

from unreal_tools.assets import _asset_data_tags, get_dependencies
from unreal_tools.physics import _decode
from unreal_tools.runtime import _asset_exists
from tech_connector.game_engine.integration.dcc_production_workflow_service import (
    _normalize_execution_result,
)


def test_asset_tags_use_unreal_58_getter_without_legacy_property() -> None:
    data = SimpleNamespace(get_tags_and_values=lambda: {"GeneratedClass": "BP_Test_C"})

    assert _asset_data_tags(data) == {"GeneratedClass": "BP_Test_C"}


def test_asset_tags_fall_back_when_unreal_exposes_no_tag_collection() -> None:
    assert _asset_data_tags(SimpleNamespace()) == {}


def test_asset_tags_fall_back_to_legacy_property() -> None:
    data = SimpleNamespace(tags_and_values={"Skeleton": "/Game/Characters/SK_Hero"})

    assert _asset_data_tags(data) == {"Skeleton": "/Game/Characters/SK_Hero"}


def test_asset_dependency_readback_normalizes_unreal_58_none(monkeypatch) -> None:
    registry = SimpleNamespace(
        get_dependencies=lambda *_args: None,
        get_referencers=lambda *_args: None,
    )
    unreal = SimpleNamespace(
        AssetRegistryHelpers=SimpleNamespace(get_asset_registry=lambda: registry),
        AssetRegistryDependencyOptions=lambda: object(),
    )
    monkeypatch.setitem(sys.modules, "unreal", unreal)

    result = json.loads(get_dependencies("/Game/TC/M_Empty"))

    assert result["dependencies"] == []
    assert result["referencers"] == []


def test_physics_bridge_decode_accepts_json_object_and_rejects_scalars() -> None:
    assert _decode('{"ok": true, "body_count": 3}') == {"ok": True, "body_count": 3}
    with pytest.raises(TypeError, match="non-object receipt"):
        _decode("42")


def test_runtime_asset_exists_falls_back_to_object_load(monkeypatch) -> None:
    unreal = SimpleNamespace(
        EditorAssetLibrary=SimpleNamespace(does_asset_exist=lambda _path: False),
    )
    marker = object()
    monkeypatch.setattr("unreal_tools.runtime.load_asset", lambda _unreal, _path: marker)

    assert _asset_exists(unreal, "/Game/TC/BP_Workflow") is True


def test_dcc_workflow_normalizes_double_encoded_operation_readback() -> None:
    raw = (
        True,
        {"result": '"{\\n  \\"ok\\": false, \\"absolute_path\\": \\"C:/Asset.uasset\\"\\n}"'},
    )

    ok, output = _normalize_execution_result(raw)

    assert ok is False
    assert output["absolute_path"] == "C:/Asset.uasset"
