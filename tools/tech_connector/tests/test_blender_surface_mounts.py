"""Host-independent surface checks using vertices and rotations emitted to Blender."""

import math
import struct

import pytest

from blender_tools.asset_assembly import _degrees, _unit_mesh, compile_surface_layout


_FINISH = dict(srgb_hex="#657487", metallic=0.2, roughness=0.6, bump=0, emission=0, rounding=0)


def _detail(name, **changes):
    item = dict(name=name, on="Body", face="front", shape="cylinder", count=1, pattern="row",
                horizontal="center", vertical="center", span=[0.6, 0.45], depth=0.8, finish=_FINISH)
    return {**item, **changes}


def _parts(*features):
    return compile_surface_layout("Instrument", [4, 2, 3], _FINISH, list(features))["parts"]


def _rotate(item, vector):
    x, y, z = vector
    for axis, angle in enumerate(item.get("rotation", [0, 0, 0])):
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        if axis == 0:
            y, z = c * y - s * z, s * y + c * z
        elif axis == 1:
            x, z = c * x + s * z, c * z - s * x
        else:
            x, y = c * x - s * y, s * x + c * y
    return (x, y, z)


def _support_extreme(item, normal):
    """Measure the actual extremal vertex in world space, independent of the solver."""
    def projection(local):
        scaled = [x * scale for x, scale in zip(local, item["size"])]
        return sum((x + a) * n for x, a, n in zip(_rotate(item, scaled), item["location"], normal))

    return max(map(projection, _unit_mesh(item["shape"])[0]))


def _assert_contact(parent, child):
    normal = _rotate(child, (0, 0, 1))
    height = _support_extreme(parent, normal)
    bottom = -_support_extreme(child, [-v for v in normal])
    assert bottom == pytest.approx(height, abs=4e-6)
    for angle in child.get("rotation", []):
        stored = struct.unpack("f", struct.pack("f", math.radians(angle)))[0]
        assert _degrees(stored) == pytest.approx(angle, abs=1e-5)
    return normal


@pytest.mark.parametrize("face", ["front", "back", "top", "bottom", "left", "right"])
def test_arrays_use_the_actual_cap_not_the_bounding_box(face):
    flange = _detail("Flange", face=face, finish=dict(_FINISH, rounding=0.2))
    pins = _detail("Pins", on="FLANGE", face=face, depth=0.05, count=5, span=[0.98, 0.89])
    _, base, group = _parts(pins, flange)
    assert group["count"] == 5
    right, up = (_rotate(base, axis) for axis in ((1, 0, 0), (0, 1, 0)))
    _assert_contact(base, group)
    assert sum(a * b for a, b in zip(group["step"], right)) > group["size"][0]
    for i in range(group["count"]):
        offset = [c + i * d - o for c, d, o in zip(group["location"], group["step"], base["location"])]
        corner = [(abs(sum(a * b for a, b in zip(offset, axis))) + length / 2) / (extent / 2 - base["bevel"])
                  for axis, length, extent in zip((right, up), group["size"], base["size"])]
        assert math.hypot(*corner) < 1


@pytest.mark.parametrize("host,face,pattern", [
    ("cylinder", "top", "row"), ("cylinder", "left", "column"),
    ("sphere", "front", "column"), ("sphere", "bottom", "row"), ("sphere", "right", "row"),
])
def test_convex_surface_array_touches_facets_and_turns_with_them(host, face, pattern):
    parent = _detail("Cover", shape=host)
    studs = _detail("Studs", on="Cover", face=face, span=[0.8, 0.7],
                    pattern=pattern, depth=0.04, count=5, center_uv=[0.57, 0.6])
    _, cover, *members = _parts(studs, parent)
    assert [r["name"] for r in members] == ["Studs", "Studs_02", "Studs_03", "Studs_04", "Studs_05"]
    normals = [_assert_contact(cover, child) for child in members]
    assert math.dist(normals[0], normals[-1]) > 0.1
    for row, following in zip(members, members[1:]):
        assert math.dist(row["location"], following["location"]) > row["size"][pattern == "column"]


def test_cross_axis_cylinder_array_retains_its_single_linear_step():
    _, cover, group = _parts(_detail("Drum"), _detail("Brackets", on="Drum", face="right",
                                                       count=3, vertical="top", span=[0.5, 0.2]))
    assert group["count"] == 3
    assert group["step"] == pytest.approx([0, 0.8 * 0.5 / 3, 0])
    _assert_contact(cover, group)


def test_descendants_inherit_the_tilt_of_a_curved_mount():
    _, shell, pivot, label = _parts(
        _detail("Label", on="Pivot", depth=0.03), _detail("Shell", shape="sphere"),
        _detail("Pivot", on="Shell", depth=0.05, span=[0.16, 0.21], center_uv=[0.3, 0.7]))
    normal = _assert_contact(shell, pivot)
    assert normal[0] < 0 and normal[2] > 0
    assert _assert_contact(pivot, label) == pytest.approx(normal)


def test_curved_mount_rejects_ambiguous_parents_and_hidden_faces():
    marker = _detail("Marker", on="Wheel")
    with pytest.raises(ValueError, match="single box"):
        _parts(_detail("Wheel", count=2), marker)
    with pytest.raises(ValueError, match="single box"):
        _parts(_detail("Wheel", shape="torus"), marker)
    with pytest.raises(ValueError, match="hidden"):
        _parts(_detail("Wheel"), dict(marker, face="back"))
    with pytest.raises(ValueError, match="center_uv"):
        _parts(_detail("Wheel"), dict(marker, center_uv=[0, 1.1]))
    with pytest.raises(ValueError, match="conflicts"):
        _parts(_detail("Wheel", shape="sphere"), dict(marker, count=3), _detail("Marker_02"))
