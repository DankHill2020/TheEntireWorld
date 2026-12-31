"""Portable rig contracts. Real host close/reopen tests require headless DCCs."""
from contextlib import contextmanager, nullcontext
import math
import sys
from types import SimpleNamespace

import pytest

from tech_connector.game_engine.authoring import vehicle_rig_hosts as rigs
from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import vehicle_rig_preset


def _rows(rig):
    return [dict(wheel_id=w["wheel_id"], suspension_length=.29, spin_angle=8.2, steering_angle=.1)
            for w in reversed(rig["wheels"])]


@pytest.mark.parametrize("axles", [2, 3])
def test_adapts_by_id_with_unwrapped_spin(axles):
    definition = vehicle_rig_preset(axles)
    definition["wheels"][0]["mount_position"] = [.55, 1.01, -2]
    rows = _rows(definition)
    poses = rigs._prepare_frames(definition, [dict(frame=7, wheels=rows)])
    wheel = definition["wheels"][0]
    assert len(poses[0][1]) == 2 * axles
    assert poses[0][1][wheel["wheel_id"]] == ((.55, .72, -2), .1, 8.2)


def test_rejects_invalid_frames_before_keying():
    definition = vehicle_rig_preset(2)
    rows = _rows(definition)
    for invalid in (
        [], rows[:-1], rows + rows[-1:],
        [dict(rows[0], wheel_id="absent"), *rows[1:]],
        [dict(rows[0], suspension_length=.01), *rows[1:]],
        [dict(rows[0], steering_angle=float("inf")), *rows[1:]],
        [dict(rows[0], spin_angle=None), *rows[1:]],
    ):
        with pytest.raises(ValueError):
            rigs._prepare_frames(definition, [dict(frame=1, wheels=rows), dict(frame=2, wheels=invalid)])
    with pytest.raises(ValueError):
        rigs._prepare_frames(definition, [dict(frame=2, wheels=rows), dict(frame=1, wheels=rows)])


def test_max_prs_track_translation_and_rollback(monkeypatch):
    """Exercise the Max channel mapping with a test double, never load a bridge."""
    from max_tools.Rigging.vehicle_binding import MaxVehicle

    @contextmanager
    def undo(*args):
        try:
            yield
        except Exception:
            # pymxs normally consumes the exception after undoing the edits.
            pass

    runtime = SimpleNamespace(units=SimpleNamespace(decodeValue=lambda _: 100), objects=[])
    monkeypatch.setitem(sys.modules, "pymxs", SimpleNamespace(
        runtime=runtime, animate=lambda _: nullcontext(), attime=lambda _: nullcontext(), undo=undo))
    adapter = MaxVehicle()
    node = SimpleNamespace(name="wheel")
    adapter.tracks[node.name] = [SimpleNamespace(value=0) for _ in range(6)]
    adapter.apply(node, [2., -.75, 5.], .2, 3*math.pi, frame=33)
    assert [channel.value for channel in adapter.tracks[node.name]] == [200., -500., -75., 3*math.pi, 0., .2]
    with pytest.raises(RuntimeError, match="preserved"):
        with adapter.edit(None, [node], ()):
            raise RuntimeError("preserved")


def test_replaced_target_is_detected_before_modification(monkeypatch):
    class Scene:
        def __init__(self):
            self.props = {}
            self.poses = {}

        def root(self, name):
            return name

        def wheel(self, root, name):
            return name

        def property(self, node, key):
            return self.props.get((node, key))

        def set_property(self, node, key, value):
            self.props[node, key] = value

        def apply(self, node, center, steer, spin, *, frame):
            self.poses[node] = (center, steer, spin)

        def measure(self, node):
            return self.poses[node]

        def preflight(self, root, nodes):
            pass

        def edit(self, *args):
            return nullcontext()

    scene = Scene()
    monkeypatch.setattr(rigs, "_host", lambda _: scene)
    definition = vehicle_rig_preset(3)
    bindings = {w["wheel_id"]: str(i) for i, w in enumerate(definition["wheels"])}
    definition["wheels"][0]["tire"] = dict(width=.25)
    rigs.bind_vehicle_rig("test", "frame", definition, bindings=bindings)
    assert rigs.read_vehicle_rig("test", "frame") == definition
    definition["wheels"][0]["mount_position"][0] -= .3
    others = {k: v for k, v in scene.poses.items() if k != "0"}
    rigs.bind_vehicle_rig("test", "frame", definition, bindings=bindings)
    assert others == {k: v for k, v in scene.poses.items() if k != "0"}
    assert scene.poses["0"][0][0] == -1.1
    scene.props.pop(("2", rigs._OWNER))
    saved = scene.poses.copy()
    with pytest.raises(ValueError, match="Wheel binding changed"):
        rigs.bake_vehicle_motion("test", "frame", [dict(frame=1, wheels=_rows(definition))])
    assert saved == scene.poses


def _link_inputs(axles):
    from tech_connector.game_engine.runtime.vehicle_linkage import with_vehicle_linkage, steering_from_rack

    rig = with_vehicle_linkage(vehicle_rig_preset(axles), arm_length=.52)
    samples = []
    for frame, roll in ((1, 0.), (11, 10*math.pi + .1), (13, -1.75)):
        rows = []
        for wheel in reversed(rig["wheels"]):
            x = wheel["mount_position"][0]
            stroke = .1 if frame > 1 else 0.
            offset = -.07 if wheel["steerable"] else 0.
            angle = steering_from_rack(rig["linkage"], math.copysign(1, x), stroke, offset)
            rows.append(dict(wheel_id=wheel["wheel_id"], suspension_length=.32 - stroke,
                             steering_angle=angle, spin_angle=roll, rack_offset=offset))
        samples.append(dict(frame=frame, wheels=rows))
    return rig, samples


def _max_link_channels(monkeypatch):
    """Offline XYZ controller check. It does not assume an installed Max application."""
    from max_tools.Rigging.vehicle_binding import MaxVehicle

    runtime = SimpleNamespace(units=SimpleNamespace(decodeValue=lambda _: 100), objects=[],
                              Point3=lambda x, y, z: (x, y, z))
    monkeypatch.setitem(sys.modules, "pymxs", SimpleNamespace(
        runtime=runtime, animate=lambda _: nullcontext(), attime=lambda _: nullcontext()))
    adapter = MaxVehicle()
    node = SimpleNamespace(name="link")
    tracks = adapter.tracks[node.name] = [SimpleNamespace(value=None) for _ in range(6)]
    scale = adapter.scales[node.name] = SimpleNamespace(value=None)

    def transform(pose, frame):
        adapter.apply_link(node, pose.position, pose.angles, pose.scale_x, frame=frame)
        x, y, z, roll, pitch, yaw = (c.value for c in tracks)
        # Reconstruct the three local axes, independently of the host conversion.
        cx, cy, cz = map(math.cos, (roll, pitch, yaw))
        sx, sy, sz = map(math.sin, (roll, pitch, yaw))
        basis = ((cz * cy, -sy, -sz * cy),
                 (cz * sy * cx + sz * sx, cy * cx, cz * sx - sz * sy * cx),
                 (sz * cx - cz * sy * sx, -cy * sx, sz * sy * sx + cz * cx))
        return (x / 100, z / 100, -y / 100), basis, scale.value

    return transform


@pytest.mark.parametrize("axles", [2, 3])
def test_max_link_position_rotation_and_plunge_channels(axles, monkeypatch):
    rig, samples = _link_inputs(axles)
    pose_channels = _max_link_channels(monkeypatch)
    frames = rigs._prepare_frames(rig, samples, include_links=True, z_up=True)
    for frame, poses in frames:
        for key, pose in poses.items():
            if not isinstance(key, tuple):
                continue
            center, axes, scale = pose_channels(pose, frame)
            assert center == pytest.approx(pose.position)
            for axis, expected in zip(axes, pose.axes):
                assert axis == pytest.approx(expected)
            assert scale == pytest.approx((pose.scale_x, 1., 1.))


@pytest.mark.parametrize("z_up", [True, False])
def test_sparse_halfshaft_spin_and_wheel_motion_without_visible_links(z_up):
    rig, samples = _link_inputs(3)
    frames = rigs._prepare_frames(rig, samples, include_links=True, z_up=z_up)
    wheels = rigs._prepare_frames(rig, samples, include_links=False, z_up=z_up)
    arm = rig["linkage"]["arm_length"]
    for wheel in rig["wheels"]:
        key = wheel["wheel_id"]
        part = (key, "halfshaft")
        x = wheel["mount_position"][0]
        side = math.copysign(1., x)
        hub = wheels[1][1][key][0]
        assert hub == frames[1][1][key][0]
        assert hub[0] == pytest.approx(x + side * (math.sqrt(arm*arm - .01) - arm))
        assert frames[1][1][part].scale_x < 1.
        for (_, poses), spin in zip(frames, (0., 10*math.pi + .1, -1.75)):
            delta = poses[part].angles[0] - frames[0][1][part].angles[0]
            assert delta == pytest.approx(side * spin, abs=1e-5)


def test_linkage_assignments_and_changed_axes_fail_before_success():
    rig, samples = _link_inputs(2)
    wheels = {w["wheel_id"]: "hub_" + w["wheel_id"] for w in rig["wheels"]}
    scene = SimpleNamespace(wheel=lambda root, target: target, z_up=False)
    setup = dict(definition=rig, bindings=wheels, link_bindings={k: {} for k in wheels})
    with pytest.raises(ValueError, match="mechanical link"):
        rigs._targets(scene, "root", setup)
    poses = rigs._prepare_frames(rig, samples, include_links=True)[0][1]
    for part in poses:
        if isinstance(part, tuple):
            wheel, role = part
            setup["link_bindings"][wheel][role] = wheel + "_" + role
    nodes = rigs._targets(scene, "root", setup)
    assert nodes.keys() == poses.keys()
    wheel = next(iter(wheels))
    setup["link_bindings"][wheel]["upper_arm"] = wheels[wheel]
    with pytest.raises(ValueError, match="twice"):
        rigs._targets(scene, "root", setup)

    key = (wheel, "lower_arm")
    part = poses[key]
    scene.measure_link = lambda node: (part.position, (part.axes[0], part.axes[2], part.axes[1]))
    with pytest.raises(RuntimeError, match="readback"):
        rigs._verify_pose(scene, {key: nodes[key]}, poses)
