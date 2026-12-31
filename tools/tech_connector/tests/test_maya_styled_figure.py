"""Maya's portable figure contract and geometry checks run without any host."""
from types import SimpleNamespace

import pytest

from blender_tools.asset_assembly import _PRIMITIVES, _unit_mesh
from blender_tools.figure_profiles import FIGURE_SHAPES, is_smooth_figure
from maya_tools import styled_figure as figure


@pytest.fixture
def design():
    return dict(name="Figurine", materials=[dict(name="Trim", color=[.2, .4, .8],
                                                 metallic=.08, roughness=.61, bump=.4)],
                parts=[dict(name="Arm", material="Trim", shape="limb", location=[0, 0, .3],
                            size=[.12, .13, .6])])


def test_names_cover_repeats_and_shading_nodes(design):
    design["parts"][0].update(count=2, step=[.25, 0, 0])
    names = figure._node_names(**design)
    assert set(names) == {"Figurine", "Figurine_Part_Arm_001", "Figurine_Part_Arm_001Shape",
                          "Figurine_Part_Arm_002", "Figurine_Part_Arm_002Shape", "Figurine_Mat_Trim",
                          "Figurine_Mat_Trim_SG", "Figurine_Mat_Trim_Noise", "Figurine_Mat_Trim_Bump"}


@pytest.mark.parametrize("change", [
    {"shape": "turned"}, {"shape": "box", "bevel": .02}, {"name": "Not Maya"},
    {"name": "Arm-Root"}, {"material": "Unknown"}, {"size": [1, 2, float("nan")]},
])
def test_reject_invalid_input_before_maya_import(design, change):
    design["parts"][0].update(change)
    with pytest.raises(ValueError):
        figure.build_figure(**design)


@pytest.mark.parametrize("collision", ["arm", "ArmShape", "ARMsHaPe"])
def test_reserved_names_cannot_collide_with_another_member(design, collision):
    design["parts"].append(dict(design["parts"][0], name=collision))
    with pytest.raises(ValueError, match="same Maya node name"):
        figure.validate_figure(**design)


def _mesh(shape):
    vertices, faces = _unit_mesh(shape)
    points = [SimpleNamespace(x=x * 40., y=y * 15., z=z * 62.) for x, y, z in vertices]
    counts = [len(face) for face in faces]
    indices = [i for face in faces for i in face]
    smooth = is_smooth_figure(shape) or shape in ("cone", "cylinder", "sphere", "torus")
    return SimpleNamespace(numVertices=len(points), numPolygons=len(faces), numEdges=1,
                           getPoints=lambda: points, getVertices=lambda: (counts, indices),
                           isEdgeSmooth=lambda i: smooth)


@pytest.mark.parametrize("shape", FIGURE_SHAPES + _PRIMITIVES)
def test_identify_live_unit_mesh_from_native_centimetres(shape):
    measured, size = figure._read_mesh(_mesh(shape))
    assert measured == shape
    assert size == pytest.approx([.4, .15, .62])


@pytest.mark.parametrize("defect", ["vertex", "connectivity", "normals"])
def test_same_polygon_count_is_insufficient_evidence(defect):
    mesh = _mesh("head")
    if defect == "vertex":
        mesh.getPoints()[2].y += .001
    elif defect == "connectivity":
        mesh.getVertices()[1].reverse()
    else:
        mesh.isEdgeSmooth = lambda i: False
    with pytest.raises(ValueError, match="Changed figure"):
        figure._read_mesh(mesh)
