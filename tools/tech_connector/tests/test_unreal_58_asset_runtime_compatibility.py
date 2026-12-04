from __future__ import annotations

from types import SimpleNamespace

from unreal_tools.assets import _asset_data_tags
from unreal_tools.runtime import _asset_exists
from tech_connector.game_engine.integration.dcc_production_workflow_service import (
    _normalize_execution_result,
)


def test_asset_tags_use_unreal_58_getter_without_legacy_property() -> None:
    data = SimpleNamespace(get_tags_and_values=lambda: {"GeneratedClass": "BP_Test_C"})

    assert _asset_data_tags(data) == {"GeneratedClass": "BP_Test_C"}


def test_asset_tags_fall_back_when_unreal_exposes_no_tag_collection() -> None:
    assert _asset_data_tags(SimpleNamespace()) == {}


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
