from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from blender_tools.animation import set_keyframe
from blender_tools.io import export_fbx
from blender_tools.validation import inspect_generalist_asset
from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
from tech_connector.game_engine.integration.dcc_production_workflow_service import PRODUCTION_WORKFLOWS


def _install_bpy(monkeypatch, bpy) -> None:
    monkeypatch.setitem(__import__("sys").modules, "bpy", bpy)


def test_blender_keyframe_and_inspector_prove_authored_animation(monkeypatch) -> None:
    material = object()
    inserted = []
    curves = []

    def insert(**kwargs):
        inserted.append(kwargs)
        index = kwargs['index']
        points = [SimpleNamespace(co=(1., 0.)), SimpleNamespace(co=(kwargs['frame'], obj.location[index]))]
        curves.append(SimpleNamespace(data_path=kwargs['data_path'], array_index=index,
                                      keyframe_points=points,
                                      evaluate=lambda frame: next(p.co[1] for p in points if p.co[0] == frame)))
        return True

    obj = SimpleNamespace(
        name="TC_WorkflowMesh",
        type="MESH",
        location=[0.0, 0.0, 0.0],
        data=SimpleNamespace(polygons=[object()] * 6, uv_layers=[object()]),
        material_slots=[SimpleNamespace(material=material)],
        path_from_id=lambda key: key,
        animation_data=SimpleNamespace(action=SimpleNamespace(fcurves=curves, users=1, use_fake_user=False),
                                       drivers=[], nla_tracks=[]),
        keyframe_insert=insert,
    )
    bpy = SimpleNamespace(
        data=SimpleNamespace(
            objects=SimpleNamespace(get=lambda name: obj if name == obj.name else None),
            materials=SimpleNamespace(get=lambda name: material if name == "TC_WorkflowMaterial" else None),
        ),
    )
    _install_bpy(monkeypatch, bpy)

    key = set_keyframe(obj.name, "location", 24, 2.0, index=0)
    inspected = inspect_generalist_asset(obj.name, "TC_WorkflowMaterial", 1, 24)

    assert key["ok"] and obj.location[0] == 2.0
    assert inserted == [{"data_path": "location", "index": 0, "frame": 24}]
    assert inspected["parity_checks"] == {
        "topology": True,
        "UV and materials": True,
        "animation range": True,
    }


def _fbx_bytes(names, *, version=7400, bones=(), armatures=()):
    """Binary FBX records with real offsets and Model properties, no mesh payload."""
    import struct

    record = struct.Struct('<IIIB' if version < 7500 else '<QQQB')
    header = b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack('<I', version)
    null = bytes(record.size)
    body = bytearray()
    start = len(header) + record.size + len(b"Objects")

    def string(value):
        return b'S' + struct.pack('<I', len(value)) + value

    types = [(n, b'Null' if n in armatures else b'Mesh') for n in names] + [(n, b'LimbNode') for n in bones]
    for index, (name, kind) in enumerate(types):
        args = b'L' + struct.pack('<q', 101 + index) + string(name.encode() + b'\x00\x01Model') + string(kind)
        end = start + len(body) + record.size + len(b'Model') + len(args)
        body.extend(record.pack(end, 3, len(args), 5) + b'Model' + args)
    body.extend(null)
    return header + record.pack(start + len(body), 0, 0, 7) + b'Objects' + body + null


@pytest.fixture
def blender_export(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from tech_connector.bridges.blender.operation_code import blender_operation_code

    host = SimpleNamespace(
        target=tmp_path / 'asset.fbx', calls=[], edits=[], frame_moves=[], stage=None,
        on_export=lambda: None, on_restore=lambda: None,
        status={'FINISHED'}, build=_fbx_bytes)

    class Data:
        def __init__(self, name):
            self.name = name
            self.session_uid = id(self)

        def as_pointer(self):
            return self.session_uid

    class Object(Data):
        def __init__(self, name):
            super().__init__(name)
            self.data = Data(name)
            self.type = 'MESH'
            self.parent = None

        def select_set(self, flag):
            host.edits.append((self.name, flag))
            if flag and self not in host.selected:
                host.selected.append(self)
            elif not flag and self in host.selected:
                host.selected.remove(self)

    class Objects(list):
        def get(self, name):
            return next((item for item in self if item.name == name), None)

        def __contains__(self, value):
            return bool(self.get(value)) if isinstance(value, str) else super().__contains__(value)

    class Scene(Data):
        frame_current = 4
        frame_subframe = .25

        def __init__(self, name):
            super().__init__(name)
            self.frame_start = 1
            self.frame_end = 24

        def frame_set(self, value, subframe):
            host.frame_moves.append((value, subframe))
            self.frame_current, self.frame_subframe = value, subframe

        def __setattr__(self, name, value):
            # Mirror range clamping, including possible data loss during rollback.
            if name in ('frame_start', 'frame_end') and hasattr(self, name):
                host.edits.append((name, value))
                if name == 'frame_start' and value > self.frame_end:
                    self.frame_end = value
                if name == 'frame_end' and value < self.frame_start:
                    self.frame_start = value
            super().__setattr__(name, value)
            if hasattr(self, "callback"):
                self.callback(name, value)

    class Context:
        mode = 'OBJECT'
        override = None

        @property
        def selected_objects(self):
            return list(self.override if self.override is not None else host.selected)

        @contextmanager
        def temp_override(self, **kwargs):
            assert self.override is None
            self.override = kwargs['selected_objects']
            try:
                yield self
            finally:
                self.override = None
                host.on_restore()

    objects = Objects(Object(n) for n in ('Original', 'Gear', 'Hélice', 'Artist'))
    host.obj = Object
    host.selected = [objects[0]]
    host.layer = Data('Layer')
    host.layer.objects = objects
    objects.active = objects[0]
    host.objects = objects
    host.scene = Scene('Shot')
    host.scene.objects = objects
    ctx = host.context = Context()
    ctx.scene, ctx.view_layer = host.scene, host.layer

    def export(filepath, **kwargs):
        scope = ctx.selected_objects if kwargs['use_selection'] else objects
        names = [o.name for o in scope]
        host.calls.append((names, host.scene.frame_start, host.scene.frame_end, kwargs))
        host.stage = Path(filepath)
        host.stage.write_bytes(host.build(names))
        host.on_export()
        return host.status

    def run(generated=False, **options):
        if generated:
            import contextlib
            import io
            import json
            args = dict(output_path=str(host.target), selection=['Gear', 'Hélice'])
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                exec(blender_operation_code("blender.export_fbx", dict(args, **options)), {})
            return json.loads(output.getvalue())
        args = dict(object_names=['Gear', 'Hélice'], start_frame=31, end_frame=45)
        return export_fbx(str(host.target), **dict(args, **options))

    bpy = SimpleNamespace(context=ctx, data=SimpleNamespace(objects=objects),
                          ops=SimpleNamespace(export_scene=SimpleNamespace(fbx=export)))
    _install_bpy(monkeypatch, bpy)
    host.run = run
    return host


def test_blender_fbx_export_checks_scope_and_reports_requested_axes(blender_export) -> None:
    host = blender_export
    result = host.run(selected_only=False, object_names=None, axis_forward="-Z", axis_up="Y")
    assert result["objects"] == [o.name for o in host.objects]
    assert result["axis_forward"] == "-Z" and result["axis_up"] == "Y"
    assert host.calls[0][3]["axis_forward"] == "-Z" and host.calls[0][3]["axis_up"] == "Y"
    assert host.target.read_bytes() == _fbx_bytes(result["objects"])
    assert "parity_checks" not in result and 'coordinate fidelity' in result["verification_scope"]


@pytest.mark.parametrize('generated', [False, True])
@pytest.mark.parametrize('version', [7400, 7500])
def test_blender_export_has_an_independent_file_and_restores_context(blender_export, generated, version):
    host = blender_export
    host.build = lambda names: _fbx_bytes(names, version=version)
    result = host.run(generated)
    names = ['Gear', 'Hélice']
    assert result['ok'] and result['selected' if generated else 'objects'] == names
    assert host.target.read_bytes() == host.build(names) and host.stage != host.target
    assert host.calls[0][:3] == (names, 1 if generated else 31, 24 if generated else 45)
    assert host.calls[0][3]['axis_up'] == ('Z' if generated else 'Y')
    assert (host.scene.frame_start, host.scene.frame_end) == (1, 24)
    assert host.selected == [host.objects[0]] and host.layer.objects.active == host.objects[0]
    assert not host.frame_moves and host.context.override is None
    assert [name for name, _ in host.edits if not name.startswith('frame_')] == []


@pytest.mark.parametrize('generated', [False, True])
@pytest.mark.parametrize('fault', ['missing', 'wrong', 'duplicate', 'extra', 'bytes', 'truncated', 'cancel'])
def test_blender_export_rejects_wrong_models_even_when_operator_claims_success(blender_export, generated, fault):
    host = blender_export

    def fake(names):
        if fault == 'missing':
            return _fbx_bytes(names[:1])
        if fault == 'wrong':
            return _fbx_bytes(['Gear', 'Artist'])
        if fault == 'duplicate':
            return _fbx_bytes(names + names[:1])
        if fault == 'extra':
            return _fbx_bytes(names + ['Artist'])
        if fault == 'bytes':
            return b'not a binary FBX'
        if fault == 'truncated':
            return _fbx_bytes(names)[:-17]
        host.status = {'CANCELLED'}
        return _fbx_bytes(names)

    host.build = fake
    with pytest.raises((RuntimeError, ValueError)):
        host.run(generated)
    assert not host.target.exists() and host.selected == [host.objects[0]]
    assert (host.scene.frame_start, host.scene.frame_end) == (1, 24)


@pytest.mark.parametrize('generated', [False, True])
@pytest.mark.parametrize('change', ['selection', 'active', 'frame', 'range', 'object', 'data', 'scene', 'interrupt'])
def test_blender_export_never_overwrites_an_artist_change(blender_export, generated, change):
    host = blender_export
    artist = host.objects[-1]

    def intervene():
        if change == 'selection':
            host.selected = [artist]
        elif change == 'active':
            host.layer.objects.active = artist
        elif change == 'frame':
            host.scene.frame_current = 19
        elif change == 'range':
            host.scene.frame_end = 70
        elif change == 'object':
            host.objects[1] = host.obj('Gear')
        elif change == 'data':
            host.objects[1].data = artist.data
        elif change == 'scene':
            host.context.scene = type(host.scene)('Other')
        else:
            raise KeyboardInterrupt

    host.on_export = intervene
    with pytest.raises(KeyboardInterrupt if change == 'interrupt' else (RuntimeError, ValueError)):
        host.run(generated)
    assert not host.target.exists() and host.context.override is None
    assert host.selected == [artist if change == 'selection' else host.objects[0]]
    assert host.layer.objects.active is (artist if change == 'active' else host.objects[0])
    assert host.scene.frame_current == (19 if change == 'frame' else 4)
    assert host.scene.frame_end == (70 if change == 'range' else 24)
    assert host.scene.frame_start == 1


@pytest.mark.parametrize('generated', [False, True])
def test_blender_export_retains_a_concurrent_output(blender_export, generated):
    host = blender_export
    host.on_export = lambda: host.target.write_bytes(b'artist')
    with pytest.raises((OSError, RuntimeError)):
        host.run(generated)
    assert host.target.read_bytes() == b'artist'


@pytest.mark.parametrize('event', ['same_contents', 'modified', 'deleted', 'normal'])
def test_blender_export_overwrite_requires_unchanged_reviewed_destination(blender_export, event):
    host = blender_export
    host.target.write_bytes(b'original')

    def intervene():
        if event == 'deleted':
            host.target.unlink()
        elif event != 'normal':
            host.target.rename(host.target.with_name('previous'))
            host.target.write_bytes(b'original' if event == 'same_contents' else b'changed')

    host.on_export = intervene
    if event == 'normal':
        assert host.run(overwrite=True)['ok']
        assert host.target.read_bytes() == _fbx_bytes(['Gear', 'Hélice'])
    else:
        with pytest.raises((OSError, RuntimeError)):
            host.run(overwrite=True)
        if event == 'deleted':
            assert not host.target.exists()
        else:
            assert host.target.read_bytes() == (b'original' if event == 'same_contents' else b'changed')


@pytest.mark.parametrize('defect', ['id', 'type', 'corrupt', 'missing_end', 'bad_offset', 'limb'])
def test_blender_model_table_rejects_ambiguous_records(blender_export, defect):
    host = blender_export

    def malformed(names):
        data = _fbx_bytes(names)
        if defect == 'id':
            return data.replace(b'L' + (102).to_bytes(8, 'little'), b'L' + (101).to_bytes(8, 'little'))
        if defect == 'type':
            return data.replace(b'Mesh', b'Null', 1)
        if defect == 'corrupt':
            return data.replace(b'\x00\x01Model', b'\x00\x01Other', 1)
        if defect == 'missing_end':
            return data[:-1]
        if defect == 'bad_offset':
            return data[:27] + bytes(4) + data[31:]
        return _fbx_bytes(names, bones=['unrelated'])

    if defect == 'type':
        host.objects[1].type = 'CAMERA'
    host.build = malformed
    with pytest.raises((ValueError, RuntimeError)):
        host.run()
    assert not host.target.exists()


@pytest.mark.parametrize('change', ['stage', 'replace', 'late_range', 'stage_link', 'cancel'])
def test_blender_export_requires_stable_evidence_through_cleanup(blender_export, change):
    import os

    host = blender_export

    def edit():
        if change == 'stage':
            host.stage.write_bytes(b'artist')
        elif change == 'replace':
            prior = host.stage.rename(host.stage.with_suffix('.prior'))
            host.stage.write_bytes(prior.read_bytes())
        elif change == 'late_range':
            host.scene.frame_end = 99
        elif change == 'stage_link':
            os.link(host.stage, host.target.parent / 'peer')
        else:
            raise KeyboardInterrupt

    host.on_restore = edit
    with pytest.raises(KeyboardInterrupt if change == 'cancel' else (RuntimeError, OSError)):
        host.run()
    assert not host.target.exists()
    assert (host.scene.frame_start, host.scene.frame_end) == (1, 99 if change == 'late_range' else 24)
    if change in ('stage', 'replace', 'stage_link'):
        assert host.stage.is_file()


@pytest.mark.parametrize('change', ['active', 'range', 'edit', 'cancel'])
def test_blender_export_does_not_overwrite_callbacks_between_frame_bounds(blender_export, change):
    host = blender_export

    def update(name, value):
        if name != 'frame_end' or value != 45:
            return
        if change == 'active':
            host.layer.objects.active = host.objects[-1]
        elif change == 'range':
            host.scene.frame_start = 19
        elif change == 'edit':
            host.context.mode = 'EDIT'
        else:
            raise KeyboardInterrupt

    host.scene.callback = update
    with pytest.raises(KeyboardInterrupt if change == 'cancel' else RuntimeError):
        host.run()
    assert not host.calls
    assert (host.scene.frame_start, host.scene.frame_end) == (19 if change == 'range' else 1, 24)
    assert host.layer.objects.active is host.objects[-1 if change == 'active' else 0]


def test_blender_export_cleanup_continues_on_cancellation(blender_export):
    host = blender_export

    def cancel(name, value):
        if name == 'frame_start' and value == 1:
            raise KeyboardInterrupt

    host.scene.callback = cancel
    with pytest.raises(KeyboardInterrupt):
        host.run()
    assert not host.target.exists() and (host.scene.frame_start, host.scene.frame_end) == (1, 24)


def test_blender_export_binding_requires_a_stable_view_layer(blender_export):
    host = blender_export
    host.layer.objects = type(host.objects)(host.objects)
    host.layer.objects.active = host.objects[0]
    host.on_export = lambda: host.layer.objects.remove(host.objects[1])
    with pytest.raises(RuntimeError):
        host.run()
    assert not host.target.exists()


@pytest.mark.parametrize('generated', [False, True])
def test_blender_export_blocks_nested_writes_across_both_entrypoints(blender_export, generated):
    host = blender_export

    def nested():
        with pytest.raises(RuntimeError, match='in progress'):
            host.run(not generated)

    host.on_export = nested
    assert host.run(generated)['ok'] and len(host.calls) == 1


@pytest.mark.parametrize('change', ['peer', 'same_bytes', 'alias', 'cancel'])
@pytest.mark.parametrize('exists', [False, True])
def test_blender_export_does_not_delete_a_claimed_destination(blender_export, monkeypatch, change, exists):
    import os
    from tech_connector.services.project_edit import publication

    host = blender_export
    if exists:
        host.target.write_bytes(b'old')
    commit = publication._publish_if_vacant

    def race(stage, target):
        commit(stage, target)
        if target != host.target or stage != host.stage:
            return
        if change == 'cancel':
            raise KeyboardInterrupt
        if change == 'alias':
            os.link(target, host.target.parent / 'peer')
            return
        old = target.rename(target.with_suffix('.moved'))
        target.write_bytes(b'peer' if change == 'peer' else old.read_bytes())

    monkeypatch.setattr(publication, '_publish_if_vacant', race)
    error = (RuntimeError, OSError)
    if change == 'cancel':
        error = publication.RecoveryRequired if exists else KeyboardInterrupt
    with pytest.raises(error):
        host.run(overwrite=exists)
    if change == 'cancel' and exists:
        old, = host.target.parent.glob('.asset.fbx.tc-recovery-*/original')
        assert old.read_bytes() == b'old'
    expected = b'peer' if change == 'peer' else _fbx_bytes(['Gear', 'Hélice'])
    assert host.target.read_bytes() == expected


@pytest.mark.parametrize('generated', [False, True])
@pytest.mark.parametrize('phase', ['missing', 'published', 'during'])
def test_blender_export_preserves_interrupted_overwrite_evidence(blender_export, generated, phase):
    host = blender_export
    host.target = host.target.with_name('New [Asset].fbx')
    recovery = host.target.parent / ('.' + host.target.name + '.tc-recovery-previous')

    def capture():
        recovery.mkdir()
        (recovery / 'original').write_bytes(b'reviewed original')

    if phase == 'during':
        host.on_restore = capture
    else:
        capture()
    if phase == 'published':
        host.target.write_bytes(b'new file')
    with pytest.raises((RuntimeError, OSError), match='recovery'):
        host.run(generated, **({} if generated else {'overwrite': True}))
    assert (recovery / 'original').read_bytes() == b'reviewed original'
    assert len(host.calls) == (phase == 'during')
    if phase == 'published':
        assert host.target.read_bytes() == b'new file'
    else:
        assert not host.target.exists()


def test_blender_workflow_authors_keys_before_baking_and_uses_specific_inspector() -> None:
    steps = PRODUCTION_WORKFLOWS["blender.generalist_asset"].steps
    operations = [step.operation for step in steps]

    assert operations.count("animation.set_key") == 2
    assert operations.index("animation.set_key") < operations.index("animation.bake")
    assert operations[-1] == "workflow.inspect_generalist_asset"
    assert dcc_operation_registry("blender")["animation.set_key"].function == "blender_tools.animation.set_keyframe"
