"""Check native mesh deformation records on the real scene compilation path."""

from __future__ import annotations

import pytest

from tech_connector.game_engine.authoring.playable_level_service import validate_playable_patch

from tech_connector.game_engine.assets.tc_collision_cook_service import cook_collision_asset
from tech_connector.game_engine.runtime.player_deformer_records import deformer_record
from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument


def test_compile_ordered_deformers_on_a_triangular_surface(tmp_path):
    source = tmp_path / "panel.tccollider"
    cook_collision_asset(source, kind="triangle_mesh",
                         vertices=((-1, 0, 0), (1, 0, 0), (1, 2, 0), (-1, 2, 0)),
                         triangles=((0, 1, 2), (0, 2, 3)))
    entity = {
        "name": "Awning", "collider": {"shape": "triangle_mesh", "collision_asset": str(source)},
        "render": {"mesh": "builtin:cube"},
        "mesh_deformers": [{"kind": "taper", "amount": -.5},
                           {"kind": "twist", "axis": "x", "amount": 60, "period": 4, "phase": 90}],
    }
    validate_playable_patch({"entities": [entity]})
    doc = FederatedSceneDocument(metadata={"runtime_world": {"entities": [entity]}})
    compiled = compile_tcscene_for_runtime(tmp_path / "awning.tcscene", _document=doc)
    text = compiled.runtime_manifest.read_text(encoding="utf8")
    assert text.index("COLLIDER\tAwning") < text.index(
        "MESHDEFORMERS\tAwning\ttaper\ty\t-0.5\t0\t0\ttwist\tx\t60\t4\t90\n"
    )


def test_author_melt_with_existing_stages(tmp_path):
    source = tmp_path / "wax.tccollider"
    cook_collision_asset(source, kind="triangle_mesh",
                         vertices=((-1, 0, 0), (1, 0, 0), (1, 2, 0), (-1, 2, 0)),
                         triangles=((0, 1, 2), (0, 2, 3)))
    entity = {
        "name": "Wax", "collider": {"shape": "triangle_mesh", "collision_asset": str(source)},
        "render": {"mesh": "builtin:cube"},
        "mesh_deformers": [{"kind": "melt", "amount": .75, "axis": "z", "threshold": .25,
                            "duration": 3, "spread": 1.5}, {"kind": "twist", "amount": 32}],
    }
    validate_playable_patch({"entities": [entity]})
    doc = FederatedSceneDocument(metadata={"runtime_world": {"entities": [entity]}})
    text = compile_tcscene_for_runtime(tmp_path / "wax.tcscene", _document=doc).runtime_manifest.read_text()
    assert "MESHDEFORMERS\tWax\tmelt\tz\t0.75\t0.25\t1.5\t3\ttwist\ty\t32\t0\t0\n" in text
    entity["mesh_deformers"][0].update(hold=.75, return_duration=2.5)
    validate_playable_patch({"entities": [entity]})
    assert deformer_record(entity).endswith("melt\tz\t0.75\t0.25\t1.5\t3\treform\t0.75\t2.5\ttwist\ty\t32\t0\t0")
    entity["mesh_deformers"] = [{"kind": "melt", "amount": .5}]
    assert deformer_record(entity).endswith("melt\ty\t0.5\t0\t1\t0")


@pytest.mark.parametrize("invalid", [
    [{"kind": "melt", "amount": 1}], [{"kind": "melt", "amount": -.2}],
    [{"kind": "melt", "amount": .25, "threshold": 1}], [{"kind": "melt", "amount": .25, "spread": -1}],
    [{"kind": "melt", "amount": .75, "period": 2}], [{"kind": "taper", "amount": .5, "duration": 2}],
    [{"kind": "melt", "amount": .25, "duration": float("nan")}],
    [{"kind": "melt", "amount": .75, "hold": 1}], [{"kind": "melt", "amount": .25, "hold": -1, "return_duration": 1}],
    [{"kind": "melt", "amount": .25, "return_duration": -1}], [{"kind": "melt", "amount": .25, "hold": True}],
    [{"kind": "melt", "amount": .25, "return_duration": float("inf")}],
    [{"kind": "twist", "amount": 15, "return_duration": 1}],
    [], [{"kind": "cloth", "amount": 15}], [{"kind": "bend", "axis": "z", "angle": 90}],
    [{"kind": "twist", "axis": "xy", "amount": 60}], [{"kind": "bend", "amount": float("nan")}],
    [{"kind": "taper", "amount": -1}], [{"kind": "taper", "amount": 1.01, "period": 2}],
    [{"kind": "bend", "amount": 30, "phase": 10}], [{"kind": "bend", "amount": 10, "period": -1}],
])
def test_reject_invalid_deformer_stacks(invalid):
    with pytest.raises(ValueError):
        deformer_record({"collider": {"shape": "triangle_mesh", "collision_asset": "panel.tccollider"},
                         "mesh_deformers": invalid})


@pytest.mark.parametrize("collision, render", [
    ({"shape": "box"}, {}), ({"trigger": True}, {}), ({"terrain_wave": {}}, {}),
    ({"center_offset": [0, 1, 0]}, {}), ({}, {"skin_binding": "Skin"}), ({}, {"mesh": "builtin:sphere"}),
])
def test_reject_incompatible_render_and_collider_inputs(collision, render):
    with pytest.raises(ValueError):
        validate_playable_patch({"entities": [{
            "name": "Arch",
            "collider": {"shape": "triangle_mesh", "collision_asset": "arch.tccollider", **collision},
            "render": {"mesh": "builtin:cube", **render},
            "mesh_deformers": [{"kind": "twist", "amount": 90}],
        }]})
    with pytest.raises(ValueError):
        deformer_record({"collider": {"shape": "triangle_mesh", "collision_asset": "panel.tccollider", **collision},
                         "render": render, "mesh_deformers": [{"kind": "bend", "amount": 10}]})
