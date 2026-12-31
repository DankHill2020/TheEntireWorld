"""Check volume masks independently of runtime rendering or an active desktop."""

import base64
import json

import numpy as np
import pytest

from tech_connector.game_engine.runtime import mesh_volume as mesh

BOX = [[0., 0., 0.], [2., 0., 0.], [2., 1., 0.], [0., 1., 0.],
       [0., 0., 3.], [2., 0., 3.], [2., 1., 3.], [0., 1., 3.]]
FACES = [[0,1,2], [0,2,3], [4,6,5], [4,7,6], [0,5,1], [0,4,5],
         [1,6,2], [1,5,6], [2,7,3], [2,6,7], [3,4,0], [3,7,4]]


@pytest.mark.parametrize("shape", [(1, 1, 1), (5, 7, 3), (16, 16, 16), (32, 8, 8)])
def test_watertight_box_shared_diagonals_and_winding_are_invariant(shape):
    baseline = mesh.from_mesh(BOX, FACES, shape)
    reverse = np.asarray(FACES)
    reverse[::2] = reverse[::2, ::-1]
    assert mesh.from_mesh(BOX, reverse[::-1], shape) == baseline
    result = mesh.occupancy(json.loads(json.dumps(baseline)), shape)
    assert result.shape == shape[::-1] and result.flags.c_contiguous and result.dtype == np.float64
    assert result.min() == result.max() == 1.


def test_explicit_world_bounds_preserve_axes_scale_and_ignore_unused_vertices():
    shape = (8, 10, 12)
    points = np.array([*BOX, [1e5]*3]) + np.array([1., 3., -2.])
    source = mesh.from_mesh(points, FACES, shape, bounds=[[0., 0., -3.], [4., 5., 3.]])
    result = mesh.occupancy(source, shape)
    exact = np.zeros((12, 10, 8))
    exact[2:8, 6:8, 2:6] = 1.
    np.testing.assert_array_equal(result, exact)
    assert result.sum() * .5**3 == pytest.approx(6.)


def test_disconnected_nested_shells_have_closed_voids():
    shape = (16, 16, 16)
    outer = np.asarray(BOX)
    inner = .5 * outer + [.5, .25, .75]
    source = mesh.from_mesh(np.vstack((outer, inner)), np.vstack((FACES, np.asarray(FACES)+8)), shape)
    actual = mesh.occupancy(source, shape)
    expected = np.ones_like(actual)
    expected[4:12, 4:12, 4:12] = 0.
    np.testing.assert_array_equal(actual, expected)


def test_tetrahedron_volume_and_sloping_triangle_shell():
    vertices = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.], [0., 0., 1.]])
    faces = [[1, 2, 3], [0, 1, 2], [0, 3, 1], [0, 2, 3]]
    shape = (20, 20, 20)
    z, y, x = np.ogrid[:20, :20, :20]
    inside = mesh.from_mesh(vertices, faces, shape)
    np.testing.assert_array_equal(mesh.occupancy(inside, shape), (x+y+z+1.5 < 20.))
    shell = mesh.from_mesh(vertices, faces[:1], shape, mode="surface")
    np.testing.assert_array_equal(mesh.occupancy(shell, shape), (x+y+z <= 20) & (x+y+z+3 >= 20))


def test_padding_respects_longest_axis_and_same_world_units():
    source = mesh.from_mesh(BOX, FACES, [24]*3, padding=.2)
    np.testing.assert_allclose(source["bounds"], [[-.6, -.6, -.6], [2.6, 1.6, 3.6]])
    cube = mesh.occupancy(source, [24]*3)
    assert not cube[0].any() and not cube[:, 0].any() and not cube[:, :, 0].any()
    assert cube[12, 12, 12] == 1.


def test_flat_open_geometry_requires_surface_mode():
    verts, faces = BOX[:4], FACES[:2]
    with pytest.raises(ValueError, match="closed"):
        mesh.from_mesh(verts, faces, (8, 8, 5))
    source = mesh.from_mesh(verts, faces, (8, 8, 5), mode="surface")
    mask = mesh.occupancy(source, (8, 8, 5))
    assert mask[2].all() and mask.sum() == 64
    assert source["bounds"][0][2] < 0 < source["bounds"][1][2]


def test_topology_checks_do_not_accept_pinched_or_shared_edges():
    # Two closed shells meet at one vertex. Counting edges alone would pass.
    vertices = np.vstack((BOX, np.array(BOX)+[2., 1., 3.]))
    triangles = np.vstack((FACES, np.asarray(FACES)+8))
    with pytest.raises(ValueError, match="vertex"):
        mesh.from_mesh(vertices, triangles, (8, 8, 8))
    with pytest.raises(ValueError, match="edges"):
        mesh.from_mesh(BOX, FACES + [FACES[0]], (8, 8, 8))


@pytest.mark.parametrize("options", [
    {"shape": [True, 3, 3]}, {"shape": [2, 3, 0]}, {"shape": [10000]*3},
    {"padding": -1.}, {"padding": .1, "bounds": [[0]*3, [3]*3]},
    {"mode": "unknown"}, {"bounds": [[0, 0, 0], [2, 1, 1]]},
    {"vertices": [[float("nan"), 0, 0]]}, {"triangles": [[0., 1., 2.]]},
    {"triangles": [[0, 1, 8]]}, {"triangles": [[-1, 1, 0]]}, {"triangles": [[1, 2, 1]]},
])
def test_reject_unsound_seed_before_sampling(options):
    with pytest.raises(ValueError):
        mesh.from_mesh(**{"vertices": BOX, "triangles": FACES, "shape": [8]*3, **options})


def test_portable_mask_checks_shape_content_and_trailing_bits():
    shape = (3, 3, 3)
    source = mesh.from_mesh(BOX, FACES, shape)
    with pytest.raises(ValueError):
        mesh.occupancy(source, (4, 3, 3))
    with pytest.raises(ValueError, match="checksum"):
        mesh.occupancy({**source, "mode": "surface"}, shape)
    for change in ({"occupied_cells": 26}, {"data": base64.b64encode(b"\xff"*4).decode("ascii")}):
        damaged = {**source, **change}
        damaged["checksum"] = mesh._checksum(damaged)
        with pytest.raises(ValueError):
            mesh.occupancy(damaged, shape)


def test_imported_project_mesh_with_split_uv_indices_is_portable(tmp_path):
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

    api = TCEditorAPI(tmp_path / "project")
    obj = tmp_path / "container.obj"
    lines = [f"v {x} {y} {z}" for x, y, z in BOX]
    lines.extend(f"vt {i/len(FACES)} 0" for i in range(len(FACES)))
    lines.extend("f " + " ".join(f"{v+1}/{i+1}" for v in face) for i, face in enumerate(FACES))
    obj.write_text("\n".join(lines)+"\n", encoding="utf8")
    record = api.import_asset(obj, type_id="tc.static_mesh")
    assert api.inspect_static_mesh_runtime(record.asset_id)["vertex_count"] > len(BOX)
    shape = (16, 16, 16)
    source = mesh.from_asset(api, record.asset_id, shape, padding=.2)
    assert source["asset_id"] == record.asset_id
    baked = json.loads(json.dumps(source))
    expected = mesh.from_mesh(BOX, FACES, shape, padding=.2)
    np.testing.assert_array_equal(mesh.occupancy(baked, shape), mesh.occupancy(expected, shape))
