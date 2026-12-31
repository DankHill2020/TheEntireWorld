"""Exercise actual Blender RNA and dependency graph evaluation in disposable scenes."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def test_blender_rigging_placement():
    import pytest

    executable = os.environ.get("BLENDER_EXE") or shutil.which("blender")
    if not executable and os.name == "nt":
        directory = Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Blender Foundation"
        executable = next(iter(sorted(directory.glob("Blender 5.*/blender.exe"), reverse=True)), None)
    if not executable:
        pytest.skip("Blender not installed. Set BLENDER_EXE to run in a fresh background session.")
    result = subprocess.run(
        [str(executable), "--background", "--factory-startup", "--disable-autoexec",
         "--python-exit-code", "1", "--python", str(Path(__file__).resolve())],
        cwd=ROOT, capture_output=True, text=True, errors="replace", timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Blender rigging readbacks passed" in result.stdout, result.stdout


def _biped(name):
    data = bpy.data.armatures.new(name)
    rig = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")

    def bone(title, parent, start, end, connected=False):
        joint = data.edit_bones.new(title)
        joint.head, joint.tail = start, end
        if parent:
            joint.parent = data.edit_bones[parent]
            joint.use_connect = connected

    bone("Reference", None, (0, 0, 0), (0, 0, .15))
    bone("Hips", "Reference", (0, 0, 1), (0, 0, 1.15))
    bone("Spine", "Hips", (0, 0, 1.15), (0, 0, 1.58), True)
    bone("Neck", "Spine", (0, 0, 1.58), (0, 0, 1.69), True)
    bone("Head", "Neck", (0, 0, 1.69), (0, 0, 1.95), True)
    for side, x in (("Left", 1), ("Right", -1)):
        bone(side+"Arm", "Spine", (.17*x, 0, 1.53), (.51*x, .04, 1.4))
        bone(side+"ForeArm", side+"Arm", (.51*x, .04, 1.4), (.77*x, 0, 1.31), True)
        bone(side+"Hand", side+"ForeArm", (.77*x, 0, 1.31), (.89*x, 0, 1.29), True)
        bone(side+"UpLeg", "Hips", (.12*x, 0, 1), (.12*x, -.035, .52))
        bone(side+"Leg", side+"UpLeg", (.12*x, -.035, .52), (.12*x, 0, .08), True)
        bone(side+"Foot", side+"Leg", (.12*x, 0, .08), (.12*x, -.19, .04), True)
    bone("l_brow1", "Head", (.032, -.1, 1.8), (.032, -.1, 1.82))
    bone("l_brow2", "Head", (.045, -.1, 1.8), (.045, -.1, 1.82))
    bone("nose_base", "Head", (.021, -.11, 1.76), (.021, -.11, 1.77))
    bone("l_upper_eyelidTip1", "Head", (.03, -.11, 1.78), (.03, -.11, 1.79))
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    return rig


def _ok(capability, **kwargs):
    result = adapter.execute(capability, kwargs)
    assert result["ok"], result
    return result


def _matrices(rig, pose=False):
    bpy.context.view_layer.update()
    if pose:
        return {b.name: b.matrix.copy() for b in rig.pose.bones}
    return {b.name: b.matrix_local.copy() for b in rig.data.bones}


def _drift(a, b):
    return max(abs(x-y) for key in a for row, other in zip(a[key], b[key]) for x, y in zip(row, other))


def _check_scoped_edit(rig):
    guide = bpy.data.objects.new("auto_joint_guides_grp", None)
    bpy.context.scene.collection.objects.link(guide)
    tip = rig.pose.bones["l_upper_eyelidTip1"]
    tip.rotation_quaternion = (.95, .02, .15, .22)
    tip.location.x = .004
    tip.scale.y = 1.1
    original_tip = tip.matrix_basis.copy()
    original = _matrices(rig)
    selected = set(bpy.context.selected_objects)
    args = dict(definition={"LeftHand": "Hero:LeftHand"},
                positions={"LeftHand": (.78, 0, 1.31)})
    preview = _ok("rig.place_joints", **args, preview=True)
    assert not preview["data"]["applied"] and not preview["changed_ids"]
    assert _drift(original, _matrices(rig)) == 0
    for invalid in (dict(args, selected_slots=["LeftHand"]),
                    dict(args, locked_slots=["LeftHand"]),
                    dict(args, positions={"LeftHand": (0, float("nan"), 0)})):
        assert not adapter.execute("rig.place_joints", dict(invalid, preview=True))["ok"]
    result = _ok("rig.place_joints", **args)
    assert set(result["changed_ids"]) == {"Hero:LeftHand", "Hero:LeftForeArm"}
    updated = _matrices(rig)
    for key in ("LeftHand", "LeftForeArm"):
        assert original.pop(key) != updated[key]
    assert _drift(original, updated) < 1e-6
    assert tip.matrix_basis == original_tip
    assert (rig.data.bones["LeftHand"].head_local - Vector((.78, 0, 1.31))).length < 1e-6
    assert set(bpy.context.selected_objects) == selected and bpy.context.object == rig
    assert bpy.data.objects.get(guide.name) == guide
    point = list(tip.bone.head_local)
    _ok("rig.place_joints", definition={"Tip": "Hero:" + tip.name}, positions={"Tip": point})
    assert tip.rotation_quaternion.angle < 1e-6
    assert abs(tip.location.x - .004) < 1e-6 and abs(tip.scale.y - 1.1) < 1e-6


def _check_surface(rig):
    mesh = bpy.data.objects["Cube"]
    mesh.location = (.4, -.2, 1.3)
    mesh.scale = (.95, 1.27, 1.5)
    before = _matrices(rig)
    definition = {s: "Hero:" + s for s in ("LeftArm", "LeftForeArm", "LeftHand")}
    args = dict(definition=definition, solver="surface", mesh=mesh.name,
                selected_slots=["LeftArm", "LeftForeArm"], locked_slots=["LeftHand"],
                landmark_points={"LeftForeArm": [.9, .1, 1.6]})
    preview = _ok("rig.place_joints", **args, preview=True)
    assert preview["data"]["sections"]["LeftForeArm"]["verified_axes"] == 3
    assert _drift(before, _matrices(rig)) == 0
    bad = dict(args, landmark_points={"LeftForeArm": [-8, .1, 1.6]}, preview=True)
    assert not adapter.execute("rig.place_joints", bad)["ok"]
    result = _ok("rig.place_joints", **args)
    assert set(result["changed_ids"]) == {"Hero:LeftArm", "Hero:LeftForeArm"}
    after = _matrices(rig)
    assert (after["LeftForeArm"].translation - Vector((.9, .1, 1.6))).length < 1e-6
    assert _drift({"LeftHand": before["LeftHand"]}, after) < 1e-6


def _check_normal(rig):
    data = bpy.data.meshes.new("Tilted")
    data.from_pydata([(-1, -1, -1), (1, -1, -1), (1, 1, 1), (-1, 1, 1)], [], [(0, 1, 2, 3)])
    mesh = bpy.data.objects.new("Tilted", data)
    bpy.context.scene.collection.objects.link(mesh)
    mesh.scale = (3., .5, 1.5)
    mesh.location = (.032, -.1, 1.8)
    rig.scale = (.95, 1.18, 1.)
    bpy.context.view_layer.update()
    first = rig.data.bones["l_brow1"]
    args = dict(definition={"LeftBrow": "Hero:l_brow1"}, mesh=mesh.name,
                positions={"LeftBrow": list(rig.matrix_world @ first.head_local)})
    second = rig.data.bones["l_brow2"].matrix_local.copy()
    _ok("rig.place_joints", **args)
    # Independent normal computed geometrically from transformed triangle edges.
    a, b, c = (rig.matrix_world.inverted() @ mesh.matrix_world @ v.co for v in data.vertices[:3])
    expected = (b - a).cross(c - a).normalized()
    observed = rig.data.bones["l_brow1"].matrix_local.to_3x3().col[2]
    assert expected.dot(observed) > .99999
    assert second == rig.data.bones["l_brow2"].matrix_local
    assert not adapter.execute("rig.place_joints", dict(args, positions={}, solver="surface", preview=True))["ok"]


def _check_controls(rig):
    rig.location = (2, -1.3, 0)
    before = _matrices(rig)
    definition = {slot: "Player:" + slot for slot in REQUIRED_BODY_SLOTS}
    for index in range(4):
        result = _ok("rig.build_full", definition=definition)
        assert len(result["data"]["modules"]) == 9
        pose = _matrices(rig, pose=True)
        counts = (len(bpy.data.objects), sum(len(b.constraints) for b in rig.pose.bones),
                  len(rig.animation_data.drivers))
        if index == 0:
            first, initial_counts = pose, counts
        else:
            assert _drift(first, pose) < 1e-5 and initial_counts == counts
    for side, sign in (("Left", 1), ("Right", -1)):
        for module, end, mid, start, delta in (
            ("arm", "Hand", "ForeArm", "Arm", (-.08*sign, -.07, .12)),
            ("leg", "Foot", "Leg", "UpLeg", (.08*sign, -.03, .22)),
        ):
            key = side.lower() + "_" + module
            _ok("rig.set_ik_fk_blend", limb=key, blend=0.)
            _ok("rig.set_ik_fk_blend", limb=key, blend=1.)
            switch = bpy.data.objects[side + end + "_ik_ctrl"]
            assert switch["stretch"] == 0
            switch.location += Vector(delta)
            bpy.context.view_layer.update()
            reached = rig.matrix_world @ rig.pose.bones[side + end].head
            assert (reached - switch.matrix_world.translation).length < 1e-4
            for segment in (start, mid):
                bone = rig.pose.bones[side + segment]
                assert abs(bone.length - bone.bone.length) < 1e-5
    assert _drift(before, _matrices(rig)) == 0


if __name__ == "__main__":
    import bpy
    from mathutils import Vector

    if not bpy.app.background or bpy.data.filepath or "--factory-startup" not in sys.argv:
        raise RuntimeError("Run only in an unsaved Blender background factory-startup session.")
    sys.path.insert(0, str(ROOT))
    from blender_tools.Rigging import rigging_host_adapter as adapter
    from tech_connector.services.dcc.rigging_workspace_service import REQUIRED_BODY_SLOTS

    hero = _biped("Hero")
    _check_scoped_edit(hero)
    _check_surface(hero)
    _check_normal(hero)
    player = _biped("Player")
    mapping = _ok("definition.auto_map", root_joint="Player:Reference")["data"]["definition"]
    assert all(v.startswith("Player:") for v in mapping["slots"].values())
    assert all(mapping["slots"][key] == "Player:" + key for key in REQUIRED_BODY_SLOTS)
    assert not adapter.execute("definition.auto_map", {"root_joint": "Reference"})["ok"]
    _check_controls(player)
    print("Blender rigging readbacks passed", bpy.app.version_string)

