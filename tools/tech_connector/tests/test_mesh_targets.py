"""Resolve actual editor assets and verify indexed shape and pose independently."""
from pathlib import Path
import os

import numpy as np
import pytest

from tech_connector.game_engine.assets.character_conversion_service import CharacterConversionService
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.runtime.mesh_targets import assert_current, resolve


@pytest.fixture
def character(tmp_path):
    api = TCEditorAPI(tmp_path)
    source = {
        "source_id": "arm",
        "bones": [
            {"name": "base", "parent_index": -1, "reference_pose": {"translation": [1, 0, 0]}},
            {"name": "elbow", "parent_index": 0, "reference_pose": {"translation": [1, 0, 0]}},
        ],
        "vertices": [[1, 0, 0], [3, 0, 0], [2, 1, 0], [2, 0, 1]],
        "triangles": [[2, 0, 1], [2, 3, 1]],
        "vertex_weights": [
            {"vertex_index": 0, "weights": {"base": 1}},
            {"vertex_index": 1, "weights": {"elbow": 1}},
            {"vertex_index": 2, "weights": {"elbow": .5, "base": .5}},
            {"vertex_index": 3, "weights": {"base": 1}},
        ],
    }
    result = CharacterConversionService(tmp_path, api.database).convert_unreal(
        {"schema": "tech_connector.character_export.v1", "coordinate_system": "tc", "characters": [source]},
        folder="Assets/Imports",
    )
    skeleton, mesh, skin = result["asset_ids"]
    clip = api.create_animation_clip("Reach", skeleton_id=skeleton).asset_id
    api.set_properties(clip, {"tracks": [
        {"bone": "base", "keys": [{"time": 0, "translation": [1, 0, 0]}, {"time": 1, "translation": [1, 4, 0]}]},
        {"bone": "elbow", "keys": [{"time": 0, "rotation": [0, 0, 0]}, {"time": 1, "rotation": [0, 0, 120]}]},
    ]})
    return api, mesh, clip, source


def test_capture_repeatable_imported_pose_without_mutating_assets(character):
    api, mesh, clip, source = character
    before = api.properties(mesh)
    rest = resolve(api, mesh)
    assert rest["kind"] == "skinned"
    assert rest["vertices"] == source["vertices"]
    posed = resolve(api, mesh, clip=clip, time_s=.75)
    assert posed["triangles"] == source["triangles"]
    # The root moved three units. The tip rotated 90 degrees about x=2.
    np.testing.assert_allclose(posed["vertices"], [[1, 3, 0], [2, 4, 0], [1.5, 3.5, 0], [2, 3, 1]], atol=1e-6)
    assert posed == resolve(api, mesh, clip=clip, time_s=.75)
    assert api.properties(mesh) == before


def test_local_pose_asset_and_original_position_indices_at_uv_seams(character):
    api, mesh, _, source = character
    properties = api.properties(mesh)
    obj = Path(properties["source_geometry"])
    points = obj.read_text().split("f ", 1)[0]
    obj.write_text(points + "vt 0 0\nvt 0 1\nf 3/1 1/1 2/2\nf -2/2 -1/1 -3/1\n", encoding="utf-8")
    pose = api.create_pose_asset("Slide", skeleton_id=properties["skeleton_id"],
                                 bones={"elbow": {"translation": [2, 0, 0]}})
    result = resolve(api, mesh, clip=pose.asset_id)
    assert result["triangles"] == source["triangles"]
    assert result["vertices"] == [[1, 0, 0], [4, 0, 0], [2.5, 1, 0], [2, 0, 1]]
    with pytest.raises(ValueError, match="nonzero"):
        resolve(api, mesh, clip=pose.asset_id, time_s=.5)


def test_static_mesh_uses_render_topology(tmp_path):
    api = TCEditorAPI(tmp_path)
    path = tmp_path / "quad.obj"
    path.write_text("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 3 4 1 2\n", encoding="utf-8")
    mesh = api.import_asset(path, type_id="tc.static_mesh").asset_id
    target = resolve(api, mesh)
    assert target["kind"] == "static"
    assert target["triangles"] == [[0, 1, 2], [0, 2, 3]]
    assert target["vertices"][0] == [1, 1, 0]
    with pytest.raises(ValueError, match="skeletal"):
        resolve(api, mesh, clip="pose")


def test_invalid_sample_or_binding_must_not_fall_back_to_reference(character):
    api, mesh, clip, source = character
    with pytest.raises(ValueError, match="duration"):
        resolve(api, mesh, clip=clip, time_s=1.1)
    with pytest.raises(ValueError, match="finite"):
        resolve(api, mesh, clip=clip, time_s=float("nan"))
    with pytest.raises(ValueError, match="animation"):
        resolve(api, mesh, time_s=1)
    foreign = api.create_animation_clip("Foreign", skeleton_id="other").asset_id
    with pytest.raises(ValueError, match="skeleton"):
        resolve(api, mesh, clip=foreign)
    with pytest.raises(ValueError, match="registered"):
        resolve(api, clip)
    api.set_properties(mesh, {"skin_binding_id": ""})
    with pytest.raises(ValueError, match="binding"):
        resolve(api, mesh)


@pytest.mark.parametrize("changed", ["skeleton_id", "skin_binding_id", "clip", "source_geometry"])
def test_write_guard_covers_complete_target_without_reposing(character, changed):
    api, mesh, clip, _ = character
    target = resolve(api, mesh, clip=clip)
    assert_current(api, target)
    properties = api.properties(mesh)
    if changed == "source_geometry":
        path = Path(properties[changed])
        stamp = path.stat()
        path.write_bytes(path.read_bytes().replace(b"1.0", b"2.0", 1))
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        assert path.stat().st_size == stamp.st_size
    else:
        asset_id = clip if changed == "clip" else properties[changed]
        api.set_properties(asset_id, {"description": "concurrent edit"})
    with pytest.raises(ValueError, match="changed"):
        assert_current(api, target)


@pytest.mark.parametrize("static", [True, False])
def test_mid_compile_change_leaves_original_level_untouched(character, monkeypatch, static):
    from tech_connector.game_engine.runtime import scientific_simulation, tc_player_build_service

    api, mesh, clip, _ = character
    level = api.create_asset("tc.level", "Sample").asset_id
    level_path = api.database.asset(level).source_path
    before = level_path.read_bytes()
    knob = api.project_root / "Knob.obj"
    knob.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nf 1 3 2\nf 1 2 4\nf 2 3 4\nf 1 4 3\n", encoding="utf-8")
    target = api.import_asset(knob, type_id="tc.static_mesh").asset_id
    graph = api.create_scientific_simulation("Emitter", scientific_simulation.template("thermal_diffusion"))
    original = tc_player_build_service.compile_tcscene_for_runtime

    def edit_after_compile(*args, **kwargs):
        receipt = original(*args, **kwargs)
        if static:
            path = api.database.asset(target).source_path
            path.write_bytes(path.read_bytes().replace(b"1 0 0", b"3 0 0"))
        else:
            api.set_properties(clip, {"description": "concurrent pose edit"})
        return receipt

    monkeypatch.setattr(tc_player_build_service, "compile_tcscene_for_runtime", edit_after_compile)
    with pytest.raises(ValueError, match="changed"):
        if static:
            api.place_mesh_effect(level, target, "Wobble", [{"kind": "melt", "amount": .5}])
        else:
            api.bake_scientific_volume(level, graph["asset_id"], target_mesh_asset_id=mesh,
                                       target_clip=clip, target_time_s=.5, form_seconds=1.)
    assert level_path.read_bytes() == before
