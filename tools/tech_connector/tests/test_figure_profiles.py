"""Geometry contracts for smoothly rounded and flat-shaded figure assemblies."""
from collections import Counter
import math

import pytest

from blender_tools.asset_assembly import _SHAPES, _unit_mesh
from blender_tools.figure_profiles import FIGURE_SHAPES, figure_mesh, is_smooth_figure


@pytest.mark.parametrize("shape", FIGURE_SHAPES)
def test_figure_is_one_closed_outward_surface_in_unit_bounds(shape):
    vertices, faces = figure_mesh(shape)
    assert isinstance(vertices, tuple) and isinstance(faces, tuple)
    assert all(isinstance(row, tuple) for row in vertices + faces)
    assert all(math.isfinite(n) for vertex in vertices for n in vertex)
    assert all((min(axis), max(axis)) == (-.5, .5) for axis in zip(*vertices))
    assert len(set(vertices)) == len(vertices)
    edges = Counter()
    volume = 0.
    for face in faces:
        assert len(face) in (3, 4) and len(set(face)) == len(face)
        assert min(face) >= 0 and max(face) < len(vertices)
        edges.update(zip(face, face[1:] + face[:1]))
        a = vertices[face[0]]
        for i in range(1, len(face) - 1):
            b, c = vertices[face[i]], vertices[face[i + 1]]
            x, y, z = (j - k for j, k in zip(b, a))
            u, v, w = (j - k for j, k in zip(c, a))
            normal = (y*w - z*v, z*u - x*w, x*v - y*u)
            assert math.hypot(*normal) > 1e-10
            volume += sum(p * n for p, n in zip(a, normal)) / 6
    assert 0 < volume < 1
    assert all(edges[b, a] == n == 1 for (a, b), n in edges.items())
    assert len(vertices) - len(edges) // 2 + len(faces) == 2


def test_figure_topology_has_distinct_readback_signatures():
    shapes = set(_SHAPES).union(FIGURE_SHAPES)
    signatures = {}
    for shape in shapes:
        mesh = figure_mesh(shape) if shape in FIGURE_SHAPES else _unit_mesh(shape)
        signature = tuple(map(len, mesh))
        assert signature not in signatures, (shape, signatures.get(signature))
        signatures[signature] = shape


def test_each_smooth_profile_has_a_lighter_flat_shaded_alternative():
    base = {s for s in FIGURE_SHAPES if is_smooth_figure(s)}
    assert base
    assert set(FIGURE_SHAPES) - base == {"facet_" + s for s in base}
    for name in base:
        assert len(figure_mesh("facet_" + name)[1]) < len(figure_mesh(name)[1])


def test_figure_profiles_reject_unknown_names():
    with pytest.raises(ValueError):
        figure_mesh("facet_facet_head")
    assert not is_smooth_figure("glass")


@pytest.mark.parametrize("prefix", ["", "facet_"])
def test_organic_parts_keep_fitting_direction_across_styles(prefix):
    def tip(profile):
        points, _ = figure_mesh(prefix + profile)
        return max(points, key=lambda p: p[2])

    assert tip("horn")[1] > .4
    assert tip("tuft")[1] < -.4
    assert tip("paw")[1] > .1
    plume, _ = figure_mesh(prefix + "plume")
    root = min(plume, key=lambda p: p[2])
    assert tip("plume")[1] - root[1] > .5
