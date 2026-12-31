"""Offline fitting checks use only unlabelled, continuous triangle surfaces."""
import itertools

import numpy as np
import pytest

from tech_connector.game_engine.authoring.character_fitting import fit_character_template
from tech_connector.game_engine.authoring.tc_rig_template_service import (
    character_template_joints, default_character_template,
)


def _surface(parts):
    """Boundary of a union of boxes including shared joints and asymmetric limbs."""
    solid = set()
    for bounds in parts:
        solid.update(itertools.product(*(range(lo, hi) for lo, hi in bounds)))
    indices, faces = {}, []
    for voxel in sorted(solid):
        for axis in range(3):
            for step in (-1, 1):
                other = list(voxel)
                other[axis] += step
                if tuple(other) in solid:
                    continue
                corners = []
                for i, j in ((0, 0), (1, 0), (1, 1), (0, 1)):
                    v = list(voxel)
                    v[axis] += int(step == 1)
                    v[(axis+1) % 3] += i
                    v[(axis+2) % 3] += j
                    corners.append(indices.setdefault(tuple(v), len(indices)))
                a, b, c, d = corners[::step]
                faces.extend(((a, b, c), (c, d, a)))
    return np.array(list(indices)) / 20., np.array(faces)


def _human(arms="out"):
    boxes = [((-5, 5), (14, 25), (-3, 3)), ((-2, 2), (25, 26), (-2, 2)),
             ((-3, 3), (26, 30), (-3, 3))]
    for x in ((-4, -1), (1, 4)):
        boxes.extend(((x, (0, 14), (-2, 2)), (x, (0, 2), (2, 5))))
    if arms == "down":
        boxes.extend((x, (12, 22), (-2, 2)) for x in ((-9, -6), (6, 9)))
        boxes.append(((-9, 9), (22, 25), (-2, 2)))
    else:
        boxes.append(((-16, 18), (21, 25), (-2, 2)))
    if arms == "wide hips":
        boxes.append(((-7, 7), (14, 18), (-4, 4)))
    points, faces = _surface(boxes)
    if arms == "angled":
        points[:, 1] -= .62 * np.maximum(0., abs(points[:, 0]) - .25)
    return points, faces


def _animal():
    boxes = [((-5, 5), (10, 17), (-11, 11)), ((-3, 3), (14, 21), (11, 17)),
             ((-1, 1), (13, 15), (-20, -11))]
    for x, z in itertools.product(((-4, -1), (1, 4)), ((-10, -7), (7, 10))):
        boxes.append((x, (0, 10), z))
    return _surface(boxes)


def _joints(fit):
    return {k: np.asarray(fit["positions"][v]) for k, v in fit["slots"].items()}


@pytest.mark.parametrize("arms", ["out", "angled", "down", "wide hips"])
def test_biped_tracks_each_arm_without_reflecting_the_mesh(arms):
    points, faces = _human(arms)
    original = points.copy()
    fit = fit_character_template("biped", points, faces)
    name, rows = character_template_joints(default_character_template())
    assert fit["template_id"] == name
    assert fit["parents"] == {row["id"]: row.get("parent", "") for row in rows}
    assert fit["positions"].keys() == fit["parents"].keys()
    assert not fit["warnings"]
    np.testing.assert_array_equal(points, original)
    joint = _joints(fit)
    assert joint["Head"][1] > joint["Spine3"][1] > joint["Hips"][1]
    assert joint["LeftUpLeg"][1] > joint["LeftLeg"][1] > joint["LeftFoot"][1] > 0.
    assert joint["LeftToeBase"][2] > joint["LeftFoot"][2]
    assert joint["LeftHand"][0] > 0 > joint["RightHand"][0]
    if arms != "down":
        assert joint["LeftHand"][0] > abs(joint["RightHand"][0])
    if arms in ("angled", "down"):
        assert joint["LeftHand"][1] < joint["LeftForeArm"][1] < joint["LeftArm"][1]
    for section in fit["sections"].values():
        assert section["verified_axes"] >= 2
        assert section["minimum_axis_clearance"] > 0


def test_quadruped_tracks_four_legs_and_tail_after_vertex_splits():
    points, faces = _animal()
    fit = fit_character_template("quadruped", points, faces)
    assert not fit["warnings"]
    joint = _joints(fit)
    assert joint["L_front_paw"][2] > joint["L_hind_paw"][2]
    assert joint["L_hind_hip"][1] > joint["L_hind_stifle"][1] > joint["L_hind_hock"][1]
    assert joint["head"][2] > joint["spine_03"][2] > joint["root"][2]
    assert joint["tail_tip_02"][2] < joint["tail_01"][2] < joint["root"][2]
    np.testing.assert_allclose(joint["front_L_ankle_RFL"], joint["L_front_paw"])
    for role, position in joint.items():
        if role.startswith("L_front_toe_"):
            assert .05 < position[0] < .2 and .35 < position[2] < .5
            assert 0 < position[1] < joint["L_front_paw"][1]
    offset = [8., -6., -3.]
    expanded = points[faces].reshape(-1, 3)*.36 + offset
    moved = fit_character_template("quadruped", expanded, np.arange(faces.size))
    assert moved["open_edges"] == 0
    for key, value in fit["positions"].items():
        np.testing.assert_allclose(moved["positions"][key], np.array(value)*.36+offset)


def test_pin_portable_template_and_move_landmarks_by_slot_and_id():
    points, faces = _human()
    left, right = [.13, .35, .04], [-.14, .33, -.01]
    fit = fit_character_template("biped", points, faces, template_id="tc_biped_v1",
                                 landmarks={"LeftLeg": left, "tc_r_knee": right})
    assert fit["template_id"] == "tc_biped_v1"
    assert fit["positions"]["tc_l_knee"] == left
    assert fit["positions"]["tc_r_knee"] == right
    with pytest.raises(ValueError, match="template"):
        fit_character_template("biped", points, faces, template_id="missing")
    for invalid in ({"unknown": left}, {"LeftLeg": left, "tc_l_knee": left},
                    {"LeftLeg": [0., .35, .02]}, {"LeftLeg": [0., 10., 0.]}):
        with pytest.raises(ValueError, match="landmark|Landmark"):
            fit_character_template("biped", points, faces, template_id="tc_biped_v1", landmarks=invalid)


def test_open_mesh_is_reported_and_invalid_geometry_is_rejected():
    points, faces = _human()
    fit = fit_character_template("biped", points, faces[1:])
    assert fit["open_edges"] == 3 and fit["warnings"]
    for invalid in ([-1, 0, 1], [0, 1, len(points)], [0, 0, 1]):
        with pytest.raises(ValueError):
            fit_character_template("biped", points, np.vstack((faces, invalid)))
    with pytest.raises(ValueError, match="legs"):
        fit_character_template("quadruped", points, faces)
    with pytest.raises(ValueError, match="legs"):
        fit_character_template("biped", *_surface([((-1, 1), (0, 4), (-1, 1))]))
    points[0, 0] = np.nan
    with pytest.raises(ValueError, match="finite"):
        fit_character_template("biped", points, faces)


@pytest.fixture
def character_dialog(tmp_path, monkeypatch, request):
    import threading
    import time
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.ui.game_engine.figure_dialog import show_figure_dialog
    from tech_connector.ui.game_engine.character_dialog import CharacterDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    window = QMainWindow()
    window.project_root = tmp_path
    api = TCEditorAPI(tmp_path)
    source = tmp_path / "Assets" / "Body.obj"
    source.parent.mkdir(exist_ok=True)
    family = getattr(request, "param", "biped")
    points, faces = _animal() if family == "quadruped" else _human()
    text = ("".join("v %g %g %g\n" % tuple(v) for v in points)
            + "".join("f %d %d %d\n" % tuple(tri) for tri in faces+1))
    source.write_text(text)
    asset = api.database.register_asset(source, "tc.static_mesh")
    ui_thread = threading.get_ident()
    preview = TCEditorAPI.preview_character_rig

    def assert_worker(*args, **kwargs):
        assert threading.get_ident() != ui_thread
        return preview(*args, **kwargs)

    monkeypatch.setattr(TCEditorAPI, "preview_character_rig", assert_worker)
    owner = show_figure_dialog(window)
    owner.imported.click()
    dialog = owner.findChild(CharacterDialog)

    def wait():
        until = time.monotonic() + 30
        while dialog.work and time.monotonic() < until:
            app.processEvents()
            time.sleep(.005)
        assert not dialog.work, dialog.status.text()

    try:
        wait()
        assert dialog.asset.currentData() == asset.asset_id
        assert not dialog.save.isEnabled()
        dialog.family.setCurrentText(family.title())
        dialog.run.click()
        wait()
        assert dialog.save.isEnabled(), dialog.status.text()
        assert all(not p.image.isNull() for p in dialog.panels)
        assert dialog.preview["after"]["ok"] and dialog.poses.count() == 9
        yield dialog, wait, api, window
        assert source.read_text() == text
    finally:
        dialog.close()
        owner.close()
        window.close()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_character_dialog_inspects_and_saves_real_skin_off_thread(tmp_path, character_dialog):
    dialog, wait, api, window = character_dialog
    dialog.poses.setCurrentIndex(1)
    wait()
    assert dialog.poses.currentIndex() == 1
    dialog.mode.setCurrentIndex(2)
    assert dialog.target.count() == 4
    assert dialog.ik_field.findData("hock") == -1
    dialog.channels[1].stepUp()
    assert not dialog.save.isEnabled() and not dialog.ik_field.isEnabled()
    dialog.start("save")
    assert not dialog.work and not dialog.saved
    dialog.undo_edit.click()
    assert dialog.save.isEnabled() and dialog.mode.isEnabled()
    dialog.mode.setCurrentIndex(1)
    joint = dialog.preview["fit"]["slots"]["LeftForeArm"]
    dialog.target.setCurrentIndex(dialog.target.findData(joint))
    dialog.channels[1].setValue(15.)
    assert not dialog.save.isEnabled()
    dialog.apply_edit.click()
    wait()
    assert dialog.save.isEnabled(), dialog.status.text()
    assert dialog.preview["test_poses"]["requested"]["fk"][joint][1] == 15.
    assert len(api.database.list_assets()) == 1
    dialog.save.click()
    wait()
    assert dialog.saved and not dialog.save.isEnabled(), dialog.status.text()
    exported = tmp_path / "Character.glb"
    dialog.start("export", (dialog.saved, exported))
    wait()
    assert exported.read_bytes()[:4] == b"glTF"
    window.project_root = tmp_path.parent
    dialog.run.click()
    assert not dialog.work and not dialog.save.isEnabled()
    assert "Project changed" in dialog.status.text()


@pytest.mark.parametrize("character_dialog", ["quadruped"], indirect=True)
def test_ik_edits_preserve_the_partial_blend_and_original_target(character_dialog):
    dialog, wait, api, _ = character_dialog
    dialog.mode.setCurrentIndex(2)
    limb = dialog.target.currentData()
    initial = dialog.edit_pose["ik"][limb]

    def edit(field, amount):
        dialog.ik_field.setCurrentIndex(dialog.ik_field.findData(field))
        assert dialog.ik_field.currentData() == field
        x, y, z = dialog.channels
        assert y.isHidden() == z.isHidden() == (field == "blend")
        if field == "blend":
            assert x.minimum() == 0 and x.maximum() == 1
        x.setValue(amount)
        assert not dialog.save.isEnabled()
        dialog.apply_edit.click()
        wait()
        return dialog.preview["test_poses"]["requested"]["ik"][limb]

    assert edit("blend", .42)["blend"] == .42
    pole = edit("pole", initial["pole"][0] + .04)
    assert pole["blend"] == .42 and pole["target"] == initial["target"]
    hock = edit("hock", initial["hock"][0] - .01)
    assert hock["pole"] == pole["pole"] and hock["hock"] != initial["hock"]
    end = edit("rotation", 7.)
    assert end["hock"] == hock["hock"] and end["target"] == initial["target"]
    assert end["blend"] == .42 and end["rotation"][0] == 7.
    assert dialog.save.isEnabled(), dialog.status.text()
    limited = edit("target", 15.)
    assert limited["target"][0] == 15. and not dialog.save.isEnabled()
    assert dialog.limited_limbs == [limb]
    dialog.poses.setCurrentIndex(0)
    wait()
    assert not dialog.save.isEnabled()
    assert len(api.database.list_assets()) == 1

