"""Layer weights, ordered readback, corrective playback and stale source handling."""
import json
import struct

import numpy as np
import pytest

from tech_connector.game_engine.authoring.character_limbs import iter_pose_samples, solve_character_pose
from tech_connector.game_engine.authoring.imported_character import character_fit_from_document
from tech_connector.game_engine.deformation.character_binding import _Surface, _pack
from tech_connector.game_engine.deformation.character_layers import _bounds_tree, _project, _transfer
from tech_connector.game_engine.deformation.character_motion import inspect_transition
from tech_connector.tests.test_character_exchange import _document
from tech_connector.tests.test_imported_character import _body


def test_projection_uses_the_closest_surface_not_the_nearest_vertex():
    # A small triangle near the query hides the nearest point on a much wider one.
    points = [[0., 0., 0.], [8., 0., 0.], [0., 8., 0.]]
    for z in range(1, 60):
        points.extend([[1., 2., z], [1.1, 2., z], [1., 2.1, z]])
    surface = _Surface.from_mesh(points, np.arange(len(points)).reshape(-1, 3))
    queries = np.array([[1., 2., .2], [-2., 1., .2], [9., 0., 0.]] * 92)
    sites = _project(surface, queries, _bounds_tree(surface))
    np.testing.assert_allclose(sites.sample(surface.points)[:3], [[1, 2, 0], [0, 1, 0], [8, 0, 0]])
    weights = [{"a": .6, "b": .4}, {"c": 1.}, {"d": .75, "e": .25}]
    rows = _transfer(sites, weights)
    assert set(rows[0]) == set("abcd") and rows[2] == {"c": 1.}
    assert all(sum(row.values()) == pytest.approx(1.) for row in rows)


def test_intermediate_collapse_with_healthy_endpoints():
    fit = character_fit_from_document(_document())
    # A moving point passes through the fixed edge at 45 degrees.
    edge = 2 ** -.5
    vertices = [[1., 1., 0.], [edge, 1.+edge, -.5], [edge, 1.+edge, .5]]
    surface = _Surface.from_mesh(vertices, [[0, 1, 2]])
    packed = _pack([{"arm": 1.}, {"root": 1.}, {"root": 1.}], {"root": 0, "arm": 1}, 3)
    matrices = solve_character_pose(fit, dict(fk=dict(arm=[0., 0., 90.])))["matrices"]
    result = inspect_transition(fit, surface, packed, {}, matrices)
    assert 6 in result["failed_frames"] and result["affected_vertices"] == [0, 1, 2]
    moved = solve_character_pose(fit, dict(translation=[1., 2., 3.]))["matrices"]
    frame = list(iter_pose_samples(fit, moved))[5]
    np.testing.assert_allclose(frame["arm"][12:15], [.5, 1., 1.5])


def test_two_separate_surfaces_export_and_restore_in_order(tmp_path):
    api, body = _body(tmp_path, "biped")
    garments = []
    for index, depth in enumerate((.16, .18)):
        path = tmp_path / "Assets" / f"Cloth{index}.obj"
        path.write_text("".join(f"v {x} {y} {depth}\n" for y in (.82, 1.02) for x in (-.1, .1))
                        + "vt 0 0\nvt 1 0\nvt 0 1\nvt 1 1\nf 1/1 2/2 3/3\nf 3/3 2/2 4/4\n")
        garments.append(api.database.register_asset(path, "tc.static_mesh"))
    ids = [g.asset_id for g in garments]
    draft = api.preview_character_rig(body.asset_id, "biped", layer_asset_ids=ids)
    assert draft["ok"] and all(c["ok"] for c in draft["layer_checks"])
    rig = api.ingest_dcc_rig(body.asset_id, draft["document"])["rig_definition_asset_id"]
    posed = api.evaluate_character_pose(rig, dict(translation=[1., 2., 3.]))
    assert len(posed["posed_layers"]) == 2
    for surface, values in zip(draft["layers"], posed["posed_layers"]):
        np.testing.assert_allclose(values, np.array(surface["vertices"]) + [1., 2., 3.])
    data = api.character_glb_bytes(rig)
    length, = struct.unpack_from("<I", data, 12)
    scene = json.loads(data[20:20+length])
    assert len(scene["meshes"]) == 3 and len(scene["skins"]) == 1
    assert [n["skin"] for n in scene["nodes"] if "mesh" in n] == [0, 0, 0]
    for mesh in scene["meshes"][1:]:
        assert {"TEXCOORD_0", "WEIGHTS_0", "JOINTS_0"} <= mesh["primitives"][0]["attributes"].keys()
    garments[0].source_path.write_bytes(garments[0].source_path.read_bytes() + b"# edited\n")
    with pytest.raises(ValueError, match="changed"):
        api.character_glb_bytes(rig)
    with pytest.raises(ValueError, match="changed"):
        api.evaluate_character_pose(rig, {})


def test_clothing_inputs_must_be_distinct(tmp_path):
    api, body = _body(tmp_path, "biped")
    for selection in ([body.asset_id], ["repeat", "repeat"], "one", [None]):
        with pytest.raises(ValueError, match="clothing"):
            api.preview_character_rig(body.asset_id, "biped", layer_asset_ids=selection)
