from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace

import pytest

from motionbuilder_tools import character as character_ops
from motionbuilder_tools import io as io_ops


def _fake_sdk(tmp_path) -> ModuleType:
    sdk = ModuleType("pyfbsdk")

    class AnimatedProperty:
        def __init__(self):
            self.node = SimpleNamespace(Nodes=[SimpleNamespace(FCurve=SimpleNamespace(Keys=[])) for _ in range(3)])

        def GetAnimationNode(self):
            return self.node

        def bake(self, period):
            for index, node in enumerate(self.node.Nodes):
                node.FCurve.Keys[:] = [
                    SimpleNamespace(Time=TimeValue(1 + frame * period * 24), Value=index + frame / 10)
                    for frame in range(int(23 / (period * 24)) + 1)
                ]

    class ModelSkeleton:
        def __init__(self, name):
            self.Name = name
            self.LongName = name
            self.Translation = AnimatedProperty()
            self.Rotation = AnimatedProperty()
            self.Scaling = AnimatedProperty()

    class Link:
        def __init__(self):
            self.models = []

        def removeAll(self):
            self.models.clear()

        def __len__(self):
            return len(self.models)

        def __getitem__(self, index):
            return self.models[index]

        def append(self, model):
            self.models.append(model)

    class PropertyList:
        def __init__(self):
            self.links = {}

        def Find(self, name):
            return self.links.setdefault(name, Link())

    scene = SimpleNamespace(Components=[], Characters=[], Takes=[])

    class Character:
        def __init__(self, name):
            self.Name = name
            self.PropertyList = PropertyList()
            self._characterized = False
            scene.Characters.append(self)
            scene.Components.append(self)

        def GetCharacterize(self):
            return self._characterized

        def SetCharacterizeOn(self, value):
            self._characterized = bool(value)
            return True

        def GetModel(self, body_id):
            return by_name[body_id]

        def GetCtrlRigModel(self, body_id):
            return rig[body_id]

        def PlotAnimation(self, destination, options):
            self.last_plot = (destination, options)
            lookup = self.GetCtrlRigModel if destination == 1 else self.GetModel
            for body_id in body_joints.values():
                model = lookup(body_id)
                model.Translation.bake(options.PlotPeriod.seconds)
                model.Rotation.bake(options.PlotPeriod.seconds)
            return True

    class TimeValue:
        def __init__(self, frame):
            self.frame = frame

        def GetFrame(self):
            return self.frame

        def GetSecondDouble(self):
            return self.frame / 24

    class TimeSpan:
        def GetStart(self):
            return TimeValue(1)

        def GetStop(self):
            return TimeValue(24)

    base = SimpleNamespace(Name='Base')
    take = SimpleNamespace(Name="Walk", LocalTimeSpan=TimeSpan(), GetCurrentLayer=lambda: 0, GetLayer=lambda _: base)
    system = SimpleNamespace(Scene=scene, CurrentTake=take)
    scene.Takes.append(take)

    class Application:
        def FileMerge(self, path):
            self.last_import = (path, True)
            return True

        def FileOpen(self, path):
            self.last_import = (path, False)
            return True

        def FileSave(self, path, options):
            self.last_export = (path, options)
            with open(path, "wb") as stream:
                stream.write(b"FBX")
            return True

    application = Application()

    class FbxOptions:
        def __init__(self, _load):
            self.SaveSelectedModelsOnly = False

    class PlotOptions:
        pass

    class Time:
        def SetSecondDouble(self, value):
            self.seconds = value

        def GetSecondDouble(self):
            return self.seconds

    sdk.FBCharacter = Character
    sdk.FBModelSkeleton = ModelSkeleton
    sdk.FBSystem = lambda: system
    sdk.FBApplication = lambda: application
    sdk.FBFbxOptions = FbxOptions
    sdk.FBPlotOptions = PlotOptions
    sdk.FBTime = Time
    sdk.FBCharacterPlotWhere = SimpleNamespace(
        kFBCharacterPlotOnControlRig=1,
        kFBCharacterPlotOnSkeleton=2,
    )
    models = [ModelSkeleton(name) for name in ("Hips", "LeftUpLeg", "LeftLeg", "LeftFoot", "RightUpLeg", "RightLeg", "RightFoot", "Spine", "Head", "LeftArm", "LeftForeArm", "LeftHand", "RightArm", "RightForeArm", "RightHand")]
    scene.Components.extend(models)
    by_name = {model.Name: model for model in models}
    body_joints = {'kFBHipsNodeId': 'Hips', 'kFBChestNodeId': 'Spine', 'kFBHeadNodeId': 'Head'}
    for side in ('Left', 'Right'):
        for joint, slot in (('Hip', 'UpLeg'), ('Knee', 'Leg'), ('Ankle', 'Foot'),
                            ('Shoulder', 'Arm'), ('Elbow', 'ForeArm'), ('Wrist', 'Hand')):
            body_joints[f'kFB{side}{joint}NodeId'] = side + slot
    rig = {name: ModelSkeleton('Control:' + name) for name in body_joints.values()}
    sdk.FBBodyNodeId = SimpleNamespace(**body_joints)
    sdk.FBFindModelByLabelName = lambda name: by_name.get(name)
    return sdk


def test_motionbuilder_character_plot_export_and_parity_readback(monkeypatch, tmp_path) -> None:
    sdk = _fake_sdk(tmp_path)
    monkeypatch.setitem(sys.modules, "pyfbsdk", sdk)
    source = tmp_path / "source.fbx"
    source.write_bytes(b"FBX")
    output = tmp_path / "plotted.fbx"

    imported = io_ops.import_fbx(str(source))
    characterized = character_ops.create_character("Hero")
    plotted = character_ops.plot_animation("Hero", plot_to_rig=False, fps=24)
    exported = io_ops.export_fbx(str(output))
    inspected = io_ops.inspect_character("Hero")

    assert imported["ok"] and characterized["characterized"]
    assert len(characterized["assigned_slots"]) == 15
    assert plotted["plot_destination"] == "skeleton" and plotted["fps"] == 24
    actor = sdk.FBSystem().Scene.Characters[0]
    assert actor.last_plot[1].PlotPeriod.seconds == 1 / 24
    assert character_ops.inspect_character_slots("Hero") == {"characterized": True, "incorrect_slots": []}
    actor.PropertyList.Find("HipsLink").models[0] = sdk.FBFindModelByLabelName("Head")
    assert character_ops.inspect_character_slots("Hero")["incorrect_slots"] == ["Hips"]
    assert exported["ok"] and output.is_file()
    assert inspected["start_frame"] == 1 and inspected["end_frame"] == 24
    assert inspected["animation_key_count"] > 0
    assert all(inspected["parity_checks"].values())


@pytest.fixture
def plotted_character(monkeypatch, tmp_path):
    sdk = _fake_sdk(tmp_path)
    monkeypatch.setitem(sys.modules, 'pyfbsdk', sdk)
    character_ops.create_character('Hero')
    system = sdk.FBSystem()
    actor = system.Scene.Characters[0]
    return SimpleNamespace(sdk=sdk, system=system, actor=actor, plot=actor.PlotAnimation,
                           invoke=lambda rig=False: character_ops.plot_animation('Hero', plot_to_rig=rig, fps=24))


@pytest.mark.parametrize('rig', [False, True])
def test_plot_requires_new_samples_for_the_named_destination(plotted_character, rig):
    host = plotted_character
    assert host.invoke(rig)['take'] == 'Walk'
    assert host.invoke(not rig)['ok']
    # The other target and this target now both carry complete curves.
    # An accepted operator response without a new result still cannot verify.
    host.actor.PlotAnimation = lambda *_: True
    with pytest.raises(RuntimeError, match='unchanged'):
        host.invoke(rig)


@pytest.mark.parametrize('rig', [False, True])
@pytest.mark.parametrize('change', ['no_keys', 'wrong_destination', 'partial', 'wrong_rate', 'time_shift',
                                    'nan', 'unrelated', 'extra', 'take', 'range', 'layer', 'character',
                                    'rebound', 'renamed', 'uncharacterized'])
def test_plot_does_not_accept_receipts_or_unrelated_motion(plotted_character, rig, change):
    host = plotted_character
    model = (host.actor.GetCtrlRigModel if rig else host.actor.GetModel)('Head')

    def plot(destination, options):
        if change == 'no_keys':
            return True
        if change == 'wrong_destination':
            return host.plot(3 - destination, options)
        if change == 'unrelated':
            host.sdk.FBFindModelByLabelName('LeftHand').Rotation.bake(1 / 24)
            return True
        host.plot(destination, options)
        keys = model.Rotation.GetAnimationNode().Nodes[1].FCurve.Keys
        if change == 'partial':
            keys.pop(5)
        elif change == 'wrong_rate':
            del keys[::2]
        elif change == 'time_shift':
            keys[13].Time.frame += .5
        elif change == 'nan':
            keys[3].Value = float('nan')
        elif change == 'extra':
            keys[-1].Time.frame = 30
        elif change == 'take':
            host.system.CurrentTake = SimpleNamespace(**vars(host.system.CurrentTake))
        elif change == 'range':
            span = host.system.CurrentTake.LocalTimeSpan
            end = span.GetStop()
            end.frame = 12
            span.GetStop = lambda: end
        elif change == 'layer':
            host.system.CurrentTake.GetCurrentLayer = lambda: 1
        elif change == 'character':
            import copy
            host.system.Scene.Characters[0] = copy.copy(host.actor)
        elif change == 'rebound':
            import copy
            getter = 'GetCtrlRigModel' if rig else 'GetModel'
            previous = getattr(host.actor, getter)
            new = copy.copy(model)
            setattr(host.actor, getter, lambda node: new if node == 'Head' else previous(node))
        elif change == 'renamed':
            model.LongName = 'Other'
        elif change == 'uncharacterized':
            host.actor.SetCharacterizeOn(False)
        return True

    host.actor.PlotAnimation = plot
    with pytest.raises(RuntimeError):
        host.invoke(rig)


@pytest.mark.parametrize('defect', ['ambiguous', 'layer', 'fps', 'characterized', 'missing_root', 'missing_readback'])
def test_plot_refuses_unbound_scope_before_writing(plotted_character, defect):
    host = plotted_character
    if defect == 'ambiguous':
        host.sdk.FBCharacter('Hero')
    elif defect == 'layer':
        host.system.CurrentTake.GetLayer = lambda _: None
    elif defect == 'characterized':
        host.actor.SetCharacterizeOn(False)
    elif defect == 'missing_root':
        host.actor.GetModel = lambda _: None
    elif defect == 'missing_readback':
        host.actor.GetModel = None
    with pytest.raises((ValueError, RuntimeError)):
        if defect == 'fps':
            character_ops.plot_animation('Hero', fps=True)
        else:
            host.invoke()
    assert not hasattr(host.actor, 'last_plot')


def test_plot_refuses_recursive_callback(plotted_character):
    host = plotted_character
    attempted = []

    def plot(destination, options):
        if not attempted:
            attempted.append(True)
            with pytest.raises(RuntimeError, match='in progress'):
                host.invoke()
        return host.plot(destination, options)

    host.actor.PlotAnimation = plot
    assert host.invoke()['ok'] and attempted


@pytest.mark.parametrize("result", ["returned_false", "error", "cancelled"])
def test_partial_plot_is_inspected_without_replay_or_reverting_foreign_keys(plotted_character, result):
    host = plotted_character
    attempts = []
    channel = host.actor.GetModel('Hips').Translation
    readback = []
    read = channel.GetAnimationNode

    def inspect():
        if attempts:
            readback.append(True)
        return read()

    channel.GetAnimationNode = inspect

    class Cancelled(BaseException):
        pass

    def interrupted(*_):
        attempts.append(True)
        channel.bake(1 / 24)
        read().Nodes[0].FCurve.Keys[1].Value = 175.
        if result == "returned_false":
            return False
        if result == "cancelled":
            raise Cancelled()
        raise ConnectionError("Take changed during plotting")

    host.actor.PlotAnimation = interrupted
    with pytest.raises(Cancelled if result == 'cancelled' else RuntimeError,
                       match=None if result == 'cancelled' else 'curves changed'):
        host.invoke()
    assert attempts == [True] and readback and read().Nodes[0].FCurve.Keys[1].Value == 175.
    host.actor.PlotAnimation = host.plot
    assert host.invoke(True)['ok']


@pytest.mark.parametrize('during_plot', [False, True])
def test_unstable_curve_readback_does_not_pass_or_start_plotting(plotted_character, during_plot):
    host = plotted_character
    channel = host.actor.GetModel('Hips').Rotation
    channel.bake(1 / 24)
    original = channel.GetAnimationNode
    reads = []

    def observe():
        node = original()
        if hasattr(host.actor, 'last_plot') == during_plot:
            reads.append(True)
            if len(reads) == 2:
                node.Nodes[0].FCurve.Keys[2].Value += 1.
        return node

    channel.GetAnimationNode = observe
    with pytest.raises(RuntimeError, match='changed during'):
        host.invoke()
    assert hasattr(host.actor, 'last_plot') == during_plot


def test_unrelated_scaling_edit_cannot_certify_preexisting_motion(plotted_character):
    host = plotted_character
    assert host.invoke()['ok']

    def scale_only(*_):
        host.actor.GetModel('Head').Scaling.bake(1 / 24)
        return True

    host.actor.PlotAnimation = scale_only
    with pytest.raises(RuntimeError):
        host.invoke()


def test_multiple_bindings_cannot_share_one_destination_model(plotted_character):
    host = plotted_character
    root = host.actor.GetModel('Hips')
    host.actor.GetModel = lambda _: root
    with pytest.raises(RuntimeError):
        host.invoke()
    assert not hasattr(host.actor, 'last_plot')


def test_plot_rejects_damage_to_key_outside_take(plotted_character):
    host = plotted_character
    channel = host.actor.GetModel('Head').Rotation
    channel.bake(1 / 24)
    channel.GetAnimationNode().Nodes[0].FCurve.Keys[0].Time.frame = 0
    with pytest.raises(RuntimeError, match='outside'):
        host.invoke()


@pytest.mark.parametrize('extra', [0, 1, 2])
def test_plot_can_include_one_partial_end_frame(plotted_character, extra):
    host = plotted_character
    span = host.system.CurrentTake.LocalTimeSpan
    end = span.GetStop()
    end.frame = 24.5
    span.GetStop = lambda: end

    def plot(destination, options):
        host.plot(destination, options)
        keys = host.actor.GetModel('Head').Rotation.GetAnimationNode().Nodes[1].FCurve.Keys
        for step in reversed(range(extra)):
            keys.append(SimpleNamespace(Time=type(end)(end.frame - step * .00001), Value=2.))
        return True

    host.actor.PlotAnimation = plot
    if extra > 1:
        with pytest.raises(RuntimeError, match='cadence'):
            host.invoke()
    else:
        assert host.invoke()['ok']


def test_unanimated_channels_may_lack_nodes_before_plot(plotted_character):
    host = plotted_character
    root = host.actor.GetModel('Hips')
    root.Scaling.node = SimpleNamespace(Nodes=[], FCurve=None)
    assert host.invoke()['ok']


@pytest.mark.parametrize('field', ['PlotAllTakes', 'PlotLockedProperties', 'UseConstantKeyReducer',
                                   'PlotTranslationOnRootOnly', 'PlotOnFrame', 'PlotPeriod'])
def test_plot_options_must_round_trip_before_touching_native_animation(plotted_character, field):
    host = plotted_character

    class RejectedOptions:
        def __setattr__(self, name, value):
            if name == field:
                if name == 'PlotPeriod':
                    value = SimpleNamespace(GetSecondDouble=lambda: .2)
                else:
                    value = not value
            object.__setattr__(self, name, value)

    host.sdk.FBPlotOptions = RejectedOptions
    with pytest.raises(RuntimeError):
        host.invoke()
    assert not hasattr(host.actor, 'last_plot')


def test_reentrant_plot_cannot_bypass_take_guard_by_renaming_character(plotted_character):
    host = plotted_character
    attempts = []

    def plot(destination, options):
        if not attempts:
            attempts.append('Hero')
            host.actor.Name = 'Renamed'
            try:
                with pytest.raises(RuntimeError, match='in progress'):
                    character_ops.plot_animation('Renamed', plot_to_rig=False, fps=24)
            finally:
                host.actor.Name = 'Hero'
        return host.plot(destination, options)

    host.actor.PlotAnimation = plot
    assert host.invoke()['ok'] and attempts


def test_plot_report_is_rejected_if_take_scope_widens_during_plot(plotted_character):
    host = plotted_character

    def plot(destination, options):
        options.PlotAllTakes = True
        return host.plot(destination, options)

    host.actor.PlotAnimation = plot
    with pytest.raises(RuntimeError, match='PlotAllTakes'):
        host.invoke()


@pytest.mark.parametrize('fps', [12, 24, 30, 48, 60])
def test_plot_compares_sample_times_in_seconds_at_the_requested_rate(plotted_character, fps):
    actor = plotted_character.actor
    result = character_ops.plot_animation('Hero', plot_to_rig=False, fps=fps)
    assert result['ok'] and result['fps'] == fps
    assert len(actor.GetModel('LeftFoot').Rotation.GetAnimationNode().Nodes[0].FCurve.Keys) == 1 + 23 * fps // 24


def test_plot_checks_limb_motion_even_if_root_keys_are_correct(plotted_character):
    host = plotted_character

    def incomplete(destination, options):
        host.plot(destination, options)
        host.actor.GetCtrlRigModel('RightForeArm').Rotation.GetAnimationNode().Nodes[0].FCurve.Keys.clear()
        return True

    host.actor.PlotAnimation = incomplete
    with pytest.raises(RuntimeError, match='RightElbow.Rotation'):
        host.invoke(True)
