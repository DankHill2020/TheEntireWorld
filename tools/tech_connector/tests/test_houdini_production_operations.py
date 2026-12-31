from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from tech_connector.bridges.houdini.houdini_bridge import HoudiniBridge
from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
from tech_connector.game_engine.integration.dcc_production_workflow_service import PRODUCTION_WORKFLOWS
from tech_connector.game_engine.integration.scene_snapshot_provider import houdini_scene_snapshot_code
from houdini_tools import operations, simulation, validation


class _Node:
    def __init__(self, path: str, node_type: str = "geo"):
        self._path = path
        self._type = node_type
        self._children = {}
        self._inputs = {}

    def sessionId(self):
        return id(self)

    def path(self):
        return self._path

    def name(self):
        return self._path.rsplit("/", 1)[-1]

    def type(self):
        return SimpleNamespace(name=lambda: self._type)

    def createNode(self, node_type, node_name=None):
        name = node_name or node_type
        value = _Node(self._path.rstrip("/") + "/" + name, node_type)
        self._children[name] = value
        _NODES[value.path()] = value
        return value

    def setInput(self, index, source, _output_index=0):
        self._inputs[int(index)] = source

    def input(self, index):
        return self._inputs.get(int(index))


_NODES: dict[str, _Node] = {}


def test_houdini_registry_uses_concrete_hou_modules_and_valid_sop_topology(monkeypatch) -> None:
    _NODES.clear()
    _NODES["/obj"] = _Node("/obj", "objnet")
    fake_hou = SimpleNamespace(node=lambda path: _NODES.get(path), selectedNodes=lambda: [])
    monkeypatch.setitem(__import__("sys").modules, "hou", fake_hou)

    source = operations.node_create("sphere", parent="/obj", name="source")
    target = operations.node_create("xform", parent="/obj", name="target")
    connection = operations.node_connect(source["node_path"], target["node_path"])

    assert connection["ok"]
    assert _NODES["/obj/target"].input(0) is _NODES["/obj/source"]
    registry = dcc_operation_registry("houdini")
    assert not any(operation.function.startswith("ai_studio.") for operation in registry.values())
    assert registry["workflow.inspect_procedural_fx"].function == "houdini_tools.validation.inspect_procedural_fx"


def test_houdini_workflow_exports_the_cooked_sop_and_reads_named_parity() -> None:
    steps = PRODUCTION_WORKFLOWS["houdini.procedural_fx"].steps

    assert [step.operation for step in steps][-2:] == ["usd.export", "workflow.inspect_procedural_fx"]
    export = steps[-2]
    assert export.params["node_path"].endswith("/tc_workflow_xform")
    inspect = steps[-1]
    assert inspect.readback and inspect.output_artifact_keys == ("absolute_path",)


@pytest.fixture
def dop_host(monkeypatch, tmp_path):
    import sys

    host = SimpleNamespace(
        fps=24., enabled=True, playing=False,
        timeline=7.25, take=object(), network=_Node('/obj/dop', 'dopnet'), calls=[],
        counter=3, events=[], callback=lambda *_: None, errors=(), bypass=False,
        category='Dop', category_lookup='Dop', hip='shot.hip',
        children=[_Node('/obj/dop/solver', 'solver')], change_count=True,
        frame_set=True, set_parm=True, count_read=lambda: None)
    host.root = host.take
    source = _Node('/obj/geo/source', 'sphere')
    target = _Node('/obj/geo/xform', 'xform')
    target.setInput(0, source)
    host.bounds = [(-1., -1., -1.), (1., 1., 1.)]
    target.geometry = lambda: SimpleNamespace(
        boundingBox=lambda: SimpleNamespace(minvec=lambda: host.bounds[0], maxvec=lambda: host.bounds[1]))
    nodes = host.nodes = {item.path(): item for item in (source, target, host.network, *host.children)}

    class Substeps:
        def __init__(self, value=1):
            self.value, self.reference = value, self
            self.locked = self.pending = self.animated = False
            self.keys = ()

        def name(self):
            return 'substeps'

        def node(self):
            return host.network

        def keyframes(self):
            return self.keys

        def getReferencedParm(self):
            return self.reference

        def isTimeDependent(self):
            return self.animated

        def isPending(self):
            return self.pending

        def isLocked(self):
            return self.locked

        def tuple(self):
            return (self,)

        def eval(self):
            return self.value

        def set(self, value, *, follow_parm_reference=True):
            host.events.append(('steps', value))
            if host.set_parm:
                (self.reference if follow_parm_reference else self).value = value
            host.callback('steps', value)

    def set_frame(frame):
        host.events.append(('time', frame))
        if host.frame_set:
            host.timeline = frame
        host.callback('time', frame)

    def count():
        host.count_read()
        return host.counter

    def cook(*, force):
        assert force
        host.calls.append((host.timeline, host.parm.value))
        if host.change_count:
            host.counter += 1
        host.callback('cook', host.timeline)

    host.parm = Substeps()
    host.new_parm = Substeps
    host.network.parm = lambda name: host.parm if name == 'substeps' else None
    host.network.childTypeCategory = lambda: host.category
    host.network.children = lambda: tuple(host.children)
    host.network.cookCount = count
    host.network.cook = cook
    host.network.isBypassed = lambda: host.bypass
    host.network.errors = lambda: host.errors
    host.hou = SimpleNamespace(
        node=nodes.get, frame=lambda: host.timeline, setFrame=set_frame,
        simulationEnabled=lambda: host.enabled, fps=lambda: host.fps,
        isUIAvailable=lambda: True, playbar=SimpleNamespace(isPlaying=lambda: host.playing),
        dopNodeTypeCategory=lambda: host.category_lookup,
        hipFile=SimpleNamespace(path=lambda: host.hip),
        takes=SimpleNamespace(currentTake=lambda: host.take, rootTake=lambda: host.root))
    monkeypatch.setitem(sys.modules, 'hou', host.hou)

    host.stage = SimpleNamespace(GetPseudoRoot=lambda: object(), Traverse=lambda: [host.prim])
    host.prim = SimpleNamespace(IsActive=lambda: True, IsDefined=lambda: True, IsLoaded=lambda: True)
    host.usd = tmp_path / 'fx.usd'
    host.usd.write_text('#usda 1.0\ndef Mesh "Shape" {}', encoding='utf-8')
    host.opened = lambda: host.stage
    monkeypatch.setitem(sys.modules, 'pxr', SimpleNamespace(
        Usd=SimpleNamespace(Stage=SimpleNamespace(Open=lambda _: host.opened()))))

    def run(start=1, end=3, steps=4):
        return simulation.run(host.network.path(), start, end, steps)

    def inspect(start=1, end=3):
        return validation.inspect_procedural_fx(
            source.path(), target.path(), host.network.path(), str(host.usd), start, end)

    host.run, host.inspect = run, inspect
    return host


def test_houdini_fx_inspector_requires_actual_frame_evidence(dop_host):
    host = dop_host
    assert not host.inspect()['parity_checks']['simulation frame range']
    result = host.run(1, 24)
    assert host.calls == [(frame, 4) for frame in range(1, 25)]
    assert result == {'ok': True, 'frames': list(range(1, 25)), 'substeps': 4, 'dop_network_path': '/obj/dop'}
    assert host.timeline == 24 and host.parm.value == 4
    result['frames'].clear()
    inspected = host.inspect(1, 24)
    assert inspected['absolute_path'] == str(host.usd)
    assert inspected['parity_checks'] == {
        'node topology': True, 'simulation frame range': True, 'geometry bounds': True, 'USD composition': True,
    }
    assert not host.inspect(1, 25)['parity_checks']['simulation frame range']


@pytest.mark.parametrize('bad_args', [(4, 3, 2), (1, 4, 0), (1, 3, 1.5), (1, True, 1), ('1', 3, 4)])
def test_simulation_never_silently_coerces_the_requested_range(dop_host, bad_args):
    with pytest.raises(ValueError):
        dop_host.run(*bad_args)
    assert not dop_host.events and not dop_host.calls


@pytest.mark.parametrize('defect', [
    'not_dop', 'empty', 'bypass', 'no_count', 'bad_count', 'no_errors', 'no_slot',
    'reference', 'keys', 'locked', 'pending', 'animated', 'inherited', 'noninteger',
])
def test_simulation_proves_ownership_before_any_edit(dop_host, defect):
    host = dop_host
    if defect == 'not_dop':
        host.category = 'Sop'
    elif defect == 'empty':
        host.children.clear()
    elif defect == 'bypass':
        host.bypass = True
    elif defect == 'no_count':
        host.network.cookCount = None
    elif defect == 'bad_count':
        host.counter = True
    elif defect == 'no_errors':
        host.network.errors = None
    elif defect == 'no_slot':
        host.network.parm = lambda _: None
    elif defect == 'reference':
        host.parm.reference = host.new_parm()
    elif defect == 'keys':
        host.parm.keys = (object(),)
    elif defect == 'inherited':
        host.take = SimpleNamespace(parmTuples=lambda: ())
    elif defect == 'noninteger':
        host.parm.value = 1.25
    else:
        setattr(host.parm, defect, True)
    with pytest.raises((KeyError, ValueError, RuntimeError)):
        host.run()
    assert not host.events and not host.calls
    assert host.parm.reference.value in (1, 1.25)


@pytest.mark.parametrize('defect', ['ignored_time', 'ignored_steps', 'ignored_cook', 'error', 'count_reversed'])
def test_simulation_rejects_no_op_setters_and_cooks(dop_host, defect):
    host = dop_host
    if defect == 'ignored_time':
        host.frame_set = False
    elif defect == 'ignored_steps':
        host.set_parm = False
    elif defect == 'ignored_cook':
        host.change_count = False
    elif defect == 'error':
        host.callback = lambda event, _: setattr(host, 'errors', ('solver failed',)) if event == 'cook' else None
    else:
        host.callback = lambda event, _: setattr(host, 'counter', 0) if event == 'cook' else None
    with pytest.raises(RuntimeError):
        host.run()
    assert len(host.calls) <= 1 and host.timeline == 7.25 and host.parm.value == 1
    assert not host.inspect()['parity_checks']['simulation frame range']


@pytest.mark.parametrize('phase', ['steps', 'time', 'cook'])
@pytest.mark.parametrize('failure', [KeyboardInterrupt, ConnectionError])
def test_simulation_rolls_back_owned_controls_after_interruption(dop_host, phase, failure):
    host = dop_host

    def interrupt(event, value):
        if event == phase and value == (4 if phase == 'steps' else 2):
            raise failure('interrupted')

    host.callback = interrupt
    with pytest.raises(failure):
        host.run()
    assert host.parm.value == 1 and host.timeline == 7.25
    assert not host.inspect()['parity_checks']['simulation frame range']
    host.callback = lambda *_: None
    assert host.run()['ok']


@pytest.mark.parametrize('change', [
    'frame', 'substeps', 'reference', 'slot', 'network', 'take', 'child', 'file', 'bypass',
])
def test_simulation_does_not_clobber_concurrent_edits(dop_host, change):
    host = dop_host

    def edit(event, value):
        if event != 'cook' or value != 2:
            return
        if change == 'frame':
            host.timeline = 99.
        elif change == 'substeps':
            host.parm.value = 6
        elif change == 'reference':
            host.parm.reference = host.new_parm(11)
        elif change == 'slot':
            host.parm = host.new_parm(4)
        elif change == 'network':
            host.nodes['/obj/dop'] = _Node('/obj/dop', 'dopnet')
        elif change == 'take':
            host.take = object()
        elif change == 'child':
            host.children[0] = _Node('/obj/dop/solver', 'solver')
        elif change == 'file':
            host.hip = 'another.hip'
        elif change == 'bypass':
            host.bypass = True

    host.callback = edit
    with pytest.raises((RuntimeError, ValueError)):
        host.run()
    assert host.calls == [(1, 4), (2, 4)]
    if change == 'frame':
        assert host.timeline == 99. and host.parm.value == 1
    elif change == 'substeps':
        assert host.parm.value == 6 and host.timeline == 7.25
    elif change == 'reference':
        assert host.parm.reference.value == 11
    elif change in ('slot', 'network', 'take', 'file'):
        assert host.parm.value == 4
    assert not host.inspect()['parity_checks']['simulation frame range']


@pytest.mark.parametrize('change', [
    'take', 'counter', 'time', 'steps', 'file', 'errors', 'network', 'child', 'bypass', 'slot',
])
def test_procedural_fx_inspector_rejects_stale_cook_evidence(dop_host, change):
    host = dop_host
    host.run()
    assert host.inspect()['parity_checks']['simulation frame range']
    if change == 'take':
        host.take = object()
    elif change == 'counter':
        host.counter += 1
    elif change == 'time':
        host.timeline = 1
    elif change == 'steps':
        host.parm.value = 9
    elif change == 'file':
        host.hip = 'other.hip'
    elif change == 'errors':
        host.errors = ('cook failed',)
    elif change == 'network':
        host.nodes['/obj/dop'] = _Node('/obj/dop', 'dopnet')
    elif change == 'child':
        host.children[0] = _Node('/obj/dop/solver', 'solver')
    elif change == 'bypass':
        host.bypass = True
    else:
        host.parm = host.new_parm(4)
    assert not host.inspect()['parity_checks']['simulation frame range']


@pytest.mark.parametrize('defect', ['empty', 'inactive', 'unloaded', 'undefined', 'replaced'])
def test_procedural_fx_inspector_requires_stable_composed_prims(dop_host, defect):
    host = dop_host
    if defect == 'empty':
        host.stage.Traverse = lambda: []
    elif defect == 'inactive':
        host.prim.IsActive = lambda: False
    elif defect == 'unloaded':
        host.prim.IsLoaded = lambda: False
    elif defect == 'undefined':
        host.prim.IsDefined = lambda: False
    else:
        def replace_file():
            host.usd.rename(host.usd.with_suffix('.prior'))
            host.usd.write_bytes(b'changed')
            return host.stage

        host.opened = replace_file
    checks = host.inspect()['parity_checks']
    assert not checks['USD composition'] and checks['geometry bounds']


@pytest.mark.parametrize('invalid', [float('inf'), 2., float('nan')])
def test_procedural_fx_inspector_rejects_invalid_geometry_bounds(dop_host, invalid):
    dop_host.bounds[0] = (invalid, 0., 0.)
    assert not dop_host.inspect()['parity_checks']['geometry bounds']


@pytest.mark.parametrize('change', ['take', 'network', 'substeps', 'bypass', 'error', 'file'])
def test_last_cook_rechecks_live_state_after_the_final_native_count(dop_host, change):
    host = dop_host
    reads = []

    def interrupt():
        if len(host.calls) != 3:
            return
        reads.append(1)
        if len(reads) == 2:
            if change == 'take':
                host.take = object()
            elif change == 'network':
                host.nodes['/obj/dop'] = _Node('/obj/dop', 'dopnet')
            elif change == 'substeps':
                host.parm.value = 8
            elif change == 'bypass':
                host.bypass = True
            elif change == 'error':
                host.errors = ('late evaluation error',)
            else:
                host.hip = 'other.hip'

    host.count_read = interrupt
    with pytest.raises(RuntimeError):
        host.run()
    assert not host.inspect()['parity_checks']['simulation frame range']
    if change == 'substeps':
        assert host.parm.value == 8


def test_timeline_auto_cooks_cannot_substitute_for_the_requested_forced_cook(dop_host):
    host = dop_host
    host.change_count = False
    host.callback = lambda event, _: setattr(host, 'counter', host.counter + 1) if event == 'time' else None
    with pytest.raises(RuntimeError, match='cook'):
        host.run()
    assert host.calls == [(1, 4)] and host.timeline == 7.25


def test_counter_reset_during_a_frame_scrub_invalidates_prior_frames(dop_host):
    host = dop_host
    host.callback = lambda event, value: setattr(host, 'counter', 0) if (event, value) == ('time', 2) else None
    with pytest.raises(RuntimeError):
        host.run()
    assert host.calls == [(1, 4)] and host.timeline == 7.25


def test_failed_replacement_attempt_cannot_reuse_an_earlier_success(dop_host):
    host = dop_host
    host.run()
    assert host.inspect()['parity_checks']['simulation frame range']
    host.change_count = False
    with pytest.raises(RuntimeError):
        host.run()
    assert host.timeline == 3 and host.parm.value == 4
    assert not host.inspect()['parity_checks']['simulation frame range']


def test_dop_nested_calls_cannot_publish_or_overwrite_controls(dop_host):
    host = dop_host
    checks = []

    def nested(event, value):
        if event == 'cook':
            with pytest.raises(RuntimeError, match='in progress'):
                host.run()
            with pytest.raises(RuntimeError, match='in progress'):
                operations.node_set_parm('/obj/dop', 'substeps', 5)
            checks.append(host.inspect()['parity_checks']['simulation frame range'])

    host.callback = nested
    assert host.run()['ok']
    assert checks == [False] * 3 and host.parm.value == 4


def test_dop_rollback_keeps_restoring_after_a_timeline_cancellation(dop_host):
    host = dop_host

    def interrupt(event, value):
        if (event, value) == ('cook', 2):
            raise RuntimeError('solver lost')
        if (event, value) == ('time', 7.25):
            raise KeyboardInterrupt

    host.callback = interrupt
    with pytest.raises(KeyboardInterrupt):
        host.run()
    assert host.timeline == 7.25 and host.parm.value == 1


def test_a_locked_but_unchanged_substep_count_is_not_written(dop_host):
    host = dop_host
    host.parm.locked = True
    host.timeline = 1
    assert host.run(1, 1, 1)['ok']
    assert not host.events
    assert host.inspect(1, 1)['parity_checks']['simulation frame range']


@pytest.mark.parametrize('change', ['bounds', 'source', 'destination', 'input', 'proxy'])
def test_procedural_fx_observes_stable_geometry_and_native_source_identity(dop_host, change):
    host = dop_host
    target = host.nodes['/obj/geo/xform']
    source = host.nodes['/obj/geo/source']
    if change == 'proxy':
        proxy = _Node(source.path())
        proxy.sessionId = source.sessionId
        target.setInput(0, proxy)

    def update():
        if change == 'bounds':
            host.bounds[0] = (-9., -9., -9.)
        elif change == 'input':
            target.setInput(0, None)
        elif change == 'source':
            host.nodes[source.path()] = _Node(source.path())
        elif change == 'destination':
            host.nodes[target.path()] = _Node(target.path())
        return host.stage

    host.opened = update
    checks = host.inspect()['parity_checks']
    assert checks['node topology'] is (change in ('bounds', 'proxy'))
    assert checks['geometry bounds'] is (change in ('proxy', 'source', 'input'))


@pytest.mark.parametrize('bad', ['pseudo', 'errors', 'fabricated'])
def test_procedural_fx_requires_a_real_composed_usd_stage(dop_host, bad):
    host = dop_host
    if bad == 'pseudo':
        host.stage.GetPseudoRoot = lambda: host.prim
    elif bad == 'errors':
        host.stage.GetCompositionErrors = lambda: ['failed to load dependency']
    else:
        host.prim.IsLoaded = lambda: 'yes'
    assert not host.inspect()['parity_checks']['USD composition']


@pytest.mark.parametrize('invalid', [(3, 1), (True, 5), (2., 3)])
def test_procedural_fx_does_not_rewrite_invalid_frame_ranges(dop_host, invalid):
    with pytest.raises(ValueError):
        dop_host.inspect(*invalid)


@pytest.mark.parametrize('phase', ['before', 'during', 'after'])
@pytest.mark.parametrize('drift', ['disabled', 'rate'])
def test_simulation_cannot_qualify_disabled_or_retimed_cooks(dop_host, phase, drift):
    host = dop_host

    def change():
        if drift == 'disabled':
            host.enabled = False
        else:
            host.fps = 0 if phase == 'before' else 48.

    if phase == 'after':
        host.run()
        change()
        assert not host.inspect()['parity_checks']['simulation frame range']
        return
    if phase == 'before':
        change()
    else:
        host.callback = lambda event, value: change() if (event, value) == ('cook', 2) else None
    with pytest.raises(RuntimeError):
        host.run()
    assert host.parm.value == 1
    if phase == 'before':
        assert not host.events and not host.calls
    else:
        assert host.calls == [(1, 4), (2, 4)]
        assert host.timeline == (7.25 if drift == 'disabled' else 2)


def test_dop_does_not_steal_a_playing_timeline(dop_host):
    host = dop_host
    host.playing = True
    with pytest.raises(RuntimeError):
        host.run()
    assert not host.calls and not host.events and host.timeline == 7.25


def test_dop_recovery_does_not_scrub_after_playback_started(dop_host):
    host = dop_host
    host.callback = lambda event, value: setattr(host, 'playing', True) if (event, value) == ('cook', 2) else None
    with pytest.raises(RuntimeError):
        host.run()
    assert host.playing and host.timeline == 2 and host.parm.value == 1


def test_dop_never_treats_a_saved_result_as_a_new_host_observation(dop_host, monkeypatch):
    host = dop_host
    result = host.run()
    assert host.inspect()['parity_checks']['simulation frame range']
    monkeypatch.setattr(simulation, '_OBSERVED', {})
    assert result['ok'] and not host.inspect()['parity_checks']['simulation frame range']
    assert len(host.calls) == 3


def test_houdini_snapshot_captures_primitive_materials_uvs_and_gates_cost() -> None:
    code = houdini_scene_snapshot_code(
        selected_only=True,
        include_geometry=True,
        include_materials=False,
        limit=8,
    )

    compile(code, "<houdini-snapshot>", "exec")
    assert "include_materials = False" in code
    assert 'findPrimAttrib("shop_materialpath")' in code
    assert 'findVertexAttrib("uv")' in code
    assert '"material_assignments"' in code


def test_houdini_snapshot_honors_exact_session(monkeypatch) -> None:
    calls = []

    def execute_on_port(self, code, *, port, timeout=10):
        calls.append((code, port, timeout))
        return True, '{"schema":"tech_connector.houdini.scene_snapshot.v1","objects":[]}'

    monkeypatch.setattr(HoudiniBridge, "execute_on_port", execute_on_port)
    ok, snapshot = HoudiniBridge().get_scene_snapshot(
        include_materials=False,
        port=7093,
        timeout=3.0,
    )

    assert ok and snapshot["provider_id"] == "houdini"
    assert calls[0][1:] == (7093, 3.0)
    assert "include_materials = False" in calls[0][0]
