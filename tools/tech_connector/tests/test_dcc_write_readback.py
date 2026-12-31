"""Exercise host readbacks and restart contracts with offline, mutable scene doubles."""

import json
import sys
from types import SimpleNamespace

import pytest

from tech_connector.game_engine.integration.dcc_operation_service import (
    registered_dcc_operation,
    validate_dcc_operation_arguments,
)
from tech_connector.services.prompt.prompt_dispatch_service import _direct_observations
from tech_connector.services.submission_recovery import recovery_readers
from tech_connector.services.task_graph import TaskGraph


WRITES = {
    "maya": (
        "scene.create_locator scene.create_control modeling.create_primitive animation.set_key "
        "material.create material.set_color material.assign skin.bind skin.add_influence "
        "skin.remove_influence skin.set_weights constraints.create rigging.repair_skin_from_poses maya.adjust_facial_control_rig"
    ),
    "blender": (
        "rigging.rig_mesh_chain animation.animate_from_movie_track animation.animate_chain_from_movie_tracks "
        "rigging.undo_shape_key_propagation rigging.undo_bone_rename animation.undo_key_duplicate "
        "mesh.image_to_relief pipeline.process_meshes_for_transfer rigging.build_control_rig_from_import "
        "animation.track_video_markers animation.animate_from_video_marker blender.clean_animation animation.bake"
    ),
    "3dsmax": "mesh.create_box mesh.apply_modifier material.assign material.create animation.set_key",
    "motionbuilder": "character.create_character",
    "houdini": "node.create material.create material.assign geometry.import",
    "godot": "scene.select_node scene.create_node scene.set_transform",
    "unity": "assets.import_fbx material.create material.assign scene.add_prefab prefab.create",
    "gimp": "image.convert_batch texture.pack_pbr",
    "substance_painter": "textures.export",
}


@pytest.mark.parametrize("host,key", [(h, k) for h, keys in WRITES.items() for k in keys.split()])
def test_recovery_only_accepts_same_target_session_and_all_measurements(host, key):
    spec = registered_dcc_operation(host, key)
    samples = {
        "name": "Head", "primitive_type": "cube", "attribute": "translateX", "value": 5.0,
        "constraint_type": "parent", "targets": ["Driver", "Pivot"], "driven": "Target",
        "armatures": ["Skeleton"], "armature": "Skeleton", "action": "Run", "frame_range": [1, 25],
        "start_frame": 1, "end_frame": 30, "object_names": ["Skeleton"],
        "controls": {"Brow.translateY": .25},
        "poses": [{"name": "Pose", "rotations": {"Elbow": [12, 0, 0]}}],
        "markers": {"mark": [100, 10, 40]}, "marker_rgb": [100, 10, 40],
        "frame": 12, "weight": 0.5, "position": [1, 2, 3], "nodes": ["Prop", "Other"],
        "objects": ["Hero", "Cloth"], "files": ["tex.png"], "color": [1, 0, 1],
        "components": ["mesh.vtx[1:4]"], "influences": ["Root", "Spine"],
        "track_names": ["A", "B"], "bone_names": ["Shoulder"], "parameters": {"angle": 30},
    }
    params = {param: samples.get(param, param) for param in spec.required}
    params.update({k: samples[k] for k in spec.optional if k in samples})
    if key == "maya.adjust_facial_control_rig":
        params["frame_range"] = [12, 12]
    edit = {"type": "execute_dcc", "id": "edit", "args": {
        "host": host, "operation": key, "params": params, "session_port": 7067,
    }}
    actions = _direct_observations([edit], "")
    assert len(actions) == 2
    query = actions[-1]
    args = query["args"]
    assert query["type"] == "query_dcc"
    assert not registered_dcc_operation(host, args["operation"]).mutates_project
    assert not validate_dcc_operation_arguments(host, args["operation"], args["params"], explicit_target=True)
    assert all(c["path"] not in {"result.ok", "result.success"} for c in query["expected_outcomes"])

    def after_restart():
        return list(recovery_readers(TaskGraph(actions), "edit", {}))

    assert after_restart() == [query]
    args["session_port"] += 1
    assert not after_restart()
    args["session_port"] -= 1
    target = spec.inspection["identity_params"][0]
    old = args["params"][target]
    args["params"][target] = "Different"
    assert not after_restart()
    args["params"][target] = old
    query["expected_outcomes"].pop()
    assert not after_restart()


def test_gimp_reopens_pixels_and_detects_swapped_channels_and_replaced_output(tmp_path):
    image = pytest.importorskip("PIL.Image")
    from tech_connector.bridges.gimp.gimp_bridge import GimpBridge

    bridge = GimpBridge()
    files = [str(tmp_path / f"{channel}.png") for channel in ("roughness", "metallic", "ao")]
    for path, value in zip(files, (10, 40, 70)):
        image.new("L", (3, 4), value).save(path)
    output = str(tmp_path / "pack.png")
    params = dict(zip(("roughness_path", "metallic_path", "ao_path"), files), output_path=output)
    image.new("RGB", (3, 4), (10, 40, 70)).save(output)
    ok, result = bridge.execute_command("inspect_packed_channels", params)
    assert ok and json.loads(result)["matched_channels"] == ["roughness", "metallic", "ao"]
    image.new("RGB", (3, 4), (40, 10, 70)).save(output)
    assert not bridge.execute_command("inspect_packed_channels", params)[0]
    destination = tmp_path / "roughness.bmp"
    image.new("L", (3, 4), 10).save(destination)
    convert = {"files": files[:1], "target_format": "bmp"}
    assert bridge.execute_command("inspect_conversions", convert)[0]
    image.new("L", (3, 4), 12).save(destination)
    assert not bridge.execute_command("inspect_conversions", convert)[0]


def test_skin_weight_reader_detects_mismatches_hidden_by_an_average(monkeypatch):
    from maya_tools import operation_readback as reader

    values = {"Shape.vtx[0]": .3, "Shape.vtx[1]": .7}
    cmds = SimpleNamespace(
        ls=lambda node, **kw: [node], nodeType=lambda _: "mesh",
        polyEvaluate=lambda *a, **kw: 2, skinPercent=lambda cluster, vertex, **kw: values[vertex],
    )
    monkeypatch.setitem(sys.modules, "maya", SimpleNamespace(cmds=cmds))
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    monkeypatch.setattr(reader, "_skin", lambda c, m: ("Shape", "Skin", ["Joint"]))
    assert reader.inspect_weights("Shape", "Joint", ["Shape.vtx[0:1]"]) == {
        "minimum": .3, "maximum": .7, "vertex_count": 2,
    }
    for components in ([], ["Other.vtx[1]"], ["Shape.vtx[2]"], ["Shape.vtx[1]"] * 2):
        with pytest.raises(ValueError):
            reader.inspect_weights("Shape", "Joint", components)


def test_max_reader_rejects_same_name_and_checks_actual_stack(monkeypatch):
    from max_tools import operations

    mod = SimpleNamespace(angle=15)
    node = SimpleNamespace(name="A", modifiers=[mod])
    runtime = SimpleNamespace(objects=[node], classOf=lambda value: "Bend")
    monkeypatch.setattr(operations, "_runtime", lambda: runtime)
    result = operations.inspect_modifier("A", "Bend", {"angle": 55})
    assert result["parameters"] == {"angle": 15}
    node.modifiers.append(mod)
    with pytest.raises(ValueError):
        operations.inspect_modifier("A", "Bend")
    runtime.objects.append(node)
    with pytest.raises(ValueError):
        operations.inspect_box("A")


def test_blender_reader_checks_each_key_and_playback_rate(monkeypatch):
    from blender_tools import animation, creator_assets

    markers = [SimpleNamespace(frame=i, co=(i, i), mute=False) for i in (1, 2)]
    trackers = SimpleNamespace(tracks={"A": SimpleNamespace(markers=markers)})
    clip = SimpleNamespace(size=(400, 200), fps=24, tracking=SimpleNamespace(objects=[trackers]))
    obj = SimpleNamespace(parent=None, constraints=[])
    scene = SimpleNamespace(frame_start=3, render=SimpleNamespace(fps=48, fps_base=1), objects={"X": obj})
    bpy = SimpleNamespace(data=SimpleNamespace(movieclips={"Source": clip}), context=SimpleNamespace(scene=scene))
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    keys = [SimpleNamespace(co=(t, 0)) for t in (3, 5)]
    curves = [
        SimpleNamespace(data_path="location", array_index=i, mute=False, keyframe_points=keys,
                        evaluate=lambda frame, v=v: 5 + (frame - 3) * v / 2)
        for i, v in enumerate([1, 0, .5])
    ]
    monkeypatch.setattr(animation, "active_action_curves", lambda o: curves)
    assert creator_assets.inspect_marker_motion("Source", "A", "X")["motion_mismatches"] == 0
    curves[2].evaluate = lambda frame: 0
    assert creator_assets.inspect_marker_motion("Source", "A", "X")["motion_mismatches"] == 1
    keys.pop()
    with pytest.raises(ValueError):
        creator_assets.inspect_marker_motion("Source", "A", "X")


@pytest.fixture
def houdini_export(houdini_materials, tmp_path):
    """A SOP supporting independent frame cooks, serialization and a fresh reader."""
    from contextlib import nullcontext
    from pathlib import Path
    from houdini_tools.geometry import export_file

    hou = sys.modules['hou']
    host = houdini_materials
    host.target = tmp_path / 'river.bgeo.sc'
    host.stage = None
    host.frame = 45.25
    host.times, host.samples, host.saves, host.opens = [], [], [], []
    host.source = {'P': [0., 0., 0., 1., 0., 0., 0., 1., 0.],
                   'prims': [['Polygon', True, [0, 1, 2]]]}
    host.after_save = lambda: None
    host.after_read = lambda: None
    host.change = lambda data: None
    host.adjust = lambda data: None

    def set_frame(value):
        host.times.append(value)
        host.frame = value

    class Primitive:
        def __init__(self, item):
            self.kind, self.closed, self.order = item

        def type(self):
            return SimpleNamespace(name=lambda: self.kind)

        def isClosed(self):
            return self.closed

        def vertices(self):
            return [SimpleNamespace(point=lambda i=i: SimpleNamespace(number=lambda: i)) for i in self.order]

    class Geometry:
        def __init__(self, data=None):
            self.data = data if data is not None else {'P': [], 'prims': []}

        def intrinsicValue(self, name):
            prims = self.data['prims']
            return {'pointcount': len(self.data['P']) // 3,
                    'primitivecount': len(prims), 'vertexcount': sum(len(p[2]) for p in prims)}[name]

        def pointFloatAttribValuesAsString(self, attr):
            from array import array
            return array('f', self.data[attr]).tobytes()

        def iterPrims(self):
            return iter(Primitive(item) for item in self.data['prims'])

        def saveToFile(self, path):
            host.stage = Path(path)
            host.saves.append(self)
            payload = json.loads(json.dumps(self.data))
            host.change(payload)
            host.stage.write_text(json.dumps(payload))
            host.after_save()

        def loadFromFile(self, path):
            host.opens.append(self)
            self.data = json.loads(Path(path).read_text())
            host.after_read()

    def sample(frame):
        host.samples.append(frame)
        data = json.loads(json.dumps(host.source))
        if data['P']:
            data['P'][0] = float(frame)
        host.adjust(data)
        return Geometry(data)

    hou.Geometry, hou.frame, hou.setFrame = Geometry, lambda: host.frame, set_frame
    hou.undos = SimpleNamespace(disabler=nullcontext)
    host.a.geometryAtFrame = sample
    host.a.geometry = lambda: sample(host.frame)
    host.run = lambda frame=8: export_file('/obj/a', str(host.target), frame)
    return host


@pytest.mark.parametrize('active', [8, 45.25])
def test_houdini_export_reads_actual_geometry_and_never_moves_the_timeline(houdini_export, active):
    host = houdini_export
    host.frame = active
    result = host.run()
    assert result == {'ok': True, 'node_path': '/obj/a', 'filepath': str(host.target), 'frame': 8}
    assert len(host.samples) >= 2 and set(host.samples) == {8}
    assert json.loads(host.target.read_text())['P'][0] == 8.
    assert host.frame == active and not host.times
    assert len(host.opens) == len(host.saves) == 1 and host.opens[0] is not host.saves[0]
    assert host.stage.name == host.target.name and host.stage != host.target
    assert list(host.target.parent.iterdir()) == [host.target]


@pytest.mark.parametrize('direction', ['source', 'artifact'])
@pytest.mark.parametrize('edit', ['point', 'order', 'kind', 'open', 'invalid', 'nan', 'empty', 'incomplete'])
def test_houdini_export_rejects_wrong_native_evidence(houdini_export, direction, edit):
    host = houdini_export

    def change(data):
        prim = data['prims'][0]
        if edit == 'point':
            data['P'][1] += 1
        elif edit == 'order':
            prim[2].reverse()
        elif edit == 'kind':
            prim[0] = 'NURBS'
        elif edit == 'open':
            prim[1] = False
        elif edit == 'invalid':
            prim[2][-1] = 3
        elif edit == 'nan':
            data['P'][1] = float('nan')
        elif edit == 'empty':
            data.update(P=[], prims=[])
        elif edit == 'incomplete':
            data['P'].pop()

    if direction == 'source':
        host.after_read = lambda: change(host.source)
    else:
        host.change = change
    with pytest.raises((ValueError, RuntimeError)):
        host.run()
    assert not host.times and not host.target.exists()


@pytest.mark.parametrize('stage', ['save', 'read'])
@pytest.mark.parametrize('change', ['replace', 'take', 'timeline', 'interrupt', 'target', 'sidecar'])
def test_houdini_export_interruptions_never_overwrite_other_writers(houdini_export, stage, change):
    host = houdini_export

    def edit():
        if change == 'replace':
            host.make('/obj/a')
        elif change == 'take':
            host.take = object()
        elif change == 'timeline':
            host.frame = 104
        elif change == 'interrupt':
            raise KeyboardInterrupt
        elif change == 'target':
            host.target.write_bytes(b'artist')
        elif change == 'sidecar':
            (host.stage.parent / 'material').write_bytes(b'other')

    setattr(host, 'after_' + stage, edit)
    with pytest.raises(KeyboardInterrupt if change == 'interrupt' else (RuntimeError, OSError, ValueError)):
        host.run()
    if change == 'target':
        assert host.target.read_bytes() == b'artist'
    else:
        assert not host.target.exists()
    if change == 'sidecar':
        assert (host.stage.parent / 'material').read_bytes() == b'other'
    assert host.frame == (104 if change == 'timeline' else 45.25) and not host.times


def test_houdini_export_requires_a_free_path_before_sampling(houdini_export):
    host = houdini_export
    host.target.write_bytes(b'previous')
    with pytest.raises(FileExistsError):
        host.run()
    assert host.target.read_bytes() == b'previous' and not host.samples and not host.times


def test_houdini_export_avoids_legacy_global_frame_setters(houdini_export):
    host = houdini_export
    del host.a.geometryAtFrame
    with pytest.raises((ValueError, RuntimeError)):
        host.run()
    assert not host.times and not host.target.exists()
    host.frame = 8
    assert host.run()['ok'] and not host.times


def test_houdini_export_rechecks_stage_after_file_readback(houdini_export):
    host = houdini_export
    host.after_read = lambda: host.stage.write_bytes(b'changed')
    with pytest.raises((RuntimeError, OSError, ValueError)):
        host.run()
    assert host.stage.read_bytes() == b'changed'
    assert not host.target.exists()


def test_houdini_export_nested_callback_cannot_publish_a_second_output(houdini_export):
    host = houdini_export
    calls = []

    def nested():
        calls.append('attempt')
        if len(calls) == 1:
            with pytest.raises(RuntimeError, match='in progress'):
                host.run()

    host.after_read = nested
    assert host.run()['ok']
    assert calls == ['attempt'] and len(host.saves) == 1


@pytest.mark.parametrize('side', ['source', 'read'])
@pytest.mark.parametrize('fault', ['count', 'index', 'vertex_count', 'point_count', 'closed'])
def test_houdini_export_requires_complete_topology_evidence(houdini_export, side, fault, monkeypatch):
    host = houdini_export
    geometry = sys.modules['hou'].Geometry
    original = geometry.intrinsicValue
    prims = geometry.iterPrims

    def applies(value):
        return (value in host.opens) == (side == 'read')

    def counts(value, key):
        total = original(value, key)
        if applies(value) and (fault, key) in (('count', 'primitivecount'), ('vertex_count', 'vertexcount'),
                                             ('point_count', 'pointcount')):
            return total + 1
        return total

    def primitives(value):
        for prim in prims(value):
            if applies(value) and fault == 'index':
                prim.order[0] = True
            if applies(value) and fault == 'closed':
                prim.isClosed = None
            yield prim

    monkeypatch.setattr(geometry, 'intrinsicValue', counts)
    monkeypatch.setattr(geometry, 'iterPrims', primitives)
    with pytest.raises(RuntimeError):
        host.run()
    assert not host.target.exists() and not host.times
    if side == 'source':
        assert not host.saves


@pytest.mark.parametrize('fault', ['return_cached', 'empty', 'unreadable', 'missing', 'ignored', 'wrong_name'])
def test_houdini_export_never_counts_a_save_receipt_as_proof(houdini_export, fault, monkeypatch):
    host = houdini_export
    hou = sys.modules['hou']
    if fault == 'return_cached':
        cached = hou.Geometry
        monkeypatch.setattr(hou, 'Geometry', lambda: cached(host.saves[0].data))
    elif fault == 'empty':
        host.after_save = lambda: host.stage.write_bytes(b'')
    elif fault == 'unreadable':
        host.after_save = lambda: host.stage.write_bytes(b'taken over')
    elif fault == 'missing':
        host.after_save = lambda: host.stage.unlink()
    elif fault == 'ignored':
        monkeypatch.setattr(hou.Geometry, 'loadFromFile', lambda *_: None)
    elif fault == 'wrong_name':
        host.after_save = lambda: host.stage.rename(host.stage.with_name('other.bgeo'))
    with pytest.raises((ValueError, RuntimeError, OSError)):
        host.run()
    assert not host.target.exists()
    if fault == 'unreadable':
        assert host.stage.read_bytes() == b'taken over'


@pytest.mark.parametrize('phase', ['after_save', 'after_read'])
def test_houdini_export_never_removes_a_replaced_directory(houdini_export, phase):
    host = houdini_export

    def take_over():
        host.stage.parent.rename(host.target.parent / 'moved')
        host.stage.parent.mkdir()
        host.stage.write_bytes(b'artist file')

    setattr(host, phase, take_over)
    with pytest.raises(RuntimeError, match='directory'):
        host.run()
    assert host.stage.read_bytes() == b'artist file'
    assert not host.target.exists()


@pytest.mark.parametrize('phase', ['before', 'after', 'after_same_bytes', 'after_cancel'])
def test_houdini_export_handles_publication_races_without_blind_cleanup(houdini_export, phase, monkeypatch):
    from tech_connector.services.project_edit import publication
    host = houdini_export
    publish = publication._publish_if_vacant
    expected = []

    def race(staged, target):
        original = staged.read_bytes()
        if phase == 'before':
            target.write_bytes(b'artist')
        publish(staged, target)
        if phase == 'after_cancel':
            expected.append(original)
            raise KeyboardInterrupt
        artist = original if phase == 'after_same_bytes' else b'artist'
        expected.append(artist)
        target.rename(target.with_name('published'))
        target.write_bytes(artist)

    monkeypatch.setattr(publication, '_publish_if_vacant', race)
    with pytest.raises(KeyboardInterrupt if phase == 'after_cancel' else (RuntimeError, OSError)):
        host.run()
    assert host.target.read_bytes() == (b'artist' if phase == 'before' else expected[0])
    with pytest.raises(FileExistsError):
        host.run()
    assert len(host.saves) == 1


@pytest.mark.parametrize('phase', ['after_save', 'after_read'])
def test_houdini_export_notices_transient_frame_changes_before_more_host_work(houdini_export, phase):
    host = houdini_export
    if phase == 'after_save':
        host.after_save = lambda: setattr(host, 'frame', 53)
        host.after_read = lambda: setattr(host, 'frame', 45.25)
    else:
        host.after_read = lambda: setattr(host, 'frame', 53)
    with pytest.raises(RuntimeError):
        host.run()
    assert not host.target.exists() and host.frame == 53
    assert not host.times and len(host.samples) == 1
    assert len(host.opens) == (phase == 'after_read')


@pytest.mark.parametrize('during', ['save', 'reload', 'publish'])
def test_houdini_export_never_claims_a_shared_file(houdini_export, monkeypatch, during):
    from tech_connector.services.project_edit import publication

    host = houdini_export
    peer = host.target.with_name('editor-copy.bgeo.sc')
    import os

    def link():
        os.link(host.stage, peer)

    if during == 'save':
        host.after_save = link
    elif during == 'reload':
        host.after_read = link
    else:
        commit = publication._publish_if_vacant

        def publish(stage, target):
            commit(stage, target)
            os.link(target, peer)

        monkeypatch.setattr(publication, '_publish_if_vacant', publish)
    with pytest.raises(RuntimeError):
        host.run()
    assert peer.is_file()
    assert host.target.exists() == (during == 'publish')
    assert json.loads(peer.read_text())['P'][0] == 8.


@pytest.mark.parametrize('when', ['initial', 'recheck'])
@pytest.mark.parametrize('edit', ['timeline', 'take', 'replace'])
def test_houdini_export_checks_the_owner_across_frame_cooks(houdini_export, when, edit):
    host = houdini_export

    def change(data):
        if (when == 'initial') == (len(host.samples) == 1):
            if edit == 'timeline':
                host.frame = 23.
            elif edit == 'take':
                host.take = object()
            else:
                host.make('/obj/a')

    host.adjust = change
    with pytest.raises(RuntimeError):
        host.run()
    assert len(host.saves) == (when == 'recheck')
    assert not host.target.exists() and not host.times


@pytest.mark.parametrize('frame', [True, 3.75, float('nan'), '19'])
def test_houdini_export_does_not_convert_or_truncate_frames(houdini_export, frame):
    host = houdini_export
    with pytest.raises(ValueError):
        host.run(frame)
    assert not host.times and not host.samples and not host.target.exists()


def test_houdini_export_point_set_does_not_require_faces(houdini_export):
    host = houdini_export
    host.source['prims'] = []
    assert host.run()['ok']
    assert json.loads(host.target.read_text())['prims'] == []


def test_houdini_export_refuses_opaque_primitives_with_no_direct_topology(houdini_export):
    host = houdini_export
    host.source['prims'] = [['PackedGeometry', True, [0]]]
    with pytest.raises(RuntimeError):
        host.run()
    assert not host.saves and not host.target.exists()


@pytest.fixture
def houdini_materials(monkeypatch):
    """Mutable Houdini-style scene with native identities and callbacks during setters."""
    from houdini_tools import operations

    host = SimpleNamespace(nodes={}, writes=[], take=object(), callback=lambda *_: None)

    class Node:
        def __init__(self, path, material=None):
            self._path = path
            self.slot = Slot(self, material) if material is not None else None
            self.gain = Slot(self, 0.5, 'gain')
            host.nodes[path] = self

        def path(self):
            return self._path

        def sessionId(self):
            return id(self)

        def parm(self, name):
            return self.slot if name == 'shop_materialpath' else self.gain if name == 'gain' else None

        def node(self, path):
            return host.nodes.get(path)

    class Slot:
        def __init__(self, owner, value, name='shop_materialpath'):
            self.owner = owner
            self.label = name
            self.value = value
            self.link = self
            self.keys = []
            self.locked = self.pending = self.animated = False
            self.read = lambda: self.value
            self.resolve = lambda: host.nodes.get(self.value)

        def node(self):
            return self.owner

        def name(self):
            return self.label

        def tuple(self):
            return (self,)

        def eval(self):
            return self.read()

        def evalAsString(self):
            return self.read()

        def evalAsNode(self):
            return self.resolve()

        def unexpandedString(self):
            return self.value

        def getReferencedParm(self):
            return self.link

        def keyframes(self):
            return self.keys

        def isLocked(self):
            return self.locked

        def isPending(self):
            return self.pending

        def isTimeDependent(self):
            return self.animated

        def set(self, value, *, follow_parm_reference=True):
            target = self.link if follow_parm_reference else self
            host.writes.append((target, value, follow_parm_reference))
            target.value = value
            host.callback(target, value)

    Node('/mat/new')
    Node('/mat/old')
    Node('/mat/artist')
    host.make = Node
    host.a = Node('/obj/a', '/mat/old')
    host.b = Node('/obj/b', '')
    host.c = Node('/obj/c', '/mat/new')
    root = host.take
    monkeypatch.setitem(sys.modules, 'hou', SimpleNamespace(
        node=host.nodes.get, takes=SimpleNamespace(currentTake=lambda: host.take, rootTake=lambda: root)))
    host.set_gain = lambda value: operations.node_set_parm('/obj/a', 'gain', value)
    host.assign = lambda: operations.material_assign('/mat/new', nodes=['/obj/a', '/obj/b', '/obj/c'])
    host.inspect = lambda: operations.inspect_material_assignment('/obj/a', '/mat/new')
    return host


def test_houdini_material_assignment_reads_the_real_target_and_skips_owned_values(houdini_materials):
    host = houdini_materials
    assert host.inspect()['value'] == '/mat/old'
    assert host.assign()['nodes'] == ['/obj/a', '/obj/b', '/obj/c']
    assert host.inspect() == {'value': '/mat/new', 'parm_name': 'shop_materialpath', 'node_path': '/obj/a'}
    assert host.assign()['ok']
    assert host.writes == [(host.a.slot, '/mat/new', False), (host.b.slot, '/mat/new', False)]
    host.a.slot.value = '/mat/artist'
    assert host.inspect()['value'] == '/mat/artist'


@pytest.mark.parametrize('defect', ['missing', 'slot', 'keyed', 'linked', 'animated', 'pending', 'locked',
                                    'expression', 'wrong_owner', 'no_take'])
def test_houdini_material_preflights_every_destination(houdini_materials, defect):
    host = houdini_materials
    if defect == 'missing':
        del host.nodes['/obj/b']
    elif defect == 'slot':
        host.b.slot = None
    elif defect == 'keyed':
        host.b.slot.keys = [object()]
    elif defect == 'linked':
        host.b.slot.link = host.a.slot
    elif defect == 'expression':
        host.b.slot.value = '$MATERIAL'
        host.b.slot.read = lambda: '/mat/old'
    elif defect == 'wrong_owner':
        host.b.slot.owner = host.c
    elif defect == 'no_take':
        host.take = None
    else:
        setattr(host.b.slot, defect, True)
    with pytest.raises((KeyError, ValueError, RuntimeError)):
        host.assign()
    assert not host.writes


@pytest.mark.parametrize('fail_at', [1, 2])
@pytest.mark.parametrize('cause', [ConnectionError, KeyboardInterrupt])
def test_houdini_material_interruption_restores_only_owned_slots(houdini_materials, fail_at, cause):
    host = houdini_materials

    def interrupt(*_):
        if len(host.writes) == fail_at:
            raise cause('Interrupted after commit')

    host.callback = interrupt
    with pytest.raises(cause):
        host.assign()
    assert [n.slot.value for n in (host.a, host.b, host.c)] == ['/mat/old', '', '/mat/new']
    assert len(host.writes) == fail_at * 2
    assert host.assign()['ok']


@pytest.mark.parametrize('edit', ['prior', 'next', 'noop', 'same_value', 'redirect', 'replace', 'replace_parm',
                                 'replace_material', 'replace_previous', 'take'])
def test_houdini_material_rollback_preserves_concurrent_edits(houdini_materials, edit):
    host = houdini_materials
    original = host.a.slot

    def callback(slot, value):
        if len(host.writes) != 1:
            return
        if edit == 'prior':
            slot.value = '/mat/artist'
        elif edit == 'next':
            host.b.slot.value = '/mat/artist'
        elif edit == 'noop':
            host.c.slot.value = '/mat/artist'
        elif edit == 'same_value':
            host.b.slot.value = value
        elif edit == 'redirect':
            slot.link = host.b.slot
        elif edit == 'replace':
            host.make('/obj/a', value)
        elif edit == 'replace_parm':
            host.a.slot = type(slot)(host.a, value)
        elif edit == 'replace_material':
            host.make('/mat/new')
        elif edit == 'replace_previous':
            host.make('/mat/old')
            raise ConnectionError('Prior material rebound')
        elif edit == 'take':
            host.take = object()

    host.callback = callback
    with pytest.raises((ValueError, RuntimeError)):
        host.assign()
    if edit in ('next', 'noop', 'same_value'):
        assert original.value == '/mat/old'
        if edit == 'noop':
            assert host.c.slot.value == '/mat/artist' and host.b.slot.value == ''
        else:
            assert host.b.slot.value == ('/mat/new' if edit == 'same_value' else '/mat/artist')
            assert all(slot is not host.b.slot for slot, *_ in host.writes)
    else:
        assert len(host.writes) == 1
        assert host.nodes['/obj/a'].slot.value == ('/mat/artist' if edit == 'prior' else '/mat/new')


@pytest.mark.parametrize('drift', ['linked', 'dynamic', 'wrong_material', 'replaced', 'take'])
def test_houdini_material_readback_refuses_false_positive_aliases(houdini_materials, drift):
    host = houdini_materials
    host.a.slot.value = '/mat/new'
    if drift == 'linked':
        host.a.slot.link = host.c.slot
    elif drift == 'dynamic':
        host.a.slot.value = '$ALIAS'
        host.a.slot.read = lambda: '/mat/new'
    elif drift == 'wrong_material':
        host.a.slot.resolve = lambda: host.nodes['/mat/old']
    else:
        def read():
            if drift == 'take':
                host.take = object()
            else:
                host.make('/obj/a', '/mat/new')
            return '/mat/new'

        host.a.slot.read = read
    with pytest.raises((RuntimeError, ValueError)):
        host.inspect()
    assert not host.writes


def test_houdini_material_failure_during_rollback_keeps_restoring_other_targets(houdini_materials):
    host = houdini_materials

    def callback(*_):
        if len(host.writes) == 2:
            raise ConnectionError('Disconnect')
        if len(host.writes) == 3:
            raise KeyboardInterrupt()

    host.callback = callback
    with pytest.raises(KeyboardInterrupt):
        host.assign()
    assert host.a.slot.value == '/mat/old' and host.b.slot.value == ''
    assert host.assign()['ok']


@pytest.mark.parametrize('scope', ['material', 'gain'])
def test_houdini_only_edits_owned_take_overrides(houdini_materials, scope):
    host = houdini_materials
    invoke = host.assign if scope == 'material' else lambda: host.set_gain(0.)
    host.take = SimpleNamespace(parmTuples=lambda: [])
    with pytest.raises(RuntimeError, match='take'):
        invoke()
    assert not host.writes
    host.take.parmTuples = lambda: [n.slot.tuple() for n in (host.a, host.b, host.c)] + [host.a.gain.tuple()]
    assert invoke()['ok']


def test_houdini_scalar_zero_is_written_directly_and_unchanged_value_is_skipped(houdini_materials):
    host = houdini_materials
    for _ in range(2):
        assert host.set_gain(0) == {'ok': True, 'node_path': '/obj/a', 'parm': 'gain', 'value': 0}
    assert host.writes == [(host.a.gain, 0, False)]


@pytest.mark.parametrize('invalid', [None, {}, [1.], float('inf'), float('nan'), '0'])
def test_houdini_scalar_rejects_unrecoverable_parameter_input(houdini_materials, invalid):
    host = houdini_materials
    with pytest.raises(ValueError):
        host.set_gain(invalid)
    assert not host.writes


@pytest.mark.parametrize('change', ['key', 'reference', 'pending', 'locked', 'missing_id'])
def test_houdini_scalar_cannot_modify_indirect_targets(houdini_materials, change):
    host = houdini_materials
    if change == 'reference':
        host.a.gain.link = host.b.gain
    elif change == 'key':
        host.a.gain.keys = [object()]
    elif change == 'missing_id':
        host.a.sessionId = lambda: None
    else:
        setattr(host.a.gain, change, True)
    with pytest.raises((RuntimeError, ValueError)):
        host.set_gain(1)
    assert not host.writes


@pytest.mark.parametrize('change', ['cancel', 'replace', 'overwrite', 'ignore', 'redirect', 'take'])
def test_houdini_scalar_restores_only_its_own_native_value(houdini_materials, change):
    host = houdini_materials
    slot = host.a.gain

    def callback(parm, value):
        if len(host.writes) != 1:
            return
        if change == 'cancel':
            raise KeyboardInterrupt()
        if change == 'replace':
            host.make('/obj/a', '').gain.value = value
        elif change == 'overwrite':
            parm.value = 3.
        elif change == 'ignore':
            parm.value = .5
        elif change == 'redirect':
            parm.link = host.b.gain
        elif change == 'take':
            host.take = object()

    host.callback = callback
    with pytest.raises(KeyboardInterrupt if change == 'cancel' else RuntimeError):
        host.set_gain(1.)
    if change in ('cancel', 'ignore'):
        assert slot.value == .5
    elif change == 'overwrite':
        assert slot.value == 3.
    else:
        assert host.nodes['/obj/a'].gain.value == 1.
    assert host.b.gain.value == .5


def test_houdini_material_callback_cannot_reenter_through_generic_setter(houdini_materials):
    from houdini_tools import operations

    host = houdini_materials

    def callback(parm, value):
        if len(host.writes) == 1:
            with pytest.raises(RuntimeError, match='in progress'):
                operations.node_set_parm('/obj/a', 'shop_materialpath', '/mat/artist')

    host.callback = callback
    assert host.assign()['ok'] and len(host.writes) == 2


@pytest.mark.parametrize('change', ['linked', 'animated', 'keyed', 'pending', 'take', 'replace', 'drift',
                                    'missing_getter', 'missing_take', 'unknown_pending'])
def test_houdini_parameter_reader_rejects_unsupported_or_unstable_readback(houdini_materials, change):
    from houdini_tools import operations

    host = houdini_materials
    gain = host.a.gain
    if change == 'linked':
        gain.link = host.b.gain
    elif change == 'keyed':
        gain.keys = [object()]
    elif change in ('animated', 'pending'):
        setattr(gain, change, True)
    elif change == 'missing_getter':
        gain.getReferencedParm = None
    elif change == 'unknown_pending':
        gain.isPending = lambda: None
    elif change == 'missing_take':
        host.take = None
    else:
        def read():
            if change == 'replace':
                host.make('/obj/a', '')
            elif change == 'take':
                host.take = object()
            else:
                gain.value += 1.
            return gain.value

        gain.read = read
    with pytest.raises((RuntimeError, ValueError)):
        operations.inspect_parameter('/obj/a', 'gain')
    assert not host.writes


@pytest.mark.parametrize('prior, new', [(1, .5), (False, 2)])
def test_houdini_scalar_rejects_lossy_numeric_coercion_before_writing(houdini_materials, prior, new):
    host = houdini_materials
    host.a.gain.value = prior
    with pytest.raises(ValueError):
        host.set_gain(new)
    assert not host.writes


def test_houdini_parameter_accepts_direct_zero_and_read_only_locked_state(houdini_materials):
    from houdini_tools import operations

    host = houdini_materials
    host.a.gain.value = 0
    host.a.gain.locked = True
    assert operations.inspect_parameter('/obj/a', 'gain') == {'node_path': '/obj/a', 'parm_name': 'gain', 'value': 0}
    assert not host.writes


@pytest.mark.parametrize('text', ['$HIP/geo.asset', '`1 + 2`', 'frames.$F4', '${SHOT}/scene'])
def test_houdini_scalar_validates_expansions_before_editing_string_parameters(houdini_materials, text):
    host = houdini_materials
    host.a.gain.value = 'original'
    with pytest.raises(ValueError, match='literal'):
        host.set_gain(text)
    assert host.a.gain.value == 'original' and not host.writes


def test_houdini_material_readback_requires_a_resolvable_node(houdini_materials):
    from houdini_tools import operations

    host = houdini_materials
    host.a.slot.value = '/mat/missing'
    with pytest.raises(RuntimeError, match='resolv'):
        operations.inspect_parameter('/obj/a', 'shop_materialpath')
    # The broken prior reference is still a recoverable literal if it remains broken.
    assert host.assign()['ok'] and host.inspect()['value'] == '/mat/new'


def test_houdini_material_rollback_checks_for_late_edits(houdini_materials):
    host = houdini_materials

    def interrupt(*_):
        if len(host.writes) == 2:
            raise ConnectionError('Interrupted after the second write')
        if len(host.writes) == 4:
            host.b.slot.value = '/mat/artist'

    host.callback = interrupt
    with pytest.raises(RuntimeError, match='rollback could not be verified'):
        host.assign()
    assert host.a.slot.value == '/mat/old' and host.b.slot.value == '/mat/artist'


@pytest.mark.parametrize('change', ['take', 'reference', 'owner'])
def test_houdini_scalar_rechecks_owner_after_a_callback_in_the_final_read(houdini_materials, change):
    host = houdini_materials
    gain = host.a.gain
    reads = []

    def read():
        reads.append(True)
        if len(reads) == 4:
            if change == 'take':
                host.take = object()
            elif change == 'reference':
                gain.link = host.b.gain
            else:
                host.make('/obj/a', '/mat/new')
        return gain.value

    gain.read = read
    with pytest.raises(RuntimeError):
        host.set_gain(2.)
    assert not host.writes


def test_repeated_names_are_rejected_before_native_auto_renaming(monkeypatch):
    from tech_connector.bridges.maya.operation_code import maya_operation_code
    from max_tools import operations as max_ops
    from houdini_tools import operations as hou_ops

    cmds = SimpleNamespace(objExists=lambda _: True)
    monkeypatch.setitem(sys.modules, "maya", SimpleNamespace(cmds=cmds))
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    for op in ("scene.create_locator", "scene.create_control", "modeling.create_primitive"):
        with pytest.raises(RuntimeError, match="already in use"):
            exec(maya_operation_code(op, {"name": "Reserved"}), {})
    monkeypatch.setattr(max_ops, "_runtime", lambda: SimpleNamespace(getNodeByName=lambda _: object()))
    with pytest.raises(ValueError, match="already in use"):
        max_ops.mesh_create_box(name="Reserved")
    existing = SimpleNamespace(path=lambda: "/obj")
    monkeypatch.setattr(hou_ops, "_hou", lambda: SimpleNamespace(node=lambda _: existing))
    with pytest.raises(ValueError, match="already in use"):
        hou_ops.node_create("geo", name="Reserved")


def test_blender_key_undo_survives_consumed_handle_but_not_action_edits(monkeypatch):
    from blender_tools import animation, undo_readback

    monkeypatch.setattr(undo_readback, "_EXPECTED", undo_readback.OrderedDict())
    channel = {"identity": ("location", 0), "points": [1, 4, 6]}
    baseline = {**channel, "points": [1, 4]}
    state = {
        "obj": SimpleNamespace(name="Object"),
        "curves": [SimpleNamespace(data_path="location", array_index=0)],
        "records": [channel],
        "context": {"object_uid": "A", "action_uid": "B", "slot": 1},
    }
    data = animation._key_checkpoint(state, [baseline], animation._key_hash([channel]))
    retained = undo_readback.OrderedDict([("original", data)])
    monkeypatch.setattr(animation, "_KEY_CHECKPOINTS", retained)
    monkeypatch.setattr(animation, "_duplicate_keys_state", lambda *a, **kw: state)
    monkeypatch.setattr(animation, "_refresh_key_evaluation", lambda obj: None)
    monkeypatch.setattr(animation, "_restore_key_records", lambda curves, target: state.update(records=target))
    animation.undo_keyframe_duplicate("original")
    assert "original" not in retained
    assert undo_readback.inspect_restored_keys("original") == {"same_action_slot": True, "curves_restored": True}
    state["records"][0]["points"].append(9)
    assert not undo_readback.inspect_restored_keys("original")["curves_restored"]
    state["context"]["slot"] += 1
    assert not undo_readback.inspect_restored_keys("original")["same_action_slot"]
    with pytest.raises(ValueError):
        undo_readback.inspect_restored_bones("original")
    undo_readback._EXPECTED.clear()
    with pytest.raises(ValueError):
        undo_readback.inspect_restored_keys("original")


def test_blender_shape_and_rig_recovery_observe_changed_state(monkeypatch):
    from blender_tools import undo_readback
    from blender_tools.Rigging import bone_rename, shape_key_repair

    monkeypatch.setattr(undo_readback, "_EXPECTED", undo_readback.OrderedDict())
    shape = {"coordinate_revision": "before", "protected": "skin"}
    undo_readback.remember_undo("shapes", "shape", "Hero", ((1,), "before", "skin"))
    monkeypatch.setattr(shape_key_repair, "_state", lambda name, indices: shape)
    assert all(undo_readback.inspect_restored_shapes("shape").values())
    shape.update(coordinate_revision="after", protected="changed")
    assert not any(undo_readback.inspect_restored_shapes("shape").values())
    rig_state = {"bones": {"ptr": {"name": "A"}}, "meshes": {}, "bindings": ["A"]}
    monkeypatch.setattr(bone_rename, "_rig", lambda name: object())
    monkeypatch.setattr(bone_rename, "_meshes", lambda rig: [])
    monkeypatch.setattr(bone_rename, "_snapshot", lambda rig, meshes: rig_state)
    undo_readback.remember_undo("bones", "rig", "Rig", bone_rename._checkpoint_fingerprint(rig_state))
    assert undo_readback.inspect_restored_bones("rig")["rig_and_bindings_restored"]
    rig_state["bindings"] = ["B"]
    assert not undo_readback.inspect_restored_bones("rig")["rig_and_bindings_restored"]


def _assert_position_schema(host, writer, state):
    from tech_connector.services.execution_contracts import schema_issue

    link = registered_dcc_operation(host, writer).invocation_contract["translation_inspection"]
    descriptor = registered_dcc_operation(host, link["operation"])
    assert descriptor.required == (link["target_parameter"],)
    assert not descriptor.mutates_project
    schema = descriptor.invocation_contract["output_schema"]
    assert not schema_issue(schema, state, "positions")
    assert schema_issue(schema, {**state, "basis": [[0]]}, "positions")


def test_maya_position_reader_pins_derived_mesh_roots_and_world_transform(monkeypatch):
    from maya_tools import operation_readback

    def nodes(*names, **query):
        if query.get("dag"):
            return ["|A|mesh", "|A|B|child", "|C|mesh", "|D|old"]
        if query.get("uuid"):
            return ["uid-" + names[0].lstrip("|")]
        return list(names)

    transforms = {"|A": [1, 2, 3], "|C": [4, 5, 6]}
    cmds = SimpleNamespace(
        ls=nodes, file=lambda **kw: "Source.ma", currentTime=lambda **kw: 19, currentUnit=lambda **kw: "film",
        listRelatives=lambda name, **kw: [name.rpartition("|")[0]], getAttr=lambda p: "|old." in p,
        objectType=lambda name, **kw: True,
        xform=lambda name, **kw: [1, 0, 0, 0, 0, 2, 0, 0, 0, 0, 3, 0, *transforms[name], 1],
    )
    monkeypatch.setitem(sys.modules, "maya", SimpleNamespace(cmds=cmds))
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    mesh = operation_readback.inspect_mesh_positions(["|A", "|C", "|D"])
    _assert_position_schema("maya", "pipeline.translate_imported_meshes", mesh)
    assert mesh["positions"] == [[1, 2, 3], [4, 5, 6]]
    transforms["|C"][0] = 9
    scene = operation_readback.inspect_positions(["|C", "|A"])
    _assert_position_schema("maya", "scene.move", scene)
    assert scene["positions"] == [[9, 5, 6], [1, 2, 3]]
    assert scene["identities"] == ["uid-C:|C", "uid-A:|A"]
    assert scene["basis"] == [[1, 0, 0, 0, 2, 0, 0, 0, 3]] * 2
    with pytest.raises(ValueError):
        operation_readback.inspect_positions(["|A", "|A|B"])
    with pytest.raises(ValueError):
        operation_readback.inspect_positions(["|A", "|A"])


def test_max_position_reader_rejects_same_name_and_preserves_order(monkeypatch):
    from max_tools import operations

    def xyz(x, y, z):
        return SimpleNamespace(x=x, y=y, z=z)

    matrix = SimpleNamespace(row1=xyz(1, 0, 0), row2=xyz(0, 1, 0), row3=xyz(0, 0, -1))
    one = SimpleNamespace(name="A", handle=13, position=xyz(1, 2, 3), transform=matrix, parent=None)
    two = SimpleNamespace(name="B", handle=29, position=xyz(4, 5, 6), transform=matrix, parent=None)
    runtime = SimpleNamespace(objects=[one, two], maxFilePath="", maxFileName="Example.max", currentTime=7)
    monkeypatch.setattr(operations, "_runtime", lambda: runtime)
    state = operations.inspect_positions(["B", "A"])
    _assert_position_schema("3dsmax", "scene.move", state)
    assert state["identities"] == ["29:B", "13:A"]
    assert state["positions"] == [[4, 5, 6], [1, 2, 3]]
    two.parent = one
    with pytest.raises(ValueError):
        operations.inspect_positions(["A", "B"])
    runtime.objects.append(SimpleNamespace(name="a"))
    with pytest.raises(ValueError):
        operations.inspect_positions(["A"])


def test_max_material_survives_between_calls_and_reflects_later_edits(monkeypatch):
    from max_tools import operations

    runtime = SimpleNamespace(
        Standardmaterial=lambda name: SimpleNamespace(name=name),
        Color=lambda r, g, b: SimpleNamespace(r=r, g=g, b=b),
        classOf=lambda _: runtime.Standardmaterial,
        sceneMaterials=[],
        append=lambda library, item: library.append(item),
    )
    monkeypatch.setattr(operations, "_runtime", lambda: runtime)
    operations.material_create("Slate", color=[.5, .5, .5])
    assert operations.inspect_material("Slate", [.5, .5, .5]) == {"standard": True, "color_matches": True}
    runtime.sceneMaterials[0].diffuse.b = 10
    assert not operations.inspect_material("Slate", [.5, .5, .5])["color_matches"]
    with pytest.raises(ValueError):
        operations.material_create("Slate")
    assert len(runtime.sceneMaterials) == 1


def test_max_key_reader_requires_both_controller_and_exact_frame(monkeypatch):
    from contextlib import nullcontext
    from max_tools import operations

    node = SimpleNamespace(name="Hero", position=SimpleNamespace(x=3.0))
    runtime = SimpleNamespace(
        objects=[node], name=str,
        getPropertyController=lambda owner, field: field,
        getKeyIndex=lambda controller, frame: 2 if (controller, frame) == ("x_position", 8) else -1,
    )
    monkeypatch.setitem(sys.modules, "pymxs", SimpleNamespace(runtime=runtime, attime=lambda f: nullcontext()))
    assert operations.inspect_key("Hero", "position.x", 8) == {"value": 3.0}
    with pytest.raises(ValueError):
        operations.inspect_key("Hero", "position.x", 9)
    with pytest.raises(ValueError):
        operations.inspect_key("Hero", "position.z", 8)


def test_video_inspection_redecodes_and_compares_live_track_without_authoring(monkeypatch, tmp_path, capsys):
    from tech_connector.bridges.blender.operation_code import blender_operation_code
    from tech_connector.services import video_motion_extraction_service as video

    path = tmp_path / "clip.mov"
    path.write_bytes(b"offline source placeholder")
    reference = [{"frame": 1, "x": .2, "y": .4}, {"frame": 2, "x": .7, "y": .4}]
    take = SimpleNamespace(image_size=(640, 480), fps=30)
    calls = []

    def measure(source, markers, tolerance):
        calls.append((source, markers, tolerance))
        return take, {"Joint": reference}

    monkeypatch.setattr(video, "measure_video_markers", measure)
    markers = [SimpleNamespace(frame=row["frame"], co=(row["x"], row["y"]), mute=False) for row in reference]
    tracker = SimpleNamespace(tracks={"Joint": SimpleNamespace(markers=markers)})
    clip = SimpleNamespace(size=take.image_size, fps=30, filepath=str(path), use_fake_user=True,
                           tracking=SimpleNamespace(objects=[tracker]))
    bpy = SimpleNamespace(data=SimpleNamespace(movieclips={"Source": clip}), path=SimpleNamespace(abspath=str))
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    params = {"video_path": str(path), "clip_name": "Source", "markers": {"Joint": [255, 0, 0]}}
    for count in (0, 1):
        code = blender_operation_code("animation.inspect_video_markers", params)
        exec(code, {})
        assert json.loads(capsys.readouterr().out)["marker_mismatches"] == count
        markers[0].co = (0, 0)
    assert calls == [(path, params["markers"], 40)] * 2


def test_maya_world_movement_rejects_partial_results_and_selection_drift(monkeypatch):
    from maya_tools.Animation.bridge_import import move_world_transforms, translate_imported_meshes
    from tech_connector.bridges.maya.operation_code import maya_operation_code

    points = {"|A": [10, 6, 1], "|A|C": [3, 1, 1], "|B": [-7, 0, 2]}
    selected = ["|Unrelated"]
    writes, blocked, ignored = [], set(), set()

    def nodes(*names, **query):
        if query.get("selection"):
            return list(selected)
        if query.get("uuid"):
            return ["id-" + names[0]]
        if query.get("dag"):
            return [n + "|mesh" for n in names]
        return [n for n in names if n in points]

    def xform(name, *, worldSpace, translation, query=False):
        assert worldSpace is True
        if query:
            return points[name]
        writes.append(name)
        if name not in ignored:
            points[name] = list(translation)

    cmds = SimpleNamespace(
        ls=nodes, xform=xform, objectType=lambda name, **kw: True,
        select=lambda names, **kw: selected.__setitem__(slice(None), names),
        listRelatives=lambda shape, **kw: [shape.rpartition("|")[0]],
        listConnections=lambda plug, **kw: ["driver"] if plug in blocked else [],
        getAttr=lambda plug, **kw: kw.get("settable", False),
    )
    monkeypatch.setitem(sys.modules, "maya", SimpleNamespace(cmds=cmds))
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    requested = ["|A", "|B"]
    for invalid in (["|A", "|A|C"], ["|A", "|Missing"]):
        with pytest.raises(ValueError):
            move_world_transforms(invalid, [0, 1, 0])
    with pytest.raises(ValueError):
        translate_imported_meshes(["|A", "|Missing"], [0, 1, 0])
    blocked.add("|B.translateX")
    with pytest.raises(RuntimeError, match="driven animation"):
        move_world_transforms(requested, [1, 0, 0])
    assert not writes
    blocked.clear()
    exec(maya_operation_code("scene.move", {"objects": requested, "translation": [3, -1, 0]}), {})
    assert selected == ["|Unrelated"]
    assert points["|A"] == [13, 5, 1] and points["|B"] == [-4, -1, 2]
    writes.clear()
    output = translate_imported_meshes(["|A", "|A|C", "|B"], [5, 4, 3], relative=False)
    assert writes == requested and selected == requested
    assert output["after_world_positions"] == {"|A": [5, 4, 3], "|B": [5, 4, 3]}
    ignored.add("|B")
    with pytest.raises(RuntimeError, match="Incomplete world-space"):
        move_world_transforms(requested, [0, 0, -4])
    ignored.clear()

    def changing_selection(*args, **kwargs):
        observed = xform(*args, **kwargs)
        if not kwargs.get("query"):
            selected[:] = ["|External"]
        return observed

    cmds.xform = changing_selection
    with pytest.raises(RuntimeError, match="Selection changed"):
        move_world_transforms(requested, [0, 6, 0])
    assert selected == ["|External"]


def test_blender_transfer_detects_different_lod_geometry_and_source_identity(monkeypatch):
    from blender_tools import pipeline_transfer as transfer

    class Identity:
        def __matmul__(self, coord):
            return coord

        def to_3x3(self):
            return [[int(i == j) for i in range(3)] for j in range(3)]

    def obj(uid, name):
        mesh = SimpleNamespace(name=name + "_Mesh", vertices=[SimpleNamespace(co=(1., 0., 0.))],
                               polygons=[], session_uid=uid + 10)
        return SimpleNamespace(name=name, data=mesh, type="MESH", session_uid=uid,
                               matrix_world=Identity(), matrix_basis=Identity(), material_slots=[], modifiers={})

    source = obj(1, "Ship")
    objects = {"Ship": source}
    fake = SimpleNamespace(data=SimpleNamespace(objects=objects, meshes={}), context=SimpleNamespace(
        scene=SimpleNamespace(objects=objects, session_uid=10), selected_objects=[],
        view_layer=SimpleNamespace(objects=SimpleNamespace(active=None))))
    monkeypatch.setitem(sys.modules, "bpy", fake)
    with pytest.raises(ValueError, match="distinct existing"):
        transfer._remember_transfer(fake, ["Ship", "Ghost"], [source], True, 1, True, 0)
    transfer._remember_transfer(fake, ["Ship"], [source], True, 1, True, 0)
    objects["UCX_Ship_00"] = obj(2, "UCX_Ship_00")
    lod = objects["Ship_LOD1"] = obj(3, "Ship_LOD1")
    lod.modifiers["AIStudio_LOD"] = SimpleNamespace(type="DECIMATE", ratio=.5, show_render=True, show_viewport=True)

    def issues():
        return transfer.inspect_transfer_meshes(["Ship"], lod_count=1, create_collision=True)["transfer_mismatches"]

    assert not issues()
    with pytest.raises(ValueError, match="destination"):
        transfer._remember_transfer(fake, ["Ship"], [source], True, 1, True, 0)
    lod.modifiers["AIStudio_LOD"].ratio = .8
    assert issues() == ["Ship_LOD1 reduction"]
    lod.data.vertices[0].co = (-1, 0, 0)
    assert issues() == ["Ship_LOD1"]
    source.session_uid = 33
    assert issues() == ["Ship"]


def test_image_relief_requires_source_derived_surface_uv_and_material(monkeypatch):
    from blender_tools import creator_assets as art

    image = SimpleNamespace(size=(2, 2), source="GENERATED", pixels=[1., 1., 1., 1.] * 4,
                            session_uid=22, is_dirty=True, colorspace_settings=SimpleNamespace(name="Linear"),
                            filepath="")
    pixels = art._sample_live_image(image, 2, 2)
    key = ("Image", "Relief")
    monkeypatch.setitem(art._RELIEF_SOURCES, key, (art._relief_identity(image, 2, 2), pixels.tobytes()))

    def socket(node, output):
        return SimpleNamespace(links=[SimpleNamespace(from_node=node, from_socket=SimpleNamespace(name=output),
                                                       is_valid=True)])

    tex = SimpleNamespace(type="TEX_IMAGE", mute=False, image=image, inputs={"Vector": SimpleNamespace(links=[])})
    bsdf = SimpleNamespace(type="BSDF_PRINCIPLED", mute=False, inputs={"Base Color": socket(tex, "Color")})
    out = SimpleNamespace(type="OUTPUT_MATERIAL", is_active_output=True, mute=False,
                          inputs={"Surface": socket(bsdf, "BSDF")})
    mat = SimpleNamespace(use_nodes=True, node_tree=SimpleNamespace(nodes=[out]))
    coords = [(0., 0.), (1., 0.), (0., 1.), (1., 1.)]
    order = (0, 1, 3, 2)
    layer = SimpleNamespace(active_render=True, data=[SimpleNamespace(uv=coords[i]) for i in order])
    mesh = SimpleNamespace(
        vertices=[SimpleNamespace(co=(x - .5, y - .5, .2)) for x, y in coords],
        loops=[SimpleNamespace(index=i, vertex_index=v) for i, v in enumerate(order)],
        polygons=[SimpleNamespace(vertices=order, material_index=0)], uv_layers=SimpleNamespace(active=layer))
    obj = SimpleNamespace(type="MESH", data=mesh, modifiers=[], material_slots=[SimpleNamespace(material=mat)])
    fake = SimpleNamespace(data=SimpleNamespace(images={"Image": image}),
                           context=SimpleNamespace(scene=SimpleNamespace(objects={"Relief": obj})))
    monkeypatch.setitem(sys.modules, "bpy", fake)
    assert art.inspect_image_relief(*key, resolution=2) == {
        "surface_errors": 0, "image_connected": True, "thickness_matches": True}
    mesh.vertices[0].co = (-.5, -.5, .9)
    layer.data[2].uv = (0., 0.)
    tex.image = None
    assert art.inspect_image_relief(*key, resolution=2) == {
        "surface_errors": 2, "image_connected": False, "thickness_matches": True}
    image.pixels[3] = 0
    with pytest.raises(ValueError, match="Image changed"):
        art.inspect_image_relief(*key, resolution=2)


def test_maya_constraint_detects_missing_axes_swapped_targets_and_changed_offset(monkeypatch):
    from maya_tools import operation_readback as reader

    plugs = {}
    targets = ["A", "B"]
    driven = "Wrist"
    transform = [1., 0., 0., 0.] * 4
    cmds = SimpleNamespace(
        ls=lambda node=None, **kw: [node or driven], nodeType=lambda _: "parentConstraint",
        currentTime=lambda **kw: 8, xform=lambda name, **kw: transform if name == driven else [0.] * 16,
        listConnections=lambda plug, **kw: plugs.get(plug), getAttr=lambda plug, **kw: int(plug.endswith("Weight")),
        parentConstraint=lambda name, **kw: targets if kw.get("targetList") else ["AWeight", "BWeight"])
    monkeypatch.setitem(sys.modules, "maya", SimpleNamespace(cmds=cmds))
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    params = ("parent", list(targets), driven)
    reader.remember_constraint_sources(*params)
    for channel in ("translate", "rotate"):
        for axis in "XYZ":
            plugs[driven + "." + channel + axis] = ["Constraint.constraint" + channel.capitalize() + axis]
    assert all(reader.inspect_constraint(*params).values())
    targets.reverse()
    assert not reader.inspect_constraint(*params)["targets_match"]
    transform[12] = 5
    assert not reader.inspect_constraint(*params)["offset_matches"]
    plugs.pop("Wrist.rotateZ")
    with pytest.raises(ValueError, match="rotateZ"):
        reader.inspect_constraint(*params)
    with pytest.raises(ValueError, match="existing input"):
        reader.remember_constraint_sources(*params)


def _load_skin_repair(monkeypatch, quality):
    """Use the real binding checks with our mutable skin instead of loading Maya."""
    import runpy
    from pathlib import Path
    import maya_tools.Rigging as rigging

    root = Path(__file__).resolve().parents[2] / 'maya_tools/Rigging'
    api = sys.modules['maya.api']
    api.OpenMayaAnim = SimpleNamespace()
    monkeypatch.setitem(sys.modules, 'maya.api.OpenMayaAnim', api.OpenMayaAnim)
    observed = runpy.run_path(str(root / 'skin_quality.py'))
    observed['_SkinBinding'].binding.__globals__.update(vars(quality))
    observed.update(vars(quality))
    monkeypatch.setattr(rigging, 'skin_quality', SimpleNamespace(**observed), raising=False)
    return runpy.run_path(str(root / 'skin_repair.py'))


def test_maya_repair_compares_all_weights_and_rejects_reused_pose_evidence(monkeypatch):
    skin = {"identities": {"skin_uuid": "root"}, "weight_fingerprint": "full", "influences": ["Elbow"]}
    quality = SimpleNamespace(inspect_skin=lambda name, maximum: skin, _context_fingerprint=lambda *a, **k: "rest")
    maya = SimpleNamespace(cmds=SimpleNamespace(), api=SimpleNamespace(OpenMaya=SimpleNamespace()))
    for name, module in (("maya", maya), ("maya.cmds", maya.cmds), ("maya.api", maya.api),
                         ("maya.api.OpenMaya", maya.api.OpenMaya)):
        monkeypatch.setitem(sys.modules, name, module)
    ns = _load_skin_repair(monkeypatch, quality)
    params = ("Sleeve", [{"name": "Bend", "rotations": {"Elbow": [0, 30, 0]}}], "pre-edit")
    key = ns["_repair_key"](*params, None, 8, 3, .02, .0001, True)
    ns["_REPAIR_TARGETS"][key] = (dict(skin["identities"]), "full", "rest")
    inspect = ns["inspect_pose_repair"]
    assert all(inspect(*params).values())
    skin["weight_fingerprint"] = "other-vertex-modified"
    assert not inspect(*params)["all_weights_match"]
    skin["identities"]["skin_uuid"] = "replacement"
    assert not inspect(*params)["same_binding"]
    with pytest.raises(ValueError, match="exact request"):
        inspect(*params, min_movement=.2)


@pytest.fixture
def repair_trial(monkeypatch):
    """A sparse four-vertex Maya skin with callbacks at each write and sample."""
    host = SimpleNamespace(
        undo=True, frame=12, writes=[], samples=0, guard=None, hook=lambda phase: None, locked=set(),
        rows=[[1., 0.], [0., 1.], [0., 1.], [1., 0.]], topology=[0, 1, 2, 3],
        shape=object(), cluster=object(), joints=[object(), object()])
    original = [list(row) for row in host.rows]
    host.original = original
    host.query = lambda: None
    host.observer = lambda: None

    def undo_info(**options):
        if options.get('q'):
            return host.undo
        host.undo = options['stateWithoutFlush']
        host.hook('undo_on' if host.undo else 'undo_off')

    def write(vertices, values, phase):
        assert list(vertices) == sorted(vertices)
        host.writes.append((tuple(vertices), tuple(values), phase))
        for offset, vertex in enumerate(vertices):
            host.rows[vertex] = list(values[2 * offset:2 * offset + 2])
        host.hook(phase)

    def apply(skin, path, vertices, values, *, guard):
        host.guard = guard
        write(vertices, values, 'commit')

    def joint(index):
        return SimpleNamespace(fullPathName=lambda: f'Joint{index}', node=lambda: host.joints[index])

    def read_weights(path, ids):
        values = [w for i in sorted(ids) for w in host.rows[i]]
        host.query()
        return values, 2

    def read_context(*a, **kw):
        stamp = repr(host.rows)
        host.observer()
        return stamp

    def context(name):
        mesh = SimpleNamespace(numVertices=4, getVertices=lambda: ([4], host.topology))
        path = SimpleNamespace(fullPathName=lambda: '|Skin|Shape', node=lambda: host.shape)
        fn = SimpleNamespace(
            object=lambda: host.cluster, influenceObjects=lambda: [joint(0), joint(1)],
            getWeights=read_weights,
            setWeights=lambda path, ids, indices, values, *flags: write(ids, values, 'native'))
        return 'Sleeve', path, mesh, 'SleeveSkin', fn

    class Vertex:
        def __init__(self, path):
            pass

        def setIndex(self, index):
            self.index = index

        def getConnectedVertices(self):
            return [(self.index + 2) % 4]

    def sample(name, poses, verify_weights=True, **options):
        if not verify_weights:
            host.samples += 1
        host.hook('pose' if verify_weights else 'trial')
        error = host.rows[0][0]
        return {'ok': error == 0, 'source_fingerprint': repr(host.rows), 'poses': [
            dict(name=p['name'], finite=True, passed=error == 0, worst_vertices=[0, 1],
                 deformation_error=error, max_edge_stretch=1 + error, collapsed_edge_fraction=0.,
                 moved_vertices=2, max_displacement=2.) for p in poses]}

    quality = SimpleNamespace(
        MAX_WEIGHT_VALUES=64, component=list, mesh_context=context, test_skin_poses=sample,
        _test_skin_poses=sample, context_fingerprint=lambda *a: repr(host.rows),
        _context_fingerprint=read_context,
        inspect_skin=lambda *a: {'identities': [id(host.cluster), id(host.shape)], 'influences': ['Joint0', 'Joint1'],
                                 'weight_fingerprint': repr(host.rows)})
    om = SimpleNamespace(
        MObjectHandle=lambda value: SimpleNamespace(isValid=lambda: True, object=lambda: value,
                                                   hashCode=lambda: id(value)),
        MFnDependencyNode=lambda value: SimpleNamespace(uuid=lambda: SimpleNamespace(asString=lambda: str(id(value)))),
        MItMeshVertex=Vertex, MIntArray=list, MDoubleArray=list)
    cmds = SimpleNamespace(undoInfo=undo_info, getAttr=lambda plug: plug in host.locked,
                           currentTime=lambda **kw: host.frame)
    maya = SimpleNamespace(api=SimpleNamespace(OpenMaya=om), cmds=cmds)
    for module, obj in (('maya', maya), ('maya.api', maya.api), ('maya.api.OpenMaya', om),
                        ('maya.cmds', cmds), ('maya_tools.Rigging.skin_weight_command',
                                              SimpleNamespace(apply_weights=apply))):
        monkeypatch.setitem(sys.modules, module, obj)
    module = _load_skin_repair(monkeypatch, quality)
    host.args = dict(mesh_name='Sleeve', poses=[{'name': 'Lift'}], vertex_indices=[1, 0])
    host.preview = lambda: module['preview_skin_repair'](**host.args)
    host.apply = lambda stamp: module['repair_skin_from_poses'](expected_context_fingerprint=stamp, **host.args)
    host.targets = module['_REPAIR_TARGETS']
    host.inspect = lambda stamp: module['inspect_pose_repair'](expected_context_fingerprint=stamp, **host.args)
    return host


def test_maya_weight_trial_refuses_changed_supports_before_sampling(repair_trial):
    host = repair_trial

    def change(phase):
        if phase == 'native' and len(host.writes) == 1:
            host.rows[2] = [.2, .8]
        elif phase == 'trial':
            # A neutral-only check would miss this temporary support edit.
            host.rows[2] = list(host.original[2])

    host.hook = change
    with pytest.raises(RuntimeError, match='protected'):
        host.preview()
    assert not host.samples and host.undo
    assert host.rows[:2] == host.original[:2] and host.rows[2] == [.2, .8]


@pytest.mark.parametrize('drift', ['weight', 'shape', 'topology'])
def test_maya_weight_trial_checks_output_of_native_row_read_before_first_write(repair_trial, drift):
    host = repair_trial
    changed = []

    def query():
        if not host.undo and not changed:
            changed.append(True)
            if drift == 'weight':
                host.rows[1] = [.4, .6]
            elif drift == 'shape':
                host.shape = object()
            else:
                host.topology.reverse()

    host.query = query
    with pytest.raises(RuntimeError):
        host.preview()
    assert changed and not host.writes and host.undo
    if drift == 'weight':
        assert host.rows[1] == [.4, .6]


@pytest.mark.parametrize('field', ['poses', 'vertex_indices'])
def test_maya_weight_preview_pins_input_across_native_callbacks(repair_trial, field):
    host = repair_trial

    def change(phase):
        if phase == 'pose':
            if field == 'poses':
                host.args[field][0]['name'] = 'Another'
            else:
                host.args[field][:] = [3]

    host.hook = change
    preview = host.preview()
    assert preview['baseline']['poses'][0]['name'] == 'Lift'
    assert preview['vertices_considered'] == 2 and host.rows == host.original


@pytest.mark.parametrize('nested', ['preview', 'apply', 'inspect'])
def test_maya_weight_repair_rejects_reentry_without_publishing_pending_evidence(repair_trial, nested):
    host = repair_trial
    stamp = host.preview()['context_fingerprint']
    attempts = []

    def callback(phase):
        if phase == 'commit' and not attempts:
            attempts.append(True)
            assert not host.targets
            invoke = {'preview': host.preview, 'apply': lambda: host.apply(stamp),
                      'inspect': lambda: host.inspect(stamp)}
            with pytest.raises(RuntimeError, match='in progress'):
                invoke[nested]()

    host.hook = callback
    assert host.apply(stamp)['applied']
    assert attempts and all(host.inspect(stamp).values())


@pytest.mark.parametrize('edit', ['weight', 'shape', 'evict'])
def test_maya_weight_inspector_fails_if_measurements_change_during_evaluation(repair_trial, edit):
    host = repair_trial
    stamp = host.preview()['context_fingerprint']
    host.apply(stamp)
    host.writes.clear()

    def change():
        if edit == 'weight':
            host.rows[3] = [.35, .65]
        elif edit == 'shape':
            host.shape = object()
        else:
            host.targets.clear()

    host.observer = change
    with pytest.raises(RuntimeError):
        host.inspect(stamp)
    assert not host.writes


def test_maya_weight_trials_keep_sparse_rows_aligned_and_apply_verified_candidate(repair_trial):
    host = repair_trial
    review = host.preview()
    assert not review['read_only'] and review['restored'] and host.undo
    assert host.samples == 4 and host.rows == host.original
    assert host.writes[0] == ((0, 1), (.75, .25, .25, .75), 'native')
    stamp = review['context_fingerprint']
    applied = host.apply(stamp)
    assert applied['applied'] and applied['undoable'] and not applied['restored']
    assert host.rows[:2] == [[0., 1.], [1., 0.]] and host.rows[2:] == host.original[2:]
    assert all(host.inspect(stamp).values()) and host.guard == {} and host.undo


@pytest.mark.parametrize('event', ['sample_failure', 'setter_failure', 'readback', 'prior', 'during', 'next_value',
                                   'protected', 'restore'])
def test_maya_weight_trial_restores_only_rows_it_still_owns(repair_trial, event):
    host = repair_trial

    def callback(phase):
        if event == 'prior' and phase == 'undo_off':
            host.rows[0] = [.75, .25]  # A competing edit exactly matching the next candidate.
        if phase == 'native' and len(host.writes) == 1:
            if event == 'setter_failure':
                raise ConnectionError('Disconnected after writing')
            if event == 'readback':
                host.rows[1] = [.250000001, .749999999]
        if phase == 'trial' and host.samples == 1:
            if event == 'sample_failure':
                raise ConnectionError('Lost the pose sample')
            if event == 'during':
                host.rows[1] = [.4, .6]
            if event == 'next_value':
                host.rows[1] = [.5, .5]
            if event == 'protected':
                host.rows[2] = [.3, .7]
        if event == 'restore' and len(host.writes) == 5 and phase == 'native':
            host.rows[0] = [.8, .2]

    host.hook = callback
    with pytest.raises(ConnectionError if event in ('sample_failure', 'setter_failure') else RuntimeError):
        host.preview()
    assert host.undo
    if event in ('sample_failure', 'setter_failure'):
        assert host.rows == host.original
    elif event == 'prior':
        assert not host.writes and host.rows[0] == [.75, .25]
    elif event == 'protected':
        assert host.rows[:2] == host.original[:2] and host.rows[2] == [.3, .7]
    elif event == 'restore':
        assert host.rows[0] == [.8, .2] and len(host.writes) == 5
    else:
        assert host.writes[-1][0] == (0,) and host.rows[0] == host.original[0]
        assert host.rows[1] == {'readback': [.250000001, .749999999],
                                'during': [.4, .6], 'next_value': [.5, .5]}[event]
        assert host.samples == (0 if event == 'readback' else 1)


@pytest.mark.parametrize('event', ['skin', 'shape', 'influences', 'topology', 'lock'])
def test_maya_weight_trial_never_writes_through_changed_binding(repair_trial, event):
    host = repair_trial

    def callback(phase):
        if phase != 'trial':
            return
        if event == 'skin':
            host.cluster = object()
        if event == 'shape':
            host.shape = object()
        if event == 'influences':
            host.joints.reverse()
        if event == 'topology':
            host.topology.reverse()
        if event == 'lock':
            host.locked.add('Joint0.liw')

    host.hook = callback
    with pytest.raises(RuntimeError, match='binding'):
        host.preview()
    assert len(host.writes) == 1 and host.undo


def test_maya_weight_trial_preserves_a_changed_frame_without_committing(repair_trial):
    host = repair_trial

    def change_frame(phase):
        if phase == 'native':
            host.frame = 31

    host.hook = change_frame
    with pytest.raises(RuntimeError, match='frame'):
        host.preview()
    assert host.frame == 31 and host.rows == host.original and host.undo
    assert not host.samples and host.guard is None


@pytest.mark.parametrize('event', ['replacement', 'joint', 'frame', 'request', 'pose_error', 'target', 'outside'])
def test_maya_weight_commit_rejects_stale_input_and_preserves_foreign_edits(repair_trial, event):
    host = repair_trial
    stamp = host.preview()['context_fingerprint']
    host.writes.clear()

    def callback(phase):
        if host.guard is not None:
            if event == 'pose_error' and phase == 'pose':
                raise ConnectionError('Commit interrupted')
            if event == 'target' and phase == 'commit':
                host.rows[1] = [.8, .2]
            if event == 'outside' and phase == 'commit':
                host.rows[3] = [.7, .3]

    host.hook = callback
    if event == 'replacement':
        host.cluster = object()
    if event == 'joint':
        host.joints[1] = object()
    if event == 'frame':
        host.frame = 30
    if event == 'request':
        host.args['poses'][0]['name'] = 'Other'
    if event in ('request', 'replacement', 'joint', 'frame'):
        with pytest.raises(ValueError, match='changed'):
            host.apply(stamp)
        assert not host.writes and host.guard is None
        return
    with pytest.raises(ConnectionError if event == 'pose_error' else RuntimeError):
        host.apply(stamp)
    assert host.guard.get('rolled_back') and host.undo
    assert host.rows[0] == host.original[0]
    assert host.rows[1] == ([.8, .2] if event == 'target' else host.original[1])
    assert host.rows[3] == ([.7, .3] if event == 'outside' else host.original[3])
    with pytest.raises(ValueError, match='unavailable'):
        host.inspect(stamp)


@pytest.fixture
def skin_plugin(repair_trial, monkeypatch):
    """Load canonical API and Maya plugin in distinct namespaces as Maya does."""
    from pathlib import Path
    import runpy

    host = repair_trial
    host.version = None
    host.command = None
    host.noop = False
    om = sys.modules['maya.api.OpenMaya']
    cmds = sys.modules['maya.cmds']
    root = Path(__file__).resolve().parents[2] / 'maya_tools/Rigging'

    class Registry:
        def __init__(self, plugin, vendor=None, version=None, platform=None):
            self.version = version

        def registerCommand(self, name, factory):
            assert name == 'techConnectorSetSkinWeightsV1'
            host.version, host.factory = self.version, factory

    def dispatch(token):
        if not host.noop:
            command = host.factory()
            command.doIt(SimpleNamespace(asString=lambda i: token))
            host.command = command
            host.hook('after_command')

    def load(path, quiet):
        plugin['initializePlugin'](object())
        host.hook('load')

    om.MPxCommand = object
    om.MFnPlugin = Registry
    sys.modules['maya.api'].OpenMayaAnim = SimpleNamespace()
    monkeypatch.setitem(sys.modules, 'maya.api.OpenMayaAnim', sys.modules['maya.api'].OpenMayaAnim)
    cmds.pluginInfo = lambda path, **kw: host.version if kw.get('version') else host.version is not None
    cmds.loadPlugin = load
    cmds.techConnectorSetSkinWeightsV1 = dispatch
    for name in ('skin_repair', 'skin_weight_command'):
        api = runpy.run_path(str(root / (name + '.py')))
        monkeypatch.setitem(sys.modules, 'maya_tools.Rigging.' + name, SimpleNamespace(**api))
    plugin = runpy.run_path(str(root / 'skin_weight_command.py'))
    host.pending = api['_PENDING']
    host.target = [[.6, .4], [.2, .8]]
    host.submit = lambda **kw: api['apply_weights']('SleeveSkin', '|Skin|Shape', [1, 0], [.2, .8, .6, .4], **kw)
    return host


def test_skin_plugin_rejects_edit_during_load_without_second_outer_rollback(skin_plugin):
    host = skin_plugin
    stamp = host.preview()['context_fingerprint']
    writes_at_load = []

    def callback(phase):
        if phase == 'load':
            writes_at_load.append(len(host.writes))
            host.rows[0] = [0., 1.]  # Another editor reached this candidate first.

    host.hook = callback
    with pytest.raises(RuntimeError):
        host.apply(stamp)
    assert writes_at_load == [len(host.writes)]
    assert host.rows[0] == [0., 1.] and host.command is None and not host.pending


def test_skin_plugin_dispatch_undo_redo_and_retirement(skin_plugin):
    host = skin_plugin
    guard = {}
    host.submit(guard=guard)
    assert host.version == '1.2' and not host.pending
    assert host.rows[:2] == host.target and host.command.isUndoable()
    host.frame += 12
    host.command.undoIt()
    assert host.rows == host.original
    host.command.redoIt()
    assert host.rows[:2] == host.target
    guard['rolled_back'] = True
    host.command.undoIt()
    host.command.redoIt()
    assert len(host.writes) == 3


@pytest.mark.parametrize('event', ['load', 'older', 'no_dispatch', 'interrupted', 'post_edit'])
def test_skin_plugin_rejects_stale_start_and_compensates_interrupted_command(skin_plugin, event):
    host = skin_plugin
    guard = {}
    if event == 'older':
        host.version = '1.1'
    host.noop = event == 'no_dispatch'

    def callback(phase):
        if event == 'load' and phase == 'load':
            host.rows[0] = list(host.target[0])
        if event == 'interrupted' and phase == 'after_command':
            raise ConnectionError('Lost completion')
        if event == 'post_edit' and phase == 'after_command':
            host.rows[1] = [.5, .5]

    host.hook = callback
    with pytest.raises(ConnectionError if event == 'interrupted' else RuntimeError):
        host.submit(**({} if event == 'older' else {'guard': guard}))
    assert not host.pending
    if event in ('interrupted', 'post_edit'):
        assert host.rows[0] == host.original[0] and guard['rolled_back']
        assert host.rows[1] == ([.5, .5] if event == 'post_edit' else host.original[1])
        host.command.undoIt()
        host.command.redoIt()
        assert len(host.writes) == 2
    else:
        assert not host.writes and host.command is None
        if event == 'load':
            assert host.rows[0] == host.target[0]


@pytest.mark.parametrize('direction', ['undo', 'redo'])
@pytest.mark.parametrize('drift', ['row', 'skin', 'mesh', 'joints', 'locks', 'topology'])
def test_skin_plugin_undo_redo_require_current_binding_and_exact_rows(skin_plugin, direction, drift):
    host = skin_plugin
    host.submit()
    if direction == 'redo':
        host.command.undoIt()
    if drift == 'row':
        host.rows[0][0] += 1e-9
    if drift == 'skin':
        host.cluster = object()
    if drift == 'mesh':
        host.shape = object()
    if drift == 'joints':
        host.joints.reverse()
    if drift == 'locks':
        host.locked.add('Joint0.liw')
    if drift == 'topology':
        host.topology.reverse()
    before = [list(row) for row in host.rows]
    writes = len(host.writes)
    with pytest.raises(RuntimeError):
        getattr(host.command, direction + 'It')()
    assert len(host.writes) == writes and host.rows == before


@pytest.mark.parametrize('direction', ['initial', 'undo', 'redo'])
@pytest.mark.parametrize('event', ['throw', 'foreign'])
def test_skin_plugin_rolls_back_only_owned_rows_on_failed_native_write(skin_plugin, direction, event):
    host = skin_plugin
    if direction != 'initial':
        host.submit()
        if direction == 'redo':
            host.command.undoIt()
    before = [list(row) for row in host.rows]
    host.writes.clear()

    def callback(phase):
        if phase == 'native' and len(host.writes) == 1:
            if event == 'throw':
                raise ConnectionError('Partial native write')
            host.rows[1] = [.5, .5]

    host.hook = callback
    with pytest.raises(ConnectionError if event == 'throw' else RuntimeError):
        if direction == 'initial':
            host.submit()
        else:
            getattr(host.command, direction + 'It')()
    assert not host.pending and len(host.writes) == 2
    assert host.rows[0] == before[0]
    if event == 'foreign':
        assert host.writes[-1][0] == (0,) and host.rows[1] == [.5, .5]
    else:
        assert host.rows == before


@pytest.fixture
def maya_pose_controls(monkeypatch):
    """Exercise native-unit restoration with callbacks during evaluated point reads."""
    import runpy
    from pathlib import Path

    import hashlib
    from array import array

    state = SimpleNamespace(auto=True, undo=True, time=12, selected=['|Old'], writes=[], samples=[],
                            callback=lambda: None, shape=object(), skin=object(), drift='',
                            setter=lambda *_: None, toggle=lambda *_: None, unit=10,
                            rows=[[1., 0.], [.25, .75], [0., 1.]], weights_seen=[],
                            blend=[0., .5, 1.], method=0, before=lambda: None,
                            baseline=lambda: [Point(0), Point(1), Point(2)])
    plugs = {}

    class Quantity:
        kRadians = kCentimeters = 1

        @staticmethod
        def uiUnit():
            return state.unit

        def __init__(self, value, unit):
            self.value = value * unit

        def asRadians(self):
            return self.value

        asCentimeters = asRadians

    class Plug:
        isLocked = isDestination = False

        def __init__(self, name):
            self.name = name
            self.value = 1.25
            self.owner = object()

        def node(self):
            return self.owner

        def asMAngle(self):
            return Quantity(self.value, 1)

        asMDistance = asMAngle

        def setMAngle(self, native):
            state.writes.append((self.name, native.value))
            self.value = native.value
            state.setter(self, native.value)

        setMDistance = setMAngle

    class Selection:
        def add(self, name):
            self.name = name

        def getPlug(self, index):
            return plugs.setdefault(self.name, Plug(self.name))

    class Point:
        y = z = 0

        def __init__(self, value):
            self.x = value

        def __sub__(self, other):
            return Point(self.x - other.x)

        def length(self):
            return abs(self.x)

    def sample(_space):
        state.samples.append({key: plug.value for key, plug in plugs.items()})
        state.callback()
        return [Point(2), Point(3), Point(4)]

    def shifted(kind):
        # The foreign binding disappears before neutral-state inspection.
        return state.drift == kind and any(plug.value != 1.25 for plug in plugs.values())

    def listing(name=None, **kwargs):
        if kwargs.get('sl'):
            return list(state.selected)
        return ['|' + name.lstrip('|')]

    def toggle(field, options):
        if options.get('q'):
            return getattr(state, field)
        setattr(state, field, options.get('state', options.get('stateWithoutFlush')))
        state.toggle(field, getattr(state, field))

    cmds = SimpleNamespace(
        ls=listing, getAttr=lambda plug, **kw: state.method if plug == 'Skin.skinningMethod' else (
            bool(kw.get('settable')) or (plug == '|Joint.liw' and shifted('lock'))
            or (plug == 'Skin.normalizeWeights' and shifted('setting'))),
        nodeType=lambda name: 'transform', currentTime=lambda **kw: state.time,
        undoInfo=lambda **kw: toggle('undo', kw), autoKeyframe=lambda **kw: toggle('auto', kw))
    om = SimpleNamespace(
        MSelectionList=Selection, MAngle=Quantity, MDistance=Quantity, MSpace=SimpleNamespace(kWorld=1),
        MObjectHandle=lambda obj: SimpleNamespace(isValid=lambda: True, object=lambda: obj, hashCode=lambda: id(obj)),
        MFnMesh=lambda path: SimpleNamespace(getPoints=sample),
        MItMeshEdge=lambda path: SimpleNamespace(isDone=lambda: True))
    maya = SimpleNamespace(cmds=cmds, api=SimpleNamespace(OpenMaya=om, OpenMayaAnim=SimpleNamespace()))
    for name, module in (('maya', maya), ('maya.cmds', cmds), ('maya.api', maya.api),
                         ('maya.api.OpenMaya', om), ('maya.api.OpenMayaAnim', maya.api.OpenMayaAnim)):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setitem(sys.modules, 'numpy', None)
    ns = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'maya_tools/Rigging/skin_quality.py'))
    state.run = ns['test_skin_poses']
    state.plugs = plugs
    state.plug = Plug
    state.trial = ns['_test_skin_poses']
    other, first, second = object(), object(), object()
    path = SimpleNamespace(node=lambda: other if shifted('shape') else state.shape, fullPathName=lambda: '|Head')
    mesh = SimpleNamespace(numVertices=3, getPoints=lambda space: state.baseline(),
                           getVertices=lambda: ([3], [0, 2, 1] if shifted('topology') else [0, 1, 2]))
    joints = [SimpleNamespace(fullPathName=lambda: '|Joint', node=lambda: other if shifted('joint') else first),
              SimpleNamespace(fullPathName=lambda: '|Second', node=lambda: second)]
    def weights(_path, indices):
        state.weights_seen.append(list(indices))
        values = [w for i in indices for w in state.rows[i]]
        if shifted('weights'):
            values[-2:] = [.6, .4]
        if shifted('partial'):
            values.pop()
        return values, 1 if shifted('width') else 2

    def context(*_, include_weights):
        state.before()
        xyz = array('d', (v for x in (0., 1., 2.) for v in (x, 0., 0.)))
        result = {'unrelated': 'unchanged', 'points': hashlib.sha256(xyz).hexdigest()}
        if include_weights:
            rows = array('d', (w for row in state.rows for w in row))
            result['weights'] = hashlib.sha256(rows).hexdigest()
        return result

    def blend(_path, indices):
        values = [state.blend[i] for i in indices]
        if shifted('blend'):
            values[0] = .8
        if shifted('blend_count'):
            values.pop()
        return values

    skin = SimpleNamespace(object=lambda: other if shifted('cluster') else state.skin, getWeights=weights,
                           getBlendWeights=blend,
                           influenceObjects=lambda: list(reversed(joints)) if shifted('order') else list(joints))
    state.run.__globals__.update(
        mesh_context=lambda name: ('Mesh', path, mesh, 'Skin', skin), component=list,
        _context_state=context)
    return state


@pytest.mark.parametrize('drift', ['weights', 'partial', 'width', 'setting'])
@pytest.mark.parametrize('trial', [False, True])
@pytest.mark.parametrize('stage', ['setter', 'evaluated'])
def test_maya_pose_rejects_temporary_skin_drift_even_when_neutral_is_unchanged(maya_pose_controls, drift, trial, stage):
    host = maya_pose_controls
    if stage == 'setter':
        host.setter = lambda *_: setattr(host, 'drift', drift)
    else:
        host.callback = lambda: setattr(host, 'drift', drift)
    with pytest.raises(RuntimeError, match='weight|binding'):
        host.trial('Mesh', [{'name': 'Reach', 'controls': {'Arm.rotateX': 4}}], verify_weights=not trial)
    assert len(host.samples) == int(stage == 'evaluated')
    assert host.plugs['|Arm.rotateX'].value == 1.25 and host.auto and host.undo


@pytest.mark.parametrize('drift', ['blend', 'blend_count'])
@pytest.mark.parametrize('trial', [False, True])
def test_maya_active_pose_rejects_changed_dual_quaternion_mix(maya_pose_controls, drift, trial):
    host = maya_pose_controls
    host.method = 2
    host.callback = lambda: setattr(host, 'drift', drift)
    with pytest.raises(RuntimeError, match='binding|blend'):
        host.trial('Mesh', [{'name': 'Reach', 'controls': {'Arm.rotateY': 4}}], verify_weights=not trial)
    assert len(host.samples) == 1 and host.auto and host.undo
    assert host.plugs['|Arm.rotateY'].value == 1.25


@pytest.mark.parametrize('change', ['count', 'position', 'nonfinite', 'time', 'selection'])
def test_maya_pose_requires_stable_initial_geometry_and_editor_context(maya_pose_controls, change):
    host = maya_pose_controls
    if change == 'time':
        host.before = lambda: setattr(host, 'time', 42)
    elif change == 'selection':
        host.before = lambda: setattr(host, 'selected', ['|Changed'])
    else:
        points = host.baseline()
        if change == 'count':
            points.pop()
        else:
            points[-1].x = float('nan') if change == 'nonfinite' else 98.
        host.baseline = lambda: points
    with pytest.raises((ValueError, RuntimeError)):
        host.run('Mesh', [{'name': 'Reach', 'controls': {'Arm.rotateX': 4}}])
    assert not host.writes and not host.samples and host.auto and host.undo


@pytest.mark.parametrize('packed', [False, True])
@pytest.mark.parametrize('excluded', [[], [0, 7, 1023, 1024, 2048], [12, 13, 14, 2049]])
def test_maya_weight_digest_keeps_native_row_boundaries(maya_pose_controls, packed, excluded):
    from array import array
    import hashlib

    blocks = []
    rows = [[i / 2049., 1. - i / 2049.] for i in range(2050)]

    def fetch(_, indices):
        blocks.append(len(indices))
        data = [w for i in indices for w in rows[i]]
        return (array('d', data) if packed else data), 2

    digest = maya_pose_controls.run.__globals__['_weight_digest']
    reference = array('d', (w for i, row in enumerate(rows) if i not in excluded for w in row))
    assert digest(None, SimpleNamespace(getWeights=fetch), len(rows), 2, excluded) == hashlib.sha256(reference).hexdigest()
    assert blocks == [1024, 1024, 2]


def test_maya_pose_control_cancellation_leaves_no_later_channel_posed(maya_pose_controls):
    host = maya_pose_controls
    poses = [{'name': 'Reach', 'controls': {'Arm.rotateX': 4, 'Arm.rotateY': 2, 'Hand.translateZ': 5}}]

    def cancel(plug, value):
        if plug.name == '|Arm.rotateX' and value == 1.25:
            raise KeyboardInterrupt()

    host.setter = cancel
    with pytest.raises(KeyboardInterrupt):
        host.run('Mesh', poses)
    assert all(plug.value == 1.25 for plug in host.plugs.values())
    assert host.auto and host.undo
    host.setter = lambda *_: None
    assert host.run('Mesh', poses)['restored']


def test_maya_pose_never_adopts_auto_key_change_from_an_undo_callback(maya_pose_controls):
    host = maya_pose_controls

    def change(field, enabled):
        if field == 'undo' and not enabled:
            host.auto = False

    host.toggle = change
    with pytest.raises(RuntimeError):
        host.run('Mesh', [{'name': 'Reach', 'controls': {'Arm.rotateX': 4}}])
    assert host.undo and not host.auto and not host.writes and not host.samples


@pytest.mark.parametrize('edit', ['units', 'time', 'selection', 'undo', 'auto'])
def test_maya_pose_stops_before_next_channel_if_editor_context_changes(maya_pose_controls, edit):
    host = maya_pose_controls

    def change(plug, value):
        if len(host.writes) != 1:
            return
        if edit == 'units':
            host.unit = 4
        elif edit == 'selection':
            host.selected = ['|Other']
        elif edit == 'time':
            host.time = 35
        else:
            setattr(host, edit, True)

    host.setter = change
    with pytest.raises(RuntimeError):
        host.run('Mesh', [{'name': 'Reach', 'controls': {'Arm.rotateX': 4, 'Hand.translateY': 3}}])
    assert not host.samples
    assert host.writes == [('|Arm.rotateX', 40), ('|Arm.rotateX', 1.25)]
    assert host.auto and host.undo


def test_maya_pose_rejects_plug_replacement_even_on_same_node(maya_pose_controls):
    host = maya_pose_controls
    name = '|Arm.rotateX'

    def replace():
        new = host.plug(name)
        new.owner, new.value = host.plugs[name].owner, 40
        host.plugs[name] = new

    host.callback = replace
    with pytest.raises(RuntimeError):
        host.run('Mesh', [{'name': 'Reach', 'controls': {'Arm.rotateX': 4}}])
    assert host.plugs[name].value == 40 and host.writes == [(name, 40)]


def test_maya_pose_prevents_nested_sampling_during_evaluation(maya_pose_controls):
    host = maya_pose_controls

    def nested():
        if len(host.samples) == 1:
            with pytest.raises(RuntimeError, match='in progress'):
                host.run('Mesh', [{'name': 'Other', 'controls': {'Hand.rotateY': 2}}])

    host.callback = nested
    assert host.run('Mesh', [{'name': 'Reach', 'controls': {'Arm.rotateX': 4}}])['restored']
    assert len(host.samples) == 1 and host.auto and host.undo


def test_maya_pose_freezes_the_whole_request_before_resolving_the_scene(maya_pose_controls):
    host = maya_pose_controls
    poses = [{'name': 'Reach', 'controls': {'Arm.rotateX': 4}}]
    selected = [2, 0]
    resolve = host.run.__globals__['mesh_context']

    def on_resolve(name):
        poses[0]['controls']['Arm.rotateX'] = 64
        poses[0]['name'] = 'Edited'
        selected[:] = [1]
        return resolve(name)

    host.run.__globals__['mesh_context'] = on_resolve
    report = host.run('Mesh', poses, vertex_indices=selected)
    assert host.samples == [{'|Arm.rotateX': 40}]
    assert report['poses'][0]['name'] == 'Reach'
    assert [row['vertex'] for row in report['poses'][0]['vertex_displacements']] == [2, 0]


@pytest.mark.parametrize('drift', ['unit', 'channel', 'weight'])
def test_maya_validates_all_pose_inputs_before_the_first_write(maya_pose_controls, drift):
    host = maya_pose_controls
    old = host.baseline

    def baseline():
        if drift == 'channel':
            host.plugs['|Arm.rotateY'].value = 6.5
        elif drift == 'unit':
            host.unit = 100
        else:
            host.rows[1] = [.5, .5]
        return old()

    host.baseline = baseline
    toggles = []
    host.toggle = lambda *args: toggles.append(args)
    with pytest.raises(RuntimeError):
        host.run('Mesh', [{'name': 'Reach', 'controls': {'Arm.rotateX': 4, 'Arm.rotateY': 2}}])
    assert not host.writes and not host.samples and not toggles
    if drift == 'channel':
        assert host.plugs['|Arm.rotateY'].value == 6.5


def test_maya_pose_keeps_the_requested_displacement_indices_across_callbacks(maya_pose_controls):
    host = maya_pose_controls
    indices = [0, 1]
    host.callback = lambda: indices.reverse()
    report = host.run('Mesh', [{'name': 'Reach', 'controls': {'Arm.rotateX': 4}}], vertex_indices=indices)
    assert [row['vertex'] for row in report['poses'][0]['vertex_displacements']] == [0, 1]


def test_maya_pose_refuses_two_aliases_for_one_joint_before_any_edit(maya_pose_controls):
    host = maya_pose_controls
    with pytest.raises(ValueError, match='unique'):
        host.run('Mesh', [{'name': 'Bad', 'rotations': {'Joint': [1, 2, 3], '|Joint': [4, 5, 6]}}])
    assert not host.writes and not host.samples and host.undo and host.auto


def test_maya_pose_rejects_instanced_control_alias_before_sampling(maya_pose_controls):
    host = maya_pose_controls
    shared = host.plug('|Rig|Hand.rotateY')
    host.plugs[shared.name] = host.plugs['|Instance|Hand.rotateY'] = shared
    controls = {shared.name: 5, '|Instance|Hand.rotateY': 14}
    with pytest.raises(ValueError, match='Multiple paths'):
        host.run('Mesh', [{'name': 'Turn', 'controls': controls}])
    assert not host.writes and not host.samples and host.undo and host.auto


def test_maya_pose_keeps_editor_settings_changed_before_sampling(maya_pose_controls):
    host = maya_pose_controls
    original = host.baseline

    def change_undo():
        host.undo = False
        return original()

    host.baseline = change_undo
    with pytest.raises(RuntimeError, match='baseline evaluation'):
        host.run('Mesh', [{'name': 'Reach', 'controls': {'Arm.translateX': 7}}])
    assert not host.writes and not host.samples and not host.undo and host.auto


def test_maya_pose_samples_ui_units_and_restores_exact_channel_values(maya_pose_controls):
    host = maya_pose_controls
    result = host.run('Mesh', [{'name': 'Bend', 'rotations': {'Joint': [1, 2, 3]}},
                               {'name': 'Slide', 'controls': {'Forearm.translateY': 8}}])
    assert result['restored'] and result['ok'] and host.undo and host.auto
    assert host.samples == [
        {'|Joint.rotateX': 10, '|Joint.rotateY': 20, '|Joint.rotateZ': 30, '|Forearm.translateY': 1.25},
        {'|Joint.rotateX': 1.25, '|Joint.rotateY': 1.25, '|Joint.rotateZ': 1.25, '|Forearm.translateY': 80}]
    assert all(plug.value == 1.25 for plug in host.plugs.values())


@pytest.mark.parametrize('drift', ['topology', 'shape', 'cluster', 'joint', 'order', 'lock'])
@pytest.mark.parametrize('trial', [False, True])
def test_maya_pose_checks_binding_while_pose_is_active(maya_pose_controls, drift, trial):
    host = maya_pose_controls
    host.callback = lambda: setattr(host, 'drift', drift)
    poses = [{'name': name, 'controls': {'Hand.translateX': value}} for name, value in [('Lift', 2), ('Lower', 3)]]
    with pytest.raises(RuntimeError, match='binding'):
        if trial:
            host.trial('Mesh', poses, verify_weights=False)
        else:
            host.run('Mesh', poses)
    assert len(host.samples) == 1 and host.auto and host.undo
    assert host.plugs['|Hand.translateX'].value == 1.25


@pytest.mark.parametrize('event', ['disconnect', 'edit', 'replace', 'timeline', 'locked', 'binding'])
def test_maya_pose_preserves_concurrent_edits_and_restores_owned_values(maya_pose_controls, event):
    host = maya_pose_controls
    name = '|Control.rotateX'

    def callback():
        if event == 'disconnect':
            raise ConnectionError('Pose evaluation interrupted')
        if event == 'edit':
            host.plugs[name].value = 99
        elif event == 'replace':
            host.plugs[name] = host.plug(name)
            host.plugs[name].value = 30
        elif event == 'timeline':
            host.selected, host.time = ['|Other'], 16
        elif event == 'locked':
            host.plugs[name].isLocked = True
        elif event == 'binding':
            host.skin = object()

    host.callback = callback
    pose = {'name': 'Lift', 'controls': {'Control.rotateX': 3, 'Hand.translateY': 4}}
    with pytest.raises(ConnectionError if event == 'disconnect' else RuntimeError):
        host.run('Mesh', [pose])
    assert host.plugs['|Hand.translateY'].value == 1.25
    assert host.plugs[name].value == {'edit': 99, 'replace': 30, 'locked': 30}.get(event, 1.25)
    assert host.auto and host.undo
    if event == 'timeline':
        assert host.selected == ['|Other'] and host.time == 16
    if event in ('replace', 'edit', 'locked'):
        assert [value for plug, value in host.writes if plug == name] == [30]


@pytest.fixture
def blender_render(monkeypatch, tmp_path):
    """A mutable scene with Blender-like user counts and render callbacks."""
    from pathlib import Path
    from blender_tools import render

    host = SimpleNamespace(output=tmp_path / 'frame.png', calls=[], removed=[], callback=lambda: None,
                           setter=lambda key, value: None)
    world = ((1., 0., 0., 0.), (0., 1., 0., 0.), (0., 0., 1., 0.), (0., 0., 0., 1.))

    class Camera:
        type = 'CAMERA'
        animation_data = parent = None
        constraints = ()

        def keys(self):
            return ()

    class Inventory(dict):
        def new(self, name, data=None):
            if data is None:
                item = SimpleNamespace(type='PERSP', lens=50., sensor_width=36., sensor_fit='AUTO',
                                       ortho_scale=2., shift_x=0., shift_y=0., clip_start=.1, clip_end=100.,
                                       animation_data=None, keys=lambda: ())
            else:
                item = Camera()
                item.data, item.users_collection = data, ()
                item.matrix_basis = world
                data.users += 1
            item.name, item.users = name, 0
            self[name] = item
            return item

        def remove(self, item, do_unlink=True):
            host.removed.append(item)
            if not do_unlink:
                assert item.users == 0
            if hasattr(item, 'data'):
                item.data.users -= 1
            del self[item.name]

    class Settings(SimpleNamespace):
        def __setattr__(self, key, value):
            super().__setattr__(key, value)
            host.setter(key, value)

    linked = {}

    def link(obj):
        obj.users += 1
        linked[obj.name] = obj
        obj.users_collection += (scene.collection,)

    def unlink(obj):
        obj.users -= 1
        del linked[obj.name]
        obj.users_collection = ()

    def native(**options):
        host.calls.append((scene.camera, vars(settings).copy()))
        if options['write_still']:
            Path(settings.filepath).write_bytes(b'new frame')
        host.callback()
        return {'FINISHED'}

    settings = Settings(filepath='saved', engine='Original', resolution_x=512, resolution_y=256,
                        resolution_percentage=50, pixel_aspect_x=2., pixel_aspect_y=2.,
                        use_border=True, use_sequencer=True, file_extension='.png')
    host.original, host.requested, host.other = Camera(), Camera(), Camera()
    host.saved = vars(settings).copy()
    scene = SimpleNamespace(render=settings, camera=host.original, objects={'Shot': host.requested},
                            collection=SimpleNamespace(objects=SimpleNamespace(link=link, unlink=unlink, get=linked.get)))
    host.data = data = SimpleNamespace(objects=Inventory(), cameras=Inventory())
    host.scene = scene
    bpy = SimpleNamespace(context=SimpleNamespace(scene=scene), data=data, path=SimpleNamespace(abspath=str),
                          ops=SimpleNamespace(render=SimpleNamespace(render=native)))
    monkeypatch.setitem(sys.modules, 'bpy', bpy)
    host.context = bpy.context
    monkeypatch.setattr(render, '_viewport', lambda context: (world, world, 640, 320))
    host.run = lambda viewport=False: render.render_scene(
        str(host.output), camera_name='' if viewport else 'Shot', engine='Test', resolution=(640, 320),
        use_viewport=viewport)
    return host


@pytest.mark.parametrize('viewport', [False, True])
def test_blender_render_publishes_only_after_clean_restore(blender_render, viewport):
    host = blender_render
    result = host.run(viewport)
    assert result['output_path'] == str(host.output) and host.output.read_bytes() == b'new frame'
    assert host.calls[0][1]['resolution_x'] == 640 and host.calls[0][1]['engine'] == 'Test'
    assert host.scene.camera is host.original and vars(host.scene.render) == host.saved
    assert not host.data.objects and not host.data.cameras
    assert len(host.removed) == (2 if viewport else 0)


@pytest.mark.parametrize('interrupted', [False, True])
def test_blender_render_keeps_concurrent_edits_and_restores_owned_fields(blender_render, interrupted):
    host = blender_render

    def edit():
        host.scene.camera = host.other
        host.scene.render.resolution_y = 99
        host.scene.render.pixel_aspect_y = 4.
        if interrupted:
            raise ConnectionError('Render interrupted')

    host.callback = edit
    with pytest.raises(RuntimeError):
        host.run()
    assert host.scene.camera is host.other
    assert vars(host.scene.render) == {**host.saved, 'resolution_y': 99, 'pixel_aspect_y': 4.}
    assert not host.output.exists()


@pytest.mark.parametrize('phase', ['assignment', 'restoration'])
def test_blender_render_rechecks_before_each_assignment_and_publication(blender_render, phase):
    host = blender_render

    def edit(key, value):
        if ((phase == 'assignment' and (key, value) == ('resolution_x', 640))
                or (phase == 'restoration' and (key, value) == ('filepath', 'saved'))):
            host.scene.render.engine = 'Artist'

    host.setter = edit
    with pytest.raises(RuntimeError):
        host.run()
    assert len(host.calls) == int(phase == 'restoration')
    assert vars(host.scene.render) == {**host.saved, 'engine': 'Artist'}
    assert not host.output.exists()


@pytest.mark.parametrize('change', ['external_user', 'camera_data', 'replacement', 'reframed', 'animated'])
def test_blender_render_does_not_delete_a_claimed_preview(blender_render, change):
    host = blender_render

    def edit():
        temp = host.scene.camera
        if change == 'external_user':
            temp.users += 1
        elif change == 'camera_data':
            temp.data.users += 1
        elif change == 'replacement':
            host.data.objects[temp.name] = host.other
        elif change == 'animated':
            temp.animation_data = object()
        else:
            temp.data.ortho_scale = 11

    host.callback = edit
    with pytest.raises(RuntimeError):
        host.run(True)
    assert not host.removed and not host.output.exists()
    assert host.scene.camera is host.original and vars(host.scene.render) == host.saved


@pytest.mark.parametrize('stage', ['link', 'render'])
def test_blender_render_handles_native_cancellation(blender_render, stage):
    host = blender_render

    class Cancelled(BaseException):
        pass

    def cancel(*args):
        raise Cancelled()

    if stage == 'link':
        host.scene.collection.objects.link = cancel
    else:
        host.callback = cancel
    with pytest.raises(Cancelled):
        host.run(True)
    assert not host.data.objects and not host.data.cameras and not host.output.exists()
    assert host.scene.camera is host.original and vars(host.scene.render) == host.saved


@pytest.mark.parametrize('change', ['scene', 'stage', 'cleanup'])
def test_blender_render_rejects_incomplete_scene_or_still_cleanup(blender_render, change):
    from pathlib import Path

    host = blender_render

    def replace_stage(key, value):
        if (key, value) == ('filepath', 'saved'):
            Path(host.calls[-1][1]['filepath']).write_bytes(b'changed during cleanup')

    if change == 'scene':
        host.callback = lambda: setattr(host.context, 'scene', object())
    elif change == 'stage':
        host.setter = replace_stage
    else:
        host.data.cameras.remove = lambda item, **kw: None
    with pytest.raises(RuntimeError):
        host.run(True)
    assert not host.output.exists()
    assert host.scene.camera is host.original and vars(host.scene.render) == host.saved


def test_blender_render_does_not_replace_an_output_created_during_render(blender_render):
    host = blender_render
    host.callback = lambda: host.output.write_bytes(b'artist')
    with pytest.raises(FileExistsError):
        host.run(True)
    assert host.output.read_bytes() == b'artist'
    assert host.scene.camera is host.original and vars(host.scene.render) == host.saved
    assert not host.data.objects and not host.data.cameras


@pytest.fixture
def blender_shape_scene(monkeypatch):
    """Mutable shape datablocks and callbacks at Blender's evaluation boundaries."""
    import array

    from collections import OrderedDict
    from blender_tools import undo_readback
    from blender_tools.Rigging import shape_key_repair as repair

    monkeypatch.setattr(repair, '_CHECKPOINTS', OrderedDict())
    monkeypatch.setattr(undo_readback, '_EXPECTED', OrderedDict())
    host = SimpleNamespace(updates=0, cleared=0, writes=[], callback=lambda phase: None, sampled=[])

    class Points:
        def __init__(self):
            self.co = array.array('f', [0, 0, 0, 1, 2, 3])

        def __len__(self):
            return 2

        def __getitem__(self, index):
            span = slice(index * 3, index * 3 + 3)
            data = self

            class Point:
                @property
                def co(self):
                    return data.co[span]

                @co.setter
                def co(self, values):
                    data.co[span] = array.array('f', values)
                    host.writes.append(data)
                    host.callback('write')

            return Point()

        def foreach_get(self, field, values):
            assert field == 'co'
            values[:] = self.co

        def foreach_set(self, field, values):
            assert field == 'co'
            self.co[:] = values
            host.writes.append(self)
            host.callback('write')

    class Blocks(list):
        def get(self, name):
            return next((key for key in self if key.name == name), None)

    class Key:
        def __init__(self, name, value, mute):
            self.name, self.value, self.mute = name, value, mute
            self.lock_shape, self.data = False, Points()
            self.slider_min, self.slider_max = 0., 1.
            self.relative_key = None

        def as_pointer(self):
            return id(self)

    def update():
        host.updates += 1
        host.callback('update')

    def to_mesh():
        host.sampled.append([(key.value, key.mute) for key in blocks[1:]])
        host.callback('evaluate')
        return SimpleNamespace(vertices=Points(), polygons=Geometry(), loops=Geometry(), edges=host.evaluated_edges)

    def clear():
        host.cleared += 1
        host.callback('release')

    blocks = Blocks([Key('Basis', 0, False), Key('Left', .25, True), Key('Right', .75, False)])
    keys = SimpleNamespace(key_blocks=blocks, reference_key=blocks[0], session_uid=3, use_relative=True,
                           users=1, library=None, override_library=None, is_editable=True, animation_data=None,
                           update_tag=lambda: None)

    class Geometry(list):
        def foreach_get(self, field, values):
            values[:] = array.array(values.typecode, (v for item in self for v in getattr(item, field)))

    vertices = Geometry(SimpleNamespace(index=i, select=i == 0, groups=[], co=(i, 2 * i, 3 * i)) for i in range(2))
    host.data = data = SimpleNamespace(shape_keys=keys, session_uid=2, users=1, is_editable=True,
                                       polygons=Geometry(), loops=Geometry(), vertices=vertices,
                                       edges=Geometry([SimpleNamespace(vertices=(0, 1))]), update=lambda: None)
    obj = SimpleNamespace(name_full='Head', session_uid=1, type='MESH', mode='OBJECT', is_editable=True,
                          library=None, override_library=None, data=data, show_only_shape_key=False, modifiers=[])
    evaluated = SimpleNamespace(original=obj, data=SimpleNamespace(), to_mesh=to_mesh, to_mesh_clear=clear)
    obj.evaluated_get = lambda dg: evaluated
    host.evaluated_edges = Geometry([SimpleNamespace(vertices=(0, 1))])
    host.scene = SimpleNamespace(session_uid=7, frame_current=3, frame_subframe=.25)
    host.layer = SimpleNamespace(update=update, as_pointer=lambda: 51)
    bpy = SimpleNamespace(data=SimpleNamespace(objects={'Head': obj}), context=SimpleNamespace(
        scene=host.scene, view_layer=host.layer, evaluated_depsgraph_get=lambda: None))
    monkeypatch.setitem(sys.modules, 'bpy', bpy)
    monkeypatch.setattr(repair, 'collect_development_context', lambda **kw: {
        'ok': True, 'safe_to_bind': True,
        'objects': [{'mesh': repair._mesh_signature(data),
                     'shape_keys': {'keys': [], 'selected_vertices': [v.index for v in vertices if v.select]}}],
        'fingerprints': {'object:Head': 'bound'}})
    host.keys, host.blocks, host.evaluated = keys, blocks, evaluated
    host.preview = lambda: repair.preview_shape_key_propagation('Head')['context_fingerprint']
    host.apply = lambda: repair.propagate_shape_key_basis('Head', host.preview())
    return host


@pytest.fixture
def blender_shape_sample(blender_shape_scene):
    """Receive an actual repair audit across the same JSON boundary as a caller."""
    from blender_tools.Rigging import shape_key_repair as repair

    host = blender_shape_scene
    samples = [0., .3, 1.]
    preview = repair.preview_shape_key_propagation('Head', samples)
    result = repair.propagate_shape_key_basis('Head', preview['context_fingerprint'], samples)
    host.audit = json.loads(json.dumps(result['audit']))
    host.updates = host.cleared = 0
    host.sampled.clear()
    host.inspect = lambda: repair.inspect_shape_key_propagation(host.audit)
    return host


@pytest.mark.parametrize('edit', ['subset', 'neutral', 'tolerance', 'prior', 'missing', 'expired'])
def test_blender_shape_rejects_unsubstantiated_audits_before_sampling(blender_shape_sample, edit):
    from blender_tools.Rigging import shape_key_repair as repair

    host = blender_shape_sample
    if edit == 'subset':
        host.audit['sample_values'] = [0.]
        host.audit['before_samples'] = {k: v for k, v in host.audit['before_samples'].items() if k.endswith(':0.0')}
    elif edit == 'neutral':
        host.audit['neutral_selected'][0][0] = .00001
    elif edit == 'tolerance':
        host.audit['tolerance'] = .01
    elif edit == 'prior':
        host.audit['before_samples']['Left:0.0'] = 'f' * 64
    elif edit == 'missing':
        host.audit.pop('checkpoint_id', None)
    else:
        repair._CHECKPOINTS.clear()
    with pytest.raises(ValueError, match='evidence'):
        host.inspect()
    assert host.updates == 0 and not host.sampled


@pytest.mark.parametrize('drift', ['scene', 'frame', 'subframe', 'layer', 'key', 'source_edges', 'sample_edges'])
def test_blender_shape_rejects_transient_deformation_changes(blender_shape_sample, drift):
    host = blender_shape_sample

    def callback(phase):
        if phase not in ('evaluate', 'release'):
            return
        posed = phase == 'evaluate'
        if drift == 'scene':
            host.scene.session_uid = 8 if posed else 7
        elif drift == 'frame':
            host.scene.frame_current = 4 if posed else 3
        elif drift == 'subframe':
            host.scene.frame_subframe = .75 if posed else .25
        elif drift == 'layer':
            host.layer.as_pointer = lambda: 52 if posed else 51
        elif drift == 'key':
            host.blocks[2].data.co[3] = 99 if posed else 1
        else:
            edges = host.data.edges if drift == 'source_edges' else host.evaluated_edges
            edges[0].vertices = (1, 0) if posed else (0, 1)

    host.callback = callback
    with pytest.raises((RuntimeError, ValueError)):
        host.inspect()
    assert host.cleared == len(host.sampled) == 1
    assert [(k.value, k.mute) for k in host.blocks[1:]] == [(.25, True), (.75, False)]


@pytest.mark.parametrize('source', [False, True])
def test_blender_shape_rejects_expanded_mesh_before_allocating_sample_buffers(blender_shape_sample, source):
    host = blender_shape_sample

    def callback(phase):
        if phase == 'evaluate':
            edges = host.data.edges if source else host.evaluated_edges
            edges.append(SimpleNamespace(vertices=(1, 0)))
            edges.foreach_get = lambda *_: pytest.fail('Expanded mesh was copied before checking correspondence')
        elif phase == 'release':
            edges = host.data.edges if source else host.evaluated_edges
            edges.pop()
            del edges.foreach_get

    host.callback = callback
    with pytest.raises((ValueError, RuntimeError), match='topology'):
        host.inspect()
    assert host.cleared == len(host.sampled) == 1
    assert [(k.value, k.mute) for k in host.blocks[1:]] == [(.25, True), (.75, False)]


@pytest.mark.parametrize('operation', ['apply', 'undo'])
def test_blender_shape_rollback_survives_cancellation_between_keys(blender_shape_scene, operation):
    from blender_tools.Rigging import shape_key_repair as repair

    class Cancelled(BaseException):
        pass

    host = blender_shape_scene
    left, right = [key.data for key in host.blocks[1:]]
    left.co[0], right.co[0] = 4, 5
    invoke = host.apply
    if operation == 'undo':
        token = host.apply()['checkpoint_id']
        invoke = lambda: repair.undo_shape_key_propagation(token)
    host.writes.clear()
    before = left.co[:], right.co[:], repair._CHECKPOINTS.copy()

    def callback(phase):
        if phase == 'write':
            if len(host.writes) == 2:
                raise RuntimeError('Interrupted batch')
            if len(host.writes) == 3:
                raise Cancelled('Interrupted during rollback')

    host.callback = callback
    with pytest.raises(Cancelled):
        invoke()
    assert (left.co, right.co, repair._CHECKPOINTS) == before
    assert invoke()['ok']


def test_blender_shape_defers_cancellation_until_control_restore_finishes(blender_shape_sample, monkeypatch):
    class Cancelled(BaseException):
        pass

    host = blender_shape_sample
    left, right = host.blocks[1:]
    interrupted = []

    def edit(key, name, value):
        object.__setattr__(key, name, value)
        if key is left and name == 'value' and value == .25 and not interrupted:
            interrupted.append(True)
            raise Cancelled('Cancellation after restoring the first slider')

    monkeypatch.setattr(type(left), '__setattr__', edit)
    with pytest.raises(Cancelled):
        host.inspect()
    assert [(k.value, k.mute) for k in (left, right)] == [(.25, True), (.75, False)]
    assert host.inspect()['ok']


def test_blender_shape_reverts_repair_if_evaluated_edges_change(blender_shape_scene):
    from blender_tools.Rigging import shape_key_repair as repair

    host = blender_shape_scene
    host.blocks[1].data.co[0] = 4

    def callback(phase):
        if host.writes and phase in ('evaluate', 'release'):
            host.evaluated_edges[0].vertices = (1, 0) if phase == 'evaluate' else (0, 1)

    host.callback = callback
    with pytest.raises((RuntimeError, ValueError)):
        host.apply()
    assert host.blocks[1].data.co[0] == 4 and not repair._CHECKPOINTS
    assert host.cleared == len(host.sampled)


@pytest.mark.parametrize('nested', ['inspect', 'apply', 'undo'])
def test_blender_shape_blocks_reentrant_writes_and_releases_ownership(blender_shape_scene, nested):
    from blender_tools.Rigging import shape_key_repair as repair

    host = blender_shape_scene
    host.blocks[1].data.co[0] = 4
    result = host.apply()
    host.writes.clear()
    attempted = []

    def callback(phase):
        if phase != 'evaluate' or attempted:
            return
        attempted.append(nested)
        invoke = {'inspect': lambda: repair.inspect_shape_key_propagation(result['audit']),
                  'undo': lambda: repair.undo_shape_key_propagation(result['checkpoint_id']),
                  'apply': host.apply}
        with pytest.raises(RuntimeError, match='already in progress'):
            invoke[nested]()

    host.callback = callback
    assert repair.inspect_shape_key_propagation(result['audit'])['ok']
    assert attempted == [nested] and not host.writes
    assert host.blocks[1].data.co[0] == 0
    assert repair.undo_shape_key_propagation(result['checkpoint_id'])['ok']
    assert host.blocks[1].data.co[0] == 4


def test_blender_shape_pins_nested_measurements_until_sampling_ends(blender_shape_sample):
    host = blender_shape_sample

    def callback(phase):
        if phase == 'evaluate':
            host.audit['before_samples'].clear()

    host.callback = callback
    assert host.inspect()['ok']
    with pytest.raises(ValueError, match='evidence'):
        host.inspect()


def test_blender_shape_lost_evidence_during_sampling_never_verifies(blender_shape_sample):
    from blender_tools.Rigging import shape_key_repair as repair

    host = blender_shape_sample

    def callback(phase):
        if phase == 'evaluate':
            repair._CHECKPOINTS.clear()

    host.callback = callback
    with pytest.raises(RuntimeError, match='evidence changed'):
        host.inspect()
    assert [(k.value, k.mute) for k in host.blocks[1:]] == [(.25, True), (.75, False)]


def test_blender_shape_samples_requested_native_values_and_restores_controls(blender_shape_sample):
    host = blender_shape_sample
    assert host.inspect()['sample_count'] == host.cleared == 6
    for index, row in enumerate(host.sampled):
        assert row[index // 3][0] == pytest.approx([0, .3, 1][index % 3])
        assert row[1 - index // 3][0] == 0 and not any(mute for _, mute in row)
    assert [(k.value, k.mute) for k in host.blocks[1:]] == [(.25, True), (.75, False)]


@pytest.mark.parametrize('event', ['slider', 'mute', 'replacement', 'datablock', 'evaluated', 'coordinates',
                                   'after_restore', 'interrupt'])
def test_blender_shape_samples_reject_callback_drift_without_overwriting_edits(blender_shape_sample, event):
    import copy

    host = blender_shape_sample
    left, right = host.blocks[1:]

    def callback(phase):
        if event == 'after_restore' and phase == 'update' and host.updates == 7:
            right.data.co[0] = 19
        if host.updates != 2:
            return
        if event == 'slider' and phase == 'update':
            left.value = .55
        elif event == 'mute' and phase == 'release':
            right.mute = True
        elif event == 'replacement' and phase == 'update':
            host.blocks[1] = copy.copy(left)
        elif event == 'datablock' and phase == 'update':
            host.keys.session_uid += 1
        elif event == 'evaluated' and phase == 'update':
            host.evaluated.data.shape_keys = copy.deepcopy(host.keys)
            host.evaluated.data.shape_keys.key_blocks[1].value = .99
        elif event == 'coordinates' and phase == 'evaluate':
            right.data.co[0] = 19
        elif event == 'interrupt' and phase == 'update':
            raise ConnectionError('Scene evaluation interrupted')

    host.callback = callback
    with pytest.raises(ConnectionError if event == 'interrupt' else RuntimeError):
        host.inspect()
    assert host.cleared == len(host.sampled)
    if event == 'datablock':
        assert not left.mute and right.value == 0
    else:
        assert right.value == .75 and right.mute is (event == 'mute')
        if event == 'replacement':
            assert host.blocks[1].value == pytest.approx(.3) and not host.blocks[1].mute
        else:
            assert left.mute and left.value == (.55 if event == 'slider' else .25)
    if event in ('coordinates', 'after_restore'):
        assert right.data.co[0] == 19


def test_blender_shape_basis_change_still_supports_verified_undo(blender_shape_scene):
    from blender_tools import undo_readback
    from blender_tools.Rigging import shape_key_repair as repair

    host = blender_shape_scene
    left, right = [key.data for key in host.blocks[1:]]
    left.co[0], right.co[0] = 4, 5
    result = host.apply()
    assert result['verification']['temporary_pose_sampling']
    assert all(result['verification']['checks'].values())
    assert left.co[0] == right.co[0] == 0
    checkpoint = result['checkpoint_id']
    assert repair.undo_shape_key_propagation(checkpoint)['ok']
    assert left.co[0] == 4 and right.co[0] == 5
    assert all(undo_readback.inspect_restored_shapes(checkpoint).values())


@pytest.mark.parametrize('operation', ['apply', 'inspect', 'undo', 'redo'])
@pytest.mark.parametrize('change', ['replace', 'reorder', 'basis', 'relative', 'topology'])
def test_blender_shape_rejects_stale_binding_before_mutation(blender_shape_scene, operation, change):
    import copy
    from blender_tools import undo_readback
    from blender_tools.Rigging import shape_key_repair as repair

    host = blender_shape_scene
    host.blocks[1].data.co[0], host.blocks[2].data.co[0] = 4, 5
    if operation == 'apply':
        preview = host.preview()
        invoke = lambda: repair.propagate_shape_key_basis('Head', preview)
    else:
        result = host.apply()
        original_token = token = result['checkpoint_id']
        if operation == 'redo':
            token = repair.undo_shape_key_propagation(token)['redo_checkpoint_id']
        if operation == 'inspect':
            invoke = lambda: repair.inspect_shape_key_propagation(result['audit'])
        else:
            invoke = lambda: repair.undo_shape_key_propagation(token)

    if change == 'replace':
        host.blocks[1] = copy.deepcopy(host.blocks[1])
    elif change == 'reorder':
        host.blocks[1], host.blocks[2] = host.blocks[2], host.blocks[1]
    elif change == 'basis':
        host.keys.reference_key = host.blocks[1]
    elif change == 'relative':
        host.blocks[1].relative_key = host.blocks[2]
    else:
        host.data.edges.clear()  # Vertex count and all coordinates are unchanged.

    before = len(host.writes), host.updates
    with pytest.raises(ValueError):
        invoke()
    assert (len(host.writes), host.updates) == before
    if operation == 'redo':
        assert not undo_readback.inspect_restored_shapes(original_token)['coordinates_restored']


def test_blender_shape_preview_binds_exact_samples(blender_shape_scene):
    from blender_tools.Rigging import shape_key_repair as repair

    host = blender_shape_scene
    with pytest.raises(ValueError):
        repair.propagate_shape_key_basis('Head', host.preview(), [0, .75, 1])
    assert not host.writes and not host.updates


@pytest.mark.parametrize('operation', ['apply', 'undo', 'redo'])
def test_blender_shape_interruption_restores_rows_and_retains_checkpoint(blender_shape_scene, operation):
    from blender_tools.Rigging import shape_key_repair as repair

    class Cancelled(BaseException):
        pass

    host = blender_shape_scene
    left, right = [key.data for key in host.blocks[1:]]
    left.co[0], right.co[0] = 4, 5
    invoke = host.apply
    if operation != 'apply':
        token = host.apply()['checkpoint_id']
        if operation == 'redo':
            token = repair.undo_shape_key_propagation(token)['redo_checkpoint_id']
        invoke = lambda: repair.undo_shape_key_propagation(token)

    before = left.co[:], right.co[:], dict(repair._CHECKPOINTS)

    def cancel(phase):
        if phase == 'write':
            host.callback = lambda phase: None
            raise Cancelled()

    host.callback = cancel
    with pytest.raises(Cancelled):
        invoke()
    assert (left.co, right.co, repair._CHECKPOINTS) == before
    assert invoke()['ok']
    assert (left.co[0], right.co[0]) == ((4, 5) if operation == 'undo' else (0, 0))


def test_blender_shape_rejects_clamped_sample_before_changing_controls(blender_shape_sample):
    host = blender_shape_sample
    host.blocks[1].slider_max = .5
    with pytest.raises(ValueError, match='sample value'):
        host.inspect()
    assert not host.updates and not host.writes


@pytest.mark.parametrize('change', ['range', 'relative'])
def test_blender_shape_stops_before_sampling_changed_inputs(blender_shape_sample, change):
    host = blender_shape_sample

    def callback(phase):
        if phase == 'update' and host.updates == 1:
            if change == 'range':
                host.blocks[1].slider_max = .26  # Original value .25 still fits, next sample .3 does not.
            else:
                host.blocks[1].relative_key = host.blocks[2]

    host.callback = callback
    with pytest.raises(RuntimeError):
        host.inspect()
    assert len(host.sampled) == (1 if change == 'range' else 0)
    assert [(k.value, k.mute) for k in host.blocks[1:]] == [(.25, True), (.75, False)]


def test_blender_shape_undo_does_not_consume_checkpoint_on_interrupt(blender_shape_scene, monkeypatch):
    from collections import OrderedDict
    from blender_tools.Rigging import shape_key_repair as repair

    class Cancelled(BaseException):
        pass

    class InterruptPublication(OrderedDict):
        interrupt = False

        def __setitem__(self, key, value):
            super().__setitem__(key, value)
            if self.interrupt:
                self.interrupt = False
                raise Cancelled()

    host = blender_shape_scene
    cache = InterruptPublication()
    monkeypatch.setattr(repair, '_CHECKPOINTS', cache)
    host.blocks[1].data.co[0] = 4
    result = host.apply()
    assert result['changed_key_count'] == 1
    token = result['checkpoint_id']
    # The active selection can change between edits. Undo still owns only
    # the original points, and leaves the new selection untouched.
    host.data.vertices[0].select, host.data.vertices[1].select = False, True
    cache.interrupt = True
    with pytest.raises(Cancelled):
        repair.undo_shape_key_propagation(token)
    assert host.blocks[1].data.co[0] == 0 and list(cache) == [token]
    redo = repair.undo_shape_key_propagation(token)['redo_checkpoint_id']
    assert list(cache) == [redo] and host.blocks[1].data.co[0] == 4
    assert [vertex.select for vertex in host.data.vertices] == [False, True]


def test_blender_shape_rollback_only_owns_complete_unchanged_points(blender_shape_scene):
    host = blender_shape_scene
    host.data.vertices[1].select = True
    left = host.blocks[1].data
    left.co[0], left.co[3] = 4, 5

    def callback(phase):
        if phase == 'write' and len(host.writes) == 1:
            left.co[4] = 11
            raise ConnectionError('Interrupted after an artist changed the second point')

    host.callback = callback
    with pytest.raises(RuntimeError, match='rollback could not be verified'):
        host.apply()
    assert list(left.co) == [4, 0, 0, 1, 11, 3]


@pytest.mark.parametrize('change', ['topology', 'lock', 'relative'])
def test_blender_shape_rechecks_each_target_during_write(blender_shape_scene, change):
    host = blender_shape_scene
    left, right = [key.data for key in host.blocks[1:]]
    left.co[0], right.co[0] = 4, 5

    def callback(phase):
        if phase == 'write' and len(host.writes) == 1:
            if change == 'topology':
                host.data.edges.clear()
            elif change == 'lock':
                host.blocks[2].lock_shape = True
            else:
                host.blocks[2].relative_key = host.blocks[1]

    host.callback = callback
    with pytest.raises(RuntimeError):
        host.apply()
    assert right.co[0] == 5 and right not in host.writes
    # The first point can only be returned when its topology still matches.
    assert left.co[0] == (0 if change == 'topology' else 4)


@pytest.mark.parametrize('event', ['prior', 'later', 'unselected'])
def test_blender_shape_rollback_only_restores_owned_coordinates(blender_shape_scene, event):
    host = blender_shape_scene
    left, right = [key.data for key in host.blocks[1:]]
    left.co[0], right.co[0] = 4, 5

    def callback(phase):
        if phase == 'write' and len(host.writes) == 1:
            if event == 'prior':
                # A concurrent edit exactly matching the planned second target
                # is still not a write owned by this batch.
                right.co[0] = 0
            elif event == 'unselected':
                left.co[3] = 11
            else:
                left.co[0] = 7

    host.callback = callback
    with pytest.raises(RuntimeError):
        host.apply()
    if event == 'prior':
        assert left.co[0] == 4 and right.co[0] == 0 and right not in host.writes
    elif event == 'unselected':
        assert left.co[0] == 4 and left.co[3] == 11 and right.co[0] == 5
    else:
        assert left.co[0] == 7 and right.co[0] == 5


def test_blender_trim_uses_bound_slot_and_checks_every_retained_key(monkeypatch):
    from collections import namedtuple
    from blender_tools import animation
    from tech_connector.bridges.blender.operation_code import blender_operation_code

    class Points(list):
        def remove(self, point, *, fast):
            assert fast
            super().remove(point)

    coord = namedtuple("Coordinate", "x y")

    def curve():
        points = Points(SimpleNamespace(co=coord(i, i + 1), interpolation="BEZIER", easing="AUTO",
                                        handle_left_type="AUTO", handle_right_type="AUTO") for i in range(7))
        return SimpleNamespace(sampled_points=[], data_path="location", array_index=1, extrapolation="CONSTANT",
                               keyframe_points=points, update=lambda: None)

    other, animated = curve(), curve()
    strip = SimpleNamespace(channelbags=[SimpleNamespace(slot_handle=1, fcurves=[other]),
                                         SimpleNamespace(slot_handle=2, fcurves=[animated])])
    clip = SimpleNamespace(name="Walk", session_uid=33, layers=[SimpleNamespace(strips=[strip])], fcurves=[other])
    source = SimpleNamespace(name="Person", session_uid=5, animation_data=SimpleNamespace(
        action=clip, action_slot=SimpleNamespace(handle=2)))
    scene = SimpleNamespace(objects={"Person": source}, session_uid=14)
    monkeypatch.setitem(sys.modules, "bpy", SimpleNamespace(context=SimpleNamespace(scene=scene)))
    params = {"armature": "Person", "action": "Walk", "frame_range": [2, 4], "cleanup": ["trim frame range"]}
    exec(blender_operation_code("blender.clean_animation", params), {})
    assert all(animation.inspect_trimmed_action(**params).values())
    assert [pt.co.x for pt in animated.keyframe_points] == [2, 3, 4]
    assert len(other.keyframe_points) == 7
    animated.keyframe_points[1].co = coord(3, -5)
    assert not animation.inspect_trimmed_action(**params)["keys_match"]
    with pytest.raises(ValueError, match="Only timeline"):
        animation.trim_action("Person", "Walk", [2, 3], ["resample"])


def test_blender_imported_rig_switch_requires_the_actual_driver(monkeypatch):
    import runpy
    from pathlib import Path

    monkeypatch.setitem(sys.modules, "bpy", SimpleNamespace())
    path = Path(__file__).resolve().parents[2] / "blender_tools/Rigging/rigging_host_adapter.py"
    inspect = runpy.run_path(str(path))["_control_switch_matches"]
    control = object()
    target = SimpleNamespace(id=control, data_path='["ik_fk_blend"]')
    variable = SimpleNamespace(name="blend", type="SINGLE_PROP", targets=[target])
    curve = SimpleNamespace(data_path="key.influence", mute=False, is_valid=True, driver=SimpleNamespace(
        type="SCRIPTED", expression="1-blend", is_valid=True, variables=[variable]))
    rig = SimpleNamespace(animation_data=SimpleNamespace(drivers=[curve]))
    constraint = SimpleNamespace(influence=.8, path_from_id=lambda attr: "key." + attr)
    assert inspect(rig, constraint, control, .2, invert=True)
    target.id = object()
    assert not inspect(rig, constraint, control, .2, invert=True)
    target.id = control
    curve.driver.expression = "blend"
    assert not inspect(rig, constraint, control, .2, invert=True)


def test_reading_a_bake_reconstructs_sampled_positions_without_changing_time(monkeypatch):
    from blender_tools import animation

    curves = []
    for name, values in (("location", [1, 0, 0]), ("scale", [1, 1, 1]), ("rotation_euler", [0, 0, 0])):
        for index, value in enumerate(values):
            curves.append(SimpleNamespace(
                data_path=name, array_index=index, mute=False, is_valid=True, modifiers=[], group=None,
                sampled_points=[], keyframe_points=[SimpleNamespace(co=SimpleNamespace(x=i)) for i in [1, 2]],
                evaluate=lambda frame, constant=value: constant))
    clip = SimpleNamespace(session_uid=19, users=1, fcurves=curves)
    data = SimpleNamespace(action=clip, use_nla=False, action_blend_type="REPLACE", action_influence=1.,
                           nla_tracks=[], drivers=[])
    source = SimpleNamespace(name="Camera", session_uid=7, data=None, animation_data=None, parent=None,
                             constraints=[], pose=None)
    clone = SimpleNamespace(session_uid=10, animation_data=data, name="Camera_Baked", rotation_mode="XYZ",
                            delta_location=(0, 0, 0), delta_rotation_euler=(0, 0, 0),
                            delta_rotation_quaternion=(1, 0, 0, 0), delta_scale=(1, 1, 1),
                            constraints=[], parent=None, pose=None)
    scene = SimpleNamespace(session_uid=5, objects={source.name: source, clone.name: clone},
                            frame_current=8, frame_subframe=0)
    bpy = SimpleNamespace(context=SimpleNamespace(scene=scene, selected_objects=[source],
                          view_layer=SimpleNamespace(objects=SimpleNamespace(active=source))))
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    mathutils = SimpleNamespace(Vector=tuple, Euler=lambda xyz, order: xyz, Quaternion=tuple,
                                Matrix=SimpleNamespace(LocRotScale=lambda loc, rot, scale: [loc, rot, scale]))
    monkeypatch.setitem(sys.modules, "mathutils", mathutils)
    key = (1, 2, True, ("Camera",), 1, .0001)
    snapshot = (animation._bake_context(bpy), [1, 2],
                [(source.name, animation._source_motion_identity(source))], [(clone.name, clone.session_uid)],
                [[1, 0, 0, 0, 0, 0, 1, 1, 1] * 2])
    monkeypatch.setitem(animation._BAKE_REFERENCES, key, snapshot)
    assert animation.inspect_baked_motion(*key) == {"matrix_errors": 0, "independent_actions": True}
    curves[0].evaluate = lambda frame: 1.75 if frame == 2 else 1.
    assert animation.inspect_baked_motion(*key)["matrix_errors"] == 1
    curves[0].keyframe_points.pop()
    with pytest.raises(ValueError, match="incomplete"):
        animation.inspect_baked_motion(*key)
    assert scene.frame_current == 8


def test_facial_keys_require_both_curve_and_evaluated_values(monkeypatch):
    from maya_tools import operation_readback as reader

    keys = {"Brow.ty": [.75], "Mouth.tx": [-.3]}
    values = {"Brow.ty": .75, "Mouth.tx": -.3}
    cmds = SimpleNamespace(ls=lambda node, **kw: [node], objExists=lambda node: node in values,
                           currentTime=lambda **kw: 12, keyframe=lambda plug, **kw: keys[plug],
                           getAttr=lambda plug, **kw: values[plug])
    monkeypatch.setitem(sys.modules, "maya", SimpleNamespace(cmds=cmds))
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    request = dict(values)
    reader.remember_facial_controls(request)
    assert reader.inspect_facial_controls(request) == {"incorrect_keys": [], "time_preserved": True}
    values["Brow.ty"] = 0
    keys["Mouth.tx"] = []
    assert reader.inspect_facial_controls(request)["incorrect_keys"] == ["Brow.ty", "Mouth.tx"]
    with pytest.raises(ValueError, match="single frame"):
        reader.inspect_facial_controls(request, frame_range=[1, 12])
