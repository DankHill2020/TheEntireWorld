"""Offline Max boundary contracts. These use a tiny native API double, not a live session."""
from contextlib import contextmanager, nullcontext
import copy
import struct
import sys
from types import SimpleNamespace

import pytest

from max_tools import styled_figure as figures


def _native(v):
    return struct.unpack("f", struct.pack("f", v))[0]


def _point(x, y, z):
    return SimpleNamespace(x=_native(x), y=_native(y), z=_native(z))


def _matrix(x, y, z, translation):
    return SimpleNamespace(row1=x, row2=y, row3=z, row4=translation)


class _Node:
    def __init__(self, name, **fields):
        self.name = name
        self.handle = id(self)
        self.parent = self.material = None
        self.modifiers = []
        self.children = []
        self.isHidden, self.renderable = False, True
        self.transform = _matrix(_point(1, 0, 0), _point(0, 1, 0), _point(0, 0, 1), _point(0, 0, 0))
        self.__dict__.update(fields)

    @property
    def objectTransform(self):
        return self.transform


class _Runtime:
    Point3, Matrix3 = staticmethod(_point), staticmethod(_matrix)
    units = SimpleNamespace(decodeValue=lambda unit: {"1m": 100.}[unit])
    sceneMaterials = ()
    getVert = staticmethod(lambda mesh, i: mesh.vertices[i-1])
    getFace = staticmethod(lambda mesh, i: mesh.faces[i-1])
    getFaceSmoothGroup = staticmethod(lambda mesh, i: mesh.groups[i])
    setFaceSmoothGroup = staticmethod(lambda mesh, i, group: mesh.groups.__setitem__(i, group))
    Color = staticmethod(lambda r, g, b: SimpleNamespace(r=_native(r), g=_native(g), b=_native(b)))
    update = staticmethod(lambda node: None)
    isKindOf = staticmethod(lambda obj, cls: isinstance(obj, cls))

    def __init__(self):
        self.objects = [_Node("Existing")]
        self.selection = self.objects.copy()

    class Noise(SimpleNamespace):
        pass

    class Physical_Material(SimpleNamespace):
        base_weight = 1
        transparency = emission = 0
        base_color_map = roughness_map = metalness_map = transparency_map = None
        base_weight_map = cutout_map = emission_map = emit_color_map = bump_map = None

    class Point(_Node):
        pass

    def mesh(self, name, vertices, faces):
        node = _Node(name, vertices=vertices, faces=faces, groups={},
                     numverts=len(vertices), numfaces=len(faces))
        self.objects.append(node)
        self.selection = [node]
        return node

    def select(self, previous):
        self.selection = previous.copy()

    def setUserPropBuffer(self, root, buffer):
        self.objects.append(root)
        root.metadata = buffer

    def getUserPropVal(self, root, key, *, asString):
        assert asString
        return root.metadata.removeprefix(key + " = ")

    def snapshotAsMesh(self, node):
        return node

    def isValidNode(self, node):
        return node in self.objects

    def delete(self, node):
        self.objects.remove(node)


@pytest.fixture
def native(monkeypatch):
    runtime = _Runtime()
    # Derive membership from assigned parents, as Max does.
    monkeypatch.setattr(_Runtime.Point, "children",
                        property(lambda root: [n for n in runtime.objects if n.parent is root],
                                 lambda root, children: None), raising=False)

    @contextmanager
    def undo(enabled, label):
        assert enabled and label
        try:
            yield
        except Exception:
            # pymxs swallows the exception. Simulate a partial rollback.
            runtime.selection = runtime.objects[:1]
            if len(runtime.objects) > 1:
                runtime.objects.pop()

    monkeypatch.setitem(sys.modules, "pymxs", SimpleNamespace(
        runtime=runtime, undo=undo, redraw=nullcontext, animate=nullcontext))
    return runtime


def _parts():
    return {"name": "Figure", "materials": [
        dict(name="Color", metallic=.24, roughness=.88, color=[.2, .321, .4], bump=.16)],
        "parts": [dict(name="Appendage", material="Color", shape="tuft", size=[.43, .12, .15],
                       location=[-.80, .02, 2], rotation=[20, 226, 0], count=2, step=[1.6, 0, 0])]}


def test_independent_max_inspection_in_meters(native):
    params = _parts()
    result = figures.build_figure(**params)
    assert [n.name for n in native.selection] == ["Existing"]
    assert native.objects[1].transform.row4.z == 200
    assert result["materials"] == params["materials"] and result["parts"] == params["parts"]
    assert result["object_count"] == 2 and result["part_count"] == 1
    # Source mutation cannot affect the saved params or supply the observations.
    params["parts"].clear()
    assert figures.inspect_figure("Figure") == result
    node = native.objects[1]
    node.material.roughness = .51
    assert figures.inspect_figure("Figure")["materials"][0]["roughness"] == .51
    node.transform.row4.x += 10
    report = figures.inspect_figure("Figure")
    assert report["parts"][0]["location"][0] == -.70
    assert report["parts"][0]["step"][0] == 1.50


@pytest.mark.parametrize("corrupt", [
    "deleted", "vertex", "winding", "smooth", "hidden", "scale", "texture", "label"])
def test_native_readback_rejects_unsupported_changes(native, corrupt):
    figures.build_figure(**_parts())
    mesh = native.objects[1]
    if corrupt == "deleted":
        native.objects.remove(mesh)
    elif corrupt == "vertex":
        mesh.vertices[12].y += .2
    elif corrupt == "winding":
        vertex = mesh.faces[0]
        vertex.x, vertex.y = vertex.y, vertex.x
    elif corrupt == "smooth":
        mesh.groups[1] = 0
    elif corrupt == "hidden":
        mesh.isHidden = True
    elif corrupt == "scale":
        mesh.transform.row1.x += .1
    elif corrupt == "texture":
        mesh.material.bump_map_on = False
    elif corrupt == "label":
        root = mesh.parent
        root.metadata = root.metadata.replace('"Appendage"', '"Detached"')
    with pytest.raises(ValueError):
        figures.inspect_figure("Figure")


def test_native_failure_reaches_caller_even_when_undo_swallows_it(native, monkeypatch):
    existing = native.objects.copy()

    def fail_on_update(node):
        raise RuntimeError("Could not update mesh")
    monkeypatch.setattr(native, "update", fail_on_update)
    with pytest.raises(RuntimeError, match="Could not update mesh"):
        figures.build_figure(**_parts())
    assert native.objects == existing == native.selection


def test_max_name_collisions_and_bevels_fail_before_writing(native):
    params = _parts()
    native.objects[0].name = "FIGURE.artist"
    with pytest.raises(ValueError, match="namespace"):
        figures.build_figure(**params)
    invalid = copy.deepcopy(params)
    invalid["parts"][0].update(shape="box", bevel=.01)
    with pytest.raises(ValueError, match="bevel"):
        figures.build_figure(**invalid)
    assert len(native.objects) == 1


def test_readback_rolls_back_if_host_did_not_set_the_requested_material(native, monkeypatch):
    original = figures._material

    def muted(rt, key, data, units):
        material = original(rt, key, data, units)
        material.metalness = 0
        return material

    monkeypatch.setattr(figures, "_material", muted)
    with pytest.raises(ValueError, match="readback mismatch"):
        figures.build_figure(**_parts())
    assert native.objects == native.selection
    assert [node.name for node in native.objects] == ["Existing"]


@pytest.mark.parametrize("angle", [[20, 226, 0], [26, -90, 37], [-180, 90, -5],
                                   [123.456, 32.02, -150.4], [360, -25, 91]])
def test_measured_max_rotation_retains_euler_branch(angle):
    axes = [tuple(_native(x) for x in row) for row in figures._basis(angle)]
    measured = figures._rotation(axes, figures._angle_branch(angle))
    assert measured == pytest.approx(angle, rel=0, abs=1e-5)
    changed = figures._rotation(figures._basis([angle[0], angle[1], angle[2] + 1]),
                                figures._angle_branch(angle))
    assert changed[2] == pytest.approx(angle[2] + 1, rel=0, abs=1e-5)


@pytest.mark.parametrize("kind,preset", [("character", "plush"), ("creature", "low_poly")])
def test_full_shared_figure_geometry_round_trips_through_max_boundary(native, kind, preset):
    from tech_connector.services.prompt.figure_design import figure_parameters

    anatomy = dict(build="slim", pose="stride", ears="long", horns=True, scarf=True,
                   tail="plume", wings=True)
    if kind == "character":
        anatomy.update(hair="bob", outfit="jacket")
    else:
        anatomy.update(snout="beak", markings="stripes", crest=True)
    design = dict(name="Scout", kind=kind, form=anatomy, style={"preset": preset})
    params = figure_parameters(design)
    report = figures.build_figure(**params)
    assert report["parts"] == params["parts"]
    assert report["materials"] == params["materials"]
    assert report["vertices"] > 1000 and report["polygons"] > 1000
    assert len(native.objects) == report["object_count"] + 2
