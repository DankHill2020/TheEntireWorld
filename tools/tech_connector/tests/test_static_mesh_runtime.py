from pathlib import Path

import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.static_mesh_runtime_service import decode_obj
from tech_connector.game_engine.integration.native_editor_operation_service import (
    native_editor_operation_from_text,
)


OBJ_QUAD = """\
v -1 0 -1
v 1 0 -1
v 1 0 1
v -1 0 1
vt 0 0
vt 1 0
vt 1 1
vt 0 1
f 1/1 2/2 3/3 4/4
"""


def test_imported_obj_has_executable_deterministic_static_mesh_runtime(tmp_path: Path) -> None:
    api = TCEditorAPI(tmp_path / "project")
    source = tmp_path / "quad.obj"
    source.write_text(OBJ_QUAD, encoding="utf-8")
    asset = api.import_asset(source, type_id="tc.static_mesh")

    inspected = api.inspect_static_mesh_runtime(asset.asset_id)
    assert inspected["vertex_count"] == 4
    assert inspected["triangle_count"] == 2
    assert inspected["bounds"] == {"minimum": [-1.0, 0.0, -1.0], "maximum": [1.0, 0.0, 1.0]}
    assert all(vertex["normal"] == [0.0, -1.0, 0.0] for vertex in inspected["vertices"])

    executed = api.execute_static_mesh_runtime(asset.asset_id, context={
        "ray_origin": [0.0, 1.0, 0.0], "ray_direction": [0.0, -1.0, 0.0],
    })
    assert executed["status"] == "succeeded"
    assert executed["ray_hit"]["distance"] == 1.0

    first = api.cook_static_mesh_runtime(asset.asset_id).path.read_bytes()
    second = api.cook_static_mesh_runtime(asset.asset_id).path.read_bytes()
    assert first == second
    assert api.capability_contract()["static_mesh_runtime_operations"] == [
        "inspect_static_mesh_runtime", "cook_static_mesh_runtime", "execute_static_mesh_runtime",
    ]


def test_obj_decoder_supports_negative_indices_and_rejects_empty_geometry() -> None:
    decoded = decode_obj("v 0 0 0\nv 1 0 0\nv 0 1 0\nf -3 -2 -1\n")
    assert decoded["triangle_count"] == 1
    assert decoded["vertex_count"] == 3
    with pytest.raises(ValueError, match="no renderable triangle geometry"):
        decode_obj("v 0 0 0\n")


def test_static_mesh_runtime_has_direct_natural_language_routes() -> None:
    assert native_editor_operation_from_text("raycast this static mesh") == "native.execute_static_mesh_runtime"
    assert native_editor_operation_from_text("decode the OBJ mesh") == "native.execute_static_mesh_runtime"
